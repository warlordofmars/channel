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


STEP = {"type": "step", "read": "r1", "tool": "map", "station": None, "dataset": None}
ANSWER = {"type": "answer", "statements": [{"text": "t", "partial": False, "sources": []}]}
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
            yield ANSWER
            yield STEP
        finally:
            closed.append(True)

    assert _events(await _collect(answerer)) == [{"v": 1, **ANSWER}, DONE]
    assert closed == [True]


async def test_a_stream_stop_becomes_an_error_with_the_answered_reads() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        yield STEP
        ctx.answered_reads.append({"read": "r1", "station": "s", "dataset": "d", "title": "T"})
        raise StreamStop("not_supported", "failed the check twice")

    assert _events(await _collect(answerer)) == [
        {"v": 1, **STEP},
        {
            "v": 1,
            "type": "error",
            "code": "not_supported",
            "retryable": False,
            "read": [{"read": "r1", "station": "s", "dataset": "d", "title": "T"}],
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
        await asyncio.sleep(0.25)
        yield ANSWER

    events = _events(await _collect(answerer, keepalive=0.1, deadline=5.0))
    assert events.count("keep-alive") == 2
    assert events[-2:] == [{"v": 1, **ANSWER}, DONE]


async def test_no_keep_alive_while_events_keep_coming() -> None:
    async def answerer(ctx: st.AskContext) -> AsyncIterator[dict[str, Any]]:
        for _ in range(4):
            await asyncio.sleep(0.05)
            yield STEP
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
