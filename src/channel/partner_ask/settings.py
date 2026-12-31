# Copyright (c) 2026 John Carter. All rights reserved.
"""The partner's private settings for the partner ask path (#655, ADR-0012 §5).

One JSON object, from one of two places:

- ``CHANNEL_PARTNER_ASK_SETTINGS``: the raw JSON, for local runs and tests.
- ``CHANNEL_PARTNER_ASK_PARAM``: the name of a SecureString SSM parameter
  holding it. This is the only form a deployed stack uses.

With neither set, the path is off and SSM is never read. That is the
state of every Lambda function except the ask function itself.

Fields:

``enabled``
    Must be the literal ``true``. Anything else is off.
``issuer``
    The partner's origin, exactly as the passes carry it in ``iss``. Its
    key set, swap and read addresses derive from it (contract v1 §2–§4).
``ask_address``
    Channel's own ask address, exactly as pass 1 carries it in ``aud``.
    It is compared with this setting, never with the request's own URL.
``app_origin``
    The partner's browser origin, the one ``Access-Control-Allow-Origin``
    the ask route answers.
``shared_secret``
    Channel's bearer secret for the swap.

**Fails closed.** A missing, unreadable, malformed or placeholder value,
or any field out of shape, means off: :func:`load_partner_settings`
returns ``None`` and logs the *reason*, never a value. Channel still
starts, and the ask route answers ``ask_off``.

**The browser origin outlives the switch** (#661). The ask route must
answer ``ask_off`` in a form the partner's browser can read, which needs
the one ``Access-Control-Allow-Origin``. :func:`load_partner_state` so
returns the entry's ``app_origin`` whenever that field alone is valid,
even when the path is off: switched off with ``"enabled": false``, or off
because another field is broken. ``settings`` is still ``None`` whenever
the path is off.

The result, including an off result, is cached for 60 seconds, so a
change to the parameter takes effect within a minute without a deploy.

The limits in contract v1 §9 are fixed by the contract, so they live in
code beside the route rather than here.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import SplitResult, urlsplit

from channel.logging_config import get_logger
from channel.startup import PLACEHOLDER_VALUE

logger = get_logger(__name__)

SETTINGS_ENV = "CHANNEL_PARTNER_ASK_SETTINGS"
PARAM_ENV = "CHANNEL_PARTNER_ASK_PARAM"

_CACHE_TTL_SECONDS = 60.0
_MIN_SECRET_LENGTH = 32
_ASK_PATH = "/api/ask"
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})

# Indirection so tests can move time without sleeping.
_clock: Callable[[], float] = time.monotonic

_cache: tuple[float, PartnerState] | None = None


@dataclass(frozen=True)
class PartnerSettings:
    """A validated, enabled settings entry. Off is ``None``, never an instance."""

    issuer: str
    ask_address: str
    app_origin: str
    shared_secret: str = field(repr=False)

    @property
    def jwks_url(self) -> str:
        return f"{self.issuer}/oauth/jwks"

    @property
    def swap_url(self) -> str:
        return f"{self.issuer}/oauth/ask/swap"

    @property
    def mcp_url(self) -> str:
        return f"{self.issuer}/mcp/ask"


@dataclass(frozen=True)
class PartnerState:
    """The path's settings, or ``None`` when off, and the browser origin to answer.

    ``app_origin`` is set whenever the entry holds a valid one, on or off,
    so even an ``ask_off`` answer reaches the partner's browser readably.
    """

    settings: PartnerSettings | None
    app_origin: str | None


_NOTHING = PartnerState(settings=None, app_origin=None)


class _Off(Exception):
    """Raised inside the loader to turn the path off, with a loggable reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _ssm_param(name: str) -> str:  # pragma: no cover - AWS boundary, stubbed in tests
    import boto3

    resp = boto3.client("ssm").get_parameter(Name=name, WithDecryption=True)
    return str(resp["Parameter"]["Value"])


def _reset_cache() -> None:
    """Forget the cached result. Tests only."""
    global _cache
    _cache = None


def _scheme_allowed(scheme: str, host: str) -> bool:
    return scheme == "https" or (scheme == "http" and host in _LOCAL_HOSTS)


def _split(value: Any, name: str) -> tuple[SplitResult, str]:
    """Split a URL-shaped setting, turning every malformed shape into off."""
    if not isinstance(value, str) or value == PLACEHOLDER_VALUE:
        raise _Off(f"{name} is missing or not a string")
    # urlsplit tolerates things a setting must not hold: it strips leading
    # whitespace and removes tabs and newlines, accepts a bare "?" or "#",
    # and doesn't check the port until it is read. Refuse all of them here,
    # so the value used later is exactly the value that was validated.
    if not _is_url_text(value) or "?" in value or "#" in value:
        raise _Off(f"{name} holds characters a URL setting may not")
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018 - reading it validates it
    except ValueError:
        raise _Off(f"{name} is not a URL") from None
    host = parts.hostname or ""
    if (
        not host
        or not _scheme_allowed(parts.scheme, host)
        or parts.username is not None
        or parts.query
        or parts.fragment
        or value.endswith("/")
    ):
        raise _Off(f"{name} is not an https URL of the expected shape")
    return parts, value


def _origin(value: Any, name: str) -> str:
    """Return ``value`` if it is a bare origin: scheme, host, optional port, nothing else."""
    parts, text = _split(value, name)
    if parts.path:
        raise _Off(f"{name} is not a bare origin")
    return text


def _ask_address(value: Any) -> str:
    parts, text = _split(value, "ask_address")
    if parts.path != _ASK_PATH:
        raise _Off("ask_address is not an exact ask URL")
    return text


def _is_url_text(value: str) -> bool:
    """Printable ASCII with no whitespace: nothing urlsplit would quietly drop."""
    return all("!" <= ch <= "~" for ch in value)


def _secret(value: Any) -> str:
    # The secret becomes an ``Authorization`` header value. One an HTTP
    # library refuses would put the secret into that library's exception
    # message, so require printable ASCII with no whitespace up front.
    if (
        not isinstance(value, str)
        or value == PLACEHOLDER_VALUE
        or len(value) < _MIN_SECRET_LENGTH
        or not _is_url_text(value)
    ):
        raise _Off("shared_secret is missing, a placeholder, too short or not printable ASCII")
    return value


def _object(raw: str) -> dict[str, Any]:
    if raw.strip() == PLACEHOLDER_VALUE:
        raise _Off("the parameter still holds its placeholder")
    try:
        data = json.loads(raw)
    except ValueError:
        raise _Off("the value is not JSON") from None
    if not isinstance(data, dict):
        raise _Off("the value is not a JSON object")
    return data


def _settings(data: dict[str, Any]) -> PartnerSettings:
    if data.get("enabled") is not True:
        raise _Off("enabled is not true")
    return PartnerSettings(
        issuer=_origin(data.get("issuer"), "issuer"),
        ask_address=_ask_address(data.get("ask_address")),
        app_origin=_origin(data.get("app_origin"), "app_origin"),
        shared_secret=_secret(data.get("shared_secret")),
    )


def _parse(raw: str) -> PartnerState:
    try:
        data = _object(raw)
    except _Off as off:
        logger.warning("partner ask off: %s", off.reason)
        return _NOTHING
    try:
        origin: str | None = _origin(data.get("app_origin"), "app_origin")
    except _Off:
        origin = None
    try:
        settings = _settings(data)
    except _Off as off:
        logger.warning("partner ask off: %s", off.reason)
        return PartnerState(settings=None, app_origin=origin)
    return PartnerState(settings=settings, app_origin=settings.app_origin)


def _read() -> PartnerState:
    raw = os.environ.get(SETTINGS_ENV)
    if raw is None:
        param = os.environ.get(PARAM_ENV)
        if not param:
            return _NOTHING
        try:
            raw = _ssm_param(param)
        except Exception as exc:
            # The exception type only: a message can echo request details.
            logger.warning(
                "partner ask off: settings parameter unreadable (%s)", type(exc).__name__
            )
            return _NOTHING
    return _parse(raw)


def load_partner_state() -> PartnerState:
    """The current settings and browser origin, cached for 60 seconds."""
    global _cache
    now = _clock()
    if _cache is not None and now - _cache[0] < _CACHE_TTL_SECONDS:
        return _cache[1]
    state = _read()
    _cache = (now, state)
    return state


def load_partner_settings() -> PartnerSettings | None:
    """The current settings, or ``None`` when the partner ask path is off."""
    return load_partner_state().settings
