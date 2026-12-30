# Copyright (c) 2026 John Carter. All rights reserved.
"""Strict verification of a partner's one-question pass (#655, contract v1 §2).

The partner signs a short-lived pass for each question. Channel verifies it
here, **separately from** :func:`channel.auth.tokens.decode_mgmt_jwt`.
Channel's own JWTs use ``python-jose``, which accepts a token with no
``aud`` or no ``exp`` unless told otherwise. Rather than loosen or reuse
that path, this module asks jose for exactly one thing, the ES256
signature over a key it was handed, and checks every claim itself, so
each rule is visible and individually tested.

What a valid pass 1 is (ADR-0012 §2):

- at most 2,048 bytes
- header ``alg`` exactly ``ES256``, a non-empty ``kid``, and ``typ``
  ``JWT`` if present
- signed by an EC P-256 key from the configured key set, found by ``kid``
- claims ``v``, ``iss``, ``aud``, ``sub``, ``use``, ``jti``, ``iat`` and
  ``exp`` all present, with:
  - ``v == 1``
  - ``iss`` equal to the settings' issuer
  - ``aud`` one string equal to the settings' ask address, never compared
    with the request's own URL
  - ``use == "ask"``
  - ``sub`` and ``jti`` non-empty strings, treated as opaque
  - ``iat`` and ``exp`` whole seconds, with ``0 < exp - iat <= 120``
- issued no later than 30 seconds from now, and not expired beyond the
  same 30-second allowance

Unknown extra claims are ignored (contract rule 1.4). Nothing a pass says
is stored, and no account or session is made from it.

Every refusal is a :class:`PassInvalid` carrying only a short reason code.
The route maps all of them to ``401 pass_invalid`` and logs the code,
never the token. A key set that can't be fetched is
:class:`KeySetUnavailable` instead. That says nothing about the pass, so
the route answers ``503 unavailable``.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
from jose import jwt as jose_jwt
from jose.exceptions import JOSEError

from channel.partner_ask.settings import PartnerSettings

MAX_PASS_BYTES = 2048
MAX_LIFE_SECONDS = 120
CLOCK_ALLOWANCE_SECONDS = 30

KEYSET_TTL_SECONDS = 600.0
UNKNOWN_KID_REFETCH_SECONDS = 60.0
FAILED_FETCH_BACKOFF_SECONDS = 10.0
KEYSET_FETCH_TIMEOUT_SECONDS = 5.0
MAX_KEYSET_BYTES = 64 * 1024

_REQUIRED_CLAIMS = ("v", "iss", "aud", "sub", "use", "jti", "iat", "exp")

# Only the signature is jose's job; every claim rule is checked below.
_SIGNATURE_ONLY = {
    "verify_signature": True,
    "verify_aud": False,
    "verify_iat": False,
    "verify_exp": False,
    "verify_nbf": False,
    "verify_iss": False,
    "verify_sub": False,
    "verify_jti": False,
    "verify_at_hash": False,
}

Fetch = Callable[[str], Awaitable[dict[str, Any]]]


class PassInvalid(Exception):
    """The pass is refused. ``reason`` is a short code, safe to log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class KeySetUnavailable(Exception):
    """The partner's key set could not be fetched or read."""


@dataclass(frozen=True)
class PassClaims:
    """What Channel keeps from a valid pass, for this one question only."""

    sub: str
    jti: str
    iat: int
    exp: int


async def fetch_jwks(
    url: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = KEYSET_FETCH_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Fetch the partner's key set.

    - **One deadline:** a single ``timeout`` covers the whole fetch. httpx's
      own timeout applies to each read, so a slow drip could otherwise
      hold the key-set lock far longer.
    - **Size cap while reading:** the body is streamed, a compressed
      body is refused, and reading stops as soon as the cap is passed.
    - **No redirects** (contract rule 1.5).
    """
    try:
        return await asyncio.wait_for(_fetch_jwks(url, transport, timeout), timeout)
    except asyncio.TimeoutError:
        raise KeySetUnavailable("key set fetch timed out") from None


async def _fetch_jwks(
    url: str, transport: httpx.AsyncBaseTransport | None, timeout: float
) -> dict[str, Any]:
    body = bytearray()
    try:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, transport=transport
        ) as client:
            headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
            async with client.stream("GET", url, headers=headers) as resp:
                if resp.status_code != 200:
                    raise KeySetUnavailable(f"status {resp.status_code}")
                if resp.headers.get("content-encoding", "identity").lower() != "identity":
                    raise KeySetUnavailable("key set is encoded")
                async for chunk in resp.aiter_bytes():  # identity only, so these are the raw bytes
                    body.extend(chunk)
                    if len(body) > MAX_KEYSET_BYTES:
                        raise KeySetUnavailable("key set too large")
    except httpx.HTTPError as exc:
        raise KeySetUnavailable(type(exc).__name__) from None
    try:
        parsed = json.loads(bytes(body))
    except ValueError:
        raise KeySetUnavailable("key set is not JSON") from None
    if not isinstance(parsed, dict):
        raise KeySetUnavailable("key set is not an object")
    return parsed


class PartnerKeySet:
    """The partner's public keys, by ``kid``.

    - **Cache:** fetched on first use and kept for ten minutes.
    - **Unknown ``kid``:** triggers at most one extra fetch a minute, which
      is how a rotated key is picked up without letting a stream of
      made-up ``kid`` values turn into a stream of fetches.
    - **Concurrency:** lookups share one lock, so concurrent questions
      cause one fetch, not several.
    """

    def __init__(
        self,
        url: str,
        *,
        fetch: Fetch | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = url
        self._fetch = fetch
        self._clock = clock
        self._keys: dict[str, dict[str, Any]] | None = None
        self._fetched_at = 0.0
        self._last_unknown_refetch: float | None = None
        self._failed_at: float | None = None
        self._lock = asyncio.Lock()

    async def _load(self) -> dict[str, dict[str, Any]]:
        fetch = self._fetch or fetch_jwks
        try:
            body = await fetch(self._url)
        except KeySetUnavailable:
            raise
        except Exception as exc:
            raise KeySetUnavailable(type(exc).__name__) from None
        keys = body.get("keys")
        if not isinstance(keys, list) or not all(isinstance(key, dict) for key in keys):
            raise KeySetUnavailable("malformed key set")
        return {key["kid"]: key for key in keys if isinstance(key.get("kid"), str) and key["kid"]}

    async def _refresh(self, now: float) -> dict[str, dict[str, Any]]:
        """Fetch and install the key set, recording a failure for the back-off."""
        try:
            keys = await self._load()
        except KeySetUnavailable:
            self._failed_at = now
            raise
        self._keys, self._fetched_at, self._failed_at = keys, now, None
        return keys

    async def key_for(self, kid: str) -> dict[str, Any] | None:
        async with self._lock:
            now = self._clock()
            just_loaded = False
            if self._keys is None or now - self._fetched_at >= KEYSET_TTL_SECONDS:
                # While the partner's key set is failing, refuse at once
                # rather than fetching again for every request. Each request
                # can carry any made-up kid, and each fetch waits up to the
                # full deadline while holding the lock.
                if (
                    self._failed_at is not None
                    and now - self._failed_at < FAILED_FETCH_BACKOFF_SECONDS
                ):
                    raise KeySetUnavailable("key set fetch is backing off")
                keys = await self._refresh(now)
                just_loaded = True
            else:
                keys = self._keys
            key = keys.get(kid)
            if (
                key is None
                and not just_loaded
                and (
                    self._last_unknown_refetch is None
                    or now - self._last_unknown_refetch >= UNKNOWN_KID_REFETCH_SECONDS
                )
            ):
                self._last_unknown_refetch = now
                key = (await self._refresh(now)).get(kid)
            return key


def _is_whole_seconds(value: Any) -> bool:
    return type(value) is int


def _is_es256_key(key: dict[str, Any]) -> bool:
    return (
        key.get("kty") == "EC"
        and key.get("crv") == "P-256"
        and key.get("alg", "ES256") == "ES256"
        and key.get("use", "sig") == "sig"
    )


def _header(token: str) -> dict[str, Any]:
    try:
        header = jose_jwt.get_unverified_header(token)
    except (JOSEError, ValueError, TypeError):
        raise PassInvalid("malformed") from None
    if header.get("alg") != "ES256":
        raise PassInvalid("algorithm")
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise PassInvalid("header")
    if "typ" in header and header["typ"] != "JWT":
        raise PassInvalid("header")
    return header


def _check_claims(claims: dict[str, Any], settings: PartnerSettings, now: float) -> PassClaims:
    if any(name not in claims for name in _REQUIRED_CLAIMS):
        raise PassInvalid("claims")
    if type(claims["v"]) is not int or claims["v"] != 1:
        raise PassInvalid("version")
    if not isinstance(claims["iss"], str) or claims["iss"] != settings.issuer:
        raise PassInvalid("issuer")
    if not isinstance(claims["aud"], str) or claims["aud"] != settings.ask_address:
        raise PassInvalid("audience")
    if claims["use"] != "ask":
        raise PassInvalid("use")
    sub, jti, iat, exp = claims["sub"], claims["jti"], claims["iat"], claims["exp"]
    if not (isinstance(sub, str) and sub and isinstance(jti, str) and jti):
        raise PassInvalid("claims")
    if not (_is_whole_seconds(iat) and _is_whole_seconds(exp)):
        raise PassInvalid("claims")
    if not 0 < exp - iat <= MAX_LIFE_SECONDS:
        raise PassInvalid("lifetime")
    if iat > now + CLOCK_ALLOWANCE_SECONDS:
        raise PassInvalid("not_yet_valid")
    if now >= exp + CLOCK_ALLOWANCE_SECONDS:
        raise PassInvalid("expired")
    return PassClaims(sub=sub, jti=jti, iat=iat, exp=exp)


async def verify_partner_pass(
    token: Any,
    settings: PartnerSettings,
    keyset: PartnerKeySet,
    *,
    now: float | None = None,
) -> PassClaims:
    """Verify pass 1 and return what Channel keeps from it, or raise :class:`PassInvalid`.

    The signature is checked before any claim, so an unsigned or forged
    pass never learns which of its claims would have failed.
    """
    if not isinstance(token, str) or not token:
        raise PassInvalid("malformed")
    try:
        size = len(token.encode("utf-8"))
    except UnicodeEncodeError:  # a lone surrogate, which JSON can carry
        raise PassInvalid("malformed") from None
    if size > MAX_PASS_BYTES:
        raise PassInvalid("too_large")
    header = _header(token)
    key = await keyset.key_for(header["kid"])
    if key is None:
        raise PassInvalid("unknown_key")
    if not _is_es256_key(key):
        raise PassInvalid("key_type")
    try:
        claims = jose_jwt.decode(token, key, algorithms=["ES256"], options=_SIGNATURE_ONLY)
    except (JOSEError, ValueError, TypeError):
        raise PassInvalid("signature") from None
    return _check_claims(claims, settings, time.time() if now is None else now)
