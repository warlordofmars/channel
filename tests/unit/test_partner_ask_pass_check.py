# Copyright (c) 2026 John Carter. All rights reserved.
"""Unit tests for ``channel.partner_ask.pass_check`` (#655, contract v1 §2).

Passes are signed for real with throwaway P-256 keys generated per test
session, and the key set is served by an injected fetcher, so the code
under test runs its real verification path end to end. Every address is
made up.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from jose import jwk
from jose import jwt as jose_jwt

from channel.partner_ask import pass_check as pc
from channel.partner_ask.settings import PartnerSettings

ISSUER = "https://partner.example.test"
ASK = "https://channel.example.test/api/ask"
OTHER_ENV_ASK = "https://channel-dev.example.test/api/ask"

SETTINGS = PartnerSettings(
    issuer=ISSUER,
    ask_address=ASK,
    app_origin="https://app.partner.example.test",
    shared_secret="s" * 40,
)


def _keypair() -> tuple[bytes, dict[str, Any]]:
    private = ec.generate_private_key(ec.SECP256R1())
    private_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    public_jwk = jwk.construct(public_pem, algorithm="ES256").to_dict()
    return private_pem, public_jwk


_PRIVATE, _PUBLIC = _keypair()
_OTHER_PRIVATE, _ = _keypair()


def _jwks(*keys: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {"keys": [{**key, "kid": kid} for kid, key in keys]}


GOOD_JWKS = _jwks(("k1", _PUBLIC))


def _claims(**changes: Any) -> dict[str, Any]:
    now = int(time.time())
    claims: dict[str, Any] = {
        "v": 1,
        "iss": ISSUER,
        "aud": ASK,
        "sub": "person-123",
        "use": "ask",
        "jti": "question-abc",
        "iat": now,
        "exp": now + 120,
    }
    for name, value in changes.items():
        if value is _DROP:
            claims.pop(name)
        else:
            claims[name] = value
    return claims


_DROP = object()


def _sign(
    claims: dict[str, Any], *, key: bytes = _PRIVATE, kid: str | None = "k1", **headers: Any
) -> str:
    hdrs: dict[str, Any] = dict(headers)
    if kid is not None:
        hdrs["kid"] = kid
    return jose_jwt.encode(claims, key, algorithm="ES256", headers=hdrs)


def _b64(obj: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def _sign_raw(header: dict[str, Any], claims: dict[str, Any]) -> str:
    """Sign with exactly the given header; jose always adds ``typ`` itself."""
    private = serialization.load_pem_private_key(_PRIVATE, password=None)
    assert isinstance(private, ec.EllipticCurvePrivateKey)
    signing_input = f"{_b64(header)}.{_b64(claims)}".encode()
    r, s_ = decode_dss_signature(private.sign(signing_input, ec.ECDSA(hashes.SHA256())))
    raw = r.to_bytes(32, "big") + s_.to_bytes(32, "big")
    return f"{signing_input.decode()}.{base64.urlsafe_b64encode(raw).rstrip(b'=').decode()}"


class _Fetcher:
    """Serves key sets in order, counting fetches."""

    def __init__(self, *results: dict[str, Any] | Exception) -> None:
        self.results = list(results)
        self.calls = 0

    async def __call__(self, url: str) -> dict[str, Any]:
        assert url == SETTINGS.jwks_url
        self.calls += 1
        result = self.results[min(self.calls, len(self.results)) - 1]
        if isinstance(result, Exception):
            raise result
        return result


def _keyset(
    *results: dict[str, Any] | Exception, clock: Callable[[], float] | None = None
) -> tuple[pc.PartnerKeySet, _Fetcher]:
    fetcher = _Fetcher(*results) if results else _Fetcher(GOOD_JWKS)
    return pc.PartnerKeySet(
        SETTINGS.jwks_url, fetch=fetcher, clock=clock or time.monotonic
    ), fetcher


async def _verify(token: str, keyset: pc.PartnerKeySet | None = None) -> pc.PassClaims:
    ks = keyset or _keyset()[0]
    return await pc.verify_partner_pass(token, SETTINGS, ks)


async def _reason(token: Any, keyset: pc.PartnerKeySet | None = None) -> str:
    with pytest.raises(pc.PassInvalid) as info:
        await _verify(token, keyset)
    return info.value.reason


# --- the good path ---------------------------------------------------------


async def test_a_valid_pass_returns_its_claims() -> None:
    claims = _claims()
    result = await _verify(_sign(claims))
    assert result == pc.PassClaims(
        sub="person-123", jti="question-abc", iat=claims["iat"], exp=claims["exp"]
    )


async def test_unknown_extra_claims_are_ignored() -> None:
    result = await _verify(_sign(_claims(note="extra")))
    assert result.jti == "question-abc"


async def test_a_pass_within_the_clock_allowance_is_accepted() -> None:
    now = int(time.time())
    result = await _verify(_sign(_claims(iat=now + 25, exp=now + 145)))
    assert result.iat == now + 25


# --- shape and header --------------------------------------------------------


async def test_a_pass_over_2048_bytes_is_refused() -> None:
    assert await _reason(_sign(_claims(sub="x" * 2100))) == "too_large"


@pytest.mark.parametrize("token", ["not-a-jwt", "", "a.b.c"])
async def test_a_malformed_pass_is_refused(token: str) -> None:
    assert await _reason(token) == "malformed"


async def test_a_non_string_pass_is_refused() -> None:
    assert await _reason(12345) == "malformed"


async def test_alg_none_is_refused() -> None:
    token = f"{_b64({'alg': 'none', 'typ': 'JWT', 'kid': 'k1'})}.{_b64(_claims())}."
    assert await _reason(token) == "algorithm"


async def test_es256_in_the_header_over_another_algorithms_signature_is_refused() -> None:
    # A valid ES256 header is not enough: the signature itself must verify.
    good = _sign(_claims())
    forged = (
        good.rsplit(".", 1)[0] + "." + base64.urlsafe_b64encode(b"x" * 64).rstrip(b"=").decode()
    )
    assert await _reason(forged) == "signature"


async def test_hs256_is_refused_even_with_a_known_kid() -> None:
    token = jose_jwt.encode(_claims(), "shared", algorithm="HS256", headers={"kid": "k1"})
    assert await _reason(token) == "algorithm"


async def test_a_missing_kid_is_refused() -> None:
    assert await _reason(_sign(_claims(), kid=None)) == "header"


async def test_a_non_jwt_typ_is_refused() -> None:
    token = jose_jwt.encode(
        _claims(), _PRIVATE, algorithm="ES256", headers={"kid": "k1", "typ": "at+jwt"}
    )
    assert await _reason(token) == "header"


async def test_a_header_without_typ_is_accepted() -> None:
    token = _sign_raw({"alg": "ES256", "kid": "k1"}, _claims())
    assert (await _verify(token)).jti == "question-abc"


# --- keys --------------------------------------------------------------------


async def test_an_unknown_kid_is_refused() -> None:
    assert await _reason(_sign(_claims(), kid="k9")) == "unknown_key"


async def test_a_pass_signed_by_another_key_is_refused() -> None:
    assert await _reason(_sign(_claims(), key=_OTHER_PRIVATE)) == "signature"


@pytest.mark.parametrize(
    "bad_key",
    [
        {"kty": "oct", "k": "c2VjcmV0", "kid": "k1"},
        {**_PUBLIC, "crv": "P-384", "kid": "k1"},
        {**_PUBLIC, "alg": "RS256", "kid": "k1"},
    ],
)
async def test_a_key_of_the_wrong_kind_is_refused(bad_key: dict[str, Any]) -> None:
    keyset, _ = _keyset({"keys": [bad_key]})
    assert await _reason(_sign(_claims()), keyset) == "key_type"


# --- claims ------------------------------------------------------------------


async def test_an_expired_pass_is_refused() -> None:
    now = int(time.time())
    assert await _reason(_sign(_claims(iat=now - 200, exp=now - 80))) == "expired"


async def test_a_pass_issued_in_the_future_is_refused() -> None:
    now = int(time.time())
    assert await _reason(_sign(_claims(iat=now + 60, exp=now + 180))) == "not_yet_valid"


@pytest.mark.parametrize("name", ["v", "iss", "aud", "sub", "use", "jti", "iat", "exp"])
async def test_every_claim_is_required(name: str) -> None:
    assert await _reason(_sign(_claims(**{name: _DROP}))) == "claims"


async def test_the_wrong_issuer_is_refused() -> None:
    assert await _reason(_sign(_claims(iss="https://other.example.test"))) == "issuer"


async def test_the_other_environments_audience_is_refused() -> None:
    assert await _reason(_sign(_claims(aud=OTHER_ENV_ASK))) == "audience"


async def test_an_audience_list_is_refused_even_if_it_holds_the_right_address() -> None:
    assert await _reason(_sign(_claims(aud=[ASK]))) == "audience"


async def test_a_read_pass_is_refused_at_the_ask_route() -> None:
    assert await _reason(_sign(_claims(use="ask-read"))) == "use"


@pytest.mark.parametrize("v", [2, True, "1"])
async def test_an_unknown_version_is_refused(v: Any) -> None:
    assert await _reason(_sign(_claims(v=v))) == "version"


async def test_a_life_over_120_seconds_is_refused() -> None:
    now = int(time.time())
    assert await _reason(_sign(_claims(iat=now, exp=now + 121))) == "lifetime"


@pytest.mark.parametrize(
    "changes",
    [
        {"sub": ""},
        {"sub": 7},
        {"jti": ""},
        {"jti": None},
        {"iat": 1.5},
        {"exp": True},
    ],
)
async def test_badly_typed_claims_are_refused(changes: dict[str, Any]) -> None:
    assert await _reason(_sign(_claims(**changes))) == "claims"


async def test_exp_not_after_iat_is_refused() -> None:
    now = int(time.time())
    assert await _reason(_sign(_claims(iat=now + 10, exp=now + 10))) == "lifetime"


async def test_a_refusal_never_carries_the_token() -> None:
    token = _sign(_claims(aud=OTHER_ENV_ASK))
    with pytest.raises(pc.PassInvalid) as info:
        await _verify(token)
    assert token not in str(info.value)
    assert token not in repr(info.value)


# --- the key set cache -------------------------------------------------------


async def test_the_key_set_is_fetched_once_and_cached() -> None:
    keyset, fetcher = _keyset()
    await _verify(_sign(_claims()), keyset)
    await _verify(_sign(_claims()), keyset)
    assert fetcher.calls == 1


async def test_the_key_set_is_refreshed_after_ten_minutes() -> None:
    now = [1000.0]
    keyset, fetcher = _keyset(clock=lambda: now[0])
    await _verify(_sign(_claims()), keyset)
    now[0] += 599
    await _verify(_sign(_claims()), keyset)
    assert fetcher.calls == 1
    now[0] += 1
    await _verify(_sign(_claims()), keyset)
    assert fetcher.calls == 2


async def test_an_unknown_kid_refetches_at_most_once_a_minute() -> None:
    now = [1000.0]
    keyset, fetcher = _keyset(clock=lambda: now[0])
    await _verify(_sign(_claims()), keyset)  # first fetch
    assert await _reason(_sign(_claims(), kid="k2"), keyset) == "unknown_key"
    assert fetcher.calls == 2  # one refetch for the unknown kid
    assert await _reason(_sign(_claims(), kid="k2"), keyset) == "unknown_key"
    assert fetcher.calls == 2  # throttled
    now[0] += 60
    assert await _reason(_sign(_claims(), kid="k2"), keyset) == "unknown_key"
    assert fetcher.calls == 3


async def test_a_rotated_key_is_picked_up_by_the_unknown_kid_refetch() -> None:
    rotated = _jwks(("k1", _PUBLIC), ("k2", _PUBLIC))
    keyset, fetcher = _keyset(GOOD_JWKS, rotated)
    await _verify(_sign(_claims()), keyset)
    result = await _verify(_sign(_claims(), kid="k2"), keyset)
    assert result.jti == "question-abc"
    assert fetcher.calls == 2


async def test_concurrent_lookups_share_one_fetch() -> None:
    gate = asyncio.Event()

    class _Slow(_Fetcher):
        async def __call__(self, url: str) -> dict[str, Any]:
            await gate.wait()
            return await super().__call__(url)

    fetcher = _Slow(GOOD_JWKS)
    keyset = pc.PartnerKeySet(SETTINGS.jwks_url, fetch=fetcher)
    tasks = [asyncio.create_task(_verify(_sign(_claims()), keyset)) for _ in range(3)]
    await asyncio.sleep(0)
    gate.set()
    await asyncio.gather(*tasks)
    assert fetcher.calls == 1


async def test_a_failed_fetch_is_unavailable_not_a_bad_pass() -> None:
    keyset, _ = _keyset(RuntimeError("down"))
    with pytest.raises(pc.KeySetUnavailable):
        await _verify(_sign(_claims()), keyset)


async def test_a_failed_refresh_is_unavailable() -> None:
    now = [1000.0]
    keyset, _ = _keyset(GOOD_JWKS, RuntimeError("down"), clock=lambda: now[0])
    await _verify(_sign(_claims()), keyset)
    now[0] += 600
    with pytest.raises(pc.KeySetUnavailable):
        await _verify(_sign(_claims()), keyset)


@pytest.mark.parametrize("body", [{"nokeys": []}, {"keys": "x"}, {"keys": ["x", 1]}])
async def test_a_malformed_key_set_is_unavailable(body: dict[str, Any]) -> None:
    keyset, _ = _keyset(body)
    with pytest.raises(pc.KeySetUnavailable):
        await _verify(_sign(_claims()), keyset)


async def test_keys_without_a_kid_are_skipped() -> None:
    keyset, _ = _keyset({"keys": [dict(_PUBLIC)] + GOOD_JWKS["keys"]})
    assert (await _verify(_sign(_claims()), keyset)).jti == "question-abc"


# --- the default fetcher -----------------------------------------------------


def _transport(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


async def test_fetch_jwks_returns_the_json_body() -> None:
    body = await pc.fetch_jwks(
        SETTINGS.jwks_url, transport=_transport(lambda r: httpx.Response(200, json=GOOD_JWKS))
    )
    assert body == GOOD_JWKS


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={}),
        httpx.Response(302, headers={"location": "https://elsewhere.example.test/jwks"}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["a", "list"]),
        httpx.Response(200, content=b"{" + b" " * 70_000 + b"}"),
    ],
)
async def test_fetch_jwks_refuses_bad_answers(response: httpx.Response) -> None:
    with pytest.raises(pc.KeySetUnavailable):
        await pc.fetch_jwks(SETTINGS.jwks_url, transport=_transport(lambda r: response))


async def test_fetch_jwks_wraps_network_errors() -> None:
    def _fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(pc.KeySetUnavailable):
        await pc.fetch_jwks(SETTINGS.jwks_url, transport=_transport(_fail))


async def test_the_default_key_set_uses_fetch_jwks(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    async def _fake(url: str) -> dict[str, Any]:
        seen.append(url)
        return GOOD_JWKS

    monkeypatch.setattr(pc, "fetch_jwks", _fake)
    keyset = pc.PartnerKeySet(SETTINGS.jwks_url)
    assert (await _verify(_sign(_claims()), keyset)).jti == "question-abc"
    assert seen == [SETTINGS.jwks_url]


async def test_an_unavailable_key_set_from_the_fetcher_keeps_its_reason() -> None:
    keyset, _ = _keyset(pc.KeySetUnavailable("status 503"))
    with pytest.raises(pc.KeySetUnavailable, match="status 503"):
        await _verify(_sign(_claims()), keyset)


# --- review findings on #658 ---------------------------------------------------


async def test_a_lone_surrogate_is_refused_not_raised() -> None:
    assert await _reason("\ud800") == "malformed"


async def test_a_failed_fetch_backs_off_before_fetching_again() -> None:
    now = [1000.0]
    keyset, fetcher = _keyset(RuntimeError("down"), GOOD_JWKS, clock=lambda: now[0])
    for _ in range(3):
        with pytest.raises(pc.KeySetUnavailable):
            await _verify(_sign(_claims(), kid="made-up"), keyset)
    assert fetcher.calls == 1  # no fetch per request while the partner is down
    now[0] += pc.FAILED_FETCH_BACKOFF_SECONDS
    assert (await _verify(_sign(_claims()), keyset)).jti == "question-abc"
    assert fetcher.calls == 2


async def test_a_failed_refresh_backs_off_too() -> None:
    now = [1000.0]
    keyset, fetcher = _keyset(GOOD_JWKS, RuntimeError("down"), GOOD_JWKS, clock=lambda: now[0])
    await _verify(_sign(_claims()), keyset)
    now[0] += 600
    for _ in range(2):
        with pytest.raises(pc.KeySetUnavailable):
            await _verify(_sign(_claims()), keyset)
    assert fetcher.calls == 2
    now[0] += pc.FAILED_FETCH_BACKOFF_SECONDS
    await _verify(_sign(_claims()), keyset)
    assert fetcher.calls == 3


async def test_fetch_jwks_refuses_an_encoded_body() -> None:
    response = httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"\x1f\x8b")
    with pytest.raises(pc.KeySetUnavailable):
        await pc.fetch_jwks(SETTINGS.jwks_url, transport=_transport(lambda r: response))


async def test_fetch_jwks_has_one_deadline_for_the_whole_fetch() -> None:
    async def _slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return httpx.Response(200, json=GOOD_JWKS)

    with pytest.raises(pc.KeySetUnavailable):
        await pc.fetch_jwks(SETTINGS.jwks_url, transport=httpx.MockTransport(_slow), timeout=0.05)
