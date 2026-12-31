# Copyright (c) 2026 John Carter. All rights reserved.
"""Channel's client for the partner's read-only address (#661, contract v1 §4).

One :class:`ReadClient` serves one question. It holds that question's
pass 2 and speaks plain JSON-RPC 2.0 to ``<issuer>/mcp/ask``: one
``tools/list`` to check the two tools still match §4, then at most
:data:`MAX_READS` ``tools/call`` reads (§9).

- **One request at a time.** Every request is made under one lock, so even
  a caller that overlaps calls can't make concurrent requests, which the
  partner answers with ``unavailable``.
- **Strict about form.** Anything that is not a JSON answer of the expected
  shape stops the stream (rules 1.4 and 1.5): a redirect, which is never
  followed, a timeout, a network error, an encoded or oversize body, the
  wrong content type, a faulty JSON-RPC envelope, or a JSON-RPC ``error``.
  A refusal (rule 1.3) stops it with ``ask_off`` when that is its code and
  with ``unavailable`` otherwise. ``WWW-Authenticate`` is never read, so a
  401 can't start a sign-in.
- **What comes back.** A read returns either the tool's
  ``structuredContent`` (§4.4: at most :data:`MAX_STRUCTURED_BYTES`,
  ``v == 1``) or one of the two tool errors §4.5 lets the model see. The
  text block is ignored. The full answer shapes of §4.1 and §4.2 are
  checked by the code that uses them, not here.
- **Logging (rule 1.6).** A log line holds the method, the tool, the read
  number, the HTTP status, the duration and an outcome code of Channel's
  own. Never pass 2, an argument, an answer, the partner's wording or an
  exception's text. A partner-chosen code that Channel doesn't know is
  logged as ``other``.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType, TracebackType
from typing import Any, Final, TypeVar

import httpx

from channel.logging_config import get_logger
from channel.partner_ask.errors import StreamStop

logger = get_logger(__name__)

READ_CALL_TIMEOUT_SECONDS = 20.0
MAX_READ_BODY_BYTES = 256 * 1024  # §4.4: the whole HTTP body
MAX_STRUCTURED_BYTES = 22_528  # §4.4: structuredContent, as compact UTF-8 JSON
MAX_READS = 12  # §9: tools/call per question
MAX_REQUEST_BYTES = 64 * 1024  # the partner answers a larger request with 413
MAX_FAULTS = 20

# The inputs Channel uses, with the JSON Schema ``type`` each must keep:
# - §4.1 ``station_map``: "``station``, string, optional"
# - §4.2 ``dataset_rows``: ``station`` "string, required"; ``id`` "string,
#   required"; ``where`` "list of {field, op, value}"; ``text`` "string";
#   ``columns`` "list of strings"; ``sort`` "list of strings"; ``limit``
#   "integer"; ``count_by`` "string"
# §4 gives none of them as nullable or as a choice of types, so each is
# compared with exactly one ``type`` string.
EXPECTED_INPUTS: Final[Mapping[str, Mapping[str, str]]] = MappingProxyType(
    {
        "station_map": MappingProxyType({"station": "string"}),
        "dataset_rows": MappingProxyType(
            {
                "station": "string",
                "id": "string",
                "where": "array",
                "text": "string",
                "columns": "array",
                "sort": "array",
                "limit": "integer",
                "count_by": "string",
            }
        ),
    }
)

# §4.5: the tool errors the model may see, and the ones that stop the stream.
_SHOWN_TOOL_ERRORS = frozenset({"validation_failed", "not_found"})
_STOPPING_TOOL_ERRORS = frozenset({"scope_missing", "internal"})
# §4: the refusals the read-only address may give.
_REFUSAL_CODES = frozenset({"pass_invalid", "ask_off", "too_many", "unavailable"})

_T = TypeVar("_T")


class ReadLimitReached(Exception):
    """A 13th ``tools/call`` on one question. Nothing was sent."""


@dataclass(frozen=True)
class Fault:
    """One fault of a ``validation_failed`` or ``not_found`` tool error.

    ``problem`` is the partner's wording. It may reach the model as marked
    data, and is never logged.
    """

    path: str
    problem: str


@dataclass(frozen=True)
class ToolError:
    """A tool error the model may see: ``validation_failed`` or ``not_found``."""

    code: str
    faults: tuple[Fault, ...]


@dataclass(frozen=True)
class ToolAnswer:
    """One read's answer. Exactly one of ``structured`` and ``error`` is set."""

    structured: dict[str, Any] | None
    error: ToolError | None


def _unavailable(reason: str) -> StreamStop:
    return StreamStop("unavailable", reason)


def _known(code: str, known: frozenset[str]) -> str:
    """``code`` if Channel knows it, else ``other``: an unknown code is partner wording."""
    return code if code in known else "other"


def _reject_constant(name: str) -> Any:
    raise ValueError(name)


def _parse_json(raw: bytes) -> Any:
    """Strict JSON: UTF-8, and no ``NaN`` or ``Infinity``."""
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        raise _unavailable("not_json") from None


def _compact_size(value: Any) -> int:
    try:
        encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except (UnicodeEncodeError, RecursionError):  # e.g. a lone surrogate from a \ud800 escape
        raise _unavailable("structured_not_utf8") from None
    return len(encoded)


def _encode_request(request_id: int, method: str, params: dict[str, Any]) -> bytes:
    message = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    try:
        body = json.dumps(
            message, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise _unavailable("request_not_json") from None
    if len(body) > MAX_REQUEST_BYTES:
        raise _unavailable("request_too_large")
    return body


def _media_type(content_type: str) -> str:
    return content_type.split(";", 1)[0].strip().lower()


def _refusal(raw: bytes) -> StreamStop:
    """A non-200 answer: a rule-1.3 refusal, or a malformed one."""
    try:
        body = _parse_json(raw)
    except StreamStop:
        return _unavailable("refusal_malformed")
    if not (
        isinstance(body, dict)
        and type(body.get("v")) is int
        and body["v"] == 1
        and isinstance(body.get("code"), str)
        and type(body.get("retryable")) is bool
    ):
        return _unavailable("refusal_malformed")
    code = body["code"]
    if code == "ask_off":
        return StreamStop("ask_off", "refused:ask_off")
    return _unavailable(f"refused:{_known(code, _REFUSAL_CODES)}")


def _result_of(status: int, content_type: str, raw: bytes, request_id: int) -> dict[str, Any]:
    """The ``result`` object of a JSON-RPC answer to ``request_id``, or a stop."""
    if 300 <= status < 400:
        raise _unavailable("redirect")
    if status != 200:
        raise _refusal(raw)
    if _media_type(content_type) != "application/json":
        raise _unavailable("content_type")
    message = _parse_json(raw)
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise _unavailable("envelope")
    answer_id = message.get("id")
    if type(answer_id) is not int or answer_id != request_id:
        raise _unavailable("envelope_id")
    if ("result" in message) == ("error" in message):
        raise _unavailable("envelope")
    if "error" in message:
        raise _unavailable("rpc_error")
    result = message["result"]
    if not isinstance(result, dict):
        raise _unavailable("envelope")
    return result


def _check_inputs(tool: str, schema: Any, expected: Mapping[str, str]) -> None:
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        raise _unavailable(f"schema_malformed:{tool}")
    properties = schema["properties"]
    for name, json_type in expected.items():
        prop = properties.get(name)
        if not isinstance(prop, dict) or prop.get("type") != json_type:
            raise _unavailable(f"input_mismatch:{tool}.{name}")
    required = schema.get("required", [])
    if not isinstance(required, list) or not all(isinstance(name, str) for name in required):
        raise _unavailable(f"schema_malformed:{tool}")
    if any(name not in expected for name in required):
        # Channel would never send it. Its name is the partner's, so not logged.
        raise _unavailable(f"unknown_required:{tool}")


def _check_tools(result: dict[str, Any]) -> None:
    """§4: both tools are listed, with every input Channel uses, typed as §4 says.

    Other tools, added optional inputs, descriptions, ``maxItems`` and
    ``maxLength`` are never checked or kept.
    """
    tools = result.get("tools")
    if not isinstance(tools, list):
        raise _unavailable("tools_malformed")
    found: dict[str, dict[str, Any]] = {}
    for tool in tools:
        # An entry that isn't an object named as one of the two can't be
        # either of them, so it is one of the other tools, which are ignored.
        name = tool.get("name") if isinstance(tool, dict) else None
        if not (isinstance(name, str) and name in EXPECTED_INPUTS):
            continue
        if name in found:
            raise _unavailable(f"tool_repeated:{name}")
        found[name] = tool
    for name, expected in EXPECTED_INPUTS.items():
        if name not in found:
            raise _unavailable(f"tool_missing:{name}")
        _check_inputs(name, found[name].get("inputSchema"), expected)


def _faults(raw: Any) -> tuple[Fault, ...]:
    """Well-formed faults only, at most :data:`MAX_FAULTS`."""
    faults: list[Fault] = []
    for item in raw if isinstance(raw, list) else []:
        if (
            isinstance(item, dict)
            and isinstance(item.get("path"), str)
            and isinstance(item.get("problem"), str)
        ):
            faults.append(Fault(path=item["path"], problem=item["problem"]))
            if len(faults) == MAX_FAULTS:
                break
    return tuple(faults)


def _tool_error(structured: dict[str, Any]) -> ToolError:
    """§4.5. The ``message`` and ``fix`` are the partner's wording and are dropped."""
    error = structured.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    if not isinstance(error, dict) or not isinstance(code, str):
        raise _unavailable("tool_error_malformed")
    if code not in _SHOWN_TOOL_ERRORS:
        raise _unavailable(f"tool_error:{_known(code, _STOPPING_TOOL_ERRORS)}")
    return ToolError(code=code, faults=_faults(error.get("faults")))


def _tool_answer(result: dict[str, Any]) -> ToolAnswer:
    is_error = result.get("isError", False)
    if type(is_error) is not bool:
        raise _unavailable("is_error_malformed")
    structured = result.get("structuredContent")
    if not isinstance(structured, dict):
        raise _unavailable("structured_missing")
    if _compact_size(structured) > MAX_STRUCTURED_BYTES:
        raise _unavailable("structured_too_large")
    if is_error:
        return ToolAnswer(structured=None, error=_tool_error(structured))
    if type(structured.get("v")) is not int or structured["v"] != 1:
        raise _unavailable("version")
    return ToolAnswer(structured=structured, error=None)


def _outcome(value: object) -> str:
    if isinstance(value, ToolAnswer):
        return "answer" if value.error is None else f"tool_error:{value.error.code}"
    return "ok"


class ReadClient:
    """One question's client for ``<issuer>/mcp/ask``, holding its pass 2.

    Use as ``async with ReadClient(...) as client``; leaving closes the
    connection pool. The address comes from Channel's private settings,
    never from a request (rule 1.2).
    """

    def __init__(
        self,
        mcp_url: str,
        pass2: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = READ_CALL_TIMEOUT_SECONDS,
    ) -> None:
        self._url = mcp_url
        self._headers = {
            "Authorization": f"Bearer {pass2}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Accept-Encoding": "identity",
        }
        self._timeout = timeout
        self._http = httpx.AsyncClient(timeout=timeout, follow_redirects=False, transport=transport)
        self._lock = asyncio.Lock()
        self._next_id = 1
        self._reads = 0
        self._listed = False

    def __repr__(self) -> str:
        return f"ReadClient(reads_made={self._reads})"

    async def __aenter__(self) -> ReadClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    @property
    def reads_made(self) -> int:
        """``tools/call`` requests sent so far, failed ones included."""
        return self._reads

    async def list_tools(self) -> None:
        """Check the two tools against §4, or raise :class:`StreamStop`. Once per client."""
        if self._listed:
            raise RuntimeError("tools/list is sent at most once per client")
        self._listed = True
        async with self._lock:
            await self._exchange("tools/list", {}, tool="-", is_read=False, handle=_check_tools)

    async def call(self, tool: str, arguments: dict[str, Any]) -> ToolAnswer:
        """One read: ``tools/call`` of ``station_map`` or ``dataset_rows``.

        Raises :class:`ReadLimitReached`, before sending anything, once
        :data:`MAX_READS` reads have been made, and :class:`StreamStop` when
        the read fails in a way that ends the question.
        """
        if tool not in EXPECTED_INPUTS:
            raise ValueError("only station_map and dataset_rows are read")
        async with self._lock:
            if self._reads >= MAX_READS:
                self._log(
                    logger.info, "tools/call", tool, "-", None, time.monotonic(), "read_limit"
                )
                raise ReadLimitReached(f"at most {MAX_READS} reads per question")
            return await self._exchange(
                "tools/call",
                {"name": tool, "arguments": arguments},
                tool=tool,
                is_read=True,
                handle=_tool_answer,
            )

    async def _exchange(
        self,
        method: str,
        params: dict[str, Any],
        *,
        tool: str,
        is_read: bool,
        handle: Callable[[dict[str, Any]], _T],
    ) -> _T:
        """One request and its checked answer, logged once. The caller holds the lock."""
        started = time.monotonic()
        status: int | None = None
        read = "-"
        try:
            request_id = self._next_id
            body = _encode_request(request_id, method, params)
            self._next_id += 1
            if is_read:
                self._reads += 1
                read = str(self._reads)
            status, content_type, raw = await self._post(body)
            value = handle(_result_of(status, content_type, raw, request_id))
        except StreamStop as stop:
            self._log(
                logger.warning, method, tool, read, status, started, f"{stop.code}:{stop.reason}"
            )
            raise
        self._log(logger.info, method, tool, read, status, started, _outcome(value))
        return value

    async def _post(self, body: bytes) -> tuple[int, str, bytes]:
        """One deadline over the whole request, since httpx's own applies per read."""
        try:
            return await asyncio.wait_for(self._send(body), self._timeout)
        except asyncio.TimeoutError:
            raise _unavailable("timeout") from None

    async def _send(self, body: bytes) -> tuple[int, str, bytes]:
        raw = bytearray()
        try:
            async with self._http.stream(
                "POST", self._url, content=body, headers=self._headers
            ) as resp:
                status = resp.status_code
                content_type = resp.headers.get("content-type", "")
                if 300 <= status < 400:
                    return status, content_type, b""
                if resp.headers.get("content-encoding", "identity").strip().lower() != "identity":
                    raise _unavailable("encoded")
                async for chunk in resp.aiter_bytes():  # identity only, so these are the raw bytes
                    raw.extend(chunk)
                    if len(raw) > MAX_READ_BODY_BYTES:
                        raise _unavailable("too_large")
        except httpx.HTTPError as exc:
            raise _unavailable(f"network:{type(exc).__name__}") from None
        return status, content_type, bytes(raw)

    @staticmethod
    def _log(
        level: Callable[..., None],
        method: str,
        tool: str,
        read: str,
        status: int | None,
        started: float,
        outcome: str,
    ) -> None:
        level(
            "partner ask read: method=%s tool=%s call=%s status=%s outcome=%s duration_ms=%d",
            method,
            tool,
            read,
            "-" if status is None else status,
            outcome,
            int((time.monotonic() - started) * 1000),
        )
