"""The co-host's schedule page at /ae-streams (2026-12-11). Every name, id and key here is made up.

The identity provider is faked: a test RSA key signs the id_tokens, ``signing_key`` answers with
its public half, and ``exchange_code`` hands back whatever token the test minted. No test reaches
the network.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import logging
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from omnigent.server.auth import UnifiedAuthProvider
from omnigent.server.oidc import OIDCConfig, mint_session_cookie
from starlette.requests import Request
from test_livestreams import disk, gist, settle  # noqa: F401 (fixtures)

from ae_omni_policies import admin_cards
from ae_omni_policies import router as ae_router
from ae_omni_policies import streams_site as ss

HOST = "streams.example.test"
SITE = f"https://{HOST}"
TENANT = "00000000-0000-0000-0000-000000000001"
OTHER_TENANT = "00000000-0000-0000-0000-000000000002"
ISSUER = f"https://login.example.test/{TENANT}/v2.0"
CLIENT_ID = "client-id-example"
SECRET = bytes.fromhex("ab" * 32)
STEVE = "steve@example.com"
STEVE_OID = "00000000-0000-0000-0000-0000000000aa"
REID_OID = "00000000-0000-0000-0000-0000000000bb"
OTHER_OID = "00000000-0000-0000-0000-0000000000cc"
OUTSIDER = "pat@elsewhere.test"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
WRONG_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
NEW_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
#: The real lookup, kept before the ``site`` fixture swaps it for the fake key.
REAL_SIGNING_KEY = ss.signing_key


def make_config(**over: Any) -> OIDCConfig:
    fields: dict[str, Any] = {
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "client_secret": "client-secret-example",
        "redirect_uri": "https://omni.example.test/auth/callback",
        "cookie_secret": SECRET,
        "scopes": "openid email profile",
        "session_ttl_hours": 8,
        "logout_redirect_uri": None,
        "allowed_domains": frozenset({"example.com"}),
        "provider_type": "oidc",
        "authorization_endpoint": "https://login.example.test/authorize",
        "token_endpoint": "https://login.example.test/token",
        "jwks_uri": "https://login.example.test/keys",
        "userinfo_endpoint": None,
        "allow_invites": False,
        "skip_email_verification": True,
        "email_claim": "preferred_username",
    }
    fields.update(over)
    return OIDCConfig(**fields)


class FakeStore:
    """Upstream's permission store, as far as this page may use it."""

    def __init__(self, *known: str) -> None:
        self.known = set(known)
        self.asked: list[str] = []
        self.created: list[str] = []

    def user_exists(self, user_id: str) -> bool:
        self.asked.append(user_id)
        return user_id in self.known

    def ensure_user(self, user_id: str) -> None:
        self.created.append(user_id)
        self.known.add(user_id)


class IdP:
    """The token endpoint: answers each exchange with the next minted id_token."""

    def __init__(self) -> None:
        self.claims: dict[str, Any] = {}
        self.key = KEY
        self.exchanges: list[tuple[str, str]] = []
        self.raw: dict[str, Any] | None = None

    async def exchange(self, config: Any, code: str, verifier: str) -> dict[str, Any]:
        self.exchanges.append((code, verifier))
        if self.raw is not None:
            return self.raw
        return {
            "id_token": jwt.encode(self.claims, self.key, algorithm="RS256", headers={"kid": "k1"})
        }


@pytest.fixture()
def site(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    config = make_config()
    store = FakeStore(STEVE, "reid@example.com", OUTSIDER)
    idp = IdP()
    monkeypatch.setenv(ss.HOST_ENV, HOST)
    monkeypatch.setenv(
        ss.MEMBERS_ENV, f" {STEVE.upper()} = {STEVE_OID.upper()} , reid@example.com={REID_OID}"
    )
    monkeypatch.setattr(ss, "oidc_config", lambda: config)
    monkeypatch.setattr(ss, "exchange_code", idp.exchange)
    monkeypatch.setattr(ss, "signing_key", lambda _config, _token: KEY.public_key())
    monkeypatch.setattr(ae_router, "_permission_store", lambda: store)
    monkeypatch.setattr(ss, "_asset", lambda name: f"/* {name} */".encode())
    ss.reset_caches()
    yield {"config": config, "store": store, "idp": idp}
    ss.reset_caches()


@pytest.fixture()
async def web(site: dict[str, Any]) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(ss.router, prefix=ss.PREFIX)
    transport = httpx.ASGITransport(app=app, client=("203.0.113.9", 4000))
    async with httpx.AsyncClient(transport=transport, base_url=SITE) as client:
        yield client


def good_claims(expected_nonce: str, **over: Any) -> dict[str, Any]:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "iat": now,
        "exp": now + 3600,
        "nonce": expected_nonce,
        "tid": TENANT,
        "oid": STEVE_OID,
        "preferred_username": "Steve@Example.com",
    }
    claims.update(over)
    return claims


async def start(web: httpx.AsyncClient) -> tuple[dict[str, list[str]], str]:
    answer = await web.get(f"{ss.PREFIX}/auth/login")
    assert answer.status_code == 302
    query = parse_qs(urlsplit(answer.headers["location"]).query)
    return query, answer.cookies[ss.STATE_COOKIE]


async def finish(web: httpx.AsyncClient, site: dict[str, Any], **over: Any) -> httpx.Response:
    query, state_cookie = await start(web)
    site["idp"].claims = good_claims(query["nonce"][0], **over)
    return await web.get(
        f"{ss.PREFIX}/auth/callback",
        params={"code": "code-1", "state": query["state"][0]},
        headers={"Cookie": f"{ss.STATE_COOKIE}={state_cookie}"},
    )


def session_for(
    login: str = STEVE,
    secret: bytes = SECRET,
    ttl: int = 3600,
    oid: str | None = None,
    tid: str = TENANT,
) -> str:
    oid = oid or {STEVE: STEVE_OID, "reid@example.com": REID_OID}.get(login, OTHER_OID)
    return ss.mint("session", {"sub": login, "oid": oid, "tid": tid}, secret, ttl)


def cookie(token: str) -> dict[str, str]:
    return {"Cookie": f"{ss.SESSION_COOKIE}={token}"}


def write_headers(token: str, **over: str | None) -> dict[str, str]:
    headers: dict[str, str | None] = {
        **cookie(token),
        "Origin": SITE,
        "Sec-Fetch-Site": "same-origin",
        "X-AE-Streams": "1",
        "Content-Type": "application/json",
    }
    headers.update(over)
    return {k: v for k, v in headers.items() if v is not None}


# ── sign-in ─────────────────────────────────────────────────────────────────


async def test_login_sends_pkce_state_nonce_and_the_exact_redirect(web, site) -> None:
    answer = await web.get(f"{ss.PREFIX}/auth/login?return_to=https://evil.test/&next=/x")
    assert answer.status_code == 302
    location = urlsplit(answer.headers["location"])
    assert (
        f"{location.scheme}://{location.netloc}{location.path}"
        == "https://login.example.test/authorize"
    )
    query = parse_qs(location.query)
    assert query["redirect_uri"] == [f"{SITE}/ae-streams/auth/callback"]
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["state"][0]) >= 32 and len(query["nonce"][0]) >= 32
    assert "openid" in query["scope"][0].split()
    # No return parameter of any kind rides along.
    assert not {"return_to", "next", "redirect", "return"} & set(query)
    assert "evil.test" not in answer.headers["location"]
    # The state cookie holds the verifier whose S256 is the challenge, signed with the derived key.
    raw = answer.cookies[ss.STATE_COOKIE]
    held = ss.verify("state", raw, SECRET)
    assert (
        held is not None
        and held["state"] == query["state"][0]
        and held["nonce"] == query["nonce"][0]
    )
    digest = hashlib.sha256(held["cv"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == query["code_challenge"][0]
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(raw, SECRET, algorithms=["HS256"], audience=ss.AUDIENCE)
    set_cookie = answer.headers["set-cookie"]
    assert set_cookie.startswith(f"{ss.STATE_COOKIE}=")
    for flag in ("HttpOnly", "Secure", "Path=/", "SameSite=lax", "Max-Age=600"):
        assert flag in set_cookie
    assert "Domain" not in set_cookie


async def test_a_member_signs_in_and_gets_the_streams_cookie(web, site) -> None:
    answer = await finish(web, site)
    assert answer.status_code == 303
    assert answer.headers["location"] == "/ae-streams/"
    cookies = answer.headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith(f"{ss.SESSION_COOKIE}="))
    for flag in ("HttpOnly", "Secure", "Path=/", "SameSite=lax", "Max-Age=43200"):
        assert flag in session
    assert "Domain" not in session
    assert any(
        c.startswith(f'{ss.STATE_COOKIE}=""') for c in cookies
    )  # the state cookie is cleared
    token = session.split(";", 1)[0].split("=", 1)[1]
    payload = ss.verify("session", token, SECRET)
    assert payload is not None and payload["sub"] == STEVE
    assert payload["oid"] == STEVE_OID and payload["tid"] == TENANT
    assert payload["exp"] - payload["iat"] == 12 * 3600
    assert site["idp"].exchanges[0][0] == "code-1"
    assert site["store"].created == []


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"iss": "https://login.example.test/other/v2.0"}, "id_token issuer"),
        ({"aud": "someone-else"}, "id_token audience"),
        ({"tid": OTHER_TENANT}, "tenant mismatch"),
        ({"tid": None}, "tenant mismatch"),
        ({"exp": int(time.time()) - 3600}, "id_token expired"),
        ({"nonce": "not-the-nonce"}, "nonce mismatch"),
        ({"oid": None}, "no oid"),
        ({"preferred_username": "pat@elsewhere.test"}, "domain not allowed"),
        ({"preferred_username": "reader@example.com"}, "not a member"),
        # The same login from another account (a renamed or reissued address).
        ({"oid": OTHER_OID}, "oid mismatch"),
        ({"preferred_username": None}, "no login claim"),
    ],
)
async def test_callback_refusals(web, site, caplog, over, reason) -> None:
    claims_over = {k: v for k, v in over.items() if v is not None}
    query, state_cookie = await start(web)
    claims = good_claims(query["nonce"][0], **claims_over)
    for name, value in over.items():
        if value is None:
            claims.pop(name, None)
    site["idp"].claims = claims
    with caplog.at_level(logging.INFO, logger=ss.__name__):
        answer = await web.get(
            f"{ss.PREFIX}/auth/callback",
            params={"code": "c", "state": query["state"][0]},
            headers={"Cookie": f"{ss.STATE_COOKIE}={state_cookie}"},
        )
    assert answer.status_code in (400, 403)
    assert ss.SESSION_COOKIE + "=" not in " ".join(
        c for c in answer.headers.get_list("set-cookie") if not c.startswith(ss.STATE_COOKIE)
    )
    assert f"sign-in refused ({reason})" in caplog.text
    assert answer.headers["content-type"].startswith("text/html")
    assert site["store"].created == []


async def test_a_bad_signature_is_refused(web, site, caplog) -> None:
    site["idp"].key = WRONG_KEY
    with caplog.at_level(logging.INFO, logger=ss.__name__):
        answer = await finish(web, site)
    assert answer.status_code == 403
    assert "sign-in refused (id_token invalid)" in caplog.text
    assert not any(
        c.startswith(f"{ss.SESSION_COOKIE}=") for c in answer.headers.get_list("set-cookie")
    )


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _forged(alg: str, claims: dict[str, Any], hmac_key: bytes | None = None) -> str:
    """A compact JWT under *alg* with kid k1: unsigned for ``none``, else HMAC-SHA256."""
    head = _b64(json.dumps({"alg": alg, "typ": "JWT", "kid": "k1"}).encode())
    signing_input = f"{head}.{_b64(json.dumps(claims).encode())}"
    if hmac_key is None:
        return f"{signing_input}."
    return f"{signing_input}.{_b64(hmac.new(hmac_key, signing_input.encode(), 'sha256').digest())}"


async def test_alg_none_and_hs256_with_the_public_key_are_refused(
    web, site, monkeypatch, caplog
) -> None:
    """Through the real JWKS lookup: ``alg: none`` and an HS256 token keyed with the published
    public key (the algorithm confusion attack) are both refused."""
    FakeJwks(monkeypatch, k1=KEY.public_key())
    monkeypatch.setattr(ss, "signing_key", REAL_SIGNING_KEY)
    pem = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    for alg, key in (("none", None), ("HS256", pem)):
        query, state_cookie = await start(web)
        site["idp"].raw = {"id_token": _forged(alg, good_claims(query["nonce"][0]), key)}
        with caplog.at_level(logging.INFO, logger=ss.__name__):
            answer = await web.get(
                f"{ss.PREFIX}/auth/callback",
                params={"code": "c", "state": query["state"][0]},
                headers={"Cookie": f"{ss.STATE_COOKIE}={state_cookie}"},
            )
        assert answer.status_code == 403, alg
        cookies = answer.headers.get_list("set-cookie")
        assert not any(c.startswith(f"{ss.SESSION_COOKIE}=") for c in cookies)
    assert caplog.text.count("sign-in refused (id_token invalid)") == 2
    # The same claims, properly signed, pass the same path.
    site["idp"].raw = None
    assert (await finish(web, site)).status_code == 303


async def test_bad_state_and_a_missing_state_cookie_are_refused(web, site, caplog) -> None:
    query, state_cookie = await start(web)
    site["idp"].claims = good_claims(query["nonce"][0])
    with caplog.at_level(logging.INFO, logger=ss.__name__):
        wrong = await web.get(
            f"{ss.PREFIX}/auth/callback",
            params={"code": "c", "state": "forged"},
            headers={"Cookie": f"{ss.STATE_COOKIE}={state_cookie}"},
        )
        missing = await web.get(
            f"{ss.PREFIX}/auth/callback", params={"code": "c", "state": query["state"][0]}
        )
        # A state cookie signed with upstream's own key (or any other) is not ours.
        foreign = jwt.encode(
            {
                "state": query["state"][0],
                "nonce": "n",
                "cv": "v",
                "typ": "state",
                "aud": ss.AUDIENCE,
                "iat": int(time.time()),
                "exp": int(time.time()) + 60,
            },
            SECRET,
            algorithm="HS256",
        )
        forged = await web.get(
            f"{ss.PREFIX}/auth/callback",
            params={"code": "c", "state": query["state"][0]},
            headers={"Cookie": f"{ss.STATE_COOKIE}={foreign}"},
        )
        # A session cookie is not a state cookie, even though both are ours.
        swapped = await web.get(
            f"{ss.PREFIX}/auth/callback",
            params={"code": "c", "state": query["state"][0]},
            headers={"Cookie": f"{ss.STATE_COOKIE}={session_for()}"},
        )
    assert [a.status_code for a in (wrong, missing, forged, swapped)] == [400, 400, 400, 400]
    assert "sign-in refused (state mismatch)" in caplog.text
    assert "sign-in refused (state cookie missing or invalid)" in caplog.text
    assert site["idp"].exchanges == []  # no code is spent on a bad state


async def test_non_ascii_state_or_nonce_gets_the_refusal_page(web, site, caplog) -> None:
    """``hmac.compare_digest`` raises on non-ASCII text; both compares refuse instead of a 500."""
    query, state_cookie = await start(web)
    site["idp"].claims = good_claims("n\u00f6nce-\u2603")
    with caplog.at_level(logging.INFO, logger=ss.__name__):
        state = await web.get(
            f"{ss.PREFIX}/auth/callback",
            params={"code": "c", "state": "st\u00e4te-\u2603"},
            headers={"Cookie": f"{ss.STATE_COOKIE}={state_cookie}"},
        )
        nonce = await web.get(
            f"{ss.PREFIX}/auth/callback",
            params={"code": "c", "state": query["state"][0]},
            headers={"Cookie": f"{ss.STATE_COOKIE}={state_cookie}"},
        )
    assert (state.status_code, nonce.status_code) == (400, 403)
    for answer in (state, nonce):
        assert answer.headers["content-type"].startswith("text/html")
        assert answer.headers["content-security-policy"] == ss.CSP
        assert "\u2603" not in answer.text and "\u00f6" not in answer.text
    assert "sign-in refused (state mismatch)" in caplog.text
    assert "sign-in refused (nonce mismatch)" in caplog.text


@pytest.mark.usefixtures("gist")
async def test_an_unhandled_error_is_a_plain_500_with_the_page_headers(
    web, site, monkeypatch, caplog
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("detail-that-must-not-leak")

    monkeypatch.setattr(ss, "domain_allowed", broken)
    monkeypatch.setattr(ss, "oidc_config", broken)
    with caplog.at_level(logging.ERROR, logger=ss.__name__):
        api = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(session_for()))
        login = await web.get(f"{ss.PREFIX}/auth/login")
    for answer in (api, login):
        assert answer.status_code == 500
        assert answer.headers["content-security-policy"] == ss.CSP
        assert answer.headers["x-content-type-options"] == "nosniff"
        assert "no-store" in answer.headers["cache-control"]
        assert "detail-that-must-not-leak" not in answer.text
        assert ss.FAILED in answer.text
    assert "streams: unhandled error on '/ae-streams/api/schedule'" in caplog.text


async def test_a_member_unknown_to_the_store_is_refused_and_not_created(web, site) -> None:
    site["store"].known.discard(STEVE)
    answer = await finish(web, site)
    assert answer.status_code == 403
    assert STEVE in site["store"].asked
    assert site["store"].created == []
    assert STEVE not in site["store"].known


async def test_an_unverified_email_claim_is_refused(web, site, monkeypatch, caplog) -> None:
    monkeypatch.setattr(ss, "oidc_config", lambda: make_config(skip_email_verification=False))
    with caplog.at_level(logging.INFO, logger=ss.__name__):
        answer = await finish(web, site)
    assert answer.status_code == 403
    assert "sign-in refused (login claim unverified)" in caplog.text


@pytest.mark.parametrize("verified", [False, "false", None])
async def test_an_email_marked_unverified_is_refused(
    web, site, monkeypatch, caplog, verified
) -> None:
    """``email_claim="email"`` with verification on: ``email_verified`` must say true."""
    config = make_config(email_claim="email", skip_email_verification=False)
    monkeypatch.setattr(ss, "oidc_config", lambda: config)
    over: dict[str, Any] = {"email": "Steve@Example.com"}
    if verified is not None:
        over["email_verified"] = verified
    with caplog.at_level(logging.INFO, logger=ss.__name__):
        answer = await finish(web, site, **over)
    assert answer.status_code == 403
    assert "sign-in refused (email unverified)" in caplog.text
    assert not any(
        c.startswith(f"{ss.SESSION_COOKIE}=") for c in answer.headers.get_list("set-cookie")
    )
    # The same claims with email_verified true sign in, so the refusal is the flag alone.
    assert (
        await finish(web, site, email="Steve@Example.com", email_verified=True)
    ).status_code == 303


async def test_no_allowed_domains_refuses_everyone(web, site, monkeypatch) -> None:
    monkeypatch.setattr(ss, "oidc_config", lambda: make_config(allowed_domains=None))
    answer = await finish(web, site)
    assert answer.status_code == 403


async def test_logout_clears_the_cookie(web, site) -> None:
    answer = await web.get(f"{ss.PREFIX}/auth/logout", headers=cookie(session_for()))
    assert answer.status_code == 200
    cleared = answer.headers["set-cookie"]
    assert cleared.startswith(f'{ss.SESSION_COOKIE}=""') and "Max-Age=0" in cleared


@pytest.mark.usefixtures("gist")
async def test_logout_is_stateless_and_the_list_is_the_way_to_end_access(
    web, site, monkeypatch
) -> None:
    """What the docs promise: signing out clears this browser's cookie only. A copy taken before
    still works until its 12 h expiry; taking the person off the list ends it at once."""
    token = session_for(ttl=ss.SESSION_TTL_S)
    await web.get(f"{ss.PREFIX}/auth/logout", headers=cookie(token))
    copied = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))
    assert copied.status_code == 200
    monkeypatch.setenv(ss.MEMBERS_ENV, f"reid@example.com={REID_OID}")
    removed = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))
    assert removed.status_code == 401
    expired = session_for(ttl=-ss.LEEWAY_S - 1)
    monkeypatch.setenv(ss.MEMBERS_ENV, f"{STEVE}={STEVE_OID}")
    assert (await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(expired))).status_code == 401


async def test_without_oidc_the_page_is_off(web, site, monkeypatch) -> None:
    monkeypatch.setattr(ss, "oidc_config", lambda: None)
    assert (await web.get(f"{ss.PREFIX}/auth/login")).status_code == 503
    assert (
        await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(session_for()))
    ).status_code == 503


def test_the_tenant_comes_from_the_issuer() -> None:
    assert ss.expected_tenant(ISSUER) == TENANT
    assert ss.expected_tenant("https://login.example.test/common/v2.0") is None


# ── the API ─────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("gist")
async def test_the_api_needs_the_streams_cookie(web, site) -> None:
    refused = await web.get(f"{ss.PREFIX}/api/schedule")
    assert refused.status_code == 401
    # The page's tests (web/test/streamsSite.test.ts, SIGN_IN) use this exact body.
    assert refused.json() == {
        "error": {"code": "sign_in", "message": "Sign in to see the schedule."}
    }
    assert (await web.get(f"{ss.PREFIX}/api/slot/ae-2026-12-17")).status_code == 401
    expired = session_for(ttl=-10)
    assert (await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(expired))).status_code == 401
    answer = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(session_for()))
    assert answer.status_code == 200
    body = answer.json()
    assert body["viewer"] == STEVE
    assert [slot["key"] for slot in body["slots"]] == ["ae-2026-12-17", "hc-2026-12-18"]
    assert "site_url" not in body
    detail = await web.get(f"{ss.PREFIX}/api/slot/ae-2026-12-17", headers=cookie(session_for()))
    assert detail.status_code == 200 and detail.json()["key"] == "ae-2026-12-17"


@pytest.mark.usefixtures("gist")
async def test_the_member_check_reruns_on_every_request(web, site, monkeypatch) -> None:
    token = session_for()
    assert (await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))).status_code == 200
    monkeypatch.setenv(ss.MEMBERS_ENV, f"reid@example.com={REID_OID}")
    assert (await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))).status_code == 401
    # The store's yes is kept 60 s; a no is never kept.
    monkeypatch.setenv(ss.MEMBERS_ENV, f"{STEVE}={STEVE_OID}")
    asked = len(site["store"].asked)
    await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))
    assert len(site["store"].asked) == asked
    ss.reset_caches()
    site["store"].known.discard(STEVE)
    assert (await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))).status_code == 401


@pytest.mark.usefixtures("gist")
async def test_a_cookie_must_still_match_the_listed_oid_and_tenant(web, site, monkeypatch) -> None:
    token = session_for()
    assert (await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))).status_code == 200
    # The list now names another account for the same login: the live cookie stops at once,
    # even though the store's yes for the login is still cached.
    monkeypatch.setenv(ss.MEMBERS_ENV, f"{STEVE}={OTHER_OID}")
    assert (await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))).status_code == 401
    monkeypatch.setenv(ss.MEMBERS_ENV, f"{STEVE}={STEVE_OID}")
    assert (await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))).status_code == 200
    for other in (
        session_for(oid=OTHER_OID),
        session_for(tid=OTHER_TENANT),
        ss.mint("session", {"sub": STEVE, "tid": TENANT}, SECRET, 3600),
        ss.mint("session", {"sub": STEVE, "oid": STEVE_OID}, SECRET, 3600),
    ):
        answer = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(other))
        assert answer.status_code == 401


@pytest.mark.parametrize(
    "listed",
    [STEVE, f"{STEVE}=", f"{STEVE}=not-a-uuid", f"{STEVE} {STEVE_OID}", f"{STEVE}=@{STEVE_OID}"],
)
async def test_an_entry_without_an_oid_lets_nobody_in(web, site, monkeypatch, listed) -> None:
    monkeypatch.setenv(ss.MEMBERS_ENV, listed)
    assert ss.member_oid(STEVE) is None
    answer = await finish(web, site)
    assert answer.status_code == 403
    cookies = answer.headers.get_list("set-cookie")
    assert not any(c.startswith(f"{ss.SESSION_COOKIE}=") for c in cookies)
    api = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(session_for()))
    assert api.status_code == 401


def test_members_parse_login_and_oid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ss.MEMBERS_ENV, f" A@Example.com = {STEVE_OID.upper()} ,b@example.com, ,")
    assert ss.members() == {"a@example.com": STEVE_OID, "b@example.com": None}


@pytest.mark.usefixtures("gist")
async def test_an_omnigent_credential_is_refused_on_the_streams_api(web, site) -> None:
    upstream = mint_session_cookie(STEVE, SECRET, 8, "oidc")
    for headers in (
        {"Authorization": f"Bearer {upstream}"},
        {"Cookie": f"__Host-ap_session={upstream}"},
        {"Cookie": f"{ss.SESSION_COOKIE}={upstream}"},
        # Even a good streams cookie is refused when a bearer rides along.
        {**cookie(session_for()), "Authorization": f"Bearer {upstream}"},
        {"Authorization": f"Bearer {session_for()}"},
    ):
        answer = await web.get(f"{ss.PREFIX}/api/schedule", headers=headers)
        assert answer.status_code == 401, headers


def test_the_streams_cookie_is_refused_by_omnigent() -> None:
    """What ``GET /v1/me`` asks: upstream's provider never accepts a streams token."""
    provider = UnifiedAuthProvider(source="oidc", oidc_config=make_config())

    def ask(headers: dict[str, str]) -> str | None:
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/v1/me",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        }
        return provider.get_user_id(Request(scope))

    streams = session_for()
    assert ask({"Authorization": f"Bearer {streams}"}) is None
    assert ask({"Cookie": f"__Host-ap_session={streams}"}) is None
    # The same provider accepts its own token, so the refusal is the key, not the setup.
    assert (
        ask({"Authorization": f"Bearer {mint_session_cookie(STEVE, SECRET, 8, 'oidc')}"}) == STEVE
    )


def test_the_streams_origin_is_not_trusted_by_omnigent(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import HTTPException
    from omnigent.server.routes._origin import require_trusted_origin

    monkeypatch.setenv(ss.HOST_ENV, HOST)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/ae/livestreams/slot",
        "server": ("omni.example.test", 443),
        "scheme": "https",
        "headers": [(b"host", b"omni.example.test"), (b"origin", SITE.encode())],
    }
    with pytest.raises(HTTPException):
        require_trusted_origin(Request(scope))


@pytest.mark.usefixtures("gist")
async def test_writes_tick_and_log_the_login(web, site, disk, caplog) -> None:  # noqa: F811
    with caplog.at_level(logging.INFO):
        answer = await web.post(
            f"{ss.PREFIX}/api/slot",
            content=json.dumps(
                {"key": "ae-2026-12-17", "field": "linkedinStevePosted", "value": True}
            ),
            headers=write_headers(session_for()),
        )
    assert answer.status_code == 200, answer.text
    assert answer.json()["fields"]["linkedinStevePosted"]["value"] is True
    assert f"streams: write by {STEVE!r}: linkedinStevePosted on ae-2026-12-17" in caplog.text
    await settle()


@pytest.mark.parametrize(
    ("over", "status"),
    [
        ({"Origin": None}, 403),
        ({"Origin": "https://omni.example.test"}, 403),
        ({"Origin": "null"}, 403),
        ({"Sec-Fetch-Site": None}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
        ({"X-AE-Streams": None}, 403),
        ({"X-AE-Streams": "0"}, 403),
        ({"Content-Type": None}, 415),
        ({"Content-Type": "text/plain"}, 415),
    ],
)
async def test_each_write_check_alone_refuses(web, site, gist, over, status) -> None:  # noqa: F811 (the fixture)
    answer = await web.post(
        f"{ss.PREFIX}/api/slot",
        content=json.dumps({"key": "ae-2026-12-17", "field": "adRun", "value": True}),
        headers=write_headers(session_for(), **over),
    )
    assert answer.status_code == status
    assert gist.calls.count("PATCH") == 0


@pytest.mark.usefixtures("gist")
async def test_write_bodies_are_checked(web, site) -> None:
    token = session_for()
    for body, status in (
        ("not json", 400),
        (json.dumps([1]), 400),
        (json.dumps({"key": "ae-2026-12-17", "field": "adRun"}), 400),
        (json.dumps({"key": "ae-2026-12-17", "field": "adRun", "value": True, "x": 1}), 400),
        (json.dumps({"key": "../v1", "field": "adRun", "value": True}), 404),
        (json.dumps({"key": "ae-2026-12-17", "field": "guestName", "value": "x"}), 400),
        (json.dumps({"key": "ae-2026-12-17", "field": "host", "value": "<b>x</b>"}), 400),
        (json.dumps({"key": "ae-2026-12-17", "field": "adRun", "value": "x" * 5000}), 413),
    ):
        answer = await web.post(
            f"{ss.PREFIX}/api/slot", content=body, headers=write_headers(token)
        )
        assert answer.status_code == status, body[:60]
    unauth = await web.post(
        f"{ss.PREFIX}/api/slot",
        content=json.dumps({"key": "ae-2026-12-17", "field": "adRun", "value": True}),
        headers={k: v for k, v in write_headers(token).items() if k != "Cookie"},
    )
    assert unauth.status_code == 401


# ── host, paths and headers ─────────────────────────────────────────────────


@pytest.mark.usefixtures("gist")
async def test_other_hosts_get_404_everywhere(web, site) -> None:
    for path in (
        "/",
        "/auth/login",
        "/auth/callback?code=c&state=s",
        "/api/schedule",
        "/static/streams.js",
    ):
        for host in ("omni.example.test", "localhost", f"{HOST}.evil.test", f"x.{HOST}"):
            answer = await web.get(
                f"{ss.PREFIX}{path}", headers={"Host": host, **cookie(session_for())}
            )
            assert answer.status_code == 404, (host, path)
            assert answer.headers["content-security-policy"] == ss.CSP
    assert (await web.get(f"{ss.PREFIX}/", headers={"Host": f"{HOST}:443"})).status_code == 200


async def test_paths_outside_the_routes_reach_nothing(web, site) -> None:
    for path in (
        "/..%2Fv1",
        "/..%2Fv1%2Fme",
        "/%2e%2e/v1/me",
        "/static/..%2F..%2Frouter.py",
        "/api/slot/..%2F..%2Fv1",
        "/nope",
        "/static/other.js",
    ):
        answer = await web.get(f"{ss.PREFIX}{path}", headers=cookie(session_for()))
        assert answer.status_code == 404, path
        assert answer.json() == {"error": {"code": "not_found", "message": "Not found."}}


async def test_the_full_app_keeps_traversal_under_the_prefix(client, monkeypatch) -> None:
    """On the real app, encoded traversal never reaches OmniGent's routes or its page."""
    monkeypatch.setenv(ss.HOST_ENV, HOST)
    ss.reset_caches()
    for path in (
        "/ae-streams/..%2Fv1",
        "/ae-streams/..%2Fv1%2Fme",
        "/ae-streams%2F..%2Fv1%2Fme",
        "/ae-streams/%2e%2e/v1/sessions",
    ):
        answer = await client.get(path, headers={"Host": HOST})
        assert answer.status_code == 404, path
        assert answer.headers.get("content-security-policy") == ss.CSP, path
    assert (
        await client.get("/ae-streams/", headers={"Host": "omni.example.test"})
    ).status_code == 404
    shell = await client.get("/ae-streams/", headers={"Host": HOST})
    assert shell.status_code == 200 and "streams-app" in shell.text


@pytest.mark.usefixtures("gist")
async def test_headers_and_a_data_free_shell(web, site) -> None:
    shell = await web.get(f"{ss.PREFIX}/", headers=cookie(session_for()))
    assert shell.status_code == 200
    assert shell.headers["content-security-policy"] == ss.CSP
    assert shell.headers["x-content-type-options"] == "nosniff"
    assert shell.headers["referrer-policy"] == "no-referrer"
    assert shell.headers["cache-control"] == "no-store"
    assert shell.text == ss.SHELL  # the same bytes whoever asks: no data, no login
    for word in ("Pat Example", STEVE, "ae-2026-12-17", "<style", "style=", "<script>"):
        assert word not in shell.text
    api = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(session_for()))
    assert api.headers["cache-control"] == "no-store"
    assert api.headers["content-security-policy"] == ss.CSP
    asset = await web.get(f"{ss.PREFIX}/static/streams.js")
    assert asset.status_code == 200 and asset.headers["content-type"].startswith("text/javascript")
    assert asset.headers["x-content-type-options"] == "nosniff"
    bare = await web.get(ss.PREFIX)
    assert bare.status_code == 308 and bare.headers["location"] == "/ae-streams/"


def test_the_csp_is_the_plans() -> None:
    assert ss.CSP == (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; media-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
        "form-action 'self'"
    )


# ── rate limits ─────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("gist")
async def test_rate_limits_per_ip_and_per_login(web, site, monkeypatch) -> None:
    monkeypatch.setattr(ss, "AUTH_IP_LIMIT", (3, 60.0))
    for _ in range(3):
        assert (
            await web.get(f"{ss.PREFIX}/auth/login", headers={"CF-Connecting-IP": "198.51.100.1"})
        ).status_code == 302
    limited = await web.get(
        f"{ss.PREFIX}/auth/login", headers={"CF-Connecting-IP": "198.51.100.1"}
    )
    assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
    # Another address is not held back by the first.
    assert (
        await web.get(f"{ss.PREFIX}/auth/login", headers={"CF-Connecting-IP": "198.51.100.2"})
    ).status_code == 302

    monkeypatch.setattr(ss, "IP_LIMIT", (5, 60.0))
    ss.reset_limits()
    for _ in range(5):
        await web.get(f"{ss.PREFIX}/", headers={"CF-Connecting-IP": "198.51.100.3"})
    assert (
        await web.get(f"{ss.PREFIX}/", headers={"CF-Connecting-IP": "198.51.100.3"})
    ).status_code == 429
    # Requests on another Host are not counted: they never reach the limiter.
    for _ in range(10):
        await web.get(
            f"{ss.PREFIX}/",
            headers={"CF-Connecting-IP": "198.51.100.4", "Host": "omni.example.test"},
        )
    assert (
        await web.get(f"{ss.PREFIX}/", headers={"CF-Connecting-IP": "198.51.100.4"})
    ).status_code == 200

    monkeypatch.setattr(ss, "IP_LIMIT", (1000, 60.0))
    monkeypatch.setattr(ss, "READ_LIMIT", (2, 60.0))
    ss.reset_limits()
    token = session_for()
    for ip in ("198.51.100.5", "198.51.100.6"):
        ok = await web.get(
            f"{ss.PREFIX}/api/schedule", headers={**cookie(token), "CF-Connecting-IP": ip}
        )
        assert ok.status_code == 200
    held = await web.get(
        f"{ss.PREFIX}/api/schedule", headers={**cookie(token), "CF-Connecting-IP": "198.51.100.7"}
    )
    assert held.status_code == 429
    # A bad cookie never spends a login's allowance: forged, expired, foreign-tenant and garbage
    # cookies naming the same login are all refused before the login's counter is touched.
    ss.reset_limits()
    bad = [
        session_for(secret=bytes.fromhex("cd" * 32)),
        session_for(ttl=-ss.LEEWAY_S - 1),
        session_for(tid=OTHER_TENANT),
        session_for(oid=OTHER_OID),
        "not-a-token",
        token[:-4] + "AAAA",
    ]
    for value in bad * 2:
        refused = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(value))
        assert refused.status_code == 401
    assert ss.read_limits.count(STEVE) == 0
    for _ in range(2):
        ok = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))
        assert ok.status_code == 200


@pytest.mark.usefixtures("gist")
async def test_reads_never_spend_the_write_allowance(web, site, disk) -> None:  # noqa: F811
    token = session_for()
    for _ in range(31):  # more than WRITE_LIMIT allows in a minute
        answer = await web.get(f"{ss.PREFIX}/api/schedule", headers=cookie(token))
        assert answer.status_code == 200
    tick = await web.post(
        f"{ss.PREFIX}/api/slot",
        content=json.dumps({"key": "ae-2026-12-17", "field": "adRun", "value": True}),
        headers=write_headers(token),
    )
    assert tick.status_code == 200, tick.text
    assert ss.read_limits.count(STEVE) == 31 and ss.write_limits.count(STEVE) == 1
    await settle()


async def test_a_flood_of_new_addresses_never_resets_older_counts(web, site, monkeypatch) -> None:
    """10,001 distinct CF-Connecting-IP values: the table drops old keys one by one, never all."""
    monkeypatch.setattr(ss, "AUTH_IP_LIMIT", (3, 60.0))
    for _ in range(3):
        await web.get(f"{ss.PREFIX}/auth/login", headers={"CF-Connecting-IP": "198.51.100.1"})
    ss.read_limits.allow(STEVE, ss.READ_LIMIT)
    for n in range(ss.Limiter.MAX_KEYS + 1):
        ip = f"10.{n >> 16 & 255}.{n >> 8 & 255}.{n & 255}"
        answer = await web.get(f"{ss.PREFIX}/", headers={"CF-Connecting-IP": ip})
        assert answer.status_code == 200
    assert len(ss.ip_limits) == ss.Limiter.MAX_KEYS
    assert ss.auth_limits.count("198.51.100.1") == 3
    assert ss.read_limits.count(STEVE) == 1  # login keys sit in their own table
    held = await web.get(f"{ss.PREFIX}/auth/login", headers={"CF-Connecting-IP": "198.51.100.1"})
    assert held.status_code == 429


def test_a_full_table_drops_the_key_touched_longest_ago(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ss.Limiter, "MAX_KEYS", 3)
    table = ss.Limiter()
    for key in ("a", "b", "c"):
        assert table.allow(key, (5, 60.0))
    table.allow("a", (5, 60.0))  # a is now the freshest
    table.allow("d", (5, 60.0))
    assert len(table) == 3
    assert (table.count("a"), table.count("b"), table.count("c"), table.count("d")) == (2, 0, 1, 1)


@pytest.mark.parametrize(
    ("given", "key"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:DB8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("not an address", "unknown"),
    ],
)
def test_clients_are_keyed_by_address_and_ipv6_by_its_64(given: str, key: str) -> None:
    scope = {
        "type": "http",
        "headers": [(b"cf-connecting-ip", given.encode())],
        "client": ("192.0.2.1", 1),
    }
    assert ss.client_ip(Request(scope)) == key


async def test_one_ipv6_64_shares_one_allowance(web, site, monkeypatch) -> None:
    monkeypatch.setattr(ss, "AUTH_IP_LIMIT", (2, 60.0))
    for ip in ("2001:db8:1:2::1", "2001:db8:1:2::2"):
        answer = await web.get(f"{ss.PREFIX}/auth/login", headers={"CF-Connecting-IP": ip})
        assert answer.status_code == 302
    same = await web.get(
        f"{ss.PREFIX}/auth/login", headers={"CF-Connecting-IP": "2001:db8:1:2::3"}
    )
    assert same.status_code == 429
    other = await web.get(
        f"{ss.PREFIX}/auth/login", headers={"CF-Connecting-IP": "2001:db8:1:3::1"}
    )
    assert other.status_code == 302


class FakeJwks:
    """The JWKS endpoint behind ``urllib.request.urlopen``: the real ``signing_key`` and PyJWT run,
    only the network is replaced. ``keys`` maps kid to the public key published under it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, **keys: Any) -> None:
        self.keys = keys
        self.fetches: list[tuple[str, float]] = []
        monkeypatch.setattr(jwt.jwks_client.urllib.request, "urlopen", self.urlopen)

    def urlopen(self, request: Any, timeout: float, context: Any = None) -> io.BytesIO:
        self.fetches.append((request.full_url, timeout))
        published = []
        for kid, key in self.keys.items():
            jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key, as_dict=True)
            published.append({**jwk, "kid": kid, "use": "sig", "alg": "RS256"})
        return io.BytesIO(json.dumps({"keys": published}).encode())


def signed(key: Any, kid: str, **over: Any) -> str:
    return jwt.encode(good_claims("n-1", **over), key, algorithm="RS256", headers={"kid": kid})


def test_jwks_rotation_and_removal_through_the_real_lookup(site, monkeypatch) -> None:
    config = site["config"]
    endpoint = FakeJwks(monkeypatch, k1=KEY.public_key())
    monkeypatch.setattr(ss, "signing_key", REAL_SIGNING_KEY)
    assert ss.check_id_token(config, signed(KEY, "k1"), "n-1")["oid"] == STEVE_OID
    assert ss.check_id_token(config, signed(KEY, "k1"), "n-1")["oid"] == STEVE_OID
    assert endpoint.fetches == [(config.jwks_uri, ss.JWKS_TIMEOUT_S)]  # the set is cached
    client = ss._jwks_clients[config.jwks_uri]
    assert client.timeout == ss.JWKS_TIMEOUT_S and client.jwk_set_cache is not None

    # Rotation: Entra publishes k2 and drops k1. A token under the unknown kid fetches the set
    # again at once and verifies.
    endpoint.keys = {"k2": NEW_KEY.public_key()}
    assert ss.check_id_token(config, signed(NEW_KEY, "k2"), "n-1")["oid"] == STEVE_OID
    assert len(endpoint.fetches) == 2
    # Removal: k1 was trusted a moment ago, but no per-key cache keeps it now.
    with pytest.raises(ss.Refusal) as refused:
        ss.check_id_token(config, signed(KEY, "k1"), "n-1")
    assert refused.value.reason == "id_token invalid"
    assert len(endpoint.fetches) == 3

    # The set itself expires after JWKS_LIFESPAN_S and is fetched again.
    later = time.monotonic() + ss.JWKS_LIFESPAN_S + 1
    monkeypatch.setattr(jwt.jwk_set_cache.time, "monotonic", lambda: later)
    assert ss.check_id_token(config, signed(NEW_KEY, "k2"), "n-1")["oid"] == STEVE_OID
    assert len(endpoint.fetches) == 4


def test_an_unreachable_jwks_refuses_the_sign_in(site, monkeypatch) -> None:
    def down(request: Any, timeout: float, context: Any = None) -> Any:
        raise TimeoutError("timed out")

    monkeypatch.setattr(jwt.jwks_client.urllib.request, "urlopen", down)
    monkeypatch.setattr(ss, "signing_key", REAL_SIGNING_KEY)
    with pytest.raises(ss.Refusal) as refused:
        ss.check_id_token(site["config"], signed(KEY, "k1"), "n-1")
    assert refused.value.reason == "id_token invalid"


async def test_the_id_token_is_checked_off_the_event_loop(web, site, monkeypatch) -> None:
    loop_thread = threading.get_ident()
    seen: list[int] = []

    def lookup(_config: Any, _token: str) -> Any:
        seen.append(threading.get_ident())
        return KEY.public_key()

    monkeypatch.setattr(ss, "signing_key", lookup)
    assert (await finish(web, site)).status_code == 303
    assert seen and seen[0] != loop_thread


class Body:
    """An ASGI request body sent in chunks, counting how many the app pulls."""

    def __init__(self, *chunks: bytes) -> None:
        self.chunks = list(chunks)
        self.pulled = 0

    async def receive(self) -> dict[str, Any]:
        self.pulled += 1
        chunk = self.chunks.pop(0) if self.chunks else b""
        return {"type": "http.request", "body": chunk, "more_body": bool(self.chunks)}


def body_request(body: Body, length: str | None) -> Request:
    headers = [(b"content-type", b"application/json")]
    if length is not None:
        headers.append((b"content-length", length.encode()))
    scope = {"type": "http", "method": "POST", "path": "/", "headers": headers}
    return Request(scope, body.receive)


async def test_the_tick_body_cap_reads_no_further_than_it_must() -> None:
    # A declared length over the cap is refused before a single chunk is pulled.
    body = Body(b"x" * 10)
    assert await ss.read_capped(body_request(body, str(ss.BODY_MAX + 1))) is None
    assert body.pulled == 0
    for bad in ("12abc", "-1", "\u0661\u0662"):
        body = Body(b"{}")
        assert await ss.read_capped(body_request(body, bad)) is None
        assert body.pulled == 0
    # No declared length (chunked): reading stops at the first chunk past the cap.
    body = Body(*([b"x" * 1024] * 50))
    assert await ss.read_capped(body_request(body, None)) is None
    assert body.pulled == ss.BODY_MAX // 1024 + 1
    # A lying small length still stops at the cap.
    body = Body(*([b"x" * 1024] * 50))
    assert await ss.read_capped(body_request(body, "10")) is None
    assert body.pulled == ss.BODY_MAX // 1024 + 1
    body = Body(b'{"a":', b" 1}")
    assert await ss.read_capped(body_request(body, "8")) == b'{"a": 1}'


async def test_a_declared_oversize_tick_is_refused_with_413(web, site) -> None:
    async def huge() -> Any:
        yield b"x" * 100

    answer = await web.post(
        f"{ss.PREFIX}/api/slot",
        content=huge(),
        headers={**write_headers(session_for()), "Content-Length": str(ss.BODY_MAX + 1)},
    )
    assert answer.status_code == 413


async def test_identity_provider_strings_are_logged_escaped(web, site, caplog) -> None:
    forged = "x\nstreams: admin@example.com signed in\n@example.com"
    with caplog.at_level(logging.INFO, logger=ss.__name__):
        answer = await finish(web, site, preferred_username=forged)
        good = await finish(web, site)
    assert (answer.status_code, good.status_code) == (403, 303)
    assert repr(forged.lower()) + " is not a member" in caplog.text
    assert not any(r.getMessage().startswith("streams: admin@") for r in caplog.records)
    assert "\n" not in "".join(r.getMessage() for r in caplog.records)
    assert f"streams: {STEVE!r} signed in" in caplog.text


async def test_the_page_is_off_while_the_host_is_unset(
    web: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ss.HOST_ENV)
    for host in (HOST, "", ":443"):
        answer = await web.get(f"{ss.PREFIX}/", headers={"host": host})
        assert answer.status_code == 404
    rows = [f for c in admin_cards.CATALOG for f in c.fields if f.env == ss.HOST_ENV]
    assert admin_cards._field_row(rows[0], {}, {})["status"] == "missing"
