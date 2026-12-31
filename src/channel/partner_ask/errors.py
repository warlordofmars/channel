# Copyright (c) 2026 John Carter. All rights reserved.
"""Refusals and stream stops for the partner ask path (#661).

Two ways a question ends early, matching contract v1 §8
(``docs/contracts/partner-ask-v1.md``):

- **Before the stream opens**, :class:`Refused` carries a :class:`Refusal`:
  an HTTP status and a rule-1.3 body. The route turns it into an ordinary
  JSON answer.
- **After the stream opens**, :class:`StreamStop` carries one of the
  stream ``error`` codes. The stream turns it into an ``error`` event and
  then ``done``.

Each carries a ``reason`` for the log line. A reason is Channel's own
short text, plus at most an exception's type name or one of Channel's
codes. It never holds a pass, the secret, a question, a turn, a tool's
arguments or answer, model text, an exception's message, or the partner's
wording (contract rule 1.6). A ``StreamStop``'s reason is logged as
``stop=`` on the question's end line, through ``stream.log_detail``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Refusal:
    """A pre-stream refusal: its status and the fields of its body."""

    status: int
    code: str
    retryable: bool
    extra: tuple[tuple[str, int | str], ...] = ()

    def body(self) -> dict[str, object]:
        """The rule-1.3 body: ``v``, ``code``, ``retryable`` and the named extras."""
        return {"v": 1, "code": self.code, "retryable": self.retryable, **dict(self.extra)}


QUESTION_INVALID = Refusal(422, "question_invalid", False)
ASK_OFF = Refusal(503, "ask_off", False)
PASS_INVALID = Refusal(401, "pass_invalid", True)
PASS_USED = Refusal(409, "pass_used", True)
UNAVAILABLE = Refusal(503, "unavailable", True)


def too_many(retry_after: int) -> Refusal:
    """Channel's own backstop (§9): 429 ``too_many`` with ``retry_after`` in seconds."""
    return Refusal(429, "too_many", True, (("retry_after", retry_after),))


def daily_limit(resets_at: str) -> Refusal:
    """The partner's day limit, passed on with its ``resets_at`` (§3)."""
    return Refusal(429, "daily_limit", False, (("resets_at", resets_at),))


class Refused(Exception):
    """Ends the request before the stream opens, with ``refusal``."""

    def __init__(self, refusal: Refusal, reason: str) -> None:
        super().__init__(reason)
        self.refusal = refusal
        self.reason = reason


# The stream ``error`` codes of §8 and whether each is retryable.
STREAM_CODES: dict[str, bool] = {
    "not_supported": False,
    "model_busy": True,
    "timed_out": True,
    "ask_off": False,
    "unavailable": True,
}


class StreamStop(Exception):
    """Ends an open stream with an ``error`` event of ``code``."""

    def __init__(self, code: str, reason: str) -> None:
        if code not in STREAM_CODES:
            raise ValueError(f"not a stream error code: {code}")
        super().__init__(reason)
        self.code = code
        self.reason = reason

    @property
    def retryable(self) -> bool:
        return STREAM_CODES[self.code]
