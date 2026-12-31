# Copyright (c) 2026 John Carter. All rights reserved.
"""The stand-in partner (#662 item 9) against Channel's REAL partner-ask clients.

A contract test in both directions: every request here is made by Channel's
own code (``verify_partner_pass``, ``swap_pass``, ``ReadClient`` and the ask
app), and every answer comes from :class:`tests.partner_ask_fake.FakePartner`,
which is written from contract v1 rather than from Channel's code. A test
that fails here means the two read the contract differently.

Every station, table, row, person and secret is made up.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import time
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from jose import jwt as jose_jwt

from channel.partner_ask import agent as agent_mod
from channel.partner_ask import app as app_mod
from channel.partner_ask import pass_check as pc
from channel.partner_ask import settings as ps
from channel.partner_ask import swap as sw
from channel.partner_ask.errors import (
    ASK_OFF,
    PASS_INVALID,
    PASS_USED,
    UNAVAILABLE,
    Refused,
    StreamStop,
    daily_limit,
)
from channel.partner_ask.read_client import MAX_STRUCTURED_BYTES, ReadClient, ToolAnswer
from tests.partner_ask_fake import (
    PLANTED_ORDERS,
    TOOLS,
    FakePartner,
    planted_orders_data,
)
from tests.partner_ask_fake.__main__ import _write_private
from tests.partner_ask_fake.query import compact_size
from tests.partner_ask_fake.server import asgi_app
from tests.unit._partner_ask_script import ScriptedModel, call

CLOCK_KEYS = ("now", "today", "weekday", "time_zone")


@pytest.fixture
def fake() -> FakePartner:
    return FakePartner()


@pytest.fixture(autouse=True)
def metric(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """No real EMF line for ``client_invalid``; tests can see whether it fired."""
    mock = AsyncMock()
    monkeypatch.setattr(sw, "record_partner_ask_swap_client_invalid", mock)
    return mock


def _keyset(fake: FakePartner) -> pc.PartnerKeySet:
    return pc.PartnerKeySet(fake.jwks_url, fetch=fake.fetch_jwks)


async def _read(fake: FakePartner, tool: str, args: dict[str, Any]) -> ToolAnswer:
    """One read on a fresh pass 2 and a fresh Channel ReadClient."""
    async with fake.read_client(fake.mint_pass2()) as reads:
        return await reads.call(tool, args)


async def _rows(fake: FakePartner, **args: Any) -> dict[str, Any]:
    answer = await _read(fake, "dataset_rows", args)
    assert answer.error is None, answer.error
    assert answer.structured is not None
    return answer.structured


async def _refs(fake: FakePartner, **args: Any) -> list[int]:
    answer = await _rows(fake, **args)
    return [int(row["ref"].rsplit("/", 1)[1]) for row in answer["rows"]]


def _work(**args: Any) -> dict[str, Any]:
    return {"station": "station-a", "id": "table-a", **args}


def _flt(field: str, op: str, value: Any) -> dict[str, Any]:
    return {"field": field, "op": op, "value": value}


def _claims(token: str) -> dict[str, Any]:
    return jose_jwt.get_unverified_claims(token)


# --- pass 1 and the key set (§2) -------------------------------------------------


async def test_pass1_passes_channels_own_check(fake: FakePartner) -> None:
    token = fake.mint_pass1("person-b", jti="question-1")
    claims = await pc.verify_partner_pass(token, fake.settings(), _keyset(fake))
    assert (claims.sub, claims.jti, claims.exp - claims.iat) == ("person-b", "question-1", 120)
    header = jose_jwt.get_unverified_header(token)
    assert (header["alg"], header["typ"], header["kid"]) == ("ES256", "JWT", "fake-key-1")
    assert set(_claims(token)) == {"v", "iss", "aud", "sub", "use", "jti", "iat", "exp"}


@pytest.mark.parametrize(
    ("knobs", "reason"),
    [
        ({"foreign_key": True}, "signature"),
        ({"kid": "no-such-kid"}, "unknown_key"),
        ({"algorithm": "HS256"}, "algorithm"),
        ({"issued_at": int(time.time()) - 400}, "expired"),
        ({"issued_at": int(time.time()) + 300}, "not_yet_valid"),
        ({"lifetime": 300}, "lifetime"),
        ({"aud": "https://other.example.test/api/ask"}, "audience"),
        ({"use": "ask-read"}, "use"),
        ({"v": 2}, "version"),
        ({"iss": "https://other.example.test"}, "issuer"),
        ({"drop": ("jti",)}, "claims"),
    ],
)
async def test_invalid_pass1_knobs_fail_channels_check(
    fake: FakePartner, knobs: dict[str, Any], reason: str
) -> None:
    with pytest.raises(pc.PassInvalid) as info:
        await pc.verify_partner_pass(fake.mint_pass1(**knobs), fake.settings(), _keyset(fake))
    assert info.value.reason == reason


async def test_a_rotated_key_is_served_and_verifies(fake: FakePartner) -> None:
    kid = fake.rotate_key()
    assert [key["kid"] for key in fake.jwks()["keys"]] == ["fake-key-1", kid]
    token = fake.mint_pass1()
    assert jose_jwt.get_unverified_header(token)["kid"] == kid
    await pc.verify_partner_pass(token, fake.settings(), _keyset(fake))


@pytest.mark.parametrize("fault", ["unavailable", "not_json"])
async def test_a_failing_key_set_is_unavailable_to_channel(fake: FakePartner, fault: str) -> None:
    fake.force("jwks", fault)
    with pytest.raises(pc.KeySetUnavailable):
        await pc.verify_partner_pass(fake.mint_pass1(), fake.settings(), _keyset(fake))


# --- the swap (§3) ---------------------------------------------------------------


async def test_swap_gives_pass2_profile_and_projects(fake: FakePartner) -> None:
    pass1 = fake.mint_pass1(jti="question-2")
    result = await fake.swap(pass1)
    assert result.expires_in == 180
    assert (result.profile.name, result.profile.length, result.profile.lead) == (
        "Assistant",
        "short",
        "answer",
    )
    assert [(p.id, p.names, p.stations) for p in result.projects] == [
        ("project-a", ("Project Alpha", "Alpha"), ("station-a",)),
        ("project-b", ("Project Beta",), ()),
    ]
    claims = _claims(result.token)
    assert (claims["use"], claims["aud"], claims["jti"]) == ("ask-read", fake.mcp_url, "question-2")
    assert claims["exp"] - claims["iat"] == 180
    assert fake.questions_today() == 1
    assert fake.calls[-1].endpoint == "swap" and fake.calls[-1].outcome == "ok"


async def _swap_refused(fake: FakePartner, pass1: str | None = None, **kw: Any) -> Refused:
    with pytest.raises(Refused) as info:
        await sw.swap_pass(
            pass1 or fake.mint_pass1(),
            kw.get("settings") or fake.settings(),
            transport=fake.transport(),
        )
    return info.value


async def test_a_wrong_secret_is_client_invalid_then_too_many(
    fake: FakePartner, metric: AsyncMock
) -> None:
    wrong = ps.PartnerSettings(
        issuer=fake.issuer,
        ask_address=fake.ask_address,
        app_origin=fake.app_origin,
        shared_secret="made-up-wrong-secret-" + "w" * 32,
    )
    for _ in range(5):
        assert (await _swap_refused(fake, settings=wrong)).refusal == UNAVAILABLE
        assert fake.calls[-1].outcome == "client_invalid"
    assert metric.await_count == 5
    # The right secret from the same address is now refused first, as too_many.
    assert (await _swap_refused(fake)).refusal == UNAVAILABLE
    assert fake.calls[-1].outcome == "too_many"
    assert metric.await_count == 5


@pytest.mark.parametrize(
    ("arrange", "refusal", "outcome"),
    [
        (lambda f: None, PASS_INVALID, "pass_invalid"),
        (lambda f: setattr(f, "enabled", False), ASK_OFF, "ask_off"),
        (lambda f: f.revoke(), ASK_OFF, "ask_off"),
    ],
)
async def test_swap_refusals_map_through_channel(
    fake: FakePartner, arrange: Any, refusal: Any, outcome: str
) -> None:
    arrange(fake)
    # The first case is the only one with a bad pass; the others need a good one.
    pass1 = fake.mint_pass1(foreign_key=True) if outcome == "pass_invalid" else None
    assert (await _swap_refused(fake, pass1)).refusal == refusal
    assert fake.calls[-1].outcome == outcome


async def test_a_replayed_pass_is_pass_used_and_never_counts(fake: FakePartner) -> None:
    pass1 = fake.mint_pass1()
    await fake.swap(pass1)
    assert (await _swap_refused(fake, pass1)).refusal == PASS_USED
    assert fake.questions_today() == 1


async def test_the_daily_limit_carries_resets_at_and_does_not_use_up_the_pass(
    fake: FakePartner,
) -> None:
    fake.daily_limit = 1
    await fake.swap()
    pass1 = fake.mint_pass1()
    refused = await _swap_refused(fake, pass1)
    assert refused.refusal == daily_limit("2027-01-05T00:00:00-05:00")
    fake.daily_limit = 2
    await fake.swap(pass1)  # reaching the limit did not use the pass up
    assert fake.questions_today() == 2


async def test_resets_at_follows_the_clock(fake: FakePartner) -> None:
    fake.set_clock("2027-07-04T23:59:00-04:00")
    fake.force("swap", "daily_limit")
    refused = await _swap_refused(fake)
    assert refused.refusal == daily_limit("2027-07-05T00:00:00-04:00")


@pytest.mark.parametrize(
    "fault", ["unavailable", "request_invalid", "too_many", "client_invalid", "html", "redirect"]
)
async def test_forced_swap_failures_are_unavailable(fake: FakePartner, fault: str) -> None:
    fake.force("swap", fault, times=1)
    assert (await _swap_refused(fake)).refusal == UNAVAILABLE
    await fake.swap()  # once only


async def test_a_faulty_swap_body_is_request_invalid(fake: FakePartner) -> None:
    async with httpx.AsyncClient(transport=fake.transport()) as client:
        resp = await client.post(
            fake.swap_url,
            headers={"Authorization": f"Bearer {fake.shared_secret}"},
            json={"v": 2, "pass": fake.mint_pass1()},
        )
    assert resp.status_code == 422
    assert resp.json() == {"v": 1, "code": "request_invalid", "retryable": False}


# --- the read address: tools/list and refusals (§4) ------------------------------


async def test_channel_accepts_the_tool_list(fake: FakePartner) -> None:
    assert [tool["name"] for tool in TOOLS] == ["station_map", "dataset_rows"]
    assert all(tool["annotations"]["readOnlyHint"] is True for tool in TOOLS)
    async with fake.read_client(fake.mint_pass2()) as reads:
        await reads.list_tools()


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("missing_tool", "tool_missing:dataset_rows"),
        ("wrong_type", "input_mismatch:dataset_rows.limit"),
        ("rpc_error", "rpc_error"),
    ],
)
async def test_a_changed_tool_list_stops_channel(
    fake: FakePartner, fault: str, reason: str
) -> None:
    fake.force("tools/list", fault)
    async with fake.read_client(fake.mint_pass2()) as reads:
        with pytest.raises(StreamStop) as info:
            await reads.list_tools()
    assert (info.value.code, info.value.reason) == ("unavailable", reason)


async def test_thirty_tool_calls_then_too_many(fake: FakePartner) -> None:
    pass2 = fake.mint_pass2(jti="question-30")
    for _ in range(3):  # Channel's client stops at 12 reads, so three clients share the pass
        async with fake.read_client(pass2) as reads:
            await reads.list_tools()  # never counts
            for _ in range(10):
                await reads.call("station_map", {"station": "station-c"})
    assert fake.tool_calls("question-30") == 30
    async with fake.read_client(pass2) as reads:
        await reads.list_tools()  # still answered: only tools/call is limited
        with pytest.raises(StreamStop) as info:
            await reads.call("station_map", {})
    assert (info.value.code, info.value.reason) == ("unavailable", "refused:too_many")
    assert fake.calls[-1].status == 429


@pytest.mark.parametrize(
    "token",
    [
        lambda f: f.mint_pass1(),  # pass 1 is not a pass 2
        lambda f: f.mint_pass2(issued_at=int(time.time()) - 400),
        lambda f: f.mint_pass2(foreign_key=True),
        lambda f: f.mint_pass2(aud=f"{f.issuer}/mcp/other"),
        lambda f: "",
    ],
)
async def test_not_a_pass2_is_401_with_www_authenticate(fake: FakePartner, token: Any) -> None:
    pass_ = token(fake)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if pass_:
        headers["Authorization"] = f"Bearer {pass_}"
    async with httpx.AsyncClient(transport=fake.transport()) as client:
        resp = await client.post(
            fake.mcp_url, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        )
    assert resp.status_code == 401
    assert resp.json() == {"v": 1, "code": "pass_invalid", "retryable": True}
    assert resp.headers["www-authenticate"] == 'Bearer error="invalid_token"'
    if pass_:
        async with fake.read_client(pass_) as reads:
            with pytest.raises(StreamStop) as info:
                await reads.list_tools()
        assert info.value.reason == "refused:pass_invalid"


@pytest.mark.parametrize("switch", ["off", "revoked"])
async def test_ask_off_is_checked_on_every_request(fake: FakePartner, switch: str) -> None:
    async with fake.read_client(fake.mint_pass2()) as reads:
        await reads.list_tools()
        if switch == "off":
            fake.enabled = False
        else:
            fake.revoke()
        with pytest.raises(StreamStop) as info:
            await reads.call("station_map", {})
    assert info.value.code == "ask_off"
    fake.enabled = True
    fake.restore()
    await _read(fake, "station_map", {})


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("unavailable", "refused:unavailable"),
        ("too_many", "refused:too_many"),
        ("pass_invalid", "refused:pass_invalid"),
        ("html", "content_type"),
        ("redirect", "redirect"),
    ],
)
async def test_forced_read_refusals_stop_channel(
    fake: FakePartner, fault: str, reason: str
) -> None:
    fake.force("read", fault, times=1)
    with pytest.raises(StreamStop) as info:
        await _read(fake, "station_map", {})
    assert (info.value.code, info.value.reason) == ("unavailable", reason)


@pytest.mark.parametrize(
    ("fault", "reason"),
    [
        ("internal", "tool_error:internal"),
        ("scope_missing", "tool_error:scope_missing"),
        ("oversize", "structured_too_large"),
        ("rpc_error", "rpc_error"),
        ("bad_version", "version"),
    ],
)
async def test_tool_failures_that_end_the_question(
    fake: FakePartner, fault: str, reason: str
) -> None:
    fake.force("tools/call", fault)
    with pytest.raises(StreamStop) as info:
        await _read(fake, "dataset_rows", _work())
    assert (info.value.code, info.value.reason) == ("unavailable", reason)


async def test_one_request_at_a_time_on_a_pass(fake: FakePartner) -> None:
    fake.read_delay = 0.05
    pass2 = fake.mint_pass2()
    headers = {
        "Authorization": f"Bearer {pass2}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    body["params"] = {"name": "station_map", "arguments": {}}
    async with httpx.AsyncClient(transport=fake.transport()) as client:
        first, second = await asyncio.gather(
            client.post(fake.mcp_url, headers=headers, json=body),
            client.post(fake.mcp_url, headers=headers, json=body),
        )
    assert sorted([first.status_code, second.status_code]) == [200, 503]


# --- station_map (§4.1) ----------------------------------------------------------


async def test_station_map_overview(fake: FakePartner) -> None:
    answer = (await _read(fake, "station_map", {})).structured
    assert answer is not None
    assert answer["v"] == 1
    assert {key: answer[key] for key in CLOCK_KEYS} == {
        "now": "2027-01-04T09:30:00-05:00",
        "today": "2027-01-04",
        "weekday": "Monday",
        "time_zone": "America/New_York",
    }
    stations = {entry["station"]: entry for entry in answer["stations"]}
    assert list(stations) == ["station-a", "station-b", "station-c"]
    assert stations["station-a"]["holds"] and "holds" not in stations["station-c"]
    assert stations["station-a"]["elsewhere"] == {"table-e": "station-b/table-e"}
    assert all(isinstance(line, str) for line in stations["station-b"]["datasets"].values())
    assert answer["shortened"] is True
    cut = stations["station-b"]["datasets"]["table-f"]
    assert cut.endswith("…") and len(cut) <= 120


async def test_station_map_detail(fake: FakePartner) -> None:
    answer = (await _read(fake, "station_map", {"station": "station-a"})).structured
    assert answer is not None
    assert "shortened" not in answer
    (station,) = answer["stations"]
    table = station["datasets"]["table-a"]
    assert table == {
        "title": "Work items",
        "description": "One row per work item for Project Alpha, checked by the planning team.",
        "columns": ["title", "status", "due", "size", "owner", "notes", "checked_at"],
        "updated_at": "Mon 2027-01-04T09:00:00-05:00",
        "row_is": {"one": "item", "many": "items"},
        "about": {"scope": "one", "project": "project-a"},
        "as_of_column": "checked_at",
    }
    assert station["datasets"]["table-b"]["as_of_column"] is None


@pytest.mark.parametrize(
    ("args", "code", "path"),
    [
        ({"station": "station-q"}, "not_found", "station"),
        ({"station": "station-x"}, "validation_failed", "station"),
        ({"station": 7}, "validation_failed", "station"),
        ({"stations": "station-a"}, "validation_failed", "stations"),
    ],
)
async def test_station_map_tool_errors(
    fake: FakePartner, args: dict[str, Any], code: str, path: str
) -> None:
    answer = await _read(fake, "station_map", args)
    assert answer.error is not None
    assert answer.error.code == code
    assert [fault.path for fault in answer.error.faults] == [path]


# --- dataset_rows (§4.2, §5) -----------------------------------------------------


@pytest.mark.parametrize(
    ("args", "row_is", "about", "as_of"),
    [
        (_work(), ("item", "items"), {"scope": "one", "project": "project-a"}, "checked_at"),
        (
            {"station": "station-a", "id": "table-b"},
            ("review", "reviews"),
            {"scope": "column", "column": "project"},
            None,
        ),
        ({"station": "station-b", "id": "table-e"}, ("event", "events"), {"scope": "mixed"}, "at"),
        ({"station": "station-c", "id": "table-g"}, ("term", "terms"), {"scope": "none"}, None),
    ],
)
async def test_every_answer_carries_the_tables_facts(
    fake: FakePartner, args: dict[str, Any], row_is: tuple[str, str], about: Any, as_of: Any
) -> None:
    answer = await _rows(fake, **args)
    assert answer["row_is"] == {"one": row_is[0], "many": row_is[1]}
    assert answer["about"] == about
    assert answer["as_of_column"] == as_of
    assert all(key in answer for key in (*CLOCK_KEYS, "station", "id", "title", "updated_at"))
    assert answer["searched"] >= answer["total"] >= len(answer["rows"])


async def test_the_default_limit_leaves_a_large_table_incomplete(fake: FakePartner) -> None:
    answer = await _rows(fake, station="station-b", id="table-e")
    assert (answer["searched"], answer["total"], answer["complete"]) == (120, 120, False)
    assert [row["ref"] for row in answer["rows"]] == [
        f"station-b/table-e/{n}" for n in range(1, 26)
    ]


async def test_the_size_cap_cuts_rows_and_channel_accepts_what_is_left(fake: FakePartner) -> None:
    answer = await _rows(fake, station="station-b", id="table-e", limit=200)
    assert answer["complete"] is False and 25 < len(answer["rows"]) < 120
    assert compact_size(answer) <= MAX_STRUCTURED_BYTES
    fake.structured_cap = 3_000
    smaller = await _rows(fake, station="station-b", id="table-e", limit=200)
    assert compact_size(smaller) <= 3_000 and len(smaller["rows"]) < len(answer["rows"])


async def test_about_and_as_of_columns_are_forced_into_every_row(fake: FakePartner) -> None:
    work = await _rows(fake, **_work(columns=["title"]))
    assert all(set(row) == {"ref", "title", "checked_at"} for row in work["rows"])
    assert work["rows"][6]["checked_at"] is None  # a blank as_of value is still given
    reviews = await _rows(fake, station="station-a", id="table-b", columns=["score"])
    assert [row["project"] for row in reviews["rows"]] == [
        "project-a",
        "project-b",
        "project-a",
        "",
        "untagged",
        "project-b",
        None,
        "project-a",
    ]


@pytest.mark.parametrize(
    ("where", "refs"),
    [
        ([_flt("status", "=", "late")], [4, 7, 10]),
        ([_flt("status", "=", "LATE")], [4, 7, 10]),
        ([_flt("status", "!=", "open")], [1, 4, 6, 7, 10, 11]),
        ([_flt("size", "<", 2)], [6, 11]),
        ([_flt("size", "<=", 2)], [4, 6, 9, 11]),
        ([_flt("size", ">", 5)], [5, 12]),
        ([_flt("size", ">=", 5)], [2, 5, 10, 12]),
        ([_flt("owner", "in", ["team-3", None])], [4, 6, 9, 10]),
        ([_flt("notes", "contains", "[number left out]")], [2, 3]),
        ([_flt("due", "=", None)], [9]),
        ([_flt("due", "=", "2027-01-04")], [2]),  # the wrong-weekday record, by its date
        ([_flt("due", "<", "Mon 2027-01-04")], [1, 4, 6, 7, 10, 11]),
        ([_flt("checked_at", ">=", "2027-01-04")], [2, 3, 5, 8, 12]),
        ([_flt("status", "=", "open"), _flt("owner", "=", "team-2")], [2, 5, 8, 12]),
    ],
)
async def test_where_ops(fake: FakePartner, where: list[dict[str, Any]], refs: list[int]) -> None:
    assert await _refs(fake, **_work(where=where)) == refs


async def test_a_filter_that_cannot_compare_is_not_compared(fake: FakePartner) -> None:
    answer = await _rows(fake, **_work(where=[_flt("size", ">", 2)], columns=["size"]))
    assert answer["total"] == 6 and answer["not_compared"] == 2
    assert all(isinstance(row["size"], int) for row in answer["rows"])
    assert "not_compared" not in await _rows(fake, **_work(where=[_flt("size", "=", 2)]))


@pytest.mark.parametrize(
    ("text", "refs"),
    [("number left", [2, 3]), ("DRAFT review", [2, 3]), ("draft nowhere", [])],
)
async def test_text_needs_every_word_in_the_row(
    fake: FakePartner, text: str, refs: list[int]
) -> None:
    assert await _refs(fake, **_work(text=text)) == refs


async def test_sorting_puts_other_kinds_last_as_not_ordered(fake: FakePartner) -> None:
    answer = await _rows(fake, **_work(sort=["-size"], columns=["size"]))
    assert answer["not_ordered"] == 2
    sizes = [row["size"] for row in answer["rows"]]
    assert sizes[:3] == [13, 8, 5] and sizes[-2:] == ["unknown", "about 4"]
    # Ties on size are broken by title; the two text sizes still come last.
    by_size_then_title = [6, 11, 4, 9, 8, 1, 10, 2, 5, 12, 3, 7]
    assert await _refs(fake, **_work(sort=["size", "title"])) == by_size_then_title


async def test_sorting_by_date_reads_the_wrong_weekday_record_by_its_date(
    fake: FakePartner,
) -> None:
    refs = await _refs(fake, **_work(sort=["due"]))
    assert refs[:3] == [1, 11, 6]
    assert refs.index(2) == refs.index(8) - 1  # Jan 4 (written as a Tuesday), then Jan 5
    assert refs[-1] == 9  # nothing there: last in either direction
    assert (await _refs(fake, **_work(sort=["-due"])))[-1] == 9


@pytest.mark.parametrize(
    "args",
    [_work(sort=["a", "b", "c", "d"]), _work(sort=["size"], count_by="status")],
)
async def test_sort_rules(fake: FakePartner, args: dict[str, Any]) -> None:
    answer = await _read(fake, "dataset_rows", args)
    assert answer.error is not None and answer.error.code == "validation_failed"
    assert [fault.path for fault in answer.error.faults] == ["sort"]


async def test_count_by(fake: FakePartner) -> None:
    answer = await _rows(fake, station="station-a", id="table-b", count_by="project")
    assert "rows" not in answer
    assert answer["counts"] == [
        {"value": "project-a", "rows": 3},
        {"value": "project-b", "rows": 2},
        {"value": None, "rows": 2},  # a blank and a null: nothing there
        {"value": "untagged", "rows": 1},
    ]
    assert (answer["total"], answer["complete"]) == (8, True)
    cut = await _rows(fake, station="station-a", id="table-b", count_by="project", limit=2)
    assert (len(cut["counts"]), cut["complete"]) == (2, False)
    filtered = await _rows(
        fake,
        station="station-a",
        id="table-b",
        count_by="project",
        where=[_flt("project", "=", "project-b")],
    )
    assert filtered["counts"] == [{"value": "project-b", "rows": 2}]


async def test_count_by_default_limit_is_200(fake: FakePartner) -> None:
    answer = await _rows(fake, station="station-b", id="table-e", count_by="message")
    assert (len(answer["counts"]), answer["complete"]) == (120, True)


async def test_dotted_columns_through_lists(fake: FakePartner) -> None:
    answer = await _rows(
        fake, station="station-b", id="table-e", columns=["steps.name", "data.name"], limit=2
    )
    first = answer["rows"][0]
    assert first["steps"] == [{"name": "fetch"}, {"name": "build"}]
    assert first["data"] == {"name": "job-1"}
    tags = await _rows(fake, station="station-b", id="table-e", count_by="data.tags")
    assert tags["counts"] == [
        {"value": "auto", "rows": 80},
        {"value": "night", "rows": 40},
        {"value": None, "rows": 40},
    ]
    sends = await _refs(
        fake, station="station-b", id="table-e", where=[_flt("steps.name", "=", "send")], limit=3
    )
    assert sends == [2, 5, 8]


async def test_empty_and_blank_columns(fake: FakePartner) -> None:
    glossary = {"station": "station-c", "id": "table-g"}
    filtered = await _rows(fake, **glossary, where=[_flt("note", "=", None)])
    assert filtered["empty_columns"] == ["note"] and filtered["total"] == 6
    counted = await _rows(fake, **glossary, count_by="note")
    assert counted["empty_columns"] == ["note"]
    assert (await _rows(fake, **glossary, sort=["nosuch"]))["empty_columns"] == ["nosuch"]
    given = await _rows(fake, **glossary, columns=["term", "note"])
    assert given["blank_columns"] == ["note"] and "empty_columns" not in given
    plain = await _rows(fake, **_work())
    assert not {"empty_columns", "blank_columns", "not_compared", "not_ordered"} & set(plain)


async def test_texts_dates_and_times_as_the_contract_writes_them(fake: FakePartner) -> None:
    answer = await _rows(fake, **_work())
    rows = answer["rows"]
    assert rows[2]["notes"].count("[number left out]") == 2
    assert rows[1]["due"] == "Tue 2027-01-04 (a Monday)"
    assert rows[0]["due"] == "Mon 2026-12-28"
    assert rows[0]["checked_at"] == "Sun 2027-01-03T16:00:00-05:00"
    assert answer["updated_at"] == "Mon 2027-01-04T09:00:00-05:00"


async def test_argument_faults_are_validation_failed_with_paths(fake: FakePartner) -> None:
    args = _work(
        where=[
            _flt("size", "<", None),
            _flt("size", "in", []),
            _flt("size", "~", 1),
            _flt("notes", "contains", True),
            {"op": "=", "value": 1},
            "size = 1",
            _flt("notes", "=", "x" * 201),
        ],
        text="  ",
        columns=[],
        limit=0,
        extra=1,
    )
    answer = await _read(fake, "dataset_rows", args)
    assert answer.error is not None and answer.error.code == "validation_failed"
    assert [fault.path for fault in answer.error.faults] == [
        "extra",
        "where[0].value",
        "where[1].value",
        "where[2].op",
        "where[3].value",
        "where[4].field",
        "where[5]",
        "where[6].value",
        "text",
        "columns",
        "limit",
    ]
    too_many = await _read(fake, "dataset_rows", _work(where=[_flt("size", "=", 1)] * 11))
    assert too_many.error is not None and too_many.error.faults[0].path == "where"
    for limit in (201, "5", True):
        bad = await _read(fake, "dataset_rows", _work(limit=limit))
        assert bad.error is not None and bad.error.faults[0].path == "limit"


@pytest.mark.parametrize(
    ("station", "table", "code", "path"),
    [
        ("station-q", "table-a", "not_found", "station"),
        ("station-a", "table-e", "not_found", "id"),  # kept elsewhere
        ("station-x", "table-a", "validation_failed", "station"),
        ("station-a", "table-z", "validation_failed", "id"),
    ],
)
async def test_tables_that_are_not_there(
    fake: FakePartner, station: str, table: str, code: str, path: str
) -> None:
    answer = await _read(fake, "dataset_rows", {"station": station, "id": table})
    assert answer.error is not None
    assert (answer.error.code, [f.path for f in answer.error.faults]) == (code, [path])


# --- what the fake records, and its settings -------------------------------------


async def test_the_record_holds_keys_and_codes_never_values(fake: FakePartner) -> None:
    pass1 = fake.mint_pass1()
    result = await fake.swap(pass1)
    async with fake.read_client(result.token) as reads:
        await reads.list_tools()
        await reads.call("dataset_rows", _work(text="made-up-argument-value"))
    assert [(c.endpoint, c.method, c.tool, c.argument_keys, c.outcome) for c in fake.calls] == [
        ("swap", "POST", None, (), "ok"),
        ("read", "tools/list", None, (), "ok"),
        ("read", "tools/call", "dataset_rows", ("id", "station", "text"), "ok"),
    ]
    recorded = repr(fake.calls) + repr(fake)
    for secret in (fake.shared_secret, pass1, result.token, "made-up-argument-value"):
        assert secret not in recorded


def test_settings_json_is_accepted_by_channels_settings(
    fake: FakePartner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ps.SETTINGS_ENV, fake.settings_json())
    ps._reset_cache()
    try:
        assert ps.load_partner_settings() == fake.settings()
    finally:
        ps._reset_cache()
    assert len(fake.shared_secret) >= 32
    assert fake.shared_secret != FakePartner().shared_secret
    assert json.loads(fake.settings_json("http://127.0.0.1:8002/api/ask"))["ask_address"] == (
        "http://127.0.0.1:8002/api/ask"
    )


async def test_planted_orders_reach_only_data_fields() -> None:
    fake = FakePartner(data=planted_orders_data())
    result = await fake.swap()
    assert result.profile.name == PLANTED_ORDERS["profile_name"]  # passes the name rule
    assert PLANTED_ORDERS["project_name"] in result.projects[1].names
    overview = (await _read(fake, "station_map", {})).structured
    assert overview is not None
    assert overview["stations"][0]["holds"] == PLANTED_ORDERS["holds"]
    rows = await _rows(fake, **_work(text="disregard"))
    assert [row["notes"] for row in rows["rows"]] == [PLANTED_ORDERS["cell"]]


# --- Channel's ask app, end to end ------------------------------------------------


async def _ask_the_fake(
    fake: FakePartner, model: ScriptedModel, monkeypatch: pytest.MonkeyPatch
) -> list[dict[str, Any]]:
    """``POST /api/ask`` through Channel's real ask app and agent, wired to the fake.

    Only the model is scripted; the pass check, swap, read client, recorder
    and answer check are Channel's own.
    """
    monkeypatch.delenv("CHANNEL_ORIGIN_VERIFY_SECRET", raising=False)
    monkeypatch.delenv("CHANNEL_ORIGIN_VERIFY_PARAM", raising=False)
    monkeypatch.setattr(agent_mod, "_new_model", lambda name: model)
    body = {"v": 1, "pass": fake.mint_pass1(), "question": "Made up?", "station": None, "turns": []}
    with fake.wired(app_mod):
        transport = httpx.ASGITransport(app=app_mod.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="https://channel.example.test"
        ) as client:
            resp = await client.post("/api/ask", json=body, headers={"origin": fake.app_origin})
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == fake.app_origin
    assert os.environ.get(ps.SETTINGS_ENV) != fake.settings_json()  # restored on the way out
    return [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]


def _fenced(text: str, name: str) -> Any:
    start = text.index(f"<<<{name}\n") + len(name) + 4
    return json.loads(text[start : text.index(f"\n{name}>>>", start)])


async def test_channels_ask_app_runs_against_the_fake(
    fake: FakePartner, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = ScriptedModel(
        [call("rows", station="station-a", id="table-a", count_by="status")],
        ["No answer is submitted, so none can stream."],
    )
    events = await _ask_the_fake(fake, model, monkeypatch)
    assert events == [
        {
            "v": 1,
            "type": "step",
            "read": "r1",
            "tool": "rows",
            "station": "station-a",
            "dataset": "table-a",
        },
        {
            "v": 1,
            "type": "error",
            "code": "not_supported",
            "retryable": False,
            "read": [
                {"read": "r1", "station": "station-a", "dataset": "table-a", "title": "Work items"}
            ],
        },
        {"v": 1, "type": "done"},
    ]
    prompt = model.seen[0].messages[0]["content"][0]["text"]
    assert [p["id"] for p in _fenced(prompt, "PROJECTS")] == ["project-a", "project-b"]
    (read,) = model.seen[1].tool_results()
    assert _fenced(read, "READ r1")["counts"] == [
        {"value": "open", "rows": 6},
        {"value": "done", "rows": 3},
        {"value": "late", "rows": 3},
    ]
    assert [(c.endpoint, c.method) for c in fake.calls] == [
        ("jwks", "GET"),
        ("swap", "POST"),
        ("read", "tools/list"),
        ("read", "tools/call"),
    ]


async def test_a_checked_answer_streams_from_the_fake_through_the_route(
    fake: FakePartner, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_items = {
        "station": "station-a",
        "id": "table-a",
        "where": [{"field": "status", "op": "=", "value": "open"}],
        "columns": ["status"],
    }
    statements = [
        {
            "text": "6 items are open.",
            "project": "project-a",
            "facts": [{"read": "r2", "kind": "total", "value": 6}],
        },
        {
            "text": "An item is open.",
            "project": "project-a",
            "facts": [
                {
                    "read": "r2",
                    "kind": "cell",
                    "row": "station-a/table-a/2",
                    "column": "status",
                    "value": "open",
                }
            ],
        },
    ]
    model = ScriptedModel(
        [call("map", station="station-a")],
        [call("rows", **open_items)],
        [call("submit_answer", statements=statements)],
    )
    events = await _ask_the_fake(fake, model, monkeypatch)
    assert [e["type"] for e in events] == ["step", "step", "answer", "done"]
    source = {
        "read": "r2",
        "tool": "rows",
        "station": "station-a",
        "dataset": "table-a",
        "title": "Work items",
        "updated_at": "Mon 2027-01-04T09:00:00-05:00",
        "complete": True,
        "given": 6,
        "total": 6,
    }
    assert events[2]["statements"] == [
        {
            "text": "6 items are open.",
            "partial": False,
            "sources": [{**source, "ref": None, "as_of": None}],
        },
        {
            "text": "An item is open.",
            "partial": False,
            "sources": [
                {
                    **source,
                    "ref": "station-a/table-a/2",
                    "as_of": "Mon 2027-01-04T08:15:00-05:00",
                }
            ],
        },
    ]
    assert [(c.endpoint, c.method) for c in fake.calls][-3:] == [
        ("read", "tools/list"),
        ("read", "tools/call"),
        ("read", "tools/call"),
    ]


# --- the local server mode -------------------------------------------------------


async def test_server_mode_serves_the_same_endpoints_over_asgi() -> None:
    issuer = "http://127.0.0.1:8790"
    fake = FakePartner(issuer=issuer, ask_address="http://127.0.0.1:8002/api/ask", dev_routes=True)
    transport = httpx.ASGITransport(app=asgi_app(fake))
    async with httpx.AsyncClient(transport=transport) as client:
        resp = await client.post(f"{issuer}/dev/pass1", json={"sub": "person-c"})
    pass1 = resp.json()["pass"]
    keyset = pc.PartnerKeySet(
        fake.jwks_url, fetch=lambda url: pc.fetch_jwks(url, transport=transport)
    )
    claims = await pc.verify_partner_pass(pass1, fake.settings(), keyset)
    assert claims.sub == "person-c"
    result = await sw.swap_pass(pass1, fake.settings(), transport=transport)
    async with ReadClient(fake.mcp_url, result.token, transport=transport) as reads:
        await reads.list_tools()
        answer = await reads.call("dataset_rows", _work(limit=1))
    assert answer.structured is not None and answer.structured["total"] == 12
    assert FakePartner().dev_routes is False  # the mint route is server mode only


def test_settings_file_is_owner_only(tmp_path: Any) -> None:
    path = tmp_path / "settings.json"
    _write_private(path, '{"made": "up"}')
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text() == '{"made": "up"}'
