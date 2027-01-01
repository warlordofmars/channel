# Copyright (c) 2026, 2027 John Carter. All rights reserved.
"""The two read tools, ``station_map`` (§4.1) and ``dataset_rows`` (§4.2).

Pure functions over :class:`~tests.partner_ask_fake.data.PartnerData`. Each
returns either a tool answer (``structuredContent``) or a :class:`ToolFailure`
carrying a §4.5 tool error. Nothing here imports Channel: the rules are
written out from the contract, so a test of Channel's clients against this
fake checks Channel against the contract rather than against itself.

Choices the contract leaves to the partner, made here as follows:

- **Nothing there.** Null, a blank (empty or whitespace-only) string, an
  empty list and an absent key all mean "nothing there".
- **Values through lists.** A dotted column passing through a list has
  several values. A filter matches when any of them matches (``!=`` is
  "no value equals"); ``count_by`` counts a row once under each distinct
  value; ``sort`` treats several values as another kind (``not_ordered``).
- **Comparisons.** ``=``, ``!=`` and ``in`` always compare: text without
  regard to case, numbers as numbers, dates and times as moments (at the
  granularity of a day when either side is a date). ``<``, ``<=``, ``>``,
  ``>=`` and ``contains`` compare only like with like; a row holding
  something they can't compare, and failing no other filter, is counted in
  ``not_compared`` instead of matching. A row with nothing in the column
  is no choice since contract v2 §4.2: it matches ``!=`` any value but
  null, and never an order comparison, nor counts in ``not_compared``.
- **``text``** matches when every word of it (letters and digits, without
  regard to case) is a word somewhere in the row's values.
- **``empty_columns``** is judged over the whole table; **``blank_columns``**
  over the matching rows, and only when some row matches. "Columns only
  given" are the ``columns`` asked for (every declared column when none
  are) that no filter, sort or count used.
- **Sorting.** Each sort column's dominant kind (number, date/time, text,
  boolean) is the one most of its matching rows hold. Rows holding another
  kind in any sort column come after the rest, in stored order, and are
  counted in ``not_ordered``. Rows holding nothing in a sort column come
  after the others for that column, in either direction.
- **The size cap.** Rows (or counts) are dropped from the end until the
  answer fits the cap, which makes ``complete`` false.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from tests.partner_ask_fake.data import PartnerData, Station, Table

MAX_STRUCTURED_BYTES = 22_528  # §4.4
MAX_FILTERS = 10
MAX_VALUE_CHARS = 200
MAX_IN_VALUES = 50
MAX_TEXT_CHARS = 200
MAX_SORT_KEYS = 3
MAX_LIMIT = 200
DEFAULT_LIMIT = 25
DEFAULT_COUNT_LIMIT = 200
MAX_KEY_CHARS = 64
MAX_COLUMN_CHARS = 100
MAX_COLUMNS = 50
MAP_LINE_CHARS = 120  # the overview map's one-line texts are cut to this

OPS = ("=", "!=", "<", "<=", ">", ">=", "in", "contains")
_ROWS_INPUTS = frozenset({"station", "id", "where", "text", "columns", "sort", "limit", "count_by"})
_ORDERABLE = ("number", "when", "text", "boolean")

_WHEN = re.compile(
    r"(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) )?"
    r"([0-9]{4}-[0-9]{2}-[0-9]{2})"
    r"(T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:[+-][0-9]{2}:[0-9]{2}|Z)?)?"
    r"(?: \(an? [A-Z][a-z]+day\))?"
)
_WORD = re.compile(r"\w+")


class ToolFailure(Exception):
    """A §4.5 tool error: ``code``, the partner's ``message`` and ``fix``, and ``faults``."""

    def __init__(
        self, code: str, message: str, fix: str, faults: tuple[tuple[str, str], ...] = ()
    ) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.fix = fix
        self.faults = faults

    def structured(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message, "fix": self.fix}
        if self.faults:
            error["faults"] = [{"path": path, "problem": problem} for path, problem in self.faults]
        return {"error": error}


def compact_size(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


# --- values ---------------------------------------------------------------------


def is_nothing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or value == []


def leaves(value: Any, parts: list[str]) -> list[Any]:
    """The values at a dotted path, lists flattened, nothing-there values dropped."""
    if isinstance(value, list):
        found: list[Any] = []
        for item in value:
            found.extend(leaves(item, parts))
        return found
    if not parts:
        return [] if is_nothing(value) else [value]
    if isinstance(value, dict) and parts[0] in value:
        return leaves(value[parts[0]], parts[1:])
    return []


def _parts(column: str) -> list[str]:
    return column.split(".")


def parse_when(value: str, tz: ZoneInfo) -> tuple[date, datetime | None] | None:
    """A date or a time as §4.2 writes them (the weekday optional), else ``None``."""
    match = _WHEN.fullmatch(value.strip())
    if match is None:
        return None
    try:
        day = date.fromisoformat(match.group(1))
        if match.group(2) is None:
            return day, None
        moment = datetime.fromisoformat(match.group(1) + match.group(2).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=tz)
    return moment.astimezone(tz).date(), moment


def kind_of(value: Any, tz: ZoneInfo) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "when" if parse_when(value, tz) else "text"
    return "other"


def _cmp(a: Any, b: Any) -> int:
    return (a > b) - (a < b)


def _cmp_when(a: tuple[date, datetime | None], b: tuple[date, datetime | None]) -> int:
    if a[1] is not None and b[1] is not None:
        return _cmp(a[1], b[1])
    return _cmp(a[0], b[0])  # either side a date: compare days


def _order_cmp(leaf: Any, wanted: Any, tz: ZoneInfo) -> int | None:
    """``leaf`` against a filter value, or ``None`` when they can't be compared."""
    if isinstance(wanted, bool):
        return _cmp(int(leaf), int(wanted)) if isinstance(leaf, bool) else None
    if isinstance(wanted, (int, float)):
        numeric = isinstance(leaf, (int, float)) and not isinstance(leaf, bool)
        return _cmp(leaf, wanted) if numeric else None
    if not isinstance(leaf, str):
        return None
    wanted_when, leaf_when = parse_when(wanted, tz), parse_when(leaf, tz)
    if wanted_when is not None:
        return _cmp_when(leaf_when, wanted_when) if leaf_when is not None else None
    if leaf_when is not None:
        return None
    return _cmp(leaf.casefold(), wanted.casefold())


def _equals(leaf: Any, wanted: Any, tz: ZoneInfo) -> bool:
    if isinstance(wanted, bool) or isinstance(leaf, bool):
        return isinstance(leaf, bool) and isinstance(wanted, bool) and leaf == wanted
    if isinstance(wanted, (int, float)):
        return isinstance(leaf, (int, float)) and leaf == wanted
    if not isinstance(leaf, str):
        return False
    wanted_when, leaf_when = parse_when(wanted, tz), parse_when(leaf, tz)
    if wanted_when is not None and leaf_when is not None:
        return _cmp_when(leaf_when, wanted_when) == 0
    return leaf.strip().casefold() == wanted.strip().casefold()


def _contains(leaf: Any, wanted: Any) -> bool | None:
    needle = (wanted if isinstance(wanted, str) else json.dumps(wanted)).casefold()
    if isinstance(leaf, str):
        return needle in leaf.casefold()
    if isinstance(leaf, (int, float)) and not isinstance(leaf, bool):
        return needle in json.dumps(leaf)
    return None


def _any(results: list[bool | None]) -> bool | None:
    """True if any is True; False if all are False; else None (could not compare)."""
    if any(result is True for result in results):
        return True
    return False if all(result is False for result in results) else None


def evaluate(flt: dict[str, Any], row: dict[str, Any], tz: ZoneInfo) -> bool | None:
    """One ``where`` filter against one row: matches, doesn't, or could not compare."""
    values = leaves(row, _parts(flt["field"]))
    op, wanted = flt["op"], flt["value"]
    if op in ("=", "!="):
        hit = not values if wanted is None else any(_equals(v, wanted, tz) for v in values)
        return hit if op == "=" else not hit
    if op == "in":
        return any(
            (not values) if choice is None else any(_equals(v, choice, tz) for v in values)
            for choice in wanted
        )
    if not values:
        return False
    if op == "contains":
        return _any([_contains(value, wanted) for value in values])
    results: list[bool | None] = []
    for value in values:
        order = _order_cmp(value, wanted, tz)
        if order is None:
            results.append(None)
        else:
            results.append({"<": order < 0, "<=": order <= 0, ">": order > 0, ">=": order >= 0}[op])
    return _any(results)


def _words(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set().union(*(_words(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(_words(v) for v in value)) if value else set()
    if isinstance(value, bool) or value is None:
        return set()
    return set(_WORD.findall(str(value).casefold()))


# --- validation -----------------------------------------------------------------


class _Faults:
    def __init__(self) -> None:
        self.items: list[tuple[str, str]] = []

    def add(self, path: str, problem: str) -> None:
        self.items.append((path, problem))

    def failure(self) -> ToolFailure:
        return ToolFailure(
            "validation_failed",
            "Some arguments are not valid.",
            "Change the arguments named in faults and call again.",
            tuple(self.items),
        )


def _check_key(value: Any, path: str, faults: _Faults) -> None:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_KEY_CHARS:
        faults.add(path, f"must be a string of 1 to {MAX_KEY_CHARS} characters")


def _check_column(value: Any, path: str, faults: _Faults) -> bool:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= MAX_COLUMN_CHARS
        or any(not part.strip() for part in value.split("."))
    ):
        faults.add(path, "must be a column name, parts joined by dots")
        return False
    return True


def _is_scalar(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return math.isfinite(value)
    return isinstance(value, str) and len(value) <= MAX_VALUE_CHARS


def _check_value(op: Any, value: Any, path: str, faults: _Faults) -> None:
    if op == "in":
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_IN_VALUES:
            faults.add(path, f"with in, must be a list of 1 to {MAX_IN_VALUES} values")
        elif not all(_is_scalar(item) for item in value):
            faults.add(path, "each value must be text, a number, true, false or null")
        return
    if isinstance(value, (list, dict)) or not _is_scalar(value):
        faults.add(
            path,
            f"must be text of up to {MAX_VALUE_CHARS} characters, a number, true, false or null",
        )
        return
    if op == "contains" and (value is None or isinstance(value, bool)):
        faults.add(path, "with contains, must be text or a number")
    elif value is None and op not in ("=", "!="):
        faults.add(path, "null works only with =, != or inside in")


def _check_where(where: Any, faults: _Faults) -> None:
    if not isinstance(where, list):
        faults.add("where", "must be a list of filters")
        return
    if len(where) > MAX_FILTERS:
        faults.add("where", f"at most {MAX_FILTERS} filters")
    for i, item in enumerate(where):
        path = f"where[{i}]"
        if not isinstance(item, dict):
            faults.add(path, "must be an object with field, op and value")
            continue
        for key in ("field", "op", "value"):
            if key not in item:
                faults.add(f"{path}.{key}", "is required")
        for key in item:
            if key not in ("field", "op", "value"):
                faults.add(f"{path}.{key}", "is not part of a filter")
        if "field" in item:
            _check_column(item["field"], f"{path}.field", faults)
        op = item.get("op")
        if "op" in item and op not in OPS:
            faults.add(f"{path}.op", "must be one of " + ", ".join(OPS))
        elif "value" in item:
            _check_value(op, item["value"], f"{path}.value", faults)


def _check_rows_args(args: dict[str, Any]) -> _Faults:
    faults = _Faults()
    for key in args:
        if key not in _ROWS_INPUTS:
            faults.add(key, "is not an input of dataset_rows")
    for key in ("station", "id"):
        if key not in args:
            faults.add(key, "is required")
        else:
            _check_key(args[key], key, faults)
    if "where" in args:
        _check_where(args["where"], faults)
    if "text" in args:
        text = args["text"]
        if not isinstance(text, str) or len(text) > MAX_TEXT_CHARS:
            faults.add("text", f"must be text of up to {MAX_TEXT_CHARS} characters")
        elif not _WORD.search(text):
            faults.add("text", "must hold at least one word")
    if "columns" in args:
        columns = args["columns"]
        if not isinstance(columns, list) or not 1 <= len(columns) <= MAX_COLUMNS:
            faults.add("columns", f"must be a list of 1 to {MAX_COLUMNS} columns")
        else:
            for i, column in enumerate(columns):
                _check_column(column, f"columns[{i}]", faults)
    if "sort" in args:
        sort = args["sort"]
        if not isinstance(sort, list) or len(sort) > MAX_SORT_KEYS:
            faults.add("sort", f"must be a list of up to {MAX_SORT_KEYS} columns")
        else:
            for i, key in enumerate(sort):
                column = key[1:] if isinstance(key, str) and key.startswith("-") else key
                _check_column(column, f"sort[{i}]", faults)
        if "count_by" in args:
            faults.add("sort", "can't be used with count_by")
    if "limit" in args:
        limit = args["limit"]
        if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
            faults.add("limit", f"must be a whole number from 1 to {MAX_LIMIT}")
    if "count_by" in args:
        _check_column(args["count_by"], "count_by", faults)
    return faults


def _locate(
    data: PartnerData, station_key: str, table_id: str | None
) -> tuple[Station, Table | None]:
    """The station (and table), or the §4.5 failure for a key that doesn't lead there."""
    if station_key in data.uncovered:
        raise ToolFailure(
            "validation_failed",
            "That station is not open to this kind of read.",
            "Use a station the station map gives.",
            (("station", "is not covered"),),
        )
    station = data.stations.get(station_key)
    if station is None:
        raise ToolFailure(
            "not_found",
            "There is no such station.",
            "Call station_map to see the stations.",
            (("station", "no station has this key"),),
        )
    if table_id is None:
        return station, None
    if f"{station_key}/{table_id}" in data.uncovered:
        raise ToolFailure(
            "validation_failed",
            "That table is not open to this kind of read.",
            "Use a table the station map gives.",
            (("id", "is not covered"),),
        )
    table = station.tables.get(table_id)
    if table is None:
        where = station.elsewhere.get(table_id)
        fix = f"It is kept at {where}." if where else "Call station_map for this station's tables."
        raise ToolFailure(
            "not_found",
            "This station does not hold that table.",
            fix,
            (("id", "this station does not hold this table"),),
        )
    return station, table


# --- station_map ----------------------------------------------------------------


def _one_line(text: str, limit: int) -> tuple[str, bool]:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text, False
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return cut + "…", True


def _table_detail(table: Table) -> dict[str, Any]:
    detail: dict[str, Any] = {"title": table.title}
    if table.description is not None:
        detail["description"] = table.description
    detail.update(
        {
            "columns": list(table.columns),
            "updated_at": table.updated_at,
            "row_is": {"one": table.row_is[0], "many": table.row_is[1]},
            "about": dict(table.about),
            "as_of_column": table.as_of_column,
        }
    )
    return detail


def station_map(data: PartnerData, args: dict[str, Any]) -> dict[str, Any]:
    faults = _Faults()
    for key in args:
        if key != "station":
            faults.add(key, "is not an input of station_map")
    if "station" in args:
        _check_key(args["station"], "station", faults)
    if faults.items:
        raise faults.failure()
    shortened = False
    entries: list[dict[str, Any]] = []
    if "station" in args:
        station, _ = _locate(data, args["station"], None)
        chosen = [station]
    else:
        chosen = list(data.stations.values())
    for station in chosen:
        entry: dict[str, Any] = {"station": station.station, "name": station.name}
        entry["label"] = station.label
        if station.holds is not None:
            entry["holds"], cut = _one_line(station.holds, MAP_LINE_CHARS)
            shortened |= cut
        if "station" in args:
            entry["datasets"] = {tid: _table_detail(t) for tid, t in station.tables.items()}
        else:
            lines: dict[str, str] = {}
            for tid, table in station.tables.items():
                lines[tid], cut = _one_line(table.summary, MAP_LINE_CHARS)
                shortened |= cut
            entry["datasets"] = lines
        if station.elsewhere:
            entry["elsewhere"] = dict(station.elsewhere)
        entries.append(entry)
    answer: dict[str, Any] = {"v": 1, **data.clock.block(), "stations": entries}
    if shortened:
        answer["shortened"] = True
    return answer


# --- dataset_rows ---------------------------------------------------------------


def _merge(into: dict[str, Any], part: dict[str, Any]) -> None:
    for key, value in part.items():
        if key in into and isinstance(into[key], dict) and isinstance(value, dict):
            _merge(into[key], value)
        elif key in into and isinstance(into[key], list) and isinstance(value, list):
            for mine, theirs in zip(into[key], value, strict=True):
                if isinstance(mine, dict) and isinstance(theirs, dict):
                    _merge(mine, theirs)
        else:
            into[key] = value


_MISSING = object()


def _project(value: Any, parts: list[str]) -> Any:
    """``value`` cut down to one dotted path, keeping its nesting, or ``_MISSING``."""
    if not parts:
        return value
    if isinstance(value, list):
        items = [_project(item, parts) for item in value]
        if all(item is _MISSING for item in items):
            return _MISSING
        return [{} if item is _MISSING else item for item in items]
    if isinstance(value, dict) and parts[0] in value:
        inner = _project(value[parts[0]], parts[1:])
        return _MISSING if inner is _MISSING else {parts[0]: inner}
    return _MISSING


def _shape_row(
    ref: str, row: dict[str, Any], columns: list[str] | None, forced: list[str]
) -> dict[str, Any]:
    shaped: dict[str, Any] = {"ref": ref}
    if columns is None:
        shaped.update(json.loads(json.dumps(row)))
    else:
        for column in columns:
            part = _project(row, _parts(column))
            if part is not _MISSING:
                _merge(shaped, json.loads(json.dumps(part)))
    for column in forced:  # §5.2 / §5.3: in every row given, even when left out
        if column not in shaped:
            part = _project(row, _parts(column))
            if part is _MISSING:
                shaped[column] = None
            else:
                _merge(shaped, json.loads(json.dumps(part)))
    return shaped


def _sort_value(value: Any, kind: str, tz: ZoneInfo) -> Any:
    if kind == "when":
        parsed = parse_when(value, tz)
        assert parsed is not None
        day, moment = parsed
        moment = moment or datetime.combine(day, time(0), tzinfo=tz)
        return (day.toordinal(), moment.timestamp())
    if kind == "text":
        return value.casefold()
    if kind == "boolean":
        return int(value)
    return value


def _sorted(
    matched: list[tuple[int, dict[str, Any]]], keys: list[str], tz: ZoneInfo
) -> tuple[list[tuple[int, dict[str, Any]]], int]:
    plan: list[tuple[list[str], bool, str | None]] = []
    for key in keys:
        desc = key.startswith("-")
        parts = _parts(key[1:] if desc else key)
        tally: Counter[str] = Counter()
        for _, row in matched:
            values = leaves(row, parts)
            if len(values) == 1 and kind_of(values[0], tz) in _ORDERABLE:
                tally[kind_of(values[0], tz)] += 1
        dominant = (
            max(_ORDERABLE, key=lambda k: (tally[k], -_ORDERABLE.index(k))) if tally else None
        )
        plan.append((parts, desc, dominant))
    ordered: list[tuple[int, dict[str, Any]]] = []
    later: list[tuple[int, dict[str, Any]]] = []
    for item in matched:
        fine = True
        for parts, _, dominant in plan:
            values = leaves(item[1], parts)
            if values and (len(values) != 1 or kind_of(values[0], tz) != dominant):
                fine = False
        (ordered if fine else later).append(item)
    for parts, desc, dominant in reversed(plan):  # least significant key first; sorts are stable
        filled = [item for item in ordered if leaves(item[1], parts)]
        empty = [item for item in ordered if not leaves(item[1], parts)]
        if dominant is not None:
            filled.sort(
                key=lambda item: _sort_value(leaves(item[1], parts)[0], dominant, tz),
                reverse=desc,
            )
        ordered = filled + empty
    return ordered + later, len(later)


def _count_key(value: Any) -> tuple[str, Any]:
    if value is None:
        return ("null", None)
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, (int, float)):
        return ("number", value)
    return ("text", value)


def _counts(matched: list[tuple[int, dict[str, Any]]], column: str) -> list[dict[str, Any]]:
    tally: Counter[tuple[str, Any]] = Counter()
    for _, row in matched:
        values = [v for v in leaves(row, _parts(column)) if not isinstance(v, (dict, list))]
        keys = {_count_key(v) for v in values} or {_count_key(None)}
        tally.update(keys)
    order = sorted(
        tally.items(), key=lambda kv: (-kv[1], kv[0][1] is None, kv[0][0], str(kv[0][1]))
    )
    return [{"value": key[1], "rows": rows} for key, rows in order]


def dataset_rows(
    data: PartnerData, args: dict[str, Any], *, cap: int = MAX_STRUCTURED_BYTES
) -> dict[str, Any]:
    faults = _check_rows_args(args)
    if faults.items:
        raise faults.failure()
    station, table = _locate(data, args["station"], args["id"])
    assert table is not None
    tz = data.clock.tz
    where: list[dict[str, Any]] = args.get("where", [])
    words = set(_WORD.findall(args["text"].casefold())) if "text" in args else set()
    count_by: str | None = args.get("count_by")
    sort: list[str] = args.get("sort", [])

    matched: list[tuple[int, dict[str, Any]]] = []
    not_compared = 0
    for number, row in enumerate(table.rows, start=1):
        results = [evaluate(flt, row, tz) for flt in where]
        if any(result is False for result in results):
            continue
        if words and not words <= _words(row):
            continue
        if any(result is None for result in results):
            not_compared += 1
            continue
        matched.append((number, row))

    used: list[str] = [flt["field"] for flt in where]
    used += [key[1:] if key.startswith("-") else key for key in sort]
    used += [count_by] if count_by else []
    empty_columns = [
        column
        for column in dict.fromkeys(used)
        if not any(leaves(row, _parts(column)) for row in table.rows)
    ]

    answer: dict[str, Any] = {
        "v": 1,
        **data.clock.block(),
        "station": station.station,
        "id": table.id,
        "title": table.title,
        "updated_at": table.updated_at,
        "row_is": {"one": table.row_is[0], "many": table.row_is[1]},
        "about": dict(table.about),
        "as_of_column": table.as_of_column,
        "searched": len(table.rows),
        "total": len(matched),
    }
    key = "counts" if count_by else "rows"
    not_ordered = 0
    blank_columns: list[str] = []
    if count_by:
        every = _counts(matched, count_by)
        limit = args.get("limit", DEFAULT_COUNT_LIMIT)
        given = every[:limit]
        answer["complete"] = len(given) == len(every)
        answer["counts"] = given
    else:
        rows, not_ordered = _sorted(matched, sort, tz) if sort else (matched, 0)
        limit = args.get("limit", DEFAULT_LIMIT)
        columns: list[str] | None = args.get("columns")
        forced = [c for c in (table.about.get("column"), table.as_of_column) if c]
        prefix = f"{station.station}/{table.id}/"
        given = [_shape_row(f"{prefix}{n}", row, columns, forced) for n, row in rows[:limit]]
        answer["complete"] = len(given) == len(matched)
        answer["rows"] = given
        only_given = [c for c in (columns or table.columns) if c not in used]
        blank_columns = [
            column
            for column in dict.fromkeys(only_given)
            if matched and not any(leaves(row, _parts(column)) for _, row in matched)
        ]
    if not_compared:
        answer["not_compared"] = not_compared
    if not_ordered:
        answer["not_ordered"] = not_ordered
    if empty_columns:
        answer["empty_columns"] = empty_columns
    if blank_columns:
        answer["blank_columns"] = blank_columns
    while compact_size(answer) > cap and answer[key]:  # the size cap (§4.4)
        answer[key].pop()
        answer["complete"] = False
    return answer
