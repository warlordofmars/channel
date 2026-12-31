# Copyright (c) 2026 John Carter. All rights reserved.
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
) -> CheckResult:
    return check_answer({"statements": list(statements)}, list(reads), projects, hint)


def codes(result: CheckResult) -> list[str]:
    return [reason.code for reason in result.reasons]


def assert_ok(result: CheckResult) -> None:
    assert codes(result) == []
    assert result.ok is True
    assert result.statements != ()


def assert_only(result: CheckResult, code: str) -> None:
    assert codes(result) == [code]
    assert result.ok is False
    assert result.statements == ()


R1 = map_read()
R2 = rows_read()

# --- the API ---------------------------------------------------------------------


def test_ok_answer_returns_parsed_statements() -> None:
    result = check(
        stmt("Two reviews are open.", total("r2", 2), project="project-a"),
        stmt("The note is dated 2027-01-04.", clock("r1", "today", TODAY)),
        stmt("It is due Mon 2027-01-11.", cell("r2", 1, "due", "Mon 2027-01-11")),
        stmt("Two reviews are open.", count("r3", "open", 2)),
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
    assert result.statements == (
        Statement("Two reviews are open.", "project-a", (Fact("r2", "total", 2),)),
        Statement(
            "The note is dated 2027-01-04.", None, (Fact("r1", "clock", TODAY, field="today"),)
        ),
        Statement(
            "It is due Mon 2027-01-11.",
            None,
            (Fact("r2", "cell", "Mon 2027-01-11", row=ref(1), column="due"),),
        ),
        Statement("Two reviews are open.", None, (Fact("r3", "count", 2, key="open"),)),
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
                    "text": "The next one is due Mon 2027-01-11.",
                    "project": "project-a",
                    "facts": [cell("r3", 7, "due", "Mon 2027-01-11")],
                },
            ]
        },
        [R1, r2, r3],
        PROJECTS,
        "station-a",
    )
    assert_ok(result)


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
    assert len(sentences) == len(ac.REASON_CODES) == 26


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
    result = check(*[stmt("Two reviews are open.", total("r2", 2))] * 8, reads=[R2])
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
    assert result.reasons == (Reason("shape", 1, None),)


def test_text_of_exactly_400_characters_is_allowed() -> None:
    text = "Two reviews are open" + "." * 380
    assert len(text) == 400
    assert_ok(check(stmt(text, total("r2", 2)), reads=[R2]))


def test_sixteen_facts_is_the_most() -> None:
    assert_ok(check(stmt("Two reviews are open.", *[total("r2", 2)] * 16), reads=[R2]))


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
                "Two reviews are open, as of Mon 2027-01-11.",
                total("r2", 2),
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
    assert_ok(check(stmt("Two reviews are open - and < due *.", total("r2", 2)), reads=[R2]))


# --- reads -----------------------------------------------------------------------


def test_unknown_read_is_refused() -> None:
    result = check(stmt("Two reviews are open.", total("r9", 2)), reads=[R1, R2])
    assert codes(result)[0] == "unknown_read"
    assert result.reasons[0] == Reason("unknown_read", 1, 1)


def test_known_read_passes() -> None:
    assert_ok(check(stmt("Two reviews are open.", total("r2", 2)), reads=[R1, R2]))


def test_failed_read_is_refused() -> None:
    failed = RecordedRead("r3", "rows", {"station": "station-a", "id": "table-a"}, None)
    result = check(stmt("Two reviews are open.", total("r3", 2)), reads=[R1, R2, failed])
    assert result.reasons[0] == Reason("read_failed", 1, 1)


def test_first_read_with_an_id_wins() -> None:
    later = rows_read("r2", total=9)
    assert_ok(check(stmt("Two reviews are open.", total("r2", 2)), reads=[R2, later]))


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
    read = rows_read("r2", [row(1, title="Fix 3 bugs in 2 days, and one review")])
    result = check(
        stmt(
            "It is to fix 3 bugs in two days and one review.",
            cell("r2", 1, "title", "Fix 3 bugs in 2 days, and one review"),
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
    assert_ok(check(stmt("Two reviews score 5.", count("r2", 5, 2)), reads=[read]))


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
    assert codes(result) == ["unlisted_number"]
    result = check(
        stmt("Only one open review is late.", cell("r2", 1, "status", "open")), reads=[read]
    )
    assert codes(result) == ["unlisted_number"]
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
    assert_ok(result)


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
    assert_ok(check(stmt("Two reviews are for Gamma.", count("r2", "Gamma", 2)), reads=[read]))


def test_title_of_an_uncited_read_does_not_list_a_name() -> None:
    other = rows_read("r3", title="Gamma")
    result = check(stmt("Two reviews are in Gamma.", total("r2", 2)), reads=[R2, other])
    assert codes(result) == ["unlisted_name"]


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
    assert codes(result) == ["unlisted_quote"]


# --- counts are named for rows ---------------------------------------------------


def test_regression_review_count_called_problems() -> None:
    """Trial failure 1: a count of reviews presented as a count of problems."""
    read = rows_read("r2", total=3)
    result = check(stmt("3 problems were found.", total("r2", 3)), reads=[read])
    assert_only(result, "count_noun")
    assert result.reasons == (Reason("count_noun", 1, 1),)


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
    assert_ok(check(stmt("Two reviews are open.", count("r2", "open", 2)), reads=[COUNTED]))


def test_multi_word_row_noun() -> None:
    read = rows_read("r2", total=2, row_is={"one": "work item", "many": "work items"})
    assert_ok(check(stmt("Two open work items are left.", total("r2", 2)), reads=[read]))
    result = check(stmt("Two open work tasks are left.", total("r2", 2)), reads=[read])
    assert codes(result) == ["count_noun"]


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
    assert codes(result) == ["count_noun"]


def test_count_from_unusable_read_is_not_named() -> None:
    result = check(stmt("Two reviews are open.", total("r9", 2)), reads=[R2])
    assert codes(result) == ["unknown_read", "count_noun"]


# --- at least --------------------------------------------------------------------


def test_not_compared_needs_at_least() -> None:
    read = rows_read("r2", total=2, not_compared=4)
    result = check(stmt("Two reviews are open.", total("r2", 2)), reads=[read])
    assert result.reasons == (Reason("at_least", 1, 1),)
    assert_ok(check(stmt("At least two reviews are open.", total("r2", 2)), reads=[read]))
    assert_ok(check(stmt("There are at least 2 reviews open.", total("r2", 2)), reads=[read]))


def test_at_least_must_come_right_before_the_number() -> None:
    read = rows_read("r2", total=2, not_compared=4)
    result = check(stmt("At least, two reviews are open.", total("r2", 2)), reads=[read])
    assert_ok(result)  # the comma is not a word
    result = check(stmt("Two reviews, at least, are open.", total("r2", 2)), reads=[read])
    assert codes(result) == ["at_least"]


def test_not_compared_zero_is_absent() -> None:
    read = rows_read("r2", total=2, not_compared=0)
    assert_ok(check(stmt("Two reviews are open.", total("r2", 2)), reads=[read]))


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
    assert_ok(check(stmt(text, total("r2", 0)), reads=[read]))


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
    assert codes(result) == ["none_unsupported"]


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
    "text",
    [
        "It is due no later than Mon 2027-01-11.",
        "It has no more than 6.5 points.",
        "It has no less than 6.5 points.",
        "It is not anything.",
        "It is a nonevent.",
    ],
)
def test_no_that_is_not_none(text: str) -> None:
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
    assert "none_unsupported" not in codes(result)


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
    assert_ok(check(stmt(text, total("r2", 0)), reads=[read]))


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
    assert codes(result) == ["none_unsupported"]


def test_word_search_form_with_where_too_is_a_filtered_read() -> None:
    read = rows_read("r2", [], args={**WHERE_OPEN, "text": "fix logout"})
    assert_ok(check(stmt("No reviews are open.", total("r2", 0)), reads=[read]))


@pytest.mark.parametrize("words", ["", "   ", 7])
def test_blank_or_odd_search_text_is_not_a_word_search(words: Any) -> None:
    read = rows_read("r2", [], args={"station": "station-a", "id": "table-a", "text": words})
    result = check(stmt('I found no row that says "".', total("r2", 0)), reads=[read])
    assert codes(result) == ["none_unsupported"]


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
    result = check(stmt(text, cell("r2", 1, "due", "Mon 2027-01-11")), reads=[_sorted(sort)])
    assert_ok(result)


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
    assert codes(result) == ["superlative_unsupported"]


def test_superlative_needs_a_cell_fact() -> None:
    result = check(stmt("The latest two reviews are open.", total("r2", 2)), reads=[R2])
    assert codes(result) == ["superlative_unsupported"]


def test_superlative_on_a_read_without_rows() -> None:
    read = _sorted(["due"], rows=[])
    result = check(
        stmt("The next is due Mon 2027-01-11.", cell("r2", 1, "due", "Mon 2027-01-11")),
        reads=[read],
    )
    assert codes(result) == ["fact_mismatch", "superlative_unsupported"]


def test_both_directions_need_their_own_support() -> None:
    asc = _sorted(["due"])
    desc = rows_read(
        "r3",
        args={"station": "station-a", "id": "table-a", "sort": ["-due"]},
        rows=[REVIEWS[1], REVIEWS[0]],
    )
    text = "The earliest is due Mon 2027-01-11 and the latest Tue 2027-01-12."
    facts = (cell("r2", 1, "due", "Mon 2027-01-11"), cell("r3", 2, "due", "Tue 2027-01-12"))
    assert_ok(check(stmt(text, *facts), reads=[asc, desc]))
    result = check(
        stmt("The earliest is due Mon 2027-01-11, and the latest is too.", facts[0]),
        reads=[asc],
    )
    assert codes(result) == ["superlative_unsupported"]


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
        assert codes(result) == ["none_unsupported", "incomplete_read"], text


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
    assert_ok(result)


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
    assert_ok(check(stmt("Two reviews are open.", total("r2", 2), project="project-a"), reads=[R2]))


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
    assert codes(result) == ["wrong_project"]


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
            "The next is due Mon 2027-01-11.",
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
    assert_ok(check(stmt(text, *facts, project="project-a"), reads=[read]))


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
    assert_ok(check(stmt("Two reviews are open.", total("r2", 2)), reads=[read]))


def test_word_search_form_rests_on_its_read() -> None:
    read = rows_read("r2", [], args=TEXT_SEARCH, about=BY_COLUMN)
    result = check(
        stmt('I found no row that says "fix logout".', total("r2", 0), project="project-a"),
        reads=[read],
    )
    assert codes(result) == ["project_total_unfiltered"]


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
        assert_ok(result)
    result = check(
        stmt("Two reviews are open for 2027.", total("r2", 2), project="project-2"),
        reads=[read],
        projects=projects,
    )
    assert codes(result) == ["unlisted_number"]


def test_project_name_without_letters_is_never_matched() -> None:
    projects = (Project(id="project-a", names=("--",), stations=()),)
    result = check(
        stmt("Two reviews are open -- now.", total("r2", 2)), reads=[R2], projects=projects
    )
    assert_ok(result)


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
    assert_ok(check(stmt(text, total("r2", 2), project="project-a"), reads=[R2]))


@pytest.mark.parametrize("hint", [None, "station-c"])
def test_generic_word_without_one_project_is_refused(hint: str | None) -> None:
    result = check(stmt("Two reviews are open in the app.", total("r2", 2)), reads=[R2], hint=hint)
    assert codes(result) == ["unresolved_generic"]


def test_generic_word_on_a_shared_station_is_refused() -> None:
    projects = (
        Project(id="project-a", names=("Project Alpha",), stations=("station-a",)),
        Project(id="project-b", names=("Project Beta",), stations=("station-a",)),
    )
    result = check(
        stmt("Two reviews are open in the app.", total("r2", 2)), reads=[R2], projects=projects
    )
    assert codes(result) == ["unresolved_generic"]


def test_generic_word_names_the_hinted_project() -> None:
    result = check(
        stmt("Two reviews are open in the app.", total("r2", 2), project="project-b"),
        reads=[rows_read("r2", about={"scope": "one", "project": "project-b"})],
    )
    assert codes(result) == ["project_mention"]
    result = check(stmt("Two reviews are open in the app.", total("r2", 2)), reads=[R2])
    assert codes(result) == ["project_mention"]


@pytest.mark.parametrize(
    "text",
    ["Two reviews are open in the apple.", "Two reviews are open for the projector."],
)
def test_generic_word_needs_whole_words(text: str) -> None:
    assert_ok(check(stmt(text, total("r2", 2)), reads=[R2], hint=None))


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
    assert codes(result) == ["offer"]


def test_offer_words_inside_other_words_pass() -> None:
    assert_ok(check(stmt("Two reviews are open, marshall it.", total("r2", 2)), reads=[R2]))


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
        ('Its note says "the latest build".', "superlative_unsupported"),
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
    assert codes(result) == ["unlisted_number"]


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
    assert codes(result) == ["project_total_unfiltered"]
    result = check(
        stmt(
            "Two reviews are for project-a, and five reviews are not.",
            count("r2", "project-a", 2),
            count("r2", "project-b", 5),
            project="project-a",
        ),
        reads=[read],
    )
    assert codes(result) == ["project_total_unfiltered"]
    assert_ok(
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
    assert result.reasons == (Reason("shape", 1, None),)


@pytest.mark.parametrize(
    "text",
    [
        "It is a project-a-only item.",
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
    assert codes(result) == ["wrong_project"]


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
    for column in ("note", "missing", "data.note"):
        result = check(stmt("Its note is empty.", cell("r2", 1, column, None)), reads=[one_row])
        assert codes(result) == ["fact_mismatch"], column
    present = rows_read("r2", [row(1, status="open", note=None)])
    assert_ok(check(stmt("Its note is empty.", cell("r2", 1, "note", None)), reads=[present]))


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
    assert_ok(check(stmt("Its note is empty.", cell("r2", 1, column, None)), reads=[read]))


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
    assert codes(result) == ["unlisted_number"]


@pytest.mark.parametrize(
    "text",
    [
        "It has several comments, many of them.",
        "It has a lot of comments, and a few more.",
        "It is plan k, m or bn.",
    ],
)
def test_review_14_vague_words_and_lone_suffixes_pass(text: str) -> None:
    assert_ok(check(stmt(text, cell("r2", 1, "title", "Fix login")), reads=[R2]))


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
    assert_ok(check(stmt("2 reviews are open.", total("r2", 2)), reads=[R2]))
    sorted_due = rows_read("r2", args={"station": "station-a", "id": "table-a", "sort": ["due"]})
    assert_ok(check(stmt("The next review is due Mon 2027-01-11.", DUE1), reads=[sorted_due]))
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
    assert result.reasons == (Reason("shape", 1, None),)


@pytest.mark.parametrize(
    "text", ["It is owned by \u0301Zo\u00eb.", "\u0301It is owned by Zo\u00eb."]
)
def test_round3_a1_a_combining_mark_outside_a_word_is_shape(text: str) -> None:
    read = rows_read("r2", [row(1, owner="Zo\u00eb")])
    result = check(stmt(text, cell("r2", 1, "owner", "Zo\u00eb")), reads=[read])
    assert result.reasons == (Reason("shape", 1, None),)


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
            "superlative_unsupported",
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
    assert codes(result) == ["none_unsupported", "incomplete_read"]


def test_round3_b5_the_honest_wording_passes() -> None:
    assert_ok(check(stmt("No review is closed.", total("r3", 0)), reads=[NONE_CLOSED]))
    assert_ok(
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


def test_round3_b6_a_bare_isnt_is_not_a_none_claim() -> None:
    read = rows_read("r2", [row(1, status="closed")])
    assert_ok(
        check(stmt("It isn't open; it is closed.", cell("r2", 1, "status", "closed")), reads=[read])
    )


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
    assert "superlative_unsupported" in codes(result)


@pytest.mark.parametrize(
    "text",
    [
        "Its score is higher than any other review's.",
        "Its score is higher than all the others.",
    ],
)
def test_round3_b8_comparisons_with_any_or_all_are_order_words(text: str) -> None:
    assert "superlative_unsupported" in codes(
        check(stmt(text, cell("r2", 1, "score", 6.5)), reads=[R2])
    )


@pytest.mark.parametrize("sort", [["score"], ["-score"]])
def test_round3_b8_undirected_words_take_either_sort(sort: list[str]) -> None:
    read = rows_read("r2", args={"station": "station-a", "id": "table-a", "sort": sort})
    assert_ok(check(stmt("It has the best score.", cell("r2", 1, "score", 6.5)), reads=[read]))
    unordered = rows_read(
        "r2", args={"station": "station-a", "id": "table-a", "sort": sort}, not_ordered=1
    )
    result = check(stmt("It has the best score.", cell("r2", 1, "score", 6.5)), reads=[unordered])
    assert codes(result) == ["superlative_unsupported"]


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
    assert result.reasons == (Reason("project_total_unfiltered", 2, None),)


def test_round3_b11_a_statement_without_a_pronoun_keeps_its_own_project() -> None:
    result = check(
        stmt(
            "Project Alpha has open reviews.", cell("r2", 1, "status", "open"), project="project-a"
        ),
        stmt("Two reviews are open.", total("r2", 2)),
        reads=[SPLIT],
    )
    assert_ok(result)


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
    assert_ok(check(stmt("Its note is empty.", cell("r2", 1, "note", None)), reads=[read]))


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
    read = _sat_read(row(2, start=other))
    facts = (SAT_START, cell("r2", 2, "start", other))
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
    assert_ok(result)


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
