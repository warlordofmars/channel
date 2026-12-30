# Copyright (c) 2026 John Carter. All rights reserved.
"""The ask route's event stream, contract v1 §7 (#661).

Framing: each event is one ``data: <compact JSON>`` line and a blank
line, every object carrying ``v: 1`` and ``type``. A ``: keep-alive``
comment line goes out as the stream opens, so the first byte never waits
on the answerer, and again after every 15 seconds with nothing sent.
Comment lines are ignored by the app (§7). The order is zero or more
``step`` events, then exactly one ``answer`` or ``error``, then ``done``,
which is always last.

The events come from an **answerer**: the seam CH-5's agent fills. The
stream enforces the order whatever the answerer does:

- ``step`` events pass through, and ``answer`` passes through and ends
  the answerer at once. Nothing it yields after that is sent.
- A :class:`~channel.partner_ask.errors.StreamStop` becomes an ``error``
  of its code.
- Anything else becomes ``error`` ``unavailable``: ending without an
  answer, raising any other exception (or cancelling itself), yielding
  any other type (including an ``error`` of its own), or yielding an
  event that can't be serialised. Each event is framed before anything is
  sent, so none of these can end the stream without ``done``. The
  exception is logged by type only, since its message may hold the
  partner's wording.
- 100 seconds after the stream opens, the answerer is cancelled and the
  stream ends ``timed_out``.

``error.read`` lists the ``rows`` reads that answered, in order, which
the answerer records on :attr:`AskContext.answered_reads`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from channel.logging_config import get_logger
from channel.partner_ask.errors import STREAM_CODES, StreamStop
from channel.partner_ask.read_client import ReadClient
from channel.partner_ask.request import AskRequest
from channel.partner_ask.swap import SwapResult

logger = get_logger(__name__)

KEEPALIVE_SECONDS = 15.0
ANSWER_DEADLINE_SECONDS = 100.0
KEEPALIVE = b": keep-alive\n\n"


@dataclass
class AskContext:
    """What an answerer gets for one question."""

    request: AskRequest
    jti: str
    swap: SwapResult
    reads: ReadClient
    # The ``rows`` reads that answered, as §7's ``error.read`` lists them.
    answered_reads: list[dict[str, Any]] = field(default_factory=list)


Answerer = Callable[[AskContext], AsyncIterator[dict[str, Any]]]


def frame(event: dict[str, Any]) -> bytes:
    """One event as a ``data:`` line, ``v`` first, compact UTF-8 JSON."""
    body = json.dumps({"v": 1, **event}, separators=(",", ":"), ensure_ascii=False)
    return b"data: " + body.encode("utf-8") + b"\n\n"


def _error(code: str, ctx: AskContext) -> bytes:
    return frame(
        {
            "type": "error",
            "code": code,
            "retryable": STREAM_CODES[code],
            "read": list(ctx.answered_reads),
        }
    )


def _framed(event: Any) -> tuple[bytes, str] | None:
    """A ``step`` or ``answer`` framed for sending, or ``None`` for anything else.

    Framing happens before anything is sent, so an event that can't be
    serialised (a lone surrogate, an object JSON can't hold) ends the
    stream as ``unavailable`` rather than escaping after it has started.
    """
    if not isinstance(event, dict):
        return None
    kind = event.get("type")
    if kind not in ("step", "answer"):
        return None
    try:
        return frame(event), kind
    except (TypeError, ValueError):
        return None


async def _close(
    events: AsyncIterator[dict[str, Any]], pending: asyncio.Future[Any] | None
) -> None:
    if pending is not None and not pending.done():
        pending.cancel()
        with contextlib.suppress(BaseException):
            await pending
    aclose = getattr(events, "aclose", None)
    if aclose is not None:
        with contextlib.suppress(Exception):
            await aclose()


async def event_stream(
    answerer: Answerer,
    ctx: AskContext,
    *,
    keepalive: float = KEEPALIVE_SECONDS,
    deadline: float = ANSWER_DEADLINE_SECONDS,
) -> AsyncIterator[bytes]:
    """Yield the stream's bytes for one question, ``done`` always last."""
    started = time.monotonic()
    end_at = started + deadline
    events = answerer(ctx)
    pending: asyncio.Future[dict[str, Any]] | None = None
    steps = 0
    outcome = "unavailable"
    try:
        # The first byte goes out as the stream opens (§9), before any event,
        # so nothing between here and the browser waits on the answerer.
        yield KEEPALIVE
        while True:
            remaining = end_at - time.monotonic()
            if remaining <= 0:
                outcome = "timed_out"
                break
            if pending is None:
                pending = asyncio.ensure_future(events.__anext__())
            done, _ = await asyncio.wait({pending}, timeout=min(keepalive, remaining))
            if not done:
                if end_at - time.monotonic() > 0:
                    yield KEEPALIVE
                continue
            task, pending = pending, None
            try:
                event = task.result()
            except StopAsyncIteration:
                break
            except StreamStop as stop:
                outcome = stop.code
                break
            except asyncio.CancelledError:
                # The answerer cancelled itself, for example through a task of
                # its own. A cancellation of this stream arrives at
                # ``asyncio.wait`` above instead, and propagates.
                logger.warning("partner ask %s: answerer was cancelled", ctx.jti)
                break
            except Exception as exc:
                logger.warning("partner ask %s: answerer raised %s", ctx.jti, type(exc).__name__)
                break
            framed = _framed(event)
            if framed is None:
                logger.warning(
                    "partner ask %s: answerer gave an event the stream can't send", ctx.jti
                )
                break
            chunk, kind = framed
            yield chunk
            if kind == "answer":
                outcome = "answer"
                break
            steps += 1
        if outcome != "answer":
            yield _error(outcome, ctx)
        yield frame({"type": "done"})
    finally:
        await _close(events, pending)
        logger.info(
            "partner ask %s: stream ended %s after %d steps in %d ms",
            ctx.jti,
            outcome,
            steps,
            int((time.monotonic() - started) * 1000),
        )
