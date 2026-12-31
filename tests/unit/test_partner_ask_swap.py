# Copyright (c) 2026 John Carter. All rights reserved.
"""Unit tests for ``channel.partner_ask.swap`` (#661, contract v1 §3).

The partner's swap address is served by ``httpx.MockTransport``, so the
code under test runs its real request, streaming and parsing path. Every
address, secret, pass and name is made up.

Two autouse fixtures run around every test:

- the module logger is a ``MagicMock`` spy (the ``channel`` logger has
  ``propagate = False``, so ``caplog`` can't be relied on), and after each
  test no log call may hold the secret, either pass or the partner's
  wording, on success and on every failure path alike;
- the ``client_invalid`` metric is an ``AsyncMock``, so no test emits a
  real EMF line and each can assert whether it was awaited.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from channel.partner_ask import swap as sw
from channel.partner_ask.errors import (
    ASK_OFF,
    PASS_INVALID,
    PASS_USED,
    UNAVAILABLE,
    Refusal,
    Refused,
    daily_limit,
)
from channel.partner_ask.settings import PartnerSettings

ISSUER = "https://partner.example.test"
SECRET = "made-up-swap-secret-0123456789-abcdefghijklmnop"
PASS1 = "made-up-pass-one.eyJ2IjoxfQ.c2lnbmF0dXJlLW9uZQ"
PASS2 = "made-up-pass-two.eyJ2IjoxfQ.c2lnbmF0dXJlLXR3bw"
WORDING = "Distinctive Partner Wording"

SETTINGS = PartnerSettings(
    issuer=ISSUER,
    ask_address="https://channel.example.test/api/ask",
    app_origin="https://app.partner.example.test",
    shared_secret=SECRET,
)

# Nothing here may reach a log call or a refusal's reason.
FORBIDDEN = (SECRET, PASS1, PASS2, WORDING)

_DROP = object()

Handler = Callable[[httpx.Request], Awaitable[httpx.Response]]
Answer = httpx.Response | Handler


@pytest.fixture(autouse=True)
def spy(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """Spy on the module logger, then check nothing secret was logged."""
    logger = MagicMock()
    monkeypatch.setattr(sw, "logger", logger)
    yield logger
    logged = str(logger.mock_calls) + "\n" + _logged(logger)
    for value in FORBIDDEN:
        assert value not in logged


@pytest.fixture(autouse=True)
def metric(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock()
    monkeypatch.setattr(sw, "record_partner_ask_swap_client_invalid", mock)
    return mock


def _logged(logger: MagicMock) -> str:
    """Every log call's message, formatted as the logging module would."""
    return "\n".join(str(c.args[0]) % tuple(c.args[1:]) for c in logger.mock_calls if c.args)


class _Partner:
    """A made-up swap address that records each request and gives one answer."""

    def __init__(self, answer: Answer) -> None:
        self.answer = answer
        self.requests: list[httpx.Request] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.answer, httpx.Response):
            return self.answer
        return await self.answer(request)


async def _call(answer: Answer, **kwargs: Any) -> tuple[_Partner, sw.SwapResult]:
    partner = _Partner(answer)
    result = await sw.swap_pass(PASS1, SETTINGS, transport=httpx.MockTransport(partner), **kwargs)
    assert len(partner.requests) == 1
    return partner, result


async def _swap(answer: Answer, **kwargs: Any) -> sw.SwapResult:
    return (await _call(answer, **kwargs))[1]


async def _refused(answer: Answer, **kwargs: Any) -> Refused:
    """Swap, expect a refusal, and check it was one request and leaks nothing."""
    partner = _Partner(answer)
    with pytest.raises(Refused) as info:
        await sw.swap_pass(PASS1, SETTINGS, transport=httpx.MockTransport(partner), **kwargs)
    assert len(partner.requests) == 1  # never resent
    refused = info.value
    shown = "\n".join(
        [refused.reason, str(refused), repr(refused), *traceback.format_exception(refused)]
    )
    for value in FORBIDDEN:
        assert value not in shown
    return refused


async def _unavailable(answer: Answer, **kwargs: Any) -> str:
    refused = await _refused(answer, **kwargs)
    assert refused.refusal == UNAVAILABLE
    return refused.reason


def _with(base: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for name, value in changes.items():
        if value is _DROP:
            out.pop(name, None)
        else:
            out[name] = value
    return out


def _project(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "project-a",
        "names": [WORDING, "Project A"],
        "stations": ["station-a"],
    }
    return _with(base, changes)


def _good(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "v": 1,
        "token": PASS2,
        "expires_in": 180,
        "profile": {"name": WORDING, "length": "medium", "lead": "context"},
        "projects": [_project()],
    }
    return _with(base, changes)


def _ok(body: Any) -> httpx.Response:
    return httpx.Response(200, json=body)


def _refusal_body(code: Any, **extra: Any) -> dict[str, Any]:
    # ``message`` stands for the partner's own wording, which must never
    # reach a log line or a reason.
    return {"v": 1, "code": code, "retryable": True, "message": WORDING, **extra}


# --- the request ---------------------------------------------------------------


async def test_the_request_is_exactly_one_post_of_the_contract_shape() -> None:
    partner, _ = await _call(_ok(_good()))
    (request,) = partner.requests
    assert request.method == "POST"
    assert str(request.url) == SETTINGS.swap_url == f"{ISSUER}/oauth/ask/swap"
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert request.headers["content-type"] == "application/json"
    assert request.headers["accept"] == "application/json"
    assert request.headers["accept-encoding"] == "identity"
    assert request.content == b'{"v":1,"pass":"' + PASS1.encode() + b'"}'


def test_the_limits_are_the_contracts() -> None:
    assert sw.SWAP_TIMEOUT_SECONDS == 10.0
    assert sw.MAX_SWAP_BODY_BYTES == 64 * 1024


# --- success -------------------------------------------------------------------


async def test_a_good_answer_becomes_a_swap_result() -> None:
    result = await _swap(_ok(_good()))
    assert result == sw.SwapResult(
        token=PASS2,
        expires_in=180,
        profile=sw.Profile(name=WORDING, length="medium", lead="context"),
        projects=(
            sw.Project(id="project-a", names=(WORDING, "Project A"), stations=("station-a",)),
        ),
    )


async def test_the_repr_never_shows_pass_two() -> None:
    result = await _swap(_ok(_good(projects=[], profile={})))
    assert PASS2 not in repr(result)
    assert PASS2 not in str(result)
    assert result.token == PASS2


async def test_unknown_extra_fields_are_ignored() -> None:
    body = _good(
        note="extra",
        profile={"name": "Helper", "length": "short", "lead": "answer", "tone": "x"},
        projects=[_project(colour="blue")],
    )
    result = await _swap(_ok(body))
    assert result.profile == sw.Profile(name="Helper", length="short", lead="answer")
    assert result.projects[0].id == "project-a"


async def test_a_body_of_exactly_the_cap_is_read() -> None:
    raw = json.dumps(_good()).encode()
    content = raw + b" " * (sw.MAX_SWAP_BODY_BYTES - len(raw))
    assert len(content) == sw.MAX_SWAP_BODY_BYTES
    result = await _swap(httpx.Response(200, content=content))
    assert result.expires_in == 180


async def test_an_explicit_identity_encoding_is_accepted() -> None:
    response = httpx.Response(
        200, headers={"content-encoding": "Identity"}, content=json.dumps(_good()).encode()
    )
    assert (await _swap(response)).expires_in == 180


async def test_success_logs_the_outcome_and_duration(spy: MagicMock) -> None:
    await _swap(_ok(_good()))
    spy.info.assert_called_once()
    assert "ok" in _logged(spy)
    extra = spy.info.call_args.kwargs["extra"]
    assert isinstance(extra["duration_ms"], int)
    assert extra["duration_ms"] >= 0
    assert extra["status_code"] == 200
    spy.warning.assert_not_called()


# --- success fields ------------------------------------------------------------


@pytest.mark.parametrize("v", [_DROP, True, 2, "1", 1.0, None])
async def test_a_success_needs_v_1(v: Any) -> None:
    await _unavailable(_ok(_good(v=v)))


@pytest.mark.parametrize(
    "token",
    [
        _DROP,
        None,
        "",
        123,
        ["a"],
        "has space",
        "tab\there",
        "del\x7f",
        "non-ascii-\u00e9",
        "line\nbreak",
        pytest.param("x" * 4097, id="4097-chars"),
    ],
)
async def test_a_token_that_could_not_be_a_header_is_refused(token: Any) -> None:
    assert "token" in await _unavailable(_ok(_good(token=token)))


@pytest.mark.parametrize(
    "token", [pytest.param("x" * 4096, id="4096-chars"), "!", "~", "a.b-c_d~e!f"]
)
async def test_printable_ascii_tokens_up_to_4096_chars_are_kept(token: str) -> None:
    assert (await _swap(_ok(_good(token=token)))).token == token


@pytest.mark.parametrize("expires_in", [_DROP, 0, -1, True, 180.0, "180", None])
async def test_expires_in_must_be_a_positive_int(expires_in: Any) -> None:
    assert "expires_in" in await _unavailable(_ok(_good(expires_in=expires_in)))


async def test_expires_in_of_one_is_kept() -> None:
    assert (await _swap(_ok(_good(expires_in=1)))).expires_in == 1


async def test_a_missing_profile_is_refused() -> None:
    assert "profile" in await _unavailable(_ok(_good(profile=_DROP)))


@pytest.mark.parametrize("projects", [_DROP, None, {}, "project-a", 3])
async def test_projects_must_be_a_list(projects: Any) -> None:
    assert "projects" in await _unavailable(_ok(_good(projects=projects)))


@pytest.mark.parametrize("body", [["a", "list"], "text", 5, None])
async def test_a_success_that_is_not_an_object_is_refused(body: Any) -> None:
    await _unavailable(_ok(body))


async def test_a_200_carrying_a_refusal_is_refused(metric: AsyncMock) -> None:
    reason = await _unavailable(_ok(_refusal_body("pass_used")))
    assert "200" in reason
    metric.assert_not_awaited()


async def test_a_200_with_a_good_body_and_a_code_is_still_refused() -> None:
    await _unavailable(_ok(_good(code="pass_used")))


async def test_only_200_is_a_success() -> None:
    await _unavailable(httpx.Response(201, json=_good()))


# --- profile: never fails the question -----------------------------------------


@pytest.mark.parametrize("profile", [None, [], "Helper", 5, True])
async def test_a_profile_that_is_not_an_object_gives_every_default(profile: Any) -> None:
    result = await _swap(_ok(_good(profile=profile)))
    assert result.profile == sw.Profile(name=None, length="short", lead="answer")


async def test_an_empty_profile_gives_every_default() -> None:
    result = await _swap(_ok(_good(profile={})))
    assert result.profile == sw.Profile(name=None, length="short", lead="answer")


@pytest.mark.parametrize(
    "name",
    [
        "A",
        "x" * 40,
        "Ana-Lu O'Neil 2",
        "Zo\u00eb",
        "\u540d\u524d",
        "Helper 0123456789",
    ],
)
async def test_a_name_within_its_rule_is_kept(name: str) -> None:
    result = await _swap(_ok(_good(profile={"name": name})))
    assert result.profile.name == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        "x" * 41,
        "Bad!",
        "under_score",
        "line\nbreak",
        "tab\tname",
        "dot.name",
        "\u0661\u0662",  # Arabic-Indic digits: neither a letter nor 0-9
        "e\u0301",  # a combining mark is not a letter
        5,
        None,
        ["Helper"],
    ],
)
async def test_a_name_outside_its_rule_falls_back(name: Any) -> None:
    result = await _swap(_ok(_good(profile={"name": name, "length": "medium"})))
    assert result.profile.name is None
    assert result.profile.length == "medium"  # the rest of the profile is unaffected


@pytest.mark.parametrize(
    ("length", "expected"),
    [
        ("short", "short"),
        ("medium", "medium"),
        ("long", "short"),
        ("MEDIUM", "short"),
        (1, "short"),
        (None, "short"),
        (["medium"], "short"),
        ({"medium": 1}, "short"),
    ],
)
async def test_length_falls_back_to_short(length: Any, expected: str) -> None:
    result = await _swap(_ok(_good(profile={"length": length})))
    assert result.profile.length == expected


@pytest.mark.parametrize(
    ("lead", "expected"),
    [
        ("answer", "answer"),
        ("context", "context"),
        ("other", "answer"),
        (True, "answer"),
        (None, "answer"),
        (["context"], "answer"),
        ({"context": 1}, "answer"),
    ],
)
async def test_lead_falls_back_to_answer(lead: Any, expected: str) -> None:
    result = await _swap(_ok(_good(profile={"lead": lead})))
    assert result.profile.lead == expected


# --- projects --------------------------------------------------------------------


def _projects(n: int) -> list[dict[str, Any]]:
    return [_project(id=f"project-{i}", stations=[f"station-{i}"]) for i in range(n)]


async def test_no_projects_is_fine() -> None:
    assert (await _swap(_ok(_good(projects=[])))).projects == ()


async def test_twenty_projects_are_kept_in_order() -> None:
    result = await _swap(_ok(_good(projects=_projects(20))))
    assert [p.id for p in result.projects] == [f"project-{i}" for i in range(20)]


async def test_a_21st_project_is_refused() -> None:
    assert "projects" in await _unavailable(_ok(_good(projects=_projects(21))))


@pytest.mark.parametrize("entry", ["project-a", None, [], 3])
async def test_a_project_that_is_not_an_object_is_refused(entry: Any) -> None:
    await _unavailable(_ok(_good(projects=[entry])))


@pytest.mark.parametrize("pid", ["a", "0", "-", "project-9", "a" * 40])
async def test_a_project_id_within_its_rule_is_kept(pid: str) -> None:
    result = await _swap(_ok(_good(projects=[_project(id=pid)])))
    assert result.projects[0].id == pid


@pytest.mark.parametrize(
    "pid",
    [
        _DROP,
        None,
        5,
        "",
        "a" * 41,
        "Project-A",
        "project_a",
        "project a",
        "proj\u00e9ct",
        "project-a\n",
        "\u0661",
    ],
)
async def test_a_project_id_outside_its_rule_is_refused(pid: Any) -> None:
    assert "project id" in await _unavailable(_ok(_good(projects=[_project(id=pid)])))


@pytest.mark.parametrize(
    "names",
    [
        ["A"],
        ["A", "B", "C", "D", "E"],
        ["x" * 40],
        ["Project A (beta) \u2014 v2"],
        ["\u540d\u524d"],
    ],
)
async def test_names_within_their_rule_are_kept(names: list[str]) -> None:
    result = await _swap(_ok(_good(projects=[_project(names=names)])))
    assert result.projects[0].names == tuple(names)


@pytest.mark.parametrize(
    "names",
    [
        _DROP,
        None,
        "Project A",
        [],
        ["A", "B", "C", "D", "E", "F"],
        [5],
        [None],
        [""],
        ["x" * 41],
        ["A\nB"],
        ["A\rB"],
        ["A\x0bB"],
        ["A\x0cB"],
        ["A\x1cB"],
        ["A\x1dB"],
        ["A\x1eB"],
        ["A\x85B"],
        ["A\u2028B"],
        ["A\u2029B"],
        ["Project A\n"],
        ["Project A\u2028"],  # a trailing separator that splitlines() alone would miss
        ["Project A\u2029"],
        ["A\x00B"],
        ["A\x07B"],
        ["\tProject A"],
        ["A\x7fB"],
        ["Good", "Bad\nName"],
    ],
)
async def test_names_outside_their_rule_are_refused(names: Any) -> None:
    reason = await _unavailable(_ok(_good(projects=[_project(names=names)])))
    assert "project names" in reason


async def test_absent_stations_are_empty() -> None:
    result = await _swap(_ok(_good(projects=[_project(stations=_DROP)])))
    assert result.projects[0].stations == ()


@pytest.mark.parametrize(
    "stations",
    [[], ["s"], ["s" * 64], [f"station-{i}" for i in range(20)]],
)
async def test_stations_within_their_rule_are_kept(stations: list[str]) -> None:
    result = await _swap(_ok(_good(projects=[_project(stations=stations)])))
    assert result.projects[0].stations == tuple(stations)


@pytest.mark.parametrize(
    "stations",
    [
        None,
        "station-a",
        {"station-a": 1},
        [5],
        [None],
        [""],
        ["s" * 65],
        [f"station-{i}" for i in range(21)],
    ],
)
async def test_stations_outside_their_rule_are_refused(stations: Any) -> None:
    reason = await _unavailable(_ok(_good(projects=[_project(stations=stations)])))
    assert "project stations" in reason


async def test_a_station_under_two_projects_is_refused() -> None:
    projects = [
        _project(id="project-a", stations=["station-a", "station-shared"]),
        _project(id="project-b", stations=["station-shared"]),
    ]
    assert "two projects" in await _unavailable(_ok(_good(projects=projects)))


async def test_the_same_station_twice_under_one_project_is_kept() -> None:
    projects = [_project(stations=["station-a", "station-a"])]
    result = await _swap(_ok(_good(projects=projects)))
    assert result.projects[0].stations == ("station-a", "station-a")


async def test_a_repeated_project_id_is_refused() -> None:
    projects = [
        _project(id="project-a", stations=["station-a"]),
        _project(id="project-a", stations=["station-b"]),
    ]
    assert "repeated" in await _unavailable(_ok(_good(projects=projects)))


async def test_one_bad_project_refuses_the_whole_answer() -> None:
    projects = [*_projects(3), _project(id="Bad")]
    await _unavailable(_ok(_good(projects=projects)))


# --- refusals ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "code", "expected"),
    [
        (429, "too_many", UNAVAILABLE),
        (401, "client_invalid", UNAVAILABLE),
        (422, "request_invalid", UNAVAILABLE),
        (401, "pass_invalid", PASS_INVALID),
        (503, "ask_off", ASK_OFF),
        (409, "pass_used", PASS_USED),
        (503, "unavailable", UNAVAILABLE),
    ],
)
async def test_each_refusal_code_maps_as_the_contract_says(
    status: int, code: str, expected: Refusal, metric: AsyncMock
) -> None:
    refused = await _refused(httpx.Response(status, json=_refusal_body(code)))
    assert refused.refusal == expected
    assert code in refused.reason
    if code == "client_invalid":
        metric.assert_awaited_once_with()
    else:
        metric.assert_not_awaited()


async def test_the_code_decides_not_the_status() -> None:
    # 401 means client_invalid or pass_invalid; only the code tells them apart.
    refused = await _refused(httpx.Response(401, json=_refusal_body("pass_invalid")))
    assert refused.refusal == PASS_INVALID
    refused = await _refused(httpx.Response(503, json=_refusal_body("ask_off")))
    assert refused.refusal == ASK_OFF


async def test_an_unknown_code_is_unavailable_and_never_echoed(spy: MagicMock) -> None:
    reason = await _unavailable(httpx.Response(503, json=_refusal_body(WORDING)))
    assert "unknown code" in reason
    assert "unknown code" in _logged(spy)


@pytest.mark.parametrize(
    "resets_at",
    ["2027-01-05T00:00:00-05:00", "2027-01-05T00:00:00+05:30", "2027-01-05T00:00:00+00:00"],
)
async def test_daily_limit_passes_resets_at_on(resets_at: str) -> None:
    body = _refusal_body("daily_limit", resets_at=resets_at, retryable=False)
    refused = await _refused(httpx.Response(429, json=body))
    assert refused.refusal == daily_limit(resets_at)
    assert refused.refusal.body()["resets_at"] == resets_at


@pytest.mark.parametrize(
    "resets_at",
    [
        _DROP,
        None,
        1767589200,
        "",
        "2027-01-05",
        "2027-01-05T00:00:00",
        "2027-01-05T00:00:00Z",
        "2027-01-05T00:00:00.000-05:00",
        "2027-01-05 00:00:00-05:00",
        "2027-01-05T00:00:00-0500",
        " 2027-01-05T00:00:00-05:00",
        "2027-01-05T00:00:00-05:00\n",
        "2027-13-05T00:00:00-05:00",
        "2027-02-30T00:00:00-05:00",
        "2027-01-05T24:00:00-05:00",
        "2027-01-05T00:00:00+24:00",
        "2027-01-05T00:00:00+23:60",
        "\u0662027-01-05T00:00:00-05:00",
    ],
)
async def test_daily_limit_without_a_good_resets_at_is_unavailable(resets_at: Any) -> None:
    body = _with(_refusal_body("daily_limit", retryable=False), {"resets_at": resets_at})
    reason = await _unavailable(httpx.Response(429, json=body))
    assert "resets_at" in reason


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, text="<html><body>blocked by a firewall</body></html>"),
        httpx.Response(401, content=b""),
        httpx.Response(409, json={"code": "pass_used", "retryable": True}),
        httpx.Response(409, json={"v": True, "code": "pass_used", "retryable": True}),
        httpx.Response(409, json={"v": 2, "code": "pass_used", "retryable": True}),
        httpx.Response(409, json={"v": 1.0, "code": "pass_used", "retryable": True}),
        httpx.Response(409, json={"v": "1", "code": "pass_used", "retryable": True}),
        httpx.Response(409, json={"v": 1, "code": 5, "retryable": True}),
        httpx.Response(409, json={"v": 1, "code": None, "retryable": True}),
        httpx.Response(409, json={"v": 1, "retryable": True}),
        httpx.Response(409, json={"v": 1, "code": "pass_used"}),
        httpx.Response(409, json={"v": 1, "code": "pass_used", "retryable": "true"}),
        httpx.Response(409, json={"v": 1, "code": "pass_used", "retryable": 1}),
        httpx.Response(409, json=["pass_used"]),
        httpx.Response(500, json=None),
    ],
)
async def test_a_malformed_refusal_is_unavailable(
    response: httpx.Response, metric: AsyncMock
) -> None:
    await _unavailable(response)
    metric.assert_not_awaited()


async def test_a_malformed_client_invalid_raises_no_alarm(metric: AsyncMock) -> None:
    body = {"code": "client_invalid", "retryable": False}
    await _unavailable(httpx.Response(401, json=body))
    metric.assert_not_awaited()


async def test_a_failing_metric_still_refuses_and_logs_only_its_type(
    metric: AsyncMock, spy: MagicMock
) -> None:
    metric.side_effect = RuntimeError(f"emf down {SECRET}")
    reason = await _unavailable(httpx.Response(401, json=_refusal_body("client_invalid")))
    assert "client_invalid" in reason
    metric.assert_awaited_once_with()
    assert "RuntimeError" in _logged(spy)


async def test_a_person_level_refusal_logs_at_info(spy: MagicMock) -> None:
    await _refused(httpx.Response(409, json=_refusal_body("pass_used")))
    spy.info.assert_called_once()
    spy.warning.assert_not_called()
    assert "pass_used" in _logged(spy)
    assert isinstance(spy.info.call_args.kwargs["extra"]["duration_ms"], int)


async def test_an_unavailable_refusal_logs_a_warning(spy: MagicMock) -> None:
    await _refused(httpx.Response(429, json=_refusal_body("too_many")))
    spy.warning.assert_called_once()
    spy.info.assert_not_called()
    assert "too_many" in _logged(spy)
    assert "429" in _logged(spy)
    assert isinstance(spy.warning.call_args.kwargs["extra"]["duration_ms"], int)


# --- transport ------------------------------------------------------------------------


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_a_redirect_is_never_followed(status: int) -> None:
    response = httpx.Response(
        status, headers={"location": "https://elsewhere.example.test/oauth/ask/swap"}
    )
    assert "redirect" in await _unavailable(response)


async def test_a_redirect_with_a_good_looking_body_is_still_refused() -> None:
    response = httpx.Response(
        302, headers={"location": "https://elsewhere.example.test/"}, json=_good()
    )
    await _unavailable(response)


async def test_the_whole_swap_has_one_deadline() -> None:
    async def _slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return _ok(_good())  # never reached: the deadline passes first

    assert "timed out" in await _unavailable(_slow, timeout=0.05)


async def test_an_httpx_timeout_is_unavailable() -> None:
    async def _timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"{SECRET} {WORDING}", request=request)

    assert "timed out" in await _unavailable(_timeout)


async def test_a_network_error_logs_its_type_and_never_its_text(spy: MagicMock) -> None:
    async def _down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"no route {SETTINGS.swap_url} {SECRET} {PASS1}", request=request)

    reason = await _unavailable(_down)
    assert "ConnectError" in reason
    assert "ConnectError" in _logged(spy)
    assert "partner.example.test" not in _logged(spy)


async def test_an_unexpected_error_is_unavailable_and_never_shows_its_text() -> None:
    async def _boom(request: httpx.Request) -> httpx.Response:
        raise RuntimeError(f"{SECRET} {WORDING}")

    assert "RuntimeError" in await _unavailable(_boom)


async def test_an_encoded_answer_is_refused_even_if_it_would_decode() -> None:
    response = httpx.Response(
        200,
        headers={"content-encoding": "gzip"},
        content=gzip.compress(json.dumps(_good()).encode()),
    )
    assert "encoded" in await _unavailable(response)


async def test_an_answer_one_byte_over_the_cap_is_refused() -> None:
    raw = json.dumps(_good()).encode()
    content = raw + b" " * (sw.MAX_SWAP_BODY_BYTES + 1 - len(raw))
    assert "too large" in await _unavailable(httpx.Response(200, content=content))


async def test_the_cap_stops_reading_while_streaming() -> None:
    sent = 0

    async def _endless() -> AsyncIterator[bytes]:
        nonlocal sent
        for _ in range(10_000):
            sent += 1
            yield b" " * 1024

    assert "too large" in await _unavailable(httpx.Response(200, content=_endless()))
    assert sent <= sw.MAX_SWAP_BODY_BYTES // 1024 + 1


@pytest.mark.parametrize(
    "content",
    [
        b"<html>blocked</html>",
        b"",
        b'{"v":1,"token":"\xff"}',
        b"[" * 50_000,  # nests past the recursion limit: RecursionError, not ValueError
    ],
)
async def test_a_200_that_is_not_json_is_refused(content: bytes) -> None:
    assert "JSON" in await _unavailable(httpx.Response(200, content=content))


async def test_a_refusal_never_chains_the_underlying_error() -> None:
    async def _down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(SECRET, request=request)

    refused = await _refused(_down)
    assert refused.__cause__ is None
    assert refused.__suppress_context__
