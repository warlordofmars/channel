# Copyright (c) 2026 John Carter. All rights reserved.
"""Unit tests for ``channel.partner_ask.read_client`` (#661, contract v1 §4).

The partner's read-only address is served by an ``httpx.MockTransport``,
so the real request, deadline, size cap and answer checks run end to end.
Every address, station, table and value is made up.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from channel.partner_ask import read_client as rc
from channel.partner_ask.errors import StreamStop

MCP_URL = "https://partner.example.test/mcp/ask"
PASS2 = "pass-two-SECRET-never-logged"
ARG_VALUE = "argument-value-never-logged"
ANSWER_VALUE = "answer-value-never-logged"
PARTNER_MESSAGE = "partner-message-never-logged"
PARTNER_FIX = "partner-fix-never-logged"
PARTNER_PROBLEM = "partner-problem-never-logged"
NETWORK_DETAIL = "network-detail-never-logged"
NEVER_LOGGED = (
    PASS2,
    ARG_VALUE,
    ANSWER_VALUE,
    PARTNER_MESSAGE,
    PARTNER_FIX,
    PARTNER_PROBLEM,
    NETWORK_DETAIL,
)

ROWS_ARGS: dict[str, Any] = {"station": "station-a", "id": "table-a"}

# Section 4.1 and 4.2's inputs, written out here rather than read from the
# module, so a wrong constant there fails a test here.
SECTION_4_INPUTS: dict[str, dict[str, str]] = {
    "station_map": {"station": "string"},
    "dataset_rows": {
        "station": "string",
        "id": "string",
        "where": "array",
        "text": "string",
        "columns": "array",
        "sort": "array",
        "limit": "integer",
        "count_by": "string",
    },
}

_ABSENT = object()

Answer = httpx.Response | Callable[[httpx.Request], Any]


# --- the partner, served from a queue of answers -----------------------------


class _Partner:
    """Answers each request with the next queued answer, recording the requests."""

    def __init__(self, *answers: Answer) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> Any:
        self.requests.append(request)
        answer = self.answers.pop(0)
        return answer(request) if callable(answer) else answer

    def client(self, **kwargs: Any) -> rc.ReadClient:
        return rc.ReadClient(MCP_URL, PASS2, transport=httpx.MockTransport(self), **kwargs)


def _request_id(request: httpx.Request) -> Any:
    return json.loads(request.content)["id"]


def _reply(**fields: Any) -> Callable[[httpx.Request], httpx.Response]:
    """A JSON-RPC answer echoing the request's id."""

    def _answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": _request_id(request), **fields})

    return _answer


def _tools() -> list[dict[str, Any]]:
    """A ``tools/list`` that matches §4.1 and §4.2 the way the partner writes it."""
    return [
        {
            "name": "station_map",
            "description": "the partner's own wording",
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"station": {"type": "string", "default": None}},
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "dataset_rows",
            "description": "the partner's own wording",
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "station": {"type": "string"},
                    "id": {"type": "string"},
                    "where": {
                        "type": "array",
                        "maxItems": 10,
                        "default": None,
                        "items": {
                            "type": "object",
                            "properties": {
                                "field": {"type": "string"},
                                "op": {"type": "string", "enum": ["=", "!="]},
                                "value": {},
                            },
                            "required": ["field", "op", "value"],
                        },
                    },
                    "text": {"type": "string", "maxLength": 200, "default": None},
                    "columns": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "sort": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                    "count_by": {"type": "string"},
                },
                "required": ["station", "id"],
            },
            "annotations": {"readOnlyHint": True},
        },
    ]


def _tool(tools: list[dict[str, Any]], name: str) -> dict[str, Any]:
    return next(tool for tool in tools if tool["name"] == name)


def _listed(tools: Any = _ABSENT) -> Callable[[httpx.Request], httpx.Response]:
    return _reply(result={"tools": _tools() if tools is _ABSENT else tools})


def _structured(**extra: Any) -> dict[str, Any]:
    return {
        "v": 1,
        "now": "2027-01-04T09:30:00-05:00",
        "today": "2027-01-04",
        "weekday": "Monday",
        "time_zone": "Etc/UTC",
        **extra,
    }


def _tool_result(
    structured: Any = _ABSENT, *, is_error: Any = _ABSENT, text: str | None = None
) -> dict[str, Any]:
    body = _structured() if structured is _ABSENT else structured
    result: dict[str, Any] = {
        "content": [{"type": "text", "text": json.dumps(body) if text is None else text}],
        "structuredContent": body,
    }
    if is_error is not _ABSENT:
        result["isError"] = is_error
    return result


def _answered(structured: Any = _ABSENT, **kwargs: Any) -> Callable[[httpx.Request], Any]:
    return _reply(result=_tool_result(structured, **kwargs))


def _fault(n: int = 0) -> dict[str, str]:
    return {"path": f"where[{n}].field", "problem": f"{PARTNER_PROBLEM} {n}"}


def _tool_error(code: Any, *, faults: Any = _ABSENT) -> Callable[[httpx.Request], Any]:
    error: dict[str, Any] = {"code": code, "message": PARTNER_MESSAGE, "fix": PARTNER_FIX}
    error["faults"] = [_fault()] if faults is _ABSENT else faults
    if faults is None:
        del error["faults"]
    return _answered({"error": error}, is_error=True)


async def _call_once(*answers: Answer, **kwargs: Any) -> tuple[rc.ToolAnswer, _Partner]:
    """One ``dataset_rows`` read on a fresh client, so its request id is 1."""
    partner = _Partner(*answers)
    async with partner.client(**kwargs) as client:
        return await client.call("dataset_rows", dict(ROWS_ARGS)), partner


async def _stopped(*answers: Answer, **kwargs: Any) -> StreamStop:
    with pytest.raises(StreamStop) as info:
        await _call_once(*answers, **kwargs)
    return info.value


async def _list_stopped(tools: Any) -> StreamStop:
    partner = _Partner(_listed(tools))
    async with partner.client() as client:
        with pytest.raises(StreamStop) as info:
            await client.list_tools()
    return info.value


def _envelope_bytes(result: Any, request_id: int = 1) -> bytes:
    return json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}).encode()


# --- the request -------------------------------------------------------------


async def test_every_request_is_one_compact_json_rpc_post_with_the_contract_headers() -> None:
    partner = _Partner(_listed(), _answered(), _answered())
    async with partner.client() as client:
        await client.list_tools()
        await client.call("dataset_rows", {**ROWS_ARGS, "text": "café"})
        await client.call("station_map", {})
    for request in partner.requests:
        assert request.method == "POST"
        assert str(request.url) == MCP_URL
        assert request.headers["authorization"] == f"Bearer {PASS2}"
        assert request.headers["content-type"] == "application/json"
        assert request.headers["accept"] == "application/json, text/event-stream"
        assert request.headers["accept-encoding"] == "identity"
    assert [r.content for r in partner.requests] == [
        b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}',
        '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"dataset_rows",'
        '"arguments":{"station":"station-a","id":"table-a","text":"café"}}}'.encode(),
        b'{"jsonrpc":"2.0","id":3,"method":"tools/call",'
        b'"params":{"name":"station_map","arguments":{}}}',
    ]


async def test_calls_never_overlap_even_when_the_caller_overlaps_them() -> None:
    events: list[str] = []

    async def _handler(request: httpx.Request) -> httpx.Response:
        request_id = _request_id(request)
        events.append(f"enter {request_id}")
        await asyncio.sleep(0.02)
        events.append(f"exit {request_id}")
        return _answered()(request)

    async with rc.ReadClient(MCP_URL, PASS2, transport=httpx.MockTransport(_handler)) as client:
        await asyncio.gather(
            client.call("dataset_rows", dict(ROWS_ARGS)),
            client.call("station_map", {}),
            client.call("dataset_rows", dict(ROWS_ARGS)),
        )
    assert events == ["enter 1", "exit 1", "enter 2", "exit 2", "enter 3", "exit 3"]


async def test_a_redirect_is_never_followed() -> None:
    redirect = httpx.Response(302, headers={"location": "https://elsewhere.example.test/mcp/ask"})
    partner = _Partner(redirect, _answered())
    async with partner.client() as client:
        with pytest.raises(StreamStop) as info:
            await client.call("dataset_rows", dict(ROWS_ARGS))
    assert info.value.code == "unavailable"
    assert len(partner.requests) == 1


async def test_a_redirect_carrying_ask_off_is_still_unavailable() -> None:
    body = {"v": 1, "code": "ask_off", "retryable": False}
    stop = await _stopped(httpx.Response(307, json=body, headers={"location": "/elsewhere"}))
    assert stop.code == "unavailable"


async def test_the_client_closes_its_connection_pool_on_exit() -> None:
    async with _Partner().client() as client:
        pass
    assert client._http.is_closed


def test_the_repr_never_shows_the_pass_or_the_address() -> None:
    client = _Partner().client()
    assert PASS2 not in repr(client)
    assert MCP_URL not in repr(client)
    assert "reads_made=0" in repr(client)


@pytest.mark.parametrize(
    "arguments",
    [{"limit": float("nan")}, {"station": object()}, {"text": "x" * (64 * 1024)}],
    ids=["nan", "not_json", "over_64_kb"],
)
async def test_arguments_that_cannot_be_sent_stop_before_anything_is_sent(
    arguments: dict[str, Any],
) -> None:
    partner = _Partner()
    async with partner.client() as client:
        with pytest.raises(StreamStop) as info:
            await client.call("dataset_rows", {**ROWS_ARGS, **arguments})
        assert client.reads_made == 0
    assert info.value.code == "unavailable"
    assert partner.requests == []


async def test_only_the_two_read_tools_can_be_called() -> None:
    partner = _Partner()
    async with partner.client() as client:
        with pytest.raises(ValueError):
            await client.call("dataset_put", dict(ROWS_ARGS))
        assert client.reads_made == 0
    assert partner.requests == []


# --- tools/list ----------------------------------------------------------------


def test_the_expected_inputs_are_section_4s() -> None:
    as_built = {tool: dict(inputs) for tool, inputs in rc.EXPECTED_INPUTS.items()}
    assert as_built == SECTION_4_INPUTS


async def test_a_matching_tool_list_is_accepted() -> None:
    partner = _Partner(_listed())
    async with partner.client() as client:
        assert await client.list_tools() is None
        assert client.reads_made == 0


async def test_tools_list_is_sent_at_most_once() -> None:
    partner = _Partner(_listed(), _listed())
    async with partner.client() as client:
        await client.list_tools()
        with pytest.raises(RuntimeError):
            await client.list_tools()
    assert len(partner.requests) == 1


async def test_tools_list_is_not_sent_again_after_a_failure() -> None:
    partner = _Partner(_listed([]), _listed())
    async with partner.client() as client:
        with pytest.raises(StreamStop):
            await client.list_tools()
        with pytest.raises(RuntimeError):
            await client.list_tools()
    assert len(partner.requests) == 1


@pytest.mark.parametrize("missing", ["station_map", "dataset_rows"])
async def test_a_missing_tool_is_unavailable(missing: str) -> None:
    tools = [tool for tool in _tools() if tool["name"] != missing]
    stop = await _list_stopped(tools)
    assert stop.code == "unavailable"
    assert missing in stop.reason


_EVERY_INPUT = [(tool, name) for tool, inputs in SECTION_4_INPUTS.items() for name in inputs]
_OTHER_TYPE = {"string": "number", "array": "object", "integer": "number"}


@pytest.mark.parametrize(("tool", "name"), _EVERY_INPUT)
async def test_a_missing_input_is_unavailable(tool: str, name: str) -> None:
    tools = _tools()
    del _tool(tools, tool)["inputSchema"]["properties"][name]
    stop = await _list_stopped(tools)
    assert stop.code == "unavailable"
    assert f"{tool}.{name}" in stop.reason


@pytest.mark.parametrize(("tool", "name"), _EVERY_INPUT)
async def test_a_retyped_input_is_unavailable(tool: str, name: str) -> None:
    tools = _tools()
    prop = _tool(tools, tool)["inputSchema"]["properties"][name]
    prop["type"] = _OTHER_TYPE[SECTION_4_INPUTS[tool][name]]
    assert (await _list_stopped(tools)).code == "unavailable"


@pytest.mark.parametrize(
    "schema",
    [
        {"type": ["string", "null"]},
        {"type": ["string"]},
        {"anyOf": [{"type": "string"}, {"type": "null"}]},
        {"description": "no type at all"},
        "string",
        None,
    ],
    ids=["nullable_list", "one_item_list", "any_of", "no_type", "not_an_object", "null"],
)
async def test_a_type_is_compared_exactly_as_section_4_writes_it(schema: Any) -> None:
    tools = _tools()
    _tool(tools, "dataset_rows")["inputSchema"]["properties"]["text"] = schema
    assert (await _list_stopped(tools)).code == "unavailable"


async def test_added_optional_inputs_other_tools_and_wording_changes_are_fine() -> None:
    tools = _tools()
    rows = _tool(tools, "dataset_rows")
    rows["description"] = "entirely new wording"
    rows["inputSchema"]["properties"]["page"] = {"type": "integer"}
    rows["inputSchema"]["properties"]["sort"]["maxItems"] = 5
    rows["inputSchema"]["properties"]["text"]["maxLength"] = 500
    rows["inputSchema"]["properties"]["where"]["description"] = "new"
    tools.append(
        {
            "name": "dataset_peek",
            "inputSchema": {"type": "object", "properties": {}, "required": ["x"]},
        }
    )
    odd_entries: list[Any] = ["not an object", {"name": ["unhashable"]}, {"no": "name"}]
    partner = _Partner(_listed([*tools, *odd_entries]))
    async with partner.client() as client:
        await client.list_tools()


async def test_an_unknown_required_input_is_unavailable() -> None:
    tools = _tools()
    schema = _tool(tools, "dataset_rows")["inputSchema"]
    schema["properties"]["page"] = {"type": "integer"}
    schema["required"] = ["station", "id", "page"]
    stop = await _list_stopped(tools)
    assert stop.code == "unavailable"
    assert "page" not in stop.reason  # the partner's own input name is its wording


async def test_a_second_tool_of_the_same_name_is_unavailable() -> None:
    tools = _tools()
    tools.append(_tool(_tools(), "station_map"))
    assert (await _list_stopped(tools)).code == "unavailable"


@pytest.mark.parametrize(
    "change",
    [
        lambda schema: schema.pop("properties"),
        lambda schema: schema.update(properties=["station", "id"]),
        lambda schema: schema.update(required="station"),
        lambda schema: schema.update(required=["station", 7]),
        lambda schema: schema.update(required=None),
    ],
    ids=[
        "no_properties",
        "properties_a_list",
        "required_a_string",
        "required_non_string",
        "required_null",
    ],
)
async def test_a_malformed_input_schema_is_unavailable(
    change: Callable[[dict[str, Any]], Any],
) -> None:
    tools = _tools()
    change(_tool(tools, "dataset_rows")["inputSchema"])
    assert (await _list_stopped(tools)).code == "unavailable"


@pytest.mark.parametrize("schema", [_ABSENT, None, "object", []])
async def test_a_missing_or_malformed_input_schema_is_unavailable(schema: Any) -> None:
    tools = _tools()
    rows = _tool(tools, "dataset_rows")
    if schema is _ABSENT:
        del rows["inputSchema"]
    else:
        rows["inputSchema"] = schema
    assert (await _list_stopped(tools)).code == "unavailable"


@pytest.mark.parametrize("tools", [_ABSENT, None, {"station_map": {}}, "station_map"])
async def test_a_result_without_a_tool_list_is_unavailable(tools: Any) -> None:
    result = {} if tools is _ABSENT else {"tools": tools}
    partner = _Partner(_reply(result=result))
    async with partner.client() as client:
        with pytest.raises(StreamStop) as info:
            await client.list_tools()
    assert info.value.code == "unavailable"


# --- the read limit ------------------------------------------------------------


async def test_the_thirteenth_read_is_refused_before_anything_is_sent() -> None:
    partner = _Partner(_listed(), *[_answered() for _ in range(rc.MAX_READS)])
    async with partner.client() as client:
        await client.list_tools()
        for n in range(rc.MAX_READS):
            await client.call("dataset_rows" if n % 2 else "station_map", dict(ROWS_ARGS))
            assert client.reads_made == n + 1
        with pytest.raises(rc.ReadLimitReached):
            await client.call("station_map", {})
        assert client.reads_made == rc.MAX_READS
    assert rc.MAX_READS == 12
    assert len(partner.requests) == 1 + rc.MAX_READS  # tools/list is not a read


async def test_a_failed_read_still_counts() -> None:
    partner = _Partner(httpx.Response(503, content=b"down"), _answered())
    async with partner.client() as client:
        with pytest.raises(StreamStop):
            await client.call("dataset_rows", dict(ROWS_ARGS))
        assert client.reads_made == 1


# --- refusals ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "code", "expected"),
    [
        (503, "ask_off", "ask_off"),
        (401, "pass_invalid", "unavailable"),
        (429, "too_many", "unavailable"),
        (503, "unavailable", "unavailable"),
        (503, "something_new", "unavailable"),
    ],
)
async def test_refusals_map_to_stream_codes(status: int, code: str, expected: str) -> None:
    body = {"v": 1, "code": code, "retryable": code != "ask_off", "note": "extra is ignored"}
    stop = await _stopped(httpx.Response(status, json=body))
    assert stop.code == expected


async def test_a_401_never_starts_a_sign_in() -> None:
    challenge = (
        'Bearer error="invalid_token", '
        'resource_metadata="https://partner.example.test/.well-known/oauth-protected-resource"'
    )
    refusal = httpx.Response(
        401,
        json={"v": 1, "code": "pass_invalid", "retryable": True},
        headers={"www-authenticate": challenge},
    )
    partner = _Partner(refusal, _answered())
    async with partner.client() as client:
        with pytest.raises(StreamStop) as info:
            await client.call("dataset_rows", dict(ROWS_ARGS))
    assert info.value.code == "unavailable"
    assert len(partner.requests) == 1


@pytest.mark.parametrize(
    "body",
    [
        b"<html>blocked</html>",
        b"",
        b'["ask_off"]',
        b'{"code":"ask_off","retryable":false}',
        b'{"v":true,"code":"ask_off","retryable":false}',
        b'{"v":"1","code":"ask_off","retryable":false}',
        b'{"v":2,"code":"ask_off","retryable":false}',
        b'{"v":1.0,"code":"ask_off","retryable":false}',
        b'{"v":1,"code":7,"retryable":false}',
        b'{"v":1,"retryable":false}',
        b'{"v":1,"code":"ask_off"}',
        b'{"v":1,"code":"ask_off","retryable":"false"}',
        b'{"v":1,"code":"ask_off","retryable":0}',
    ],
)
async def test_a_malformed_refusal_is_unavailable_never_ask_off(body: bytes) -> None:
    stop = await _stopped(httpx.Response(503, content=body))
    assert stop.code == "unavailable"


# --- the JSON-RPC envelope -----------------------------------------------------

_RESULT = _tool_result()
_JSON = {"content-type": "application/json"}


@pytest.mark.parametrize(
    "message",
    [
        {"jsonrpc": "1.0", "id": 1, "result": _RESULT},
        {"id": 1, "result": _RESULT},
        {"jsonrpc": "2.0", "id": 2, "result": _RESULT},
        {"jsonrpc": "2.0", "id": "1", "result": _RESULT},
        {"jsonrpc": "2.0", "id": True, "result": _RESULT},
        {"jsonrpc": "2.0", "id": 1.0, "result": _RESULT},
        {"jsonrpc": "2.0", "result": _RESULT},
        {"jsonrpc": "2.0", "id": 1, "result": _RESULT, "error": {"code": -1, "message": "x"}},
        {"jsonrpc": "2.0", "id": 1},
        {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "x"}},
        {"jsonrpc": "2.0", "id": 1, "result": ["not", "an", "object"]},
        {"jsonrpc": "2.0", "id": 1, "result": None},
        [{"jsonrpc": "2.0", "id": 1, "result": _RESULT}],
    ],
    ids=[
        "wrong_jsonrpc",
        "no_jsonrpc",
        "wrong_id",
        "string_id",
        "bool_id",
        "float_id",
        "no_id",
        "result_and_error",
        "neither",
        "error",
        "result_a_list",
        "result_null",
        "a_batch",
    ],
)
async def test_a_faulty_envelope_is_unavailable(message: Any) -> None:
    stop = await _stopped(httpx.Response(200, json=message))
    assert stop.code == "unavailable"


@pytest.mark.parametrize(
    "content_type", [None, "text/html", "text/event-stream", "application/jsonx", "text/plain"]
)
async def test_a_200_that_is_not_json_by_content_type_is_unavailable(
    content_type: str | None,
) -> None:
    headers = {} if content_type is None else {"content-type": content_type}
    response = httpx.Response(200, content=_envelope_bytes(_RESULT), headers=headers)
    assert (await _stopped(response)).code == "unavailable"


@pytest.mark.parametrize(
    "content_type", ["application/json", "application/json; charset=utf-8", "Application/JSON"]
)
async def test_json_content_types_are_accepted(content_type: str) -> None:
    response = httpx.Response(
        200, content=_envelope_bytes(_RESULT), headers={"content-type": content_type}
    )
    answer, _ = await _call_once(response)
    assert answer.structured == _structured()


@pytest.mark.parametrize(
    "content",
    [
        b"not json",
        b"",
        b'{"jsonrpc":"2.0","id":1,"result":{"structuredContent":{"v":1,"x":NaN}}}',
        b'{"jsonrpc":"2.0","id":1,"result":{"structuredContent":{"v":1,"x":Infinity}}}',
        b"\xff\xfe{}",
        b"[" * 200_000,
    ],
    ids=["text", "empty", "nan", "infinity", "not_utf8", "too_deep"],
)
async def test_a_body_that_is_not_strict_json_is_unavailable(content: bytes) -> None:
    response = httpx.Response(200, content=content, headers={"content-type": "application/json"})
    assert (await _stopped(response)).code == "unavailable"


async def test_a_read_past_its_deadline_is_unavailable() -> None:
    async def _slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return _answered()(request)  # pragma: no cover - never reached

    async with rc.ReadClient(
        MCP_URL, PASS2, transport=httpx.MockTransport(_slow), timeout=0.05
    ) as client:
        with pytest.raises(StreamStop) as info:
            await client.call("dataset_rows", dict(ROWS_ARGS))
        assert client.reads_made == 1
    assert info.value.code == "unavailable"
    assert info.value.reason == "timeout"


async def test_a_network_error_is_unavailable_without_its_text() -> None:
    def _fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(NETWORK_DETAIL, request=request)

    stop = await _stopped(_fail)
    assert stop.code == "unavailable"
    assert "ConnectError" in stop.reason
    assert NETWORK_DETAIL not in stop.reason
    assert stop.__cause__ is None
    assert stop.__suppress_context__


async def test_a_body_over_256_kb_is_unavailable() -> None:
    content = _envelope_bytes(_RESULT)
    padded = content[:-1] + b" " * (rc.MAX_READ_BODY_BYTES - len(content) + 1) + b"}"
    assert len(padded) == rc.MAX_READ_BODY_BYTES + 1
    stop = await _stopped(httpx.Response(200, content=padded, headers=_JSON))
    assert stop.reason == "too_large"


async def test_a_body_of_exactly_256_kb_is_read() -> None:
    content = _envelope_bytes(_RESULT)
    padded = content[:-1] + b" " * (rc.MAX_READ_BODY_BYTES - len(content)) + b"}"
    assert len(padded) == rc.MAX_READ_BODY_BYTES
    answer, _ = await _call_once(httpx.Response(200, content=padded, headers=_JSON))
    assert answer.structured == _structured()


class _Endless(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            yield b" " * 4096


async def test_the_size_cap_applies_while_the_body_streams() -> None:
    stop = await _stopped(httpx.Response(200, headers=_JSON, stream=_Endless()), timeout=5)
    assert stop.reason == "too_large"


async def test_an_oversize_refusal_body_is_unavailable() -> None:
    stop = await _stopped(httpx.Response(503, stream=_Endless()), timeout=5)
    assert stop.reason == "too_large"


@pytest.mark.parametrize("encoding", ["gzip", "br", "identity, gzip"])
async def test_an_encoded_body_is_unavailable(encoding: str) -> None:
    response = httpx.Response(
        200, content=b"\x1f\x8b", headers={**_JSON, "content-encoding": encoding}
    )
    stop = await _stopped(response)
    assert stop.reason == "encoded"


async def test_an_explicit_identity_encoding_is_read() -> None:
    response = httpx.Response(
        200, content=_envelope_bytes(_RESULT), headers={**_JSON, "content-encoding": "Identity"}
    )
    answer, _ = await _call_once(response)
    assert answer.error is None


# --- a successful read ---------------------------------------------------------


async def test_a_read_returns_its_structured_content_and_ignores_the_text() -> None:
    structured = _structured(stations=[{"station": "station-a", "name": "Station A"}])
    answer, _ = await _call_once(_answered(structured, text="not even the same JSON"))
    assert answer == rc.ToolAnswer(structured=structured, error=None)


@pytest.mark.parametrize("is_error", [_ABSENT, False])
async def test_is_error_absent_or_false_is_a_success(is_error: Any) -> None:
    answer, _ = await _call_once(_answered(is_error=is_error))
    assert answer.structured == _structured()
    assert answer.error is None


@pytest.mark.parametrize("is_error", [None, "true", "false", 0, 1])
async def test_is_error_of_another_type_is_unavailable(is_error: Any) -> None:
    assert (await _stopped(_answered(is_error=is_error))).code == "unavailable"


@pytest.mark.parametrize("v", [_ABSENT, True, "1", 2, 1.0, None])
async def test_an_answer_without_v_1_is_unavailable(v: Any) -> None:
    structured = _structured()
    if v is _ABSENT:
        del structured["v"]
    else:
        structured["v"] = v
    assert (await _stopped(_answered(structured))).code == "unavailable"


@pytest.mark.parametrize("structured", [None, [], "text", 1])
async def test_a_missing_or_malformed_structured_content_is_unavailable(structured: Any) -> None:
    assert (await _stopped(_answered(structured))).code == "unavailable"


async def test_a_result_with_no_structured_content_key_is_unavailable() -> None:
    result = {"content": [{"type": "text", "text": "{}"}]}
    assert (await _stopped(_reply(result=result))).code == "unavailable"


def _padded(size: int) -> dict[str, Any]:
    """``{"v":1,"pad":...}`` of exactly ``size`` compact UTF-8 bytes, padded with
    two-byte characters so a character count would come out far lower."""
    base = len(b'{"v":1,"pad":""}')
    wide, narrow = divmod(size - base, 2)
    return {"v": 1, "pad": "é" * wide + "x" * narrow}


def _compact_size(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


async def test_structured_content_of_exactly_22528_bytes_is_accepted() -> None:
    structured = _padded(rc.MAX_STRUCTURED_BYTES)
    assert _compact_size(structured) == rc.MAX_STRUCTURED_BYTES == 22_528
    answer, _ = await _call_once(_answered(structured))
    assert answer.structured == structured


async def test_structured_content_one_byte_over_is_unavailable() -> None:
    structured = _padded(rc.MAX_STRUCTURED_BYTES + 1)
    assert _compact_size(structured) == rc.MAX_STRUCTURED_BYTES + 1
    stop = await _stopped(_answered(structured))
    assert stop.code == "unavailable"


async def test_structured_content_that_cannot_be_utf8_is_unavailable() -> None:
    content = b'{"jsonrpc":"2.0","id":1,"result":{"structuredContent":{"v":1,"x":"\\ud800"}}}'
    stop = await _stopped(httpx.Response(200, content=content, headers=_JSON))
    assert stop.code == "unavailable"


# --- a tool's own errors (§4.5) ------------------------------------------------


@pytest.mark.parametrize("code", ["validation_failed", "not_found"])
async def test_a_shown_tool_error_comes_back_as_data(code: str) -> None:
    answer, _ = await _call_once(_tool_error(code, faults=[_fault(0), _fault(1)]))
    assert answer == rc.ToolAnswer(
        structured=None,
        error=rc.ToolError(
            code=code,
            faults=(
                rc.Fault(path="where[0].field", problem=f"{PARTNER_PROBLEM} 0"),
                rc.Fault(path="where[1].field", problem=f"{PARTNER_PROBLEM} 1"),
            ),
        ),
    )


@pytest.mark.parametrize("faults", [None, [], "where[0]", {"path": "x", "problem": "y"}])
async def test_a_tool_error_without_a_fault_list_has_no_faults(faults: Any) -> None:
    answer, _ = await _call_once(_tool_error("not_found", faults=faults))
    assert answer.error == rc.ToolError(code="not_found", faults=())


async def test_malformed_faults_are_dropped() -> None:
    faults = [
        "where[0]",
        None,
        {"path": 3, "problem": "p"},
        {"path": "p"},
        {"problem": "p"},
        {"path": "where[1].op", "problem": ["a", "list"]},
        _fault(2),
    ]
    answer, _ = await _call_once(_tool_error("validation_failed", faults=faults))
    assert answer.error is not None
    assert answer.error.faults == (rc.Fault("where[2].field", f"{PARTNER_PROBLEM} 2"),)


async def test_faults_are_capped_at_20() -> None:
    faults = ["malformed", *[_fault(n) for n in range(25)]]
    answer, _ = await _call_once(_tool_error("validation_failed", faults=faults))
    assert answer.error is not None
    assert [fault.path for fault in answer.error.faults] == [f"where[{n}].field" for n in range(20)]


@pytest.mark.parametrize("code", ["scope_missing", "internal", "something_new", 7, None])
async def test_other_tool_errors_are_unavailable(code: Any) -> None:
    stop = await _stopped(_tool_error(code))
    assert stop.code == "unavailable"


@pytest.mark.parametrize(
    "structured",
    [None, {}, {"error": None}, {"error": "validation_failed"}, {"error": {"faults": []}}],
)
async def test_a_malformed_tool_error_is_unavailable(structured: Any) -> None:
    assert (await _stopped(_answered(structured, is_error=True))).code == "unavailable"


async def test_an_oversize_tool_error_is_unavailable() -> None:
    faults = [{"path": "p", "problem": "x" * 1000} for _ in range(30)]
    assert (await _stopped(_tool_error("validation_failed", faults=faults))).code == "unavailable"


# --- logging (contract rule 1.6) -----------------------------------------------


def _spy_logger(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Mock the module logger rather than using ``caplog``.

    The ``channel`` logger sets ``propagate = False`` in ``logging_config``,
    so whether ``caplog`` sees a record depends on suite ordering.
    """
    spy = MagicMock()
    monkeypatch.setattr(rc, "logger", spy)
    return spy


def _log_text(spy: MagicMock) -> str:
    lines = []
    for name, args, kwargs in spy.mock_calls:
        rendered = args[0] % tuple(args[1:]) if args else ""
        lines.append(f"{name} {rendered} {args!r} {kwargs!r}")
    return "\n".join(lines)


def _network_failure(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(NETWORK_DETAIL, request=request)


_LEAKY_ANSWERS: dict[str, Answer] = {
    "answer": _answered(_structured(value=ANSWER_VALUE)),
    "shown_tool_error": _tool_error("validation_failed"),
    "stopping_tool_error": _tool_error("internal"),
    "unknown_tool_error": _tool_error(PARTNER_MESSAGE),
    "rpc_error": _reply(error={"code": -32603, "message": PARTNER_MESSAGE}),
    "ask_off": httpx.Response(
        503, json={"v": 1, "code": "ask_off", "retryable": False, "message": PARTNER_MESSAGE}
    ),
    "unknown_refusal": httpx.Response(
        429, json={"v": 1, "code": PARTNER_MESSAGE, "retryable": False}
    ),
    "html": httpx.Response(200, text=f"<p>{PARTNER_MESSAGE}</p>", headers={"x": "y"}),
    "network": _network_failure,
    "oversize_answer": _answered(_structured(pad=ANSWER_VALUE * 1000)),
    "bad_version": _answered({"v": 2, "value": ANSWER_VALUE}),
}


@pytest.mark.parametrize("answer", list(_LEAKY_ANSWERS.values()), ids=list(_LEAKY_ANSWERS))
async def test_logs_never_hold_the_pass_arguments_answers_or_partner_wording(
    answer: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = _spy_logger(monkeypatch)
    tools = _tools()
    _tool(tools, "dataset_rows")["description"] = PARTNER_MESSAGE
    partner = _Partner(_listed(tools), answer)
    reason = ""
    async with partner.client() as client:
        await client.list_tools()
        try:
            await client.call("dataset_rows", {**ROWS_ARGS, "text": ARG_VALUE})
        except StreamStop as stop:
            reason = stop.reason
    text = _log_text(spy)
    assert "method=tools/list" in text
    assert "method=tools/call tool=dataset_rows call=1" in text
    for secret in NEVER_LOGGED:
        assert secret not in text
        assert secret not in reason


async def test_a_successful_read_logs_its_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _spy_logger(monkeypatch)
    await _call_once(_answered())
    text = _log_text(spy)
    assert "outcome=answer" in text
    assert "status=200" in text
    assert "duration_ms=" in text


async def test_a_shown_tool_error_logs_its_code_only(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = _spy_logger(monkeypatch)
    await _call_once(_tool_error("not_found"))
    assert "outcome=tool_error:not_found" in _log_text(spy)


async def test_a_list_mismatch_never_logs_the_partners_input_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = _spy_logger(monkeypatch)
    tools = _tools()
    schema = _tool(tools, "dataset_rows")["inputSchema"]
    schema["properties"][PARTNER_MESSAGE] = {"type": "string"}
    schema["required"] = ["station", "id", PARTNER_MESSAGE]
    await _list_stopped(tools)
    text = _log_text(spy)
    assert "unknown_required:dataset_rows" in text
    assert PARTNER_MESSAGE not in text


async def test_timeouts_and_the_read_limit_are_logged_without_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = _spy_logger(monkeypatch)

    async def _slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return httpx.Response(200)  # pragma: no cover - never reached

    client = rc.ReadClient(MCP_URL, PASS2, transport=httpx.MockTransport(_slow), timeout=0.05)
    async with client:
        with pytest.raises(StreamStop):
            await client.call("dataset_rows", {**ROWS_ARGS, "text": ARG_VALUE})
        client._reads = rc.MAX_READS
        with pytest.raises(rc.ReadLimitReached):
            await client.call("dataset_rows", {**ROWS_ARGS, "text": ARG_VALUE})
    text = _log_text(spy)
    assert "outcome=unavailable:timeout" in text
    assert "outcome=read_limit" in text
    for secret in NEVER_LOGGED:
        assert secret not in text
