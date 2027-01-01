# Copyright (c) 2026 John Carter. All rights reserved.
"""The ask route's event stream, contract v1 §7 (#661).

Times are shrunk (``keepalive`` / ``deadline`` in tenths of a second) so
the tests exercise the real asyncio waits without sleeping for long.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import MagicMock

import pytest

from channel.partner_ask import stream as st
from channel.partner_ask.errors import StreamStop
from channel.partner_ask.request import AskRequest


def _ctx() -> st.AskContext:
    req = AskRequest(pass_token="made.up.pass", question="q", station=None, turns=())
    return st.AskContext(request=req, jti="jti-1", swap=MagicMock(), reads=MagicMock())


async def _collect(
    answerer: st.Answerer, ctx: st.AskContext | None = None, **kw: Any
) -> list[bytes]:
    """Every chunk after the opening keep-alive, which each stream must start with."""
    out = []
    async for chunk in st.event_stream(answerer, ctx or _ctx(), **kw):
        out.append(chunk)
    assert out[0] == st.KEEPALIVE
    return out[1:]


def _events(chunks: list[bytes]) -> list[dict[str, Any] | str]:
    out: list[dict[str, Any] | str] = []
    for chunk in chunks:
        if chunk == st.KEEPALIVE:
            out.append("keep-alive")
            continue
        assert chunk.startswith(b"data: ") and chunk.endswith(b"\n\n")
        body = chunk[len(b"data: ") : -2]
        assert b"\n" not in body
        out.append(json.loads(body))
    return out


STEP = {"type": "step", "read": "r1", "tool": "rows", "station": "station-a", "dataset": "table-a"}
MAP_STEP = {"type": "step", "read": "r1", "tool": "map", "station": None, "dataset": None}
SOURCE: dict[str, Any] = {
    "read": "r1",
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
ANSWER = {
    "type": "answer",
    "statements": [{"text": "2 reviews are open.", "partial": False, "sources": [SOURCE]}],
}
LINK = {"read": "r1", "station": "station-a", "dataset": "table-a", "title": "Table A"}
DONE = {"v": 1, "type": "done"}


def test_frame_is_one_compact_data_line_with_v_first() -> None:
    assert st.frame({"type": "done"}) == b'data: {"v":1,"type":"done"}\n\n'


def test_frame_keeps_non_ascii_as_utf8() -> None:
    assert st.frame({"type": "x", "t": "é"}) == 'data: {"v":1,"type":"x","t":"é"}\n\n'.encode()


async def test_steps_then_answer_then_done() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        yield ANSWER

    assert _events(await _collect(answerer)) == [{"v": 1, **STEP}, {"v": 1, **ANSWER}, DONE]


async def test_nothing_after_the_answer_is_sent_and_the_answerer_is_closed() -> None:
    closed = []

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        try:
            yield STEP
            yield ANSWER
            yield {**STEP, "read": "r2"}
        finally:
            closed.append(True)

    assert _events(await _collect(answerer)) == [{"v": 1, **STEP}, {"v": 1, **ANSWER}, DONE]
    assert closed == [True]


async def test_a_stream_stop_becomes_an_error_with_the_answered_reads() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        ctx.answered_reads.append(dict(LINK))
        raise StreamStop("not_supported", "failed the check twice")

    assert _events(await _collect(answerer)) == [
        {"v": 1, **STEP},
        {
            "v": 1,
            "type": "error",
            "code": "not_supported",
            "retryable": False,
            "read": [LINK],
        },
        DONE,
    ]


async def test_ending_without_an_answer_is_unavailable() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP

    events = _events(await _collect(answerer))
    assert events[-2] == {
        "v": 1,
        "type": "error",
        "code": "unavailable",
        "retryable": True,
        "read": [],
    }
    assert events[-1] == DONE


async def test_an_unexpected_exception_is_unavailable_and_logged_by_type_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = MagicMock()
    monkeypatch.setattr(st, "logger", spy)

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        raise RuntimeError("partner wording that must not be logged")
        yield STEP  # pragma: no cover - makes this an async generator

    events = _events(await _collect(answerer))
    assert events == [
        {"v": 1, "type": "error", "code": "unavailable", "retryable": True, "read": []},
        DONE,
    ]
    logged = repr(spy.mock_calls)
    assert "partner wording" not in logged
    assert "RuntimeError" in logged


async def test_an_event_of_an_unknown_type_is_unavailable() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "text", "text": "unchecked words"}

    chunks = await _collect(answerer)
    assert b"unchecked words" not in b"".join(chunks)
    assert _events(chunks)[-2]["code"] == "unavailable"  # type: ignore[index]


async def test_an_error_event_from_the_answerer_is_not_passed_through() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "error", "code": "made-up"}

    events = _events(await _collect(answerer))
    assert events == [
        {"v": 1, "type": "error", "code": "unavailable", "retryable": True, "read": []},
        DONE,
    ]


async def test_keep_alive_after_silence_then_the_answer() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        await asyncio.sleep(0.25)
        yield ANSWER

    events = _events(await _collect(answerer, keepalive=0.1, deadline=5.0))
    assert events.count("keep-alive") == 2
    assert events[-2:] == [{"v": 1, **ANSWER}, DONE]


async def test_no_keep_alive_while_events_keep_coming() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        for n in range(1, 5):
            await asyncio.sleep(0.05)
            yield {**STEP, "read": f"r{n}"}
        yield ANSWER

    events = _events(await _collect(answerer, keepalive=0.12, deadline=5.0))
    assert "keep-alive" not in events


async def test_the_deadline_ends_in_timed_out_and_cancels_the_answerer() -> None:
    cancelled = []

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        yield ANSWER  # pragma: no cover - never reached

    events = _events(await _collect(answerer, keepalive=0.05, deadline=0.2))
    assert events[0] == {"v": 1, **STEP}
    assert events[-2] == {
        "v": 1,
        "type": "error",
        "code": "timed_out",
        "retryable": True,
        "read": [],
    }
    assert events[-1] == DONE
    assert cancelled == [True]


async def test_a_consumer_that_stops_early_cancels_the_answerer() -> None:
    cancelled = []

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        yield ANSWER  # pragma: no cover - never reached

    gen = st.event_stream(answerer, _ctx(), keepalive=5.0, deadline=5.0)
    assert await gen.__anext__() == st.KEEPALIVE
    first = await gen.__anext__()
    assert json.loads(first[6:-2])["type"] == "step"
    pending = asyncio.ensure_future(gen.__anext__())
    await asyncio.sleep(0.05)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    await gen.aclose()
    assert cancelled == [True]


async def test_end_of_stream_is_logged_with_counts_and_code_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = MagicMock()
    monkeypatch.setattr(st, "logger", spy)

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        yield ANSWER

    await _collect(answerer)
    logged = repr(spy.mock_calls)
    assert "jti-1" in logged
    assert "answer" in logged
    assert "made.up.pass" not in logged


# --- Review of #661: the stream always ends with error/done -----------------


async def test_the_stream_opens_with_a_keep_alive_before_any_event() -> None:
    """The first byte goes out as the stream opens (§9: within 15 s).

    Without it, the first body byte waits for the first event or 15 s of
    silence, and an intermediary that holds headers until the body starts
    would see nothing for that long. Comment lines are ignored (§7).
    """

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        await asyncio.sleep(10)
        yield ANSWER  # pragma: no cover - never reached

    gen = st.event_stream(answerer, _ctx(), keepalive=5.0, deadline=5.0)
    assert await asyncio.wait_for(gen.__anext__(), timeout=0.5) == st.KEEPALIVE
    await gen.aclose()


async def test_an_event_that_is_not_an_object_is_unavailable() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[Any]:
        yield ["not", "an", "object"]

    assert _events(await _collect(answerer)) == [
        {"v": 1, "type": "error", "code": "unavailable", "retryable": True, "read": []},
        DONE,
    ]


async def test_a_step_that_cannot_be_framed_is_unavailable_and_still_done() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield {**STEP, "station": "\ud800"}

    assert _events(await _collect(answerer)) == [
        {"v": 1, "type": "error", "code": "unavailable", "retryable": True, "read": []},
        DONE,
    ]


async def test_an_answer_that_cannot_be_framed_is_logged_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = MagicMock()
    monkeypatch.setattr(st, "logger", spy)

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "answer", "statements": [{"text": object()}]}

    events = _events(await _collect(answerer))
    assert events[-2]["code"] == "unavailable"  # type: ignore[index]
    assert events[-1] == DONE
    ended = [c for c in spy.info.call_args_list if "stream ended" in c.args[0]]
    assert ended and ended[-1].args[2] == "unavailable"


async def test_a_cancellation_inside_the_answerer_is_unavailable_not_an_escape() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        raise asyncio.CancelledError()

    assert _events(await _collect(answerer)) == [
        {"v": 1, **STEP},
        {"v": 1, "type": "error", "code": "unavailable", "retryable": True, "read": []},
        DONE,
    ]


# --- #662: the partner app's limits, enforced before anything is sent -----------------


def _answerer_of(*events: Any) -> st.Answerer:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[Any]:
        for event in events:
            yield event

    return answerer


async def _sent(*events: Any) -> list[dict[str, Any] | str]:
    return _events(await _collect(_answerer_of(*events)))


UNAVAILABLE = {"v": 1, "type": "error", "code": "unavailable", "retryable": True, "read": []}


def _with_source(**over: Any) -> dict[str, Any]:
    return {
        "type": "answer",
        "statements": [{"text": "t", "partial": False, "sources": [{**SOURCE, **over}]}],
    }


@pytest.mark.parametrize(
    "step",
    [
        {**STEP, "read": "r2"},  # not introduced in order
        {**STEP, "read": 1},
        {**STEP, "tool": "table"},
        {**STEP, "station": ""},
        {**STEP, "station": "s" * 65},
        {**STEP, "station": None},
        {**STEP, "dataset": "d" * 65},
        {**MAP_STEP, "station": "s" * 65},
        {**MAP_STEP, "dataset": "table-a"},
        {k: v for k, v in STEP.items() if k != "dataset"},
        {k: v for k, v in MAP_STEP.items() if k != "station"},
    ],
)
async def test_a_step_outside_the_limits_is_never_sent(step: dict[str, Any]) -> None:
    assert await _sent(step) == [UNAVAILABLE, DONE]


async def test_a_map_step_may_name_a_station_and_extra_fields_are_dropped() -> None:
    events = await _sent({**MAP_STEP, "station": "s" * 64, "extra": "x"})
    assert events[0] == {"v": 1, **MAP_STEP, "station": "s" * 64}


async def test_a_read_id_is_never_reused() -> None:
    assert await _sent(STEP, STEP) == [{"v": 1, **STEP}, UNAVAILABLE, DONE]


async def test_at_most_forty_steps() -> None:
    steps = [{**STEP, "read": f"r{n}"} for n in range(1, 42)]
    events = await _sent(*steps)
    assert len([e for e in events if isinstance(e, dict) and e["type"] == "step"]) == 40
    assert events[-2:] == [UNAVAILABLE, DONE]


@pytest.mark.parametrize(
    "answer",
    [
        {"type": "answer", "statements": []},
        {"type": "answer", "statements": ANSWER["statements"] * 9},
        {"type": "answer", "statements": "x"},
        {
            "type": "answer",
            "statements": [{"text": "x" * 401, "partial": False, "sources": [SOURCE]}],
        },
        {"type": "answer", "statements": [{"text": "", "partial": False, "sources": [SOURCE]}]},
        {"type": "answer", "statements": [{"text": "t", "partial": "no", "sources": [SOURCE]}]},
        {"type": "answer", "statements": [{"text": "t", "partial": False, "sources": []}]},
        {"type": "answer", "statements": ["t"]},
        {"type": "answer", "statements": [{"text": "t", "partial": False, "sources": ["r1"]}]},
        _with_source(read="r2"),
        _with_source(read=["r1"]),
        _with_source(tool="map"),
        _with_source(station="station-b"),
        _with_source(dataset="table-b"),
        _with_source(title=None),
        _with_source(updated_at=5),
        _with_source(ref=7),
        _with_source(as_of=False),
        _with_source(complete=None),
        _with_source(given=True),
        _with_source(total=-1),
        {
            "type": "answer",
            "statements": [
                {
                    "text": "t",
                    "partial": False,
                    "sources": [{k: v for k, v in SOURCE.items() if k != "as_of"}],
                }
            ],
        },  # fmt: skip
    ],
)
async def test_an_answer_outside_the_limits_is_never_sent(answer: dict[str, Any]) -> None:
    assert await _sent(STEP, answer) == [{"v": 1, **STEP}, UNAVAILABLE, DONE]


async def test_answer_titles_are_cut_to_200_and_duplicates_and_extras_dropped() -> None:
    long_title = "T" * 250
    source = {**SOURCE, "title": long_title, "extra": "x"}
    answer = {
        "type": "answer",
        "statements": [{"text": "t", "partial": False, "sources": [source, source], "x": 1}],
        "extra": 2,
    }
    (sent,) = [
        e for e in await _sent(STEP, answer) if isinstance(e, dict) and e["type"] == "answer"
    ]
    assert sent == {
        "v": 1,
        "type": "answer",
        "statements": [
            {"text": "t", "partial": False, "sources": [{**SOURCE, "title": "T" * 200}]}
        ],
    }


async def test_a_map_source_is_exactly_read_tool_and_now() -> None:
    source = {"read": "r1", "tool": "map", "now": "2027-01-04T09:30:00-05:00", "title": "x"}
    answer = {
        "type": "answer",
        "statements": [{"text": "t", "partial": False, "sources": [source]}],
    }
    events = await _sent(MAP_STEP, answer)
    assert events[1]["statements"][0]["sources"] == [  # type: ignore[index]
        {"read": "r1", "tool": "map", "now": "2027-01-04T09:30:00-05:00"}
    ]
    missing = {**answer, "statements": [{"text": "t", "partial": False, "sources": [{"read": "r1", "tool": "map"}]}]}  # fmt: skip
    assert (await _sent(MAP_STEP, missing))[-2:] == [UNAVAILABLE, DONE]


async def test_given_may_exceed_total_for_a_count_by_a_listed_column() -> None:
    """§7's given is the sum of counts[].rows, which can pass total (#662 notes)."""
    answer = _with_source(given=7, total=5)
    events = await _sent(STEP, answer)
    assert events[1] == {"v": 1, **answer}


async def test_an_event_over_256_kb_is_never_sent() -> None:
    answer = _with_source(ref="station-a/table-a/" + "9" * 256_000)
    assert await _sent(STEP, answer) == [{"v": 1, **STEP}, UNAVAILABLE, DONE]


async def test_the_whole_stream_stays_under_its_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(st, "MAX_STREAM_BYTES", st.CLOSING_RESERVE_BYTES + 200)
    steps = [{**STEP, "read": f"r{n}"} for n in range(1, 4)]
    events = await _sent(*steps, ANSWER)
    assert events[-2:] == [UNAVAILABLE, DONE]
    assert 1 <= len([e for e in events if isinstance(e, dict) and e["type"] == "step"]) < 3


async def test_the_error_lists_only_well_formed_answered_rows_reads() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield MAP_STEP
        yield {**STEP, "read": "r2"}
        yield {**STEP, "read": "r3"}
        ctx.answered_reads.extend(
            [
                {**LINK, "read": "r1"},  # a map read
                {**LINK, "read": "r2", "title": "T" * 250},
                {**LINK, "read": "r2"},  # listed twice
                {**LINK, "read": "r3", "station": "station-b"},  # not its step's
                {**LINK, "read": "r3", "title": None},
                {**LINK, "read": "r4"},  # never introduced
                {**LINK, "read": ["r3"]},
                "r3",
            ]
        )
        raise StreamStop("not_supported", "made-up")

    events = _events(await _collect(answerer))
    assert events[-2]["read"] == [{**LINK, "read": "r2", "title": "T" * 200}]  # type: ignore[index]


async def test_an_answerer_that_is_a_plain_iterator_without_aclose_still_ends_cleanly() -> None:
    class Plain:
        def __init__(self) -> None:
            self.events = [STEP]

        def __aiter__(self) -> Plain:
            return self

        async def __anext__(self) -> dict[str, Any]:
            if not self.events:
                raise StopAsyncIteration
            return self.events.pop(0)

    def answerer(ctx: st.AskContext) -> Plain:
        return Plain()

    assert _events(await _collect(answerer)) == [{"v": 1, **STEP}, UNAVAILABLE, DONE]  # type: ignore[arg-type]


# --- review 2: the answerer is closed before the closing events go out ---------------------


def _kind(chunk: bytes) -> str:
    return "keep-alive" if chunk == st.KEEPALIVE else json.loads(chunk[6:-2])["type"]


async def test_at_the_deadline_the_answerer_is_closed_before_timed_out_is_sent() -> None:
    order: list[str] = []

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        try:
            yield STEP
            await asyncio.sleep(10)
        finally:
            order.append("answerer closed")
        yield ANSWER  # pragma: no cover - never reached

    async for chunk in st.event_stream(answerer, _ctx(), keepalive=5.0, deadline=0.2):
        if _kind(chunk) in ("error", "done"):
            order.append(f"{_kind(chunk)} sent")
    assert order == ["answerer closed", "error sent", "done sent"]


async def test_after_an_answer_the_answerer_is_closed_before_done_is_sent() -> None:
    order: list[str] = []

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        try:
            yield STEP
            yield ANSWER
        finally:
            order.append("answerer closed")

    async for chunk in st.event_stream(answerer, _ctx()):
        if _kind(chunk) in ("answer", "done"):
            order.append(f"{_kind(chunk)} sent")
    assert order == ["answer sent", "answerer closed", "done sent"]


async def test_the_end_line_carries_the_answerers_report_and_the_outcome_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = MagicMock()
    monkeypatch.setattr(st, "logger", spy)

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        try:
            yield STEP
            await asyncio.sleep(10)
        finally:
            ctx.report.update(model="made-up-model", reads=1, tokens_in=7)
        yield ANSWER  # pragma: no cover - never reached

    await _collect(answerer, deadline=0.1)
    (line,) = [c for c in spy.info.call_args_list if "stream ended" in c.args[0]]
    assert line.args[1:3] == ("jti-1", "timed_out")
    assert line.args[-1] == " model=made-up-model reads=1 tokens_in=7 stop=deadline"


# --- review 4: lengths in UTF-16 code units, as the app's JavaScript counts them ---------

EMOJI = "\U0001f600"  # one code point, two UTF-16 units
BOLD_A = "\U0001d41a"  # a letter, one code point, two UTF-16 units


def test_utf16_length_and_cut_never_split_a_pair() -> None:
    assert st.utf16_len("ab" + EMOJI) == 4
    assert st.cut_utf16("a" * 199 + EMOJI + "b", 200) == "a" * 199
    assert st.cut_utf16(EMOJI * 250, 200) == EMOJI * 100
    assert st.cut_utf16("short", 200) == "short"


async def test_a_station_over_64_units_is_never_sent_even_at_33_code_points() -> None:
    assert await _sent({**STEP, "station": EMOJI * 33}) == [UNAVAILABLE, DONE]
    ok = {**STEP, "station": EMOJI * 32}
    assert (await _sent(ok))[0] == {"v": 1, **ok}


async def test_titles_are_cut_to_200_units() -> None:
    step = {**STEP, "station": "station-a"}
    answer = _with_source(title=EMOJI * 250)
    events = await _sent(step, answer)
    assert events[1]["statements"][0]["sources"][0]["title"] == EMOJI * 100  # type: ignore[index]

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        ctx.answered_reads.append({**LINK, "title": "a" * 199 + EMOJI})
        raise StreamStop("not_supported", "made-up")

    events = _events(await _collect(answerer))
    assert events[-2]["read"][0]["title"] == "a" * 199  # type: ignore[index]


async def test_statement_text_over_400_units_is_never_sent() -> None:
    long = {"text": BOLD_A * 201, "partial": False, "sources": [SOURCE]}
    assert (await _sent(STEP, {"type": "answer", "statements": [long]}))[-2:] == [
        UNAVAILABLE,
        DONE,
    ]
    fits = {**long, "text": BOLD_A * 200}
    assert (await _sent(STEP, {"type": "answer", "statements": [fits]}))[1]["type"] == "answer"  # type: ignore[index]


# --- live run 1: why a question ended, on its one line -----------------------------------


def _end_report(spy: MagicMock) -> tuple[str, str]:
    (line,) = [c for c in spy.info.call_args_list if "stream ended" in c.args[0]]
    return line.args[2], line.args[-1]


async def _stops(answerer: st.Answerer, monkeypatch: pytest.MonkeyPatch, **kw: Any) -> str:
    spy = MagicMock()
    monkeypatch.setattr(st, "logger", spy)
    ctx = _ctx()
    await _collect(answerer, ctx, **kw)
    outcome, tail = _end_report(spy)
    assert tail.endswith(f" stop={ctx.report['stop']}") if "stop" in ctx.report else True
    return f"{outcome} {ctx.report.get('stop', '-')}"


async def test_a_stream_stops_reason_is_on_the_end_line(monkeypatch: pytest.MonkeyPatch) -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        raise StreamStop("unavailable", "network:ConnectTimeout")

    assert await _stops(answerer, monkeypatch) == "unavailable network:ConnectTimeout"


async def test_every_other_ending_names_itself_in_channels_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def raises(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        raise KeyError("partner wording")
        yield STEP  # pragma: no cover - makes this an async generator

    async def ends(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP

    async def cancels(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        raise asyncio.CancelledError()
        yield STEP  # pragma: no cover - makes this an async generator

    async def unsendable(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield {"type": "text", "text": "unchecked"}

    async def stalls(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        await asyncio.sleep(10)
        yield ANSWER  # pragma: no cover - never reached

    async def answers(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        yield ANSWER

    assert await _stops(raises, monkeypatch) == "unavailable answerer_raised:KeyError"
    assert await _stops(ends, monkeypatch) == "unavailable answerer_ended"
    assert await _stops(cancels, monkeypatch) == "unavailable answerer_cancelled"
    assert await _stops(unsendable, monkeypatch) == "unavailable event_not_sendable"
    assert await _stops(stalls, monkeypatch, deadline=0.1) == "timed_out deadline"
    assert await _stops(answers, monkeypatch) == "answer -"


async def test_a_stream_closed_before_it_ended_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = MagicMock()
    monkeypatch.setattr(st, "logger", spy)

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        await asyncio.sleep(10)
        yield ANSWER  # pragma: no cover - never reached

    ctx = _ctx()
    gen = st.event_stream(answerer, ctx, keepalive=5.0, deadline=5.0)
    assert await gen.__anext__() == st.KEEPALIVE
    await gen.__anext__()
    await gen.aclose()
    assert _end_report(spy)[1].endswith(" stop=stream_closed")


async def test_hostile_text_in_a_stop_reason_cannot_reach_the_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every StreamStop reason is Channel's own wording; this guards the line anyway."""
    hostile = 'agent failed: x\nforged=1 \u00abpartner\u00bb "q" <b>' + "z" * 200

    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        raise StreamStop("unavailable", hostile)
        yield STEP  # pragma: no cover - makes this an async generator

    spy = MagicMock()
    monkeypatch.setattr(st, "logger", spy)
    ctx = _ctx()
    await _collect(answerer, ctx)
    _, tail = _end_report(spy)
    stop = str(ctx.report["stop"])
    assert tail == f" stop={stop}"
    assert stop.startswith("agent_failed:_xforged1_partner_q_bzzz")
    assert len(stop) == st.MAX_DETAIL_CHARS
    for bad in ("\n", "=", "\u00ab", '"', "<", " "):
        assert bad not in stop


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        ("refused:ask_off", "refused:ask_off"),
        ("map answer outside section 4", "map_answer_outside_section_4"),
        ("input_mismatch:dataset_rows.limit", "input_mismatch:dataset_rows.limit"),
        ("a-b c\r\nd=e\tf", "a-b_cdef"),
        ("\u00e9\u00e8", "-"),
        ("", "-"),
        ("x" * 81, "x" * 80),
    ],
)
def test_log_detail_keeps_only_safe_characters(raw: str, kept: str) -> None:
    assert st.log_detail(raw) == kept
