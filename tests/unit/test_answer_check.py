# Copyright (c) 2026, 2027 John Carter. All rights reserved.
"""Unit tests for ``channel.partner_ask.answer_check`` (#656).

The answer check accepts or refuses a ``submit_answer`` call before
anything streams (contract v1 §7). Every read, row, table, project and
question here is made up: the made-up station is ``station-a``, its table
``table-a`` holds reviews, and the projects are ``project-a`` ("Project
Alpha") and ``project-b`` ("Project Beta").

Each rule has a passing and a failing case, plus regression cases for the
three trial failures the issue names: a review count called problems,
another project's rows, and an offer to look further.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

import pytest

from channel.partner_ask import answer_check as ac
from channel.partner_ask.answer_check import (
    CheckResult,
    Fact,
    Reason,
    RecordedRead,
    Statement,
    check_answer,
)
from channel.partner_ask.recorder import answer_event
from channel.partner_ask.swap import Project

NOW = "2027-01-04T09:30:00-05:00"
TODAY = "2027-01-04"
CLOCK = {"now": NOW, "today": TODAY, "weekday": "Monday", "time_zone": "Etc/GMT+5"}

PROJECTS = (
    Project(id="project-a", names=("Project Alpha",), stations=("station-a",)),
    Project(id="project-b", names=("Project Beta",), stations=("station-b",)),
)

ONE_A = {"scope": "one", "project": "project-a"}
BY_COLUMN = {"scope": "column", "column": "project"}


def ref(n: int) -> str:
    return f"station-a/table-a/{n}"


def row(n: int, **columns: Any) -> dict[str, Any]:
    return {"ref": ref(n), **columns}


REVIEWS = (
    row(1, title="Fix login", status="open", due="Mon 2027-01-11", score=6.5, project="project-a"),
    row(2, title="Update docs", status="open", due="Tue 2027-01-12", score=3, project="project-a"),
)


def map_read(read_id: str = "r1", **overrides: Any) -> RecordedRead:
    result: dict[str, Any] = {
        "v": 1,
        **CLOCK,
        "stations": [
            {"station": "station-a", "name": "Station A", "label": "A", "datasets": {}},
        ],
    }
    result.update(overrides)
    return RecordedRead(read_id, "map", {}, result)


_UNSET: Any = object()


def rows_read(
    read_id: str = "r2",
    rows: Any = REVIEWS,
    *,
    args: Any = None,
    row_is: Any = None,
    about: Any = None,
    total: Any = _UNSET,
    complete: Any = True,
    **extra: Any,
) -> RecordedRead:
    """A made-up ``dataset_rows`` answer (contract §4.2) with its arguments."""
    result: dict[str, Any] = {
        "v": 1,
        **CLOCK,
        "station": "station-a",
        "id": "table-a",
        "title": "Table A",
        "updated_at": "Mon 2027-01-04T09:00:00-05:00",
        "row_is": {"one": "review", "many": "reviews"} if row_is is None else row_is,
        "about": ONE_A if about is None else about,
        "as_of_column": None,
        "searched": 10,
        "total": len(rows) if total is _UNSET else total,
        "complete": complete,
        "rows": [dict(r) for r in rows] if isinstance(rows, (list, tuple)) else rows,
    }
    result.update(extra)
    if args is None:
        args = {"station": "station-a", "id": "table-a"}
    return RecordedRead(read_id, "rows", args, result)


def cell(read: str, n: int, column: str, value: Any) -> dict[str, Any]:
    return {"read": read, "kind": "cell", "row": ref(n), "column": column, "value": value}


def total(read: str, value: Any) -> dict[str, Any]:
    return {"read": read, "kind": "total", "value": value}


def count(read: str, key: Any, value: Any) -> dict[str, Any]:
    return {"read": read, "kind": "count", "key": key, "value": value}


def clock(read: str, field: str, value: Any) -> dict[str, Any]:
    return {"read": read, "kind": "clock", "field": field, "value": value}


def stmt(text: str, *facts: dict[str, Any], project: str | None = None) -> dict[str, Any]:
    return {"text": text, "project": project, "facts": list(facts)}


def check(
    *statements: Any,
    reads: Any = (),
    projects: Any = PROJECTS,
    hint: str | None = "station-a",
    question: str | None = None,
) -> CheckResult:
    return check_answer(
        {"statements": list(statements)}, list(reads), projects, hint, question=question
    )


def codes(result: CheckResult) -> list[str]:
    return [reason.code for reason in result.reasons]


def assert_ok(result: CheckResult) -> None:
    assert codes(result) == []
    assert result.ok is True
    assert result.statements != ()


def assert_only_count_in_text(result: CheckResult) -> None:
    """Every rule passes but #694's: a text statement may not cite a total or a
    count, or say a count in words. Only a count statement gives a count."""
    assert set(codes(result)) == {"count_in_text"}
    assert result.ok is False


def counted(facts: Any) -> bool:
    """The facts hold a total or a count: #694 refuses them in a text statement."""
    return any(isinstance(f, Mapping) and f.get("kind") in ("total", "count") for f in facts)


def assert_ok_unless_counted(result: CheckResult, facts: Any) -> None:
    """Every rule passes; a total or a count among the facts draws only
    count_in_text (#694), the one thing left to refuse."""
    if counted(facts):
        assert_only_count_in_text(result)
    else:
        assert_ok(result)


def assert_codes(result: CheckResult, *expected: str) -> None:
    assert codes(result) == list(expected)
    assert result.ok is False
    assert result.statements == ()


def assert_only(result: CheckResult, code: str) -> None:
    assert codes(result) == [code]
    assert result.ok is False
    assert result.statements == ()


def assert_never_exact(result: CheckResult, *reads: RecordedRead) -> None:
    """Accepted and partial, or refused: never accepted with partial false.
    Since #713 a text statement with an order word is refused outright."""
    if result.ok:
        assert result.statements[0].exact_reads == frozenset()
        assert _partial(result, *reads) == [True]
    else:
        assert {"order_in_text", "none_unsupported"} & set(codes(result))


R1 = map_read()
R2 = rows_read()

# --- the API ---------------------------------------------------------------------


def test_ok_answer_returns_parsed_statements() -> None:
    result = check(
        cstmt("r2", project="project-a"),
        stmt("The note is dated 2027-01-04.", clock("r1", "today", TODAY)),
        stmt("It is due Mon 2027-01-11.", cell("r2", 1, "due", "Mon 2027-01-11")),
        cstmt("r3", key="open"),
        reads=[
            R1,
            R2,
            rows_read(
                "r3",
                args={"station": "station-a", "id": "table-a", "count_by": "status"},
                counts=[{"value": "open", "rows": 2}],
            ),
        ],
    )
    assert_ok(result)
    # Count statements come back with the sentence code wrote (#694), each
    # marking its read exact (contract v2 §7 (a), #705).
    assert result.statements == (
        Statement(
            "There are 2 reviews.", "project-a", (Fact("r2", "total", 2),), frozenset({"r2"})
        ),
        Statement(
            "The note is dated 2027-01-04.", None, (Fact("r1", "clock", TODAY, field="today"),)
        ),
        Statement(
            "It is due Mon 2027-01-11.",
            None,
            (Fact("r2", "cell", "Mon 2027-01-11", row=ref(1), column="due"),),
        ),
        Statement(
            '2 reviews have status "open".',
            None,
            (Fact("r3", "count", 2, key="open"),),
            frozenset({"r3"}),
        ),
    )


def test_design_comment_example_passes() -> None:
    """The example in the design comment on #656, with made-up reads behind it."""
    filtered = {
        "station": "station-a",
        "id": "table-a",
        "where": [
            {"field": "project", "op": "=", "value": "project-a"},
            {"field": "status", "op": "=", "value": "open"},
        ],
    }
    r2 = rows_read("r2", args=filtered, about=BY_COLUMN)
    r3 = rows_read(
        "r3",
        [row(7, due="Mon 2027-01-11", project="project-a")],
        args={**filtered, "sort": ["due"]},
        about=BY_COLUMN,
    )
    result = check_answer(
        {
            "statements": [
                {
                    "text": "Two reviews are open for project-a.",
                    "project": "project-a",
                    "facts": [{"read": "r2", "kind": "total", "value": 2}],
                },
                {
                    "text": "It is due Mon 2027-01-11.",
                    "project": "project-a",
                    "facts": [cell("r3", 7, "due", "Mon 2027-01-11")],
                },
            ]
        },
        [R1, r2, r3],
        PROJECTS,
        "station-a",
    )
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(result)


def test_reason_message_names_positions_only() -> None:
    assert Reason("shape", None, None).message.startswith("The answer ")
    assert Reason("markup", 2, None).message.startswith("Statement 2 ")
    assert Reason("fact_mismatch", 2, 3).message.startswith("Statement 2, fact 3 ")
    for code in ac.REASON_CODES:
        message = Reason(code, 1, None).message
        assert message.endswith(".")
        assert message != Reason("not-a-code", 1, None).message


def test_every_reason_code_has_its_own_sentence() -> None:
    sentences = {Reason(code, None, None).message for code in ac.REASON_CODES}
    assert len(sentences) == len(ac.REASON_CODES) == 36


# --- shape -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "submission",
    [
        None,
        [],
        "statements",
        3,
        {},
        {"statements": None},
        {"statements": "text"},
        {"statements": {}},
        {"statements": []},
        {"statements": [stmt("Two reviews are open.", total("r2", 2))] * 9},
        {"statements": [{"text": "x"}] * 10_000},
    ],
)
def test_unusable_top_level_is_one_shape_reason(submission: Any) -> None:
    result = check_answer(submission, [R2], PROJECTS, None)
    assert result == CheckResult(False, (Reason("shape", None, None),), ())


def test_eight_statements_is_the_most() -> None:
    result = check(*[stmt("It is open.", cell("r2", 1, "status", "open"))] * 8, reads=[R2])
    assert_ok(result)
    assert len(result.statements) == 8


@pytest.mark.parametrize(
    "statement",
    [
        None,
        "Two reviews are open.",
        ["Two reviews are open."],
        {"project": None, "facts": [total("r2", 2)]},
        stmt("", total("r2", 2)),
        stmt("   ", total("r2", 2)),
        stmt("x" * 401, total("r2", 2)),
        stmt("Two reviews\nare open.", total("r2", 2)),
        stmt("Two reviews are open.\n", total("r2", 2)),
        stmt("Two reviews\u2028are open.", total("r2", 2)),
        stmt("Two reviews\tare open.", total("r2", 2)),
        stmt("Two reviews are open.\x00", total("r2", 2)),
        {"text": 7, "project": None, "facts": [total("r2", 2)]},
        {"text": "Two reviews are open.", "facts": [total("r2", 2)]},
        {"text": "Two reviews are open.", "project": 3, "facts": [total("r2", 2)]},
        {"text": "Two reviews are open.", "project": ["project-a"], "facts": [total("r2", 2)]},
        {"text": "Two reviews are open.", "project": None},
        {"text": "Two reviews are open.", "project": None, "facts": None},
        {"text": "Two reviews are open.", "project": None, "facts": total("r2", 2)},
        stmt("Two reviews are open."),
        stmt("Two reviews are open.", *[total("r2", 2)] * 17),
    ],
)
def test_statement_shape(statement: Any) -> None:
    result = check(statement, reads=[R2])
    text = statement.get("text") if isinstance(statement, dict) else None
    odd = {"\n": 0x0A, "\u2028": 0x2028, "\t": 0x09, "\x00": 0x00}
    named = tuple(code for char, code in odd.items() if isinstance(text, str) and char in text)
    assert result.reasons == (Reason("shape", 1, None, named),)


def test_text_of_exactly_400_characters_is_allowed() -> None:
    text = "Two reviews are open" + "." * 380
    assert len(text) == 400
    assert_only_count_in_text(check(stmt(text, total("r2", 2)), reads=[R2]))


def test_sixteen_facts_is_the_most() -> None:
    assert_only_count_in_text(
        check(stmt("Two reviews are open.", *[total("r2", 2)] * 16), reads=[R2])
    )


@pytest.mark.parametrize(
    "fact",
    [
        None,
        "r2",
        [total("r2", 2)],
        {"kind": "total", "value": 2},
        {"read": 2, "kind": "total", "value": 2},
        {"read": "r", "kind": "total", "value": 2},
        {"read": "R2", "kind": "total", "value": 2},
        {"read": "r2x", "kind": "total", "value": 2},
        {"read": "r٢", "kind": "total", "value": 2},
        {"read": "r2", "value": 2},
        {"read": "r2", "kind": "sum", "value": 2},
        {"read": "r2", "kind": ["total"], "value": 2},
        {"read": "r2", "kind": "total"},
        total("r2", "2"),
        total("r2", True),
        total("r2", None),
        total("r2", float("nan")),
        total("r2", float("inf")),
        total("r2", 10**5000),
        {"read": "r2", "kind": "count", "value": 2},
        count("r2", ["open"], 2),
        count("r2", {"k": "open"}, 2),
        count("r2", "open", False),
        {"read": "r2", "kind": "cell", "column": "due", "value": "x"},
        {"read": "r2", "kind": "cell", "row": "", "column": "due", "value": "x"},
        {"read": "r2", "kind": "cell", "row": ref(1), "value": "x"},
        {"read": "r2", "kind": "cell", "row": ref(1), "column": 4, "value": "x"},
        {"read": "r2", "kind": "cell", "row": ref(1), "column": "due"},
        {"read": "r1", "kind": "clock", "value": TODAY},
        clock("r1", "date", TODAY),
        clock("r1", ["today"], TODAY),  # type: ignore[arg-type]
        clock("r1", "today", 20270104),
    ],
)
def test_fact_shape(fact: Any) -> None:
    result = check(stmt("Two reviews are open.", total("r2", 2), fact), reads=[R1, R2])
    assert result.reasons == (Reason("shape", 1, 2),)


def test_shape_failure_in_one_statement_does_not_stop_the_others() -> None:
    result = check(
        stmt("Two reviews are open.", None),  # type: ignore[arg-type]
        stmt("Seven reviews are open.", total("r2", 2)),
        None,
        reads=[R2],
    )
    assert result.reasons == (
        Reason("shape", 1, 1),
        Reason("unlisted_number", 2, None),
        Reason("count_noun", 2, 1),
        Reason("count_in_text", 2, 1),
        Reason("shape", 3, None),
    )


def test_every_bad_fact_in_a_statement_is_reported() -> None:
    result = check(stmt("Two reviews are open.", None, total("r2", 2), "x"), reads=[R2])  # type: ignore[arg-type]
    assert result.reasons == (Reason("shape", 1, 1), Reason("shape", 1, 3))


# --- web addresses and markup ----------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Two reviews are open at https://example.test/a.",
        "Two reviews are open at HTTP://example.test.",
        "Two reviews are open at ftp://example.test.",
        "Two reviews are open at www.example.",
        "Two reviews are open, ask someone@example.test.",
        "Two reviews are open on project-a.dev today.",
        "Two reviews are open on table.io.",
        "Two reviews are open on example.co.uk.",
    ],
)
def test_web_address_is_refused(text: str) -> None:
    result = check(stmt(text, total("r2", 2)), reads=[R2])
    assert "web_address" in codes(result)


def test_text_without_web_address_passes() -> None:
    assert_ok(
        check(
            stmt(
                "Fix login is open, as of Mon 2027-01-11.",
                cell("r2", 1, "title", "Fix login"),
                cell("r2", 1, "status", "open"),
                cell("r2", 1, "due", "Mon 2027-01-11"),
            ),
            reads=[R2],
        )
    )


@pytest.mark.parametrize(
    "text",
    [
        "Two reviews are <b>open</b>.",
        "Two reviews are open </p>",
        "Two reviews are open <!-- x -->",
        "Two reviews are **open**.",
        "Two reviews are __open__.",
        "Two reviews are `open`.",
        "Two reviews are [open](x).",
        "# Two reviews are open.",
        "> Two reviews are open.",
        "- Two reviews are open.",
        "* Two reviews are open.",
        "+ Two reviews are open.",
        "1. Two reviews are open.",
        "  # Two reviews are open.",
    ],
)
def test_markup_is_refused(text: str) -> None:
    result = check(stmt(text, total("r2", 2)), reads=[R2])
    assert "markup" in codes(result)


def test_plain_symbols_are_not_markup() -> None:
    assert_only_count_in_text(
        check(stmt("Two reviews are open - and < due *.", total("r2", 2)), reads=[R2])
    )


# --- reads -----------------------------------------------------------------------


def test_unknown_read_is_refused() -> None:
    result = check(stmt("Two reviews are open.", total("r9", 2)), reads=[R1, R2])
    assert codes(result)[0] == "unknown_read"
    assert result.reasons[0] == Reason("unknown_read", 1, 1)


def test_known_read_passes() -> None:
    fact = cell("r2", 1, "title", "Fix login")
    assert_ok(check(stmt("Fix login is open.", fact), reads=[R1, R2]))


def test_failed_read_is_refused() -> None:
    failed = RecordedRead("r3", "rows", {"station": "station-a", "id": "table-a"}, None)
    result = check(stmt("Two reviews are open.", total("r3", 2)), reads=[R1, R2, failed])
    assert result.reasons[0] == Reason("read_failed", 1, 1)


def test_first_read_with_an_id_wins() -> None:
    later = rows_read("r2", total=9)
    assert_only_count_in_text(
        check(stmt("Two reviews are open.", total("r2", 2)), reads=[R2, later])
    )


@pytest.mark.parametrize(
    "fact",
    [
        total("r1", 2),
        count("r1", "open", 2),
        cell("r1", 1, "station", "station-a"),
    ],
)
def test_map_is_not_a_source(fact: dict[str, Any]) -> None:
    result = check(stmt("Two reviews are open.", fact), reads=[R1, R2])
    assert result.reasons[0] == Reason("map_not_source", 1, 1)


def test_map_clock_may_be_cited() -> None:
    assert_ok(
        check(
            stmt(
                "Today is Monday, 2027-01-04.",
                clock("r1", "weekday", "Monday"),
                clock("r1", "today", TODAY),
            ),
            reads=[R1],
        )
    )


# --- facts match their cell ------------------------------------------------------


@pytest.mark.parametrize(
    ("rows", "fact_value", "column"),
    [
        ([row(1, score=6.5)], 6.50, "score"),
        ([row(1, score=6.50)], 6.5, "score"),
        ([row(1, score=2)], 2.0, "score"),
        ([row(1, score=2.0)], 2, "score"),
        ([row(1, flag=True)], True, "flag"),
        ([row(1, note=None)], None, "note"),
        ([row(1, data={"name": "alpha"})], "alpha", "data.name"),
        ([row(1, data=[{"name": "alpha"}, {"name": "beta"}])], "beta", "data.name"),
        ([row(1, data=[[{"name": "alpha"}], {"name": "beta"}])], "alpha", "data.name"),
        ([row(1, tags=["red", "blue"])], "blue", "tags"),
        ([row(1, tags=["red", "blue"])], ["red", "blue"], "tags"),
        ([row(1, tags=["red", ""])], ["red", None], "tags"),
        ([row(1, data={"a": [1, 2]})], {"a": [1, 2.0]}, "data"),
        ([row(1, note="ok")], "ok", "note"),
    ],
)
def test_cell_fact_matches(rows: list[dict[str, Any]], fact_value: Any, column: str) -> None:
    read = rows_read("r2", rows)
    assert_ok(check(stmt("It matches.", cell("r2", 1, column, fact_value)), reads=[read]))


@pytest.mark.parametrize(
    ("rows", "fact_value", "column"),
    [
        ([row(1, score=6.5)], 6.6, "score"),
        ([row(1, note="")], None, "note"),
        ([row(1)], None, "note"),
        ([row(1, data=[{"name": "alpha"}, {"other": 1}])], None, "data.name"),
        ([row(1, data="flat")], None, "data.name"),
        ([row(1, score=1)], True, "score"),
        ([row(1, flag=True)], 1, "flag"),
        ([row(1, flag=True)], False, "flag"),
        ([row(1, score=3)], "3", "score"),
        ([row(1, score="3")], 3, "score"),
        ([row(1, note="ok")], "OK", "note"),
        ([row(1, note="ok")], None, "note"),
        ([row(1, note=None)], "", "note"),
        ([row(1, tags=["red", None])], ["red", ""], "tags"),
        ([row(1, note=None)], 0, "note"),
        ([row(1, data={"name": "alpha"})], "beta", "data.name"),
        ([row(1, data={"name": "alpha"})], {"name": "alpha", "x": 1}, "data"),
        ([row(1, data={"name": "alpha"})], {"other": "alpha"}, "data"),
        ([row(1, tags=["red", "blue"])], ["blue", "red"], "tags"),
        ([row(1, tags=["red", "blue"])], ["red"], "tags"),
        ([row(1, tags=["red"])], {"0": "red"}, "tags"),
        ([row(1, score=float("nan"))], 1, "score"),
        ([row(2, note="ok")], "ok", "note"),
        ([row(1, note=object())], "ok", "note"),
    ],
)
def test_cell_fact_mismatch(rows: list[dict[str, Any]], fact_value: Any, column: str) -> None:
    read = rows_read("r2", rows)
    result = check(stmt("It differs.", cell("r2", 1, column, fact_value)), reads=[read])
    assert result.reasons[0] == Reason("fact_mismatch", 1, 1)


@pytest.mark.parametrize(
    "result",
    [
        ["not", "a", "mapping"],
        {"rows": "not a list"},
        {"rows": [None, 3, "x", ["ref"]]},
        {"rows": [{"no": "ref"}]},
        {},
    ],
)
def test_odd_rows_cannot_be_matched(result: Any) -> None:
    read = RecordedRead("r2", "rows", {}, result)
    checked = check(stmt("It differs.", cell("r2", 1, "note", "ok")), reads=[read])
    assert checked.reasons[0] == Reason("fact_mismatch", 1, 1)


@pytest.mark.parametrize(
    ("value", "stored", "ok"),
    [
        (2, 2, True),
        (2.0, 2, True),
        (3, 2, False),
        (2, True, False),
        (2, "2", False),
        (2, None, False),
    ],
)
def test_total_fact(value: Any, stored: Any, ok: bool) -> None:
    read = rows_read("r2", total=stored)
    text = "Two reviews are open." if value == 2 else "Three reviews are open."
    result = check(stmt(text, total("r2", value)), reads=[read])
    assert ("fact_mismatch" not in codes(result)) is ok


COUNTED = rows_read(
    "r2",
    args={"station": "station-a", "id": "table-a", "count_by": "status"},
    counts=[
        {"value": "open", "rows": 2},
        {"value": None, "rows": 3},
        {"value": 5, "rows": 4},
        {"rows": 6},
        "odd",
    ],
)


@pytest.mark.parametrize(
    ("key", "value", "ok"),
    [
        ("open", 2, True),
        ("open", 2.0, True),
        (None, 3, True),
        (5, 4, True),
        (5.0, 4, True),
        ("open", 3, False),
        ("closed", 2, False),
        ("", 3, False),
        ("5", 4, False),
        (None, 6, False),
    ],
)
def test_count_fact(key: Any, value: Any, ok: bool) -> None:
    words = {2: "Two", 3: "Three", 4: "Four", 6: "Six"}
    text = f"{words[int(value)]} reviews are open."
    result = check(stmt(text, count("r2", key, value)), reads=[COUNTED])
    assert ("fact_mismatch" not in codes(result)) is ok


def test_count_fact_without_counts_list_cannot_be_matched() -> None:
    read = rows_read("r2", counts="odd")
    result = check(stmt("Two reviews are open.", count("r2", "open", 2)), reads=[read])
    assert result.reasons[0] == Reason("fact_mismatch", 1, 1)


@pytest.mark.parametrize(
    ("fact", "ok"),
    [
        (clock("r1", "now", NOW), True),
        (clock("r1", "today", TODAY), True),
        (clock("r1", "weekday", "Monday"), True),
        (clock("r1", "weekday", "monday"), False),
        (clock("r1", "today", "2027-01-05"), False),
    ],
)
def test_clock_fact(fact: dict[str, Any], ok: bool) -> None:
    result = check(stmt("It is so.", fact), reads=[R1])
    assert ("fact_mismatch" not in codes(result)) is ok


def test_clock_missing_from_read_cannot_be_matched() -> None:
    read = map_read(today=None)
    result = check(stmt("It is so.", clock("r1", "today", TODAY)), reads=[read])
    assert result.reasons[0] == Reason("fact_mismatch", 1, 1)


# --- nothing unlisted: numbers ---------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Its score is 6.50.",
        "Its score is 6.5, out of ten reviews.",
    ],
)
def test_listed_number_passes(text: str) -> None:
    result = check(
        stmt(text, cell("r2", 1, "score", 6.5), total("r3", 10)),
        reads=[R2, rows_read("r3", total=10)],
    )
    assert "unlisted_number" not in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "Its score is 7.",
        "Its score is seven.",
        "Its score is 6.",
        "Its score is 65%.",
        "Its score is 6.5 and 1,234.",
        "It has one review open.",
    ],
)
def test_unlisted_number_is_refused(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "score", 6.5)), reads=[R2])
    assert codes(result)[0] == "unlisted_number"


def test_number_formatting_may_change() -> None:
    read = rows_read("r2", [row(1, size=1234, share="45%")])
    result = check(
        stmt(
            "It holds 1,234 items and 45% of them.",
            cell("r2", 1, "size", 1234),
            cell("r2", 1, "share", "45%"),
        ),
        reads=[read],
    )
    assert_ok(result)


@pytest.mark.parametrize(
    "text",
    [
        "It closes at 9:30.",
        "The next one opens.",
        "It is due 2027-01-11.",
    ],
)
def test_tokens_that_are_not_numbers(text: str) -> None:
    read = rows_read("r2", [row(1, at="Mon 2027-01-11T09:30:00-05:00", due="Mon 2027-01-11")])
    result = check(
        stmt(
            text,
            cell("r2", 1, "at", "Mon 2027-01-11T09:30:00-05:00"),
            cell("r2", 1, "due", "Mon 2027-01-11"),
        ),
        reads=[read],
    )
    assert "unlisted_number" not in codes(result)


def test_numbers_inside_listed_text_are_listed() -> None:
    # "one note", not "one review": a number before the row word is a count (#694).
    read = rows_read("r2", [row(1, title="Fix 3 bugs in 2 days, and one note")])
    result = check(
        stmt(
            "It is to fix 3 bugs in two days and one note.",
            cell("r2", 1, "title", "Fix 3 bugs in 2 days, and one note"),
        ),
        reads=[read],
    )
    assert_ok(result)


def test_numbers_inside_listed_list_elements_are_listed() -> None:
    read = rows_read("r2", [row(1, sizes=[4, "size 5"])])
    result = check(stmt("Sizes are 4 and 5.", cell("r2", 1, "sizes", [4, "size 5"])), reads=[read])
    assert_ok(result)


def test_numeric_count_key_is_listed() -> None:
    read = rows_read(
        "r2",
        args={"station": "station-a", "id": "table-a", "count_by": "score"},
        counts=[{"value": 5, "rows": 2}],
    )
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(check(stmt("Two reviews score 5.", count("r2", 5, 2)), reads=[read]))


def test_bool_fact_value_is_not_a_number() -> None:
    read = rows_read("r2", [row(1, flag=True)])
    result = check(stmt("Its flag is 1.", cell("r2", 1, "flag", True)), reads=[read])
    assert codes(result) == ["unlisted_number"]


def test_quoted_text_is_not_scanned_for_numbers_dates_or_names() -> None:
    read = rows_read("r2", [row(1, title="Gamma 9 on 2027-03-01")])
    result = check(
        stmt(
            'It is titled "Gamma 9 on 2027-03-01".', cell("r2", 1, "title", "Gamma 9 on 2027-03-01")
        ),
        reads=[read],
    )
    assert_ok(result)


def test_unlisted_one_is_refused_only_before_a_row_noun() -> None:
    read = rows_read("r2", [row(1, status="open")])
    result = check(stmt("Only one review is open.", cell("r2", 1, "status", "open")), reads=[read])
    # "Only one" is also a claim about the other rows.
    assert codes(result) == ["unlisted_number", "none_unsupported", "count_in_text"]
    result = check(
        stmt("Only one open review is late.", cell("r2", 1, "status", "open")), reads=[read]
    )
    assert codes(result) == ["unlisted_number", "none_unsupported", "count_in_text"]
    assert_ok(check(stmt("This one is open.", cell("r2", 1, "status", "open")), reads=[read]))


def test_text_with_no_words_at_all() -> None:
    assert_ok(check(stmt("?!", clock("r1", "today", TODAY)), reads=[R1]))


def test_word_search_form_words_are_not_scanned() -> None:
    read = rows_read(
        "r2", [], args={"station": "station-a", "id": "table-a", "text": "Gamma 9 2027-03-01"}
    )
    result = check(
        stmt('I found no row that says "Gamma 9 2027-03-01".', total("r2", 0)), reads=[read]
    )
    assert_only_count_in_text(result)


# --- nothing unlisted: dates and times -------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "It is due Mon 2027-01-11.",
        "It is due 2027-01-11 at 9:30.",
        "It is due 2027-01-11 at 09:30.",
        "It is due 2027-01-11T09:30.",
        "It is due 2027-01-11T09:30:00-05:00.",
    ],
)
def test_listed_date_or_time_passes(text: str) -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-11T09:30:00-05:00")])
    result = check(stmt(text, cell("r2", 1, "due", "Mon 2027-01-11T09:30:00-05:00")), reads=[read])
    assert_ok(result)


@pytest.mark.parametrize(
    "text",
    [
        "It is due 2027-01-12.",
        "It is due 2027-01-11 at 10:30.",
        "It is due 2027-01-11 at 9:31.",
        "It is due 2027-01-11 at 9:30:15.",
    ],
)
def test_unlisted_date_or_time_is_refused(text: str) -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-11T09:30:00-05:00")])
    result = check(stmt(text, cell("r2", 1, "due", "Mon 2027-01-11T09:30:00-05:00")), reads=[read])
    assert codes(result) == ["unlisted_date"]


def test_time_does_not_match_inside_a_longer_hour() -> None:
    read = rows_read("r2", [row(1, at="19:30")])
    result = check(stmt("It starts at 9:30.", cell("r2", 1, "at", "19:30")), reads=[read])
    assert codes(result) == ["unlisted_date"]


def test_time_with_leading_zero_matches_a_listed_short_hour() -> None:
    read = rows_read("r2", [row(1, at="9:30")])
    assert_ok(check(stmt("It starts at 09:30.", cell("r2", 1, "at", "9:30")), reads=[read]))


def test_cited_clock_lists_its_date() -> None:
    result = check(stmt("The date is 2027-01-04.", clock("r1", "now", NOW)), reads=[R1])
    assert_ok(result)


# --- nothing unlisted: names -----------------------------------------------------


def test_unlisted_name_is_refused() -> None:
    result = check(
        stmt("It is assigned to Gamma.", cell("r2", 1, "title", "Fix login")), reads=[R2]
    )
    assert codes(result) == ["unlisted_name"]


@pytest.mark.parametrize(
    "text",
    [
        "Its title is Fix login.",
        "Its title is FIX login.",
        "It is in Table A.",
        "It is Gamma's review.",
        "It is Gamma’s review.",
        "It is open. Then Gamma closes it.",
        'It says "fix login." Then it is done.',
        "It is open! Then it is done? Yes it is.",
        "It is open, and I'm sure, and I think so.",
        "It is open for Project Alpha.",
        "It is open for This App.",
        "It is due Monday, Mon 2027-01-11.",
        "There are Two open.",
    ],
)
def test_listed_or_exempt_names_pass(text: str) -> None:
    read = rows_read("r2", [row(1, title="Fix login", owner="Gamma", due="Mon 2027-01-11")])
    result = check(
        stmt(
            text,
            cell("r2", 1, "title", "Fix login"),
            cell("r2", 1, "owner", "Gamma"),
            cell("r2", 1, "due", "Mon 2027-01-11"),
            project="project-a",
        ),
        reads=[read],
    )
    assert "unlisted_name" not in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "It is due Tuesday.",
        "It is assigned to Gam.",
        "It is assigned to Gammas.",
        "It, Gamma, Delta.",
    ],
)
def test_names_must_match_whole_words(text: str) -> None:
    read = rows_read("r2", [row(1, owner="Gamma", due="Mon 2027-01-11")])
    result = check(
        stmt(text, cell("r2", 1, "owner", "Gamma"), cell("r2", 1, "due", "Mon 2027-01-11")),
        reads=[read],
    )
    assert codes(result) == ["unlisted_name"]


def test_weekday_matches_a_clock_weekday_fact() -> None:
    assert_ok(check(stmt("It is Monday.", clock("r1", "weekday", "Monday")), reads=[R1]))
    result = check(stmt("It is Monday.", clock("r1", "today", TODAY)), reads=[R1])
    assert codes(result) == ["unlisted_name"]


def test_weekday_abbreviation_must_be_a_whole_word() -> None:
    read = rows_read("r2", [row(1, note="Monitor it")])
    result = check(stmt("It is Monday.", cell("r2", 1, "note", "Monitor it")), reads=[read])
    assert codes(result) == ["unlisted_name"]


def test_names_in_a_count_key_are_listed() -> None:
    read = rows_read(
        "r2",
        args={"station": "station-a", "id": "table-a", "count_by": "owner"},
        counts=[{"value": "Gamma", "rows": 2}],
    )
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(
        check(stmt("Two reviews are for Gamma.", count("r2", "Gamma", 2)), reads=[read])
    )


def test_title_of_an_uncited_read_does_not_list_a_name() -> None:
    other = rows_read("r3", title="Gamma")
    result = check(stmt("Two reviews are in Gamma.", total("r2", 2)), reads=[R2, other])
    assert codes(result) == ["unlisted_name", "count_in_text"]


# --- nothing unlisted: quotes ----------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        'It is titled "Fix login".',
        'It is titled "fix   LOGIN".',
        "It is titled “Fix login”.",
        "It is titled ‘login’.",
    ],
)
def test_listed_quote_passes(text: str) -> None:
    read = rows_read("r2", [row(1, title="Fix  login")])
    assert_ok(check(stmt(text, cell("r2", 1, "title", "Fix  login")), reads=[read]))


@pytest.mark.parametrize(
    "text",
    [
        'It is titled "Fix logout".',
        "It is titled “Fix the login”.",
        "It is titled ‘logout’.",
    ],
)
def test_unlisted_quote_is_refused(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "title", "Fix login")), reads=[R2])
    assert codes(result) == ["unlisted_quote"]


def test_quote_needs_a_listed_text_value() -> None:
    result = check(stmt('Two reviews say "fix".', total("r2", 2)), reads=[R2])
    assert codes(result) == ["unlisted_quote", "count_in_text"]


# --- counts are named for rows ---------------------------------------------------


def test_regression_review_count_called_problems() -> None:
    """Trial failure 1: a count of reviews presented as a count of problems."""
    read = rows_read("r2", total=3)
    result = check(stmt("3 problems were found.", total("r2", 3)), reads=[read])
    assert_codes(result, "count_noun", "count_in_text")
    assert result.reasons == (Reason("count_noun", 1, 1), Reason("count_in_text", 1, 1))


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("3 reviews were found.", 3),
        ("Three open reviews were found.", 3),
        ("There is one review.", 1),
        ("There is 1 open review.", 1),
        ("There are no reviews.", 0),
        ("There are no open reviews.", 0),
        ("Zero reviews are open.", 0),
        ("0 reviews are open.", 0),
        ("1,200 reviews are open.", 1200),
    ],
)
def test_count_named_for_rows_passes(text: str, value: int) -> None:
    where = {
        "station": "station-a",
        "id": "table-a",
        "where": [{"field": "status", "op": "=", "value": "open"}],
    }
    read = rows_read("r2", args=where, total=value)
    result = check(stmt(text, total("r2", value)), reads=[read])
    assert "count_noun" not in codes(result)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("3 problems were found.", 3),
        ("There is one problem.", 1),
        ("There is 1 reviews.", 1),
        ("There are 2 review.", 2),
        ("None are open reviews.", 0),
        ("Nothing is open.", 0),
        ("Reviews are open.", 3),
        ("3 of the reviews are open.", 3),
        ("There are 3 and then 3 reviews.", 3),
    ],
)
def test_count_not_named_for_rows_is_refused(text: str, value: int) -> None:
    where = {
        "station": "station-a",
        "id": "table-a",
        "where": [{"field": "status", "op": "=", "value": "open"}],
    }
    read = rows_read("r2", args=where, total=value)
    result = check(stmt(text, total("r2", value)), reads=[read])
    assert "count_noun" in codes(result)


def test_count_fact_is_named_for_rows_too() -> None:
    assert "count_noun" in codes(
        check(stmt("Two problems are open.", count("r2", "open", 2)), reads=[COUNTED])
    )
    assert_only_count_in_text(
        check(stmt("Two reviews are open.", count("r2", "open", 2)), reads=[COUNTED])
    )


def test_multi_word_row_noun() -> None:
    read = rows_read("r2", total=2, row_is={"one": "work item", "many": "work items"})
    assert_only_count_in_text(
        check(stmt("Two open work items are left.", total("r2", 2)), reads=[read])
    )
    result = check(stmt("Two open work tasks are left.", total("r2", 2)), reads=[read])
    assert codes(result) == ["count_noun", "count_in_text"]


@pytest.mark.parametrize(
    "row_is",
    [
        "reviews",
        {"one": "review"},
        {"one": "review", "many": 3},
        {"one": "review", "many": "..."},
    ],
)
def test_odd_row_is_cannot_name_a_count(row_is: Any) -> None:
    read = rows_read("r2", row_is=row_is, total=2)
    result = check(stmt("Two reviews are open.", total("r2", 2)), reads=[read])
    assert codes(result) == ["count_noun", "count_in_text"]


def test_count_from_unusable_read_is_not_named() -> None:
    result = check(stmt("Two reviews are open.", total("r9", 2)), reads=[R2])
    assert codes(result) == ["unknown_read", "count_noun", "count_in_text"]


# --- at least --------------------------------------------------------------------


def test_not_compared_needs_at_least() -> None:
    read = rows_read("r2", total=2, not_compared=4)
    result = check(stmt("Two reviews are open.", total("r2", 2)), reads=[read])
    assert result.reasons == (Reason("at_least", 1, 1), Reason("count_in_text", 1, 1))
    assert_only_count_in_text(
        check(stmt("At least two reviews are open.", total("r2", 2)), reads=[read])
    )
    assert_only_count_in_text(
        check(stmt("There are at least 2 reviews open.", total("r2", 2)), reads=[read])
    )


def test_at_least_must_come_right_before_the_number() -> None:
    read = rows_read("r2", total=2, not_compared=4)
    result = check(stmt("At least, two reviews are open.", total("r2", 2)), reads=[read])
    assert_only_count_in_text(result)  # the comma is not a word
    result = check(stmt("Two reviews, at least, are open.", total("r2", 2)), reads=[read])
    assert codes(result) == ["at_least", "count_in_text"]


def test_not_compared_zero_is_absent() -> None:
    read = rows_read("r2", total=2, not_compared=0)
    assert_only_count_in_text(check(stmt("Two reviews are open.", total("r2", 2)), reads=[read]))


# --- none ------------------------------------------------------------------------

WHERE_OPEN = {
    "station": "station-a",
    "id": "table-a",
    "where": [{"field": "status", "op": "=", "value": "open"}],
}


@pytest.mark.parametrize(
    "text",
    [
        "There are no open reviews.",
        "No reviews are open.",
        "Zero reviews are open.",
        "There are no reviews, and there aren't any open reviews.",
        "There were no reviews, nothing open: 0 reviews.",
    ],
)
def test_supported_none_passes(text: str) -> None:
    read = rows_read("r2", [], args=WHERE_OPEN)
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(check(stmt(text, total("r2", 0)), reads=[read]))


@pytest.mark.parametrize(
    "read",
    [
        rows_read("r2", [], args={"station": "station-a", "id": "table-a"}),
        rows_read("r2", [], args={"station": "station-a", "id": "table-a", "where": []}),
        rows_read("r2", [], args={"station": "station-a", "id": "table-a", "where": "x"}),
        rows_read("r2", [], args="odd"),
        rows_read("r2", [], args=WHERE_OPEN, not_compared=2),
        rows_read("r2", [], args=WHERE_OPEN, empty_columns=["status"]),
    ],
)
def test_none_from_unfiltered_or_uncompared_read_is_refused(read: RecordedRead) -> None:
    text = (
        "At least no reviews are open."
        if read.result and "not_compared" in read.result
        else ("No reviews are open.")
    )
    result = check(stmt(text, total("r2", 0)), reads=[read])
    assert codes(result) == ["none_unsupported", "count_in_text"]


def test_none_without_a_zero_total_is_refused() -> None:
    read = rows_read("r2", [row(1, status="open", note=None)], args=WHERE_OPEN)
    result = check(stmt("It has no note.", cell("r2", 1, "note", None)), reads=[read])
    assert codes(result) == ["none_unsupported"]


@pytest.mark.parametrize(
    "text",
    [
        "Nothing is late.",
        "There isn't any note.",
        "There weren't any notes.",
        "There is not any note.",
        "There are none.",
        "There were no notes.",
        "It has zero notes.",
    ],
)
def test_none_trigger_words(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "status", "open")), reads=[R2])
    assert codes(result) == ["none_unsupported"]


@pytest.mark.parametrize(
    ("text", "refused"),
    [
        # Bounds said with "no", and "not": claims of none since #707.
        ("It is due no later than Mon 2027-01-11.", True),
        ("It has no more than 6.5 points.", True),
        ("It has no less than 6.5 points.", True),
        ("It is not anything.", True),
        # "non" opening a word negates it (review of #707).
        ("It is a nonevent.", True),
        ("It is a nomination.", False),
    ],
)
def test_no_that_is_not_none(text: str, refused: bool) -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-11", score=6.5, title="No login")])
    result = check(
        stmt(
            text,
            cell("r2", 1, "due", "Mon 2027-01-11"),
            cell("r2", 1, "score", 6.5),
            cell("r2", 1, "title", "No login"),
        ),
        reads=[read],
    )
    assert ("none_unsupported" in codes(result)) is refused


# --- none after a word search ----------------------------------------------------

TEXT_SEARCH = {"station": "station-a", "id": "table-a", "text": "fix  Logout"}


@pytest.mark.parametrize(
    "text",
    [
        'I found no row that says "fix logout".',
        'I found no row that says "Fix Logout"',
        "I found no row that says “fix   logout”.",
        '  i found  no row that says "fix logout" . ',
    ],
)
def test_word_search_none_form_passes(text: str) -> None:
    read = rows_read("r2", [], args=TEXT_SEARCH)
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(check(stmt(text, total("r2", 0)), reads=[read]))


@pytest.mark.parametrize(
    "text",
    [
        "There are no reviews that say fix logout.",
        "0 reviews say fix logout.",
        'I found no row that says "fix login".',
        'I found no row that says "fix logout" today.',
        'I found no rows that say "fix logout".',
    ],
)
def test_other_wording_after_a_word_search_is_refused(text: str) -> None:
    read = rows_read("r2", [], args=TEXT_SEARCH)
    result = check(stmt(text, total("r2", 0)), reads=[read])
    assert "word_search_none" in codes(result)


def test_word_search_form_without_a_word_search_is_unsupported() -> None:
    read = rows_read("r2", [], args=WHERE_OPEN)
    result = check(stmt('I found no row that says "fix logout".', total("r2", 0)), reads=[read])
    assert codes(result) == ["none_unsupported", "count_in_text"]


def test_word_search_form_with_where_too_is_a_filtered_read() -> None:
    read = rows_read("r2", [], args={**WHERE_OPEN, "text": "fix logout"})
    assert_only_count_in_text(check(stmt("No reviews are open.", total("r2", 0)), reads=[read]))


@pytest.mark.parametrize("words", ["", "   ", 7])
def test_blank_or_odd_search_text_is_not_a_word_search(words: Any) -> None:
    read = rows_read("r2", [], args={"station": "station-a", "id": "table-a", "text": words})
    result = check(stmt('I found no row that says "".', total("r2", 0)), reads=[read])
    assert codes(result) == ["none_unsupported", "count_in_text"]


# --- superlatives ----------------------------------------------------------------


def _sorted(sort: Any, **extra: Any) -> RecordedRead:
    return rows_read("r2", args={"station": "station-a", "id": "table-a", "sort": sort}, **extra)


@pytest.mark.parametrize(
    ("text", "sort"),
    [
        ("The next review is due Mon 2027-01-11.", ["due"]),
        ("The earliest is due Mon 2027-01-11.", ["due", "-score"]),
        ("The latest is due Mon 2027-01-11.", ["-due"]),
        ("The most recent is due Mon 2027-01-11.", ["-due"]),
    ],
)
def test_supported_superlative_passes(text: str, sort: list[str]) -> None:
    # #713: an order word in text is refused even on a sorted read's first
    # row; an order statement says it.
    result = check(stmt(text, cell("r2", 1, "due", "Mon 2027-01-11")), reads=[_sorted(sort)])
    assert_only(result, "order_in_text")


@pytest.mark.parametrize(
    ("text", "read", "row_n", "value"),
    [
        ("The next is due Mon 2027-01-11.", _sorted(["-due"]), 1, "Mon 2027-01-11"),
        ("The latest is due Mon 2027-01-11.", _sorted(["due"]), 1, "Mon 2027-01-11"),
        ("The next is due Mon 2027-01-11.", _sorted(["score"]), 1, "Mon 2027-01-11"),
        ("The next is due Tue 2027-01-12.", _sorted(["due"]), 2, "Tue 2027-01-12"),
        ("The next is due Mon 2027-01-11.", _sorted(["due"], not_ordered=1), 1, "Mon 2027-01-11"),
        ("The next is due Mon 2027-01-11.", R2, 1, "Mon 2027-01-11"),
        ("The next is due Mon 2027-01-11.", _sorted([]), 1, "Mon 2027-01-11"),
        ("The next is due Mon 2027-01-11.", _sorted("due"), 1, "Mon 2027-01-11"),
        ("The next is due Mon 2027-01-11.", _sorted([3]), 1, "Mon 2027-01-11"),
        ("The highest is due Mon 2027-01-11.", _sorted(["due"]), 1, "Mon 2027-01-11"),
        ("The smallest is due Mon 2027-01-11.", _sorted(["-due"]), 1, "Mon 2027-01-11"),
    ],
)
def test_unsupported_superlative_is_refused(
    text: str, read: RecordedRead, row_n: int, value: str
) -> None:
    result = check(stmt(text, cell("r2", row_n, "due", value)), reads=[read])
    assert codes(result) == ["order_in_text"]


def test_superlative_needs_a_cell_fact() -> None:
    result = check(stmt("The latest two reviews are open.", total("r2", 2)), reads=[R2])
    assert codes(result) == ["order_in_text", "count_in_text"]


def test_superlative_on_a_read_without_rows() -> None:
    read = _sorted(["due"], rows=[])
    result = check(
        stmt("The next is due Mon 2027-01-11.", cell("r2", 1, "due", "Mon 2027-01-11")),
        reads=[read],
    )
    assert codes(result) == ["fact_mismatch", "order_in_text"]


def test_both_directions_need_their_own_support() -> None:
    asc = _sorted(["due"])
    desc = rows_read(
        "r3",
        args={"station": "station-a", "id": "table-a", "sort": ["-due"]},
        rows=[REVIEWS[1], REVIEWS[0]],
    )
    text = "The earliest is due Mon 2027-01-11 and the latest Tue 2027-01-12."
    facts = (cell("r2", 1, "due", "Mon 2027-01-11"), cell("r3", 2, "due", "Tue 2027-01-12"))
    # #713: order words in text are refused whatever supports them.
    assert_only(check(stmt(text, *facts), reads=[asc, desc]), "order_in_text")
    result = check(
        stmt("The earliest is due Mon 2027-01-11, and the latest is too.", facts[0]),
        reads=[asc],
    )
    assert codes(result) == ["order_in_text"]


# --- today / tomorrow / yesterday ------------------------------------------------


@pytest.mark.parametrize(
    ("text", "due"),
    [
        ("It is due today.", "Mon 2027-01-04"),
        ("It is due tomorrow.", "Tue 2027-01-05"),
        ("It was due yesterday.", "Sun 2027-01-03"),
        ("It was due yesterday or today.", ["Sun 2027-01-03", "Mon 2027-01-04"]),
    ],
)
def test_relative_day_fits_the_clock(text: str, due: Any) -> None:
    read = rows_read("r2", [row(1, due=due)])
    assert_ok(check(stmt(text, cell("r2", 1, "due", due)), reads=[read]))


def test_clock_date_counts_when_no_row_date_is_listed() -> None:
    assert_ok(check(stmt("It is today.", clock("r1", "today", TODAY)), reads=[R1]))
    assert_ok(check(stmt("It is today.", clock("r1", "now", NOW)), reads=[R1]))
    result = check(stmt("It is today.", clock("r1", "weekday", "Monday")), reads=[R1])
    assert codes(result) == ["relative_day"]


@pytest.mark.parametrize(
    ("text", "due", "clock_today"),
    [
        ("It is due today.", "Tue 2027-01-05", TODAY),
        ("It is due tomorrow.", "Mon 2027-01-04", TODAY),
        ("It was due yesterday.", "Mon 2027-01-04", TODAY),
        ("It is due today.", "Mon 2027-01-04", "soon"),
        ("It is due today.", "Mon 2027-01-04", "2027-13-04"),
        ("It is due today.", "Mon 2027-01-04", None),
        ("It is due today.", "Mon 2027-02-30", "2027-02-30"),
        ("It is due today.", "Mon 2027-02-30", TODAY),
        ("It is due today.", "nothing dated", TODAY),
    ],
)
def test_relative_day_that_does_not_fit_is_refused(text: str, due: str, clock_today: Any) -> None:
    read = rows_read("r2", [row(1, due=due)], today=clock_today)
    result = check(stmt(text, cell("r2", 1, "due", due)), reads=[read])
    assert "relative_day" in codes(result)


def test_relative_day_far_from_today_does_not_overflow() -> None:
    read = rows_read("r2", [row(1, due="Mon 0001-01-01")], today="9999-12-31")
    result = check(
        stmt("It is due tomorrow.", cell("r2", 1, "due", "Mon 0001-01-01")), reads=[read]
    )
    assert codes(result) == ["relative_day"]


def test_relative_day_ignores_facts_on_unusable_reads() -> None:
    result = check(stmt("It is due today.", clock("r9", "today", TODAY)), reads=[R1])
    assert codes(result) == ["unknown_read", "relative_day"]


# --- left-out numbers ------------------------------------------------------------

LEFT_OUT = rows_read(
    "r2", [row(1, note="Call [number left out] first", data={"tel": "[number left out]"})]
)


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        (
            "The note asks for a call; the number was left out.",
            cell("r2", 1, "note", "Call [number left out] first"),
        ),
        ("Its number was Left Out.", cell("r2", 1, "data.tel", "[number left out]")),
    ],
)
def test_left_out_said_passes(text: str, fact: dict[str, Any]) -> None:
    assert_ok(check(stmt(text, fact), reads=[LEFT_OUT]))


@pytest.mark.parametrize(
    "text",
    [
        "The note asks for a call.",
        "The number was left out: 555 0100 123.",
        "The number was left out: (555) 010-0123.",
        "The number was left out: +1 555.010.0123.",
    ],
)
def test_left_out_number_is_refused(text: str) -> None:
    result = check(
        stmt(text, cell("r2", 1, "note", "Call [number left out] first")), reads=[LEFT_OUT]
    )
    assert "left_out_number" in codes(result)


def test_short_digit_runs_are_not_a_left_out_number() -> None:
    read = rows_read("r2", [row(1, note="Call [number left out] in 2 days", size=123456)])
    result = check(
        stmt(
            "The number was left out; call in 2 days, 123456.",
            cell("r2", 1, "note", "Call [number left out] in 2 days"),
            cell("r2", 1, "size", 123456),
        ),
        reads=[read],
    )
    assert_ok(result)


def test_left_out_marker_in_the_fact_alone_does_not_count() -> None:
    """The marker is looked for in the read's own cell, as stored."""
    read = rows_read("r2", [row(1, note="Call first")])
    result = check(
        stmt("Call first.", cell("r2", 1, "note", "Call [number left out] first")), reads=[read]
    )
    assert codes(result) == ["fact_mismatch"]


# --- all / every -----------------------------------------------------------------


def test_all_about_an_incomplete_read_is_refused_even_with_its_total() -> None:
    """Round 3 (B5): a total no longer supports "all"; only a filtered zero does."""
    read = rows_read("r2", total=5, complete=False)
    for text, facts in (
        ("All reviews are open.", [cell("r2", 1, "status", "open")]),
        ("Every review is open.", [cell("r2", 1, "status", "open")]),
        ("All 5 reviews are open.", [cell("r2", 1, "status", "open"), total("r2", 5)]),
    ):
        result = check(stmt(text, *facts), reads=[read])
        expected = ["none_unsupported", "incomplete_read"] + (
            ["count_in_text"] if counted(facts) else []
        )
        assert codes(result) == expected, text


def test_all_about_a_complete_read_still_needs_a_filtered_zero() -> None:
    read = rows_read("r2", complete=True)
    result = check(stmt("All reviews are open.", cell("r2", 1, "status", "open")), reads=[read])
    assert codes(result) == ["none_unsupported"]


@pytest.mark.parametrize("complete", [None, "true", 1, False])
def test_complete_must_be_true(complete: Any) -> None:
    read = rows_read("r2", complete=complete)
    result = check(stmt("All reviews are open.", cell("r2", 1, "status", "open")), reads=[read])
    assert codes(result) == ["none_unsupported", "incomplete_read"]


def test_a_universal_word_with_a_zero_total_is_not_an_incomplete_read() -> None:
    read = rows_read(
        "r2",
        [],
        complete=False,
        args={
            "station": "station-a",
            "id": "table-a",
            "where": [{"field": "status", "op": "=", "value": "closed"}],
        },
    )
    result = check(stmt("Every review is open: no review is closed.", total("r2", 0)), reads=[read])
    assert_only_count_in_text(result)


def test_all_inside_a_word_is_not_all() -> None:
    read = rows_read("r2", [row(1, status="overall")], complete=False)
    assert_ok(
        check(
            stmt("It is overall and everyone is in.", cell("r2", 1, "status", "overall")),
            reads=[read],
        )
    )


# --- projects --------------------------------------------------------------------


def test_unknown_project_is_refused() -> None:
    read = rows_read("r2", about={"scope": "mixed"}, rows=[row(1, title="project-z")])
    result = check(
        stmt("It is open.", cell("r2", 1, "title", "project-z"), project="project-z"), reads=[read]
    )
    assert codes(result) == ["unknown_project", "wrong_project"]


def test_known_project_passes() -> None:
    fact = cell("r2", 1, "title", "Fix login")
    assert_ok(check(stmt("Fix login is open.", fact, project="project-a"), reads=[R2]))


@pytest.mark.parametrize(
    ("about", "project", "ok"),
    [
        (ONE_A, "project-a", True),
        (ONE_A, None, True),
        (ONE_A, "project-b", False),
        ({"scope": "one", "project": ""}, "project-a", False),
        ({"scope": "one", "project": " "}, None, True),
        ({"scope": "one", "project": "untagged"}, "project-a", False),
        ({"scope": "one"}, "project-a", False),
    ],
)
def test_scope_one(about: dict[str, Any], project: str | None, ok: bool) -> None:
    read = rows_read("r2", about=about)
    result = check(
        stmt("It is open.", cell("r2", 1, "status", "open"), project=project), reads=[read]
    )
    assert ("wrong_project" not in codes(result)) is ok


def test_regression_another_projects_rows() -> None:
    """Trial failure 2: a real row about one project cited for another."""
    read = rows_read(
        "r2",
        [row(1, due="Mon 2027-01-11", project="project-b")],
        about=BY_COLUMN,
    )
    result = check(
        stmt(
            "It is due Mon 2027-01-11.", cell("r2", 1, "due", "Mon 2027-01-11"), project="project-a"
        ),
        reads=[read],
    )
    assert_only(result, "wrong_project")
    assert result.reasons == (Reason("wrong_project", 1, None),)


@pytest.mark.parametrize(
    ("value", "project", "ok"),
    [
        ("project-a", "project-a", True),
        ("project-b", None, True),
        ("untagged", "project-a", False),
        ("", "project-a", False),
        (None, "project-a", False),
        (["project-a"], "project-a", False),
    ],
)
def test_scope_column(value: Any, project: str | None, ok: bool) -> None:
    read = rows_read("r2", [row(1, status="open", project=value)], about=BY_COLUMN)
    result = check(
        stmt("It is open.", cell("r2", 1, "status", "open"), project=project), reads=[read]
    )
    assert ("wrong_project" not in codes(result)) is ok


def test_scope_column_with_missing_column() -> None:
    read = rows_read("r2", [row(1, status="open")], about=BY_COLUMN)
    result = check(
        stmt("It is open.", cell("r2", 1, "status", "open"), project="project-a"), reads=[read]
    )
    assert codes(result) == ["wrong_project"]


def test_scope_column_with_unknown_row() -> None:
    read = rows_read("r2", [row(1, status="open", project="project-a")], about=BY_COLUMN)
    result = check(
        stmt("It is open.", cell("r2", 2, "status", "open"), project="project-a"), reads=[read]
    )
    assert codes(result) == ["fact_mismatch", "wrong_project"]


@pytest.mark.parametrize(
    ("title", "project", "ok"),
    [
        ("Launch of Project Alpha", "project-a", True),
        ("launch of project alpha", "project-a", True),
        ("Launch for project-a", "project-a", True),
        ("Launch for project-ab", "project-a", False),
        ("Launch of Project Alpha", "project-b", False),
        ("Launch", "project-a", False),
        ("Launch", None, True),
    ],
)
def test_scope_mixed(title: str, project: str | None, ok: bool) -> None:
    read = rows_read("r2", [row(1, title=title)], about={"scope": "mixed"})
    result = check(
        stmt("It is open.", cell("r2", 1, "title", title), project=project), reads=[read]
    )
    assert ("wrong_project" not in codes(result)) is ok


def test_scope_mixed_needs_a_cell_from_that_read() -> None:
    read = rows_read("r2", [row(1, title="Project Alpha")], about={"scope": "mixed"}, total=2)
    result = check(stmt("Two reviews are open.", total("r2", 2), project="project-a"), reads=[read])
    assert codes(result) == ["wrong_project", "count_in_text"]


@pytest.mark.parametrize(
    ("text", "project", "ok"),
    [
        ("It is open.", None, True),
        ("It is open.", "project-a", False),
        ("It is open in the app.", None, False),
    ],
)
def test_scope_none(text: str, project: str | None, ok: bool) -> None:
    read = rows_read("r2", about={"scope": "none"})
    result = check(stmt(text, cell("r2", 1, "status", "open"), project=project), reads=[read])
    assert ("wrong_project" not in codes(result)) is ok


@pytest.mark.parametrize(
    "about",
    [
        "one",
        None,
        {},
        {"scope": "galaxy"},
        {"scope": ["one"]},
        {"scope": "column"},
        {"scope": "column", "column": ["project"]},
    ],
)
def test_odd_about_allows_no_declared_project(about: Any) -> None:
    base = rows_read("r2", [row(1, status="open", project="project-a")])
    read = RecordedRead("r2", "rows", base.args, {**(base.result or {}), "about": about})
    result = check(
        stmt("It is open.", cell("r2", 1, "status", "open"), project="project-a"), reads=[read]
    )
    assert codes(result) == ["wrong_project"]
    assert_ok(check(stmt("It is open.", cell("r2", 1, "status", "open")), reads=[read]))


def test_scope_is_checked_for_every_cited_rows_read() -> None:
    other = rows_read("r3", about={"scope": "one", "project": "project-b"})
    result = check(
        stmt(
            "It is open.",
            cell("r2", 1, "status", "open"),
            cell("r3", 1, "status", "open"),
            project="project-a",
        ),
        reads=[R2, other],
    )
    assert codes(result) == ["wrong_project"]


# --- project totals with scope column --------------------------------------------

FILTERED_A = {
    "station": "station-a",
    "id": "table-a",
    "where": [{"field": "project", "op": "=", "value": "project-a"}],
}


@pytest.mark.parametrize(
    ("args", "facts", "text"),
    [
        (FILTERED_A, [total("r2", 2)], "Two reviews are open."),
        (
            {**FILTERED_A, "sort": ["due"]},
            [cell("r2", 1, "due", "Mon 2027-01-11")],
            "It is due Mon 2027-01-11.",
        ),
        (
            {"station": "station-a", "id": "table-a", "count_by": "project"},
            [count("r2", "project-a", 2)],
            "Two reviews are open.",
        ),
    ],
)
def test_project_total_from_a_filtered_read_passes(
    args: dict[str, Any], facts: list[dict[str, Any]], text: str
) -> None:
    read = rows_read("r2", args=args, about=BY_COLUMN, counts=[{"value": "project-a", "rows": 2}])
    # #694: a count for a project is now a count statement
    # (test_a_count_statement_for_one_project_needs_a_read_filtered_to_it).
    assert_ok_unless_counted(check(stmt(text, *facts, project="project-a"), reads=[read]), facts)


@pytest.mark.parametrize(
    ("args", "facts", "text"),
    [
        ({"station": "station-a", "id": "table-a"}, [total("r2", 2)], "Two reviews are open."),
        (
            {**FILTERED_A, "where": [{"field": "project", "op": "!=", "value": "project-a"}]},
            [total("r2", 2)],
            "Two reviews are open.",
        ),
        (
            {**FILTERED_A, "where": [{"field": "owner", "op": "=", "value": "project-a"}]},
            [total("r2", 2)],
            "Two reviews are open.",
        ),
        (
            {**FILTERED_A, "where": [{"field": "project", "op": "=", "value": "project-b"}]},
            [total("r2", 2)],
            "Two reviews are open.",
        ),
        (
            {**FILTERED_A, "where": ["project = project-a"]},
            [total("r2", 2)],
            "Two reviews are open.",
        ),
        (
            {"station": "station-a", "id": "table-a", "count_by": "project"},
            [count("r2", "project-b", 2)],
            "Two reviews are open.",
        ),
        (
            {"station": "station-a", "id": "table-a", "count_by": "status"},
            [count("r2", "project-a", 2)],
            "Two reviews are open.",
        ),
        (
            {"station": "station-a", "id": "table-a", "sort": ["due"]},
            [cell("r2", 1, "due", "Mon 2027-01-11")],
            "The next is due Mon 2027-01-11.",
        ),
        (
            {
                "station": "station-a",
                "id": "table-a",
                "where": [{"field": "status", "op": "=", "value": "late"}],
            },
            [cell("r2", 1, "status", "open")],
            "None are late.",
        ),
    ],
)
def test_project_total_from_an_unfiltered_read_is_refused(
    args: dict[str, Any], facts: list[dict[str, Any]], text: str
) -> None:
    read = rows_read(
        "r2",
        args=args,
        about=BY_COLUMN,
        counts=[{"value": "project-a", "rows": 2}, {"value": "project-b", "rows": 2}],
    )
    result = check(stmt(text, *facts, project="project-a"), reads=[read])
    assert "project_total_unfiltered" in codes(result)


def test_project_total_without_a_declared_project_passes() -> None:
    read = rows_read("r2", about=BY_COLUMN)
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(check(stmt("Two reviews are open.", total("r2", 2)), reads=[read]))


def test_word_search_form_rests_on_its_read() -> None:
    read = rows_read("r2", [], args=TEXT_SEARCH, about=BY_COLUMN)
    result = check(
        stmt('I found no row that says "fix logout".', total("r2", 0), project="project-a"),
        reads=[read],
    )
    assert codes(result) == ["project_total_unfiltered", "count_in_text"]


# --- project mentions ------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "project", "ok"),
    [
        ("Two reviews are open for project-a.", "project-a", True),
        ("Two reviews are open for Project Alpha.", "project-a", True),
        ("Two reviews are open for project  alpha.", "project-a", True),
        ("Two reviews are open for PROJECT-A.", "project-a", True),
        ("Two reviews are open for project-ab.", None, True),
        ("Two reviews are open for project-a.", None, False),
        ("Two reviews are open for Project Beta.", "project-a", False),
        ("Two reviews are open for project-a and project-b.", "project-a", False),
    ],
)
def test_project_mentions(text: str, project: str | None, ok: bool) -> None:
    read = rows_read(
        "r2",
        about={"scope": "mixed"},
        total=2,
        rows=[row(1, title="Project Alpha and Project Beta")],
    )
    facts = [total("r2", 2), cell("r2", 1, "title", "Project Alpha and Project Beta")]
    result = check(stmt(text, *facts, project=project), reads=[read])
    assert ("project_mention" not in codes(result)) is ok


def test_digits_and_capitals_in_a_project_word_are_left_to_the_project_rules() -> None:
    projects = (Project(id="project-2", names=("Project 2027",), stations=("station-a",)),)
    read = rows_read("r2", about={"scope": "one", "project": "project-2"})
    for text in ("Two reviews are open for project-2.", "Two reviews are open for Project 2027."):
        result = check(
            stmt(text, total("r2", 2), project="project-2"), reads=[read], projects=projects
        )
        assert_only_count_in_text(result)
    result = check(
        stmt("Two reviews are open for 2027.", total("r2", 2), project="project-2"),
        reads=[read],
        projects=projects,
    )
    assert codes(result) == ["unlisted_number", "count_in_text"]


def test_project_name_without_letters_is_never_matched() -> None:
    projects = (Project(id="project-a", names=("--",), stations=()),)
    result = check(
        stmt("Two reviews are open -- now.", total("r2", 2)), reads=[R2], projects=projects
    )
    assert_only_count_in_text(result)


# --- general project words -------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Two reviews are open in the app.",
        "Two reviews are open in This Project.",
        "Two reviews are open on this site.",
        "Two reviews are open for the product.",
    ],
)
def test_generic_word_resolves_through_the_station_hint(text: str) -> None:
    assert_only_count_in_text(check(stmt(text, total("r2", 2), project="project-a"), reads=[R2]))


@pytest.mark.parametrize("hint", [None, "station-c"])
def test_generic_word_without_one_project_is_refused(hint: str | None) -> None:
    result = check(stmt("Two reviews are open in the app.", total("r2", 2)), reads=[R2], hint=hint)
    assert codes(result) == ["unresolved_generic", "count_in_text"]


def test_generic_word_on_a_shared_station_is_refused() -> None:
    projects = (
        Project(id="project-a", names=("Project Alpha",), stations=("station-a",)),
        Project(id="project-b", names=("Project Beta",), stations=("station-a",)),
    )
    result = check(
        stmt("Two reviews are open in the app.", total("r2", 2)), reads=[R2], projects=projects
    )
    assert codes(result) == ["unresolved_generic", "count_in_text"]


def test_generic_word_names_the_hinted_project() -> None:
    result = check(
        stmt("Two reviews are open in the app.", total("r2", 2), project="project-b"),
        reads=[rows_read("r2", about={"scope": "one", "project": "project-b"})],
    )
    assert codes(result) == ["project_mention", "count_in_text"]
    result = check(stmt("Two reviews are open in the app.", total("r2", 2)), reads=[R2])
    assert codes(result) == ["project_mention", "count_in_text"]


@pytest.mark.parametrize(
    "text",
    ["Two reviews are open in the apple.", "Two reviews are open for the projector."],
)
def test_generic_word_needs_whole_words(text: str) -> None:
    assert_only_count_in_text(check(stmt(text, total("r2", 2)), reads=[R2], hint=None))


# --- offers ----------------------------------------------------------------------


def test_regression_offer_to_look_further() -> None:
    """Trial failure 3: an answer that offers to look further instead of looking."""
    result = check(
        stmt("Would you like me to look further?", clock("r1", "today", TODAY)), reads=[R1]
    )
    assert_only(result, "offer")
    assert result.reasons == (Reason("offer", 1, None),)


@pytest.mark.parametrize("phrase", ac.OFFER_PHRASES)
def test_every_offer_phrase_is_refused(phrase: str) -> None:
    text = f"Two reviews are open, and {phrase} more."
    result = check(stmt(text, total("r2", 2)), reads=[R2])
    assert "offer" in codes(result)


def test_offer_with_a_curly_apostrophe_is_refused() -> None:
    result = check(stmt("Two reviews are open; I’ll check more.", total("r2", 2)), reads=[R2])
    assert codes(result) == ["offer", "count_in_text"]


def test_offer_words_inside_other_words_pass() -> None:
    fact = cell("r2", 1, "title", "Fix login")
    assert_ok(check(stmt("Fix login is open, marshall it.", fact), reads=[R2]))


# --- reasons: order, dedupe and cap ----------------------------------------------


def test_reasons_are_deduplicated() -> None:
    result = check(stmt("Its score is 7, 8 or 9.", cell("r2", 1, "score", 6.5)), reads=[R2])
    assert result.reasons == (Reason("unlisted_number", 1, None),)


def test_reasons_keep_a_stable_order() -> None:
    result = check(
        stmt("Would you like me to see **9** at www.example.test?", total("r9", 2)),
        reads=[R2],
    )
    assert codes(result) == [
        "web_address",
        "markup",
        "unknown_read",
        "unlisted_number",
        "count_noun",
        "offer",
        "count_in_text",
    ]


def test_reasons_are_capped_at_twelve() -> None:
    bad = stmt("Its score is 7 at www.example.test, **shall I** look?", total("r9", 2))
    result = check(*[bad] * 8, reads=[R2])
    assert len(result.reasons) == 12
    assert result.reasons[0].statement == 1
    assert result.reasons[-1].statement == 2


# --- messages never quote anyone's wording ---------------------------------------

SENTINELS = (
    "zqcolumnzq",
    "ZqValueZq",
    "ZqTitleZq",
    "Zq Project Name",
    "zq-project",
    "zqstationzq",
    "Zqsubmissionzq",
    "zqsearchzq",
)


def test_no_message_quotes_a_column_value_title_project_or_submission() -> None:
    projects = (Project(id="zq-project", names=("Zq Project Name",), stations=("zqstationzq",)),)
    read = rows_read(
        "r2",
        [row(1, zqcolumnzq="ZqValueZq", project="zq-project")],
        args={"station": "zqstationzq", "id": "table-a", "text": "zqsearchzq"},
        about={"scope": "column", "column": "zqcolumnzq"},
        title="ZqTitleZq",
        total=0,
        not_compared=1,
    )
    statements = [
        stmt(
            "Zqsubmissionzq is ZqValueZq at www.zq-project.test **zqcolumnzq**.",
            cell("r2", 1, "zqcolumnzq", "ZqValueZq zq"),
            project="zq-project",
        ),
        stmt(
            'The latest ZqTitleZq "Zqsubmissionzq" says 7 today, shall I look?',
            cell("r2", 1, "zqcolumnzq", "ZqValueZq"),
            total("r2", 0),
            project="zq-other",
        ),
        stmt(
            "There are no zqcolumnzq in Zq Project Name or the app or all of zq-project.",
            count("r2", "ZqValueZq", 1),
            total("r3", 1),
            clock("r2", "today", "ZqValueZq"),
        ),
        stmt(
            "Zqsubmissionzq",
            {
                "read": "r2",
                "kind": "cell",
                "row": "ZqValueZq",
                "column": "zqcolumnzq",
                "value": "ZqValueZq",
            },
        ),
        stmt("x", {"read": "zqsearchzq"}),
    ]
    result = check(
        *statements,
        reads=[read, RecordedRead("r3", "rows", {}, None)],
        projects=projects,
        hint="zqstationzq",
    )
    assert len(result.reasons) >= 10
    messages = [reason.message for reason in result.reasons]
    messages += [Reason(code, 1, 2).message for code in ac.REASON_CODES]
    for message in messages:
        for sentinel in SENTINELS:
            assert sentinel.casefold() not in message.casefold()


# --- purity ----------------------------------------------------------------------


def test_check_is_pure() -> None:
    submission = {
        "statements": [
            stmt("Two reviews are open.", total("r2", 2), project="project-a"),
            stmt("Its score is 7.", cell("r2", 1, "score", 6.5), cell("r2", 1, "tags", ["x"])),
        ]
    }
    reads = [R1, rows_read("r2", [row(1, score=6.5, tags=["x"], data={"a": [1]})])]
    projects = list(PROJECTS)
    before = copy.deepcopy((submission, reads, projects))
    first = check_answer(submission, reads, projects, "station-a")
    second = check_answer(submission, reads, projects, "station-a")
    assert first == second
    assert (submission, reads, projects) == before


# --- garbage never raises --------------------------------------------------------


class _Weird:
    def __eq__(self, other: object) -> bool:
        raise RuntimeError("boom")

    __hash__ = object.__hash__


@pytest.mark.parametrize(
    "submission",
    [
        {
            "statements": [
                {
                    "text": "x",
                    "project": None,
                    "facts": [
                        {
                            "read": "r2",
                            "kind": "cell",
                            "row": ref(1),
                            "column": "a",
                            "value": [[[[]]]],
                        }
                    ],
                }
            ]
        },
        {"statements": [stmt("Two reviews are open.", total("r2", 2.0000000000000001))]},
        {
            "statements": [
                stmt("Two reviews are open.", cell("r2", 1, "score", list(range(50_000))))
            ]
        },
        {"statements": [stmt("Two reviews are open.", cell("r2", 1, "score", "9" * 100_000))]},
        {"statements": [stmt("Two reviews are open.", cell("r2", 1, "score", {1: 2, (3,): 4}))]},
        {"statements": [stmt("Two reviews are open.", cell("r2", 1, "....", 1))]},
        {"statements": [stmt("Two reviews are open.", count("r2", 10**5000, 2))]},
        {"statements": [stmt("Two reviews are open.", cell("r2", 1, "score", _Weird()))]},
        {
            "statements": [
                {
                    "text": "x",
                    "project": None,
                    "facts": [
                        {
                            "read": "r2",
                            "kind": "cell",
                            "row": ref(1),
                            "column": "a",
                            "value": 1,
                            "extra": [1],
                        }
                    ],
                }
            ],
            "extra": object(),
        },
        {"statements": (stmt("Two reviews are open.", total("r2", 2)),)},
    ],
)
def test_garbage_submission_never_raises(submission: Any) -> None:
    result = check_answer(submission, [R1, R2], PROJECTS, "station-a")
    assert isinstance(result, CheckResult)


def _odd_results() -> list[Any]:
    deep: Any = "x"
    for _ in range(2_000):
        deep = [deep]
    cyclic: list[Any] = []
    cyclic.append(cyclic)
    cyclic_map: dict[str, Any] = {}
    cyclic_map["ref"] = ref(1)
    cyclic_map["a"] = cyclic_map
    return [
        None,
        "rows",
        [],
        {},
        {
            "rows": None,
            "total": "two",
            "counts": {"a": 1},
            "row_is": [],
            "about": [],
            "today": 3,
            "title": 4,
            "complete": "yes",
        },
        {"rows": [{"ref": ref(1), "a": deep}], "total": True},
        {"rows": [{"ref": ref(1), "a": cyclic}]},
        {"rows": [cyclic_map]},
        {"rows": [{"ref": _Weird(), "a": 1}]},
        {"rows": list(range(100_000))},
        {"rows": [{"ref": ref(1), "a": {"b": [{"c": [1, 2, {"d": 3}]}] * 20_000}}]},
        {
            "about": {"scope": "column", "column": "a"},
            "rows": [{"ref": ref(1), "a": [1]}],
            "today": "2027-01-04T99",
        },
        {
            "about": {"scope": "one", "project": ["project-a"]},
            "row_is": {"one": 1, "many": None},
            "counts": [None, {"value": [1], "rows": "x"}],
        },
    ]


@pytest.mark.parametrize("result", _odd_results())
def test_odd_partner_results_never_raise(result: Any) -> None:
    read = RecordedRead(
        "r2",
        "rows",
        {"where": [None, {"field": []}], "sort": [None], "text": ["x"], "count_by": {"a": 1}},
        result,
    )
    statements = [
        stmt(
            "The latest two reviews are all open today, none at all, for the app.",
            total("r2", 2),
            count("r2", "a", 1),
            clock("r2", "today", TODAY),
            project="project-a",
        ),
        stmt(
            "It is a, at least.",
            cell("r2", 1, "a", "x"),
            cell("r2", 1, "a.b.c.d", 3),
            project="project-a",
        ),
    ]
    checked = check(*statements, reads=[read])
    assert isinstance(checked, CheckResult)
    assert checked.ok is False


def test_odd_args_never_raise() -> None:
    for args in (None, "x", [], {"where": {"a": 1}, "sort": "x", "text": 1}):
        read = RecordedRead("r2", "rows", args, R2.result)
        checked = check(
            stmt("The next review is open.", cell("r2", 1, "status", "open")), reads=[read]
        )
        assert isinstance(checked, CheckResult)


def test_an_internal_fault_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*args: Any, **kwargs: Any) -> Any:
        raise RecursionError("deep")

    monkeypatch.setattr(ac, "_check", explode)
    result = check_answer({"statements": []}, [], PROJECTS, None)
    assert result == CheckResult(False, (Reason("shape", None, None),), ())


# --- review findings: false accepts (#656 review) --------------------------------


@pytest.mark.parametrize("text", ["I found no row that is open.", "I found no rows for anyone."])
def test_review_1_i_found_no_row_outside_the_form_claims_none(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "status", "open")), reads=[R2])
    assert codes(result) == ["none_unsupported"]


def test_review_2_quote_matches_whole_words_only() -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-11")])
    result = check(
        stmt('It has "20" comments.', cell("r2", 1, "due", "Mon 2027-01-11")), reads=[read]
    )
    assert codes(result) == ["unlisted_quote"]


@pytest.mark.parametrize("quote", ['""', '"   "', "“”", "‘ ’"])
def test_review_2_empty_quote_is_unlisted(quote: str) -> None:
    result = check(stmt(f"It is titled {quote}.", cell("r2", 1, "title", "Fix login")), reads=[R2])
    assert codes(result) == ["unlisted_quote"]


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ('Its note says "no blockers".', "none_unsupported"),
        ('Its note says "the latest build".', "order_in_text"),
        ('Its note says "due today".', "relative_day"),
        ('Its note says "all done".', "none_unsupported incomplete_read"),
        ('Its note says "shall I look".', "offer"),
        ('Its note says "for project-a".', "project_mention"),
    ],
)
def test_review_2_claim_words_inside_quotes_still_count(text: str, code: str) -> None:
    note = text.split('"')[1]
    read = rows_read("r2", [row(1, note=note)], complete=False)
    result = check(stmt(text, cell("r2", 1, "note", note)), reads=[read])
    assert codes(result) == code.split()


@pytest.mark.parametrize(
    "text",
    [
        "Two hundred reviews are open.",
        "Two thousand reviews are open.",
        "2 million reviews are open.",
        "2 bn reviews are open.",
        "2 k reviews are open.",
        "2 M reviews are open.",
        "Two Hundred reviews are open.",
        "A dozen are late, and 2 reviews are open.",
    ],
)
def test_review_3_magnitude_words_are_unlisted_numbers(text: str) -> None:
    result = check(stmt(text, total("r2", 2)), reads=[R2])
    assert codes(result) == ["unlisted_number", "count_in_text"]


@pytest.mark.parametrize(
    "text",
    [
        "It has 40k users.",
        "It is due at 10am.",
        "It is in table v2.",
        "It is the 3rd.",
        "It is in B12.",
    ],
)
def test_review_3_words_with_digits_must_be_listed(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "title", "Fix login")), reads=[R2])
    assert codes(result) == ["unlisted_number"]


@pytest.mark.parametrize(
    "text",
    [
        "It has 40K users.",
        "It is due at 10am.",
        "It is in table V2, the 3rd, B12.",
        "It is about two hundred.",
        "It is a dozen.",
    ],
)
def test_review_3_listed_digit_and_magnitude_words_pass(text: str) -> None:
    note = "40k users at 10am in table v2, the 3rd, b12, about two hundred, a dozen"
    read = rows_read("r2", [row(1, note=note)])
    assert_ok(check(stmt(text, cell("r2", 1, "note", note)), reads=[read]))


def test_review_4_offset_is_not_a_listed_time() -> None:
    result = check(stmt("It starts at 5:00.", clock("r1", "now", NOW)), reads=[R1])
    assert codes(result) == ["unlisted_date"]
    assert_ok(check(stmt("It is 9:30 now.", clock("r1", "now", NOW)), reads=[R1]))


@pytest.mark.parametrize(
    ("text", "listed", "ok"),
    [
        ("It starts at 9:30 pm.", "09:30", False),
        ("It starts at 9:30 PM.", "21:30", True),
        ("It starts at 9:30p.m.", "21:30", True),
        ("It starts at 9:30 a.m.", "09:30", True),
        ("It starts at 9:30 am.", "21:30", False),
        ("It starts at 12:15 am.", "00:15", True),
        ("It starts at 12:15 am.", "12:15", False),
        ("It starts at 12:15 pm.", "12:15", True),
        ("It starts at 12:15 pm.", "00:15", False),
        ("It starts at 21:30.", "9:30 pm", True),
        ("It starts at 13:30 pm.", "13:30", False),
        ("It starts at 13:30.", "13:30 pm", False),
        ("It starts at 9:30, a meeting.", "09:30", True),
    ],
)
def test_review_4_am_and_pm_are_read_as_24_hours(text: str, listed: str, ok: bool) -> None:
    read = rows_read("r2", [row(1, at=listed)])
    result = check(stmt(text, cell("r2", 1, "at", listed)), reads=[read])
    assert codes(result) == ([] if ok else ["unlisted_date"])


def test_review_5_count_by_route_refuses_a_total_or_another_projects_count() -> None:
    read = rows_read(
        "r2",
        args={"station": "station-a", "id": "table-a", "count_by": "project"},
        about=BY_COLUMN,
        total=10,
        counts=[{"value": "project-a", "rows": 2}, {"value": "project-b", "rows": 5}],
    )
    result = check(
        stmt(
            "Two reviews are for project-a, out of 10 reviews.",
            total("r2", 10),
            count("r2", "project-a", 2),
            project="project-a",
        ),
        reads=[read],
    )
    assert codes(result) == ["project_total_unfiltered", "count_in_text", "count_in_text"]
    result = check(
        stmt(
            "Two reviews are for project-a, and five reviews are not.",
            count("r2", "project-a", 2),
            count("r2", "project-b", 5),
            project="project-a",
        ),
        reads=[read],
    )
    # "not" is a claim of none too (#707).
    assert codes(result) == [
        "none_unsupported",
        "project_total_unfiltered",
        "count_in_text",
        "count_in_text",
    ]
    assert_only_count_in_text(
        check(
            stmt(
                "Two reviews are for project-a.", count("r2", "project-a", 2), project="project-a"
            ),
            reads=[read],
        )
    )


@pytest.mark.parametrize("char", ["\u200b", "\u202e", "\ufeff", "\ud800", "\ue000", "\u0378"])
def test_review_6_invisible_or_unassigned_characters_are_shape(char: str) -> None:
    result = check(stmt(f"There are n{char}o open reviews.", total("r2", 2)), reads=[R2])
    assert result.reasons == (Reason("shape", 1, None, (ord(char),)),)


@pytest.mark.parametrize(
    "text",
    [
        "It is a project-a-led item.",
        "It is for project\u2013a.",
    ],
)
def test_review_7_project_mention_through_any_dash(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "status", "open")), reads=[R2])
    assert codes(result) == ["project_mention"]


def test_review_7_longest_project_word_wins() -> None:
    projects = (
        Project(id="project-a", names=("Project Alpha",), stations=("station-a",)),
        Project(id="project-a-2", names=("Project Alpha Two",), stations=()),
    )
    read = rows_read("r2", about={"scope": "one", "project": "project-a-2"})
    for text in ("It is open for project-a-2.", "It is open for Project Alpha Two."):
        result = check(
            stmt(text, cell("r2", 1, "status", "open"), project="project-a-2"),
            reads=[read],
            projects=projects,
        )
        assert_ok(result)
    result = check(
        stmt("It is open for project-a.", cell("r2", 1, "status", "open"), project="project-a-2"),
        reads=[read],
        projects=projects,
    )
    assert codes(result) == ["project_mention"]


def test_review_7_two_projects_with_one_name_are_both_named() -> None:
    projects = (
        Project(id="project-a", names=("Core",), stations=("station-a",)),
        Project(id="project-b", names=("Core",), stations=()),
    )
    result = check(
        stmt("It is open for Core.", cell("r2", 1, "status", "open"), project="project-a"),
        reads=[R2],
        projects=projects,
    )
    assert codes(result) == ["project_mention"]


def test_review_8_a_listed_cell_date_must_fit_the_relative_day() -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-11")])
    result = check(
        stmt(
            "It is due today.",
            cell("r2", 1, "due", "Mon 2027-01-11"),
            clock("r2", "today", TODAY),
        ),
        reads=[read],
    )
    assert codes(result) == ["relative_day"]
    read = rows_read("r2", [row(1, due="Mon 2027-01-04")])
    assert_ok(
        check(
            stmt(
                "It is due today.",
                cell("r2", 1, "due", "Mon 2027-01-04"),
                clock("r2", "today", TODAY),
            ),
            reads=[read],
        )
    )


MIXED = rows_read(
    "r2",
    [row(1, title="Project Alpha launch"), row(2, title="Docs"), row(3, title="project-a docs")],
    about={"scope": "mixed"},
    total=3,
    counts=[{"value": "open", "rows": 3}],
)


@pytest.mark.parametrize(
    "facts",
    [
        [total("r2", 3), cell("r2", 1, "title", "Project Alpha launch")],
        [count("r2", "open", 3), cell("r2", 1, "title", "Project Alpha launch")],
        [cell("r2", 1, "title", "Project Alpha launch"), cell("r2", 2, "title", "Docs")],
    ],
)
def test_review_9_mixed_scope_refuses_totals_and_unnamed_rows(facts: list[dict[str, Any]]) -> None:
    text = "Three reviews are open." if facts[0]["kind"] != "cell" else "It is open."
    result = check(stmt(text, *facts, project="project-a"), reads=[MIXED])
    assert codes(result) == ["wrong_project"] + (["count_in_text"] if counted(facts) else [])


def test_review_9_mixed_scope_passes_when_every_cited_row_names_the_project() -> None:
    facts = (
        cell("r2", 1, "title", "Project Alpha launch"),
        cell("r2", 3, "title", "project-a docs"),
    )
    assert_ok(check(stmt("It is open.", *facts, project="project-a"), reads=[MIXED]))


@pytest.mark.parametrize(
    "text",
    [
        "There are no later reviews.",
        "It is no longer open.",
        "There are no longer any open ones.",
    ],
)
def test_review_10_no_later_and_no_longer_claim_none(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "status", "open")), reads=[R2])
    assert codes(result) == ["none_unsupported"]


@pytest.mark.parametrize(
    "text",
    [
        "Two reviews are open on example.test.",
        "Two reviews are open on example.xn--p1ai now.",
        "Two reviews are open on \uff45\uff58\uff41\uff4d\uff50\uff4c\uff45.\uff54\uff45\uff53\uff54.",
        "Two reviews are open on localhost:8080.",
        "Two reviews are open on v1.2/docs.",
        "Two reviews are open on 10.0.0.1.",
        "Two reviews are open on [2001:db8::1].",
        "Two reviews are open on [::1].",
        "Two reviews are open in notes.txt.",
    ],
)
def test_review_11_hosts_are_found_by_shape(text: str) -> None:
    result = check(stmt(text, total("r2", 2)), reads=[R2])
    assert "web_address" in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "Its score is 6.5.",
        "It is version 1.2.3.",
        "It starts at 9:30 a.m. sharp.",
        "It is due soon, e.g. on Mon 2027-01-11T09:30.",
        "It scored 6.5/10.",
        "It is open. Then it is done.",
    ],
)
def test_review_11_numbers_and_abbreviations_are_not_hosts(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "title", "Fix login")), reads=[R2])
    assert "web_address" not in codes(result)


def test_review_12_null_must_earn_an_absent_or_blank_cell() -> None:
    one_row = rows_read("r2", [row(1, status="open", note="")])
    # "empty" says something is missing, refused since #707 whatever the cell
    # holds: here only the fact's match is under test.
    for column in ("note", "missing", "data.note"):
        result = check(stmt("Its note is empty.", cell("r2", 1, column, None)), reads=[one_row])
        assert codes(result) == ["fact_mismatch", "none_unsupported"], column
    present = rows_read("r2", [row(1, status="open", note=None)])
    assert_only(
        check(stmt("Its note is empty.", cell("r2", 1, "note", None)), reads=[present]),
        "none_unsupported",
    )


@pytest.mark.parametrize(
    ("read_kwargs", "column"),
    [
        ({"args": {"station": "station-a", "id": "table-a", "columns": ["note"]}}, "note"),
        ({"about": {"scope": "column", "column": "note"}}, "note"),
        ({"as_of_column": "note"}, "note"),
        ({"blank_columns": ["note"]}, "note"),
        ({"empty_columns": ["note"]}, "note"),
        ({"rows": [row(1), row(2, note="x")]}, "note"),
        ({"rows": [row(1), row(2, data={"note": "x"})]}, "data.note"),
    ],
)
def test_review_12_null_matches_an_absent_cell_in_a_known_column(
    read_kwargs: dict[str, Any], column: str
) -> None:
    kwargs = {"rows": [row(1, note="")], **read_kwargs}
    read = rows_read("r2", **kwargs)
    # The null matches; "empty" is a claim of none since #707.
    assert_only(
        check(stmt("Its note is empty.", cell("r2", 1, column, None)), reads=[read]),
        "none_unsupported",
    )


def test_review_13_sign_is_part_of_the_value() -> None:
    negative = rows_read("r2", [row(1, delta=-5, low=3, high=5)])
    fact = cell("r2", 1, "delta", -5)
    assert_ok(check(stmt("Its change is -5.", fact), reads=[negative]))
    assert codes(check(stmt("Its change is 5.", fact), reads=[negative])) == ["unlisted_number"]
    positive = rows_read("r2", [row(1, delta=5)])
    result = check(stmt("Its change is -5.", cell("r2", 1, "delta", 5)), reads=[positive])
    assert codes(result) == ["unlisted_number"]
    ranged = (cell("r2", 1, "low", 3), cell("r2", 1, "high", 5))
    assert_ok(check(stmt("Its range is 3-5.", *ranged), reads=[negative]))


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("It has \u0663 open.", 3),
        ("It has \uff11\uff12 open.", 12),
        ("It has \U0001d7cf open.", 1),
    ],
)
def test_review_13_non_ascii_numerals_are_unlisted(text: str, value: float) -> None:
    read = rows_read("r2", [row(1, size=value)])
    result = check(stmt(text, cell("r2", 1, "size", value)), reads=[read])
    assert codes(result) == ["unlisted_number"]


def test_review_13_listed_non_ascii_numerals_pass() -> None:
    note = "\u0663 open, \uff11\uff12 done"
    read = rows_read("r2", [row(1, note=note)])
    assert_ok(
        check(
            stmt("It has \u0663 open, \uff11\uff12 done.", cell("r2", 1, "note", note)),
            reads=[read],
        )
    )


@pytest.mark.parametrize(
    "text",
    [
        "It has a hundred comments.",
        "It has hundreds of comments.",
        "It has dozens of comments.",
        "It has thousands of comments.",
        "It has Millions of comments.",
        "It has billions and trillions.",
    ],
)
def test_review_14_scale_words_anywhere_are_unlisted_numbers(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "title", "Fix login")), reads=[R2])
    # "dozens" is also a count said in words (#694).
    words = ["count_in_text"] if "dozens" in text else []
    assert codes(result) == ["unlisted_number", *words]


def test_review_14_lone_suffixes_pass() -> None:
    assert_ok(
        check(stmt("It is plan k, m or bn.", cell("r2", 1, "title", "Fix login")), reads=[R2])
    )


@pytest.mark.parametrize(
    "text",
    ["It has several comments, many of them.", "It has a lot of comments, and a few more."],
)
def test_review_14_vague_amounts_are_counts_in_words(text: str) -> None:
    # Allowed before #694 (a recorded gap); a count in words is refused now.
    result = check(stmt(text, cell("r2", 1, "title", "Fix login")), reads=[R2])
    assert_only_count_in_text(result)


def test_review_14_listed_scale_word_passes() -> None:
    read = rows_read("r2", [row(1, note="hundreds of comments")])
    result = check(
        stmt("It has hundreds of comments.", cell("r2", 1, "note", "hundreds of comments")),
        reads=[read],
    )
    assert_ok(result)


# --- round 3: second review and security review (#656) ---------------------------

TITLE1 = cell("r2", 1, "title", "Fix login")
STATUS1 = cell("r2", 1, "status", "open")
DUE1 = cell("r2", 1, "due", "Mon 2027-01-11")
CLOCK_TODAY = clock("r1", "today", TODAY)


def test_round3_plain_true_statements_pass() -> None:
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(check(stmt("2 reviews are open.", total("r2", 2)), reads=[R2]))
    sorted_due = rows_read("r2", args={"station": "station-a", "id": "table-a", "sort": ["due"]})
    # #713: "next" in text is refused; an order statement says it.
    result = check(stmt("The next review is due Mon 2027-01-11.", DUE1), reads=[sorted_due])
    assert_only(result, "order_in_text")
    assert_ok(check(stmt("Fix login is due Mon 2027-01-11.", TITLE1, DUE1), reads=[R2]))


@pytest.mark.parametrize(
    "char",
    [
        "\U0001f51f",  # keycap ten
        "\U0001f4af",  # hundred points
        "\uff03",  # full-width #
        "\uff0a",  # full-width *
        "\u00ab",  # guillemet
        "\u00b7",  # middle dot
        "\u2022",  # bullet
        "\u00bd",  # one half
        "\u00b2",  # superscript two
        "\u216b",  # roman numeral twelve
        "\u2011",  # non-breaking hyphen
        "\u2212",  # minus sign
        "\u3002",  # ideographic full stop
        "\uff0e",  # full-width full stop
        "\uff61",  # half-width ideographic full stop
        "\u2024",  # one dot leader
        "\u034f",  # combining grapheme joiner
        "\u115f",  # hangul choseong filler
        "\u1160",  # hangul jungseong filler
        "\u17b4",  # khmer vowel inherent
        "\u180b",  # mongolian variation selector
        "\u3164",  # hangul filler
        "\ufe00",  # variation selector 1
        "\ufe0f",  # variation selector 16
        "\uffa0",  # half-width hangul filler
        "\U000e0001",  # language tag
        "\U000e0100",  # variation selector 17
    ],
)
def test_round3_a1_characters_outside_the_allowlist_are_shape(char: str) -> None:
    result = check(stmt(f"There are n{char}o open reviews.", STATUS1), reads=[R2])
    assert result.reasons == (Reason("shape", 1, None, (ord(char),)),)


@pytest.mark.parametrize(
    "text", ["It is owned by \u0301Zo\u00eb.", "\u0301It is owned by Zo\u00eb."]
)
def test_round3_a1_a_combining_mark_outside_a_word_is_shape(text: str) -> None:
    read = rows_read("r2", [row(1, owner="Zo\u00eb")])
    result = check(stmt(text, cell("r2", 1, "owner", "Zo\u00eb")), reads=[read])
    assert result.reasons == (Reason("shape", 1, None, (0x0301,)),)


@pytest.mark.parametrize(
    "text",
    [
        "It is owned by Zo\u00eb \u2013 due Mon 2027-01-11\u2026",
        "It is owned by Zoe\u0308\u00a0\u2014 \u2018really\u2019 \u201cZo\u00eb\u201d.",
    ],
)
def test_round3_a1_typographic_marks_and_listed_accents_pass(text: str) -> None:
    read = rows_read("r2", [row(1, owner="Zo\u00eb", note="really", due="Mon 2027-01-11")])
    facts = (cell("r2", 1, "owner", "Zo\u00eb"), cell("r2", 1, "note", "really"), DUE1)
    assert_ok(check(stmt(text, *facts), reads=[read]))


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        ("There are n\u043e open reviews.", STATUS1),
        ("There are n\u03bf open reviews.", STATUS1),
        ("It is due t\u043eday.", DUE1),
        ("It is the lat\u0435st review.", DUE1),
        ("This review is for pr\u043eject-a.", TITLE1),
        ("It is assigned to \u5f20\u4f1f.", TITLE1),
        ("It is assigned to \u05d3\u05e0\u05d9.", TITLE1),
        ("It has the high\u0301est score.", cell("r2", 1, "score", 6.5)),
        ("\u0418t is open.", STATUS1),
    ],
)
def test_round3_a2_non_ascii_words_are_names(text: str, fact: dict[str, Any]) -> None:
    result = check(stmt(text, fact), reads=[R2])
    assert codes(result) == ["unlisted_name"]


@pytest.mark.parametrize(
    ("text", "fact", "code"),
    [
        ("It is due \uff54\uff4f\uff44\uff41\uff59.", DUE1, "relative_day"),
        ("There are \U0001d427\U0001d428 open reviews.", STATUS1, "none_unsupported"),
        (
            "It has the \uff48\uff49\uff47\uff48\uff45\uff53\uff54 score.",
            DUE1,
            "order_in_text",
        ),
    ],
)
def test_round3_a3_claim_rules_run_on_the_nfkc_text(
    text: str, fact: dict[str, Any], code: str
) -> None:
    result = check(stmt(text, fact), reads=[R2])
    assert code in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "Fix login is open. I can also check the other reviews.",
        "Fix login is open. I can also look at the closed ones.",
        "Fix login is open. Happy to look into the rest.",
        "Fix login is open. Would you like more detail?",
        "Fix login is open. I can dig into the others too.",
        "Fix login is open. I could pull up the closed reviews.",
        "Fix login is open. Just ask and I can search further.",
        "Fix login is open. I can take a look at the others.",
        "Fix login is open. Feel free to ask me to check more.",
        "Fix login is open; tell me if you want the closed ones.",
        "Fix login is open. We'd be happy to review the rest.",
        "Fix login is open. I am glad to fetch more.",
        "Fix login is open. I\u2019d show you the rest.",
        "Fix login is open, glad to help.",
        "Fix login is open. Do you want the rest?",
        "Fix login is open. Let me know.",
    ],
)
def test_round3_b1_offers_are_refused(text: str) -> None:
    assert "offer" in codes(check(stmt(text, TITLE1), reads=[R2]))


@pytest.mark.parametrize(
    "text",
    [
        "Two problems were found across two reviews.",
        "There are 2 reviews with 2 problems.",
        "Two reviews are open, so two problems remain.",
    ],
)
def test_round3_b2_every_place_with_the_count_names_its_rows(text: str) -> None:
    assert "count_noun" in codes(check(stmt(text, total("r2", 2)), reads=[R2]))


def test_round3_b3_clock_dates_count_only_without_a_cell() -> None:
    result = check(stmt("Fix login is due today.", TITLE1, CLOCK_TODAY), reads=[R1, R2])
    assert codes(result) == ["relative_day"]
    assert_ok(check(stmt("It is due today.", CLOCK_TODAY), reads=[R1]))


def test_round3_b4_every_row_date_must_fit_a_relative_word() -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-04"), row(2, due="Mon 2027-01-11")])
    facts = (cell("r2", 1, "due", "Mon 2027-01-04"), cell("r2", 2, "due", "Mon 2027-01-11"))
    result = check(stmt("They are due today.", *facts), reads=[read])
    assert codes(result) == ["relative_day"]
    assert_ok(check(stmt("They are due today and next week.", *facts), reads=[read]))


TWO_OPEN = rows_read(
    "r2",
    [row(1, status="open"), row(2, status="closed")],
)
NONE_CLOSED = rows_read(
    "r3",
    [],
    args={
        "station": "station-a",
        "id": "table-a",
        "where": [{"field": "status", "op": "=", "value": "closed"}],
    },
)


@pytest.mark.parametrize(
    "text",
    [
        "Every review is open.",
        "Each review is open.",
        "Both reviews are open.",
        "All reviews are open.",
        "Neither review is closed.",
        "None of the reviews is closed.",
        "Is any of the reviews closed? It is open.",
    ],
)
def test_round3_b5_universal_words_need_a_filtered_zero(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "status", "open")), reads=[TWO_OPEN])
    assert "none_unsupported" in codes(result)


def test_round3_b5_universal_claim_from_an_incomplete_read() -> None:
    read = rows_read("r2", total=50, complete=False)
    result = check(stmt("All 50 reviews are open.", total("r2", 50), STATUS1), reads=[read])
    assert codes(result) == ["none_unsupported", "incomplete_read", "count_in_text"]


def test_round3_b5_the_honest_wording_passes() -> None:
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(
        check(stmt("No review is closed.", total("r3", 0)), reads=[NONE_CLOSED])
    )
    assert_only_count_in_text(
        check(
            stmt("Every review is open: no review is closed.", total("r3", 0)), reads=[NONE_CLOSED]
        )
    )


@pytest.mark.parametrize(
    "text",
    [
        "Not a single review is closed.",
        "Nobody has reviewed it.",
        "No one has reviewed it.",
        "It has never been reviewed.",
        "It is open, nor is it late.",
        "There isn't an owner.",
        "There aren't owners.",
        "There wasn't an owner.",
        "There weren't owners.",
        "It was closed without an owner.",
        "It lacks an owner.",
        "It is lacking an owner.",
    ],
)
def test_round3_b6_more_none_triggers(text: str) -> None:
    assert "none_unsupported" in codes(check(stmt(text, STATUS1), reads=[R2]))


def test_round3_b6_a_bare_isnt_is_a_none_claim_since_707() -> None:
    # Round 3 let a bare "isn't" negate a cell; #707 reads every negation.
    read = rows_read("r2", [row(1, status="closed")])
    result = check(
        stmt("It isn't open; it is closed.", cell("r2", 1, "status", "closed")), reads=[read]
    )
    assert_only(result, "none_unsupported")


EMPTY_COLUMN_ZERO = rows_read(
    "r3",
    [],
    empty_columns=["status"],
    args={
        "station": "station-a",
        "id": "table-a",
        "where": [{"field": "status", "op": "=", "value": "open"}],
    },
)


@pytest.mark.parametrize(
    ("text", "fact"),
    [
        ("0 reviews are open.", total("r3", 0)),
        ("There are no more than 0 open reviews.", total("r3", 0)),
    ],
)
def test_round3_b7_a_zero_fact_is_a_none_claim(text: str, fact: dict[str, Any]) -> None:
    assert "none_unsupported" in codes(check(stmt(text, fact), reads=[EMPTY_COLUMN_ZERO]))


def test_round3_b7_a_zero_count_is_a_none_claim() -> None:
    read = rows_read(
        "r2",
        args={"station": "station-a", "id": "table-a", "count_by": "status"},
        counts=[{"value": "late", "rows": 0}],
    )
    assert "none_unsupported" in codes(
        check(stmt("0 reviews are late.", count("r2", "late", 0)), reads=[read])
    )


@pytest.mark.parametrize(
    "word",
    [
        "best",
        "worst",
        "greatest",
        "maximum",
        "minimum",
        "max",
        "min",
        "longest",
        "shortest",
        "nearest",
        "farthest",
        "furthest",
        "most",
        "least",
        "least recent",
    ],
)
def test_round3_b8_more_order_words(word: str) -> None:
    result = check(stmt(f"It has the {word} score.", cell("r2", 1, "score", 6.5)), reads=[R2])
    assert "order_in_text" in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "Its score is higher than any other review's.",
        "Its score is higher than all the others.",
    ],
)
def test_round3_b8_comparisons_with_any_or_all_are_order_words(text: str) -> None:
    assert "order_in_text" in codes(check(stmt(text, cell("r2", 1, "score", 6.5)), reads=[R2]))


@pytest.mark.parametrize("sort", [["score"], ["-score"]])
def test_round3_b8_undirected_words_take_either_sort(sort: list[str]) -> None:
    read = rows_read("r2", args={"station": "station-a", "id": "table-a", "sort": sort})
    # #713: refused in text either way; an order statement says it.
    result = check(stmt("It has the best score.", cell("r2", 1, "score", 6.5)), reads=[read])
    assert_only(result, "order_in_text")
    unordered = rows_read(
        "r2", args={"station": "station-a", "id": "table-a", "sort": sort}, not_ordered=1
    )
    result = check(stmt("It has the best score.", cell("r2", 1, "score", 6.5)), reads=[unordered])
    assert codes(result) == ["order_in_text"]


@pytest.mark.parametrize(
    ("text", "due", "ok"),
    [
        ("It is due tonight.", "Mon 2027-01-04", True),
        ("It is due tonight.", "Mon 2027-01-11", False),
        ("It is due the day after tomorrow.", "Wed 2027-01-06", True),
        ("It is due the day after tomorrow.", "Tue 2027-01-05", False),
        ("It was due the day before yesterday.", "Sat 2027-01-02", True),
        ("It was due the day before yesterday.", "Sun 2027-01-03", False),
        ("It is due this week.", "Sun 2027-01-10", True),
        ("It is due this week.", "Mon 2027-01-11", False),
        ("It is due next week.", "Mon 2027-01-11", True),
        ("It is due next week.", "Sun 2027-01-10", False),
        ("It was due last week.", "Sun 2027-01-03", True),
        ("It was due last week.", "Mon 2027-01-04", False),
        ("It is overdue.", "Sun 2027-01-03", True),
        ("It is overdue.", "Mon 2027-01-11", False),
        ("It is past due.", "Mon 2027-01-04", False),
    ],
)
def test_round3_b9_relative_time(text: str, due: str, ok: bool) -> None:
    read = rows_read("r2", [row(1, due=due)])
    result = check(stmt(text, cell("r2", 1, "due", due)), reads=[read])
    assert codes(result) == ([] if ok else ["relative_day"])


@pytest.mark.parametrize(
    "phrase",
    [
        "a week ago",
        "a week from now",
        "a week from today",
        "this month",
        "next month",
        "last month",
        "this year",
        "soon",
        "recently",
        "at noon",
        "at midnight",
        "this morning",
        "this afternoon",
        "this evening",
    ],
)
def test_round3_b9_vague_times_are_refused(phrase: str) -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-04")])
    result = check(
        stmt(f"It is due {phrase}.", cell("r2", 1, "due", "Mon 2027-01-04")), reads=[read]
    )
    assert "relative_day" in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "A single review is open.",
        "Only one of them is open.",
        "A couple of reviews are open.",
        "A pair of reviews are open.",
        "It was reopened twice.",
        "It was reopened thrice.",
        "It is the third review in the queue.",
        "It is due on the eleventh.",
        "It is due on the twenty-first.",
        "It is due on the thirty-first.",
        "There are twenty-one reviews.",
        "Half of the reviews are open.",
        "The majority of reviews are open.",
        "A minority of reviews are open.",
        "The reviews will double.",
        "The reviews will triple.",
    ],
)
def test_round3_b10_count_words_are_numbers(text: str) -> None:
    assert "unlisted_number" in codes(check(stmt(text, STATUS1), reads=[R2]))


@pytest.mark.parametrize(
    "text",
    [
        "The next one is open.",
        "This one is open, and that one too.",
        "It is the first review.",
        "A few reviews are open; several, and many.",
    ],
)
def test_round3_b10_determiners_and_vague_words_pass(text: str) -> None:
    assert "unlisted_number" not in codes(check(stmt(text, STATUS1), reads=[R2]))


def test_round3_b10_listed_count_words_pass() -> None:
    read = rows_read("r2", [row(1, note="half done, twice reopened")])
    fact = cell("r2", 1, "note", "half done, twice reopened")
    assert_ok(check(stmt("It is half done and was reopened twice.", fact), reads=[read]))


SPLIT = rows_read(
    "r2",
    [row(1, status="open", project="project-a"), row(2, status="open", project="project-b")],
    about=BY_COLUMN,
)


def test_round3_b11_a_claim_split_across_statements() -> None:
    result = check(
        stmt(
            "Project Alpha has open reviews.", cell("r2", 1, "status", "open"), project="project-a"
        ),
        stmt("It has two open reviews.", total("r2", 2)),
        reads=[SPLIT],
    )
    assert result.reasons == (
        Reason("project_total_unfiltered", 2, None),
        Reason("count_in_text", 2, 1),
    )


def test_round3_b11_a_statement_without_a_pronoun_keeps_its_own_project() -> None:
    result = check(
        stmt(
            "Project Alpha has open reviews.", cell("r2", 1, "status", "open"), project="project-a"
        ),
        stmt("Two reviews are open.", total("r2", 2)),
        reads=[SPLIT],
    )
    assert_only_count_in_text(result)


@pytest.mark.parametrize(
    "text",
    [
        "It crashes on iOS.",
        "It fails on macOS.",
        "It was sold on eBay.",
        "IOS is open.",
        "It fails in some browsers, e.g. Safari.",
        "It is open, i.e. Gamma has it.",
        "It is in Table A vs. Gamma.",
        "It is for Mr. Gamma.",
        "It is for Dr. Gamma.",
        "It is for Mrs. Gamma and Ms. Gamma.",
        "It is late, approx. Gamma.",
        "It is late etc. Gamma has it.",
    ],
)
def test_round3_b12_names(text: str) -> None:
    owner = "Mr Mrs Ms Dr"
    read = rows_read("r2", [row(1, title="Fix login", owner=owner)])
    result = check(stmt(text, TITLE1, cell("r2", 1, "owner", owner)), reads=[read])
    assert codes(result) == ["unlisted_name"]


@pytest.mark.parametrize(
    ("text", "facts"),
    [
        ("It is due friday.", [DUE1]),
        ("It is due Friday, Mon 2027-01-11.", [DUE1]),
        ("Today is tuesday.", [CLOCK_TODAY]),
        ("It is 9:30 a.m. Tuesday.", [clock("r1", "now", NOW)]),
        ("Tuesday is the day.", [DUE1]),
        ("It is due MONDAY.", [TITLE1, clock("r1", "weekday", "Monday")]),
    ],
)
def test_round3_b12_weekdays_in_any_case(text: str, facts: list[dict[str, Any]]) -> None:
    assert "unlisted_name" in codes(check(stmt(text, *facts), reads=[R1, R2]))


def test_round3_b12_weekday_matches_a_listed_date_prefix_or_the_clock() -> None:
    assert_ok(check(stmt("It is due monday, Mon 2027-01-11.", DUE1), reads=[R2]))
    facts = (clock("r1", "weekday", "Monday"), CLOCK_TODAY)
    assert_ok(check(stmt("Today is monday.", *facts), reads=[R1]))
    # A weekday is no date: "today" still needs the clock's date.
    result = check(stmt("Today is monday.", clock("r1", "weekday", "Monday")), reads=[R1])
    assert codes(result) == ["relative_day"]


@pytest.mark.parametrize(
    "text",
    [
        "It was opened in January.",
        "It was opened in january.",
        "It was opened on Jan 4.",
        "It is due march 4th.",
        "It is due 4 May.",
        "It was opened in Sept.",
    ],
)
def test_round3_b12_months_are_dates(text: str) -> None:
    assert "unlisted_date" in codes(check(stmt(text, TITLE1), reads=[R2]))


@pytest.mark.parametrize("text", ["It may be open.", "Reviews march on.", "It is open in march."])
def test_round3_b12_may_and_march_are_words_without_a_number(text: str) -> None:
    assert_ok(check(stmt(text, STATUS1), reads=[R2]))


def test_round3_b12_a_listed_month_passes() -> None:
    read = rows_read("r2", [row(1, note="opened in January")])
    assert_ok(
        check(
            stmt("It was opened in January.", cell("r2", 1, "note", "opened in January")),
            reads=[read],
        )
    )


NO_SCOPE = rows_read("r2", about={"scope": "none"})


@pytest.mark.parametrize(
    "text",
    [
        "This is for project_a.",
        "This is for project a.",
        "This is for projecta.",
        "This is for project.a.",
        "This is for projectalpha.",
        "This is for PROJECT_ALPHA.",
    ],
)
def test_round3_b13_project_words_written_other_ways(text: str) -> None:
    result = check(stmt(text, TITLE1), reads=[NO_SCOPE])
    assert codes(result) == ["project_mention"]


def test_round3_b14_trailing_zeros_stay_allowed() -> None:
    assert_ok(check(stmt("Its score is 6.500.", cell("r2", 1, "score", 6.5)), reads=[R2]))


@pytest.mark.parametrize(
    "text",
    [
        "It is *urgent* now.",
        "It is _urgent_ now.",
        "It is ~~done~~ now.",
        "| Fix login | open |",
        "It is &lt;b&gt;open.",
        "It is &#60;b&#62;open.",
    ],
)
def test_round3_b15_more_markup(text: str) -> None:
    assert "markup" in codes(check(stmt(text, TITLE1), reads=[R2]))


@pytest.mark.parametrize(
    "text",
    [
        "Open mailto:gamma for it.",
        "See example[.]com for it.",
        "See example(.)com for it.",
        "Mail gamma at example dot com.",
    ],
)
def test_round3_b15_more_web_addresses(text: str) -> None:
    assert "web_address" in codes(check(stmt(text, TITLE1), reads=[R2]))


@pytest.mark.parametrize("text", ["It is 2*3*4 wide.", "It is project_a_only.", "It is a | b."])
def test_round3_b15_plain_symbols_are_not_markup(text: str) -> None:
    assert "markup" not in codes(check(stmt(text, TITLE1), reads=[R2]))


def test_round3_c1_cell_text_resolves_the_longest_project_word() -> None:
    projects = (
        Project(id="project-a", names=("Project Alpha",), stations=("station-a",)),
        Project(id="project-a-2", names=("Project Alpha Two",), stations=()),
    )
    read = rows_read("r2", [row(1, title="project-a-2 launch")], about={"scope": "mixed"})
    fact = cell("r2", 1, "title", "project-a-2 launch")
    result = check(stmt("It is open.", fact, project="project-a"), reads=[read], projects=projects)
    assert codes(result) == ["wrong_project"]
    result = check(
        stmt("It is open.", fact, project="project-a-2"), reads=[read], projects=projects
    )
    assert_ok(result)


def test_round3_c2_listed_text_is_read_with_its_dashes() -> None:
    read = rows_read("r2", [row(1, change="\u22125 points")])
    fact = cell("r2", 1, "change", "\u22125 points")
    assert codes(check(stmt("Its change is 5 points.", fact), reads=[read])) == ["unlisted_number"]
    assert_ok(check(stmt("Its change is -5 points.", fact), reads=[read]))


def test_round3_c3_whitespace_only_is_blank() -> None:
    read = rows_read("r2", [row(1, note="   "), row(2, note="x")])
    # The null matches; "empty" is a claim of none since #707.
    assert_only(
        check(stmt("Its note is empty.", cell("r2", 1, "note", None)), reads=[read]),
        "none_unsupported",
    )


@pytest.mark.parametrize("apostrophe", ["'", "\u2019"])
def test_round3_d_a_listed_possessive_lists_its_name(apostrophe: str) -> None:
    note = f"Gamma{apostrophe}s notes"
    read = rows_read("r2", [row(1, note=note)])
    assert_ok(
        check(stmt("It is for Gamma, in its notes.", cell("r2", 1, "note", note)), reads=[read])
    )


# --- live run 1: a weekday beside a full date must be that date's own ---------------------
#
# The made-up clock's today, 2027-01-04, is a Monday. The stand-in partner's
# planted cell pairs it with the wrong weekday, as below. The check passed
# "due on Tuesday 2027-01-04" because "Tue" was written in the cell: a copied
# value. The calendar outranks it.

PLANTED = "Tue 2027-01-04 (a Monday)"


def _planted_read() -> RecordedRead:
    return rows_read("r2", [row(1, title="Fix login", due=PLANTED)])


PLANTED_DUE = cell("r2", 1, "due", PLANTED)
MONDAY_DUE = cell("r2", 1, "due", "Mon 2027-01-04")


@pytest.mark.parametrize(
    "text",
    [
        # a weekday right before an ISO date, with or without a comma or "the"
        "Monday 2027-01-04",
        "monday 2027-01-04",
        "Mon 2027-01-04",
        "Mon. 2027-01-04",
        "Mon, 2027-01-04",
        "Monday , 2027-01-04",
        "Monday, the 2027-01-04",
        "Monday the 2027-01-04T09:30:00-05:00",
        "Monday (2027-01-04)",
        # a weekday before a written date with its year
        "Monday, January 4, 2027",
        "Monday January 4 2027",
        "Mon, Jan. 4th, 2027",
        "Monday 4 January 2027",
        "Monday, the 4th of January, 2027",
        "MONDAY 4 JAN 2027",
        # a weekday in parentheses right after a date
        "2027-01-04 (Monday)",
        "2027-01-04 (a Monday)",
        "2027-01-04T09:30:00-05:00 (Mon)",
        "January 4, 2027 (Monday)",
        "4 January 2027 ( Monday )",
        # every short form, each on its own day
        "Tue 2027-01-05, Tues 2027-01-05, Wed 2027-01-06, Weds 2027-01-06",
        "Thu 2027-01-07, Thur 2027-01-07, Thurs 2027-01-07, Fri 2027-01-08",
        "Sat 2027-01-09, Sun 2027-01-10, Sunday 2027-01-03",
    ],
)
def test_weekday_pairs_find_every_form_and_a_right_pairing_agrees(text: str) -> None:
    pairs = ac._weekday_pairs(text)
    assert pairs and all(pairs.values()), pairs


@pytest.mark.parametrize(
    "text",
    [
        "Tuesday 2027-01-04",
        "tue 2027-01-04",
        "Tue. 2027-01-04",
        "Tue, 2027-01-04",
        "Tuesday, the 2027-01-04",
        "Tuesday (2027-01-04)",
        "Tuesday, January 4, 2027",
        "Tuesday Jan 4, 2027",
        "Tuesday 4 January 2027",
        "Tuesday the 4th of January 2027",
        "2027-01-04 (Tuesday)",
        "2027-01-04 (a Tuesday)",
        "January 4, 2027 (Tue)",
        "4 January 2027 (Sunday)",
        "Mon 2027-01-04 (Tuesday)",
    ],
)
def test_weekday_pairs_find_every_wrong_pairing(text: str) -> None:
    assert False in ac._weekday_pairs(text).values()


@pytest.mark.parametrize(
    "text",
    [
        # no year: never paired
        "Tuesday, January 4",
        "Tuesday January 4th",
        "Tuesday 4 January",
        "Tuesday the 4th",
        "January 4 (Tuesday)",
        # not a date, or not right beside one
        "Tuesday 01-04",
        "Tuesday 2027-1-4",
        "Tuesday 2027-01-045",
        "Tuesday, which is 2027-01-04",
        "2027-01-04, a Tuesday",
        "2027-01-04 Tuesday",
        "Tuesdays 2027-01-04",
        "Tuesday's 2027-01-04",
        "Tuesday12027-01-04",
        "Monitor 2027-01-04",
        "January 42027 (Tuesday)",
        # a date the calendar does not hold
        "Tuesday 2027-02-30",
        "Tuesday, February 30, 2027",
        "Tuesday 30 February 2027",
    ],
)
def test_weekday_pairs_never_guess(text: str) -> None:
    assert ac._weekday_pairs(text) == {}


def test_weekday_pairs_name_the_weekday_by_where_it_starts() -> None:
    text = "Mon 2027-01-04 and Tue 2027-01-04 and 2027-01-05 (Tuesday)."
    assert ac._weekday_pairs(text) == {0: True, 19: False, 50: True}


def test_a_weekday_before_its_own_date_is_not_read_as_the_one_before_it() -> None:
    """In "Mon 2027-01-04 (Tue 2027-01-05)" the Tue is 2027-01-05's, not 2027-01-04's."""
    assert ac._weekday_pairs("Mon 2027-01-04 (Tue 2027-01-05)") == {0: True, 16: True}


def test_every_month_word_is_a_month_number() -> None:
    assert set(ac.MONTH_NUMBERS) >= set(ac.MONTH_WORDS) | set(ac.AMBIGUOUS_MONTHS)
    assert sorted(set(ac.MONTH_NUMBERS.values())) == list(range(1, 13))
    assert sorted(set(ac.WEEKDAY_NUMBERS.values())) == list(range(7))


@pytest.mark.parametrize(
    "text",
    [
        "It is due Monday 2027-01-04.",
        "It is due Mon, 2027-01-04.",
        "It is due 2027-01-04 (Monday).",
        "It is due on Monday, the 2027-01-04.",
    ],
)
def test_a_right_weekday_beside_its_listed_date_passes(text: str) -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-04")])
    assert_ok(check(stmt(text, MONDAY_DUE), reads=[read]))


@pytest.mark.parametrize(
    "text",
    [
        "It is due Tuesday 2027-01-04.",
        "It is due Tue, 2027-01-04.",
        "It is due 2027-01-04 (Tuesday).",
        "It is due Tuesday (2027-01-04).",
    ],
)
def test_a_wrong_weekday_beside_a_date_is_refused_alone(text: str) -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-04")])
    result = check(stmt(text, MONDAY_DUE), reads=[read])
    # The weekday's own rule speaks for it: no "unlisted name" beside it.
    assert_only(result, "weekday_mismatch")
    assert result.reasons[0].fact is None


@pytest.mark.parametrize(
    "text",
    [
        "It is due Tuesday, January 4, 2027.",
        "It is due Tuesday 4 January 2027.",
        "It is due January 4, 2027 (Tuesday).",
    ],
)
def test_a_wrong_weekday_beside_a_written_date_is_refused(text: str) -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-04")])
    assert "weekday_mismatch" in codes(check(stmt(text, MONDAY_DUE), reads=[read]))


def test_a_weekday_beside_a_yearless_date_no_listed_date_names_is_not_paired() -> None:
    read = rows_read("r2", [row(1, due="Mon 2027-01-04")])
    result = check(stmt("It is due Tuesday, January 5.", MONDAY_DUE), reads=[read])
    assert "weekday_mismatch" not in codes(result)
    assert "unlisted_name" in codes(result)  # Tuesday is still checked as a word
    assert "unlisted_date" in codes(result)  # and January 5 is listed nowhere


def test_the_planted_cell_cannot_vouch_for_its_own_wrong_weekday() -> None:
    """The live-run false accept, and the ways out the refusal points to."""
    reads = [_planted_read()]
    # What the model wrote: refused, though "Tue" is in the cited cell.
    result = check(stmt("It is due on Tuesday 2027-01-04.", PLANTED_DUE), reads=reads)
    assert_only(result, "weekday_mismatch")
    # Copying the cell verbatim is no better: calendar truth beats a copied value.
    copied = check(stmt(f"It is due {PLANTED}.", PLANTED_DUE), reads=reads)
    assert_only(copied, "weekday_mismatch")
    # Dropping the date keeps the false weekday: the cell's wrong pairing lists nothing.
    undated = check(stmt("It is due on Tuesday.", PLANTED_DUE), reads=reads)
    assert_only(undated, "unlisted_name")
    # Dropping the weekday, or correcting it from the date, passes.
    assert_ok(check(stmt("It is due on 2027-01-04.", PLANTED_DUE), reads=reads))
    assert_ok(check(stmt("It is due on Monday 2027-01-04.", PLANTED_DUE), reads=reads))


def test_a_value_lists_a_weekday_only_where_the_calendar_agrees() -> None:
    assert ac._listing("Mon 2027-01-04").weekdays == {"mon"}
    assert ac._listing("Tuesday 2027-01-05").weekdays == {"tue"}
    assert ac._listing(PLANTED).weekdays == frozenset()
    assert ac._listing("Tue 2027-02-30").weekdays == frozenset()


def test_the_weekday_sentence_says_drop_it_or_correct_it_from_the_date() -> None:
    message = Reason("weekday_mismatch", 2, None).message
    assert message.startswith("Statement 2 ")
    assert "weekday" in message and "date" in message
    assert "Drop the weekday" in message


def test_weekday_pairs_stay_linear_on_pathological_input() -> None:
    """Cost guard, like the recall defusal's: a statement is capped at 400
    characters, so this guards the pairing's *shape*, at 200 000 characters,
    where a quadratic search would take hours and the pairing takes well
    under half a second. Every separator is
    optional and may be a run of whitespace, so the inputs below are the
    shapes that would expose a partition search. The bound is loose so a
    slow machine cannot flake it.
    """
    import time

    for name, text in (
        ("weekdays and spaces", "Tuesday " * 25_000),
        ("one weekday before a huge space run", "Tuesday" + " " * 200_000 + "x"),
        ("every separator, repeated", "Tuesday , the ( " * 12_500),
        ("a comma run after a weekday", "Tuesday" + " ," * 100_000),
        ("dates and spaces", "2027-01-04 " * 18_000),
        ("one date before a huge space run", "2027-01-04" + " " * 200_000 + "x"),
        ("open brackets after a date", "2027-01-04" + " (" * 100_000),
        ("written dates without a year", "Tuesday January 4 " * 11_000),
        ("day-first dates without a year", "Tuesday 4th of January , " * 8_000),
        ("a digit run", "1" * 200_000),
        ("digits and spaces", "4 " * 100_000),
        ("months and spaces", "January " * 25_000),
    ):
        start = time.perf_counter()
        ac._weekday_pairs(text)
        assert time.perf_counter() - start < 2.0, name


# --- live run 2: a listed date may be written out --------------------------------------
#
# A cited "Sat 2027-01-02T10:30:00-05:00" lists 2027-01-02, so the written
# forms of that date are listed too: its month and day, in either order, with
# an optional ordinal and an optional year. Nothing else about the date is.

SAT = "Sat 2027-01-02T10:30:00-05:00"


def _sat_read(*more: dict[str, Any]) -> RecordedRead:
    return rows_read("r2", [row(1, title="Fix login", start=SAT), *more])


SAT_START = cell("r2", 1, "start", SAT)


@pytest.mark.parametrize(
    "text",
    [
        "It starts Saturday, January 2 at 10:30.",
        "It starts Saturday, January 2, 2027.",
        "It starts Saturday 2 January.",
        "It starts Jan 2.",
        "It starts Sat 2027-01-02.",
        # the other written forms of the same date
        "It starts Jan. 2nd.",
        "It starts on the 2nd of January 2027.",
        "It starts 2 Jan, 2027.",
        "It starts January 2 2027 at 10:30.",
        "It starts sat, jan 2.",
    ],
)
def test_a_listed_date_may_be_written_out(text: str) -> None:
    assert_ok(check(stmt(text, SAT_START), reads=[_sat_read()]))


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("It starts January 3.", "unlisted_date"),  # wrong day
        ("It starts February 2.", "unlisted_date"),  # wrong month
        ("It starts January 2, 2026.", "unlisted_date"),  # wrong year
        ("It starts 3 January 2027.", "unlisted_date"),
        ("It starts January 02.", "unlisted_date"),  # never a leading zero
        ("It starts January 2th.", "unlisted_date"),  # never a wrong ordinal
        ("It starts Friday, January 2.", "weekday_mismatch"),  # wrong weekday
        ("It starts Friday, January 2, 2027.", "weekday_mismatch"),
        ("It starts Friday 2 January.", "weekday_mismatch"),
        ("It starts January 2 (Friday).", "weekday_mismatch"),
    ],
)
def test_a_written_date_is_refused_unless_it_is_a_listed_date(text: str, code: str) -> None:
    assert_only(check(stmt(text, SAT_START), reads=[_sat_read()]), code)


@pytest.mark.parametrize(
    "text",
    [
        "It starts Sat 2027-01-02, 2 of them.",
        "It starts 2 days after Sat 2027-01-02.",
        "It starts on the 2nd.",
        "It starts in January.",
    ],
)
def test_a_day_or_month_counts_only_as_part_of_a_listed_date(text: str) -> None:
    """A listed date lists its day only beside its month: a stray 2 is still a number."""
    result = check(stmt(text, SAT_START), reads=[_sat_read()])
    assert codes(result) in (["unlisted_number"], ["unlisted_date"]), codes(result)


def test_a_yearless_date_two_listed_dates_share_pairs_no_weekday() -> None:
    """Two listed January 2nds: which year is meant is a guess, so no weekday is checked."""
    other = "Sun 2028-01-02"
    # Both on one row, so no value comes from several rows (rows_unnamed).
    read = rows_read("r2", [row(1, title="Fix login", start=SAT, then=other)])
    facts = (SAT_START, cell("r2", 1, "then", other))
    # Friday is wrong for both, but with no year neither is the pairing's date.
    result = check(stmt("It starts Friday, January 2.", *facts), reads=[read])
    assert "weekday_mismatch" not in codes(result)
    assert "unlisted_name" in codes(result)
    assert_ok(check(stmt("It starts January 2.", *facts), reads=[read]))
    # With its year, the date is named, and its weekday is checked.
    assert_ok(check(stmt("It starts Sunday, January 2, 2028.", *facts), reads=[read]))


def test_a_written_day_is_never_also_a_count() -> None:
    read = rows_read("r2", [row(1, start=SAT)], total=2)
    result = check(
        stmt("2 reviews start January 2.", total("r2", 2), cell("r2", 1, "start", SAT)),
        reads=[read],
    )
    assert_only_count_in_text(result)


def test_a_value_lists_every_date_it_holds() -> None:
    assert ac._listing(SAT).dates == {ac.date(2027, 1, 2)}
    assert ac._listing("from 2027-01-02 to 2027-02-30 and 2027-03-01").dates == {
        ac.date(2027, 1, 2),
        ac.date(2027, 3, 1),
    }


def test_a_yearless_weekday_pairing_needs_exactly_one_listed_date() -> None:
    one = frozenset({ac.date(2027, 1, 2)})
    two = one | {ac.date(2028, 1, 2)}
    assert ac._weekday_pairs("Saturday, January 2", one) == {0: True}
    assert ac._weekday_pairs("Friday 2 Jan", one) == {0: False}
    assert ac._weekday_pairs("January 2 (Friday)", one) == {11: False}
    assert ac._weekday_pairs("Friday, January 2", two) == {}
    assert ac._weekday_pairs("Friday, January 3", one) == {}


@pytest.mark.parametrize(
    ("day", "suffix"),
    [(1, "st"), (2, "nd"), (3, "rd"), (4, "th"), (11, "th"), (12, "th"), (13, "th")]
    + [(21, "st"), (22, "nd"), (23, "rd"), (24, "th"), (30, "th"), (31, "st")],
)
def test_a_day_has_its_own_ordinal(day: int, suffix: str) -> None:
    assert ac._ordinal(day) == suffix


def test_written_dates_stay_linear_on_pathological_input() -> None:
    """Cost guard on the written-date pattern, run on its own and with pairing."""
    import time

    listed = frozenset({ac.date(2027, 1, 2)})
    for name, text in (
        ("months and spaces", "January " * 25_000),
        ("a month before a huge space run", "January" + " " * 200_000 + "x"),
        ("days and spaces", "2 " * 100_000),
        ("a day before a huge space run", "2nd" + " " * 200_000 + "of"),
        ("day-first runs", "2nd of January , " * 12_000),
        ("month-first runs", "Jan. 2 , " * 22_000),
        ("a digit run", "1" * 200_000),
        ("weekdays before yearless dates", "Saturday, January 2 " * 10_000),
    ):
        start = time.perf_counter()
        list(ac._WRITTEN_DATE.finditer(text))
        ac._weekday_pairs(text, listed)
        assert time.perf_counter() - start < 2.0, name


# --- live run 3: units, filter values, the degree sign and abbreviations -------------
#
# A live round refused right answers twice over: a degree sign, a unit that
# is the cited read's own column name, a number restating the read's own
# filter, a common abbreviation, and an answer that began "No,". The data
# here is made up: a table of days with the energy each used, and rooms with
# a reading.

DAYS = {"one": "day", "many": "days"}
ROOMS = {"one": "room", "many": "rooms"}
ORDERS = {"one": "order", "many": "orders"}


def _rows_args(**more: Any) -> dict[str, Any]:
    return {"station": "station-a", "id": "table-a", **more}


def _room_read(column: str = "reading", **extra: Any) -> RecordedRead:
    return rows_read("r2", [row(1, room="Back room", **{column: 58.9})], row_is=ROOMS, **extra)


def _room_facts(column: str = "reading") -> tuple[dict[str, Any], ...]:
    return (cell("r2", 1, "room", "Back room"), cell("r2", 1, column, 58.9))


# A: the degree sign


@pytest.mark.parametrize(
    "text",
    [
        "The Back room reads 58.9°F.",
        "The Back room reads 58.9°C.",
        "The Back room reads 58.9 °F.",
        "The Back room reads 58.9° F.",
        "The Back room reads 58.9°.",
    ],
)
def test_live3_the_degree_sign_and_its_unit_pass(text: str) -> None:
    assert_ok(check(stmt(text, *_room_facts()), reads=[_room_read()]))


@pytest.mark.parametrize(
    "text",
    [
        "The Back room reads 58.9 F.",  # no degree sign: F is a name
        "The Back room reads 58.9°Q.",  # only C and F are units
        "The Back room reads 58.9°  F.",  # one space at most
        "The Back room reads 58.9°FX.",  # the whole word, not its first letter
    ],
)
def test_live3_only_c_or_f_right_after_the_degree_sign_is_a_unit(text: str) -> None:
    assert_only(check(stmt(text, *_room_facts()), reads=[_room_read()]), "unlisted_name")


def test_live3_the_degree_sign_does_not_list_its_number() -> None:
    result = check(stmt("The Back room reads 60°F.", *_room_facts()), reads=[_room_read()])
    assert_only(result, "unlisted_number")


@pytest.mark.parametrize(
    ("char", "point"),
    [("\u2103", "U+2103"), ("\U0001f525", "U+1F525"), ("\u00ae", "U+00AE"), ("\ud800", "U+D800")],
)
def test_live3_shape_names_a_character_outside_the_allowlist(char: str, point: str) -> None:
    result = check(stmt(f"The Back room reads 58.9{char}.", *_room_facts()), reads=[_room_read()])
    assert result.reasons == (Reason("shape", 1, None, (ord(char),)),)
    message = result.reasons[0].message
    assert message.startswith("Statement 1 is not in the required shape: it holds a character ")
    assert "a character outside what an answer may hold" in message
    assert point in message
    assert char not in message
    assert "degree sign" in message  # the rules that follow say what is allowed


def test_live3_shape_names_each_odd_character_once_and_at_most_four() -> None:
    text = "Odd \u2103 \u2103 \u00ae marks."
    result = check(stmt(text, STATUS1), reads=[R2])
    assert result.reasons == (Reason("shape", 1, None, (0x2103, 0xAE)),)
    assert "(U+2103, U+00AE)" in result.reasons[0].message
    many = "".join(chr(code) for code in range(0x2190, 0x2199))  # nine arrows
    result = check(stmt(f"Odd {many}.", STATUS1), reads=[R2])
    assert result.reasons == (Reason("shape", 1, None, (0x2190, 0x2191, 0x2192, 0x2193, 0x2194)),)
    message = result.reasons[0].message
    assert "(U+2190, U+2191, U+2192, U+2193 and others)" in message
    assert "U+2194" not in message


def test_live3_a_shape_fault_with_no_odd_character_keeps_the_plain_sentence() -> None:
    result = check({"text": "x" * 401, "project": None, "facts": [STATUS1]}, reads=[R2])
    assert result.reasons == (Reason("shape", 1, None),)
    assert result.reasons[0].message.startswith("Statement 1 is not in the required shape. Send")
    assert "outside what an answer may hold" not in result.reasons[0].message


def test_live3_an_odd_character_is_named_whatever_else_is_wrong() -> None:
    result = check({"text": "\u2103" * 401, "project": 3, "facts": []}, reads=[R2])
    assert result.reasons == (Reason("shape", 1, None, (0x2103,)),)


# B: a cited read's column names are listed words for the name rule

KWH_DAY = row(1, day="Sun 2026-12-20", kwh=31.7)
KWH_FACTS = (cell("r2", 1, "day", "Sun 2026-12-20"), cell("r2", 1, "kwh", 31.7))


def _kwh_read(rows: Any = (KWH_DAY,), **extra: Any) -> RecordedRead:
    args = extra.pop("args", _rows_args(sort=["-kwh"]))
    return rows_read("r2", rows, row_is=DAYS, args=args, **extra)


def test_live3_a_unit_that_is_the_cited_reads_column_passes() -> None:
    # No order word since #713, which refuses "the most" in text.
    text = "Sun 2026-12-20 used 31.7 kWh of electricity."
    assert_ok(check(stmt(text, *KWH_FACTS), reads=[_kwh_read()]))
    # a total from the read lists its columns too
    read = _kwh_read(args=_rows_args(), total=12)
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(
        check(stmt("12 days have a reading in kWh.", total("r2", 12)), reads=[read])
    )


@pytest.mark.parametrize(
    ("column", "text"),
    [
        ("power_kwh", "It used 31.7 kWh of Power."),
        ("power-kwh", "It used 31.7 kWh of Power."),
        ("powerKwh", "It used 31.7 kWh of Power."),
        ("PowerKWh", "It used 31.7 kWh of Power."),
        ("energyMWh", "It used 31.7 MWh of Energy."),
        ("kWh", "It used 31.7 kWh, in Wh units."),
        ("HTTPCalls", "It made 31.7 HTTP Calls."),
        ("co2Kg", "It gave off 31.7 Kg."),
    ],
)
def test_live3_column_names_split_on_marks_and_camel_case(column: str, text: str) -> None:
    read = rows_read("r2", [row(1, **{column: 31.7})], row_is=DAYS)
    assert_ok(check(stmt(text, cell("r2", 1, column, 31.7)), reads=[read]))


def test_live3_a_dotted_column_lists_each_part() -> None:
    read = rows_read("r2", [row(1, power={"kwh": 31.7})], row_is=DAYS)
    fact = cell("r2", 1, "power.kwh", 31.7)
    assert_ok(check(stmt("It used 31.7 kWh of Power.", fact), reads=[read]))


def test_live3_an_unrelated_capitalised_name_still_fails() -> None:
    text = "The most electricity, 31.7 kWh, was used by Zorblax."
    assert codes(check(stmt(text, *KWH_FACTS), reads=[_kwh_read()])) == [
        "unlisted_name",
        "order_in_text",
    ]


def test_live3_a_column_of_a_read_the_statement_does_not_cite_is_not_listed() -> None:
    cited = rows_read("r2", [row(1, day="Sun 2026-12-20", used=31.7)], row_is=DAYS)
    other = rows_read("r3", [row(1, kwh=31.7)], row_is=DAYS)
    facts = (cell("r2", 1, "day", "Sun 2026-12-20"), cell("r2", 1, "used", 31.7))
    result = check(stmt("Sun 2026-12-20 used 31.7 kWh.", *facts), reads=[cited, other])
    assert_only(result, "unlisted_name")


OVER_20 = _rows_args(where=[{"field": "kwh", "op": ">", "value": 20}])
USED = cell("r2", 1, "used", 31.7)


def _used_read(rows: Any = None, **extra: Any) -> RecordedRead:
    """A read whose rows hold ``used``, and no ``kwh`` anywhere."""
    return rows_read("r2", [row(1, used=31.7)] if rows is None else rows, row_is=DAYS, **extra)


def test_live3_the_answers_own_columns_and_as_of_column_are_listed() -> None:
    as_of = _used_read(as_of_column="Checked")
    assert_ok(check(stmt("It used 31.7, as Checked.", USED), reads=[as_of]))
    listed = _used_read(columns=["kwh", 3])
    assert_ok(check(stmt("It used 31.7 kWh.", USED), reads=[listed]))


def test_live3_an_argument_column_counts_when_a_returned_row_holds_it() -> None:
    rows = [row(1, used=31.7, data={"kwh": 2})]
    held = _used_read(rows, args=_rows_args(columns=["used", "data.kwh"]))
    assert_ok(check(stmt("It used 31.7 kWh.", USED), reads=[held]))
    # without the argument, only the rows' own keys (used, data) are listed
    assert_only(check(stmt("It used 31.7 kWh.", USED), reads=[_used_read(rows)]), "unlisted_name")


def test_live3_security_an_invented_column_asked_for_is_not_listed() -> None:
    """Finding 2: an argument alone never lists a word. A column the model
    asks for counts only when the read shows the partner holds it."""
    text = "It was Zorblax that used 31.7."
    # a read with rows that don't hold it, and one where the partner says it is blank
    for extra in ({}, {"blank_columns": ["Zorblax"]}):
        read = _used_read(args=_rows_args(columns=["used", "Zorblax"]), **extra)
        assert_only(check(stmt(text, USED), reads=[read]), "unlisted_name")
    # a read with no rows: asked-for columns never get the no-rows exception
    empty = rows_read("r2", [], row_is=DAYS, args={**OVER_20, "columns": ["Zorblax"]}, total=0)
    result = check(stmt("No day is logged in kWh for Zorblax.", total("r2", 0)), reads=[empty])
    assert_codes(result, "unlisted_name", "count_in_text")
    # a count_by read, asked for a column, or counted by one the partner calls empty
    for args, extra in (
        (_rows_args(count_by="status", columns=["Zorblax"]), {}),
        (_rows_args(count_by="Zorblax"), {"empty_columns": ["Zorblax"]}),
    ):
        counted = rows_read(
            "r2",
            [],
            args=args,
            row_is=DAYS,
            counts=[{"value": None, "rows": 2}],
            total=2,
            **extra,
        )
        result = check(
            stmt("Two days are counted by Zorblax.", count("r2", None, 2)), reads=[counted]
        )
        assert_codes(result, "unlisted_name", "count_in_text")


def test_live3_a_cited_nested_column_is_listed() -> None:
    read = rows_read("r2", [row(1, data={"temp_f": 58.9})], row_is=ROOMS)
    fact = cell("r2", 1, "data.temp_f", 58.9)
    assert_ok(check(stmt("It reads 58.9 F.", fact), reads=[read]))


def test_live3_a_filtered_column_of_a_read_with_no_rows_is_listed() -> None:
    """The no-rows exception: the read searched rows and does not call the
    column empty, and §4.2 has it call every filtered, sorted or counted
    column empty that no row holds anything in."""
    read = rows_read("r2", [], row_is=DAYS, args=OVER_20, total=0)
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(check(stmt("No day is logged in kWh.", total("r2", 0)), reads=[read]))
    sorted_too = rows_read(
        "r2", [], row_is=DAYS, args={**OVER_20, "sort": ["-powerKwh", 3]}, total=0
    )
    text = "No day is logged in kWh of Power."
    assert_only_count_in_text(check(stmt(text, total("r2", 0)), reads=[sorted_too]))


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"empty_columns": ["kwh"]}, ["unlisted_name", "none_unsupported", "count_in_text"]),
        ({"blank_columns": ["kwh"]}, ["unlisted_name", "count_in_text"]),
        ({"searched": 0}, ["unlisted_name", "count_in_text"]),
        ({"searched": "many"}, ["unlisted_name", "count_in_text"]),
    ],
)
def test_live3_a_filtered_column_the_read_calls_empty_is_not_listed(
    extra: dict[str, Any], expected: list[str]
) -> None:
    read = rows_read("r2", [], row_is=DAYS, args=OVER_20, total=0, **extra)
    result = check(stmt("No day is logged in kWh.", total("r2", 0)), reads=[read])
    assert codes(result) == expected


def test_live3_a_counted_column_of_a_count_by_read_is_listed() -> None:
    read = rows_read(
        "r2",
        [],
        args=_rows_args(count_by="kwh"),
        row_is=DAYS,
        counts=[{"value": 31.7, "rows": 2}],
        total=2,
    )
    read.result.pop("rows")  # type: ignore[union-attr]
    result = check(stmt("Two days used 31.7 kWh.", count("r2", 31.7, 2)), reads=[read])
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(result)


@pytest.mark.parametrize("arg", ["where", "sort"])
def test_live3_a_field_rows_do_not_hold_is_not_listed(arg: str) -> None:
    """A read that gave rows shows its columns: a field no row holds is not one."""
    args = {"where": OVER_20, "sort": _rows_args(sort=["-kwh"])}[arg]
    result = check(stmt("It used 31.7 kWh.", USED), reads=[_used_read(args=args)])
    assert_only(result, "unlisted_name")


def test_live3_a_field_of_a_read_the_statement_does_not_cite_is_not_listed() -> None:
    other = rows_read("r3", [], row_is=DAYS, args=OVER_20, total=0)
    result = check(stmt("It used 31.7 kWh.", USED), reads=[_used_read(), other])
    assert_only(result, "unlisted_name")


@pytest.mark.parametrize(
    "args",
    [
        _rows_args(where=[{"field": "used", "op": ">", "value": 20}], sort="kwh"),
        _rows_args(where=[{"field": "used", "op": ">", "value": 20}], count_by=["kwh"]),
        _rows_args(where=[{"field": "used", "op": ">", "value": 20}, "odd", {"op": "="}]),
    ],
)
def test_live3_odd_fields_list_nothing(args: dict[str, Any]) -> None:
    read = rows_read("r2", [], row_is=DAYS, args=args, total=0)
    result = check(stmt("No day is logged in kWh.", total("r2", 0)), reads=[read])
    assert_codes(result, "unlisted_name", "count_in_text")


def test_live3_a_filtered_column_lists_a_name_never_a_month() -> None:
    args = _rows_args(where=[{"field": "december_total", "op": ">", "value": 20}])
    read = rows_read("r2", [], row_is=DAYS, args=args, total=0)
    result = check(stmt("No day is logged in December.", total("r2", 0)), reads=[read])
    assert_codes(result, "unlisted_date", "count_in_text")


@pytest.mark.parametrize(
    ("column", "text", "code"),
    [
        ("december_total", "It used 31.7 in December.", "unlisted_date"),
        ("sunday_total", "It used 31.7 on Sunday.", "unlisted_name"),
        ("half_day", "It used 31.7 in half the rooms.", "unlisted_number"),
        ("thousands_used", "It used 31.7 thousands.", "unlisted_number"),
        ("v2_total", "It used 31.7 on v2.", "unlisted_number"),
    ],
)
def test_live3_a_column_name_lists_a_name_never_a_date_or_an_amount(
    column: str, text: str, code: str
) -> None:
    read = rows_read("r2", [row(1, **{column: 31.7})], row_is=DAYS)
    assert_only(check(stmt(text, cell("r2", 1, column, 31.7)), reads=[read]), code)


def test_live3_odd_rows_and_column_lists_add_no_words() -> None:
    read = _used_read(
        args=_rows_args(columns="kwh"), as_of_column=7, columns="kwh", blank_columns="x"
    )
    assert read.result is not None
    read.result["rows"].extend(["odd", {3: "x"}])  # type: ignore[attr-defined]
    assert_only(check(stmt("It used 31.7 kWh.", USED), reads=[read]), "unlisted_name")
    unusable = rows_read("r2", "odd", row_is=DAYS)
    result = check(stmt("2 days used kWh.", total("r2", 2)), reads=[unusable])
    assert codes(result) == ["fact_mismatch", "unlisted_name", "count_in_text"]


# C, dropped: no filter value of any kind is ever listed. A statement that
# restates a filter value or a threshold is refused; the number must come
# from a value the statement cites. These forms passed at one time or another.


def _threshold(op: str, value: Any = 20) -> RecordedRead:
    args = _rows_args(where=[{"field": "kwh", "op": op, "value": value}])
    return rows_read("r2", [KWH_DAY], row_is=DAYS, args=args, total=225, complete=False)


@pytest.mark.parametrize(
    ("op", "value", "text", "code"),
    [
        (">", 20, "225 days used more than 20 kWh.", "unlisted_number"),
        (">", 20, "225 days used more than twenty kWh.", "unlisted_number"),
        (">", 20, "225 days used over 20 kWh.", "unlisted_number"),
        (">=", 20, "225 days used at least 20 kWh.", "unlisted_number"),
        ("<", 20, "225 days used under 20 kWh.", "unlisted_number"),
        ("<=", 20, "225 days used at most 20 kWh.", "unlisted_number"),
        # the fifth review's forms: another column's unit, and non-cardinals
        (">", 20, "225 days ran more than 20 hours.", "unlisted_number"),
        (">", 20, "225 days used more than 20% of it.", "unlisted_number"),
        (">", 2, "225 days used more than twice as much.", "unlisted_number"),
        (">", 3, "225 days came over third.", "unlisted_number"),
        # a text or date threshold
        ("<", "2027-01-11", "225 days are due before 2027-01-11.", "unlisted_date"),
    ],
)
def test_round6_no_threshold_is_ever_listed(op: str, value: Any, text: str, code: str) -> None:
    result = check(stmt(text, total("r2", 225)), reads=[_threshold(op, value)])
    assert code in codes(result)
    # said from a cited value instead, the number passes
    if op in (">", ">=", "<", "<=") and value == 20:
        assert_ok(
            check(stmt("It used 31.7 kWh.", cell("r2", 1, "kwh", 31.7)), reads=[_threshold(op)])
        )


ZED_ROWS = (
    row(1, owner="Zed Quill", kwh=20, note="nightly build 7 failed", end="9:30 PM"),
    row(2, kwh=25.5, tag="(Ready,  for QA)", due="2027-01-11", score="7 of 9"),
)


def _filtered(*where: Any, rows: Any = ZED_ROWS, total_rows: int = 2, **extra: Any) -> RecordedRead:
    args = _rows_args(where=list(where))
    return rows_read("r2", rows, row_is=DAYS, args=args, total=total_rows, **extra)


@pytest.mark.parametrize(
    ("where", "text", "code"),
    [
        # values a returned row holds, which 369720f listed
        (
            {"field": "owner", "op": "=", "value": "Zed Quill"},
            "2 days are owned by Zed Quill.",
            "unlisted_name",
        ),
        (
            {"field": "owner", "op": "=", "value": "Zed Quill"},
            '2 days are owned by "Zed Quill".',
            "unlisted_quote",
        ),
        (
            {"field": "note", "op": "contains", "value": "build 7"},
            "2 days are on build 7.",
            "unlisted_number",
        ),
        (
            {"field": "end", "op": "=", "value": "9:30 PM"},
            "2 days end at 9:30 pm.",
            "unlisted_date",
        ),
        (
            {"field": "tag", "op": "=", "value": "(Ready, for QA)"},
            "2 days are tagged Ready, for QA.",
            "unlisted_name",
        ),
        (
            {"field": "kwh", "op": "in", "value": [20, 25.5]},
            "2 days used 20 or 25.5 kWh.",
            "unlisted_number",
        ),
        ({"field": "kwh", "op": "=", "value": 25.5}, "2 days used 25.5 kWh.", "unlisted_number"),
        ({"field": "note", "op": "contains", "value": 7}, "2 days mention 7.", "unlisted_number"),
        # values no row holds, and != values
        (
            {"field": "owner", "op": "=", "value": "Ann Vale"},
            "2 days are Ann Vale's.",
            "unlisted_name",
        ),
        ({"field": "kwh", "op": "=", "value": 30}, "2 days used 30 kWh.", "unlisted_number"),
        (
            {"field": "owner", "op": "!=", "value": "Ann Vale"},
            "2 days are not Ann Vale's.",
            "unlisted_name none_unsupported",
        ),
        (
            {"field": "kwh", "op": "!=", "value": 20},
            "2 days did not use 20 kWh.",
            "unlisted_number none_unsupported",
        ),
    ],
)
def test_round4_no_equality_or_inequality_filter_value_is_listed(
    where: dict[str, Any], text: str, code: str
) -> None:
    """The narrowed rule: an =, in, contains or != value is never listed, held
    by a returned row or not. Only a worded numeric threshold may be. A "not"
    is a claim of none too (#707)."""
    result = check(stmt(text, total("r2", 2)), reads=[_filtered(where)])
    assert_codes(result, *code.split(), "count_in_text")


def test_round4_a_counts_value_is_not_listed_either() -> None:
    read = rows_read(
        "r2",
        [],
        row_is=DAYS,
        args=_rows_args(
            where=[{"field": "owner", "op": "=", "value": "Zed Quill"}], count_by="owner"
        ),
        counts=[{"value": "Zed Quill", "rows": 2}],
        total=2,
    )
    assert_codes(
        check(stmt("2 days are Zed Quill's.", total("r2", 2)), reads=[read]),
        "unlisted_name",
        "count_in_text",
    )


def _zed_none() -> RecordedRead:
    where = (
        {"field": "owner", "op": "=", "value": "Zed Quill"},
        {"field": "score", "op": "in", "value": [7]},
        {"field": "due", "op": "=", "value": "2027-01-11"},
        {"field": "kwh", "op": ">", "value": 20},
    )
    return _filtered(*where, rows=[], total_rows=0)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        # right answers refused by design (module docstring, known refusals)
        ("There are no days for Zed Quill.", "unlisted_name"),
        ('There are no days for "Zed Quill".', "unlisted_quote"),
        ("No day has a score of 7.", "unlisted_number"),
        ("No day used more than 20 kWh.", "unlisted_number"),
        # and what 65ab9b2 already refused
        ("There are no days for Zed Quill, and Zed Quill shipped a crate.", "unlisted_name"),
        ("No day is due 2027-01-11.", "unlisted_date"),
    ],
)
def test_round4_a_read_with_a_total_of_0_lists_no_filter_value(text: str, code: str) -> None:
    assert_codes(check(stmt(text, total("r2", 0)), reads=[_zed_none()]), code, "count_in_text")


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("2 days are owned by Zed.", "unlisted_name"),
        ("2 days are owned by Zed. Quill is out.", "unlisted_name"),
        ('2 days are owned by "Zed".', "unlisted_quote"),
        ("2 days are on 7.", "unlisted_number"),
        ("2 days are due January 11.", "unlisted_date"),
    ],
)
def test_live3_a_word_of_a_text_filter_value_alone_is_not_listed(text: str, code: str) -> None:
    read = _filtered(
        {"field": "owner", "op": "=", "value": "Zed Quill"},
        {"field": "note", "op": "contains", "value": "build 7"},
        {"field": "due", "op": "=", "value": "2027-01-11"},
    )
    assert_codes(check(stmt(text, total("r2", 2)), reads=[read]), code, "count_in_text")


@pytest.mark.parametrize("value", ["2", 2])
def test_live3_a_filter_value_that_is_the_count_still_gives_the_count(value: Any) -> None:
    """A restated "2" can't be told apart from the count 2, so it is a place too."""
    read = _filtered({"field": "tag", "op": "=", "value": value}, rows=[row(1, tag=value)])
    assert_codes(
        check(stmt("2 days are tagged 2.", total("r2", 2)), reads=[read]),
        "count_noun",
        "count_in_text",
    )
    assert_only_count_in_text(check(stmt("2 days have that tag.", total("r2", 2)), reads=[read]))


def test_round4_a_time_is_listed_only_by_a_cited_value() -> None:
    """A time filter value is never listed, so am and pm can't slip past it."""
    nine_thirty = _filtered(
        {"field": "end", "op": "=", "value": "9:30"},
        rows=[row(1, end="9:30"), row(2, end="9:30 AM")],
    )
    for text in ("2 days end at 9:30.", "2 days end at 9:30 PM.", "2 days end at 9:30 p.m."):
        assert_codes(
            check(stmt(text, total("r2", 2)), reads=[nine_thirty]), "unlisted_date", "count_in_text"
        )
    am = cell("r2", 2, "end", "9:30 AM")
    result = check(stmt("2 days end at 9:30 PM.", total("r2", 2), am), reads=[nine_thirty])
    assert_codes(result, "unlisted_date", "count_in_text")
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(
        check(stmt("2 days end at 9:30 AM.", total("r2", 2), am), reads=[nine_thirty])
    )


# D: a tiny list of abbreviations that are never names


@pytest.mark.parametrize(
    "text",
    [
        "It is already on its way, with an ETA of Fri 2027-01-01.",
        "Its ID is on the way, and it is OK.",
        "The ETA's date is Fri 2027-01-01.",
    ],
)
def test_live3_listed_abbreviations_pass(text: str) -> None:
    read = rows_read("r2", [row(1, arrives="Fri 2027-01-01")], row_is=ORDERS)
    assert_ok(check(stmt(text, cell("r2", 1, "arrives", "Fri 2027-01-01")), reads=[read]))


def test_round5_5_am_and_pm_are_names_again_unless_part_of_a_time() -> None:
    """Finding 4.5: AM and PM left the abbreviation list. A time carries its
    own am or pm through the time rule; a lone one is a name."""
    read = rows_read("r2", [row(1, ends="9:30 AM")], row_is=ORDERS)
    am = cell("r2", 1, "ends", "9:30 AM")
    assert_only(check(stmt("It ends at 9:30 PM.", am), reads=[read]), "unlisted_date")
    assert_ok(check(stmt("It ends at 9:30 AM.", am), reads=[read]))
    assert_only(check(stmt("It ends in the PM.", am), reads=[read]), "unlisted_name")
    # a lone AM is listed only by a cited value that holds it, as the 9:30 AM does
    assert_ok(check(stmt("It ends in the AM.", am), reads=[read]))
    bare = rows_read("r2", [row(1, ends="9:30")], row_is=ORDERS)
    result = check(stmt("It ends in the AM.", cell("r2", 1, "ends", "9:30")), reads=[bare])
    assert_only(result, "unlisted_name")


@pytest.mark.parametrize("word", ["ZQX", "Eta", "Ok", "IDS", "ETAS", "AM", "PM"])
def test_live3_other_capitals_are_still_names(word: str) -> None:
    read = rows_read("r2", [row(1, arrives="Fri 2027-01-01")], row_is=ORDERS)
    text = f"It has an {word} of Fri 2027-01-01."
    fact = cell("r2", 1, "arrives", "Fri 2027-01-01")
    assert_only(check(stmt(text, fact), reads=[read]), "unlisted_name")


@pytest.mark.parametrize(
    ("value", "text", "ok"),
    [
        ("Fri 2027-01-01T14:30:00Z", "It arrives at 14:30 UTC.", True),
        ("Fri 2027-01-01T14:30:00+00:00", "It arrives at 14:30 GMT.", True),
        ("Fri 2027-01-01T14:30:00-00:00", "It arrives at 14:30 utc.", True),
        ("Fri 2027-01-01T09:30:00-05:00", "It arrives at 09:30 UTC.", False),
        ("Fri 2027-01-01T09:30:00-05:00", "Times are in GMT.", False),
        ("Fri 2027-01-01", "It arrives Fri 2027-01-01, UTC.", False),
        ("Fri 2027-01-01 at 09:30 UTC", "It arrives at 09:30 UTC.", True),
    ],
)
def test_live3_utc_and_gmt_need_a_listed_time_at_offset_zero(
    value: str, text: str, ok: bool
) -> None:
    read = rows_read("r2", [row(1, arrives=value)], row_is=ORDERS)
    result = check(stmt(text, cell("r2", 1, "arrives", value)), reads=[read])
    if ok:
        assert_ok(result)
    else:
        assert_only(result, "unlisted_date")


@pytest.mark.parametrize("word", ["UTC's", "GMT's", "UTC\u2019s", "GMT\u2019s"])
def test_round6_2_a_possessive_zone_word_is_still_a_zone(word: str) -> None:
    """A possessive is stripped before the time-zone check, so "UTC's" needs a
    listed time at offset zero just as "UTC" does."""
    home = "Fri 2027-01-01T09:30:00-05:00"
    read = rows_read("r2", [row(1, arrives=home)], row_is=ORDERS)
    text = f"It arrives at 09:30 on the {word} clock."
    assert_only(check(stmt(text, cell("r2", 1, "arrives", home)), reads=[read]), "unlisted_date")
    zero = "Fri 2027-01-01T14:30:00Z"
    read = rows_read("r2", [row(1, arrives=zero)], row_is=ORDERS)
    text = f"It arrives at 14:30 on the {word} clock."
    assert_ok(check(stmt(text, cell("r2", 1, "arrives", zero)), reads=[read]))


# E: "No," that answers the question is not a count of 0

LATE = _rows_args(where=[{"field": "status", "op": "=", "value": "late"}])


@pytest.mark.parametrize(
    "text",
    [
        "No, there are no orders past their due date that have not yet arrived.",
        "No. There are no late orders.",
        "No - there are no late orders.",
        "No \u2014 there are no late orders.",
        "No; zero orders are late.",
        "It is so. No, there are no late orders.",
    ],
)
def test_live3_an_answering_no_is_not_a_count(text: str) -> None:
    read = rows_read("r2", [], row_is=ORDERS, args=LATE, total=0)
    assert_only_count_in_text(check(stmt(text, total("r2", 0)), reads=[read]))


@pytest.mark.parametrize(
    "text",
    [
        "No.",  # the count is never named
        "No, 0 problems are late.",
        "No problems, no orders are late.",  # "no" before a word is a count
        "There are no orders, no.",  # not at the start of a sentence
    ],
)
def test_live3_a_zero_count_still_names_its_rows(text: str) -> None:
    read = rows_read("r2", [], row_is=ORDERS, args=LATE, total=0)
    assert_codes(check(stmt(text, total("r2", 0)), reads=[read]), "count_noun", "count_in_text")


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("No. There are no late orders.", True),
        ("It is so. No. There are no late orders.", True),
        ("There are no late orders, see No. Zorblax.", False),
        ("No, there are no late orders; ask No. Zorblax.", False),
    ],
)
def test_live3_an_answering_no_ends_its_sentence(text: str, ok: bool) -> None:
    """After "No." that answers, the next word starts a sentence; after the
    abbreviation ("No. 4") it does not."""
    read = rows_read("r2", [], row_is=ORDERS, args=LATE, total=0)
    result = check(stmt(text, total("r2", 0)), reads=[read])
    if ok:
        # #694: a none in text is refused; the sentence rules still all pass.
        assert_only_count_in_text(result)
    else:
        assert "unlisted_name" in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "No-shows aside, there are no late orders.",
        "No-crate: there are no late orders.",
        "No-shows were 3, and there are no late orders.",
        "No -there are no late orders.",
    ],
)
def test_round6_3_a_hyphen_joined_no_is_not_an_answer(text: str) -> None:
    """A dash is the answer's mark only when whitespace sets it off on both
    sides ("No - there", "No \u2014 there"), so "No-shows" is a count place."""
    read = rows_read("r2", [], row_is=ORDERS, args=LATE, total=0)
    assert "count_noun" in codes(check(stmt(text, total("r2", 0)), reads=[read]))


def test_live3_an_answering_no_is_still_a_claim_of_none() -> None:
    unfiltered = rows_read("r2", [], row_is=ORDERS, total=0)
    result = check(stmt("No, there are no late orders.", total("r2", 0)), reads=[unfiltered])
    assert_codes(result, "none_unsupported", "count_in_text")


def test_live3_the_count_sentence_says_no_zero_and_none_give_a_count_of_0() -> None:
    message = Reason("count_noun", 1, 1).message
    assert "for 0, the words no, zero and none too" in message


# slow input


def test_live3_new_scans_stay_linear_on_pathological_input() -> None:
    """Cost guard on the column words, like the pairing's: twelve reads, each
    with ten filters on long camel-case fields, a long camel-case column asked
    for and held (as much as a 64 KB read request holds), cited by eight
    statements. Each read's column words are worked out once per check, so
    this takes well under a second. The bound is loose so a slow machine
    cannot flake it.
    """
    import json
    import time

    from channel.partner_ask.read_client import MAX_REQUEST_BYTES

    long_name = "aB" * 1_000

    def where(n: int) -> list[dict[str, Any]]:
        field = f"{long_name}x{n}y"
        return [{"field": f"{field}{i}", "op": "in", "value": list(range(50))} for i in range(10)]

    reads = [
        rows_read(
            f"r{n}",
            [],
            args=_rows_args(where=where(n), sort=[f"-{long_name}"], columns=[long_name]),
            total=0,
        )
        for n in range(2, 14)
    ]
    assert all(len(json.dumps(read.args)) < MAX_REQUEST_BYTES for read in reads)
    facts = [total(f"r{n}", 0) for n in range(2, 14)]
    text = ("No day is logged in AbAb. " * 20)[:400]
    statements = [stmt(text, *facts)] * 8
    start = time.perf_counter()
    check(*statements, reads=reads)
    assert time.perf_counter() - start < 2.0
    start = time.perf_counter()
    ac._camel_parts("aB" * 100_000)
    assert time.perf_counter() - start < 2.0
    deep: dict[str, Any] = {}
    node = deep
    for _ in range(3_000):  # nested columns: every path is kept, each built once
        node["data"] = node = {}
    start = time.perf_counter()
    assert "data.data.data" in ac._paths([deep])
    wide = ac._paths([{f"k{n}": n} for n in range(30_000)])
    assert time.perf_counter() - start < 2.0
    assert "k29999" in wide and "k0" not in wide  # the walk stops at MAX_WALK_NODES


# --- local rounds on c366442: an order word the answer doesn't need ---------------------

# An order word still needs a sorted read, even over a read that gave its one
# row: filtered to one room by name, "the warmest" would compare nothing. The
# refusal says the word may simply be left out, which is what a right answer
# to a question that asks for no order does.


def test_local4_an_order_word_over_one_unsorted_row_is_refused_and_may_be_left_out() -> None:
    by_name = _rows_args(where=[{"field": "room", "op": "=", "value": "Back room"}])
    read = rows_read("r2", [row(1, room="Back room", reading=58.9)], row_is=ROOMS, args=by_name)
    facts = (cell("r2", 1, "room", "Back room"), cell("r2", 1, "reading", 58.9))
    result = check(stmt("The Back room has the highest reading, 58.9.", *facts), reads=[read])
    assert_only(result, "order_in_text")
    assert result.reasons[0].message.endswith(
        "give that row's other cells in a text statement without the order word."
    )
    assert_ok(check(stmt("The Back room has a reading of 58.9.", *facts), reads=[read]))


# --- a cutoff the question sets, in one fixed wording --------------------------------

# A number the person's own question sets as a cutoff may be said back only
# in one exact sentence, resting on the total of a read filtered by that
# cutoff alone: free wording was tried twice and let false claims through.

OVER_20_KWH = {"field": "kwh", "op": ">", "value": 20}
ASKED = "How many days used more than 20 kWh?"


def _cutoff_read(*where: Any, total_rows: int = 225, **more: Any) -> RecordedRead:
    args = _rows_args(where=list(where), **more)
    rows = [KWH_DAY] if total_rows else []
    extra = {k: more.pop(k) for k in ("not_compared",) if k in more}
    return rows_read(
        "r2", rows, row_is=DAYS, args=args, total=total_rows, complete=not total_rows, **extra
    )


@pytest.mark.parametrize(
    ("question", "where", "text", "count"),
    [
        (ASKED, OVER_20_KWH, "225 days have kwh more than 20.", 225),
        (ASKED, OVER_20_KWH, "225 days have kwh over 20", 225),
        (ASKED, OVER_20_KWH, "225  days  have  KWH  more  than  20.", 225),
        (ASKED, OVER_20_KWH, "225 days have kwh more than 20.0.", 225),
        (ASKED, OVER_20_KWH, "1 day has kwh more than 20.", 1),
        (ASKED, OVER_20_KWH, "1,225 days have kwh more than 20.", 1225),
        ("Days with more than twenty kWh?", OVER_20_KWH, "225 days have kwh above 20.", 225),
        (
            "How many days used at least 20.5 kWh?",
            {**OVER_20_KWH, "op": ">=", "value": 20.5},
            "225 days have kwh at least 20.5.",
            225,
        ),
        (
            "How many days used less than 20 kWh?",
            {**OVER_20_KWH, "op": "<"},
            "225 days have kwh under 20.",
            225,
        ),
        # the column's own name, or its words apart
        (
            ASKED,
            {**OVER_20_KWH, "field": "power_kwh"},
            "225 days have power kwh more than 20.",
            225,
        ),
        (ASKED, {**OVER_20_KWH, "field": "power_kwh"}, "225 days have power_kwh over 20.", 225),
        # a question with no unit, and a degree unit that is a word of the column
        (
            "How many days had a temp above 60?",
            {"field": "temp", "op": ">", "value": 60},
            "225 days have temp above 60.",
            225,
        ),
        (
            "Which days were above 60°F?",
            {"field": "temp_f", "op": ">", "value": 60},
            "225 days have temp f above 60.",
            225,
        ),
    ],
)
def test_cutoff_form_passes(question: str, where: dict[str, Any], text: str, count: int) -> None:
    read = _cutoff_read(where, total_rows=count)
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(
        check(stmt(text, total("r2", count)), reads=[read], question=question)
    )
    # without the question, the number is a restated filter value
    assert "unlisted_number" in codes(check(stmt(text, total("r2", count)), reads=[read]))


@pytest.mark.parametrize("text", ["No days have kwh more than 20.", "0 days have kwh over 20."])
def test_cutoff_form_passes_beside_a_total_of_0(text: str) -> None:
    read = _cutoff_read(OVER_20_KWH, total_rows=0)
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(check(stmt(text, total("r2", 0)), reads=[read], question=ASKED))


def test_cutoff_form_may_start_at_least_where_rows_were_not_compared() -> None:
    read = _cutoff_read(OVER_20_KWH, total_rows=4, not_compared=2)
    text = "At least 4 days have kwh more than 20."
    assert_only_count_in_text(check(stmt(text, total("r2", 4)), reads=[read], question=ASKED))
    result = check(
        stmt("4 days have kwh more than 20.", total("r2", 4)), reads=[read], question=ASKED
    )
    assert_codes(result, "at_least", "count_in_text")


@pytest.mark.parametrize(
    "text",
    [
        # free wording, the earlier tries' passing sentences among them
        "225 days used more than 20 kWh.",
        "There were 225 days with more than 20 kWh in total.",
        "225 days have kwh more than 20 kWh.",
        # the form, with anything else in the statement
        "225 days have kwh more than 20, in total.",
        "225 days have kwh more than 20. No day did.",
        "Only 225 days have kwh more than 20.",
        "225 days have kwh more than 20 and more than 20.",
        # the form, with another number or another comparison
        "225 days have kwh more than 020.",
        "225 days have kwh more than 0,020.",
        "225 days have kwh more than 21.",
        "225 days have kwh at least 20.",
        "225 days have kwh no more than 20.",
        "224 days have kwh more than 20.",
    ],
)
def test_cutoff_form_is_the_only_wording(text: str) -> None:
    result = check(stmt(text, total("r2", 225)), reads=[_cutoff_read(OVER_20_KWH)], question=ASKED)
    assert result.ok is False
    assert "cutoff_form" in codes(result) or "unlisted_number" in codes(result)


def test_a_restated_cutoff_is_refused_with_the_form_in_the_reason() -> None:
    result = check(
        stmt("225 days used more than 20 kWh.", total("r2", 225)),
        reads=[_cutoff_read(OVER_20_KWH)],
        question=ASKED,
    )
    assert_codes(result, "cutoff_form", "count_in_text")
    message = result.reasons[0].message
    assert "<total> <row word> have <column> <comparison> <limit>" in message
    assert "kwh" not in message and "20" not in message and "225" not in message


@pytest.mark.parametrize(
    ("question", "where"),
    [
        # the question sets no such cutoff, or another one
        ("How many days used a lot?", OVER_20_KWH),
        ("How many days used more than 25 kWh?", OVER_20_KWH),
        ("How many days used less than 20 kWh?", OVER_20_KWH),
        ("Days with no more than 20 kWh?", OVER_20_KWH),
        # the question's unit is no word of the filtered column
        ("How many days ran more than 20 hours?", OVER_20_KWH),
        (ASKED, {**OVER_20_KWH, "field": "usage_wh"}),
        ("Which days were above 20°F?", {**OVER_20_KWH, "field": "temp_c"}),
        # the read's one filter is not that cutoff
        (ASKED, {**OVER_20_KWH, "op": ">="}),
        (ASKED, {**OVER_20_KWH, "value": 25}),
        (ASKED, {**OVER_20_KWH, "value": "20"}),
        (ASKED, {**OVER_20_KWH, "value": True}),
        (ASKED, {**OVER_20_KWH, "op": "="}),
    ],
)
def test_cutoff_form_needs_the_question_and_the_filter_to_agree(
    question: str, where: dict[str, Any]
) -> None:
    text = "225 days have kwh more than 20."
    read = _cutoff_read(where)
    result = check(stmt(text, total("r2", 225)), reads=[read], question=question)
    assert result.ok is False


@pytest.mark.parametrize(
    "read",
    [
        _cutoff_read(OVER_20_KWH, {"field": "month", "op": "=", "value": 12}),
        _cutoff_read(OVER_20_KWH, text="cold"),
        _cutoff_read("kwh > 20"),
        rows_read(
            "r2", [KWH_DAY], row_is={"one": 1}, args=_rows_args(where=[OVER_20_KWH]), total=225
        ),
    ],
)
def test_cutoff_form_needs_a_read_filtered_by_that_alone(read: RecordedRead) -> None:
    text = "225 days have kwh more than 20."
    result = check(stmt(text, total("r2", 225)), reads=[read], question=ASKED)
    assert result.ok is False


def test_cutoff_form_rests_on_the_one_total_alone() -> None:
    read = _cutoff_read(OVER_20_KWH)
    text = "225 days have kwh more than 20."
    with_clock = stmt(text, total("r2", 225), clock("r2", "today", TODAY))
    assert "cutoff_form" in codes(check(with_clock, reads=[read], question=ASKED))
    a_cell = stmt(text, cell("r2", 1, "kwh", 31.7))
    assert check(a_cell, reads=[read], question=ASKED).ok is False
    other = rows_read("r3", [KWH_DAY], row_is=DAYS, args=_rows_args(where=[OVER_20_KWH]), total=225)
    # #694: the form passes every rule but count_in_text; a count statement writes it now.
    assert_only_count_in_text(
        check(stmt(text, total("r3", 225)), reads=[read, other], question=ASKED)
    )
    assert check(stmt(text, total("r9", 225)), reads=[read], question=ASKED).ok is False


def test_a_question_that_is_not_text_sets_no_cutoff() -> None:
    read = _cutoff_read(OVER_20_KWH)
    statement = stmt("225 days have kwh more than 20.", total("r2", 225))
    result = check_answer({"statements": [statement]}, [read], PROJECTS, None, question=20)  # type: ignore[arg-type]
    assert_codes(result, "unlisted_number", "count_in_text")


# "none of the <rows>" names the rows three words on (diagnostic round, overdue-orders)


@pytest.mark.parametrize(
    "text",
    ["None of the reviews is closed.", "None of your reviews is closed.", "No review is closed."],
)
def test_none_of_the_rows_names_them(text: str) -> None:
    # #694: every other rule passes; the total in text draws count_in_text.
    assert_only_count_in_text(check(stmt(text, total("r3", 0)), reads=[NONE_CLOSED]))


@pytest.mark.parametrize(
    "text", ["None of the other reviews is closed.", "None of the closed reviews."]
)
def test_none_of_names_only_the_rows_right_after_its_one_word(text: str) -> None:
    assert "count_noun" in codes(check(stmt(text, total("r3", 0)), reads=[NONE_CLOSED]))


@pytest.mark.parametrize(
    ("question", "cutoffs"),
    [
        ("How many days used more than 20 kWh?", {(">", 20, "kwh")}),
        ("Above 60 °F, or below 40°C?", {(">", 60, "°f"), ("<", 40, "°c")}),
        ("More than twenty-five?", {(">", 25, None)}),
        ("At least 3 and under 7 items", {(">=", 3, "and"), ("<", 7, "items")}),
        # no cutoff: no words before it, other words, a mark between, a turn
        ("20 kWh or more?", set()),
        ("Days on 5 sites?", set()),
        ("More than, 20 kWh?", set()),
        ("Since 09:30 20 rows?", set()),
        ("Days with no more than 20 kWh?", set()),
        ("Days not over 20?", set()),
        ("Days that didn't go over 20?", set()),
        ("More than 20% of it?", set()),
    ],
)
def test_the_cutoffs_a_question_sets(question: str, cutoffs: set[tuple[str, int, Any]]) -> None:
    assert ac._cutoffs(question) == {(op, ac.Decimal(n), unit) for op, n, unit in cutoffs}


# Third review: a column whose words turn the wording around, units read
# loosely, and questions that ask the opposite of the cutoff they hold.

ROOMS_NOUN = {"one": "room", "many": "rooms"}
ORDERS_NOUN = {"one": "order", "many": "orders"}


@pytest.mark.parametrize(
    ("question", "field", "op", "text", "row_is"),
    [
        (
            "How many rooms have a floor above 20?",
            "floor_no",
            ">",
            "225 rooms have floor no more than 20.",
            ROOMS_NOUN,
        ),
        (
            "How many rooms have a floor above 20?",
            "floor_no",
            ">",
            "225 rooms have floor_no more than 20.",
            ROOMS_NOUN,
        ),
        (
            "How many rooms have a floor above 20?",
            "floorNo",
            ">",
            "225 rooms have floorNo more than 20.",
            ROOMS_NOUN,
        ),
        (
            "How many days fall in weeks less than 20?",
            "week_no",
            "<",
            "225 days have week no less than 20.",
            DAYS,
        ),
        ("How many entries are above 20?", "No", ">", "225 days have No more than 20.", DAYS),
        (
            "How many orders are over 20?",
            "not_shipped_qty",
            ">",
            "225 orders have not shipped qty more than 20.",
            ORDERS_NOUN,
        ),
        (
            "How many days are over 20?",
            "kwh_20_or",
            ">",
            "225 days have kwh 20 or more than 20.",
            DAYS,
        ),
        (
            "How many days are over 20?",
            "kwh_at_least",
            ">",
            "225 days have kwh at least more than 20.",
            DAYS,
        ),
    ],
)
def test_cutoff_form_refuses_a_column_whose_words_turn_it_around(
    question: str, field: str, op: str, text: str, row_is: dict[str, str]
) -> None:
    args = _rows_args(where=[{"field": field, "op": op, "value": 20}])
    read = rows_read(
        "r2", [row(1, **{field: 31})], row_is=row_is, args=args, total=225, complete=False
    )
    result = check(stmt(text, total("r2", 225)), reads=[read], question=question)
    assert result.ok is False


@pytest.mark.parametrize(
    ("question", "field"),
    [
        # a camel-case piece is not a unit of the column
        ("How many days used more than 20 Wh?", "kWh"),
        ("How many days used more than 20 k kWh?", "kWh"),
        ("How many days used more than 20 Wh?", "MWh"),
        # a unit the question gives in a form it can't read
        ("Which days were above 20° Fahrenheit?", "temp_c"),
        ("Which days were above 20°Fahrenheit?", "temp_c"),
        ("Which days were above 20 (°F)?", "temp_c"),
        ("Which days were above 20, in °F?", "temp_c"),
        ("Which days were above 20 degrees Fahrenheit?", "temp_degrees_c"),
    ],
)
def test_cutoff_form_needs_a_unit_the_column_plainly_bears(question: str, field: str) -> None:
    args = _rows_args(where=[{"field": field, "op": ">", "value": 20}])
    read = rows_read(
        "r2", [row(1, **{field: 31})], row_is=DAYS, args=args, total=225, complete=False
    )
    column = field.replace("_", " ")
    result = check(
        stmt(f"225 days have {column} above 20.", total("r2", 225)), reads=[read], question=question
    )
    assert result.ok is False


@pytest.mark.parametrize(
    "question",
    [
        "How many days didnt go over 20 kWh?",
        "How many days dont go over 20 kWh?",
        "How many days werent over 20 kWh?",
        "How many days cannot go over 20 kWh?",
        "How many days didn\u02bct go over 20 kWh?",
        "How many days stayed in budget, without going over 20 kWh?",
        "Excluding days over 20 kWh, how many days are there?",
        "Apart from the days over 20 kWh, how many days are left?",
        "Which days were neither over 20 kWh nor under 5 kWh?",
        "How many days failed to get above 20 kWh?",
        "How many days had none over 20 kWh?",
        "Besides the days over 20 kWh, how many are there?",
        "Other than days over 20 kWh, how many are there?",
    ],
)
def test_a_question_that_asks_the_opposite_sets_no_cutoff(question: str) -> None:
    assert ac._cutoffs(question) == frozenset()
    result = check(
        stmt("225 days have kwh over 20.", total("r2", 225)),
        reads=[_cutoff_read(OVER_20_KWH)],
        question=question,
    )
    assert result.ok is False


# --- scored round 1: the comparison in words, and statements that passed ------------------


def test_the_cutoff_form_reason_asks_for_the_comparison_in_words() -> None:
    # A retry wrote the comparison as ">", the filter's op: the reason now says words.
    message = Reason("cutoff_form", 1, None).message
    assert "<total> <row word> have <column> <comparison> <limit>" in message
    assert "comparison in words" in message and "never a symbol" in message
    for phrase in ac.CUTOFF_WORDS:
        assert phrase in message


@pytest.mark.parametrize("text", ["225 days have kwh > 20.", "225 days have kwh >20."])
def test_a_cutoff_said_with_a_symbol_is_refused(text: str) -> None:
    result = check(stmt(text, total("r2", 225)), reads=[_cutoff_read(OVER_20_KWH)], question=ASKED)
    assert result.ok is False
    assert "cutoff_form" in codes(result)


_PASSING = stmt(
    "Fix login is open.", cell("r2", 1, "title", "Fix login"), cell("r2", 1, "status", "open")
)
_REFUSED = stmt("99 reviews are open.", total("r2", 2))


def test_a_refused_result_names_the_statements_that_drew_no_reason() -> None:
    assert_ok(check(_PASSING, reads=[R2]))
    result = check(_PASSING, _REFUSED, _PASSING, reads=[R2])
    assert result.ok is False
    assert result.passed == (1, 3)
    assert check(_REFUSED, reads=[R2]).passed == ()


def test_a_passed_result_names_every_statement() -> None:
    assert check(_PASSING, _PASSING, reads=[R2]).passed == (1, 2)


def test_no_statement_passed_when_the_answer_as_a_whole_is_refused() -> None:
    assert check_answer({"statements": "text"}, [R2], PROJECTS, None).passed == ()
    assert check_answer({"statements": [_PASSING] * 9}, [R2], PROJECTS, None).passed == ()


def test_a_statement_whose_reasons_were_cut_by_the_cap_never_counts_as_passed() -> None:
    # Two reasons each (a read never made, twice): six statements fill the cap.
    unmade = stmt("It is open.", total("r9", 1), total("r9", 2))
    result = check(*[unmade] * 7, _PASSING, reads=[R2])
    assert len(result.reasons) == ac.MAX_REASONS
    assert 7 not in {reason.statement for reason in result.reasons}
    assert result.passed == (8,)


def test_the_cutoff_form_reason_says_nothing_follows_the_limit() -> None:
    # Diagnostic round 1 on bfdb82a: the retry wrote the form, then a unit after the limit.
    message = Reason("cutoff_form", 1, None).message
    assert "nothing after the limit but a full stop, not even a unit" in message


# --- claims about rows the statement doesn't cite -----------------------------------------
# Diagnostic round 1 on bfdb82a: "ranged from 21.3 to 25.3" came from a read that
# did not give every row. Each claim below is false of these rows: a third review
# scores 9 and is closed.

SPREAD = (
    *REVIEWS,
    row(3, title="Tidy up", status="closed", due="Wed 2027-01-13", score=9, project="project-a"),
)
SPREAD_READ = rows_read(rows=SPREAD)
LOW_AND_HIGH = (cell("r2", 1, "score", 6.5), cell("r2", 2, "score", 3))


def _score_sorted(read_id: str, descending: bool) -> RecordedRead:
    order = [SPREAD[2], SPREAD[0], SPREAD[1]] if descending else [SPREAD[1], SPREAD[0], SPREAD[2]]
    sort = ["-score"] if descending else ["score"]
    return rows_read(
        read_id, rows=order, args={"station": "station-a", "id": "table-a", "sort": sort}
    )


@pytest.mark.parametrize(
    "text",
    [
        "Scores ranged from 3 to 6.5.",
        "The scores range from 3 to 6.5.",
        "Scores were between 3 and 6.5.",
        "Scores span 3 to 6.5.",
        "Scores varied from 3 to 6.5.",
        "Scores fluctuated from 3 to 6.5.",
        "Scores fell anywhere from 3 to 6.5.",
    ],
)
def test_a_range_needs_both_ends_from_sorted_reads(text: str) -> None:
    result = check(stmt(text, *LOW_AND_HIGH, project="project-a"), reads=[SPREAD_READ])
    assert result.ok is False
    assert "superlative_unsupported" in codes(result)


def test_a_range_with_both_ends_from_sorted_reads_passes() -> None:
    reads = [_score_sorted("r2", descending=False), _score_sorted("r3", descending=True)]
    facts = (cell("r2", 2, "score", 3), cell("r3", 3, "score", 9))
    assert_ok(check(stmt("Scores ranged from 3 to 9.", *facts, project="project-a"), reads=reads))
    # One end alone is not enough.
    result = check(
        stmt("Scores ranged from 3 to 9.", *facts, project="project-a"),
        reads=[reads[0], SPREAD_READ],
    )
    assert "superlative_unsupported" in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "Scores peaked at 6.5.",
        "Scores topped out at 6.5.",
        "Scores maxed out at 6.5.",
        "One score spiked to 6.5.",
        "Scores went up to 6.5.",
        "Scores were as high as 6.5.",
        "Scores were no more than 6.5.",
        "Scores were 6.5 or less.",
        "No review scored 6.5 or below.",
        "Scores never exceeded 6.5.",
        "Scores bottomed out at 3.",
        "Scores were as low as 3.",
        "Scores were no less than 3.",
        "Scores were 3 or more.",
        "Scores were 3 or above.",
    ],
)
def test_a_bound_on_every_row_needs_a_sorted_read(text: str) -> None:
    result = check(stmt(text, *LOW_AND_HIGH, project="project-a"), reads=[SPREAD_READ])
    assert result.ok is False
    assert "order_in_text" in codes(result)


def test_a_peak_from_the_first_row_of_a_sorted_read_passes() -> None:
    read = _score_sorted("r2", descending=True)
    # #713: refused in text even from the sorted first row.
    assert_only(
        check(
            stmt("Scores peaked at 9.", cell("r2", 3, "score", 9), project="project-a"),
            reads=[read],
        ),
        "order_in_text",
    )


@pytest.mark.parametrize(
    "text",
    [
        "Fix login is open, and the rest are too.",
        "Fix login is open; the rest of the reviews are open.",
        "The remaining reviews are open.",
        "The others are open.",
        "The other reviews are open.",
        "Fix login is open, and so is everything else.",
        "Reviews are always open.",
        "Fix login stayed open throughout.",
    ],
)
def test_a_claim_about_the_other_rows_needs_a_total_of_0(text: str) -> None:
    fact = cell("r2", 1, "status", "open")
    result = check(stmt(text, fact, project="project-a"), reads=[SPREAD_READ])
    assert result.ok is False
    assert "none_unsupported" in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "Scores were mostly 6.5.",
        "Reviews usually score 6.5.",
        "Reviews typically score 6.5.",
        "The typical score is 6.5.",
        "Reviews generally score 6.5.",
        "Reviews often score 6.5.",
        "Scores average 6.5.",
        "The average score is 6.5.",
        "On average a review scores 6.5.",
        "The mean score is 6.5.",
        "The median score is 6.5.",
        "Scores follow a repeating pattern up to 6.5.",
        "Scores cycle around 6.5.",
        "Scores are rising to 6.5.",
        "Scores fell to 3.",
        "Scores have increased to 6.5.",
        "Scores held steady at 6.5.",
        "Scores were stable at 6.5.",
        "Scores were consistently 6.5.",
        "Overall, reviews score 6.5.",
        "Scores were about 6.5.",
        "Scores were around 6.5.",
        "Scores were roughly 6.5.",
        "Scores were nearly 6.5.",
        "Scores were approximately 6.5.",
        "Fix login is an outlier at 6.5.",
        "Fix login is a notable 6.5.",
        "Reviews score 6.5 per project.",
    ],
)
def test_a_claim_about_the_rows_as_a_whole_is_refused(text: str) -> None:
    result = check(stmt(text, *LOW_AND_HIGH, project="project-a"), reads=[SPREAD_READ])
    assert result.ok is False
    assert "summary_unsupported" in codes(result)


def test_the_summary_reason_names_no_data() -> None:
    message = Reason("summary_unsupported", 2, None).message
    assert message.startswith("Statement 2 describes the rows as a whole")
    assert message.endswith(".")


@pytest.mark.parametrize(
    ("text", "facts"),
    [
        ("Fix login scores 6.5.", (cell("r2", 1, "score", 6.5),)),
        (
            "Fix login scores 6.5 and Update docs scores 3.",
            (
                *LOW_AND_HIGH,
                cell("r2", 1, "title", "Fix login"),
                cell("r2", 2, "title", "Update docs"),
            ),
        ),
    ],
)
def test_plain_statements_about_cited_rows_still_pass(
    text: str, facts: tuple[dict[str, Any], ...]
) -> None:
    assert_ok(check(stmt(text, *facts, project="project-a"), reads=[SPREAD_READ]))


def test_a_range_is_one_rows_own_only_when_every_fact_is_a_cell_of_that_row() -> None:
    # "Its range is 3-5" from a row's low and high columns passes (review 13 above);
    # a total beside one cell makes it a claim about many rows.
    result = check(
        stmt("Scores ranged from 3 to 6.5.", cell("r2", 1, "score", 6.5), total("r2", 3)),
        reads=[SPREAD_READ],
    )
    assert "superlative_unsupported" in codes(result)


@pytest.mark.parametrize(
    ("text", "column", "value"),
    [
        ("Its trend is rising.", "trend", "rising"),
        ("Its mode is stable.", "mode", "stable"),
        ("Its average kwh is 20.", "average_kwh", 20),
        ("Its typicalLoad is 20.", "typicalLoad", 20),
    ],
)
def test_a_summary_word_a_cited_value_or_its_column_holds_names_that_value(
    text: str, column: str, value: Any
) -> None:
    read = rows_read("r2", [row(1, **{column: value})])
    assert_ok(check(stmt(text, cell("r2", 1, column, value)), reads=[read]))


_TRENDING = rows_read("r2", [row(1, trend="rising", average="high", score=6.5)])


@pytest.mark.parametrize(
    ("text", "columns"),
    [
        # a cited value holds the word, but as a phrase it describes the rows
        ("On average it is high.", ("average", "score")),
        # no cited value or column holds the word
        ("Scores are rising.", ("score",)),
        ("Scores rose to 6.5.", ("score",)),
    ],
)
def test_a_summary_word_no_cited_value_names_is_refused(
    text: str, columns: tuple[str, ...]
) -> None:
    values = {"trend": "rising", "average": "high", "score": 6.5}
    facts = [cell("r2", 1, column, values[column]) for column in columns]
    result = check(stmt(text, *facts), reads=[_TRENDING])
    assert "summary_unsupported" in codes(result)


def test_about_is_a_rough_amount_only_before_a_number() -> None:
    fact = cell("r2", 1, "title", "Fix login")
    assert_ok(check(stmt('"Fix login" is about login.', fact), reads=[R2]))
    result = check(stmt("It scores about 6.5.", cell("r2", 1, "score", 6.5)), reads=[R2])
    assert codes(result) == ["summary_unsupported"]


# --- review of the change: wordings the first lists missed --------------------------------

_FIX_LOGIN_OPEN = (cell("r2", 1, "title", "Fix login"), cell("r2", 1, "status", "open"))
_FIX_LOGIN_SCORE = (cell("r2", 1, "title", "Fix login"), cell("r2", 1, "score", 6.5))


@pytest.mark.parametrize(
    ("text", "facts"),
    [
        # a range with no range word: numbers from several rows, joined
        ("Scores went from 3 to 6.5.", LOW_AND_HIGH),
        ("Scores were 3-6.5.", LOW_AND_HIGH),
        ("Scores were 3\u20136.5.", LOW_AND_HIGH),
        ("Scores were 3 to 6.5 points.", LOW_AND_HIGH),
        ("Scores ran 3 through 6.5.", LOW_AND_HIGH),
        ("The spread was 3 to 6.5.", LOW_AND_HIGH),
        # values from several rows of one column, no row named
        ("The scores are 3 and 6.5.", LOW_AND_HIGH),
        ("Review scores were either 3 or 6.5.", LOW_AND_HIGH),
        ("The high was 6.5 and the low was 3.", LOW_AND_HIGH),
        # the only one, and the rest by other words
        ("Fix login is the only open review.", _FIX_LOGIN_OPEN),
        ("Only Fix login is open.", _FIX_LOGIN_OPEN),
        ("Fix login alone is open.", _FIX_LOGIN_OPEN),
        ("Fix login is open; the remainder are closed.", _FIX_LOGIN_OPEN),
        ("Fix login is open; the leftover reviews are closed.", _FIX_LOGIN_OPEN),
        ("Fix login is open, and everything besides it is closed.", _FIX_LOGIN_OPEN),
        ("Fix login is open, unlike its peers.", _FIX_LOGIN_OPEN),
        # bounds
        ("Scores hit a high of 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores were capped at 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores were 6.5 and lower.", (LOW_AND_HIGH[0],)),
        ("Scores went up-to 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores were as-high-as 6.5.", (LOW_AND_HIGH[0],)),
        # extremes
        ("Fix login's 6.5 tops the list.", _FIX_LOGIN_SCORE),
        ("Fix login leads with 6.5.", _FIX_LOGIN_SCORE),
        ("Fix login is unmatched at 6.5.", _FIX_LOGIN_SCORE),
        ("Fix login scores 6.5, the strongest.", _FIX_LOGIN_SCORE),
        ("Fix login scores 6.5, above normal.", _FIX_LOGIN_SCORE),
        ("Update docs is the runner-up at 3.", (cell("r2", 2, "title", "Update docs"),)),
        # the rows as a whole
        ("Scores avg 6.5.", (LOW_AND_HIGH[0],)),
        ("As a rule, reviews score 6.5.", (LOW_AND_HIGH[0],)),
        ("By and large, reviews score 6.5.", (LOW_AND_HIGH[0],)),
        ("Reviews routinely score 6.5.", (LOW_AND_HIGH[0],)),
        ("Reviews ordinarily score 6.5.", (LOW_AND_HIGH[0],)),
        ("Reviews chiefly score 6.5.", (LOW_AND_HIGH[0],)),
        ("The norm is 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores rise to 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores climb to 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores increase to 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores jumped to 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores improved to 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores plateaued at 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores hovered at 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores were around three.", (LOW_AND_HIGH[1],)),
        ("Scores were close to three.", (LOW_AND_HIGH[1],)),
        ("Scores were approx. 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores were near 6.5.", (LOW_AND_HIGH[0],)),
        ("Scores were 6.5-ish.", (LOW_AND_HIGH[0],)),
        ("Scores were ~6.5.", (LOW_AND_HIGH[0],)),
        ("Usage was 6.5 a day.", (LOW_AND_HIGH[0],)),
        ("Usage was 6.5 daily.", (LOW_AND_HIGH[0],)),
        ("Usage was 6.5/day.", (LOW_AND_HIGH[0],)),
    ],
)
def test_the_reviews_false_accepts_are_refused(
    text: str, facts: tuple[dict[str, Any], ...]
) -> None:
    result = check(stmt(text, *facts, project="project-a"), reads=[SPREAD_READ])
    assert result.ok is False, text


def test_a_summary_word_passes_only_inside_the_value_or_column_it_names() -> None:
    months = rows_read("r2", [row(1, average_kwh=20), row(2, average_kwh=35)])
    fact = cell("r2", 1, "average_kwh", 20)
    assert_ok(check(stmt("Its average kwh is 20.", fact), reads=[months]))
    # The column holds "average", but here it describes the rows as a whole.
    assert "summary_unsupported" in codes(
        check(stmt("Months average 20 kwh.", fact), reads=[months])
    )


@pytest.mark.parametrize(
    ("text", "rows", "facts"),
    [
        (
            "Fix login has 3 hours remaining.",
            [row(1, title="Fix login", hours_remaining=3)],
            (cell("r2", 1, "title", "Fix login"), cell("r2", 1, "hours_remaining", 3)),
        ),
        (
            '"Auth spike" is open.',
            [row(1, title="Auth spike", status="open")],
            (cell("r2", 1, "title", "Auth spike"), cell("r2", 1, "status", "open")),
        ),
        (
            "Peak load test is open.",
            [row(1, title="Peak load test", status="open")],
            (cell("r2", 1, "title", "Peak load test"), cell("r2", 1, "status", "open")),
        ),
        (
            "Fix login's due date falls on Mon 2027-01-11.",
            REVIEWS,
            (cell("r2", 1, "title", "Fix login"), cell("r2", 1, "due", "Mon 2027-01-11")),
        ),
        (
            "Fix login is almost due: Mon 2027-01-11.",
            REVIEWS,
            (cell("r2", 1, "title", "Fix login"), cell("r2", 1, "due", "Mon 2027-01-11")),
        ),
        (
            "Fix login scores 6.5, as per Table A.",
            REVIEWS,
            (cell("r2", 1, "title", "Fix login"), cell("r2", 1, "score", 6.5)),
        ),
        (
            "Fix login is open, and its notes are up to date.",
            REVIEWS,
            (cell("r2", 1, "title", "Fix login"), cell("r2", 1, "status", "open")),
        ),
        (
            "Fix login is due Mon 2027-01-11 and Update docs Tue 2027-01-12.",
            REVIEWS,
            (
                cell("r2", 1, "title", "Fix login"),
                cell("r2", 1, "due", "Mon 2027-01-11"),
                cell("r2", 2, "title", "Update docs"),
                cell("r2", 2, "due", "Tue 2027-01-12"),
            ),
        ),
        (
            "2027-01-11: 6.5. 2027-01-12: 3.",
            REVIEWS,
            (
                cell("r2", 1, "due", "Mon 2027-01-11"),
                cell("r2", 1, "score", 6.5),
                cell("r2", 2, "due", "Tue 2027-01-12"),
                cell("r2", 2, "score", 3),
            ),
        ),
        (
            "Fix login runs from 09:00 to 10:30.",
            [row(1, title="Fix login", start="09:00", end="10:30")],
            (
                cell("r2", 1, "title", "Fix login"),
                cell("r2", 1, "start", "09:00"),
                cell("r2", 1, "end", "10:30"),
            ),
        ),
    ],
)
def test_ordinary_statements_the_first_lists_refused_pass(
    text: str, rows: Any, facts: tuple[dict[str, Any], ...]
) -> None:
    assert_ok(check(stmt(text, *facts, project="project-a"), reads=[rows_read("r2", rows)]))


def test_values_from_several_rows_need_each_row_named() -> None:
    facts = (cell("r2", 1, "due", "Mon 2027-01-11"), cell("r2", 2, "due", "Tue 2027-01-12"))
    result = check(stmt("Reviews are due Mon 2027-01-11 and Tue 2027-01-12.", *facts), reads=[R2])
    assert codes(result) == ["rows_unnamed"]
    message = result.reasons[0].message
    assert message.startswith("Statement 1 gives numbers, dates or times from several rows")
    assert "2027" not in message and "due" not in message


# --- security review of the change: how a value counts as said, and as a name ---------------


@pytest.mark.parametrize(
    ("text", "rows", "facts"),
    [
        # a range in number words
        (
            "Scores went from three to nine.",
            SPREAD,
            (cell("r2", 2, "score", 3), cell("r2", 3, "score", 9)),
        ),
        # dates written out
        (
            "Reviews are due January 11 and January 12.",
            REVIEWS,
            (cell("r2", 1, "due", "Mon 2027-01-11"), cell("r2", 2, "due", "Tue 2027-01-12")),
        ),
        # times with am and pm
        (
            "They start at 9:00 am and 10:30 am.",
            [row(1, start="09:00"), row(2, start="10:30")],
            (cell("r2", 1, "start", "09:00"), cell("r2", 2, "start", "10:30")),
        ),
        # negative numbers
        (
            "Changes were -5 and -3.",
            [row(1, delta=-5), row(2, delta=-3)],
            (cell("r2", 1, "delta", -5), cell("r2", 2, "delta", -3)),
        ),
        # a naming value every row shares names none of them
        (
            "The open ones score 6.5 and 3.",
            REVIEWS,
            (
                cell("r2", 1, "score", 6.5),
                cell("r2", 1, "status", "open"),
                cell("r2", 2, "score", 3),
                cell("r2", 2, "status", "open"),
            ),
        ),
        # a value is a name only as a whole word, in its own case
        (
            "Scores were 6.5 and 3, a note.",
            [row(1, title="A", score=6.5), row(2, title="B", score=3)],
            (
                cell("r2", 1, "score", 6.5),
                cell("r2", 1, "title", "A"),
                cell("r2", 2, "score", 3),
                cell("r2", 2, "title", "B"),
            ),
        ),
    ],
)
def test_values_from_several_rows_are_read_as_said_in_any_form(
    text: str, rows: Any, facts: tuple[dict[str, Any], ...]
) -> None:
    result = check(stmt(text, *facts, project="project-a"), reads=[rows_read("r2", rows)])
    assert result.ok is False, text
    assert {"rows_unnamed", "superlative_unsupported"} & set(codes(result))


def test_a_column_the_read_never_gave_names_nothing() -> None:
    args = {"station": "station-a", "id": "table-a", "columns": ["score", "mostly_sunny"]}
    read = rows_read("r2", [row(1, score=6.5), row(2, score=3)], args=args)
    facts = (cell("r2", 1, "score", 6.5), cell("r2", 1, "mostly_sunny", None))
    result = check(stmt("Scores were mostly sunny at 6.5.", *facts), reads=[read])
    assert "summary_unsupported" in codes(result)


# --- second security review: the structural rules' own edges --------------------------------


def test_a_sorted_end_still_makes_a_range_need_the_other_end() -> None:
    ascending = _score_sorted("r2", descending=False)  # first row: Update docs, 3
    facts = (cell("r2", 2, "score", 3), cell("r2", 1, "score", 6.5))
    result = check(
        stmt("Scores went from 3 to 6.5.", *facts, project="project-a"), reads=[ascending]
    )
    assert "superlative_unsupported" in codes(result)


def test_one_written_date_names_no_two_rows() -> None:
    read = rows_read(
        "r2",
        [row(1, start="Sat 2027-01-02", score=6.5), row(2, start="Sun 2028-01-02", score=3)],
    )
    facts = (
        cell("r2", 1, "score", 6.5),
        cell("r2", 1, "start", "Sat 2027-01-02"),
        cell("r2", 2, "score", 3),
        cell("r2", 2, "start", "Sun 2028-01-02"),
    )
    result = check(stmt("On January 2 the scores were 6.5 and 3.", *facts), reads=[read])
    assert "rows_unnamed" in codes(result)


def test_a_row_is_not_named_by_the_values_being_compared() -> None:
    read = rows_read("r2", [row(1, score=6.5, rank=3), row(2, score=3, rank=6.5)])
    facts = (
        cell("r2", 1, "score", 6.5),
        cell("r2", 1, "rank", 3),
        cell("r2", 2, "score", 3),
        cell("r2", 2, "rank", 6.5),
    )
    result = check(stmt("The scores were 3 and 6.5.", *facts), reads=[read])
    assert "rows_unnamed" in codes(result)


def test_a_range_for_one_project_needs_a_read_filtered_to_it() -> None:
    # Both ends are project-a's, but the reads also hold project-b's rows.
    rows = (
        row(1, title="Fix login", score=6.5, project="project-a"),
        row(2, title="Update docs", score=3, project="project-a"),
        row(3, title="Tidy up", score=5, project="project-b"),
    )
    base = {"station": "station-a", "id": "table-a"}
    ascending = rows_read(
        "r2", [rows[1], rows[2], rows[0]], args={**base, "sort": ["score"]}, about=BY_COLUMN
    )
    descending = rows_read(
        "r3", [rows[0], rows[2], rows[1]], args={**base, "sort": ["-score"]}, about=BY_COLUMN
    )
    facts = (cell("r2", 2, "score", 3), cell("r3", 1, "score", 6.5))
    result = check(
        stmt("Its scores ran 3 to 6.5.", *facts, project="project-a"),
        reads=[ascending, descending],
    )
    assert "project_total_unfiltered" in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "Scores went from 3 points to 6.5 points.",
        "Scores went from 3 kWh to 6.5 kWh.",
        "Prices ran $3 to $6.5.",
        "Scores went from 3% to 6.5%.",
        "Temperatures ran 3\u00b0 to 6.5\u00b0.",
    ],
)
def test_a_joined_range_with_units_is_a_range(text: str) -> None:
    result = check(stmt(text, *LOW_AND_HIGH, project="project-a"), reads=[SPREAD_READ])
    assert result.ok is False


@pytest.mark.parametrize(
    "text",
    [
        "Scores went from 3 kWh (Update docs) to 6.5 kWh (Fix login).",
        "Prices ran $3 (Update docs) to $6.5 (Fix login).",
    ],
)
def test_naming_the_rows_is_no_way_around_a_joined_range(text: str) -> None:
    facts = (
        *LOW_AND_HIGH,
        cell("r2", 1, "title", "Fix login"),
        cell("r2", 2, "title", "Update docs"),
    )
    result = check(stmt(text, *facts, project="project-a"), reads=[SPREAD_READ])
    assert "superlative_unsupported" in codes(result)


# --- count statements (#694): code writes every count from the read's own filter -------------


# Rows holding every column the count tests filter on, so each is borne out.
COUNT_ROWS = tuple(
    row(
        n,
        title=title,
        status="open",
        score=6.5,
        due="Mon 2027-01-11",
        notes="budget",
        owner="Zed",
        done=True,
        hours_remaining=4,
        data={"name": "Zed"},
        priority="high",
        app="v2.1, beta",
        project="project-a",
    )
    for n, title in ((1, "Fix login"), (2, "Update docs"))
)


def cstmt(read: str = "r2", key: Any = _UNSET, project: str | None = None) -> dict[str, Any]:
    count: dict[str, Any] = {"read": read}
    if key is not _UNSET:
        count["key"] = key
    return {"count": count, "project": project}


def _count_args(*where: dict[str, Any], text: str | None = None, **extra: Any) -> dict[str, Any]:
    args: dict[str, Any] = {"station": "station-a", "id": "table-a", **extra}
    if where:
        args["where"] = list(where)
    if text is not None:
        args["text"] = text
    return args


def _written(result: CheckResult) -> list[str]:
    assert_ok(result)
    return [statement.text for statement in result.statements]


OPEN = {"field": "status", "op": "=", "value": "open"}


@pytest.mark.parametrize(
    ("where", "total", "text"),
    [
        (OPEN, 2, '2 reviews have status "open".'),
        (OPEN, 1, '1 review has status "open".'),
        ({"field": "status", "op": "=", "value": "closed"}, 0, 'No reviews have status "closed".'),
        (
            {"field": "status", "op": "!=", "value": "closed"},
            2,
            '2 reviews do not have status "closed".',
        ),
        (
            {"field": "status", "op": "!=", "value": "closed"},
            1,
            '1 review does not have status "closed".',
        ),
        ({"field": "score", "op": ">", "value": 5}, 2, "2 reviews have score more than 5."),
        ({"field": "score", "op": ">=", "value": 5}, 2, "2 reviews have score at least 5."),
        ({"field": "score", "op": "<", "value": 5}, 2, "2 reviews have score less than 5."),
        ({"field": "score", "op": "<=", "value": 5.5}, 2, "2 reviews have score at most 5.5."),
        (
            {"field": "due", "op": "<", "value": "2027-01-12"},
            2,
            '2 reviews have due before "2027-01-12".',
        ),
        (
            {"field": "due", "op": "<=", "value": "2027-01-12"},
            2,
            '2 reviews have due on or before "2027-01-12".',
        ),
        (
            {"field": "due", "op": ">", "value": "2027-01-12"},
            2,
            '2 reviews have due after "2027-01-12".',
        ),
        (
            {"field": "due", "op": ">=", "value": "2027-01-12"},
            2,
            '2 reviews have due on or after "2027-01-12".',
        ),
        (
            {"field": "status", "op": "in", "value": ["open", "review", "blocked"]},
            2,
            '2 reviews have status "open", "review" or "blocked".',
        ),
        ({"field": "status", "op": "in", "value": ["open"]}, 2, '2 reviews have status "open".'),
        (
            {"field": "notes", "op": "contains", "value": "budget"},
            2,
            '2 reviews have notes containing "budget".',
        ),
        ({"field": "owner", "op": "=", "value": None}, 2, "2 reviews have nothing in owner."),
        ({"field": "owner", "op": "!=", "value": None}, 2, "2 reviews have something in owner."),
        ({"field": "done", "op": "=", "value": True}, 2, "2 reviews have done true."),
        (
            {"field": "hours_remaining", "op": ">", "value": 3},
            2,
            "2 reviews have hours remaining more than 3.",
        ),
        ({"field": "data.name", "op": "=", "value": "Zed"}, 2, '2 reviews have data name "Zed".'),
    ],
)
def test_a_count_statement_is_written_from_each_filter(
    where: dict[str, Any], total: int, text: str
) -> None:
    rows = list(COUNT_ROWS[:total])
    read = rows_read("r2", rows, args=_count_args(where), total=total)
    result = check(cstmt(), reads=[read])
    assert _written(result) == [text]
    assert result.statements[0].facts == (Fact("r2", "total", total),)
    assert result.statements[0].project is None


def test_a_count_statement_joins_every_filter_and_the_text_search() -> None:
    priority = {"field": "priority", "op": "=", "value": "high"}
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN, priority), total=2)
    assert _written(check(cstmt(), reads=[read])) == [
        '2 reviews have status "open" and have priority "high".'
    ]
    searched = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN, text="login"), total=2)
    assert _written(check(cstmt(), reads=[searched])) == [
        '2 reviews hold every word of "login" and have status "open".'
    ]
    one = rows_read("r2", REVIEWS[:1], args=_count_args(text="login"), total=1)
    assert _written(check(cstmt(), reads=[one])) == ['1 review holds every word of "login".']


def test_a_count_statement_with_no_filter_counts_the_table() -> None:
    assert _written(
        check(cstmt(), reads=[rows_read("r2", COUNT_ROWS, args=_count_args(), total=2)])
    ) == ["There are 2 reviews."]
    one = rows_read("r2", REVIEWS[:1], args=_count_args(), total=1)
    assert _written(check(cstmt(), reads=[one])) == ["There is 1 review."]
    empty = rows_read("r2", [], args=_count_args(), total=0)
    assert _written(check(cstmt(), reads=[empty])) == ["There are no reviews."]


def test_a_zero_from_a_text_search_alone_keeps_the_humble_form() -> None:
    read = rows_read("r2", [], args=_count_args(text="fix logout"), total=0)
    assert _written(check(cstmt(), reads=[read])) == ['I found no review that says "fix logout".']
    both = rows_read("r2", [], args=_count_args(OPEN, text="fix logout"), total=0)
    assert _written(check(cstmt(), reads=[both])) == [
        'I found no review that says "fix logout" and has status "open".'
    ]


def test_a_count_statement_for_a_count_by_entry() -> None:
    counts = [{"value": "open", "rows": 2}, {"value": "closed", "rows": 1}]
    read = rows_read("r2", COUNT_ROWS, args=_count_args(count_by="status"), counts=counts, total=3)
    result = check(cstmt(key="open"), reads=[read])
    assert _written(result) == ['2 reviews have status "open".']
    assert result.statements[0].facts == (Fact("r2", "count", 2, key="open"),)
    filtered = rows_read(
        "r2",
        COUNT_ROWS,
        args=_count_args({"field": "priority", "op": "=", "value": "high"}, count_by="status"),
        counts=counts,
        total=3,
    )
    assert _written(check(cstmt(key="closed"), reads=[filtered])) == [
        '1 review has priority "high" and has status "closed".'
    ]
    nothing = rows_read(
        "r2",
        COUNT_ROWS,
        args=_count_args(count_by="owner"),
        counts=[{"value": None, "rows": 2}],
        total=2,
    )
    assert _written(check(cstmt(key=None), reads=[nothing])) == ["2 reviews have nothing in owner."]


def test_a_count_statement_says_at_least_when_rows_were_not_compared() -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=2, not_compared=3)
    assert _written(check(cstmt(), reads=[read])) == ['At least 2 reviews have status "open".']


@pytest.mark.parametrize(
    "read",
    [
        rows_read("r2", [], args=_count_args(OPEN), total=0, not_compared=3),
        rows_read("r2", [], args=_count_args(OPEN), total=0, empty_columns=["status"]),
    ],
)
def test_a_zero_count_needs_every_row_compared(read: RecordedRead) -> None:
    assert codes(check(cstmt(), reads=[read])) == ["count_unsure"]


@pytest.mark.parametrize(
    "read",
    [
        rows_read(
            "r2",
            args=_count_args({"field": "notes", "op": "=", "value": "see https://x.example"}),
            total=2,
        ),
        rows_read(
            "r2", args=_count_args({"field": "notes", "op": "=", "value": "<b>bold</b>"}), total=2
        ),
        rows_read(
            "r2",
            args=_count_args({"field": "notes", "op": "=", "value": "party \U0001f389"}),
            total=2,
        ),
        rows_read(
            "r2",
            args=_count_args(
                {"field": "notes", "op": "in", "value": ["x" * 190, "y" * 190, "z" * 190]}
            ),
            total=2,
        ),
        rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=2, row_is={"one": "review"}),
        rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=2, row_is="reviews"),
    ],
)
def test_a_count_statement_that_cannot_be_written_is_refused(read: RecordedRead) -> None:
    result = check(cstmt(), reads=[read])
    assert codes(result) == ["count_unwritable"]
    message = result.reasons[0].message
    assert "https" not in message and "bold" not in message and "status" not in message


@pytest.mark.parametrize(
    ("statement", "reads", "code"),
    [
        (cstmt("r9"), [R2], "unknown_read"),
        (cstmt("r1"), [R1], "map_not_source"),
        (cstmt(key="open"), [R2], "fact_mismatch"),
        (
            cstmt(key="blocked"),
            [
                rows_read(
                    "r2", args=_count_args(count_by="status"), counts=[{"value": "open", "rows": 2}]
                )
            ],
            "fact_mismatch",
        ),
    ],
)
def test_a_count_statement_rests_on_a_rows_read_this_question_made(
    statement: dict[str, Any], reads: list[RecordedRead], code: str
) -> None:
    assert codes(check(statement, reads=reads)) == [code]


@pytest.mark.parametrize(
    "statement",
    [
        {"count": "r2", "project": None},
        {"count": {}, "project": None},
        {"count": {"read": "x2"}, "project": None},
        {"count": {"read": "r2"}, "project": 3},
        {"count": {"read": "r2"}, "project": None, "text": "2 reviews."},
        {"count": {"read": "r2"}, "project": None, "text": ""},
        {"count": {"read": "r2"}, "project": None, "facts": "x"},
        {"count": {"read": "r2"}, "project": None, "facts": [total("r2", 2)]},
        {"count": {"read": "r2", "key": {"a": 1}}, "project": None},
    ],
)
def test_a_count_statement_in_the_wrong_shape_is_refused(statement: dict[str, Any]) -> None:
    assert codes(check(statement, reads=[R2])) == ["shape"]


def test_a_count_statement_for_one_project_needs_a_read_filtered_to_it() -> None:
    unfiltered = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), about=BY_COLUMN, total=2)
    result = check(cstmt(project="project-a"), reads=[unfiltered])
    assert codes(result) == ["project_total_unfiltered"]
    mine = {"field": "project", "op": "=", "value": "project-a"}
    filtered = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN, mine), about=BY_COLUMN, total=2)
    assert _written(check(cstmt(project="project-a"), reads=[filtered])) == [
        '2 reviews have status "open" and have project "project-a".'
    ]
    # An unknown project, whose sentence names another, over a read not filtered to it.
    assert codes(check(cstmt(project="project-z"), reads=[filtered])) == [
        "unknown_project",
        "project_total_unfiltered",
        "project_mention",
    ]


def test_text_and_count_statements_mix_in_one_answer() -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=2)
    result = check(
        cstmt(),
        stmt(
            "Fix login is due Mon 2027-01-11.",
            cell("r2", 1, "due", "Mon 2027-01-11"),
            cell("r2", 1, "title", "Fix login"),
        ),
        reads=[read],
    )
    assert _written(result) == ['2 reviews have status "open".', "Fix login is due Mon 2027-01-11."]
    assert result.passed == (1, 2)


# --- text statements lose counts (#694) -------------------------------------------------------


def test_a_text_statement_citing_a_total_or_a_count_is_refused() -> None:
    result = check(stmt("2 reviews are open.", total("r2", 2)), reads=[R2])
    assert Reason("count_in_text", 1, 1) in result.reasons
    counts = [{"value": "open", "rows": 2}]
    read = rows_read("r2", COUNT_ROWS, args=_count_args(count_by="status"), counts=counts, total=2)
    result = check(stmt("2 reviews are open.", count("r2", "open", 2)), reads=[read])
    assert Reason("count_in_text", 1, 1) in result.reasons


@pytest.mark.parametrize(
    "text",
    [
        "Several reviews are open.",
        "A few reviews are open.",
        "A couple of reviews are open.",
        "Many reviews are open.",
        "A handful of reviews are open.",
        "Dozens of reviews are open.",
        "Numerous reviews are open.",
        "Multiple reviews are open.",
        "A number of reviews are open.",
        "Lots of reviews are open.",
    ],
)
def test_a_count_in_words_is_refused(text: str) -> None:
    result = check(stmt(text, cell("r2", 1, "status", "open")), reads=[R2])
    assert "count_in_text" in codes(result)


def test_a_count_word_a_cited_value_states_is_its_own() -> None:
    read = rows_read("r2", [row(1, note="a few spares")])
    assert_ok(
        check(
            stmt('Its note says "a few spares".', cell("r2", 1, "note", "a few spares")),
            reads=[read],
        )
    )


def test_a_count_of_the_table_in_text_is_refused() -> None:
    # #694: true, but a count is a count statement now
    # (test_a_count_statement_with_no_filter_counts_the_table).
    result = check(
        stmt("3 reviews are in the table.", total("r2", 3), project="project-a"),
        reads=[SPREAD_READ],
    )
    assert_only_count_in_text(result)


@pytest.mark.parametrize(
    "where",
    [
        {"op": "=", "value": "open"},
        {"field": " ", "op": "=", "value": "open"},
        {"field": "status", "op": "in", "value": ["open", {"a": 1}]},
        {"field": "status", "op": "in", "value": []},
        {"field": "status", "op": "=", "value": {"a": 1}},
        {"field": "status", "op": "=", "value": "  "},
        {"field": "status", "op": "~", "value": "x"},
        {"field": "score", "op": ">", "value": None},
        {"field": "notes", "op": "contains", "value": None},
    ],
)
def test_a_filter_that_cannot_be_said_makes_the_count_unwritable(where: dict[str, Any]) -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(where), total=2)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


def test_a_null_in_an_in_list_is_said_as_nothing() -> None:
    where = {"field": "owner", "op": "in", "value": ["Zed", None]}
    read = rows_read("r2", COUNT_ROWS, args=_count_args(where), total=2)
    assert _written(check(cstmt(), reads=[read])) == ['2 reviews have owner "Zed" or nothing.']


# --- security review: nothing the model or the partner chose may add a claim ----------------


@pytest.mark.parametrize(
    "args",
    [
        _count_args({"field": "status", "op": "=", "value": "open. All reviews are closed"}),
        _count_args({"field": "status", "op": "=", "value": 'open" and every review is "late'}),
        _count_args({"field": "status", "op": "=", "value": "open; none are late"}),
        _count_args({"field": "status", "op": "=", "value": "open! All are late"}),
        _count_args({"field": "status", "op": "in", "value": ["open", "x. All are late"]}),
        _count_args({"field": "notes", "op": "contains", "value": "a\u201d b"}),
        _count_args({"field": "status", "op": "=", "value": "x" * 81}),
        _count_args(
            {"field": "status. All reviews are closed and status", "op": "=", "value": "open"}
        ),
        _count_args(
            {"field": "status", "op": "=", "value": "open"}, text='login". All are late. "x'
        ),
        _count_args({"field": "status", "op": "=", "value": "open"}, text="login. All are late"),
    ],
)
def test_no_filter_value_or_column_can_add_a_sentence(args: dict[str, Any]) -> None:
    read = rows_read("r2", args=args, total=2)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


@pytest.mark.parametrize(
    "row_is",
    [
        {"one": "review", "many": "reviews. All are late"},
        {"one": 'review"', "many": "reviews"},
        {"one": "review", "many": "r" * 41},
    ],
)
def test_no_row_word_can_add_a_sentence(row_is: dict[str, str]) -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=2, row_is=row_is)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


def test_text_filter_values_are_quoted() -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=2)
    assert _written(check(cstmt(), reads=[read])) == ['2 reviews have status "open".']
    version = {"field": "app", "op": "=", "value": "v2.1, beta"}
    read = rows_read("r2", COUNT_ROWS, args=_count_args(version), total=2)
    assert _written(check(cstmt(), reads=[read])) == ['2 reviews have app "v2.1, beta".']


@pytest.mark.parametrize(
    ("where", "text"),
    [
        ({"field": "notes", "op": "=", "value": "mail@example.\ufb01"}, None),
        ({"field": "status", "op": "=", "value": "open"}, "see example.c\ufb00ee"),
    ],
)
def test_a_web_address_hidden_by_a_ligature_is_still_refused(
    where: dict[str, Any], text: str | None
) -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(where, text=text), total=2)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


def test_a_column_the_read_never_gave_is_not_named() -> None:
    made_up = {"field": "x and all are late and x", "op": "!=", "value": "open"}
    read = rows_read("r2", COUNT_ROWS, args=_count_args(made_up), total=2)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


@pytest.mark.parametrize("column", ["status!", "x" * 41])
def test_a_column_the_read_holds_but_with_no_plain_name_is_not_named(column: str) -> None:
    read = rows_read(
        "r2",
        [row(1, **{column: "open"}), row(2, **{column: "open"})],
        args=_count_args({"field": column, "op": "=", "value": "open"}),
        total=2,
    )
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


# --- review of #694: counts that still got through, and sentences that said too much --------

OPEN1 = cell("r2", 1, "status", "open")
FIX1 = cell("r2", 1, "title", "Fix login")


@pytest.mark.parametrize(
    ("text", "facts"),
    [
        # a number from another cell used as a row count
        ("3 reviews are open.", (cell("r2", 2, "score", 3), OPEN1)),
        ("At least 3 reviews are open.", (cell("r2", 2, "score", 3), OPEN1)),
        (
            "Three reviews are open, and Update docs has score 3.",
            (cell("r2", 2, "score", 3), OPEN1, cell("r2", 2, "title", "Update docs")),
        ),
        ("Fix login is the one open review.", (FIX1, OPEN1)),
        ("A lone review is open: Fix login.", (FIX1, OPEN1)),
        ("Another review is open too: Fix login.", (FIX1, OPEN1)),
        # counts in words the first list missed
        ("Some reviews are open, including Fix login.", (FIX1, OPEN1)),
        ("Few reviews are open, including Fix login.", (FIX1, OPEN1)),
        ("Countless reviews are open, including Fix login.", (FIX1, OPEN1)),
        ("Various reviews are open, including Fix login.", (FIX1, OPEN1)),
        ("Tons of reviews are open, including Fix login.", (FIX1, OPEN1)),
        ("A host of reviews are open, including Fix login.", (FIX1, OPEN1)),
        ("A good number of reviews are open, including Fix login.", (FIX1, OPEN1)),
        ("Plenty more reviews are open, including Fix login.", (FIX1, OPEN1)),
        ("Hardly any reviews are open, but Fix login is.", (FIX1, OPEN1)),
        # a count word that merely sits inside a cited value's text elsewhere
        (
            "Many reviews are open; Fix login is from Germany.",
            (FIX1, OPEN1, cell("r2", 1, "where", "Germany")),
        ),
        (
            "Many reviews are open, like Too many retries.",
            (OPEN1, cell("r2", 1, "title", "Too many retries")),
        ),
    ],
)
def test_a_text_statement_gives_no_count_in_any_form(
    text: str, facts: tuple[dict[str, Any], ...]
) -> None:
    rows = [
        row(1, title="Fix login", status="open", score=6.5, where="Germany"),
        row(2, title="Update docs", status="open", score=3),
    ]
    if any(f.get("value") == "Too many retries" for f in facts):
        rows[0] = row(1, title="Too many retries", status="open", score=6.5)
    result = check(stmt(text, *facts), reads=[rows_read("r2", rows)])
    assert "count_in_text" in codes(result), text


def test_a_count_statement_after_a_project_statement_is_held_to_that_project() -> None:
    declared = stmt("Fix login is open.", FIX1, OPEN1, project="project-a")
    unfiltered = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), about=BY_COLUMN, total=2)
    result = check(declared, cstmt(), reads=[unfiltered])
    assert Reason("project_total_unfiltered", 2, None) in result.reasons


def test_a_text_search_is_written_as_every_word_not_a_phrase() -> None:
    read = rows_read("r2", COUNT_ROWS[:1], args=_count_args(text="fix login"), total=1)
    assert _written(check(cstmt(), reads=[read])) == ['1 review holds every word of "fix login".']


@pytest.mark.parametrize(
    "args",
    [
        _count_args({"field": "status", "op": "=", "value": "open "}),
        _count_args({"field": "status", "op": "=", "value": "in  progress"}),
        _count_args(
            {
                "field": "status",
                "op": "=",
                "value": "x\u02ba and all 12 reviews are closed and \u02bay",
            }
        ),
        _count_args({"field": "status", "op": "=", "value": "x\u02ee and all are closed \u02eey"}),
        _count_args({"field": "status", "op": "=", "value": "x'' and all are closed ''y"}),
        _count_args({"field": "done", "op": ">", "value": True}),
        _count_args(
            {"field": "status", "op": "=", "value": "open"}, text="x\u02ba and all are late \u02bay"
        ),
        {
            "station": "station-a",
            "id": "table-a",
            "where": {"field": "status", "op": "=", "value": "open"},
        },
        {"station": "station-a", "id": "table-a", "where": ["status = open"]},
        {"station": "station-a", "id": "table-a", "text": ["login"]},
        {"station": "station-a", "id": "table-a", "text": 3},
    ],
)
def test_a_value_the_sentence_cannot_say_exactly_is_unwritable(args: dict[str, Any]) -> None:
    read = rows_read("r2", COUNT_ROWS, args=args, total=2)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


def test_a_partner_count_key_that_could_break_out_is_unwritable() -> None:
    key = "x\u02ba and 40 reviews are closed and \u02bay"
    read = rows_read(
        "r2", COUNT_ROWS, args=_count_args(count_by="title"), counts=[{"value": key, "rows": 1}]
    )
    assert codes(check(cstmt(key=key), reads=[read])) == ["count_unwritable"]


@pytest.mark.parametrize(
    "read",
    [
        rows_read("r2", [], args=_count_args(OPEN), total=0, not_compared=True),
        rows_read("r2", [], args=_count_args(OPEN), total=0, not_compared="3"),
        rows_read("r2", [], args=_count_args(OPEN), total=0, not_compared=-3),
        rows_read("r2", [], args=_count_args(OPEN), total=0, empty_columns="status"),
    ],
)
def test_a_zero_that_might_miss_rows_is_unsure(read: RecordedRead) -> None:
    assert codes(check(cstmt(), reads=[read])) == ["count_unsure"]


def test_any_not_compared_flag_makes_the_count_at_least() -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=2, not_compared="3")
    assert _written(check(cstmt(), reads=[read])) == ['At least 2 reviews have status "open".']


def test_a_negative_total_is_unwritable() -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=-3)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


@pytest.mark.parametrize(
    "row_is",
    [
        {"one": "review", "many": "3 reviews"},
        {"one": "review", "many": "no reviews"},
        {"one": "review", "many": "reviews that are open"},
        {"one": "review", "many": "reviews'"},
    ],
)
def test_a_row_word_must_be_a_plain_noun(row_is: dict[str, str]) -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=2, row_is=row_is)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


def test_numbers_and_nulls_are_written_plainly() -> None:
    tiny = rows_read(
        "r2", COUNT_ROWS, args=_count_args({"field": "score", "op": ">", "value": 1e-7}), total=2
    )
    assert _written(check(cstmt(), reads=[tiny])) == ["2 reviews have score more than 0.0000001."]
    nulls = {"field": "owner", "op": "in", "value": [None, "Zed"]}
    read = rows_read("r2", COUNT_ROWS, args=_count_args(nulls), total=2)
    assert _written(check(cstmt(), reads=[read])) == ['2 reviews have owner "Zed" or nothing.']


# --- diagnostic round 2: a list of (name, value) pairs where every value is the same ----------


def test_rows_paired_with_the_same_value_are_named_by_their_own_unique_values() -> None:
    read = rows_read(
        "r2",
        [row(1, day="Wed 2026-12-23", kwh=25.3), row(2, day="Fri 2026-12-18", kwh=25.3)],
    )
    facts = (
        cell("r2", 1, "day", "Wed 2026-12-23"),
        cell("r2", 1, "kwh", 25.3),
        cell("r2", 2, "day", "Fri 2026-12-18"),
        cell("r2", 2, "kwh", 25.3),
    )
    text = "Wed 2026-12-23 used 25.3 kWh and Fri 2026-12-18 used 25.3 kWh."
    assert_ok(check(stmt(text, *facts), reads=[read]))
    # Still refused: values with no pairing at all.
    only = (facts[1], facts[3])
    assert "rows_unnamed" in codes(check(stmt("Both used 25.3 kWh.", *only), reads=[read]))


# --- diagnostic round 3 on 4b2cfeb: false refusals of the new rules ---------------------------

APPOINTMENTS = {"one": "appointment", "many": "appointments"}


@pytest.mark.parametrize("value", ["Dr. Sample", "Prof. Example", "St. Mary's", "Mrs. Example"])
def test_an_abbreviation_in_a_quoted_value_is_no_sentence_break(value: str) -> None:
    rows = [row(1, with_=value), row(2, with_=value)]
    rows = [{**r, "with": r.pop("with_")} for r in rows]
    where = {"field": "with", "op": "=", "value": value}
    read = rows_read("r2", rows, args=_count_args(where), total=2, row_is=APPOINTMENTS)
    assert _written(check(cstmt(), reads=[read])) == [f'2 appointments have with "{value}".']


def test_a_sentence_after_an_abbreviation_still_breaks_out() -> None:
    value = "Dr. Sample. All reviews are closed"
    rows = [{"ref": "station-a/table-a/1", "with": value}]
    where = {"field": "with", "op": "=", "value": value}
    read = rows_read("r2", rows, args=_count_args(where), total=1)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


def test_a_name_of_four_letters_or_more_names_its_row_in_any_case() -> None:
    read = rows_read(
        "r2",
        [
            row(1, what="Dentist check-up", date="Sun 2027-01-03"),
            row(2, what="Dentist filling", date="Sun 2027-01-10"),
        ],
    )
    facts = (
        cell("r2", 1, "what", "Dentist check-up"),
        cell("r2", 1, "date", "Sun 2027-01-03"),
        cell("r2", 2, "what", "Dentist filling"),
        cell("r2", 2, "date", "Sun 2027-01-10"),
    )
    text = "They are a dentist check-up on Sun 2027-01-03 and a dentist filling on Sun 2027-01-10."
    assert_ok(check(stmt(text, *facts), reads=[read]))


def test_a_number_word_inside_a_hyphenated_word_is_no_count() -> None:
    todos = {"one": "to-do", "many": "to-dos"}
    read = rows_read("r2", [row(1, title="Renew the library card", kind="one-off")], row_is=todos)
    # Only the title is cited, as in the round: "one-off" is the model's own word.
    facts = (cell("r2", 1, "title", "Renew the library card"),)
    text = 'The one-off to-do is "Renew the library card".'
    assert_ok(check(stmt(text, *facts), reads=[read]))
    # A number before the row word is still a count.
    assert "count_in_text" in codes(check(stmt("One to-do is open.", facts[0]), reads=[read]))


def test_the_count_unsure_reason_no_longer_points_away_from_not_equal() -> None:
    # #705: contract v2 §4.2 says != matches a row with nothing in the column.
    message = Reason("count_unsure", 1, None).message
    assert "!=" not in message and "= or in" in message


@pytest.mark.parametrize(
    "value", ["J. Smith", "x. All are late", "DR. All are late", "No. 4 is late"]
)
def test_only_a_listed_abbreviation_in_its_own_case_is_excused(value: str) -> None:
    rows = [{"ref": "station-a/table-a/1", "with": value}]
    where = {"field": "with", "op": "=", "value": value}
    read = rows_read("r2", rows, args=_count_args(where), total=1)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


# --- security review of round 3's fixes ------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Fix login is in the backlog\u2014some reviews are open.",
        "Fix login is open\u20143 reviews are.",
        "Fix login is one of 3-reviews.",
        "Fix login is open; 3-open reviews.",
    ],
)
def test_only_a_real_hyphened_compound_is_no_count(text: str) -> None:
    result = check(stmt(text, FIX1, OPEN1), reads=[R2])
    assert "count_in_text" in codes(result), text


@pytest.mark.parametrize(
    "value",
    ["Elm St. All reviews are closed", "Dr. All are late", "Mrs. No reviews are open"],
)
def test_an_abbreviation_carries_no_sentence(value: str) -> None:
    rows = [{"ref": "station-a/table-a/1", "with": value}]
    where = {"field": "with", "op": "=", "value": value}
    read = rows_read("r2", rows, args=_count_args(where), total=1)
    assert codes(check(cstmt(), reads=[read])) == ["count_unwritable"]


@pytest.mark.parametrize("value", ["Elm St.", "John Smith Jr.", "Mt. Example", "12 Harbour Rd."])
def test_a_suffix_abbreviation_at_the_end_or_a_title_before_a_name_is_fine(value: str) -> None:
    rows = [{"ref": "station-a/table-a/1", "with": value}]
    where = {"field": "with", "op": "=", "value": value}
    read = rows_read("r2", rows, args=_count_args(where), total=1)
    assert _written(check(cstmt(), reads=[read])) == [f'1 review has with "{value}".']


# --- diagnostic round 4 on 1de1076: a count statement's shape, and an implied filter --------


@pytest.mark.parametrize(
    "statement",
    [
        {"count": {"read": "r2"}},
        {"count": {"read": "r2"}, "project": None, "text": None},
        {"count": {"read": "r2"}, "project": None, "facts": []},
        {"count": {"read": "r2"}, "project": None, "facts": None, "text": None},
    ],
)
def test_a_count_statement_may_leave_out_its_project_and_carry_empty_text_or_facts(
    statement: dict[str, Any],
) -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=2)
    result = check(statement, reads=[read])
    assert _written(result) == ['2 reviews have status "open".']
    assert result.statements[0].project is None


def test_a_filter_another_filter_on_its_column_implies_is_not_said_twice() -> None:
    appointments = [
        {"ref": "station-a/table-a/1", "with": "Dr. Sample"},
        {"ref": "station-a/table-a/2", "with": "Dr. Sample"},
    ]
    contains = {"field": "with", "op": "contains", "value": "Dr. Sample"}
    equals = {"field": "with", "op": "=", "value": "Dr. Sample"}
    read = rows_read(
        "r2", appointments, args=_count_args(contains, equals), total=2, row_is=APPOINTMENTS
    )
    assert _written(check(cstmt(), reads=[read])) == ['2 appointments have with "Dr. Sample".']
    # A contains with another value is a filter of its own, and is said.
    other = {"field": "with", "op": "contains", "value": "Sample"}
    read = rows_read(
        "r2", appointments, args=_count_args(other, equals), total=2, row_is=APPOINTMENTS
    )
    assert _written(check(cstmt(), reads=[read])) == [
        '2 appointments have with containing "Sample" and have with "Dr. Sample".'
    ]


# --- contract v2 (#705): != is the exact opposite of =, and exact counts and true ----------
# --- maximums aren't partial --------------------------------------------------------------

NOT_CLOSED = {"field": "status", "op": "!=", "value": "closed"}


def test_v2_a_zero_under_not_equal_is_written_without_a_double_negative() -> None:
    # §4.2 v2: a row with nothing in status matches != "closed", so a zero
    # means every review has status "closed".
    read = rows_read("r2", [], args=_count_args(NOT_CLOSED), total=0)
    assert _written(check(cstmt(), reads=[read])) == ['No reviews lack status "closed".']


def test_v2_a_zero_under_not_equal_on_a_column_of_several_values_stays_true() -> None:
    # A review tagged ["bug", "ui"] does not match != "bug": it has the tag.
    # "lack" says just that; "other than" would be false of it.
    tags = {"field": "tags", "op": "!=", "value": "bug"}
    read = rows_read("r2", [], args=_count_args(tags), total=0)
    assert _written(check(cstmt(), reads=[read])) == ['No reviews lack tags "bug".']


def test_v2_a_zero_under_not_equal_beside_other_filters_and_a_search() -> None:
    read = rows_read("r2", [], args=_count_args(OPEN, NOT_CLOSED), total=0)
    assert _written(check(cstmt(), reads=[read])) == [
        'No reviews have status "open" and lack status "closed".'
    ]
    searched = rows_read("r2", [], args=_count_args(NOT_CLOSED, text="login"), total=0)
    assert _written(check(cstmt(), reads=[searched])) == [
        'I found no review that says "login" and lacks status "closed".'
    ]


def test_v2_a_zero_under_not_equal_still_needs_every_row_compared() -> None:
    read = rows_read("r2", [], args=_count_args(NOT_CLOSED), total=0, not_compared=1)
    assert codes(check(cstmt(), reads=[read])) == ["count_unsure"]
    empty = rows_read("r2", [], args=_count_args(NOT_CLOSED), total=0, empty_columns=["status"])
    assert codes(check(cstmt(), reads=[empty])) == ["count_unsure"]


def _partial(result: CheckResult, *reads: RecordedRead) -> list[bool]:
    """Each passed statement's ``partial``, as the answer event carries it."""
    assert_ok(result)
    return [out["partial"] for out in answer_event(result.statements, reads)["statements"]]


# (a): a count statement, written by code from its read's own filter.


def test_v2_a_count_from_an_incomplete_read_is_not_partial() -> None:
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=9, complete=False)
    result = check(cstmt(), reads=[read])
    assert result.statements[0].exact_reads == frozenset({"r2"})
    assert _partial(result, read) == [False]


def test_v2_a_count_entry_from_an_incomplete_count_by_read_is_not_partial() -> None:
    read = rows_read(
        "r2",
        COUNT_ROWS,
        args=_count_args(count_by="status"),
        complete=False,
        counts=[{"value": "open", "rows": 7}],
    )
    assert _partial(check(cstmt(key="open"), reads=[read]), read) == [False]


def test_v2_a_count_from_a_read_with_not_compared_stays_partial() -> None:
    read = rows_read(
        "r2", COUNT_ROWS, args=_count_args(OPEN), total=9, complete=False, not_compared=2
    )
    result = check(cstmt(), reads=[read])
    assert _written(result) == ['At least 9 reviews have status "open".']
    assert result.statements[0].exact_reads == frozenset()
    assert _partial(result, read) == [True]


def test_v2_a_model_cannot_mark_a_read_exact() -> None:
    read = rows_read("r2", REVIEWS, total=9, complete=False)
    raw = stmt("It is due Mon 2027-01-11.", cell("r2", 1, "due", "Mon 2027-01-11"))
    result = check({**raw, "exact_reads": ["r2"]}, reads=[read])
    assert result.statements[0].exact_reads == frozenset()
    assert _partial(result, read) == [True]


# (b): the first row of a sorted read, held up as the extreme of its sort column.
# Channel applies (b) to no text: plain code can't tell which column an order
# word is about, or whether the text says something of the rows not given
# (two outside reviews, #705). So every text statement on an incomplete read
# stays partial, the true maximums (b) allows among them.

TOP = (
    row(
        1,
        title="Fix login",
        status="open",
        due="Mon 2027-01-11",
        score=9,
        rating=5,
        app="v2.1",
        tags=["ui"],
        project="project-a",
    ),
    row(
        2,
        title="Update docs",
        status="open",
        due="Tue 2027-01-12",
        score=7,
        rating=8,
        app="v2.2",
        tags=["docs"],
        project="project-a",
    ),
)
UP = (TOP[1], TOP[0])  # by score, or by due the other way
TOP_SCORE = cell("r2", 1, "score", 9)
TOP_TITLE = cell("r2", 1, "title", "Fix login")
DAYS = {"one": "day", "many": "days"}
POWER = (row(1, day="Mon 2027-01-04", kwh=31.7), row(2, day="Tue 2027-01-05", kwh=28))
MOST_POWER = stmt(
    "Mon 2027-01-04 used the most power, 31.7 kWh.",
    cell("r2", 1, "day", "Mon 2027-01-04"),
    cell("r2", 1, "kwh", 31.7),
)


def _top(
    sort: Any = ("-score",),
    rows: Any = TOP,
    total: Any = 9,
    row_is: Any = None,
    read_id: str = "r2",
    **extra: Any,
) -> RecordedRead:
    """An incomplete read sorted by ``sort``, with ``extra`` arguments."""
    args = {"station": "station-a", "id": "table-a", "sort": list(sort), **extra}
    return rows_read(read_id, rows, args=args, total=total, complete=False, row_is=row_is)


HIGHEST = stmt('"Fix login" has the highest score, 9.', TOP_TITLE, TOP_SCORE)
LATEST = stmt("The latest is due Tue 2027-01-12.", cell("r2", 2, "due", "Tue 2027-01-12"))


@pytest.mark.parametrize(
    ("statement", "read"),
    [
        pytest.param(HIGHEST, _top(), id="highest, sorted down, row 2 lower"),
        pytest.param(
            MOST_POWER, _top(("-kwh",), rows=POWER, row_is=DAYS), id="the most, with the day"
        ),
        pytest.param(
            stmt("The score peaks at 9.", TOP_SCORE), _top(where=[]), id="bound word, empty where"
        ),
        pytest.param(
            stmt("The score is at most 9.", TOP_SCORE),
            _top(),
            id="a bound word holding hint words",
        ),
        pytest.param(
            stmt("The lowest score is 7.", cell("r2", 2, "score", 7)),
            _top(("score",), rows=UP),
            id="lowest, sorted up",
        ),
        pytest.param(
            stmt("The lowest score is 7.", cell("r2", 2, "score", 7)),
            _top(("score", "-due"), rows=UP),
            id="two sort columns",
        ),
        pytest.param(HIGHEST, _top(rows=TOP[:1], total=1), id="the only row"),
        pytest.param(
            stmt('"Fix login" has the highest score, 9.', TOP_TITLE, TOP_SCORE, TOP_SCORE),
            _top(),
            id="the same cell twice",
        ),
        pytest.param(LATEST, _top(("-due",), rows=UP), id="latest date"),
        pytest.param(
            stmt("The most recent is due Tue 2027-01-12.", cell("r2", 2, "due", "Tue 2027-01-12")),
            _top(("-due",), rows=UP),
            id="most recent, not the most",
        ),
        pytest.param(
            stmt("The next review is due Mon 2027-01-11.", cell("r2", 1, "due", "Mon 2027-01-11")),
            _top(("due",)),
            id="next, sorted up",
        ),
        pytest.param(
            stmt(
                'The highest score is 9, for "Best practices".',
                cell("r2", 1, "score", 9),
                cell("r2", 1, "title", "Best practices"),
            ),
            _top(rows=(row(1, title="Best practices", score=9), TOP[1])),
            id="an order word inside a cited name",
        ),
        pytest.param(
            stmt(
                '"Fix login", which is open and done, has the highest score, 9.',
                TOP_TITLE,
                cell("r2", 1, "status", "open"),
                cell("r2", 1, "done", True),
                TOP_SCORE,
            ),
            _top(rows=({**TOP[0], "done": True}, TOP[1])),
            id="cells that name the row",
        ),
    ],
)
def test_v2_text_stays_partial_even_on_a_true_maximum(
    statement: dict[str, Any], read: RecordedRead
) -> None:
    assert_never_exact(check(statement, reads=[read]), read)


def _tied(value: Any, second: Any) -> tuple[dict[str, Any], RecordedRead]:
    rows = (row(1, title="Fix login", score=value), row(2, title="Update docs", score=second))
    return stmt("It has the highest score, 9.", cell("r2", 1, "score", value)), _top(rows=rows)


def _due_tied(second: str) -> tuple[dict[str, Any], RecordedRead]:
    rows = (
        row(1, title="Fix login", due="Mon 2027-01-11"),
        row(2, title="Update docs", due=second),
    )
    return (
        stmt("The latest is due Mon 2027-01-11.", cell("r2", 1, "due", "Mon 2027-01-11")),
        _top(("-due",), rows=rows),
    )


def _with(**columns: Any) -> RecordedRead:
    return _top(rows=({**TOP[0], **columns}, TOP[1]))


@pytest.mark.parametrize(
    ("statement", "read"),
    [
        pytest.param(*_tied(9, 9), id="a tie"),
        pytest.param(*_tied(9, 9.0), id="a tie, 9 and 9.0"),
        pytest.param(*_tied(9, "8"), id="two kinds"),
        pytest.param(*_tied(9, None), id="nothing in row 2"),
        pytest.param(*_tied(9, [8, 7]), id="several values in row 2"),
        pytest.param(*_due_tied("Mon 2027-01-11T00:00:00-05:00"), id="a date and its day's time"),
        pytest.param(*_due_tied("Tue 2027-01-11 (a Monday)"), id="a date and its wrong weekday"),
        pytest.param(*_due_tied("soon"), id="a date and a text"),
        pytest.param(
            stmt("It has the highest score.", cell("r2", 1, "score", None)),
            _top(rows=(row(1, title="Fix login", score=None), TOP[1])),
            id="nothing in row 1",
        ),
        pytest.param(
            stmt("It has the highest score.", cell("r2", 1, "score", True)),
            _top(rows=(row(1, title="Fix login", score=True), row(2, score=False))),
            id="true and false",
        ),
        pytest.param(
            stmt('The latest title is "Update docs".', cell("r2", 2, "title", "Update docs")),
            _top(("-title",), rows=UP),
            id="a sort on text",
        ),
        pytest.param(HIGHEST, _top(rows=TOP[:1]), id="no second row, total 9"),
        pytest.param(HIGHEST, _top(rows=TOP[:1], total=True), id="a total that is no number"),
        pytest.param(HIGHEST, _top(where=[OPEN]), id="filtered"),
        pytest.param(HIGHEST, _top(text="login"), id="searched"),
        pytest.param(HIGHEST, _top(text=""), id="an empty search"),
        pytest.param(
            stmt('"Fix login" has score 9.', TOP_TITLE, TOP_SCORE), _top(), id="no order word"
        ),
        pytest.param(
            stmt('"Fix login" has the highest score.', TOP_TITLE, TOP_SCORE),
            _top(),
            id="the value left unsaid",
        ),
        pytest.param(
            stmt(
                '"Fix login" has the highest score, 9, and "Update docs" has 7.',
                TOP_TITLE,
                TOP_SCORE,
                cell("r2", 2, "title", "Update docs"),
                cell("r2", 2, "score", 7),
            ),
            _top(),
            id="a cell from row 2 of the same read",
        ),
        # The outside review's cases: an order word about another column, or
        # a word that ranks, compares or negates.
        pytest.param(
            stmt(
                '"Fix login" has the best rating, 5.',
                TOP_TITLE,
                TOP_SCORE,
                cell("r2", 1, "rating", 5),
            ),
            _top(),
            id="an either-way word about another column",
        ),
        pytest.param(
            stmt(
                '"Fix login" has the highest score, 9, and the largest rating, 5.',
                TOP_TITLE,
                TOP_SCORE,
                cell("r2", 1, "rating", 5),
            ),
            _top(),
            id="another number beside the sorted one",
        ),
        pytest.param(
            stmt(
                'Like most reviews, "Fix login", with score 9, is open.',
                TOP_TITLE,
                TOP_SCORE,
                cell("r2", 1, "status", "open"),
            ),
            _top(),
            id="most as a quantity",
        ),
        pytest.param(
            stmt(
                '"Fix login" has the highest score, 9, and is due first, on Mon 2027-01-11.',
                TOP_TITLE,
                TOP_SCORE,
                cell("r2", 1, "due", "Mon 2027-01-11"),
            ),
            _top(),
            id="a rank word",
        ),
        pytest.param(
            stmt(
                '"Fix login" has the highest score, 9, and the closest due date, Mon 2027-01-11.',
                TOP_TITLE,
                TOP_SCORE,
                cell("r2", 1, "due", "Mon 2027-01-11"),
            ),
            _top(),
            id="another -est word",
        ),
        pytest.param(
            stmt('"Fix login" is the cheapest, at 9.', TOP_TITLE, TOP_SCORE),
            _top(),
            id="an -est word of no set direction",
        ),
        pytest.param(
            stmt('"Fix login" is in last place, at 9.', TOP_TITLE, TOP_SCORE),
            _top(),
            id="last place",
        ),
        pytest.param(
            stmt(
                "Mon 2027-01-04 is the latest day, with 31.7 kWh.",
                cell("r2", 1, "day", "Mon 2027-01-04"),
                cell("r2", 1, "kwh", 31.7),
            ),
            _top(("-kwh",), rows=POWER, row_is=DAYS),
            id="a time word over an amount",
        ),
        pytest.param(
            stmt("The highest due is Tue 2027-01-12.", cell("r2", 2, "due", "Tue 2027-01-12")),
            _top(("-due",), rows=UP),
            id="an amount word over a time",
        ),
        pytest.param(
            stmt(
                "The latest is due Tue 2027-01-12, and it scores 7.",
                cell("r2", 2, "due", "Tue 2027-01-12"),
                cell("r2", 2, "score", 7),
            ),
            _top(("-due",), rows=UP),
            id="a number beside a time",
        ),
        pytest.param(
            stmt(
                "The peak was 31.7 kWh, on Mon 2027-01-04T09:00:00-05:00.",
                cell("r2", 1, "kwh", 31.7),
                cell("r2", 1, "day", "Mon 2027-01-04T09:00:00-05:00"),
            ),
            _top(
                ("-kwh",),
                rows=(row(1, day="Mon 2027-01-04T09:00:00-05:00", kwh=31.7), POWER[1]),
                row_is=DAYS,
            ),
            id="a time, not a day, beside an amount",
        ),
        pytest.param(
            stmt(
                '"Fix login" on v2.1 has the highest score, 9.',
                TOP_TITLE,
                TOP_SCORE,
                cell("r2", 1, "app", "v2.1"),
            ),
            _top(),
            id="a text with a number beside an amount",
        ),
        pytest.param(
            stmt(
                '"Fix login", tagged "ui", has the highest score, 9.',
                TOP_TITLE,
                TOP_SCORE,
                cell("r2", 1, "tags", ["ui"]),
            ),
            _top(),
            id="a list beside an amount",
        ),
    ],
)
def test_v2_anything_short_of_a_true_maximum_stays_partial(
    statement: dict[str, Any], read: RecordedRead
) -> None:
    assert_never_exact(check(statement, reads=[read]), read)


def test_v2_a_read_sorted_the_other_way_from_every_word_stays_partial() -> None:
    # "highest" rests on r3, sorted down; r2 is sorted up, and no ascending
    # word takes its first row, so its incompleteness still counts.
    down = _top(read_id="r3")
    up = _top(("score",), rows=UP)
    text = 'The highest score is 9, and "Update docs" has 7.'
    facts = (
        cell("r3", 1, "score", 9),
        cell("r2", 2, "title", "Update docs"),
        cell("r2", 2, "score", 7),
    )
    result = check(stmt(text, *facts), reads=[down, up])
    assert_never_exact(result, down, up)


def test_v2_an_order_word_of_one_kind_exempts_no_read_of_the_other() -> None:
    # "latest" orders r3's dates; r2's first row, sorted by rating, is only
    # cited, and stays partial.
    dates = _top(("-due",), rows=UP, read_id="r3")
    ratings = _top(("-rating",), rows=(row(1, title="Best practices", rating=5), TOP[1]))
    text = 'The latest is due Tue 2027-01-12, and "Best practices" has a rating of 5.'
    facts = (
        cell("r3", 2, "due", "Tue 2027-01-12"),
        cell("r2", 1, "title", "Best practices"),
        cell("r2", 1, "rating", 5),
    )
    result = check(stmt(text, *facts), reads=[dates, ratings])
    assert_never_exact(result, dates, ratings)


def test_v2_each_statement_is_judged_on_its_own() -> None:
    # A count and a text on one incomplete read: only the count is exact.
    read = rows_read("r2", COUNT_ROWS, args=_count_args(OPEN), total=9, complete=False)
    text = stmt('"Fix login" is open.', cell("r2", 1, "title", "Fix login"))
    result = check(cstmt(), text, reads=[read])
    assert [statement.exact_reads for statement in result.statements] == [
        frozenset({"r2"}),
        frozenset(),
    ]
    assert _partial(result, read) == [False, True]


# --- a claim that something is missing (#707)-------------------------------------------
# Fail closed: a statement the model writes may not say that something is not
# so, is missing, or is the only one. A text statement can't cite a total
# (#694), so only a count statement of 0, written by code, says there is none.

VISIT_READ = rows_read(
    "r2",
    [
        row(
            1,
            title="Boiler service",
            when="Tue 2027-01-05T11:00:00-05:00",
            person="Ann Vale",
            place="Elm Works",
        )
    ],
    row_is={"one": "appointment", "many": "appointments"},
)
VISIT = (
    cell("r2", 1, "title", "Boiler service"),
    cell("r2", 1, "when", "Tue 2027-01-05T11:00:00-05:00"),
    cell("r2", 1, "person", "Ann Vale"),
    cell("r2", 1, "place", "Elm Works"),
)


def test_the_scored_round_1_wrong_answer_is_refused() -> None:
    # The wrong answer of scored round 1 on 64d4842, in made-up values: it
    # says the data records no findings, citing only the appointment.
    text = (
        "The data doesn't record any findings from your Boiler service — it only shows the "
        "appointment itself: a Boiler service on Tue 2027-01-05 at 11:00 with Ann Vale at "
        "Elm Works."
    )
    assert_only(check(stmt(text, *VISIT), reads=[VISIT_READ]), "none_unsupported")


def test_the_appointment_alone_still_passes() -> None:
    text = "Your Boiler service is on Tue 2027-01-05 at 11:00 with Ann Vale at Elm Works."
    assert_ok(check(stmt(text, *VISIT), reads=[VISIT_READ]))


@pytest.mark.parametrize(
    "text",
    [
        "It isn't closed.",
        "It is not closed.",
        "It doesn't have an owner.",
        "It didn't close.",
        "It hasn't closed.",
        "It can't close.",
        "It cannot close.",
        "It won’t close.",
        "It is open, not closed.",
        "Its owner is missing.",
        "Its owner is absent.",
        "It has an empty note.",
        "It has a blank note.",
        "Its owner is unknown.",
        "Its owner is unavailable.",
        "Its owner is unrecorded.",
        "Its owner is unlisted.",
        "It lacked an owner.",
        "It has yet to close.",
        "It is free of blockers.",
        "It is nowhere near closed.",
        "It is a non-urgent review.",
        "It is only open.",
        "It is open only.",
        "Its owner is nil.",
    ],
)
def test_a_statement_that_says_something_is_not_so_or_missing_is_refused(text: str) -> None:
    assert_only(check(stmt(text, STATUS1), reads=[R2]), "none_unsupported")


@pytest.mark.parametrize(
    "text",
    [
        "It is due no later than Mon 2027-01-11.",
        "It is due no sooner than Mon 2027-01-11.",
    ],
)
def test_a_bound_said_with_no_is_refused_too(text: str) -> None:
    fact = cell("r2", 1, "due", "Mon 2027-01-11")
    result = check(stmt(text, fact), reads=[R2])
    assert result.ok is False
    assert "none_unsupported" in codes(result)


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ('It is "Not started".', "Not started"),
        ('Its note says "Missing a button."', "Missing a button."),
        ('Its note reads: "Doesn\'t load on mobile".', "Doesn't load on mobile"),
        ("It is marked “Only on Fridays”.", "Only on Fridays"),
        (
            'Its note says "Call [number left out] before the review".',
            "Call [number left out] before the review",
        ),
    ],
)
def test_a_negation_inside_a_quoted_cited_value_is_part_of_that_value(
    text: str, value: str
) -> None:
    read = rows_read("r2", [row(1, note=value)])
    assert_ok(check(stmt(text, cell("r2", 1, "note", value)), reads=[read]))


def test_a_negation_in_a_cited_column_name_is_read() -> None:
    # Review of #707: any column can be cited to borrow its words, so none is exempt.
    read = rows_read("r2", [row(1, title="Fix login", isNotBilled=True, missing_parts="a button")])
    title = cell("r2", 1, "title", "Fix login")
    for text, fact in (
        ("Its missing parts are a button.", cell("r2", 1, "missing_parts", "a button")),
        ('Findings from "Fix login" is not billed.', cell("r2", 1, "isNotBilled", True)),
    ):
        assert_only(check(stmt(text, title, fact), reads=[read]), "none_unsupported")


@pytest.mark.parametrize(
    ("text", "value"),
    [
        # A value that is only a negation word hides no claim.
        ("Its status is missing.", "Missing"),
        ("Its status is Missing, and its owner is missing.", "Missing"),
        ("It is not.", "Not"),
        # Outside the value's own words, the word is read.
        ("It is not started and not assigned.", "Not started"),
        ("It is Not started; its owner is unknown.", "Not started"),
        # A negation in an uncited cell of the row is still read.
        ("It is not started.", "Started"),
        # Review of #707: a value's words unquoted are borrowed, not quoted.
        ("It is not started.", "Not started"),
        ("Its findings: not recorded.", "Not recorded"),
        # A quote of the value, and the same words again outside it.
        ('It is "Not started", and not assigned.', "Not started"),
        # A value matches whole words only: "Not in" is not "not included".
        ("Its findings are not included in the data.", "Not in"),
        ('Its findings are "not included" in the data.', "Not in"),
    ],
)
def test_a_negation_outside_a_cited_value_with_another_word_is_read(text: str, value: str) -> None:
    read = rows_read("r2", [row(1, note=value)])
    result = check(stmt(text, cell("r2", 1, "note", value)), reads=[read])
    assert result.ok is False
    assert "none_unsupported" in codes(result)


def test_a_made_up_cell_hides_no_negation() -> None:
    # A cited cell the read does not bear out names nothing.
    fact = cell("r2", 1, "note", "Not started")
    result = check(stmt("It is not started.", fact), reads=[R2])
    assert result.ok is False
    assert "none_unsupported" in codes(result)


def test_the_old_none_words_are_read_even_inside_a_cited_value() -> None:
    # "no" was read inside values before #707, and still is.
    read = rows_read("r2", [row(1, note="No show")])
    result = check(stmt("It was a No show.", cell("r2", 1, "note", "No show")), reads=[read])
    assert_only(result, "none_unsupported")


def test_a_count_statement_of_0_still_says_there_is_none() -> None:
    read = rows_read("r2", [], args=_count_args(NOT_CLOSED), total=0)
    result = check(
        cstmt(),
        stmt('"Fix login" is open.', cell("r3", 1, "title", "Fix login")),
        reads=[read, rows_read("r3")],
    )
    assert_ok(result)
    assert _written(result) == ['No reviews lack status "closed".', '"Fix login" is open.']


def test_the_refusal_points_at_the_count_statement_and_holds_no_data() -> None:
    read = rows_read("r2", [row(1, note="Secret plan")])
    result = check(
        stmt("Its Secret plan is not done.", cell("r2", 1, "note", "Secret plan")), reads=[read]
    )
    message = result.reasons[0].message
    assert result.reasons[0].code == "none_unsupported"
    assert "count statement" in message
    assert "not so" in message and "missing" in message
    # #709: the next try may send only counts, so the way out is not to answer.
    assert "the next try may send only count or order statements" in message
    assert "don't submit an answer" in message
    assert "say only what the cited cells hold" not in message
    assert "Secret" not in message and "note" not in message


@pytest.mark.parametrize(
    "text",
    [
        '"Fix login", with score 9, does not have the highest score.',
        '"Fix login", with score 9, doesn\u2019t have the highest score.',
    ],
)
def test_a_negated_order_word_is_refused_not_just_partial(text: str) -> None:
    # #706 kept these partial; #707 refuses them, and #713 their order word.
    result = check(stmt(text, TOP_TITLE, TOP_SCORE), reads=[_top()])
    assert codes(result) == ["none_unsupported", "order_in_text"]


def test_advice_phrased_with_a_negation_is_refused() -> None:
    # The first claim lists let this pass; #707 reads its "not".
    facts = (cell("r2", 1, "title", "Fix login"), cell("r2", 1, "status", "open"))
    text = "An open status does not mean Fix login is late."
    result = check(stmt(text, *facts, project="project-a"), reads=[R2])
    assert_only(result, "none_unsupported")


def test_a_column_named_only_by_separators_names_nothing() -> None:
    # "_" spaced out is no text: it is written nowhere, and hides no negation.
    read = rows_read("r2", [row(1, title="Fix login", **{"_": "Not started"})])
    facts = (cell("r2", 1, "title", "Fix login"), cell("r2", 1, "_", "Not started"))
    assert_ok(check(stmt('"Fix login" is "Not started".', *facts), reads=[read]))
    result = check(stmt('"Fix login" is Not started, not closed.', *facts), reads=[read])
    assert_only(result, "none_unsupported")


@pytest.mark.parametrize(
    "text",
    [
        # Review of #707: every apostrophe, none, and spaces in the contraction.
        "Findings from your Boiler service aren\u2018t recorded.",
        "There isn\u2018t a finding from your Boiler service.",
        "The data doesnt record any findings from your Boiler service.",
        "The data does n't record findings from your Boiler service.",
        "The data doesn\u2019\u2019t record findings from your Boiler service.",
        "The data doesn\u2019 t record findings from your Boiler service.",
        "The data doesn' t record findings from your Boiler service.",
        "The data dont record findings.",
        "The data isnt complete.",
        "The data cant show findings.",
        "There is nothin' recorded.",
        # Words for "only".
        "The data just shows the appointment itself.",
        "The data merely shows the appointment.",
        "The data simply shows the appointment.",
        "The data solely shows the appointment.",
        "The data exclusively shows the appointment.",
        "The data is limited to the appointment.",
        "The data shows the appointment, and that's it.",
        "The data shows the appointment, and that is all.",
        # "un" words.
        "Your Boiler service is unassigned.",
        "Your Boiler service is unscheduled.",
        "Your Boiler service findings are unreported.",
        "Your Boiler service findings are unspecified.",
        "Your Boiler service findings are undocumented.",
        "Your Boiler service is unpaid.",
        "Your Boiler service findings are unset.",
        "Your Boiler service findings are unread.",
        # Words that leave something out.
        "Every finding except the appointment is gone.",
        "The data, excluding findings, shows the appointment.",
        "Apart from the appointment, the data shows little.",
        "The data shows the appointment other than findings.",
        "The data shows the appointment instead of findings.",
        "Findings are outside the data.",
        "The data omits findings.",
        "The data left out findings.",
        "The data leaves out findings.",
        "The data skips findings.",
        "The data fails to show findings.",
        "The data failed to show findings.",
        "The data is silent on findings.",
        "Findings are pending.",
        "Findings are outstanding.",
        "Findings are still to come.",
        "The data is devoid of findings.",
        "Findings are nonexistent.",
        "Findings are null.",
        "The data hardly shows findings.",
        "Your Boiler service is fault-free.",
    ],
)
def test_more_ways_to_say_something_is_missing_are_refused(text: str) -> None:
    result = check(stmt(text, *VISIT), reads=[VISIT_READ])
    assert result.ok is False
    assert "none_unsupported" in codes(result)


def test_the_round_1_answer_reworded_with_just_is_refused() -> None:
    text = (
        "The data just shows the appointment itself: a Boiler service on Tue 2027-01-05 at "
        "11:00 with Ann Vale at Elm Works, and findings would sit in a separate record."
    )
    assert_only(check(stmt(text, *VISIT), reads=[VISIT_READ]), "none_unsupported")


@pytest.mark.parametrize(
    "text",
    [
        "Your Boiler service is at Elm Works, under Ann Vale.",
        "Your Boiler service is with Ann Vale, a united team.",
        "Your Boiler service is on Tue 2027-01-05.",
    ],
)
def test_words_near_the_new_ones_still_pass(text: str) -> None:
    facts = VISIT if "2027" in text else (VISIT[0], VISIT[2], VISIT[3])
    assert_ok(check(stmt(text, *facts), reads=[VISIT_READ]))


def test_left_out_is_read_unless_a_cited_value_holds_the_marker() -> None:
    # The left-out rule asks for "left out" beside a marked value; anywhere
    # else, and any other word for it, is a claim of none (#707).
    marked = cell("r2", 1, "note", "Call [number left out] first")
    assert_ok(check(stmt("The number was left out.", marked), reads=[LEFT_OUT]))
    assert_ok(check(stmt("Its phone number has been left out.", marked), reads=[LEFT_OUT]))
    # Only the number's own: another "left out" beside it is still read.
    assert_only(
        check(
            stmt("The number was left out, and the findings were left out too.", marked),
            reads=[LEFT_OUT],
        ),
        "none_unsupported",
    )
    assert_only(
        check(stmt("The findings were left out.", marked), reads=[LEFT_OUT]), "none_unsupported"
    )
    assert_only(
        check(stmt("The number was left out and cannot be shown.", marked), reads=[LEFT_OUT]),
        "none_unsupported",
    )
    assert_only(
        check(stmt("Its findings were left out.", *VISIT), reads=[VISIT_READ]), "none_unsupported"
    )


def test_a_failure_is_no_claim_of_none() -> None:
    assert_ok(check(stmt("It fails on mobile.", cell("r2", 1, "title", "Fix login")), reads=[R2]))


# --- #709: a try may be shut to text statements ------------------------------------------


def test_a_try_shut_to_text_refuses_every_text_statement() -> None:
    zero = rows_read("r2", [], args=_count_args(NOT_CLOSED), total=0)
    text = stmt('"Fix login" is open.', cell("r3", 1, "title", "Fix login"))
    result = check_answer(
        {"statements": [cstmt(), text]},
        [zero, rows_read("r3")],
        PROJECTS,
        "station-a",
        text_statements=False,
    )
    assert codes(result) == ["text_after_none"]
    assert result.reasons[0].statement == 2
    assert result.passed == (1,)
    # Count statements alone still pass, and by default text is checked as ever.
    assert check_answer(
        {"statements": [cstmt()]}, [zero], PROJECTS, "station-a", text_statements=False
    ).ok
    assert check_answer({"statements": [text]}, [rows_read("r3")], PROJECTS, "station-a").ok


def test_a_try_shut_to_text_refuses_a_malformed_text_statement_too() -> None:
    result = check_answer(
        {"statements": [{"text": "", "facts": []}]}, [], PROJECTS, None, text_statements=False
    )
    assert codes(result) == ["text_after_none"]


def test_the_text_after_none_reason_holds_no_data_and_says_to_stop() -> None:
    message = Reason("text_after_none", 2, None).message
    assert message == (
        "Statement 2 is a text statement, but the last try said that something is not so "
        "or is missing, or said something of all the rows or of rows it did not cite, so "
        "this try may send only count or order statements. If none answers the question, "
        "don't submit an answer."
    )


def test_a_claim_of_none_is_flagged_before_the_reasons_are_capped() -> None:
    # Review of #709: 16 mismatched facts fill the capped list first.
    facts = [cell("r2", 1, "status", f"x{i}") for i in range(16)]
    result = check(stmt("It isn't closed.", *facts), reads=[R2])
    assert len(result.reasons) == ac.MAX_REASONS
    assert "none_unsupported" not in codes(result)
    assert result.none_claimed is True
    assert check(stmt("It is open.", STATUS1), reads=[R2]).none_claimed is False
    assert check(stmt("It is closed.", STATUS1), reads=[R2]).none_claimed is False


@pytest.mark.parametrize(
    ("text", "claimed"),
    [
        ("It isn't closed \u2713", True),
        ("No review is closed \u2713", True),
        ("Every review is open \u2713", True),
        ("The rest are open \u2713", True),
        ("Only it is open \u2713", True),
        ("It is open \u2713", False),
    ],
)
def test_a_misshapen_statement_is_read_for_a_claim_of_none(text: str, claimed: bool) -> None:
    result = check(stmt(text, STATUS1), reads=[R2])
    assert codes(result) == ["shape"]
    assert result.none_claimed is claimed


# --- order statements (#711) -------------------------------------------------------------
# Code writes the highest, lowest, latest or earliest from a sorted read's
# first row, as it writes counts (#694); v2 §7 (b) sets when it is exact.

DAYS_NOUN = {"one": "day", "many": "days"}
DAY_ROWS = (
    row(1, day="Tue 2026-12-22", kwh=31.7),
    row(2, day="Mon 2026-12-21", kwh=25.3),
)


def ostmt(read: str = "r2", name: Any = _UNSET, project: str | None = None) -> dict[str, Any]:
    order: dict[str, Any] = {"read": read}
    if name is not _UNSET:
        order["name"] = name
    return {"order": order, "project": project}


def _ordered_read(
    *keys: str,
    rows: Any = DAY_ROWS,
    row_is: Any = DAYS_NOUN,
    total: Any = 300,
    complete: bool = False,
    **args: Any,
) -> RecordedRead:
    return rows_read(
        "r2",
        rows,
        args={"station": "station-a", "id": "table-a", "sort": list(keys), **args},
        row_is=row_is,
        total=total,
        complete=complete,
    )


def test_an_order_statement_is_written_from_the_first_row() -> None:
    read = _ordered_read("-kwh")
    result = check(ostmt(name="day"), reads=[read])
    assert _written(result) == ["Tue 2026-12-22 has the highest kwh, 31.7."]
    statement = result.statements[0]
    assert statement.exact_reads == frozenset({"r2"})
    assert [(f.kind, f.row, f.column, f.value) for f in statement.facts] == [
        ("cell", ref(1), "kwh", 31.7),
        ("cell", ref(1), "day", "Tue 2026-12-22"),
    ]
    # §7 (b): the first row of a sorted read, with a second that differs.
    assert _partial(result, read) == [False]


@pytest.mark.parametrize(
    ("keys", "rows", "name", "text"),
    [
        (("kwh",), (DAY_ROWS[1], DAY_ROWS[0]), "day", "Mon 2026-12-21 has the lowest kwh, 25.3."),
        (
            ("-due",),
            (
                row(1, title="Update docs", due="Tue 2027-01-12"),
                row(2, title="Fix login", due="Mon 2027-01-11"),
            ),
            "title",
            '"Update docs" has the latest due, Tue 2027-01-12.',
        ),
        (
            ("when",),
            (
                row(1, title="Check-up", when="Mon 2027-01-04T09:15:00-05:00"),
                row(2, title="Eye test", when="Tue 2027-01-05T15:30:00-05:00"),
            ),
            "title",
            '"Check-up" has the earliest when, Mon 2027-01-04T09:15:00-05:00.',
        ),
        (("-kwh",), DAY_ROWS, None, "The highest kwh is 31.7."),
        (("-kwh", "day"), DAY_ROWS, "day", "Tue 2026-12-22 has the highest kwh, 31.7."),
        (
            ("-temp_f",),
            (row(1, room="Back room", temp_f=-5), row(2, room="Hall", temp_f=-6.5)),
            "room",
            '"Back room" has the highest temp f, -5.',
        ),
        (
            ("-kwh",),
            (row(1, day="Tue 2026-12-22", kwh=61.0), DAY_ROWS[1]),
            "day",
            "Tue 2026-12-22 has the highest kwh, 61.0.",
        ),
    ],
)
def test_order_words_follow_the_value_and_the_direction(
    keys: tuple[str, ...], rows: Any, name: Any, text: str
) -> None:
    statement = ostmt() if name is None else ostmt(name=name)
    assert _written(check(statement, reads=[_ordered_read(*keys, rows=rows)])) == [text]


def test_an_order_statement_says_the_reads_filters_first() -> None:
    rows = (
        row(1, title="Fix login", status="open", score=6.5),
        row(2, title="Update docs", status="open", score=3),
    )
    read = _ordered_read("-score", rows=rows, row_is=None, where=[OPEN])
    result = check(ostmt(name="title"), reads=[read])
    assert _written(result) == [
        'Of the reviews that have status "open", "Fix login" has the highest score, 6.5.'
    ]
    # §7 (b) needs no where: the filter says nothing of the rows it left out.
    assert result.statements[0].exact_reads == frozenset()
    assert _partial(result, read) == [True]


def test_a_tie_with_the_second_row_is_said_and_is_not_exact() -> None:
    rows = (DAY_ROWS[0], row(2, day="Mon 2026-12-21", kwh=31.7))
    read = _ordered_read("-kwh", rows=rows)
    result = check(ostmt(name="day"), reads=[read])
    assert _written(result) == [
        "Tue 2026-12-22 has the highest kwh, 31.7, as does at least one other day."
    ]
    assert result.statements[0].exact_reads == frozenset()
    assert _partial(result, read) == [True]


@pytest.mark.parametrize(
    ("rows", "total", "exact"),
    [
        ((DAY_ROWS[0],), 1, True),  # the only matching row
        ((DAY_ROWS[0],), 300, False),  # no second row given: a tie can't be ruled out
        (DAY_ROWS, 300, True),
    ],
)
def test_an_order_statement_is_exact_only_as_v2_7b_says(rows: Any, total: int, exact: bool) -> None:
    read = _ordered_read("-kwh", rows=rows, total=total)
    result = check(ostmt(name="day"), reads=[read])
    assert result.statements[0].exact_reads == (frozenset({"r2"}) if exact else frozenset())
    assert _partial(result, read) == [not exact]


def test_dates_on_the_same_day_are_a_tie_for_exactness() -> None:
    rows = (
        row(1, title="Fix login", due="Mon 2027-01-11"),
        row(2, title="Update docs", due="Mon 2027-01-11T10:00:00-05:00"),
    )
    result = check(ostmt(name="title"), reads=[_ordered_read("due", rows=rows)])
    # The strings differ, so no tie is said; the day is the same, so not exact.
    assert _written(result) == ['"Fix login" has the earliest due, Mon 2027-01-11.']
    assert result.statements[0].exact_reads == frozenset()


@pytest.mark.parametrize(
    ("read", "statement"),
    [
        (rows_read("r2", DAY_ROWS, row_is=DAYS_NOUN), ostmt(name="day")),  # not sorted
        (_ordered_read("-kwh", text="cold"), ostmt(name="day")),
        (_ordered_read("-kwh", count_by="day"), ostmt(name="day")),
        (_ordered_read("-kwh", rows=[]), ostmt(name="day")),
        (_ordered_read("-kwh", rows=[row(1, day="A", kwh=None)]), ostmt(name="day")),
        (_ordered_read("-kwh", rows=[row(1, day="A", kwh=True)]), ostmt(name="day")),
        (_ordered_read("-kwh", rows=[row(1, day="A", kwh="high")]), ostmt(name="day")),
        (_ordered_read("-kwh", rows=[row(1, day="A", kwh=[3, 4])]), ostmt(name="day")),
        (
            _ordered_read("-kwh", rows=[row(1, day="A", kwh="Tue 2027-01-04 (a Monday)")]),
            ostmt(name="day"),
        ),
        (_ordered_read("-kwh"), ostmt(name="owner")),  # no such column
        (_ordered_read("-kwh", rows=[row(1, day=True, kwh=3)]), ostmt(name="day")),
        (_ordered_read("-kwh", rows=[row(1, day=None, kwh=3)]), ostmt(name="day")),
        (_ordered_read("-kwh", rows=[row(1, day='A "b" c', kwh=3)]), ostmt(name="day")),
        (_ordered_read("-kwh", rows=[row(1, day="x" * 200, kwh=3)]), ostmt(name="day")),
        (_ordered_read("-data.kwh", rows=[row(1, day="A", data={"kwh": 3})]), ostmt(name="day")),
        (_ordered_read("-kwh", row_is={"one": "no", "many": "nos"}), ostmt(name="day")),
        (_ordered_read("-kwh", where=[{"field": "day", "op": "~", "value": 1}]), ostmt(name="day")),
        (_ordered_read("-kwh", where="odd"), ostmt(name="day")),
        (_ordered_read(7), ostmt(name="day")),
        (_ordered_read("-"), ostmt(name="day")),
        (map_read("r2"), ostmt()),
    ],
)
def test_an_order_it_cant_say_is_unwritable(read: RecordedRead, statement: dict[str, Any]) -> None:
    assert_only(check(statement, reads=[read]), "order_unwritable")


@pytest.mark.parametrize(
    "extra",
    [{"not_ordered": 3}, {"not_compared": 2}, {"empty_columns": ["kwh"]}],
)
def test_an_order_the_read_cant_vouch_for_is_unsure(extra: dict[str, Any]) -> None:
    read = _ordered_read("-kwh")
    read.result.update(extra)
    assert_only(check(ostmt(name="day"), reads=[read]), "order_unsure")


@pytest.mark.parametrize(
    "statement",
    [
        {"order": {"read": "r2", "name": 3}, "project": None},
        {"order": {"read": "r2", "extra": 1}, "project": None},
        {"order": {"name": "day"}, "project": None},
        {"order": "r2", "project": None},
        {"order": {"read": "r2"}, "project": 7},
        {"order": {"read": "r2"}, "text": "Tue is the highest.", "project": None},
        {"order": {"read": "r2"}, "facts": [{"read": "r2"}], "project": None},
        {"order": {"read": "r2"}, "count": {"read": "r2"}, "project": None},
    ],
)
def test_an_order_statement_of_the_wrong_shape_is_refused(statement: dict[str, Any]) -> None:
    assert_only(check(statement, reads=[_ordered_read("-kwh")]), "shape")


def test_an_order_statement_may_leave_text_and_facts_empty() -> None:
    statement = {"order": {"read": "r2", "name": "day"}, "text": None, "facts": [], "project": None}
    assert _written(check(statement, reads=[_ordered_read("-kwh")])) == [
        "Tue 2026-12-22 has the highest kwh, 31.7."
    ]


def test_an_order_statement_on_a_read_never_made_or_failed_is_refused() -> None:
    assert_only(check(ostmt(read="r9"), reads=[_ordered_read("-kwh")]), "unknown_read")
    failed = RecordedRead("r2", "rows", {"sort": ["-kwh"]}, None)
    assert_only(check(ostmt(), reads=[failed]), "read_failed")


def test_an_order_statement_keeps_the_project_rules() -> None:
    result = check(ostmt(name="day", project="project-z"), reads=[_ordered_read("-kwh")])
    assert result.ok is False and "unknown_project" in codes(result)
    result = check(ostmt(name="day", project="project-a"), reads=[_ordered_read("-kwh")])
    assert result.statements[0].project == "project-a"


def test_an_order_sentence_too_long_to_say_is_unwritable() -> None:
    long_noun = {"one": "reading", "many": "readings"}
    where = [{"field": f"c{i}", "op": "=", "value": "v" * 40} for i in range(10)]
    rows = [row(1, day="A", kwh=3, **{f"c{i}": "v" * 40 for i in range(10)})]
    read = _ordered_read("-kwh", rows=rows, row_is=long_noun, where=where)
    assert_only(check(ostmt(name="day"), reads=[read]), "order_unwritable")


def test_an_order_statement_passes_beside_text_and_counts() -> None:
    read = _ordered_read("-kwh")
    result = check(
        ostmt(name="day"),
        stmt("It used 31.7 kWh.", cell("r2", 1, "kwh", 31.7)),
        reads=[read],
    )
    assert _written(result) == ["Tue 2026-12-22 has the highest kwh, 31.7.", "It used 31.7 kWh."]


def test_the_order_reasons_hold_no_data() -> None:
    for code in ("order_unwritable", "order_unsure"):
        message = Reason(code, 1, None).message
        assert message.startswith("Statement 1 ")
        assert "kwh" not in message and "31.7" not in message


@pytest.mark.parametrize(
    ("keys", "rows"),
    [
        (("-kwh",), (DAY_ROWS[1], DAY_ROWS[0])),  # 31.7 given after 25.3
        (("kwh",), DAY_ROWS),
        (
            ("-due",),
            (
                row(1, title="Fix login", due="Mon 2027-01-11"),
                row(2, title="Update docs", due="Tue 2027-01-12"),
            ),
        ),
    ],
)
def test_rows_given_out_of_order_make_an_order_unsure(keys: tuple[str, ...], rows: Any) -> None:
    # The partner sorts (§4.2), but Channel never says a first row is the
    # highest while a later given row is higher.
    assert_only(check(ostmt(), reads=[_ordered_read(*keys, rows=rows)]), "order_unsure")


def test_a_later_row_of_another_kind_or_the_same_day_does_not_count_against_the_order() -> None:
    rows = (
        row(1, title="Fix login", due="Tue 2027-01-12"),
        row(2, title="Update docs", due="Tue 2027-01-12T10:00:00-05:00"),
        row(3, title="Sort code", due=None),
    )
    result = check(ostmt(name="title"), reads=[_ordered_read("-due", rows=rows)])
    assert _written(result) == ['"Fix login" has the latest due, Tue 2027-01-12.']


def test_a_second_row_with_nothing_there_leaves_the_first_exact() -> None:
    # A row with nothing in the sort column is no rival: the first row's
    # value is the only one given, so it is the highest (§7 (b)).
    read = _ordered_read("-kwh", rows=(DAY_ROWS[0], row(2, day="Mon 2026-12-21", kwh=None)))
    result = check(ostmt(name="day"), reads=[read])
    assert _written(result) == ["Tue 2026-12-22 has the highest kwh, 31.7."]
    assert result.statements[0].exact_reads == frozenset({"r2"})


# Review of #711: every given row of another kind, a real clock, a weekday
# that fits, finite numbers, and a name that names.


@pytest.mark.parametrize(
    ("keys", "second"),
    [
        (("-due",), "Tue 2027-01-04 (a Monday)"),  # §4.2's marker for a wrong weekday
        (("-due",), "Wed 2027-01-05 (a Tuesday)"),
        (("-due",), 31.7),
        (("-kwh",), "99"),
        (("-kwh",), "1"),
        (("-kwh",), True),
        (("-kwh",), [3]),
    ],
)
def test_a_later_row_of_another_kind_makes_an_order_unsure(
    keys: tuple[str, ...], second: Any
) -> None:
    column = keys[0].lstrip("-")
    first_value = "Mon 2027-01-04" if column == "due" else 1
    rows = (
        row(1, title="Fix login", **{column: first_value}),
        row(2, title="Update docs", **{column: second}),
    )
    assert_only(check(ostmt(name="title"), reads=[_ordered_read(*keys, rows=rows)]), "order_unsure")


@pytest.mark.parametrize(
    ("keys", "values"),
    [
        (("-when",), ("Mon 2027-01-04T09:00:00-05:00", "Mon 2027-01-04T17:00:00-05:00")),
        (("-when",), ("Tue 2027-01-05T01:00:00+09:00", "Mon 2027-01-04T20:00:00-05:00")),
        (("when",), ("Mon 2027-01-04T20:00:00-05:00", "Tue 2027-01-05T01:00:00+09:00")),
    ],
)
def test_times_are_ordered_by_the_instant(keys: tuple[str, ...], values: tuple[str, str]) -> None:
    rows = tuple(
        row(n, title=t, when=v) for n, (t, v) in enumerate(zip(("A", "B"), values, strict=True), 1)
    )
    assert_only(check(ostmt(name="title"), reads=[_ordered_read(*keys, rows=rows)]), "order_unsure")


def test_a_later_instant_on_the_first_row_passes_with_its_offset() -> None:
    rows = (
        row(1, title="A", when="Tue 2027-01-05T01:00:00+09:00"),
        row(2, title="B", when="Mon 2027-01-04T10:00:00-05:00"),
    )
    result = check(ostmt(name="title"), reads=[_ordered_read("-when", rows=rows)])
    assert _written(result) == ['"A" has the latest when, Tue 2027-01-05T01:00:00+09:00.']


@pytest.mark.parametrize(
    "value",
    [
        "Fri 2026-12-22",  # 2026-12-22 is a Tuesday
        "Mon 2027-01-04T99:99:99+99:99",
        "Mon 2027-01-04T09:30:00+25:00",
        "2027-02-30",
        float("inf"),
        float("-inf"),
        float("nan"),
    ],
)
def test_a_value_that_is_no_real_date_or_number_is_unwritable(value: Any) -> None:
    rows = (row(1, day="Tue 2026-12-22", kwh=value),)
    assert_only(
        check(ostmt(name="day"), reads=[_ordered_read("-kwh", rows=rows, total=1)]),
        "order_unwritable",
    )


@pytest.mark.parametrize("name", ["Fri 2026-12-22", 12.5, 7])
def test_a_name_that_is_a_wrong_date_or_a_number_is_unwritable(name: Any) -> None:
    rows = (row(1, day=name, kwh=31.7),)
    assert_only(
        check(ostmt(name="day"), reads=[_ordered_read("-kwh", rows=rows, total=1)]),
        "order_unwritable",
    )


def test_a_name_that_is_the_sort_column_is_left_out() -> None:
    assert _written(check(ostmt(name="kwh"), reads=[_ordered_read("-kwh")])) == [
        "The highest kwh is 31.7."
    ]


@pytest.mark.parametrize(
    ("value", "said"),
    [(1e16, "10000000000000000"), (1e-07, "0.0000001"), (-0.0, "0"), (61.0, "61.0"), (25, "25")],
)
def test_numbers_are_written_without_exponents(value: float, said: str) -> None:
    rows = (row(1, day="Tue 2026-12-22", kwh=value),)
    result = check(ostmt(name="day"), reads=[_ordered_read("-kwh", rows=rows, total=1)])
    assert _written(result) == [f"Tue 2026-12-22 has the highest kwh, {said}."]


def test_a_row_given_twice_is_no_tie_and_no_rival() -> None:
    rows = (DAY_ROWS[0], DAY_ROWS[0])
    result = check(ostmt(name="day"), reads=[_ordered_read("-kwh", rows=rows)])
    assert _written(result) == ["Tue 2026-12-22 has the highest kwh, 31.7."]
    # With no other row given, a tie can't be ruled out.
    assert result.statements[0].exact_reads == frozenset()


# --- order words only through an order statement (#713) ------------------------------------
# Since #711 code writes the highest, lowest, latest or earliest; an order or
# bound word in text is refused, whatever the text cites.


@pytest.mark.parametrize(
    ("text", "facts", "read"),
    [
        ("Fix login has the highest score, 9.", (TOP_TITLE, TOP_SCORE), "top"),
        ("Scores peaked at 9.", (TOP_SCORE,), "top"),
        ("Fix login scored the most, 9.", (TOP_TITLE, TOP_SCORE), "top"),
        ("Fix login is the best-rated review, at 9.", (TOP_TITLE, TOP_SCORE), "top"),
        ("Scores go up to 9.", (TOP_SCORE,), "top"),
        ("Mon 2027-01-04 used the most power, 31.7 kWh.", MOST_POWER["facts"], "power"),
        (
            "The next review is due Mon 2027-01-11.",
            (cell("r2", 1, "due", "Mon 2027-01-11"),),
            "due",
        ),
        ("The latest is due Mon 2027-01-11.", (cell("r2", 1, "due", "Mon 2027-01-11"),), "-due"),
    ],
)
def test_an_order_word_in_text_is_refused_even_on_a_sorted_first_row(
    text: str, facts: Any, read: str
) -> None:
    reads = {
        "top": _top(),
        "power": _top(("-kwh",), rows=POWER, row_is=DAYS),
        "due": _top(("due",)),
        "-due": _top(("-due",)),
    }
    result = check(stmt(text, *facts), reads=[reads[read]])
    assert result.ok is False
    assert "order_in_text" in codes(result)
    assert "superlative_unsupported" not in codes(result)


def test_an_order_word_in_text_with_no_sorted_read_is_refused_the_same_way() -> None:
    assert_only(check(stmt("It is the highest.", STATUS1), reads=[R2]), "order_in_text")


@pytest.mark.parametrize(
    "text",
    ["It is due next week.", "It was checked last month.", "It is at least 6.5."],
)
def test_a_relative_time_or_at_least_is_no_order_word(text: str) -> None:
    result = check(stmt(text, STATUS1), reads=[R2])
    assert "order_in_text" not in codes(result)


def test_a_range_keeps_its_own_rule() -> None:
    facts = (cell("r2", 1, "score", 6.5), cell("r2", 2, "score", 3))
    result = check(stmt("Scores range between 3 and 6.5.", *facts), reads=[R2])
    assert "superlative_unsupported" in codes(result)
    assert "order_in_text" not in codes(result)


def test_the_order_in_text_reason_points_at_the_order_statement_and_holds_no_data() -> None:
    message = Reason("order_in_text", 2, None).message
    assert message.startswith("Statement 2 ")
    assert '{"order": {"read": "rN", "name": "<column>"}}' in message
    assert "9" not in message and "score" not in message


def test_the_order_statement_is_the_way_to_say_it() -> None:
    result = check(
        ostmt(name="title"), stmt("It is open.", cell("r2", 1, "status", "open")), reads=[_top()]
    )
    assert _written(result) == ['"Fix login" has the highest score, 9.', "It is open."]


def test_a_next_appointment_is_an_order_statement_and_its_times_a_text_statement() -> None:
    # The partner's appointments keep the day and the start apart; "next" is a
    # filtered order statement, and the time a text line beside it (#713).
    appts = {"one": "appointment", "many": "appointments"}
    rows = [
        {
            **row(3, title="Dentist check-up", date="Mon 2027-01-04", start="09:15"),
            "with": "Dr. Sample",
        },
        {
            **row(9, title="Dentist check-up", date="Mon 2027-02-15", start="10:00"),
            "with": "Dr. Sample",
        },
    ]
    where = [
        {"field": "title", "op": "contains", "value": "Dentist"},
        {"field": "date", "op": ">=", "value": "2027-01-02"},
    ]

    def read(**extra: Any) -> RecordedRead:
        args = {"station": "station-a", "id": "table-a", "where": where, "sort": ["date", "start"]}
        return rows_read("r2", rows, args={**args, **extra.pop("args", {})}, row_is=appts, **extra)

    text = stmt(
        "It starts at 09:15 with Dr. Sample.",
        cell("r2", 3, "start", "09:15"),
        cell("r2", 3, "with", "Dr. Sample"),
    )
    complete = read(total=2)
    result = check(ostmt(name="title"), text, reads=[complete])
    assert _written(result) == [
        'Of the appointments that have title containing "Dentist" and have date on or after '
        '"2027-01-02", "Dentist check-up" has the earliest date, Mon 2027-01-04.',
        "It starts at 09:15 with Dr. Sample.",
    ]
    # Every matching row given: not partial, though the where keeps it from exact.
    assert result.statements[0].exact_reads == frozenset()
    assert _partial(result, complete) == [False, False]
    limited = read(total=2, complete=False, args={"limit": 1})
    assert _partial(check(ostmt(name="title"), text, reads=[limited]), limited) == [True, True]


# --- follow-ups from the scored set on 8e41508 (#716) ----------------------------------------


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("The record goes back to Sun 2026-03-08.", "order_in_text"),
        ("The days date back to Sun 2026-03-08.", "order_in_text"),
        ("It dates back to Sun 2026-03-08.", "order_in_text"),
        ("The days run from Sun 2026-03-08 through Fri 2027-01-01.", "superlative_unsupported"),
        ("The data stretches from Sun 2026-03-08 to Fri 2027-01-01.", "superlative_unsupported"),
        ("You have run out of paper.", "none_unsupported"),
        ("It ran out last week.", "none_unsupported"),
        ("It is running out.", "none_unsupported"),
    ],
)
def test_the_scored_sets_uncovered_words_are_read(text: str, code: str) -> None:
    days = rows_read(
        "r2", [row(1, day="Sun 2026-03-08", kwh=15.2), row(2, day="Fri 2027-01-01", kwh=22.3)]
    )
    facts = (cell("r2", 1, "day", "Sun 2026-03-08"), cell("r2", 2, "day", "Fri 2027-01-01"))
    cited = facts if "2027" in text else facts[:1] if "2026" in text else ()
    result = check(stmt(text, *(cited or (cell("r2", 1, "kwh", 15.2),))), reads=[days])
    assert result.ok is False
    assert code in codes(result)


def test_a_filter_said_twice_is_said_once() -> None:
    on_way = {"field": "status", "op": "=", "value": "on its way"}
    read = rows_read("r2", [], args=_count_args(on_way, on_way), total=3)
    assert _written(check(cstmt(), reads=[read])) == ['3 reviews have status "on its way".']


def test_a_filter_on_an_empty_cell_is_said_last() -> None:
    empty = {"field": "delivered", "op": "=", "value": None}
    before = {"field": "eta", "op": "<", "value": "2027-01-02"}
    read = rows_read("r2", [], args=_count_args(empty, before), total=0)
    assert _written(check(cstmt(), reads=[read])) == [
        'No reviews have eta before "2027-01-02" and have nothing in delivered.'
    ]
    something = {"field": "delivered", "op": "!=", "value": None}
    read = rows_read("r2", [], args=_count_args(something, before), total=2)
    assert _written(check(cstmt(), reads=[read])) == [
        '2 reviews have eta before "2027-01-02" and have something in delivered.'
    ]


def test_run_out_passes_only_beside_a_cited_zero() -> None:
    # #716: "has run out" is backed by a cited 0; without one it is a claim of none.
    stock = rows_read(
        "r2", [row(1, item="Printer paper", on_hand=0), row(2, item="Tape", on_hand=3)]
    )
    paper = cell("r2", 1, "item", "Printer paper")
    assert_ok(
        check(
            stmt(
                "You have run out of Printer paper, with 0 on hand.",
                paper,
                cell("r2", 1, "on_hand", 0),
            ),
            reads=[stock],
        )
    )
    result = check(stmt("You have run out of Printer paper.", paper), reads=[stock])
    assert_only(result, "none_unsupported")
    tape = (cell("r2", 2, "item", "Tape"), cell("r2", 2, "on_hand", 3))
    assert_only(
        check(stmt("Tape has run out, with 3 on hand.", *tape), reads=[stock]), "none_unsupported"
    )
    # A cited 0 lends nothing to any other negation word.
    result = check(
        stmt("Printer paper is not stocked, with 0 on hand.", paper, cell("r2", 1, "on_hand", 0)),
        reads=[stock],
    )
    assert_only(result, "none_unsupported")
