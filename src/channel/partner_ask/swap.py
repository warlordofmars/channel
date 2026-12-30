# Copyright (c) 2026 John Carter. All rights reserved.
"""The swap: pass 1 for pass 2 at the partner (#661, contract v1 §3).

Channel sends the person's verified pass 1 to the partner's swap address,
server to server, and gets back pass 2 (the read token for ``/mcp/ask``),
the assistant's profile and the partner's list of software projects.

- **One request, never resent.** ``POST <issuer>/oauth/ask/swap`` with
  Channel's shared secret as the bearer. If no answer comes, the pass may
  already be used and the question counted, so the answer is
  ``unavailable`` rather than a second try (§3 "Waiting").
- **One deadline** of 10 seconds covers the whole exchange, as in
  :func:`channel.partner_ask.pass_check.fetch_jwks`: httpx's own timeout
  applies to each read, so a slow drip could otherwise run far longer.
- **Read like the key set:** redirects are never followed, a compressed
  body is refused, and the body is streamed with a 64 KB cap enforced
  while reading.
- **Refusals are read by ``code``**, never by status alone: 401, 429 and
  503 each have several meanings (§3). The mapping to what Channel tells
  the app is §3's last column. ``client_invalid`` also feeds the
  ``PartnerAskSwapClientInvalid`` alarm.
- **Strict on the answer, lenient on the profile.** A missing or mistyped
  field, or a project entry outside its rule, is ``unavailable`` (rule
  1.4): the project list decides which statements may name which project,
  so a silently dropped entry would change what the answer check allows.
  The profile is display preference only, and falls back field by field.

Every failure is a :class:`~channel.partner_ask.errors.Refused`. Its
``reason`` is Channel's own short text, and one log line per swap holds
only that reason, the HTTP status and the duration (rule 1.6). Neither
ever holds either pass, the secret, the body or the partner's wording,
and an exception's text is never logged: it can carry the URL or a header.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TypeGuard

import httpx

from channel.logging_config import get_logger
from channel.metrics import record_partner_ask_swap_client_invalid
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

logger = get_logger(__name__)

SWAP_TIMEOUT_SECONDS = 10.0
MAX_SWAP_BODY_BYTES = 64 * 1024

MAX_TOKEN_CHARS = 4096
MAX_PROFILE_NAME_CHARS = 40
MAX_PROJECTS = 20
MAX_PROJECT_NAMES = 5
MAX_PROJECT_NAME_CHARS = 40
MAX_STATIONS = 20
MAX_STATION_CHARS = 64

DEFAULT_LENGTH = "short"
DEFAULT_LEAD = "answer"
_LENGTHS = ("short", "medium")
_LEADS = ("answer", "context")

_PROFILE_NAME_EXTRAS = frozenset("0123456789 -'")
_PROJECT_ID = re.compile(r"[a-z0-9-]{1,40}")
# The next midnight at home, with its offset (§3): ``2027-01-05T00:00:00-05:00``.
# ``[0-9]``, not ``\d``, which would also match other scripts' digits.
_RESETS_AT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2}"
)
# Control characters (Cc covers \n \r \x0b \x0c \x1c-\x1e \x85) and the two
# Unicode separators (U+2028 is Zl, U+2029 is Zp). Checking categories
# rather than ``len(text.splitlines()) > 1`` also catches a trailing one,
# which splitlines() drops without a second line.
_NOT_ONE_LINE = frozenset({"Cc", "Zl", "Zp"})

# Refusal codes of §3, mapped to what Channel tells the app. ``daily_limit``
# is handled apart: it carries ``resets_at`` on.
_REFUSALS: dict[str, Refusal] = {
    "too_many": UNAVAILABLE,
    "client_invalid": UNAVAILABLE,
    "request_invalid": UNAVAILABLE,
    "pass_invalid": PASS_INVALID,
    "ask_off": ASK_OFF,
    "pass_used": PASS_USED,
    "unavailable": UNAVAILABLE,
}


@dataclass(frozen=True)
class Profile:
    """How the assistant presents itself. Display preference only, never an instruction."""

    name: str | None  # None = use the default name
    length: str  # "short" | "medium"
    lead: str  # "answer" | "context"


@dataclass(frozen=True)
class Project:
    """One of the partner's software projects (§3, used by §5.2)."""

    id: str
    names: tuple[str, ...]
    stations: tuple[str, ...]


@dataclass(frozen=True)
class SwapResult:
    """What a successful swap gives this one question."""

    token: str = field(repr=False)  # pass 2: never shown in a repr or a log
    expires_in: int
    profile: Profile
    projects: tuple[Project, ...]


def _unavailable(reason: str) -> Refused:
    return Refused(UNAVAILABLE, reason)


async def swap_pass(
    pass1: str,
    settings: PartnerSettings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = SWAP_TIMEOUT_SECONDS,
) -> SwapResult:
    """Swap pass 1 for pass 2, or raise :class:`Refused`.

    Sends exactly one request and never resends it, whatever happens.
    """
    started = time.monotonic()
    try:
        try:
            status, body = await asyncio.wait_for(
                _exchange(pass1, settings, transport, timeout), timeout
            )
        except asyncio.TimeoutError:
            raise _unavailable("swap timed out") from None
        result = await _read_answer(status, body)
    except Refused as refused:
        _log_refused(refused, _elapsed_ms(started))
        raise
    logger.info(
        "partner ask swap ok",
        extra={"duration_ms": _elapsed_ms(started), "status_code": 200},
    )
    return result


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _log_refused(refused: Refused, duration_ms: int) -> None:
    # A person-level refusal (a used pass, the day's limit, the path off) is
    # an expected outcome; everything that becomes ``unavailable`` is a fault
    # on one side or the other.
    if refused.refusal == UNAVAILABLE:
        logger.warning(
            "partner ask swap failed: %s", refused.reason, extra={"duration_ms": duration_ms}
        )
    else:
        logger.info(
            "partner ask swap refused: %s", refused.reason, extra={"duration_ms": duration_ms}
        )


async def _exchange(
    pass1: str,
    settings: PartnerSettings,
    transport: httpx.AsyncBaseTransport | None,
    timeout: float,
) -> tuple[int, bytes]:
    """Send the one request and read its answer under the cap."""
    headers = {
        "Authorization": f"Bearer {settings.shared_secret}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Encoding": "identity",
    }
    content = json.dumps({"v": 1, "pass": pass1}, separators=(",", ":")).encode()
    body = bytearray()
    try:
        async with (
            httpx.AsyncClient(
                transport=transport, follow_redirects=False, timeout=timeout
            ) as client,
            client.stream("POST", settings.swap_url, headers=headers, content=content) as resp,
        ):
            status = resp.status_code
            if 300 <= status < 400:
                raise _unavailable(f"swap redirected ({status})")
            if resp.headers.get("content-encoding", "identity").lower() != "identity":
                raise _unavailable(f"swap answer {status} is encoded")
            async for chunk in resp.aiter_bytes():  # identity only, so these are the raw bytes
                body.extend(chunk)
                if len(body) > MAX_SWAP_BODY_BYTES:
                    raise _unavailable(f"swap answer {status} too large")
    except Refused:
        raise
    except httpx.TimeoutException:
        raise _unavailable("swap timed out") from None
    except Exception as exc:
        # The type only: httpx's text can hold the URL or a header, and a
        # non-httpx error (an invalid URL, a header that won't encode) can
        # too. Wider than httpx.HTTPError on purpose, for that reason.
        raise _unavailable(f"swap failed ({type(exc).__name__})") from None
    return status, bytes(body)


def _parse_json(status: int, body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, RecursionError):  # RecursionError: nesting deeper than the stack
        raise _unavailable(f"swap answer {status} is not JSON") from None


def _is_v1(value: Any) -> bool:
    return type(value) is int and value == 1


async def _read_answer(status: int, body: bytes) -> SwapResult:
    parsed = _parse_json(status, body)
    if status != 200:
        raise await _refusal(status, parsed)
    return _success(parsed)


# --- refusals --------------------------------------------------------------------


async def _refusal(status: int, parsed: Any) -> Refused:
    """Map a non-200 answer to what Channel tells the app, by its ``code``."""
    if not (
        isinstance(parsed, dict)
        and _is_v1(parsed.get("v"))
        and isinstance(parsed.get("code"), str)
        and isinstance(parsed.get("retryable"), bool)
    ):
        return _unavailable(f"swap answered {status} without a refusal body")
    code = parsed["code"]
    if code == "daily_limit":
        resets_at = parsed.get("resets_at")
        if not _is_resets_at(resets_at):
            return _unavailable(f"swap answered {status} daily_limit without a valid resets_at")
        return Refused(daily_limit(resets_at), f"swap answered {status} daily_limit")
    refusal = _REFUSALS.get(code)
    if refusal is None:
        # Never echo it: an unknown code is the partner's text, not a contract code.
        return _unavailable(f"swap answered {status} with an unknown code")
    if code == "client_invalid":
        await _count_client_invalid()
    return Refused(refusal, f"swap answered {status} {code}")


def _is_resets_at(value: Any) -> TypeGuard[str]:
    if not isinstance(value, str) or _RESETS_AT.fullmatch(value) is None:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:  # month 13, hour 24, an offset of a day or more
        return False
    return True


async def _count_client_invalid() -> None:
    # A failing metric must not change the outcome, which is already decided.
    try:
        await record_partner_ask_swap_client_invalid()
    except Exception as exc:
        logger.warning("partner ask swap: client_invalid metric not sent (%s)", type(exc).__name__)


# --- success ---------------------------------------------------------------------


def _success(parsed: Any) -> SwapResult:
    if not isinstance(parsed, dict):
        raise _unavailable("swap answer is not an object")
    if "code" in parsed:
        raise _unavailable("swap answered 200 with a refusal")
    if not _is_v1(parsed.get("v")):
        raise _unavailable("swap answer has a missing or unknown v")
    token = parsed.get("token")
    if not _is_token(token):
        raise _unavailable("swap answer has no usable token")
    expires_in = parsed.get("expires_in")
    if type(expires_in) is not int or expires_in <= 0:
        raise _unavailable("swap answer has no usable expires_in")
    if "profile" not in parsed:
        raise _unavailable("swap answer is missing profile")
    projects = parsed.get("projects")
    if not isinstance(projects, list):
        raise _unavailable("swap answer projects is missing or not a list")
    return SwapResult(
        token=token,
        expires_in=expires_in,
        profile=_profile(parsed["profile"]),
        projects=_projects(projects),
    )


def _is_token(value: Any) -> TypeGuard[str]:
    # Pass 2 becomes an ``Authorization`` header on every read. A value an
    # HTTP library refuses would put the token into that library's error.
    return (
        isinstance(value, str)
        and 1 <= len(value) <= MAX_TOKEN_CHARS
        and all("!" <= ch <= "~" for ch in value)
    )


def _profile(raw: Any) -> Profile:
    """Read the profile field by field. Nothing in it can stop the question."""
    if not isinstance(raw, dict):
        return Profile(name=None, length=DEFAULT_LENGTH, lead=DEFAULT_LEAD)
    name, length, lead = raw.get("name"), raw.get("length"), raw.get("lead")
    return Profile(
        name=name if _is_profile_name(name) else None,
        # The isinstance check first: a list or an object is not hashable,
        # and isn't a choice either.
        length=length if isinstance(length, str) and length in _LENGTHS else DEFAULT_LENGTH,
        lead=lead if isinstance(lead, str) and lead in _LEADS else DEFAULT_LEAD,
    )


def _is_profile_name(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= MAX_PROFILE_NAME_CHARS
        and all(ch.isalpha() or ch in _PROFILE_NAME_EXTRAS for ch in value)
    )


def _projects(entries: list[Any]) -> tuple[Project, ...]:
    if len(entries) > MAX_PROJECTS:
        raise _unavailable("swap answer has too many projects")
    projects: list[Project] = []
    ids: set[str] = set()
    owned: set[str] = set()
    for entry in entries:
        project = _project(entry)
        if project.id in ids:
            raise _unavailable("swap answer has a repeated project id")
        ids.add(project.id)
        stations = set(project.stations)
        if stations & owned:
            raise _unavailable("swap answer lists a station under two projects")
        owned |= stations
        projects.append(project)
    return tuple(projects)


def _project(entry: Any) -> Project:
    if not isinstance(entry, dict):
        raise _unavailable("swap answer has a project that is not an object")
    pid = entry.get("id")
    if not isinstance(pid, str) or _PROJECT_ID.fullmatch(pid) is None:
        raise _unavailable("swap answer has a malformed project id")
    names = entry.get("names")
    if not (
        isinstance(names, list)
        and 1 <= len(names) <= MAX_PROJECT_NAMES
        and all(_is_project_name(name) for name in names)
    ):
        raise _unavailable("swap answer has malformed project names")
    stations = entry.get("stations", [])
    if not (
        isinstance(stations, list)
        and len(stations) <= MAX_STATIONS
        and all(
            isinstance(station, str) and 1 <= len(station) <= MAX_STATION_CHARS
            for station in stations
        )
    ):
        raise _unavailable("swap answer has malformed project stations")
    return Project(id=pid, names=tuple(names), stations=tuple(stations))


def _is_project_name(value: Any) -> bool:
    """1 to 40 characters of plain text on one line (§3)."""
    return (
        isinstance(value, str)
        and 1 <= len(value) <= MAX_PROJECT_NAME_CHARS
        and not any(unicodedata.category(ch) in _NOT_ONE_LINE for ch in value)
    )
