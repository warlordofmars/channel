# Copyright (c) 2026 John Carter. All rights reserved.
"""The ask route's request rules, contract v1 §6 (#661).

Every refusal here is ``question_invalid`` (422): the app has to fix its
request. Values are made up.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from channel.partner_ask import errors
from channel.partner_ask.request import MAX_BODY_BYTES, AskRequest, Turn, parse_ask_request

GOOD: dict[str, Any] = {
    "v": 1,
    "pass": "made.up.pass",
    "question": "  What is late this week?  ",
    "station": "station-a",
    "turns": [{"question": "And last week?", "answer": "Two items."}],
}


def _body(**changes: Any) -> bytes:
    data = dict(GOOD)
    for key, value in changes.items():
        if value is _DROP:
            data.pop(key)
        else:
            data[key] = value
    return json.dumps(data).encode()


_DROP = object()


def _refused(raw: bytes) -> str:
    with pytest.raises(errors.Refused) as caught:
        parse_ask_request(raw)
    assert caught.value.refusal is errors.QUESTION_INVALID
    return caught.value.reason


def test_a_good_request_parses_and_trims_the_question() -> None:
    req = parse_ask_request(_body())
    assert req == AskRequest(
        pass_token="made.up.pass",
        question="What is late this week?",
        station="station-a",
        turns=(Turn(question="And last week?", answer="Two items."),),
    )


def test_repr_hides_the_pass() -> None:
    assert "made.up.pass" not in repr(parse_ask_request(_body()))


def test_unknown_fields_are_ignored() -> None:
    raw = json.dumps({**GOOD, "extra": {"x": 1}, "turns": [{**GOOD["turns"][0], "more": 2}]})
    assert parse_ask_request(raw.encode()).question == "What is late this week?"


def test_station_may_be_null_and_no_turns() -> None:
    req = parse_ask_request(_body(station=None, turns=[]))
    assert req.station is None
    assert req.turns == ()


def test_an_empty_station_counts_as_null() -> None:
    assert parse_ask_request(_body(station="")).station is None


def test_body_size_limit_is_exact() -> None:
    padding = MAX_BODY_BYTES - len(_body(question="q"))
    at_limit = _body(question="q" + " " * padding)
    assert len(at_limit) == MAX_BODY_BYTES
    assert parse_ask_request(at_limit).question == "q"
    assert "size" in _refused(at_limit + b" ")


@pytest.mark.parametrize(
    "raw",
    [b"", b"not json", b"\xff\xfe", b"[1, 2]", b'"text"', b"null"],
    ids=["empty", "not-json", "not-utf8", "list", "string", "null"],
)
def test_not_a_json_object(raw: bytes) -> None:
    _refused(raw)


@pytest.mark.parametrize("field", ["v", "pass", "question", "station", "turns"])
def test_every_field_is_required(field: str) -> None:
    assert field in _refused(_body(**{field: _DROP}))


@pytest.mark.parametrize("v", [2, 0, True, "1", 1.0, None])
def test_v_must_be_the_integer_one(v: Any) -> None:
    assert "v" in _refused(_body(v=v))


@pytest.mark.parametrize("value", [None, 1, ["a"], {"a": 1}])
def test_pass_must_be_a_string(value: Any) -> None:
    assert "pass" in _refused(_body(**{"pass": value}))


@pytest.mark.parametrize("question", ["", "   ", "\n\t", None, 3, ["q"]])
def test_question_must_be_non_empty_text(question: Any) -> None:
    assert "question" in _refused(_body(question=question))


def test_question_length_counts_characters_after_trimming() -> None:
    assert len(parse_ask_request(_body(question=" " + "é" * 1000 + " ")).question) == 1000
    assert "question" in _refused(_body(question="é" * 1001))


@pytest.mark.parametrize("station", [1, ["s"], {"s": 1}, "s" * 65])
def test_station_rules(station: Any) -> None:
    assert "station" in _refused(_body(station=station))


def test_station_at_64_characters_is_fine() -> None:
    assert parse_ask_request(_body(station="s" * 64)).station == "s" * 64


@pytest.mark.parametrize("turns", [None, "t", {"question": "q"}])
def test_turns_must_be_a_list(turns: Any) -> None:
    assert "turns" in _refused(_body(turns=turns))


def test_at_most_six_turns() -> None:
    six = [{"question": f"q{i}", "answer": "a"} for i in range(6)]
    assert len(parse_ask_request(_body(turns=six)).turns) == 6
    assert "turns" in _refused(_body(turns=[*six, {"question": "q", "answer": "a"}]))


@pytest.mark.parametrize(
    "turn",
    [
        "text",
        {"answer": "a"},
        {"question": "q"},
        {"question": "", "answer": "a"},
        {"question": "  ", "answer": "a"},
        {"question": "q" * 1001, "answer": "a"},
        {"question": 1, "answer": "a"},
        {"question": "q", "answer": None},
        {"question": "q", "answer": "a" * 601},
        {"question": "q", "answer": "é" * 301},
    ],
    ids=[
        "not-object",
        "no-question",
        "no-answer",
        "empty-question",
        "blank-question",
        "long-question",
        "question-type",
        "answer-type",
        "answer-601-bytes",
        "answer-602-bytes-in-301-chars",
    ],
)
def test_turn_rules(turn: Any) -> None:
    assert "turn" in _refused(_body(turns=[turn]))


def test_turn_answer_limit_is_600_utf8_bytes() -> None:
    req = parse_ask_request(_body(turns=[{"question": "q", "answer": "é" * 300}]))
    assert req.turns[0].answer == "é" * 300


def test_an_empty_earlier_answer_is_allowed() -> None:
    assert parse_ask_request(_body(turns=[{"question": "q", "answer": ""}])).turns[0].answer == ""


def test_reasons_never_hold_values() -> None:
    secretish = "made.up.pass.value"
    reason = _refused(_body(**{"pass": 5, "question": secretish}))
    assert secretish not in reason


# A lone surrogate is valid JSON (``"\ud800"``) but not valid text: it can't
# be encoded as UTF-8. A JS app can produce one by cutting a string between
# the halves of a pair. It is the app's request to fix, so 422, never a
# retryable 503 from an encode error further on (review of #661).
_SURROGATE_BODIES = {
    "question": b'{"v":1,"pass":"p","question":"q \\ud800","station":null,"turns":[]}',
    "station": b'{"v":1,"pass":"p","question":"q","station":"\\udc00","turns":[]}',
    "turn-question": (
        b'{"v":1,"pass":"p","question":"q","station":null,'
        b'"turns":[{"question":"\\ud800","answer":"a"}]}'
    ),
    "turn-answer": (
        b'{"v":1,"pass":"p","question":"q","station":null,'
        b'"turns":[{"question":"q","answer":"\\ud800"}]}'
    ),
}


@pytest.mark.parametrize("field", list(_SURROGATE_BODIES))
def test_text_that_is_not_valid_unicode_is_question_invalid(field: str) -> None:
    _refused(_SURROGATE_BODIES[field])


def test_a_proper_surrogate_pair_is_fine() -> None:
    raw = b'{"v":1,"pass":"p","question":"q \\ud83d\\ude00","station":null,"turns":[]}'
    assert parse_ask_request(raw).question == "q \U0001f600"
