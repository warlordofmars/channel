# Copyright (c) 2026 John Carter. All rights reserved.
"""The ask route, contract v1 §6–§9 (#661).

The pass check, the swap and the read client have their own tests. Here
they are replaced with fakes so each test can drive the route through one
branch of §8's order. Every value is made up.
"""

from __future__ import annotations

import asyncio
import functools
import json
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from channel.partner_ask import agent as agent_mod
from channel.partner_ask import app as app_mod
from channel.partner_ask import read_client as rc_mod
from channel.partner_ask import settings as ps
from channel.partner_ask import stream as stream_mod
from channel.partner_ask.errors import ASK_OFF, Refused, StreamStop, daily_limit
from channel.partner_ask.pass_check import KeySetUnavailable, PassClaims, PassInvalid
from channel.partner_ask.read_client import ReadClient
from channel.partner_ask.stream import AskContext
from channel.partner_ask.swap import Profile, Project, SwapResult
from channel.startup import PLACEHOLDER_VALUE
from tests.unit._partner_ask_script import (
    CELL_STATEMENT,
    COUNT_TEXT,
    TOTAL_STATEMENT,
    Partner,
    ScriptedModel,
    call,
)

ORIGIN = "https://app.partner.example.test"
OTHER_ORIGIN = "https://elsewhere.example.test"
ORIGIN_SECRET = "made-up-origin-verify-secret"
PASS_1 = "made.up.pass-one"
QUESTION = "What is late in the made-up table?"
SECRET = "made-up-shared-secret-" + "x" * 32

SETTINGS: dict[str, Any] = {
    "enabled": True,
    "issuer": "https://partner.example.test",
    "ask_address": "https://channel.example.test/api/ask",
    "app_origin": ORIGIN,
    "shared_secret": SECRET,
}

BODY: dict[str, Any] = {
    "v": 1,
    "pass": PASS_1,
    "question": QUESTION,
    "station": "station-a",
    "turns": [],
}


class FakeReads:
    """Stands in for ReadClient: records use, optionally refuses tools/list."""

    instances: list[FakeReads] = []
    list_error: Exception | None = None

    def __init__(self, mcp_url: str, pass2: str) -> None:
        self.mcp_url = mcp_url
        self.pass2 = pass2
        self.listed = 0
        self.closed = False
        FakeReads.instances.append(self)

    async def __aenter__(self) -> FakeReads:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.closed = True

    async def list_tools(self) -> None:
        self.listed += 1
        if self.list_error is not None:
            raise self.list_error


@pytest.fixture(autouse=True)
def _setup(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_SETTINGS", json.dumps(SETTINGS))
    monkeypatch.delenv("CHANNEL_PARTNER_ASK_PARAM", raising=False)
    monkeypatch.setenv("CHANNEL_ORIGIN_VERIFY_SECRET", ORIGIN_SECRET)
    monkeypatch.delenv("CHANNEL_ORIGIN_VERIFY_PARAM", raising=False)
    ps._reset_cache()
    app_mod._reset_state()
    FakeReads.instances = []
    FakeReads.list_error = None

    calls: dict[str, Any] = {"verify": [], "swap": []}

    async def fake_verify(token: Any, settings: Any, keyset: Any, **kw: Any) -> PassClaims:
        calls["verify"].append((token, settings, keyset))
        return PassClaims(sub="person-1", jti="jti-1", iat=1, exp=121)

    swap_result = SwapResult(
        token="made.up.pass-two",
        expires_in=180,
        profile=Profile(name="Helper-Name-A", length="short", lead="answer"),
        projects=(Project("project-a", ("Project A",), ("station-a",)),),
    )

    async def fake_swap(pass1: str, settings: Any, **kw: Any) -> Any:
        calls["swap"].append(pass1)
        return swap_result

    monkeypatch.setattr(app_mod, "verify_partner_pass", fake_verify)
    monkeypatch.setattr(app_mod, "swap_pass", fake_swap)
    monkeypatch.setattr(app_mod, "ReadClient", FakeReads)
    # A model that ends its turn without reading or answering.
    monkeypatch.setattr(agent_mod, "_new_model", lambda name: ScriptedModel())
    calls["swap_result"] = swap_result
    return calls


async def _post(
    body: Any = BODY,
    *,
    origin: str | None = ORIGIN,
    verify: str | None = ORIGIN_SECRET,
    raw: bytes | None = None,
) -> httpx.Response:
    headers = {"content-type": "application/json"}
    if origin is not None:
        headers["origin"] = origin
    if verify is not None:
        headers["x-origin-verify"] = verify
    content = raw if raw is not None else json.dumps(body).encode()
    transport = httpx.ASGITransport(app=app_mod.app)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://channel.example.test"
    ) as client:
        return await client.post("/api/ask", content=content, headers=headers)


async def _preflight(
    origin: str | None = ORIGIN, verify: str | None = ORIGIN_SECRET
) -> httpx.Response:
    headers = {
        "access-control-request-method": "POST",
        "access-control-request-headers": "content-type",
    }
    if origin is not None:
        headers["origin"] = origin
    if verify is not None:
        headers["x-origin-verify"] = verify
    transport = httpx.ASGITransport(app=app_mod.app)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://channel.example.test"
    ) as client:
        return await client.options("/api/ask", headers=headers)


def _events(resp: httpx.Response) -> list[dict[str, Any]]:
    out = []
    for block in resp.text.split("\n\n"):
        if block.startswith("data: "):
            out.append(json.loads(block[len("data: ") :]))
    return out


def _assert_cors(resp: httpx.Response) -> None:
    assert resp.headers.get_list("access-control-allow-origin") == [ORIGIN]
    assert "access-control-allow-credentials" not in resp.headers
    assert resp.headers["vary"] == "Origin"
    assert resp.headers["cache-control"] == "no-store"


def _assert_no_cors(resp: httpx.Response) -> None:
    assert "access-control-allow-origin" not in resp.headers
    assert "access-control-allow-methods" not in resp.headers
    assert "access-control-allow-credentials" not in resp.headers


def _assert_refusal(
    resp: httpx.Response, status: int, code: str, retryable: bool, **extra: Any
) -> None:
    assert resp.status_code == status
    assert resp.json() == {"v": 1, "code": code, "retryable": retryable, **extra}


# --- Preflight -------------------------------------------------------------


async def test_preflight_from_the_partner_origin() -> None:
    resp = await _preflight()
    assert resp.status_code == 204
    _assert_cors(resp)
    assert resp.headers["access-control-allow-methods"] == "POST"
    assert resp.headers["access-control-allow-headers"] == "content-type"
    assert resp.headers["access-control-max-age"] == "600"


async def test_preflight_from_another_origin_gets_no_cors() -> None:
    resp = await _preflight(origin=OTHER_ORIGIN)
    assert resp.status_code == 204
    _assert_no_cors(resp)


async def test_preflight_with_nothing_configured_gets_no_cors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CHANNEL_PARTNER_ASK_SETTINGS")
    resp = await _preflight()
    assert resp.status_code == 204
    _assert_no_cors(resp)


async def test_preflight_while_switched_off_still_answers_the_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_SETTINGS", json.dumps({**SETTINGS, "enabled": False}))
    resp = await _preflight()
    assert resp.status_code == 204
    _assert_cors(resp)


# --- The good path ---------------------------------------------------------


async def test_a_good_question_opens_the_stream_and_the_agent_answers_in_it(
    _setup: dict[str, Any],
) -> None:
    resp = await _post()
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "text/event-stream; charset=utf-8"
    _assert_cors(resp)
    assert _events(resp) == [
        {"v": 1, "type": "error", "code": "not_supported", "retryable": False, "read": []},
        {"v": 1, "type": "done"},
    ]
    (reads,) = FakeReads.instances
    assert reads.mcp_url == "https://partner.example.test/mcp/ask"
    assert reads.pass2 == "made.up.pass-two"
    assert reads.listed == 1
    assert reads.closed is True
    assert _setup["swap"] == [PASS_1]


async def test_the_answerer_gets_the_question_pass_claims_and_swap(
    monkeypatch: pytest.MonkeyPatch, _setup: dict[str, Any]
) -> None:
    seen: list[AskContext] = []

    async def answerer(ctx: AskContext) -> AsyncIterator[dict[str, Any]]:
        seen.append(ctx)
        yield {"type": "answer", "statements": []}

    monkeypatch.setattr(app_mod, "_answerer", answerer)
    resp = await _post()
    assert _events(resp)[-1] == {"v": 1, "type": "done"}
    (ctx,) = seen
    assert ctx.request.question == QUESTION
    assert ctx.jti == "jti-1"
    assert ctx.swap is _setup["swap_result"]
    assert ctx.reads is FakeReads.instances[0]


async def test_a_refused_tools_list_ends_the_question_with_its_code() -> None:
    FakeReads.list_error = StreamStop("ask_off", "read address answered ask_off")
    resp = await _post()
    assert _events(resp) == [
        {"v": 1, "type": "error", "code": "ask_off", "retryable": False, "read": []},
        {"v": 1, "type": "done"},
    ]
    assert FakeReads.instances[0].closed is True


async def test_the_key_set_is_built_once_for_the_settings_address(_setup: dict[str, Any]) -> None:
    await _post()
    await _post()
    first, second = _setup["verify"]
    assert first[0] == PASS_1
    assert first[1].issuer == SETTINGS["issuer"]
    assert first[2] is second[2]
    assert first[2]._url == "https://partner.example.test/oauth/jwks"


# --- §8's order --------------------------------------------------------------


async def test_a_bad_request_is_question_invalid_even_when_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_SETTINGS", json.dumps({**SETTINGS, "enabled": False}))
    resp = await _post({**BODY, "question": ""})
    _assert_refusal(resp, 422, "question_invalid", False)
    _assert_cors(resp)


async def test_a_body_over_the_limit_is_question_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    # A valid body padded with whitespace: only its size is wrong.
    spy = MagicMock()
    monkeypatch.setattr(app_mod, "logger", spy)
    good = json.dumps(BODY).encode()
    resp = await _post(raw=good + b" " * (7_501 - len(good)))
    _assert_refusal(resp, 422, "question_invalid", False)
    assert "size" in repr(spy.mock_calls)
    assert (await _post(raw=good + b" " * (7_500 - len(good)))).status_code == 200


async def test_switched_off_is_ask_off_with_cors(
    monkeypatch: pytest.MonkeyPatch, _setup: dict[str, Any]
) -> None:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_SETTINGS", json.dumps({**SETTINGS, "enabled": False}))
    resp = await _post()
    _assert_refusal(resp, 503, "ask_off", False)
    _assert_cors(resp)
    assert _setup["verify"] == []


async def test_nothing_configured_is_ask_off_without_cors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CHANNEL_PARTNER_ASK_SETTINGS")
    resp = await _post()
    _assert_refusal(resp, 503, "ask_off", False)
    _assert_no_cors(resp)


async def test_a_refusal_to_another_origin_has_no_cors(monkeypatch: pytest.MonkeyPatch) -> None:
    resp = await _post({**BODY, "v": 2}, origin=OTHER_ORIGIN)
    _assert_refusal(resp, 422, "question_invalid", False)
    _assert_no_cors(resp)


async def test_an_invalid_pass_is_pass_invalid_and_never_swapped(
    monkeypatch: pytest.MonkeyPatch, _setup: dict[str, Any]
) -> None:
    async def refuse(*a: Any, **kw: Any) -> PassClaims:
        raise PassInvalid("expired")

    monkeypatch.setattr(app_mod, "verify_partner_pass", refuse)
    resp = await _post()
    _assert_refusal(resp, 401, "pass_invalid", True)
    _assert_cors(resp)
    assert _setup["swap"] == []


async def test_an_unreachable_key_set_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    async def down(*a: Any, **kw: Any) -> PassClaims:
        raise KeySetUnavailable("fetch failed")

    monkeypatch.setattr(app_mod, "verify_partner_pass", down)
    resp = await _post()
    _assert_refusal(resp, 503, "unavailable", True)


async def test_the_backstop_allows_six_a_minute_per_person(
    monkeypatch: pytest.MonkeyPatch, _setup: dict[str, Any]
) -> None:
    for _ in range(6):
        assert (await _post()).status_code == 200
    resp = await _post()
    assert resp.status_code == 429
    body = resp.json()
    assert body["code"] == "too_many"
    assert body["retryable"] is True
    assert isinstance(body["retry_after"], int) and 1 <= body["retry_after"] <= 60
    _assert_cors(resp)
    assert len(_setup["swap"]) == 6

    async def other_person(*a: Any, **kw: Any) -> PassClaims:
        return PassClaims(sub="person-2", jti="jti-2", iat=1, exp=121)

    monkeypatch.setattr(app_mod, "verify_partner_pass", other_person)
    assert (await _post()).status_code == 200


async def test_a_swap_refusal_is_passed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    async def limited(*a: Any, **kw: Any) -> Any:
        raise Refused(daily_limit("2027-01-05T00:00:00-05:00"), "swap answered daily_limit")

    monkeypatch.setattr(app_mod, "swap_pass", limited)
    resp = await _post()
    _assert_refusal(resp, 429, "daily_limit", False, resets_at="2027-01-05T00:00:00-05:00")
    _assert_cors(resp)


async def test_a_swap_ask_off_is_passed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    async def off(*a: Any, **kw: Any) -> Any:
        raise Refused(ASK_OFF, "swap answered ask_off")

    monkeypatch.setattr(app_mod, "swap_pass", off)
    _assert_refusal(await _post(), 503, "ask_off", False)


async def test_an_unexpected_failure_is_unavailable_and_logged_by_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = MagicMock()
    monkeypatch.setattr(app_mod, "logger", spy)

    async def boom(*a: Any, **kw: Any) -> Any:
        raise ValueError(f"wording with {PASS_1} and {SECRET}")

    monkeypatch.setattr(app_mod, "swap_pass", boom)
    resp = await _post()
    _assert_refusal(resp, 503, "unavailable", True)
    logged = repr(spy.mock_calls)
    assert "ValueError" in logged
    assert PASS_1 not in logged
    assert SECRET not in logged


async def test_no_first_byte_within_the_limit_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_mod, "FIRST_BYTE_SECONDS", 0.05)

    async def slow(*a: Any, **kw: Any) -> Any:
        await asyncio.sleep(1)

    monkeypatch.setattr(app_mod, "swap_pass", slow)
    _assert_refusal(await _post(), 503, "unavailable", True)


async def test_other_methods_are_not_404_or_403() -> None:
    transport = httpx.ASGITransport(app=app_mod.app)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://channel.example.test"
    ) as client:
        resp = await client.get("/api/ask", headers={"x-origin-verify": ORIGIN_SECRET})
    assert resp.status_code == 405


# --- The origin-verify secret ----------------------------------------------


@pytest.mark.parametrize("verify", [None, "wrong"])
async def test_a_request_without_the_cloudfront_secret_is_forbidden(verify: str | None) -> None:
    assert (await _post(verify=verify)).status_code == 403
    assert (await _preflight(verify=verify)).status_code == 403


async def test_no_secret_configured_means_no_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CHANNEL_ORIGIN_VERIFY_SECRET")
    app_mod._reset_state()
    assert (await _post(verify=None)).status_code == 200


async def test_a_placeholder_secret_refuses_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHANNEL_ORIGIN_VERIFY_SECRET", PLACEHOLDER_VALUE)
    app_mod._reset_state()
    _assert_refusal(await _post(verify=PLACEHOLDER_VALUE), 503, "unavailable", True)


async def test_the_secret_parameter_is_read_once_a_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CHANNEL_ORIGIN_VERIFY_SECRET")
    monkeypatch.setenv("CHANNEL_ORIGIN_VERIFY_PARAM", "/channel/test/origin-verify-secret")
    reads: list[str] = []

    def fake_param(name: str) -> str:
        reads.append(name)
        return ORIGIN_SECRET

    monkeypatch.setattr(app_mod, "_ssm_param", fake_param)
    now = [100.0]
    monkeypatch.setattr(app_mod, "_clock", lambda: now[0])
    app_mod._reset_state()
    assert (await _post()).status_code == 200
    assert (await _post()).status_code == 200
    assert reads == ["/channel/test/origin-verify-secret"]
    now[0] += 61
    assert (await _post()).status_code == 200
    assert len(reads) == 2


async def test_an_unreadable_secret_parameter_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CHANNEL_ORIGIN_VERIFY_SECRET")
    monkeypatch.setenv("CHANNEL_ORIGIN_VERIFY_PARAM", "/channel/test/origin-verify-secret")

    def down(name: str) -> str:
        raise RuntimeError("ssm down")

    monkeypatch.setattr(app_mod, "_ssm_param", down)
    app_mod._reset_state()
    _assert_refusal(await _post(), 503, "unavailable", True)


# --- Logging ---------------------------------------------------------------


async def test_logs_hold_no_pass_question_or_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = MagicMock()
    monkeypatch.setattr(app_mod, "logger", spy)
    await _post()

    async def refuse(*a: Any, **kw: Any) -> PassClaims:
        raise PassInvalid("expired")

    monkeypatch.setattr(app_mod, "verify_partner_pass", refuse)
    await _post()
    await _post({**BODY, "question": ""})
    logged = repr(spy.mock_calls)
    for value in (PASS_1, QUESTION, SECRET, ORIGIN_SECRET, "made.up.pass-two", "person-1"):
        assert value not in logged
    assert "jti-1" in logged
    assert "pass_invalid" in logged
    assert "question_invalid" in logged


# --- #662: the route end to end, with the agent behind it ------------------------------


async def test_a_question_is_answered_end_to_end_through_the_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real app, stream, agent loop, tools, recorder, check and ReadClient.

    Only the model (scripted) and the partner (an httpx MockTransport) are
    stand-ins, and the pass check and swap are faked as in every test here.
    """
    partner = Partner()
    monkeypatch.setattr(
        app_mod, "ReadClient", functools.partial(ReadClient, transport=partner.transport())
    )
    model = ScriptedModel(
        ["Unchecked words that must never stream.", call("map")],
        [call("rows", station="station-a", id="table-a")],
        [call("submit_answer", statements=[TOTAL_STATEMENT, CELL_STATEMENT])],
    )
    monkeypatch.setattr(agent_mod, "_new_model", lambda name: model)
    spies = [MagicMock() for _ in range(4)]
    for module, spy in zip((app_mod, agent_mod, stream_mod, rc_mod), spies, strict=True):
        monkeypatch.setattr(module, "logger", spy)

    resp = await _post()

    assert resp.status_code == 200
    _assert_cors(resp)
    events = _events(resp)
    assert [e["type"] for e in events] == ["step", "step", "answer", "done"]
    assert events[0] == {
        "v": 1,
        "type": "step",
        "read": "r1",
        "tool": "map",
        "station": None,
        "dataset": None,
    }
    assert events[1]["read"] == "r2" and events[1]["dataset"] == "table-a"
    statements = events[2]["statements"]
    # The count statement comes back with the sentence code wrote (#694).
    assert [s["text"] for s in statements] == [COUNT_TEXT, CELL_STATEMENT["text"]]
    assert {src["read"] for s in statements for src in s["sources"]} == {"r2"}
    assert "Unchecked words" not in resp.text
    assert partner.listed == 1
    assert [name for name, _ in partner.calls] == ["station_map", "dataset_rows"]
    # The model was told the question, and never the profile's display name.
    assert QUESTION in model.seen[0].text()
    assert all("Helper-Name-A" not in seen.text() for seen in model.seen)
    logged = "\n".join(repr(spy.mock_calls) for spy in spies)
    for content in (QUESTION, PASS_1, "made.up.pass-two", "Table A", "2 reviews", SECRET):
        assert content not in logged
    assert "outcome=%s" in logged and "'answer'" in logged


async def test_a_read_refused_mid_question_ends_the_stream_with_its_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    partner = Partner()
    partner.queue = [
        lambda args: httpx.Response(503, json={"v": 1, "code": "ask_off", "retryable": False})
    ]
    monkeypatch.setattr(
        app_mod, "ReadClient", functools.partial(ReadClient, transport=partner.transport())
    )
    monkeypatch.setattr(agent_mod, "_new_model", lambda name: ScriptedModel([call("map")]))
    events = _events(await _post())
    assert [e["type"] for e in events] == ["step", "error", "done"]
    assert events[1] == {"v": 1, "type": "error", "code": "ask_off", "retryable": False, "read": []}
