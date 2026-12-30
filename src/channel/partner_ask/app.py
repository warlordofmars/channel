# Copyright (c) 2026 John Carter. All rights reserved.
"""The partner ask route: ``POST /api/ask`` in its own function (#661, ADR-0012 §4).

The partner's browser sends one question with pass 1. This app:

1. checks the request (contract v1 §6)
2. checks that the path is on
3. checks pass 1 (#655)
4. applies the per-person backstop (§9)
5. swaps pass 1 for pass 2 at the partner (§3)
6. opens the event stream (§7)

Refusals before the stream opens follow §8's order and are ordinary JSON
answers. Everything after that is an ``error`` event in the stream.

It is a separate ASGI app from the chat API, served by the ``AskFunction``
Lambda through its own CloudFront behaviour. It has no access to
Channel's table, JWT secret, attachments or MCP-token key.

**CORS belongs to this app** (§6, ADR-0012 §6). Every answer, the
preflight and refusals included, carries ``Vary: Origin`` and
``Cache-Control: no-store``. When the request's ``Origin`` is exactly the
settings' ``app_origin``, the answer also carries exactly one
``Access-Control-Allow-Origin``, and never ``Access-Control-Allow-Credentials``.
The function's URL has no CORS settings of its own, so nothing else adds
a second header.

**It never answers 404 or 403 to the partner** (§8): CloudFront would
replace either with the site's home page and a 200. The 403 here is only
for requests that skipped CloudFront, which carry no valid
``X-Origin-Verify``.

**Logging** (rule 1.6): log lines hold the pass ``jti``, codes, counts and
times. No pass, secret, question, turn, ``sub`` or exception text.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import secrets
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from channel.logging_config import configure_logging, get_logger
from channel.partner_ask.errors import (
    ASK_OFF,
    PASS_INVALID,
    UNAVAILABLE,
    Refusal,
    Refused,
    StreamStop,
    too_many,
)
from channel.partner_ask.pass_check import (
    KeySetUnavailable,
    PartnerKeySet,
    PassInvalid,
    verify_partner_pass,
)
from channel.partner_ask.read_client import ReadClient
from channel.partner_ask.request import MAX_BODY_BYTES, AskRequest, parse_ask_request
from channel.partner_ask.settings import PartnerSettings, load_partner_state
from channel.partner_ask.stream import Answerer, AskContext, event_stream
from channel.partner_ask.swap import SwapResult, swap_pass
from channel.rate_limit import FixedWindowRateLimiter
from channel.startup import PLACEHOLDER_VALUE

configure_logging("channel")
logger = get_logger(__name__)

ASK_PATH = "/api/ask"
# §9: the stream opens within 15 seconds of the request, or it ends unavailable.
FIRST_BYTE_SECONDS = 15.0
# §9: six questions a minute per person, in each running copy.
BACKSTOP_LIMIT = 6
BACKSTOP_WINDOW_SECONDS = 60.0
_ORIGIN_SECRET_TTL_SECONDS = 60.0

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

# Indirection so tests can move time without sleeping.
_clock: Callable[[], float] = time.monotonic


def _ssm_param(name: str) -> str:  # pragma: no cover - AWS boundary, stubbed in tests
    import boto3

    resp = boto3.client("ssm").get_parameter(Name=name, WithDecryption=False)
    return str(resp["Parameter"]["Value"])


async def stand_in_answerer(ctx: AskContext) -> AsyncIterator[dict[str, Any]]:
    """Until CH-5 (#662): prove pass 2 and the tools, then say it can't answer.

    ``tools/list`` runs for real, so a dev test between the two apps
    checks the swap, pass 2 and the partner's tool shapes before any model
    is involved. The route ships turned off, so only such tests reach this.
    """
    await ctx.reads.list_tools()
    raise StreamStop("not_supported", "the ask agent is not built yet")
    yield {}  # pragma: no cover - makes this an async generator


_answerer: Answerer = stand_in_answerer


class _State:
    """Per-process state, rebuilt by :func:`_reset_state` in tests."""

    def __init__(self) -> None:
        self.keysets: dict[str, PartnerKeySet] = {}
        self.limiter = FixedWindowRateLimiter(
            limit=BACKSTOP_LIMIT, window_seconds=BACKSTOP_WINDOW_SECONDS
        )
        # A process-local key, so the limiter's keys never hold a ``sub``.
        self.salt = secrets.token_bytes(32)
        self.origin_secret: tuple[float, str | None] | None = None


_state = _State()


def _reset_state() -> None:
    """Forget the key sets, the backstop and the cached secret. Tests only."""
    global _state
    _state = _State()


def _keyset(settings: PartnerSettings) -> PartnerKeySet:
    keyset = _state.keysets.get(settings.jwks_url)
    if keyset is None:
        keyset = PartnerKeySet(settings.jwks_url)
        _state.keysets[settings.jwks_url] = keyset
    return keyset


class _OriginSecretUnreadable(Exception):
    pass


def _expected_origin_secret() -> str | None:
    """The ``X-Origin-Verify`` value CloudFront sends, or ``None`` when unconfigured.

    Unlike the chat API's check, an unreadable parameter fails closed: it
    raises rather than disabling the check.
    """
    if direct := os.environ.get("CHANNEL_ORIGIN_VERIFY_SECRET"):
        return direct
    param = os.environ.get("CHANNEL_ORIGIN_VERIFY_PARAM")
    if not param:
        return None
    now = _clock()
    cached = _state.origin_secret
    if cached is not None and now - cached[0] < _ORIGIN_SECRET_TTL_SECONDS:
        return cached[1]
    try:
        value = _ssm_param(param)
    except Exception as exc:
        logger.warning("partner ask: origin secret unreadable (%s)", type(exc).__name__)
        raise _OriginSecretUnreadable from None
    _state.origin_secret = (now, value)
    return value


def _base_headers(request: Request, app_origin: str | None) -> dict[str, str]:
    headers = {"Vary": "Origin", "Cache-Control": "no-store"}
    if app_origin is not None and request.headers.get("origin") == app_origin:
        headers["Access-Control-Allow-Origin"] = app_origin
    return headers


def _refuse(refusal: Refusal, headers: dict[str, str]) -> JSONResponse:
    return JSONResponse(status_code=refusal.status, content=refusal.body(), headers=headers)


def _forbidden() -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": "Forbidden"})


def _origin_check(request: Request) -> Refusal | bool:
    """``True`` to go on, ``False`` for a 403, or a refusal when the check can't run."""
    try:
        expected = _expected_origin_secret()
    except _OriginSecretUnreadable:
        return UNAVAILABLE
    if expected is None:
        return True
    if expected == PLACEHOLDER_VALUE:
        return UNAVAILABLE
    presented = request.headers.get("x-origin-verify", "")
    return hmac.compare_digest(presented.encode(), expected.encode())


@app.options(ASK_PATH)
async def preflight(request: Request) -> Response:
    check = _origin_check(request)
    if check is False:
        return _forbidden()
    headers = _base_headers(request, load_partner_state().app_origin)
    if "Access-Control-Allow-Origin" in headers:
        headers["Access-Control-Allow-Methods"] = "POST"
        headers["Access-Control-Allow-Headers"] = "content-type"
        headers["Access-Control-Max-Age"] = "600"
    return Response(status_code=204, headers=headers)


async def _read_body(request: Request) -> bytes:
    """The body, read no further than one byte past the size limit."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        chunks.append(chunk)
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            break
    return b"".join(chunks)


def _backstop_key(sub: str) -> str:
    return hmac.new(_state.salt, sub.encode(), hashlib.sha256).hexdigest()


async def _before_stream(request: Request) -> tuple[AskRequest, str, SwapResult, PartnerSettings]:
    """Run §8's checks in order. Returns what the stream needs, or raises Refused."""
    ask = parse_ask_request(await _read_body(request))
    settings = load_partner_state().settings
    if settings is None:
        raise Refused(ASK_OFF, "settings are off")
    try:
        claims = await verify_partner_pass(ask.pass_token, settings, _keyset(settings))
    except PassInvalid as invalid:
        raise Refused(PASS_INVALID, f"pass refused: {invalid.reason}") from None
    except KeySetUnavailable:
        raise Refused(UNAVAILABLE, "key set unavailable") from None
    decision = _state.limiter.check(_backstop_key(claims.sub))
    if not decision.allowed:
        raise Refused(too_many(decision.retry_after_seconds), f"backstop for {claims.jti}")
    swap = await swap_pass(ask.pass_token, settings)
    return ask, claims.jti, swap, settings


async def _stream(
    ask: AskRequest, jti: str, swap: SwapResult, settings: PartnerSettings
) -> AsyncIterator[bytes]:
    async with ReadClient(settings.mcp_url, swap.token) as reads:
        ctx = AskContext(request=ask, jti=jti, swap=swap, reads=reads)
        async for chunk in event_stream(_answerer, ctx):
            yield chunk


@app.post(ASK_PATH)
async def ask(request: Request) -> Response:
    started = _clock()
    check = _origin_check(request)
    if check is False:
        return _forbidden()
    headers = _base_headers(request, load_partner_state().app_origin)
    if isinstance(check, Refusal):
        return _refuse(check, headers)
    try:
        ask_req, jti, swap, settings = await asyncio.wait_for(
            _before_stream(request), timeout=FIRST_BYTE_SECONDS
        )
    except Refused as refused:
        logger.info(
            "partner ask refused %s (%s) in %d ms",
            refused.refusal.code,
            refused.reason,
            int((_clock() - started) * 1000),
        )
        return _refuse(refused.refusal, headers)
    except asyncio.TimeoutError:
        logger.warning("partner ask refused unavailable (no first byte in time)")
        return _refuse(UNAVAILABLE, headers)
    except Exception as exc:
        logger.warning("partner ask refused unavailable (%s)", type(exc).__name__)
        return _refuse(UNAVAILABLE, headers)
    logger.info("partner ask %s: stream opening after %d ms", jti, int((_clock() - started) * 1000))
    return StreamingResponse(
        _stream(ask_req, jti, swap, settings),
        media_type="text/event-stream; charset=utf-8",
        headers=headers,
    )
