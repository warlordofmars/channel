# Copyright (c) 2026 John Carter. All rights reserved.
"""Unit tests for ``channel.partner_ask.settings`` (#655).

The partner settings are the one private entry that turns the partner ask
path on. Every value here is made up; no test may hold a real partner
address. The rule under test throughout is **fail closed**: anything that
is not an explicit, valid, enabled entry means "off", and the reason is
logged without the values.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest

from channel.partner_ask import settings as ps
from channel.startup import PLACEHOLDER_VALUE

_SECRET = "made-up-shared-secret-" + "x" * 32

GOOD: dict[str, Any] = {
    "enabled": True,
    "issuer": "https://partner.example.test",
    "ask_address": "https://channel.example.test/api/ask",
    "app_origin": "https://app.partner.example.test",
    "shared_secret": _SECRET,
}


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CHANNEL_PARTNER_ASK_SETTINGS", raising=False)
    monkeypatch.delenv("CHANNEL_PARTNER_ASK_PARAM", raising=False)

    def _no_ssm(name: str) -> str:
        raise AssertionError(f"unexpected SSM read of {name}")

    monkeypatch.setattr(ps, "_ssm_param", _no_ssm)
    ps._reset_cache()


def _set(monkeypatch: pytest.MonkeyPatch, value: Any) -> None:
    raw = value if isinstance(value, str) else json.dumps(value)
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_SETTINGS", raw)


def _with(**changes: Any) -> dict[str, Any]:
    out = dict(GOOD)
    out.update(changes)
    return out


def test_valid_settings_load_and_derive_the_partner_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, GOOD)
    s = ps.load_partner_settings()
    assert s is not None
    assert s.issuer == "https://partner.example.test"
    assert s.ask_address == "https://channel.example.test/api/ask"
    assert s.app_origin == "https://app.partner.example.test"
    assert s.shared_secret == _SECRET
    assert s.jwks_url == "https://partner.example.test/oauth/jwks"
    assert s.swap_url == "https://partner.example.test/oauth/ask/swap"
    assert s.mcp_url == "https://partner.example.test/mcp/ask"


def test_nothing_configured_is_off_without_reading_ssm() -> None:
    # The autouse fixture makes any SSM read fail the test.
    assert ps.load_partner_settings() is None


def test_the_named_ssm_parameter_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_PARAM", "/channel/test/partner-ask")
    reads: list[str] = []

    def _fake(name: str) -> str:
        reads.append(name)
        return json.dumps(GOOD)

    monkeypatch.setattr(ps, "_ssm_param", _fake)
    assert ps.load_partner_settings() is not None
    assert reads == ["/channel/test/partner-ask"]


def test_an_ssm_read_failure_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_PARAM", "/channel/test/partner-ask")

    def _boom(name: str) -> str:
        raise RuntimeError("ssm unavailable")

    monkeypatch.setattr(ps, "_ssm_param", _boom)
    assert ps.load_partner_settings() is None


def test_a_placeholder_parameter_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, PLACEHOLDER_VALUE)
    assert ps.load_partner_settings() is None


@pytest.mark.parametrize("raw", ["not json", "[]", "null", "42", '"text"'])
def test_a_value_that_is_not_a_json_object_is_off(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    _set(monkeypatch, raw)
    assert ps.load_partner_settings() is None


@pytest.mark.parametrize("enabled", [False, "true", 1, None])
def test_only_a_literal_true_enables_it(monkeypatch: pytest.MonkeyPatch, enabled: Any) -> None:
    _set(monkeypatch, _with(enabled=enabled))
    assert ps.load_partner_settings() is None


@pytest.mark.parametrize(
    "field", ["enabled", "issuer", "ask_address", "app_origin", "shared_secret"]
)
def test_a_missing_field_is_off(monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    value = dict(GOOD)
    del value[field]
    _set(monkeypatch, value)
    assert ps.load_partner_settings() is None


@pytest.mark.parametrize("field", ["issuer", "ask_address", "app_origin", "shared_secret"])
def test_a_placeholder_field_is_off(monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    _set(monkeypatch, _with(**{field: PLACEHOLDER_VALUE}))
    assert ps.load_partner_settings() is None


@pytest.mark.parametrize("field", ["issuer", "app_origin"])
@pytest.mark.parametrize(
    "bad",
    [
        "http://partner.example.test",
        "https://partner.example.test/",
        "https://partner.example.test/path",
        "https://partner.example.test?q=1",
        "https://partner.example.test#frag",
        "https://user@partner.example.test",
        "https://",
        "partner.example.test",
        42,
    ],
)
def test_origins_must_be_bare_https_origins(
    monkeypatch: pytest.MonkeyPatch, field: str, bad: Any
) -> None:
    _set(monkeypatch, _with(**{field: bad}))
    assert ps.load_partner_settings() is None


@pytest.mark.parametrize(
    "origin",
    ["http://localhost:8001", "http://127.0.0.1:5173", "https://partner.example.test:8443"],
)
def test_local_http_origins_and_ports_are_accepted(
    monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    _set(monkeypatch, _with(issuer=origin, app_origin=origin))
    s = ps.load_partner_settings()
    assert s is not None
    assert s.jwks_url == f"{origin}/oauth/jwks"


@pytest.mark.parametrize(
    "bad",
    [
        "http://channel.example.test/api/ask",
        "https://channel.example.test/api/ask/",
        "https://channel.example.test/api/other",
        "https://channel.example.test/api/ask?x=1",
        "https://channel.example.test/api/ask#f",
        "https://channel.example.test",
        None,
    ],
)
def test_the_ask_address_must_be_an_exact_ask_url(
    monkeypatch: pytest.MonkeyPatch, bad: Any
) -> None:
    _set(monkeypatch, _with(ask_address=bad))
    assert ps.load_partner_settings() is None


@pytest.mark.parametrize("bad", ["short", "", 123, None])
def test_the_shared_secret_must_be_a_long_string(monkeypatch: pytest.MonkeyPatch, bad: Any) -> None:
    _set(monkeypatch, _with(shared_secret=bad))
    assert ps.load_partner_settings() is None


def test_unknown_extra_fields_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, _with(note="anything"))
    assert ps.load_partner_settings() is not None


def test_the_secret_never_appears_in_the_settings_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, GOOD)
    s = ps.load_partner_settings()
    assert s is not None
    assert _SECRET not in repr(s)


def _spy_logger(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Mock the module logger rather than using ``caplog``.

    The ``channel`` logger sets ``propagate = False`` in ``logging_config``,
    so whether ``caplog`` sees a record depends on suite ordering. Same
    approach as ``test_auth_google.py``.
    """
    spy = MagicMock()
    monkeypatch.setattr(ps, "logger", spy)
    return spy


def _warning_text(spy: MagicMock) -> str:
    return "\n".join(
        str(call.args[0]) % tuple(call.args[1:]) for call in spy.warning.call_args_list
    )


def test_a_failure_logs_the_reason_and_never_the_values(monkeypatch: pytest.MonkeyPatch) -> None:
    distinctive = "https://distinctive-partner.example.test/not-an-origin"
    spy = _spy_logger(monkeypatch)
    _set(monkeypatch, _with(issuer=distinctive))
    assert ps.load_partner_settings() is None
    text = _warning_text(spy)
    assert "issuer" in text
    assert distinctive not in text
    assert _SECRET not in text


def test_an_ssm_failure_logs_the_error_type_not_its_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_PARAM", "/channel/test/partner-ask")
    spy = _spy_logger(monkeypatch)

    def _boom(name: str) -> str:
        raise RuntimeError("detail that must not be logged")

    monkeypatch.setattr(ps, "_ssm_param", _boom)
    assert ps.load_partner_settings() is None
    text = _warning_text(spy)
    assert "RuntimeError" in text
    assert "detail that must not be logged" not in text


def test_the_result_is_cached_for_a_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_PARAM", "/channel/test/partner-ask")
    reads: list[str] = []

    def _fake(name: str) -> str:
        reads.append(name)
        return json.dumps(GOOD)

    now = [1000.0]
    monkeypatch.setattr(ps, "_ssm_param", _fake)
    monkeypatch.setattr(ps, "_clock", lambda: now[0])

    assert ps.load_partner_settings() is not None
    now[0] += 59
    assert ps.load_partner_settings() is not None
    assert len(reads) == 1
    now[0] += 1
    assert ps.load_partner_settings() is not None
    assert len(reads) == 2


def test_an_off_result_is_cached_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_PARAM", "/channel/test/partner-ask")
    reads: list[str] = []

    def _fake(name: str) -> str:
        reads.append(name)
        return PLACEHOLDER_VALUE

    now = [1000.0]
    monkeypatch.setattr(ps, "_ssm_param", _fake)
    monkeypatch.setattr(ps, "_clock", lambda: now[0])

    assert ps.load_partner_settings() is None
    now[0] += 30
    assert ps.load_partner_settings() is None
    assert len(reads) == 1


@pytest.mark.parametrize("field", ["issuer", "ask_address"])
def test_an_unparseable_url_is_off(monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    _set(monkeypatch, _with(**{field: "https://[::1"}))
    assert ps.load_partner_settings() is None


# --- review findings on #658: malformed values that urlsplit tolerates -------


@pytest.mark.parametrize("field", ["issuer", "app_origin"])
@pytest.mark.parametrize(
    "bad",
    [
        "https://partner.example.test:abc",
        "https://partner.example.test:99999",
        "https://partner.example.test\n",
        " https://partner.example.test",
        "https://partner.example.test ",
        "https://partner.exa\tmple.test",
        "https://partner.example.test?",
        "https://partner.example.test#",
        "https://pärtner.example.test",
    ],
)
def test_origins_with_bad_ports_stray_characters_or_empty_query_are_off(
    monkeypatch: pytest.MonkeyPatch, field: str, bad: str
) -> None:
    _set(monkeypatch, _with(**{field: bad}))
    assert ps.load_partner_settings() is None


@pytest.mark.parametrize(
    "bad",
    [
        "https://channel.example.test/api/ask?",
        "https://channel.example.test/api/ask#",
        "https://channel.example.test/api/ask\n",
        "https://channel.example.test:abc/api/ask",
    ],
)
def test_ask_addresses_with_stray_characters_or_bad_ports_are_off(
    monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    _set(monkeypatch, _with(ask_address=bad))
    assert ps.load_partner_settings() is None


@pytest.mark.parametrize(
    "bad",
    [
        "x" * 40 + "\n",
        "x" * 40 + " ",
        " " * 40,
        "x" * 20 + " " + "x" * 20,
        "é" * 40,
        "x" * 39 + "\x00",
    ],
)
def test_the_secret_must_be_printable_ascii_without_whitespace(
    monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    # It becomes an HTTP header value; one an HTTP library rejects would put
    # the secret into an exception message.
    _set(monkeypatch, _with(shared_secret=bad))
    assert ps.load_partner_settings() is None


# ---------------------------------------------------------------------------
# The browser origin outlives the switch (#661)
#
# The ask route must answer ``ask_off`` in a form the partner's browser can
# read, which needs the one ``Access-Control-Allow-Origin``. So a settings
# entry that is switched off, or broken in some other field, still yields
# its ``app_origin`` when that field alone is valid. Everything else stays
# fail-closed: ``settings`` is ``None`` whenever the path is off.
# ---------------------------------------------------------------------------


def test_state_of_valid_settings_holds_both(monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, GOOD)
    state = ps.load_partner_state()
    assert state.settings is not None
    assert state.settings.app_origin == GOOD["app_origin"]
    assert state.app_origin == GOOD["app_origin"]


def test_switched_off_keeps_the_origin_only(monkeypatch: pytest.MonkeyPatch) -> None:
    _set(monkeypatch, _with(enabled=False))
    state = ps.load_partner_state()
    assert state.settings is None
    assert state.app_origin == GOOD["app_origin"]


def test_off_with_only_an_origin_keeps_it(monkeypatch: pytest.MonkeyPatch) -> None:
    # The form an environment is first given: the origin, and nothing else.
    _set(monkeypatch, {"enabled": False, "app_origin": GOOD["app_origin"]})
    state = ps.load_partner_state()
    assert state.settings is None
    assert state.app_origin == GOOD["app_origin"]


def test_another_broken_field_still_keeps_a_valid_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set(monkeypatch, _with(shared_secret="short"))
    state = ps.load_partner_state()
    assert state.settings is None
    assert state.app_origin == GOOD["app_origin"]


@pytest.mark.parametrize(
    "raw",
    [
        PLACEHOLDER_VALUE,
        "not json",
        json.dumps(["a", "list"]),
        json.dumps(_with(app_origin="https://app.partner.example.test/path")),
        json.dumps(_with(app_origin=PLACEHOLDER_VALUE)),
        json.dumps({"enabled": False}),
    ],
    ids=[
        "placeholder",
        "not-json",
        "not-object",
        "origin-with-path",
        "origin-placeholder",
        "no-origin",
    ],
)
def test_no_valid_origin_means_none(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    _set(monkeypatch, raw)
    state = ps.load_partner_state()
    assert state.settings is None
    assert state.app_origin is None


def test_nothing_configured_has_no_origin() -> None:
    state = ps.load_partner_state()
    assert state.settings is None
    assert state.app_origin is None


def test_an_unreadable_parameter_has_no_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHANNEL_PARTNER_ASK_PARAM", "/channel/test/partner-ask")

    def _boom(name: str) -> str:
        raise RuntimeError("ssm down")

    monkeypatch.setattr(ps, "_ssm_param", _boom)
    state = ps.load_partner_state()
    assert state.settings is None
    assert state.app_origin is None


def test_state_is_cached_with_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(ps, "_clock", lambda: now[0])
    _set(monkeypatch, _with(enabled=False))
    first = ps.load_partner_state()
    _set(monkeypatch, GOOD)
    now[0] += 59.0
    assert ps.load_partner_state() is first
    now[0] += 2.0
    refreshed = ps.load_partner_state()
    assert refreshed.settings is not None
