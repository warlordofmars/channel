# Copyright (c) 2026, 2027 John Carter. All rights reserved.
"""The ask agent's read recorder and answer event (#662 items 4 and 6).

The partner is an ``httpx.MockTransport`` behind the real ReadClient, so
numbering, steps, the 12-read cap, the 96 KB budget and the shape checks
run against real reads. Every value is made up.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from channel.partner_ask import recorder as rec
from channel.partner_ask.answer_check import Fact, RecordedRead, Statement, check_answer
from channel.partner_ask.errors import StreamStop
from channel.partner_ask.read_client import ReadClient
from tests.unit._partner_ask_script import (
    MCP_URL,
    PASS2,
    ROW_1,
    ROW_4,
    Partner,
    ToolErr,
    counts_answer,
    map_answer,
    refusal,
    rows_answer,
)

ROWS = {"station": "station-a", "id": "table-a"}


class Harness:
    """A recorder over a real ReadClient, noting each step and the reads made by then."""

    def __init__(self, partner: Partner | None = None) -> None:
        self.partner = partner or Partner()
        self.client = ReadClient(MCP_URL, PASS2, transport=self.partner.transport())
        self.steps: list[tuple[dict[str, Any], int]] = []
        self.answered: list[dict[str, Any]] = []
        self.recorder = rec.ReadRecorder(self.client, self.send, self.answered)

    async def send(self, step: dict[str, Any]) -> None:
        self.steps.append((step, len(self.partner.calls)))

    async def read(self, tool: str, args: dict[str, Any]) -> rec.ReadOutcome:
        return await self.recorder.read(tool, args)


# --- numbering and steps ------------------------------------------------------------


async def test_reads_are_numbered_and_each_step_goes_out_before_its_read() -> None:
    h = Harness()
    first = await h.read("map", {})
    second = await h.read("rows", dict(ROWS))
    assert (first.read, second.read) == ("r1", "r2")
    assert h.steps == [
        ({"type": "step", "read": "r1", "tool": "map", "station": None, "dataset": None}, 0),
        (
            {
                "type": "step",
                "read": "r2",
                "tool": "rows",
                "station": "station-a",
                "dataset": "table-a",
            },
            1,
        ),
    ]
    assert h.partner.calls == [("station_map", {}), ("dataset_rows", ROWS)]


async def test_a_map_step_names_the_station_asked_for() -> None:
    h = Harness()
    await h.read("map", {"station": "station-a"})
    assert h.steps[0][0]["station"] == "station-a"
    assert h.steps[0][0]["dataset"] is None


async def test_each_read_is_recorded_with_its_arguments_and_result() -> None:
    h = Harness()
    await h.read("map", {})
    args = {**ROWS, "where": [{"field": "status", "op": "=", "value": "open"}]}
    outcome = await h.read("rows", args)
    assert outcome.result == rows_answer()
    assert h.recorder.reads == (
        RecordedRead("r1", "map", {}, map_answer()),
        RecordedRead("r2", "rows", args, rows_answer()),
    )


async def test_only_rows_reads_that_answered_are_listed_for_the_error_event() -> None:
    h = Harness()
    h.partner.queue = [lambda a: map_answer(), lambda a: ToolErr("not_found")]
    await h.read("map", {})
    await h.read("rows", dict(ROWS))
    await h.read("rows", dict(ROWS))
    assert h.answered == [
        {"read": "r3", "station": "station-a", "dataset": "table-a", "title": "Table A"}
    ]


async def test_reads_are_made_one_at_a_time() -> None:
    partner = Partner()
    gate = asyncio.Event()
    in_flight: list[int] = []
    peak = [0]

    async def slow(args: dict[str, Any]) -> dict[str, Any]:
        in_flight.append(1)
        peak[0] = max(peak[0], len(in_flight))
        await gate.wait()
        in_flight.pop()
        return rows_answer()

    partner.handlers["dataset_rows"] = slow
    h = Harness(partner)
    both = asyncio.gather(h.read("rows", dict(ROWS)), h.read("rows", dict(ROWS)))
    await asyncio.sleep(0.05)
    # The second read's step waits for the first read to finish.
    assert [s["read"] for s, _ in h.steps] == ["r1"]
    gate.set()
    await both
    assert peak[0] == 1
    assert [s["read"] for s, _ in h.steps] == ["r1", "r2"]


# --- the 12-read cap -------------------------------------------------------------------


async def test_a_thirteenth_read_is_refused_with_no_step_and_no_request() -> None:
    h = Harness()
    for _ in range(rec.MAX_READS):
        assert (await h.read("map", {})).refused is None
    outcome = await h.read("map", {})
    assert outcome.refused == "limit"
    assert outcome.read is None
    assert len(h.steps) == 12
    assert len(h.partner.calls) == 12
    assert len(h.recorder.reads) == 12


# --- the 96 KB budget ----------------------------------------------------------------


def _big_rows(cells: int) -> dict[str, Any]:
    """A rows answer of about ``cells`` x 1 KB, under §4.4's 22,528 bytes."""
    return rows_answer(
        rows=[{"ref": f"station-a/table-a/{i}", "note": "x" * 1000} for i in range(cells)],
        total=cells,
    )


def _size(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


async def test_a_read_past_96_kb_in_all_is_refused_and_cannot_be_cited() -> None:
    partner = Partner()
    big = _big_rows(20)
    assert 20_000 < _size(big) <= 22_528
    partner.handlers["dataset_rows"] = lambda args: big
    h = Harness(partner)
    allowed = rec.MAX_TOTAL_STRUCTURED_BYTES // _size(big)
    for _ in range(allowed):
        assert (await h.read("rows", dict(ROWS))).result == big
    over = await h.read("rows", dict(ROWS))
    assert over.refused == "budget"
    assert over.read == f"r{allowed + 1}"
    assert over.result is None
    # It keeps its number and its step, but can't be cited or linked.
    assert h.recorder.reads[-1] == RecordedRead(over.read, "rows", ROWS, None)
    assert [a["read"] for a in h.answered] == [f"r{i}" for i in range(1, allowed + 1)]
    assert h.recorder.bytes_used == allowed * _size(big)
    # A narrower read still fits.
    partner.handlers["dataset_rows"] = lambda args: rows_answer()
    assert (await h.read("rows", dict(ROWS))).result == rows_answer()


# --- arguments and answers -------------------------------------------------------------


@pytest.mark.parametrize(
    "tool,args",
    [
        ("map", {"station": ""}),
        ("map", {"station": "s" * 65}),
        ("map", {"station": 7}),
        ("rows", {"id": "table-a"}),
        ("rows", {"station": "station-a"}),
        ("rows", {"station": "station-a", "id": "t" * 65}),
        ("rows", {"station": ["station-a"], "id": "table-a"}),
        ("table", {"station": "station-a"}),
    ],
)
async def test_keys_a_step_cannot_carry_are_refused_before_any_step(
    tool: str, args: dict[str, Any]
) -> None:
    h = Harness()
    outcome = await h.read(tool, args)
    assert outcome.refused == "arguments"
    assert h.steps == [] and h.partner.calls == []


async def test_a_tool_error_is_recorded_as_a_read_that_cannot_be_cited() -> None:
    partner = Partner()
    partner.queue = [lambda a: ToolErr("validation_failed", (("where[0].field", "PROBLEM"),))]
    h = Harness(partner)
    outcome = await h.read("rows", dict(ROWS))
    assert outcome.read == "r1"
    assert outcome.error is not None and outcome.error.code == "validation_failed"
    assert h.recorder.reads == (RecordedRead("r1", "rows", ROWS, None),)
    assert h.answered == []


async def test_a_read_for_another_table_than_asked_cannot_be_used() -> None:
    partner = Partner()
    partner.queue = [lambda a: rows_answer(id="table-b")]
    h = Harness(partner)
    outcome = await h.read("rows", dict(ROWS))
    assert outcome.refused == "mismatch"
    assert outcome.read == "r1"
    assert h.recorder.reads == (RecordedRead("r1", "rows", ROWS, None),)
    assert h.answered == []
    assert h.recorder.bytes_used == 0


async def test_a_counted_read_is_recorded() -> None:
    partner = Partner()
    partner.queue = [lambda a: counts_answer()]
    h = Harness(partner)
    outcome = await h.read("rows", {**ROWS, "count_by": "status"})
    assert outcome.result == counts_answer()


def _without(answer: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in answer.items() if k != key}


@pytest.mark.parametrize(
    "tool,args,answer",
    [
        ("map", {}, _without(map_answer(), "now")),
        ("map", {}, map_answer(stations={})),
        ("rows", ROWS, _without(rows_answer(), "title")),
        ("rows", ROWS, rows_answer(updated_at=None)),
        ("rows", ROWS, rows_answer(row_is={"one": "review"})),
        ("rows", ROWS, rows_answer(row_is="reviews")),
        ("rows", ROWS, rows_answer(about=None)),
        ("rows", ROWS, _without(rows_answer(), "as_of_column")),
        ("rows", ROWS, rows_answer(as_of_column=3)),
        ("rows", ROWS, rows_answer(total=True)),
        ("rows", ROWS, rows_answer(searched=-1)),
        ("rows", ROWS, rows_answer(complete="yes")),
        ("rows", ROWS, rows_answer(rows=None)),
        ("rows", ROWS, rows_answer(rows=[{"status": "open"}])),
        ("rows", ROWS, rows_answer(rows=["station-a/table-a/1"])),
        ("rows", {**ROWS, "count_by": "status"}, rows_answer()),
        ("rows", {**ROWS, "count_by": "status"}, counts_answer(counts=[{"value": "x"}])),
        ("rows", {**ROWS, "count_by": "status"}, counts_answer(counts=[{"rows": 2}])),
        ("rows", {**ROWS, "count_by": "status"}, counts_answer(counts=[3])),
    ],
)
async def test_an_answer_outside_section_4_stops_the_question(
    tool: str, args: dict[str, Any], answer: dict[str, Any]
) -> None:
    partner = Partner()
    partner.queue = [lambda a: answer]
    h = Harness(partner)
    with pytest.raises(StreamStop) as stop:
        await h.read(tool, dict(args))
    assert stop.value.code == "unavailable"
    assert h.answered == []


async def test_a_refused_read_stops_the_question_with_the_clients_code() -> None:
    partner = Partner()
    partner.queue = [lambda a: refusal(503, "ask_off", False)]
    h = Harness(partner)
    with pytest.raises(StreamStop) as stop:
        await h.read("map", {})
    assert stop.value.code == "ask_off"


async def test_a_closed_recorder_makes_no_read() -> None:
    h = Harness()
    h.recorder.close()
    outcome = await h.read("map", {})
    assert outcome.refused == "closed"
    assert h.steps == [] and h.partner.calls == []


async def test_a_step_that_never_goes_out_means_no_read() -> None:
    partner = Partner()
    client = ReadClient(MCP_URL, PASS2, transport=partner.transport())

    async def never(step: dict[str, Any]) -> None:
        await asyncio.Event().wait()

    recorder = rec.ReadRecorder(client, never, [])
    task = asyncio.create_task(recorder.read("map", {}))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert partner.calls == []


# --- the answer event (§7) ------------------------------------------------------------


MAP = RecordedRead("r1", "map", {}, map_answer())
ROWS_READ = RecordedRead("r2", "rows", dict(ROWS), rows_answer())


def _cell(row: str, column: str, value: Any, read: str = "r2") -> Fact:
    return Fact(read, "cell", value, row=row, column=column)


def _rows_source(**over: Any) -> dict[str, Any]:
    source = {
        "read": "r2",
        "tool": "rows",
        "station": "station-a",
        "dataset": "table-a",
        "title": "Table A",
        "updated_at": "Mon 2027-01-04T09:00:00-05:00",
        "ref": None,
        "as_of": None,
        "complete": True,
        "given": 2,
        "total": 2,
    }
    source.update(over)
    return source


def test_a_total_fact_is_a_source_with_no_ref_or_as_of() -> None:
    statement = Statement("Two reviews are open.", "project-a", (Fact("r2", "total", 2),))
    event = rec.answer_event((statement,), (MAP, ROWS_READ))
    assert event == {
        "type": "answer",
        "statements": [
            {"text": "Two reviews are open.", "partial": False, "sources": [_rows_source()]}
        ],
    }


def test_a_cell_fact_copies_the_rows_ref_and_as_of_from_the_read() -> None:
    statement = Statement(
        "t", None, (_cell(ROW_4["ref"], "due", ROW_4["due"]), _cell(ROW_1["ref"], "due", "x"))
    )
    sources = rec.answer_event((statement,), (ROWS_READ,))["statements"][0]["sources"]
    assert sources == [
        _rows_source(ref=ROW_4["ref"], as_of=ROW_4["checked"]),
        _rows_source(ref=ROW_1["ref"], as_of=ROW_1["checked"]),
    ]


def test_facts_on_the_same_row_and_read_make_one_source() -> None:
    statement = Statement(
        "t",
        None,
        (
            _cell(ROW_1["ref"], "due", ROW_1["due"]),
            _cell(ROW_1["ref"], "status", "open"),
            Fact("r2", "total", 2),
            Fact("r2", "total", 2),
            Fact("r2", "clock", "Monday", field="weekday"),
        ),
    )
    sources = rec.answer_event((statement,), (ROWS_READ,))["statements"][0]["sources"]
    assert sources == [_rows_source(ref=ROW_1["ref"], as_of=ROW_1["checked"]), _rows_source()]


def test_a_map_source_holds_only_read_tool_and_now() -> None:
    statement = Statement("It is Monday.", None, (Fact("r1", "clock", "Monday", field="weekday"),))
    sources = rec.answer_event((statement,), (MAP,))["statements"][0]["sources"]
    assert sources == [{"read": "r1", "tool": "map", "now": map_answer()["now"]}]


def test_an_incomplete_read_makes_the_statement_partial() -> None:
    read = RecordedRead("r2", "rows", dict(ROWS), rows_answer(complete=False, total=9))
    statement = Statement("t", None, (Fact("r2", "total", 9),))
    out = rec.answer_event((statement,), (MAP, read))["statements"][0]
    assert out["partial"] is True
    assert out["sources"] == [_rows_source(complete=False, total=9)]


def test_only_a_read_the_check_marked_exact_is_excused_from_partial() -> None:
    # Contract v2 §7 (#705): the mark excuses its own read, never another.
    read = RecordedRead("r2", "rows", dict(ROWS), rows_answer(complete=False, total=9))
    other = RecordedRead("r3", "rows", dict(ROWS), rows_answer(complete=False, total=9))
    exact = Statement("t", None, (Fact("r2", "total", 9),), frozenset({"r2"}))
    both = Statement("t", None, (Fact("r2", "total", 9), Fact("r3", "total", 9)), frozenset({"r2"}))
    out = rec.answer_event((exact, both), (read, other))["statements"]
    assert [statement["partial"] for statement in out] == [False, True]


def test_given_is_the_sum_of_counts_for_a_counted_read() -> None:
    read = RecordedRead("r2", "rows", {**ROWS, "count_by": "status"}, counts_answer())
    statement = Statement("t", None, (Fact("r2", "count", 2, key="open"),))
    (source,) = rec.answer_event((statement,), (read,))["statements"][0]["sources"]
    assert (source["given"], source["total"], source["ref"]) == (5, 5, None)


@pytest.mark.parametrize(
    "as_of_column,row_extra,expected",
    [
        (None, {}, None),
        ("checked", {"checked": None}, None),
        ("checked", {"checked": "  "}, None),
        ("checked", {"checked": ["Mon 2027-01-04"]}, None),
        ("data.checked", {"data": {"checked": "Tue 2027-01-05"}}, "Tue 2027-01-05"),
        ("data.checked", {"data": [{"checked": "Tue 2027-01-05"}]}, None),
        ("data.checked", {"data.checked": "Wed 2027-01-06"}, "Wed 2027-01-06"),
        ("missing", {}, None),
    ],
)
def test_as_of_is_the_cited_rows_as_of_column_value_or_null(
    as_of_column: str | None, row_extra: dict[str, Any], expected: str | None
) -> None:
    row = {"ref": "station-a/table-a/9", "due": "x", **row_extra}
    answer = rows_answer(as_of_column=as_of_column, rows=[row])
    read = RecordedRead("r2", "rows", dict(ROWS), answer)
    statement = Statement("t", None, (_cell(row["ref"], "due", "x"),))
    (source,) = rec.answer_event((statement,), (read,))["statements"][0]["sources"]
    assert source["as_of"] == expected


def test_every_source_field_comes_from_the_recorded_read_not_the_submission() -> None:
    # The fact's value and row are the model's; the source copies the read.
    statement = Statement(
        "t", "project-a", (_cell(ROW_1["ref"], "due", "anything the model wrote"),)
    )
    (source,) = rec.answer_event((statement,), (ROWS_READ,))["statements"][0]["sources"]
    answer = rows_answer()
    assert source == {
        "read": "r2",
        "tool": "rows",
        "station": answer["station"],
        "dataset": answer["id"],
        "title": answer["title"],
        "updated_at": answer["updated_at"],
        "ref": answer["rows"][0]["ref"],
        "as_of": answer["rows"][0]["checked"],
        "complete": answer["complete"],
        "given": len(answer["rows"]),
        "total": answer["total"],
    }


@pytest.mark.parametrize(
    "fact",
    [
        Fact("r9", "total", 2),
        Fact("r3", "total", 2),
        _cell("station-a/table-a/77", "due", "x"),
    ],
)
def test_a_statement_the_reads_cannot_back_is_an_error_not_a_guess(fact: Fact) -> None:
    failed = RecordedRead("r3", "rows", dict(ROWS), None)
    with pytest.raises(ValueError):
        rec.answer_event((Statement("t", None, (fact,)),), (ROWS_READ, failed))


# --- review 3–6: bounded fields, UTF-16 lengths, rows past total, unencodable arguments ----

EMOJI = "\U0001f600"  # one code point, two UTF-16 units


@pytest.mark.parametrize(
    "tool,answer",
    [
        ("rows", rows_answer(updated_at="u" * 65)),
        ("rows", rows_answer(updated_at=EMOJI * 33)),  # 33 code points, 66 units
        ("rows", rows_answer(rows=[{**ROW_1, "ref": "r" * 201}])),
        ("rows", rows_answer(rows=[{**ROW_1, "ref": EMOJI * 101}])),
        ("rows", rows_answer(rows=[{**ROW_1, "checked": "c" * 65}])),
        ("rows", rows_answer(as_of_column="data.at", rows=[{**ROW_1, "data": {"at": EMOJI * 33}}])),
        ("map", map_answer(now="n" * 65)),
    ],
)
async def test_a_partner_field_over_its_bound_makes_the_read_uncitable(
    tool: str, answer: dict[str, Any]
) -> None:
    partner = Partner()
    partner.queue = [lambda a: answer]
    h = Harness(partner)
    args = dict(ROWS) if tool == "rows" else {}
    outcome = await h.read(tool, args)
    assert outcome.refused == "oversize"
    assert outcome.read == "r1" and outcome.result is None
    assert h.recorder.reads == (RecordedRead("r1", tool, args, None),)
    assert h.answered == [] and h.recorder.bytes_used == 0


async def test_fields_at_their_bounds_are_kept() -> None:
    row = {**ROW_1, "ref": "r" * 200, "checked": EMOJI * 32, "note": "n" * 5000}
    answer = rows_answer(updated_at="u" * 64, rows=[row], total=1, title="t" * 900)
    partner = Partner()
    partner.queue = [lambda a: answer, lambda a: map_answer(now="n" * 64)]
    h = Harness(partner)
    assert (await h.read("rows", dict(ROWS))).result == answer
    assert (await h.read("map", {})).result == map_answer(now="n" * 64)


async def test_a_rows_read_giving_more_rows_than_its_total_stops_the_question() -> None:
    partner = Partner()
    partner.queue = [lambda a: rows_answer(total=1)]  # two rows
    with pytest.raises(StreamStop) as stop:
        await Harness(partner).read("rows", dict(ROWS))
    assert stop.value.code == "unavailable"


async def test_a_counted_read_may_give_more_than_its_total() -> None:
    """§7's given sums counts[].rows, which passes total for a multi-valued column."""
    partner = Partner()
    partner.queue = [lambda a: counts_answer(total=1)]
    outcome = await Harness(partner).read("rows", {**ROWS, "count_by": "status"})
    assert outcome.result == counts_answer(total=1)


async def test_a_station_key_is_measured_in_utf16_units() -> None:
    h = Harness()
    assert (await h.read("map", {"station": EMOJI * 33})).refused == "arguments"
    assert (await h.read("rows", {"station": "station-a", "id": EMOJI * 33})).refused == "arguments"
    assert h.steps == []


@pytest.mark.parametrize(
    "args",
    [
        {**ROWS, "limit": float("nan")},
        {**ROWS, "where": [{"field": "n", "op": ">", "value": float("inf")}]},
        {**ROWS, "columns": [object()]},
    ],
)
async def test_arguments_json_cannot_carry_are_refused_before_any_step(
    args: dict[str, Any],
) -> None:
    h = Harness()
    outcome = await h.read("rows", args)
    assert outcome.refused == "value" and outcome.read is None
    assert h.steps == [] and h.partner.calls == []


def test_a_count_statement_streams_its_written_sentence_with_the_read_as_its_source() -> None:
    # #694: the check writes the sentence; the answer carries it with the read as source.
    result = check_answer(
        {"statements": [{"count": {"read": "r2"}, "project": None}]}, [ROWS_READ], (), None
    )
    assert result.ok, result.reasons
    event = rec.answer_event(result.statements, (MAP, ROWS_READ))
    [statement] = event["statements"]
    assert statement["text"] == result.statements[0].text
    assert statement["sources"] == [_rows_source()]
