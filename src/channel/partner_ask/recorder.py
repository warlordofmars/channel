# Copyright (c) 2026, 2027 John Carter. All rights reserved.
"""The ask agent's read recorder, and the answer event built from its reads (#662).

Every read the ask agent makes goes through one :class:`ReadRecorder`,
which serves one question:

- **Numbers and steps.** Reads are numbered r1, r2 and on (contract v1 §7).
  A read's ``step`` event is handed to ``send`` and the read waits until it
  has gone out, so the step always reaches the stream before the read's
  network call starts.
- **Limits** (§9). At most :data:`MAX_READS` reads, made one at a time,
  and at most :data:`MAX_TOTAL_STRUCTURED_BYTES` of ``structuredContent``
  shown to the model across the question. A read past that budget keeps
  its number but is refused to the model, so it narrows the next one.
  Keys a ``step`` could not carry (§7, and the partner app's 64-unit
  limit) and arguments JSON can't carry (``NaN``, ``Infinity``) are
  refused before any step goes out.
- **The record.** Each read keeps its arguments, as sent, and its
  ``structuredContent``, which is both what the model is shown and what
  the answer check (#656) uses. A read the model can't use (a tool error,
  an answer over the budget, one for another table, or one holding a field
  too long for an answer event) is recorded with no result, so it can
  never be cited.
- **Bounded fields.** Every partner field an answer event copies has a
  bound, in UTF-16 units as the partner app counts them: ``updated_at``,
  each row's ``as_of`` value and a map's ``now`` at most
  :data:`MAX_TIME_UNITS`, each row's ``ref`` at most :data:`MAX_REF_UNITS`.
  Titles are cut by the stream instead. A read past a bound is refused to
  the model, so a passed answer can't be dropped for its size.
- **Strict on form** (rule 1.4). A tool answer missing a §4.1 or §4.2
  field Channel relies on, or holding one of another type, stops the
  question as ``unavailable``, as does a ``rows`` read giving more rows
  than its ``total``.

:func:`answer_event` builds §7's ``answer`` from the checked statements
and these records. Every source field is copied from the recorded read,
never from the model's submission.

Nothing here logs. The read client logs each request without its content.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from channel.partner_ask.answer_check import Fact, RecordedRead, Statement
from channel.partner_ask.errors import StreamStop
from channel.partner_ask.read_client import MAX_READS, ReadClient, ToolError
from channel.partner_ask.stream import utf16_len

__all__ = [
    "MAX_KEY_CHARS",
    "MAX_READS",
    "MAX_REF_UNITS",
    "MAX_TIME_UNITS",
    "MAX_TOTAL_STRUCTURED_BYTES",
    "ReadOutcome",
    "ReadRecorder",
    "answer_event",
]

# §9: the reads of one question may hold at most 96 KB of structuredContent.
# KB is 1,024 bytes, as in §4.4's 22,528-byte (22 KB) cap on one read.
MAX_TOTAL_STRUCTURED_BYTES = 96 * 1024
# The partner app's limit on a step's ``station`` and ``dataset`` (#662).
MAX_KEY_CHARS = 64
# Channel's bounds on partner fields an answer event copies, in UTF-16 units.
MAX_TIME_UNITS = 64
MAX_REF_UNITS = 200

# Channel's tool names, and the partner tool each one reads through.
PARTNER_TOOLS: Mapping[str, str] = {"map": "station_map", "rows": "dataset_rows"}

_CLOCK_FIELDS = ("now", "today", "weekday", "time_zone")

Send = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True)
class ReadOutcome:
    """What one read gave the model.

    Exactly one of ``result``, ``error`` and ``refused`` is set. ``read``
    is the read's id, or ``None`` when no read was made. ``refused`` is one
    of Channel's codes:

    - ``arguments``: a key a step can't carry; no read was made
    - ``value``: an argument JSON can't carry; no read was made
    - ``limit``: the question's reads are used up; no read was made
    - ``closed``: the question has ended; no read was made
    - ``budget``: the read was made, but would pass the size budget
    - ``mismatch``: the read was made, but came back for another table
    - ``oversize``: the read was made, but holds a field too long to cite
    """

    read: str | None
    result: Mapping[str, Any] | None = None
    error: ToolError | None = None
    refused: str | None = None


def _compact_size(value: Any) -> int:
    """Bytes of ``value`` as compact UTF-8 JSON, as §4.4 and §9 measure it.

    The read client has already checked the value encodes.
    """
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def _is_key(value: Any) -> bool:
    return isinstance(value, str) and 1 <= utf16_len(value) <= MAX_KEY_CHARS


def _encodes(args: Mapping[str, Any]) -> bool:
    """Whether the arguments are plain JSON: no ``NaN``, no ``Infinity``, no odd types."""
    try:
        json.dumps(args, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return False
    return True


def _too_long(value: Any, limit: int) -> bool:
    return isinstance(value, str) and utf16_len(value) > limit


def _keys_fit(tool: str, args: Mapping[str, Any]) -> bool:
    """Whether the step for this read can carry its station and dataset."""
    if tool == "map":
        return args.get("station") is None or _is_key(args["station"])
    if tool == "rows":
        return _is_key(args.get("station")) and _is_key(args.get("id"))
    return False


def _step(read: str, tool: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """§7's ``step``. ``station`` and ``dataset`` are the model's arguments."""
    if tool == "map":
        station, dataset = args.get("station"), None
    else:
        station, dataset = args["station"], args["id"]
    return {"type": "step", "read": read, "tool": tool, "station": station, "dataset": dataset}


def _is_count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _has_strings(answer: Mapping[str, Any], names: Sequence[str]) -> bool:
    return all(isinstance(answer.get(name), str) for name in names)


def _map_fits(answer: Mapping[str, Any]) -> bool:
    """§4.1 as far as Channel relies on it: the clock and a list of stations."""
    return _has_strings(answer, _CLOCK_FIELDS) and isinstance(answer.get("stations"), list)


def _rows_fit(answer: Mapping[str, Any], args: Mapping[str, Any]) -> bool:
    """§4.2's fields that the check and the answer event rely on."""
    row_is = answer.get("row_is")
    as_of_column = answer.get("as_of_column", 0)  # 0: absent, which is neither
    if not (
        _has_strings(answer, (*_CLOCK_FIELDS, "station", "id", "title", "updated_at"))
        and isinstance(row_is, dict)
        and _has_strings(row_is, ("one", "many"))
        and isinstance(answer.get("about"), dict)
        and (as_of_column is None or isinstance(as_of_column, str))
        and _is_count(answer.get("searched"))
        and _is_count(answer.get("total"))
        and type(answer.get("complete")) is bool
    ):
        return False
    if "count_by" in args:
        counts = answer.get("counts")
        return isinstance(counts, list) and all(
            isinstance(entry, dict) and "value" in entry and _is_count(entry.get("rows"))
            for entry in counts
        )
    rows = answer.get("rows")
    return (
        isinstance(rows, list)
        and len(rows) <= answer["total"]
        and all(isinstance(row, dict) and isinstance(row.get("ref"), str) for row in rows)
    )


def _oversize(tool: str, answer: Mapping[str, Any]) -> bool:
    """Whether a field an answer event would copy is past Channel's bound."""
    if tool == "map":
        return _too_long(answer["now"], MAX_TIME_UNITS)
    if _too_long(answer["updated_at"], MAX_TIME_UNITS):
        return True
    column = answer["as_of_column"]
    return any(
        _too_long(row["ref"], MAX_REF_UNITS) or _too_long(_as_of(row, column), MAX_TIME_UNITS)
        for row in answer.get("rows", ())
    )


class ReadRecorder:
    """Numbers, limits and records one question's reads.

    ``send`` puts a step on the stream and returns once it has gone out.
    ``answered`` receives §7's ``error.read`` entry for each ``rows`` read
    that answered and can be cited; it is the question's
    :attr:`~channel.partner_ask.stream.AskContext.answered_reads`.
    """

    def __init__(self, client: ReadClient, send: Send, answered: list[dict[str, Any]]) -> None:
        self._client = client
        self._send = send
        self._answered = answered
        self._reads: list[RecordedRead] = []
        self._bytes = 0
        self._closed = False
        self._lock = asyncio.Lock()

    @property
    def reads(self) -> tuple[RecordedRead, ...]:
        """Every read made so far, in order: the only reads the check may use."""
        return tuple(self._reads)

    @property
    def bytes_used(self) -> int:
        """``structuredContent`` bytes shown to the model so far."""
        return self._bytes

    def close(self) -> None:
        """Refuse every later read. Called when the question ends."""
        self._closed = True

    async def read(self, tool: str, args: dict[str, Any]) -> ReadOutcome:
        """Make one read, ``map`` or ``rows``, with the model's ``args``.

        Raises :class:`StreamStop` when the read ends the question.
        """
        async with self._lock:
            if self._closed:
                return ReadOutcome(read=None, refused="closed")
            if not _keys_fit(tool, args):
                return ReadOutcome(read=None, refused="arguments")
            if not _encodes(args):
                return ReadOutcome(read=None, refused="value")
            if len(self._reads) >= MAX_READS:
                return ReadOutcome(read=None, refused="limit")
            read = f"r{len(self._reads) + 1}"
            await self._send(_step(read, tool, args))
            answer = await self._client.call(PARTNER_TOOLS[tool], args)
            if answer.error is not None:
                self._reads.append(RecordedRead(read, tool, args, None))
                return ReadOutcome(read=read, error=answer.error)
            return self._keep(read, tool, args, answer.structured or {})

    def _keep(
        self, read: str, tool: str, args: dict[str, Any], structured: dict[str, Any]
    ) -> ReadOutcome:
        fits = _map_fits(structured) if tool == "map" else _rows_fit(structured, args)
        if not fits:
            raise StreamStop("unavailable", f"{tool} answer outside section 4")
        if tool == "rows" and (structured["station"], structured["id"]) != (
            args["station"],
            args["id"],
        ):
            self._reads.append(RecordedRead(read, tool, args, None))
            return ReadOutcome(read=read, refused="mismatch")
        if _oversize(tool, structured):
            self._reads.append(RecordedRead(read, tool, args, None))
            return ReadOutcome(read=read, refused="oversize")
        size = _compact_size(structured)
        if self._bytes + size > MAX_TOTAL_STRUCTURED_BYTES:
            self._reads.append(RecordedRead(read, tool, args, None))
            return ReadOutcome(read=read, refused="budget")
        self._bytes += size
        self._reads.append(RecordedRead(read, tool, args, structured))
        if tool == "rows":
            self._answered.append(
                {
                    "read": read,
                    "station": args["station"],
                    "dataset": args["id"],
                    "title": structured["title"],
                }
            )
        return ReadOutcome(read=read, result=structured)


# --- the answer event ---------------------------------------------------------------


def _row(result: Mapping[str, Any], ref: str | None) -> Mapping[str, Any]:
    for row in result.get("rows") or ():
        if isinstance(row, Mapping) and row.get("ref") == ref:
            return row
    raise ValueError("a cited row is not in its read")


def _as_of(row: Mapping[str, Any], column: Any) -> str | None:
    """The row's value in the table's ``as_of_column`` (§5.3), or ``None``.

    A dotted column is nested in the row (§4.2). A value reached through a
    list, or one that is not a non-blank string, is "nothing there".
    """
    if not isinstance(column, str):
        return None
    value: Any = row.get(column)
    if value is None and "." in column:
        value = row
        for part in column.split("."):
            value = value.get(part) if isinstance(value, Mapping) else None
    return value if isinstance(value, str) and value.strip() else None


def _given(result: Mapping[str, Any]) -> int:
    """§7's ``given``: the rows the read gave, or the sum of its counts."""
    if "counts" in result:
        return sum(int(entry["rows"]) for entry in result["counts"])
    return len(result["rows"])


def _source(fact: Fact, reads: Mapping[str, RecordedRead]) -> dict[str, Any]:
    read = reads.get(fact.read)
    if read is None or read.result is None:
        raise ValueError("a fact cites a read with nothing to cite")
    result = read.result
    if read.tool == "map":
        return {"read": read.id, "tool": "map", "now": result["now"]}
    ref: str | None = None
    as_of: str | None = None
    if fact.kind == "cell":
        row = _row(result, fact.row)
        ref = row["ref"]
        as_of = _as_of(row, result.get("as_of_column"))
    return {
        "read": read.id,
        "tool": "rows",
        "station": result["station"],
        "dataset": result["id"],
        "title": result["title"],
        "updated_at": result["updated_at"],
        "ref": ref,
        "as_of": as_of,
        "complete": result["complete"],
        "given": _given(result),
        "total": result["total"],
    }


def answer_event(statements: Sequence[Statement], reads: Sequence[RecordedRead]) -> dict[str, Any]:
    """§7's ``answer`` for statements that passed the check.

    Each statement's facts become its sources, no two alike, in the order
    the facts first name them. ``partial`` is true when any source is
    incomplete, except a source from a read the check marked exact for
    that statement (contract v2 §7: ``Statement.exact_reads``). Raises
    ``ValueError`` if a fact can't be traced to a recorded row, which a
    passed check rules out.
    """
    by_id = {read.id: read for read in reads}
    out = []
    for statement in statements:
        sources: list[dict[str, Any]] = []
        for fact in statement.facts:
            source = _source(fact, by_id)
            if source not in sources:
                sources.append(source)
        partial = any(
            source.get("complete") is False and source["read"] not in statement.exact_reads
            for source in sources
        )
        out.append({"text": statement.text, "partial": partial, "sources": sources})
    return {"type": "answer", "statements": out}
