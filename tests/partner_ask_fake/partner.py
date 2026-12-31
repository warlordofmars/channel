# Copyright (c) 2026 John Carter. All rights reserved.
"""A stand-in for the partner's side of contract v1 (§2–§5), with made-up data.

:class:`FakePartner` serves, under one issuer origin:

- ``GET  <issuer>/oauth/jwks``: its ES256 public keys (§2)
- ``POST <issuer>/oauth/ask/swap``: pass 1 for pass 2, the profile and the
  projects, with every §3 refusal in §3's order
- ``POST <issuer>/mcp/ask``: stateless MCP over plain JSON (§4): ``tools/list``
  with exactly the two read-only tools, and ``tools/call`` of ``station_map``
  and ``dataset_rows`` over :mod:`tests.partner_ask_fake.data`, with every §4
  refusal and §4.5 tool error

It runs in-process through :meth:`FakePartner.transport` (an
``httpx.MockTransport``) or as a local HTTP server
(``python -m tests.partner_ask_fake``). Its behaviour is written from the
contract and never imports Channel's code, except in the helpers that build
Channel's own settings and clients around it (:meth:`settings`,
:meth:`read_client`, :meth:`swap`, :meth:`wired`).

It records each call it receives in :attr:`FakePartner.calls`: the endpoint,
the method, the tool, the argument *keys*, the status and an outcome code.
Never a pass, the secret, an argument's value or an answer.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hmac
import json
import os
import secrets
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from unittest import mock

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from jose import jwk
from jose import jwt as jose_jwt
from jose.exceptions import JOSEError

from tests.partner_ask_fake import query
from tests.partner_ask_fake.data import PartnerData, default_data

if TYPE_CHECKING:  # pragma: no cover - typing only
    from types import ModuleType

    from channel.partner_ask.read_client import ReadClient
    from channel.partner_ask.settings import PartnerSettings
    from channel.partner_ask.swap import SwapResult

DEFAULT_ISSUER = "https://partner.example.test"
DEFAULT_ASK_ADDRESS = "https://channel.example.test/api/ask"
DEFAULT_APP_ORIGIN = "https://app.partner.example.test"
DEFAULT_SUB = "person-a"

PASS1_LIFE = 120  # §2
PASS2_LIFE = 180  # §2
CLOCK_ALLOWANCE = 30  # §2
MAX_PASS_BYTES = 2048  # §2
MAX_TOOL_CALLS = 30  # §2 and §4: tools/call on one pass 2
WRONG_SECRET_LIMIT = 5  # §3 too_many: wrong secrets from one address
WRONG_SECRET_WINDOW = 60.0
DAILY_LIMIT = 50  # §3 daily_limit: questions per person per home day
MAX_REQUEST_BYTES = 64 * 1024

_JSON = "application/json"
_WWW_AUTHENTICATE = 'Bearer error="invalid_token"'  # §4: names no metadata document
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

# §3: status and retryable of each swap refusal code.
SWAP_REFUSALS: dict[str, tuple[int, bool]] = {
    "too_many": (429, True),
    "client_invalid": (401, False),
    "request_invalid": (422, False),
    "pass_invalid": (401, True),
    "ask_off": (503, False),
    "pass_used": (409, True),
    "daily_limit": (429, False),
    "unavailable": (503, True),
}
# §4: status and retryable of each read-address refusal code.
READ_REFUSALS: dict[str, tuple[int, bool]] = {
    "pass_invalid": (401, True),
    "ask_off": (503, False),
    "too_many": (429, False),
    "unavailable": (503, True),
}

# What :meth:`FakePartner.force` accepts, by endpoint.
FAULTS: dict[str, frozenset[str]] = {
    "jwks": frozenset({"unavailable", "not_json"}),
    "swap": frozenset(SWAP_REFUSALS) | {"html", "redirect"},
    "read": frozenset(READ_REFUSALS) | {"html", "redirect"},
    "tools/list": frozenset({"missing_tool", "wrong_type", "rpc_error"}),
    "tools/call": frozenset({"internal", "scope_missing", "oversize", "rpc_error", "bad_version"}),
}

_EVERY_VALUE = {
    "anyOf": [
        {"type": "string", "maxLength": 200},
        {"type": "number"},
        {"type": "boolean"},
        {"type": "null"},
    ]
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "station_map",
        "title": "Station map",
        "description": "Which stations hold which tables. Give a station for its tables' details.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "station": {"type": "string", "maxLength": 64, "description": "A station's key."}
            },
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "dataset_rows",
        "title": "Table rows",
        "description": "Rows of one table, filtered, sorted or counted.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["station", "id"],
            "properties": {
                "station": {"type": "string", "maxLength": 64},
                "id": {"type": "string", "maxLength": 64},
                "where": {
                    "type": "array",
                    "maxItems": 10,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["field", "op", "value"],
                        "properties": {
                            "field": {"type": "string"},
                            "op": {"type": "string", "enum": list(query.OPS)},
                            "value": {
                                "anyOf": [
                                    *_EVERY_VALUE["anyOf"],
                                    {
                                        "type": "array",
                                        "minItems": 1,
                                        "maxItems": 50,
                                        "items": _EVERY_VALUE,
                                    },
                                ]
                            },
                        },
                    },
                },
                "text": {"type": "string", "maxLength": 200},
                "columns": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                "sort": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                "count_by": {"type": "string"},
            },
        },
        "annotations": {"readOnlyHint": True},
    },
]


@dataclass(frozen=True)
class Call:
    """One request the fake received. Keys and codes only, never values."""

    endpoint: str  # "jwks" | "swap" | "read" | "dev" | "unknown"
    method: str  # the JSON-RPC method at the read address, else the HTTP method
    tool: str | None
    argument_keys: tuple[str, ...]
    status: int
    outcome: str  # "ok", a refusal or tool error code, or "forced:<fault>"


@dataclass(frozen=True)
class Reply:
    status: int
    headers: dict[str, str]
    body: bytes


@dataclass
class _Key:
    kid: str
    private_pem: bytes = field(repr=False)
    public_jwk: dict[str, Any]


@dataclass
class _Fault:
    fault: str
    times: int | None  # None: until cleared


def _new_key(kid: str) -> _Key:
    private = ec.generate_private_key(ec.SECP256R1())
    private_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    public = jwk.construct(public_pem, algorithm="ES256").to_dict()
    return _Key(kid=kid, private_pem=private_pem, public_jwk={**public, "kid": kid, "use": "sig"})


def _json(status: int, body: Any, headers: Mapping[str, str] | None = None) -> Reply:
    content = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return Reply(status, {"content-type": _JSON, **(headers or {})}, content)


def _refusal(status: int, code: str, retryable: bool, **extra: Any) -> Reply:
    headers = {"www-authenticate": _WWW_AUTHENTICATE} if status == 401 else None
    return _json(status, {"v": 1, "code": code, "retryable": retryable, **extra}, headers)


def _html() -> Reply:
    page = b"<!doctype html><html><body>Request blocked.</body></html>"
    return Reply(200, {"content-type": "text/html; charset=utf-8"}, page)


def _redirect() -> Reply:
    return Reply(302, {"location": "https://elsewhere.example.test/"}, b"")


def _rpc(request_id: Any, *, result: Any = None, error: dict[str, Any] | None = None) -> Reply:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
    if error is not None:
        message["error"] = error
    else:
        message["result"] = result
    return _json(200, message)


def _rpc_failure(status: int, code: int, message: str) -> Reply:
    return _json(
        status, {"jsonrpc": "2.0", "id": None, "error": {"code": code, "message": message}}
    )


def _tool_result(structured: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    """§4.4: the answer twice, as ``structuredContent`` and as one text block."""
    text = json.dumps(structured, separators=(",", ":"), ensure_ascii=False)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": structured,
        "isError": is_error,
    }


def _bearer(headers: Mapping[str, str]) -> str:
    value = headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


class FakePartner:
    """The partner's side of contract v1, over made-up data.

    Switches, all plain attributes, read on every request:

    - ``enabled``: ``False`` turns the ask path off (swap and reads answer
      ``ask_off``).
    - ``revoked``: ``sub`` values that may no longer ask (``ask_off``); see
      :meth:`revoke` and :meth:`restore`.
    - ``daily_limit``: questions a person may ask per home day.
    - ``wrong_secret_limit``: wrong swap secrets from one address before
      ``too_many``.
    - ``structured_cap``: the size cap for ``structuredContent`` (§4.4).
    - ``read_delay`` / ``swap_delay``: seconds to wait before answering, for
      deadline tests.
    - ``token_clock``: the clock passes are minted and checked against
      (``time.time`` by default; Channel checks with real time too).
    - ``data``: the stations, tables, projects, profile and answer clock.
      :meth:`set_clock` moves the answer clock.

    :meth:`force` makes an endpoint fail in a chosen way, once, several
    times or until :meth:`clear_faults`.
    """

    def __init__(
        self,
        *,
        issuer: str = DEFAULT_ISSUER,
        ask_address: str = DEFAULT_ASK_ADDRESS,
        app_origin: str = DEFAULT_APP_ORIGIN,
        data: PartnerData | None = None,
        dev_routes: bool = False,
    ) -> None:
        if issuer.endswith("/"):
            raise ValueError("the issuer is an origin with no slash at the end")
        self.issuer = issuer
        self.ask_address = ask_address
        self.app_origin = app_origin
        self.data = data if data is not None else default_data()
        self.dev_routes = dev_routes
        self.enabled = True
        self.revoked: set[str] = set()
        self.daily_limit = DAILY_LIMIT
        self.wrong_secret_limit = WRONG_SECRET_LIMIT
        self.structured_cap = query.MAX_STRUCTURED_BYTES
        self.read_delay = 0.0
        self.swap_delay = 0.0
        self.token_clock: Callable[[], float] = time.time
        self.calls: list[Call] = []
        self._secret = "fake-partner-" + secrets.token_urlsafe(32)
        self._keys = [_new_key("fake-key-1")]
        self._other_key = _new_key("fake-key-1")  # same kid, not in the key set
        self._faults: dict[str, _Fault] = {}
        self._swapped: set[str] = set()
        self._questions: Counter[tuple[str, str]] = Counter()
        self._wrong_secrets: dict[str, list[float]] = {}
        self._tool_calls: Counter[str] = Counter()
        self._in_flight: set[str] = set()

    def __repr__(self) -> str:
        return f"FakePartner(issuer={self.issuer!r}, calls={len(self.calls)})"

    # --- addresses and settings ----------------------------------------------

    @property
    def jwks_url(self) -> str:
        return f"{self.issuer}/oauth/jwks"

    @property
    def swap_url(self) -> str:
        return f"{self.issuer}/oauth/ask/swap"

    @property
    def mcp_url(self) -> str:
        return f"{self.issuer}/mcp/ask"

    @property
    def shared_secret(self) -> str:
        """Channel's swap secret for this fake: made up, 32+ characters, per instance."""
        return self._secret

    def settings_dict(
        self, ask_address: str | None = None, *, app_origin: str | None = None
    ) -> dict[str, Any]:
        return {
            "enabled": True,
            "issuer": self.issuer,
            "ask_address": ask_address or self.ask_address,
            "app_origin": app_origin or self.app_origin,
            "shared_secret": self._secret,
        }

    def settings_json(
        self, ask_address: str | None = None, *, app_origin: str | None = None
    ) -> str:
        """Channel's ``CHANNEL_PARTNER_ASK_SETTINGS`` value for this fake."""
        return json.dumps(self.settings_dict(ask_address, app_origin=app_origin))

    def settings(self, ask_address: str | None = None) -> PartnerSettings:
        """Channel's own :class:`PartnerSettings` for this fake."""
        from channel.partner_ask.settings import PartnerSettings

        return PartnerSettings(
            issuer=self.issuer,
            ask_address=ask_address or self.ask_address,
            app_origin=self.app_origin,
            shared_secret=self._secret,
        )

    # --- switches --------------------------------------------------------------

    def revoke(self, sub: str = DEFAULT_SUB) -> None:
        self.revoked.add(sub)

    def restore(self, sub: str = DEFAULT_SUB) -> None:
        self.revoked.discard(sub)

    def set_clock(self, now: Any) -> None:
        """Move the answer clock (§4.3): an ISO time with offset, or an aware datetime."""
        from tests.partner_ask_fake.data import Clock

        self.data.clock = Clock.at(now, self.data.clock.time_zone)

    def force(self, endpoint: str, fault: str, *, times: int | None = None) -> None:
        """Make ``endpoint`` fail with ``fault``: ``times`` requests, or until cleared.

        ``endpoint`` and its faults are the keys and values of :data:`FAULTS`.
        A ``read`` fault answers before any check; ``tools/list`` and
        ``tools/call`` faults apply after the pass and the call count.
        """
        if fault not in FAULTS.get(endpoint, frozenset()):
            raise ValueError(f"no fault {fault!r} for {endpoint!r}")
        self._faults[endpoint] = _Fault(fault, times)

    def clear_faults(self) -> None:
        self._faults.clear()

    def tool_calls(self, jti: str) -> int:
        """``tools/call`` requests counted on the pass 2 with this ``jti``."""
        return self._tool_calls[jti]

    def questions_today(self, sub: str = DEFAULT_SUB) -> int:
        return self._questions[(sub, self.data.clock.today.isoformat())]

    def rotate_key(self, *, keep_old: bool = True) -> str:
        """Start signing with a new key; the key set keeps the old ones unless told not to."""
        key = _new_key(f"fake-key-{len(self._keys) + 1}")
        self._keys = [*self._keys, key] if keep_old else [key]
        return key.kid

    def _take_fault(self, endpoint: str) -> str | None:
        fault = self._faults.get(endpoint)
        if fault is None:
            return None
        if fault.times is not None:
            fault.times -= 1
            if fault.times <= 0:
                del self._faults[endpoint]
        return fault.fault

    # --- passes ----------------------------------------------------------------

    def jwks(self) -> dict[str, Any]:
        return {"keys": [dict(key.public_jwk) for key in self._keys]}

    def _sign(
        self, claims: dict[str, Any], *, kid: str | None, foreign_key: bool, algorithm: str
    ) -> str:
        key = self._other_key if foreign_key else self._keys[-1]
        headers = {"kid": key.kid if kid is None else kid}
        if algorithm == "HS256":
            return jose_jwt.encode(claims, "made-up-hmac-key", algorithm="HS256", headers=headers)
        return jose_jwt.encode(claims, key.private_pem, algorithm=algorithm, headers=headers)

    def _mint(
        self,
        base: dict[str, Any],
        *,
        issued_at: int | None,
        lifetime: int,
        kid: str | None,
        foreign_key: bool,
        algorithm: str,
        drop: tuple[str, ...],
        overrides: dict[str, Any],
    ) -> str:
        iat = int(self.token_clock()) if issued_at is None else issued_at
        claims = {**base, "iat": iat, "exp": iat + lifetime, **overrides}
        for name in drop:
            claims.pop(name, None)
        return self._sign(claims, kid=kid, foreign_key=foreign_key, algorithm=algorithm)

    def mint_pass1(
        self,
        sub: str = DEFAULT_SUB,
        *,
        aud: str | None = None,
        jti: str | None = None,
        issued_at: int | None = None,
        lifetime: int = PASS1_LIFE,
        kid: str | None = None,
        foreign_key: bool = False,
        algorithm: str = "ES256",
        drop: tuple[str, ...] = (),
        **claims: Any,
    ) -> str:
        """A pass 1 (§2) for Channel's ask address ``aud``.

        Valid by default. To make an invalid one: ``foreign_key=True`` (signed
        by a key outside the key set, under a known ``kid``), ``kid=`` an
        unknown one, ``algorithm="HS256"``, ``issued_at`` in the past (expired),
        ``lifetime`` over 120, ``drop=("jti",)``, or any claim overridden by
        keyword (``use="ask-read"``, ``v=2``, ``iss=...``).
        """
        base = {
            "v": 1,
            "iss": self.issuer,
            "aud": aud or self.ask_address,
            "sub": sub,
            "use": "ask",
            "jti": jti or f"question-{uuid.uuid4().hex[:16]}",
        }
        return self._mint(
            base,
            issued_at=issued_at,
            lifetime=lifetime,
            kid=kid,
            foreign_key=foreign_key,
            algorithm=algorithm,
            drop=drop,
            overrides=claims,
        )

    def mint_pass2(
        self,
        sub: str = DEFAULT_SUB,
        *,
        jti: str | None = None,
        issued_at: int | None = None,
        lifetime: int = PASS2_LIFE,
        kid: str | None = None,
        foreign_key: bool = False,
        algorithm: str = "ES256",
        drop: tuple[str, ...] = (),
        **claims: Any,
    ) -> str:
        """A pass 2 (§2) for this fake's read address, without a swap. Same knobs as pass 1."""
        base = {
            "v": 1,
            "iss": self.issuer,
            "aud": self.mcp_url,
            "sub": sub,
            "use": "ask-read",
            "jti": jti or f"question-{uuid.uuid4().hex[:16]}",
        }
        return self._mint(
            base,
            issued_at=issued_at,
            lifetime=lifetime,
            kid=kid,
            foreign_key=foreign_key,
            algorithm=algorithm,
            drop=drop,
            overrides=claims,
        )

    def _verify(self, token: str, *, use: str, aud: str, life: int) -> dict[str, Any] | None:
        """The pass's claims if it is one this fake issued for ``use`` and ``aud``, else None."""
        if not token or len(token.encode("utf-8", "replace")) > MAX_PASS_BYTES:
            return None
        try:
            header = jose_jwt.get_unverified_header(token)
        except (JOSEError, ValueError, TypeError):
            return None
        if header.get("alg") != "ES256" or header.get("typ", "JWT") != "JWT":
            return None
        key = next((k for k in self._keys if k.kid == header.get("kid")), None)
        if key is None:
            return None
        try:
            claims = jose_jwt.decode(
                token, key.public_jwk, algorithms=["ES256"], options=_SIGNATURE_ONLY
            )
        except (JOSEError, ValueError, TypeError):
            return None
        now = self.token_clock()
        sub, jti, iat, exp = (claims.get(name) for name in ("sub", "jti", "iat", "exp"))
        valid = (
            type(claims.get("v")) is int
            and claims["v"] == 1
            and claims.get("iss") == self.issuer
            and claims.get("aud") == aud
            and claims.get("use") == use
            and isinstance(sub, str)
            and bool(sub)
            and isinstance(jti, str)
            and bool(jti)
            and type(iat) is int
            and type(exp) is int
            and 0 < exp - iat <= life
            and iat <= now + CLOCK_ALLOWANCE
            and now < exp + CLOCK_ALLOWANCE
        )
        return claims if valid else None

    # --- the endpoints ---------------------------------------------------------

    def _record(
        self,
        endpoint: str,
        method: str,
        reply: Reply,
        outcome: str,
        *,
        tool: str | None = None,
        argument_keys: tuple[str, ...] = (),
    ) -> Reply:
        self.calls.append(Call(endpoint, method, tool, argument_keys, reply.status, outcome))
        return reply

    async def handle(
        self, method: str, path: str, headers: Mapping[str, str], body: bytes, client: str
    ) -> Reply:
        """Answer one HTTP request. ``headers`` keys are lower case."""
        if path == "/oauth/jwks":
            if method != "GET":
                return self._record("jwks", method, _json(405, {"detail": "use GET"}), "method")
            return self._jwks()
        if path == "/oauth/ask/swap":
            if method != "POST":
                return self._record("swap", method, _json(405, {"detail": "use POST"}), "method")
            if self.swap_delay:
                await asyncio.sleep(self.swap_delay)
            return self._swap(headers, body, client)
        if path == "/mcp/ask":
            if method != "POST":
                return self._record("read", method, _json(405, {"detail": "use POST"}), "method")
            return await self._read(headers, body)
        if path == "/dev/pass1" and self.dev_routes and method == "POST":
            return self._dev_pass1(body)
        return self._record("unknown", method, _json(404, {"detail": "Not Found"}), "not_found")

    def _jwks(self) -> Reply:
        forced = self._take_fault("jwks")
        if forced == "unavailable":
            return self._record("jwks", "GET", _json(503, {"detail": "down"}), f"forced:{forced}")
        if forced == "not_json":
            return self._record("jwks", "GET", _html(), f"forced:{forced}")
        return self._record("jwks", "GET", _json(200, self.jwks()), "ok")

    def _dev_pass1(self, body: bytes) -> Reply:
        try:
            parsed = json.loads(body) if body.strip() else {}
        except ValueError:
            parsed = None
        sub = parsed.get("sub", DEFAULT_SUB) if isinstance(parsed, dict) else None
        if not isinstance(sub, str) or not sub:
            return self._record("dev", "POST", _json(422, {"detail": "sub"}), "invalid")
        return self._record("dev", "POST", _json(200, {"pass": self.mint_pass1(sub)}), "ok")

    def _swap(self, headers: Mapping[str, str], body: bytes, client: str) -> Reply:
        def refuse(code: str, **extra: Any) -> Reply:
            status, retryable = SWAP_REFUSALS[code]
            return self._record("swap", "POST", _refusal(status, code, retryable, **extra), code)

        forced = self._take_fault("swap")
        if forced is not None:
            if forced == "html":
                return self._record("swap", "POST", _html(), f"forced:{forced}")
            if forced == "redirect":
                return self._record("swap", "POST", _redirect(), f"forced:{forced}")
            extra = {"resets_at": self.data.clock.resets_at()} if forced == "daily_limit" else {}
            status, retryable = SWAP_REFUSALS[forced]
            reply = _refusal(status, forced, retryable, **extra)
            return self._record("swap", "POST", reply, f"forced:{forced}")

        now = self.token_clock()
        wrong = [t for t in self._wrong_secrets.get(client, []) if now - t < WRONG_SECRET_WINDOW]
        self._wrong_secrets[client] = wrong
        if len(wrong) >= self.wrong_secret_limit:
            return refuse("too_many")
        if not hmac.compare_digest(_bearer(headers).encode(), self._secret.encode()):
            wrong.append(now)
            return refuse("client_invalid")
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        if (
            not isinstance(parsed, dict)
            or type(parsed.get("v")) is not int
            or parsed["v"] != 1
            or not isinstance(parsed.get("pass"), str)
        ):
            return refuse("request_invalid")
        claims = self._verify(parsed["pass"], use="ask", aud=self.ask_address, life=PASS1_LIFE)
        if claims is None:
            return refuse("pass_invalid")
        sub, jti = claims["sub"], claims["jti"]
        if not self.enabled or sub in self.revoked:
            return refuse("ask_off")
        if jti in self._swapped:
            return refuse("pass_used")
        today = self.data.clock.today.isoformat()
        if self._questions[(sub, today)] >= self.daily_limit:
            return refuse("daily_limit", resets_at=self.data.clock.resets_at())
        self._swapped.add(jti)
        self._questions[(sub, today)] += 1
        pass2 = self.mint_pass2(sub, jti=jti)
        answer = {
            "v": 1,
            "token": pass2,
            "expires_in": PASS2_LIFE,
            "profile": dict(self.data.profile),
            "projects": [dict(project) for project in self.data.projects],
        }
        return self._record("swap", "POST", _json(200, answer), "ok")

    async def _read(self, headers: Mapping[str, str], body: bytes) -> Reply:
        def refuse(code: str, method: str = "-") -> Reply:
            status, retryable = READ_REFUSALS[code]
            return self._record("read", method, _refusal(status, code, retryable), code)

        forced = self._take_fault("read")
        if forced is not None:
            if forced == "html":
                return self._record("read", "-", _html(), f"forced:{forced}")
            if forced == "redirect":
                return self._record("read", "-", _redirect(), f"forced:{forced}")
            status, retryable = READ_REFUSALS[forced]
            return self._record(
                "read", "-", _refusal(status, forced, retryable), f"forced:{forced}"
            )

        claims = self._verify(_bearer(headers), use="ask-read", aud=self.mcp_url, life=PASS2_LIFE)
        if claims is None:
            return refuse("pass_invalid")
        if not self.enabled or claims["sub"] in self.revoked:
            return refuse("ask_off")
        if len(body) > MAX_REQUEST_BYTES:
            reply = _rpc_failure(413, -32600, "Request too large.")
            return self._record("read", "-", reply, "too_large")
        if headers.get("content-type", "").split(";")[0].strip().lower() != _JSON:
            reply = _rpc_failure(415, -32600, "Send application/json.")
            return self._record("read", "-", reply, "content_type")
        if _JSON not in headers.get("accept", "") and "*/*" not in headers.get("accept", ""):
            reply = _rpc_failure(406, -32600, "Accept application/json.")
            return self._record("read", "-", reply, "accept")
        try:
            message = json.loads(body)
        except ValueError:
            return self._record("read", "-", _rpc_failure(400, -32700, "Parse error."), "parse")
        if (
            not isinstance(message, dict)
            or message.get("jsonrpc") != "2.0"
            or not isinstance(message.get("method"), str)
        ):
            return self._record("read", "-", _rpc_failure(400, -32600, "Invalid."), "envelope")
        method = message["method"]
        if "id" not in message:  # a notification: nothing to answer
            return self._record("read", method, Reply(202, {}, b""), "ok")
        request_id = message["id"]
        params = message.get("params") or {}
        if method == "tools/call":
            jti = claims["jti"]
            if self._tool_calls[jti] >= MAX_TOOL_CALLS:
                return refuse("too_many", method)
            if jti in self._in_flight:  # one request at a time on a pass
                return refuse("unavailable", method)
            self._tool_calls[jti] += 1
            self._in_flight.add(jti)
            try:
                if self.read_delay:
                    await asyncio.sleep(self.read_delay)
                return self._tools_call(request_id, params)
            finally:
                self._in_flight.discard(jti)
        if method == "tools/list":
            return self._tools_list(request_id)
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "fake-partner", "version": "1"},
            }
            return self._record("read", method, _rpc(request_id, result=result), "ok")
        if method == "ping":
            return self._record("read", method, _rpc(request_id, result={}), "ok")
        error = {"code": -32601, "message": "Method not found."}
        return self._record("read", method, _rpc(request_id, error=error), "method_not_found")

    def _tools_list(self, request_id: Any) -> Reply:
        tools = json.loads(json.dumps(TOOLS))
        forced = self._take_fault("tools/list")
        outcome = "ok" if forced is None else f"forced:{forced}"
        if forced == "rpc_error":
            error = {"code": -32603, "message": "Internal error."}
            return self._record("read", "tools/list", _rpc(request_id, error=error), outcome)
        if forced == "missing_tool":
            tools = tools[:1]
        elif forced == "wrong_type":
            tools[1]["inputSchema"]["properties"]["limit"]["type"] = "string"
        reply = _rpc(request_id, result={"tools": tools})
        return self._record("read", "tools/list", reply, outcome)

    def _tools_call(self, request_id: Any, params: Any) -> Reply:
        name = params.get("name") if isinstance(params, dict) else None
        arguments = params.get("arguments", {}) if isinstance(params, dict) else None
        keys = tuple(sorted(arguments)) if isinstance(arguments, dict) else ()

        def record(reply: Reply, outcome: str) -> Reply:
            return self._record("read", "tools/call", reply, outcome, tool=name, argument_keys=keys)

        if name not in ("station_map", "dataset_rows") or not isinstance(arguments, dict):
            error = {"code": -32602, "message": "Unknown tool or arguments."}
            return record(_rpc(request_id, error=error), "invalid_params")
        forced = self._take_fault("tools/call")
        if forced == "rpc_error":
            error = {"code": -32603, "message": "Internal error."}
            return record(_rpc(request_id, error=error), f"forced:{forced}")
        if forced in ("internal", "scope_missing"):
            failure = query.ToolFailure(forced, "The read failed.", "Try again later.")
            result = _tool_result(failure.structured(), is_error=True)
            return record(_rpc(request_id, result=result), f"forced:{forced}")
        try:
            if name == "station_map":
                structured = query.station_map(self.data, arguments)
            else:
                structured = query.dataset_rows(self.data, arguments, cap=self.structured_cap)
        except query.ToolFailure as failure:
            result = _tool_result(failure.structured(), is_error=True)
            return record(_rpc(request_id, result=result), failure.code)
        if forced == "oversize":
            structured["padding"] = "x" * (query.MAX_STRUCTURED_BYTES + 1)
        elif forced == "bad_version":
            structured["v"] = 2
        outcome = "ok" if forced is None else f"forced:{forced}"
        return record(_rpc(request_id, result=_tool_result(structured)), outcome)

    # --- plugging into Channel -----------------------------------------------

    def transport(self) -> httpx.MockTransport:
        """An ``httpx.MockTransport`` serving this fake's issuer origin, and nothing else."""

        async def handler(request: httpx.Request) -> httpx.Response:
            url = request.url
            origin = f"{url.scheme}://{url.host}" + (f":{url.port}" if url.port else "")
            if origin != self.issuer:
                return httpx.Response(404, json={"detail": "not this partner"})
            body = await request.aread()
            headers = {key.lower(): value for key, value in request.headers.items()}
            reply = await self.handle(request.method, url.path, headers, body, client="mock")
            return httpx.Response(reply.status, headers=reply.headers, content=reply.body)

        return httpx.MockTransport(handler)

    async def fetch_jwks(self, url: str) -> dict[str, Any]:
        """A ``PartnerKeySet`` fetcher: Channel's own ``fetch_jwks`` over :meth:`transport`."""
        from channel.partner_ask.pass_check import fetch_jwks

        return await fetch_jwks(url, transport=self.transport())

    async def swap(self, pass1: str | None = None, *, sub: str = DEFAULT_SUB) -> SwapResult:
        """Channel's real ``swap_pass`` against this fake, for a fresh pass 1 by default."""
        from channel.partner_ask.swap import swap_pass

        token = pass1 if pass1 is not None else self.mint_pass1(sub)
        return await swap_pass(token, self.settings(), transport=self.transport())

    def read_client(self, pass2: str) -> ReadClient:
        """Channel's real ``ReadClient`` for this fake's read address."""
        from channel.partner_ask.read_client import ReadClient

        return ReadClient(self.mcp_url, pass2, transport=self.transport())

    @contextlib.contextmanager
    def wired(self, app_module: ModuleType, *, ask_address: str | None = None) -> Iterator[None]:
        """Point Channel's ask app (``channel.partner_ask.app``) at this fake, in-process.

        Sets ``CHANNEL_PARTNER_ASK_SETTINGS`` to :meth:`settings_json` and gives
        the app's three partner seams this fake's transport: the key set's
        fetcher (``PartnerKeySet``), ``swap_pass`` and ``ReadClient``. Resets
        the settings cache and the app's state on the way in and out.
        ``X-Origin-Verify`` is left to the caller.
        """
        from channel.partner_ask import pass_check, read_client, swap
        from channel.partner_ask import settings as partner_settings

        transport = self.transport()
        env = {partner_settings.SETTINGS_ENV: self.settings_json(ask_address)}
        seams = {
            "PartnerKeySet": functools.partial(pass_check.PartnerKeySet, fetch=self.fetch_jwks),
            "swap_pass": functools.partial(swap.swap_pass, transport=transport),
            "ReadClient": functools.partial(read_client.ReadClient, transport=transport),
        }
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(os.environ, env))
            for name, replacement in seams.items():
                stack.enter_context(mock.patch.object(app_module, name, replacement))
            partner_settings._reset_cache()
            app_module._reset_state()
            try:
                yield
            finally:
                partner_settings._reset_cache()
                app_module._reset_state()
