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
- Whatever ends it, the answerer is cancelled and closed *before* the
  closing ``error`` and ``done`` go out (after an ``answer``, before
  ``done``), so no read or model call outlasts the stream's last event.
- The end of the stream is logged once, with the outcome sent and the
  answerer's :attr:`AskContext.report`. When the outcome is not an
  ``answer``, the report also gets ``stop``: what ended the question. That
  is a ``StreamStop``'s reason, always Channel's own wording plus at most
  an exception's type name or one of Channel's codes (never partner, model
  or user text, nor an exception's message), or one of the stream's own
  words for the other endings (``deadline``, ``answerer_ended``,
  ``answerer_raised:<type>``, ``answerer_cancelled``, ``event_not_sendable``,
  ``stream_closed``). It is passed through :func:`log_detail` on the way
  out as well, so even a reason that broke that rule could only ever put
  ``[A-Za-z0-9_:.-]`` on the line, 80 characters at most.

``error.read`` lists the ``rows`` reads that answered, in order, which
the answerer records on :attr:`AskContext.answered_reads`.

**The partner app's limits (#662).** The app shows anything outside them
as "can't be reached", so each event is checked and rebuilt from exactly
the fields §7 names before it is sent; one that can't be made valid ends
the stream as ``unavailable``. Every length is counted in UTF-16 code
units, as the app's JavaScript ``.length`` counts it (:func:`utf16_len`):

- a ``step`` introduces the next read id (r1, r2 and on, so ids stay far
  under 16 characters), with a ``tool`` of ``map`` or ``rows``, and a
  ``station`` and ``dataset`` of 1 to 64 units (a ``map`` step's are
  null, or a station key); at most :data:`MAX_STEPS` steps;
- an ``answer`` has 1 to 8 statements of 1 to 400 units, each with
  at least one source, no two alike. A source names a read a step
  introduced, with that step's ``tool``, ``station`` and ``dataset``. A
  ``rows`` source has every §7 field, typed as §7 says, and its title is
  cut to :data:`MAX_TITLE_CHARS` units, never inside a surrogate pair; a
  ``map`` source is exactly ``read``, ``tool`` and ``now``. The #656 check
  caps text at 400 code points, which can be more than 400 units: such an
  answer passes the check and is refused here. ``given`` may exceed ``total``: §7 defines it as
  the sum of ``counts[].rows``, which can pass ``total`` when a counted
  column holds several values per row;
- ``error.read`` keeps only entries for ``rows`` reads a step introduced,
  with that step's station and dataset, once each, titles cut likewise;
- no event over :data:`MAX_EVENT_BYTES`, and the stream as a whole under
  :data:`MAX_STREAM_BYTES`, with room always kept for the closing
  ``error`` and ``done``. Sizes are read in decimal kilobytes, the
  stricter reading of the app's "256 KB" and "1 MB".
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections.abc import AsyncIterator, Callable, Sequence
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

# The partner app's limits on what Channel streams (#662).
MAX_STEPS = 40
MAX_EVENT_BYTES = 256_000
MAX_STREAM_BYTES = 1_000_000
# Kept free for the closing ``error`` and ``done``: at most 40 ``error.read``
# entries of 64 + 64 + 200 characters, up to four UTF-8 bytes each.
CLOSING_RESERVE_BYTES = 64_000
MAX_KEY_CHARS = 64
MAX_TITLE_CHARS = 200
MAX_STATEMENTS = 8
MAX_TEXT_CHARS = 400
_ROWS_SOURCE_FIELDS = (
    "read",
    "tool",
    "station",
    "dataset",
    "title",
    "updated_at",
    "ref",
    "as_of",
    "complete",
    "given",
    "total",
)


@dataclass
class AskContext:
    """What an answerer gets for one question."""

    request: AskRequest
    jti: str
    swap: SwapResult
    reads: ReadClient
    # The ``rows`` reads that answered, as §7's ``error.read`` lists them.
    answered_reads: list[dict[str, Any]] = field(default_factory=list)
    # Counts and codes for the question's one log line, which the stream
    # writes with the outcome it actually sent. Never content (rule 1.6).
    report: dict[str, int | str] = field(default_factory=dict)
    # When the stream's deadline falls, on the ``time.monotonic`` clock: set
    # by :func:`event_stream` as it opens, so the answerer can tell whether
    # there is still room for more work.
    ends_at: float | None = None


Answerer = Callable[[AskContext], AsyncIterator[dict[str, Any]]]

MAX_DETAIL_CHARS = 80
_NOT_DETAIL = re.compile(r"[^A-Za-z0-9_:. -]")


def log_detail(text: str) -> str:
    """``text`` made safe for one ``name=value`` of a log line.

    Only ``[A-Za-z0-9_:. -]`` is kept, a space becomes ``_``, and the result
    is cut to :data:`MAX_DETAIL_CHARS`. Nothing left is ``-``. So no newline,
    ``=``, quote or other character can forge a field or a line.
    """
    return _NOT_DETAIL.sub("", text).replace(" ", "_")[:MAX_DETAIL_CHARS] or "-"


def frame(event: dict[str, Any]) -> bytes:
    """One event as a ``data:`` line, ``v`` first, compact UTF-8 JSON."""
    body = json.dumps({"v": 1, **event}, separators=(",", ":"), ensure_ascii=False)
    return b"data: " + body.encode("utf-8") + b"\n\n"


def utf16_len(text: str) -> int:
    """``text``'s length as JavaScript's ``.length`` counts it: UTF-16 code units.

    The partner app is JavaScript, so every length it limits is measured
    this way. A code point past U+FFFF is two units (a surrogate pair).
    """
    return len(text) + sum(1 for ch in text if ord(ch) > 0xFFFF)


def cut_utf16(text: str, limit: int) -> str:
    """``text`` cut to at most ``limit`` UTF-16 units, never splitting a surrogate pair."""
    units = 0
    for index, ch in enumerate(text):
        units += 2 if ord(ch) > 0xFFFF else 1
        if units > limit:
            return text[:index]
    return text


def _is_key(value: Any) -> bool:
    return isinstance(value, str) and 1 <= utf16_len(value) <= MAX_KEY_CHARS


def _is_count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _is_text_or_null(value: Any) -> bool:
    return value is None or isinstance(value, str)


class _Guard:
    """Holds one stream to the partner app's limits: see the module docstring."""

    def __init__(self) -> None:
        # Each introduced read id: its tool, station and dataset.
        self.steps: dict[str, tuple[str, str | None, str | None]] = {}
        self.sent = 0

    def _step(self, event: dict[str, Any]) -> dict[str, Any] | None:
        if len(self.steps) >= MAX_STEPS or event.get("read") != f"r{len(self.steps) + 1}":
            return None
        tool, station = event.get("tool"), event.get("station", 0)
        dataset = event.get("dataset", 0)
        if tool == "map":
            valid = (station is None or _is_key(station)) and dataset is None
        else:
            valid = tool == "rows" and _is_key(station) and _is_key(dataset)
        if not valid:
            return None
        return {
            "type": "step",
            "read": event["read"],
            "tool": tool,
            "station": station,
            "dataset": dataset,
        }

    def _source(self, raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, dict) or not isinstance(raw.get("read"), str):
            return None
        step = self.steps.get(raw["read"])
        if step is None or raw.get("tool") != step[0]:
            return None
        if step[0] == "map":
            now = raw.get("now")
            return (
                {"read": raw["read"], "tool": "map", "now": now} if isinstance(now, str) else None
            )
        if not (
            all(name in raw for name in _ROWS_SOURCE_FIELDS)
            and (raw["station"], raw["dataset"]) == step[1:]
            and isinstance(raw["title"], str)
            and isinstance(raw["updated_at"], str)
            and _is_text_or_null(raw["ref"])
            and _is_text_or_null(raw["as_of"])
            and type(raw["complete"]) is bool
            and _is_count(raw["given"])
            and _is_count(raw["total"])
        ):
            return None
        source = {name: raw[name] for name in _ROWS_SOURCE_FIELDS}
        source["title"] = cut_utf16(raw["title"], MAX_TITLE_CHARS)
        return source

    def _statement(self, raw: Any) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        text, partial, sources = raw.get("text"), raw.get("partial"), raw.get("sources")
        if not (
            isinstance(text, str)
            and 1 <= utf16_len(text) <= MAX_TEXT_CHARS
            and type(partial) is bool
            and isinstance(sources, list)
            and sources
        ):
            return None
        kept: list[dict[str, Any]] = []
        for raw_source in sources:
            source = self._source(raw_source)
            if source is None:
                return None
            if source not in kept:
                kept.append(source)
        return {"text": text, "partial": partial, "sources": kept}

    def _answer(self, event: dict[str, Any]) -> dict[str, Any] | None:
        raw = event.get("statements")
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STATEMENTS:
            return None
        statements = [self._statement(item) for item in raw]
        if any(statement is None for statement in statements):
            return None
        return {"type": "answer", "statements": statements}

    def frame(self, event: Any) -> tuple[bytes, str] | None:
        """A ``step`` or ``answer`` made valid and framed, or ``None`` if it can't be.

        Framing happens before anything is sent, so an event that can't be
        serialised (a lone surrogate, an object JSON can't hold) ends the
        stream as ``unavailable`` rather than escaping after it has started.
        """
        if not isinstance(event, dict) or event.get("type") not in ("step", "answer"):
            return None
        kind = event["type"]
        valid = self._step(event) if kind == "step" else self._answer(event)
        if valid is None:
            return None
        try:
            chunk = frame(valid)
        except (TypeError, ValueError):
            return None
        if not self.fits(chunk):
            return None
        if kind == "step":
            self.steps[valid["read"]] = (valid["tool"], valid["station"], valid["dataset"])
        return chunk, kind

    def fits(self, chunk: bytes) -> bool:
        """Whether ``chunk`` may go out and still leave room to close the stream."""
        total = self.sent + len(chunk) + CLOSING_RESERVE_BYTES
        return len(chunk) <= MAX_EVENT_BYTES and total <= MAX_STREAM_BYTES

    def links(self, entries: Sequence[Any]) -> list[dict[str, Any]]:
        """§7's ``error.read``: well-formed entries for introduced ``rows`` reads, once each."""
        out: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("read"), str):
                continue
            read = entry["read"]
            step = self.steps.get(read)
            if (
                step is None
                or step[0] != "rows"
                or any(link["read"] == read for link in out)
                or (entry.get("station"), entry.get("dataset")) != step[1:]
                or not isinstance(entry.get("title"), str)
            ):
                continue
            out.append(
                {
                    "read": read,
                    "station": step[1],
                    "dataset": step[2],
                    "title": cut_utf16(entry["title"], MAX_TITLE_CHARS),
                }
            )
        return out


def _error(code: str, ctx: AskContext, guard: _Guard) -> bytes:
    return frame(
        {
            "type": "error",
            "code": code,
            "retryable": STREAM_CODES[code],
            "read": guard.links(ctx.answered_reads),
        }
    )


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
    end_at = ctx.ends_at = started + deadline
    events = answerer(ctx)
    pending: asyncio.Future[dict[str, Any]] | None = None
    guard = _Guard()
    steps = 0
    outcome = "unavailable"
    stopped_by = "stream_closed"  # until something else ends the stream
    try:
        # The first byte goes out as the stream opens (§9), before any event,
        # so nothing between here and the browser waits on the answerer.
        guard.sent += len(KEEPALIVE)
        yield KEEPALIVE
        while True:
            remaining = end_at - time.monotonic()
            if remaining <= 0:
                outcome, stopped_by = "timed_out", "deadline"
                break
            if pending is None:
                pending = asyncio.ensure_future(events.__anext__())
            done, _ = await asyncio.wait({pending}, timeout=min(keepalive, remaining))
            if not done:
                if end_at - time.monotonic() > 0:
                    # A few bytes every 15 s: far inside the closing reserve.
                    guard.sent += len(KEEPALIVE)
                    yield KEEPALIVE
                continue
            task, pending = pending, None
            try:
                event = task.result()
            except StopAsyncIteration:
                stopped_by = "answerer_ended"
                break
            except StreamStop as stop:
                outcome, stopped_by = stop.code, stop.reason
                break
            except asyncio.CancelledError:
                # The answerer cancelled itself, for example through a task of
                # its own. A cancellation of this stream arrives at
                # ``asyncio.wait`` above instead, and propagates.
                logger.warning("partner ask %s: answerer was cancelled", ctx.jti)
                stopped_by = "answerer_cancelled"
                break
            except Exception as exc:
                logger.warning("partner ask %s: answerer raised %s", ctx.jti, type(exc).__name__)
                stopped_by = f"answerer_raised:{type(exc).__name__}"
                break
            framed = guard.frame(event)
            if framed is None:
                logger.warning(
                    "partner ask %s: answerer gave an event the stream can't send", ctx.jti
                )
                stopped_by = "event_not_sendable"
                break
            chunk, kind = framed
            guard.sent += len(chunk)
            yield chunk
            if kind == "answer":
                outcome = "answer"
                break
            steps += 1
        # Stop the answerer before anything else goes out: a client slow to
        # take the closing events must not leave a read or a model call
        # running past the deadline, and ``error.read`` is final from here.
        await _close(events, pending)
        pending = None
        if outcome != "answer":
            yield _error(outcome, ctx, guard)
        yield frame({"type": "done"})
    finally:
        await _close(events, pending)
        if outcome != "answer":
            ctx.report["stop"] = log_detail(stopped_by)
        logger.info(
            "partner ask %s: stream ended %s after %d steps in %d ms%s",
            ctx.jti,
            outcome,
            steps,
            int((time.monotonic() - started) * 1000),
            "".join(f" {name}={value}" for name, value in ctx.report.items()),
        )
