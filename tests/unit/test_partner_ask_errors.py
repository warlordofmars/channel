# Copyright (c) 2026 John Carter. All rights reserved.
"""Refusal bodies and stream stops for the partner ask path (#661)."""

import pytest

from channel.partner_ask import errors


@pytest.mark.parametrize(
    ("refusal", "status", "code", "retryable"),
    [
        (errors.QUESTION_INVALID, 422, "question_invalid", False),
        (errors.ASK_OFF, 503, "ask_off", False),
        (errors.PASS_INVALID, 401, "pass_invalid", True),
        (errors.PASS_USED, 409, "pass_used", True),
        (errors.UNAVAILABLE, 503, "unavailable", True),
    ],
)
def test_fixed_refusals_match_the_contract(refusal, status, code, retryable):
    assert refusal.status == status
    assert refusal.body() == {"v": 1, "code": code, "retryable": retryable}


def test_too_many_carries_retry_after():
    refusal = errors.too_many(37)
    assert refusal.status == 429
    assert refusal.body() == {"v": 1, "code": "too_many", "retryable": True, "retry_after": 37}


def test_daily_limit_carries_resets_at():
    refusal = errors.daily_limit("2027-01-05T00:00:00-05:00")
    assert refusal.status == 429
    assert refusal.body() == {
        "v": 1,
        "code": "daily_limit",
        "retryable": False,
        "resets_at": "2027-01-05T00:00:00-05:00",
    }


def test_refused_carries_its_refusal_and_reason():
    exc = errors.Refused(errors.ASK_OFF, "settings are off")
    assert exc.refusal is errors.ASK_OFF
    assert exc.reason == "settings are off"
    assert str(exc) == "settings are off"


@pytest.mark.parametrize(
    ("code", "retryable"),
    [
        ("not_supported", False),
        ("model_busy", True),
        ("timed_out", True),
        ("ask_off", False),
        ("unavailable", True),
    ],
)
def test_stream_stop_knows_each_code(code, retryable):
    stop = errors.StreamStop(code, "why")
    assert stop.code == code
    assert stop.retryable is retryable
    assert stop.reason == "why"


def test_stream_stop_refuses_a_code_outside_the_contract():
    with pytest.raises(ValueError):
        errors.StreamStop("pass_used", "not a stream code")
