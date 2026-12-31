# Copyright (c) 2026 John Carter. All rights reserved.
"""The ask route's request body, contract v1 §6 (#661).

The partner's browser sends one UTF-8 JSON object of at most 7,500 bytes:
``v``, ``pass``, ``question``, ``station`` and ``turns``. Every field is
required, unknown extra fields are ignored (rule 1.4), and anything else
is ``question_invalid`` (422), because the app has to fix its request.

The pass is only checked for its type here. Whether it is a valid pass 1
is :mod:`channel.partner_ask.pass_check`'s question, asked later in §8's
order.

Refusal reasons name the rule that failed, never a value.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from channel.partner_ask.errors import QUESTION_INVALID, Refused

MAX_BODY_BYTES = 7_500
MAX_QUESTION_CHARS = 1_000
MAX_STATION_CHARS = 64
MAX_TURNS = 6
MAX_TURN_ANSWER_BYTES = 600

_FIELDS = ("v", "pass", "question", "station", "turns")


@dataclass(frozen=True)
class Turn:
    """An earlier question and its answer: data for the model, never a source."""

    question: str
    answer: str


@dataclass(frozen=True)
class AskRequest:
    """A request that passed §6's rules. ``question`` is trimmed."""

    pass_token: str = field(repr=False)
    question: str
    station: str | None
    turns: tuple[Turn, ...]


def _invalid(reason: str) -> Refused:
    return Refused(QUESTION_INVALID, reason)


def _encodable(value: str, name: str) -> None:
    """Refuse text that isn't valid Unicode, such as a lone surrogate.

    ``"\\ud800"`` is valid JSON, so ``json.loads`` accepts it, but it can't be
    encoded as UTF-8. Caught here it is the app's 422 to fix, not an encode
    error further on.
    """
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise _invalid(f"{name} is not valid text") from None


def _question(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise _invalid(f"{name} is not a string")
    _encodable(value, name)
    text = value.strip()
    if not text:
        raise _invalid(f"{name} is empty")
    if len(text) > MAX_QUESTION_CHARS:
        raise _invalid(f"{name} is too long")
    return text


def _station(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid("station is not a string or null")
    if len(value) > MAX_STATION_CHARS:
        raise _invalid("station is too long")
    _encodable(value, "station")
    # A key Channel can't match counts as null (§6); an empty one never can.
    return value or None


def _turn(value: Any) -> Turn:
    if not isinstance(value, dict):
        raise _invalid("a turn is not an object")
    if "question" not in value or "answer" not in value:
        raise _invalid("a turn is missing a field")
    answer = value["answer"]
    if not isinstance(answer, str):
        raise _invalid("a turn's answer is not a string")
    _encodable(answer, "a turn's answer")
    if len(answer.encode("utf-8")) > MAX_TURN_ANSWER_BYTES:
        raise _invalid("a turn's answer is too long")
    return Turn(question=_question(value["question"], "a turn's question"), answer=answer)


def _turns(value: Any) -> tuple[Turn, ...]:
    if not isinstance(value, list):
        raise _invalid("turns is not a list")
    if len(value) > MAX_TURNS:
        raise _invalid("too many turns")
    return tuple(_turn(item) for item in value)


def parse_ask_request(raw: bytes) -> AskRequest:
    """Check ``raw`` against §6, or raise :class:`Refused` with ``question_invalid``."""
    if len(raw) > MAX_BODY_BYTES:
        raise _invalid("body over the size limit")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _invalid("body is not UTF-8 JSON") from None
    if not isinstance(data, dict):
        raise _invalid("body is not a JSON object")
    for name in _FIELDS:
        if name not in data:
            raise _invalid(f"{name} is missing")
    v = data["v"]
    if type(v) is not int or v != 1:
        raise _invalid("v is not 1")
    pass_token = data["pass"]
    if not isinstance(pass_token, str):
        raise _invalid("pass is not a string")
    return AskRequest(
        pass_token=pass_token,
        question=_question(data["question"], "question"),
        station=_station(data["station"]),
        turns=_turns(data["turns"]),
    )
