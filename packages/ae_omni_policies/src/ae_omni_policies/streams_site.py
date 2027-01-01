"""The co-host's livestream schedule page, ``https://<AE_STREAMS_HOST>/ae-streams/`` (2026-12-11).

Why: the co-host needs the livestream schedule and its ticks without Admin Center access.
This router serves a separate signed-in page from the OmniGent server, on its own host, with its
own Microsoft sign-in and cookie, to a named list of people. It reads and writes through the same
:class:`ae_omni_policies.livestreams.Service` as the Admin Center's Social tab, so there is one
store and one gist copy.

=====================================  ===========  ==========================================
Route (under ``/ae-streams``)          Who          Answers
=====================================  ===========  ==========================================
``GET  /``                             anyone       the page shell: no data, one script and one
                                                    stylesheet
``GET  /static/streams.js|.css``       anyone       the page bundle (``ae_omni_extension/streams``)
``GET  /auth/login``                   anyone       302 to Microsoft (code flow, PKCE S256,
                                                    state, nonce); takes no return parameter
``GET  /auth/callback``                anyone       checks the sign-in, sets ``__Host-ae_streams``
``GET  /auth/logout``                  anyone       clears the cookie (stateless; see logout)
``GET  /api/schedule``                 a member     the schedule, plus ``viewer`` (the login)
``GET  /api/slot/{key}``               a member     one stream in full
``POST /api/slot``                     a member     ``{key, field, value}``: one tick
``GET  /api/shorts``                   a member     the AE streams under Shorts review
``GET  /api/shorts/{video}``           a member     one AE stream's packet, decisions and jobs
``GET  /api/shorts/{video}/{cid}/preview.mp4|stills.png``
                                       a member     the clip's media, with ``Range``
``POST /api/shorts/{video}/decide|publish|fix``
                                       a member     the Admin Center's saves, ``by`` the co-host
``GET  /api/blog``                     a member     AE posts waiting or answered this week
``GET  /api/blog/{slug}``              a member     one of those posts
``GET  /api/blog/{slug}/thumb|wide|phone.webp``
                                       a member     its picture, cached privately
``POST /api/blog/{slug}/answer``       a member     publish or skip, ``by`` the co-host
anything else under the prefix         nobody       404
=====================================  ===========  ==========================================

Every route answers 404 unless the request's Host is :data:`HOST_ENV`, so the page is not
reachable on the OmniGent host, and is off altogether while that is unset. Every
answer carries the CSP of the Social tab plan (section 2), ``nosniff`` and ``no-referrer``.

Sign-in is upstream's Entra app (the same issuer, client id and secret, the claim named by
``OMNIGENT_OIDC_EMAIL_CLAIM`` and ``OMNIGENT_OIDC_ALLOWED_DOMAINS``), read from upstream's own
:class:`omnigent.server.oidc.OIDCConfig`, with its own redirect URI
``https://<host>/ae-streams/auth/callback``. The id_token is checked here against the JWKS for
signature, issuer, audience, expiry, the nonce and the tenant (``tid`` must be the tenant in the
issuer's path). A person gets in only when all of these hold: the login (the lowercased claim) is
in an allowed domain, is listed in :data:`MEMBERS_ENV` as ``login=oid`` with the id_token's
``oid`` (the Entra object id), and is already known to upstream's permission store
(``user_exists``; this module never creates a user). The cookie carries the login, oid and tenant,
and every API request checks them against the list and the issuer again (the store's yes is kept
:data:`MEMBER_CACHE_S`), so taking a name off the list, or changing its oid, ends that person's
access at once even with a live cookie.

Every token this module signs (the session cookie and the state cookie, which holds the state,
nonce and PKCE verifier) is an HS256 JWT keyed by HMAC-SHA256 of ``OMNIGENT_OIDC_COOKIE_SECRET``
under a label of its own, with ``aud`` and ``typ`` claims, so upstream never accepts it (its key is
the secret itself) and one kind cannot stand in for the other. The API reads only the streams
cookie: a request carrying an ``Authorization`` header is refused, and the OmniGent session cookie
is never read here.

Writes also need the streams Host, ``Origin`` equal to ``https://<host>``,
``Sec-Fetch-Site: same-origin``, a JSON body and ``X-AE-Streams: 1``; each write logs the login
in a fixed format. Rate limits key on ``CF-Connecting-IP`` (the tunnel's client address; an
IPv6 client by its /64) for every request on the streams Host, and on the login once the cookie
verifies, reads and writes apart, each kind of key in its own table.

The streams origin is in none of OmniGent's trusted-origin or CORS lists, and this router adds
none.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import hashlib
import hmac
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import date
from importlib import resources
from typing import Any, Literal
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from pydantic import TypeAdapter, ValidationError

from ae_omni_policies import admin_cards, auth, livestreams, shorts_review, videos

_logger = logging.getLogger(__name__)

PREFIX = "/ae-streams"
HOST_ENV = "AE_STREAMS_HOST"
MEMBERS_ENV = "AE_STREAMS_MEMBERS"

SESSION_COOKIE = "__Host-ae_streams"
STATE_COOKIE = "__Host-ae_streams_auth"
SESSION_TTL_S = 12 * 3600
STATE_TTL_S = 600
MEMBER_CACHE_S = 60.0
#: Seconds of clock difference allowed on the id_token's times.
LEEWAY_S = 60
TOKEN_TIMEOUT_S = 10.0
BODY_MAX = 4096

AUDIENCE = "ae-streams"
#: The labels the signing keys are derived under; a new label retires every token of its kind.
SESSION_LABEL = b"ae-streams/session/v1"
STATE_LABEL = b"ae-streams/state/v1"
ID_TOKEN_ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "ES256", "ES384", "ES512"]

#: The page's CSP, Social tab plan section 2.
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; media-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'"
)
BASE_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
NO_STORE = "no-store"

#: (requests, seconds) per key. Reads and writes count apart per login, so reading the schedule
#: never spends the allowance for ticks (review round 1, 2026-12-11).
IP_LIMIT = (120, 60.0)
AUTH_IP_LIMIT = (20, 60.0)
READ_LIMIT = (120, 60.0)
WRITE_LIMIT = (30, 60.0)

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_STATIC = {
    "streams.js": "text/javascript; charset=utf-8",
    "streams.css": "text/css; charset=utf-8",
}


# ── settings ────────────────────────────────────────────────────────────────


def _setting(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def host() -> str:
    """The streams host, lowercased, from :data:`HOST_ENV`; empty when the page is off."""
    return _setting(HOST_ENV).lower()


def origin() -> str:
    return f"https://{host()}"


def redirect_uri() -> str:
    return f"{origin()}{PREFIX}/auth/callback"


def members() -> dict[str, str | None]:
    """:data:`MEMBERS_ENV` as ``{login: oid}``, both lowercased; read on every call.

    Each entry is ``login=oid``, the person's sign-in email and their Entra object id. An entry
    without an oid, or with one that is not a UUID, maps to ``None`` and lets nobody in under that
    login (review round 1, 2026-12-11: a login alone can be renamed onto another account).
    """
    found: dict[str, str | None] = {}
    for part in _setting(MEMBERS_ENV).split(","):
        login_, _, oid = part.partition("=")
        login_, oid = login_.strip().lower(), oid.strip().lower()
        if login_:
            found[login_] = oid if _UUID.fullmatch(oid) else None
    return found


def member_oid(login_: str) -> str | None:
    """The oid listed for *login_*, or ``None`` when it is not listed or has no oid."""
    return members().get(login_)


def oidc_config() -> Any | None:
    """Upstream's validated OIDC config, or ``None`` when the server does not sign in with OIDC."""
    try:
        provider = auth.provider()
    except RuntimeError:
        return None
    config = getattr(provider, "_oidc_config", None)
    if config is None or getattr(config, "provider_type", None) != "oidc":
        return None
    return config


def expected_tenant(issuer: str) -> str | None:
    """The tenant id in an Entra issuer's path (``https://login.microsoftonline.com/<tid>/v2.0``)."""
    for part in urlsplit(issuer).path.split("/"):
        if _UUID.fullmatch(part):
            return part.lower()
    return None


def _key(cookie_secret: bytes, label: bytes) -> bytes:
    return hmac.new(cookie_secret, label, hashlib.sha256).digest()


# ── signed tokens ───────────────────────────────────────────────────────────


def mint(kind: str, claims: dict[str, Any], cookie_secret: bytes, ttl_s: int) -> str:
    label = SESSION_LABEL if kind == "session" else STATE_LABEL
    now = int(time.time())
    payload = {**claims, "typ": kind, "aud": AUDIENCE, "iat": now, "exp": now + ttl_s}
    return jwt.encode(payload, _key(cookie_secret, label), algorithm="HS256")


def verify(kind: str, token: str | None, cookie_secret: bytes) -> dict[str, Any] | None:
    if not token:
        return None
    label = SESSION_LABEL if kind == "session" else STATE_LABEL
    try:
        payload = jwt.decode(
            token,
            _key(cookie_secret, label),
            algorithms=["HS256"],
            audience=AUDIENCE,
            options={"require": ["exp", "iat", "aud", "typ"]},
        )
    except jwt.InvalidTokenError:
        return None
    return payload if payload.get("typ") == kind else None


# ── rate limits ─────────────────────────────────────────────────────────────


class Limiter:
    """Sliding-window counts per key, in memory, one process, at most :attr:`MAX_KEYS` keys.

    Full, it drops the key touched longest ago (its window has most likely run out already),
    one per new key, so a flood of new addresses can never reset the counts of the others
    (review round 1, 2026-12-11; it used to clear the whole table).
    """

    MAX_KEYS = 10_000

    def __init__(self) -> None:
        self._hits: collections.OrderedDict[str, collections.deque[float]] = (
            collections.OrderedDict()
        )
        self._lock = threading.Lock()

    def allow(self, key: str, limit: tuple[int, float]) -> bool:
        count, window = limit
        now = time.monotonic()
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                while len(self._hits) >= self.MAX_KEYS:
                    self._hits.popitem(last=False)
                hits = self._hits[key] = collections.deque()
            else:
                self._hits.move_to_end(key)  # refused tries keep a key fresh too
            while hits and now - hits[0] >= window:
                hits.popleft()
            if len(hits) >= count:
                return False
            hits.append(now)
            return True

    def count(self, key: str) -> int:
        with self._lock:
            return len(self._hits.get(key, ()))

    def __len__(self) -> int:
        return len(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


#: One table per kind of key: anonymous traffic fills only ``ip_limits`` (every request) and
#: ``auth_limits`` (sign-in), so it can never push out a signed-in login's counts.
ip_limits = Limiter()
auth_limits = Limiter()
read_limits = Limiter()
write_limits = Limiter()


def reset_limits() -> None:
    for table in (ip_limits, auth_limits, read_limits, write_limits):
        table.reset()


def client_ip(request: Request) -> str:
    """The client's address for the limits: ``CF-Connecting-IP`` (set by the tunnel), else the
    socket's peer. An IPv6 address counts by its /64, which one client usually holds whole."""
    raw = request.headers.get("cf-connecting-ip", "").strip()
    if not raw:
        raw = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return "unknown"
    if address.version == 6:
        mapped = address.ipv4_mapped
        if mapped is not None:
            return str(mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


# ── responses ───────────────────────────────────────────────────────────────


def _finish(response: Response, *, store: bool = False) -> Response:
    for name, value in BASE_HEADERS.items():
        response.headers[name] = value
    if not store:
        response.headers["Cache-Control"] = NO_STORE
    return response


def _json_error(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> Response:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message}},
        headers=headers,
    )


def _not_found() -> Response:
    return _json_error(404, "not_found", "Not found.")


_PAGE = """<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{title}</title>
<link rel="stylesheet" href="{prefix}/static/streams.css">
</head>
<body class="streams-page">
<main class="streams-plain"><h1>{title}</h1><p>{text}</p>{link}</main>
</body>
</html>
"""

SHELL = f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Livestream schedule</title>
<link rel="stylesheet" href="{PREFIX}/static/streams.css">
<script defer src="{PREFIX}/static/streams.js"></script>
</head>
<body class="streams-page">
<div id="streams-app"></div>
<noscript>The livestream schedule needs JavaScript.</noscript>
</body>
</html>
"""


def plain_page(status: int, title: str, text: str, *, sign_in: bool = False) -> Response:
    """A fixed page with no script; every string is escaped."""
    link = f'<p><a href="{PREFIX}/auth/login">Sign in</a></p>' if sign_in else ""
    body = _PAGE.format(title=html.escape(title), text=html.escape(text), prefix=PREFIX, link=link)
    return Response(body, status_code=status, media_type="text/html; charset=utf-8")


# ── the route class: Host check, IP limit and headers on every answer ───────


class StreamsRoute(APIRoute):
    """Every route of :data:`router`: 404 off the streams Host, a per-IP limit, the headers."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        inner = super().get_route_handler()

        async def handler(request: Request) -> Response:
            if not _on_streams_host(request):
                return _finish(_not_found())
            if not ip_limits.allow(client_ip(request), IP_LIMIT):
                return _finish(_too_many())
            try:
                response = await inner(request)
            except HTTPException as exc:
                response = _json_error(exc.status_code, "refused", str(exc.detail))
            except RequestValidationError:
                response = _json_error(400, "invalid_input", "The request is not valid.")
            except Exception:  # any other error: a plain 500 with this page's headers, logged
                _logger.exception("streams: unhandled error on %r", request.url.path)
                return _finish(plain_page(500, "Something went wrong", FAILED))
            # A post's picture sets its own private caching; everything else is never stored.
            store = request.url.path.startswith(f"{PREFIX}/static/") or (
                response.headers.get("cache-control", "").startswith("private")
            )
            return _finish(response, store=store)

        return handler


FAILED = "The schedule page hit an error. Try again in a minute."


def _on_streams_host(request: Request) -> bool:
    raw = request.headers.get("host", "").strip().lower()
    want = host()
    return bool(want) and raw in (want, f"{want}:443")


def _too_many() -> Response:
    return _json_error(
        429, "rate_limited", "Too many requests; wait a minute.", {"Retry-After": "60"}
    )


router = APIRouter(route_class=StreamsRoute)


# ── page and assets ─────────────────────────────────────────────────────────


@router.get("", include_in_schema=False)
async def bare() -> Response:
    return RedirectResponse(f"{PREFIX}/", status_code=308)


@router.get("/", include_in_schema=False)
async def shell() -> Response:
    """The data-free page shell."""
    return Response(SHELL, media_type="text/html; charset=utf-8")


_asset_cache: dict[str, bytes] = {}


def _asset(name: str) -> bytes | None:
    if name not in _asset_cache:
        try:
            ref = resources.files("ae_omni_extension").joinpath("streams", name)
            _asset_cache[name] = ref.read_bytes()
        except (ModuleNotFoundError, FileNotFoundError, OSError):
            return None
    return _asset_cache[name]


@router.get("/static/streams.js", include_in_schema=False)
async def script() -> Response:
    return _static("streams.js")


@router.get("/static/streams.css", include_in_schema=False)
async def stylesheet() -> Response:
    return _static("streams.css")


def _static(name: str) -> Response:
    body = _asset(name)
    if body is None:
        return _not_found()
    response = Response(body, media_type=_STATIC[name])
    response.headers["Cache-Control"] = "no-cache"
    return response


# ── sign-in ─────────────────────────────────────────────────────────────────


def _cookie_flags() -> dict[str, Any]:
    return {"path": "/", "secure": True, "httponly": True, "samesite": "lax"}


def _unavailable() -> Response:
    return plain_page(
        503,
        "Sign-in is not set up",
        "This server does not sign in with Microsoft, so the schedule page is off.",
    )


@router.get("/auth/login", include_in_schema=False)
async def login(request: Request) -> Response:
    """Start the code flow. Query parameters are ignored: there is no return address."""
    if not auth_limits.allow(client_ip(request), AUTH_IP_LIMIT):
        return _too_many()
    config = oidc_config()
    if config is None:
        return _unavailable()
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    params = {
        "response_type": "code",
        "client_id": config.client_id,
        "redirect_uri": redirect_uri(),
        "scope": config.scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "response_mode": "query",
    }
    response = RedirectResponse(f"{config.authorization_endpoint}?{urlencode(params)}", 302)
    cookie = mint(
        "state",
        {"state": state, "nonce": nonce, "cv": verifier},
        config.cookie_secret,
        STATE_TTL_S,
    )
    response.set_cookie(STATE_COOKIE, cookie, max_age=STATE_TTL_S, **_cookie_flags())
    return response


@dataclass(frozen=True)
class Refusal(Exception):
    """A sign-in that is refused: *reason* is a fixed label for the log."""

    status: int
    reason: str
    text: str


async def exchange_code(config: Any, code: str, verifier: str) -> dict[str, Any]:
    """POST the code to the token endpoint; the token answer as a dict."""
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(),
        "client_id": config.client_id,
        "code_verifier": verifier,
    }
    if config.client_secret:
        data["client_secret"] = config.client_secret
    try:
        async with httpx.AsyncClient(timeout=TOKEN_TIMEOUT_S) as client:
            answer = await client.post(config.token_endpoint, data=data)
    except httpx.HTTPError:
        raise Refusal(
            502, "token endpoint unreachable", "Microsoft could not be reached; try again."
        ) from None
    if answer.status_code != 200:
        raise Refusal(
            400,
            f"token exchange answered {answer.status_code}",
            "The sign-in could not be finished; try again.",
        )
    try:
        body = answer.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise Refusal(
            400, "token answer not an object", "The sign-in could not be finished; try again."
        )
    return body


#: Seconds PyJWT keeps a fetched key set; a kid not in it fetches the set again at once.
JWKS_LIFESPAN_S = 300.0
JWKS_TIMEOUT_S = 10.0
_jwks_clients: dict[str, jwt.PyJWKClient] = {}


def signing_key(config: Any, id_token: str) -> Any:
    """The JWKS key that signed *id_token*. Blocking (urllib): call it off the event loop.

    Only PyJWT's key set cache is used, which expires after :data:`JWKS_LIFESPAN_S`; its per-key
    cache never expires, so a key Entra has removed would stay trusted (review round 1,
    2026-12-11).
    """
    uri = config.jwks_uri
    client = _jwks_clients.get(uri)
    if client is None:
        client = _jwks_clients[uri] = jwt.PyJWKClient(
            uri, cache_keys=False, lifespan=JWKS_LIFESPAN_S, timeout=JWKS_TIMEOUT_S
        )
    return client.get_signing_key_from_jwt(id_token).key


def check_id_token(config: Any, id_token: Any, nonce: str) -> dict[str, Any]:
    """Signature, issuer, audience, expiry, nonce and tenant; the claims, or a Refusal.

    Blocking (it may fetch the key set): :func:`_sign_in` runs it with ``asyncio.to_thread``.
    """
    refused = "The sign-in could not be checked."
    if not isinstance(id_token, str) or not id_token:
        raise Refusal(400, "no id_token", refused)
    tenant = expected_tenant(config.issuer)
    if tenant is None:
        raise Refusal(503, "issuer names no tenant", "Sign-in is not set up for this page.")
    try:
        key = signing_key(config, id_token)
        claims = jwt.decode(
            id_token,
            key,
            algorithms=ID_TOKEN_ALGORITHMS,
            audience=config.client_id,
            issuer=config.issuer,
            leeway=LEEWAY_S,
            options={"require": ["exp", "iat", "iss", "aud", "nonce"]},
        )
    except jwt.ExpiredSignatureError:
        raise Refusal(403, "id_token expired", refused) from None
    except jwt.InvalidAudienceError:
        raise Refusal(403, "id_token audience", refused) from None
    except jwt.InvalidIssuerError:
        raise Refusal(403, "id_token issuer", refused) from None
    except (jwt.PyJWKClientError, jwt.InvalidTokenError):
        raise Refusal(403, "id_token invalid", refused) from None
    got_nonce = claims.get("nonce")
    if not _same(got_nonce, nonce):
        raise Refusal(403, "nonce mismatch", refused)
    tid = claims.get("tid")
    if not isinstance(tid, str) or tid.lower() != tenant:
        raise Refusal(403, "tenant mismatch", refused)
    return claims


def login_from(config: Any, claims: dict[str, Any]) -> str:
    """The lowercased login, read the way upstream reads it (``_resolve_oidc_email``)."""
    refused = "Your account did not give an email address."
    value = claims.get(config.email_claim)
    if not isinstance(value, str) or not value.strip():
        raise Refusal(403, "no login claim", refused)
    if config.email_claim != "email":
        if not config.skip_email_verification:
            raise Refusal(403, "login claim unverified", refused)
    elif not (config.skip_email_verification or _verified(claims.get("email_verified"))):
        raise Refusal(403, "email unverified", refused)
    return value.strip().lower()


def _verified(value: object) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def domain_allowed(config: Any, login_: str) -> bool:
    """The login's domain is in ``OMNIGENT_OIDC_ALLOWED_DOMAINS``; none set refuses everyone."""
    domains = config.allowed_domains
    if not domains or "@" not in login_:
        return False
    return login_.rsplit("@", 1)[1] in domains


def user_known(login_: str) -> bool:
    """Upstream's permission store has a row for *login_* (``user_exists``; never creates one)."""
    from ae_omni_policies import router as ae_router

    store = ae_router._permission_store()
    if store is None:
        return False
    try:
        return bool(store.user_exists(login_))
    except Exception:  # noqa: BLE001 (a store failure refuses the person, never signs them in)
        _logger.warning("streams: the permission store could not be asked")
        return False


_known: dict[str, float] = {}
_known_lock = threading.Lock()


def _same(a: object, b: object) -> bool:
    """Two strings equal, compared in constant time as UTF-8 (any text, never a TypeError)."""
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


async def is_member(config: Any, login_: str, oid: object, tid: object) -> bool:
    """Domain, the listed oid, the tenant and the permission store; only the store's yes is cached.

    *oid* and *tid* must equal the oid :data:`MEMBERS_ENV` lists for *login_* and the issuer's
    tenant. The list is read on every call, so a removal or a changed oid refuses at once.
    """
    if not domain_allowed(config, login_):
        return False
    listed = member_oid(login_)
    if listed is None or not isinstance(oid, str) or not _same(oid.lower(), listed):
        return False
    tenant = expected_tenant(config.issuer)
    if tenant is None or not isinstance(tid, str) or not _same(tid.lower(), tenant):
        return False
    now = time.monotonic()
    with _known_lock:
        until = _known.get(login_)
        if until is not None and until > now:
            return True
    if not await asyncio.to_thread(user_known, login_):
        return False
    with _known_lock:
        if len(_known) > 1000:
            _known.clear()
        _known[login_] = now + MEMBER_CACHE_S
    return True


def reset_caches() -> None:
    """Forget the member answers, the JWKS clients, the assets and the limits (tests)."""
    with _known_lock:
        _known.clear()
    _jwks_clients.clear()
    _asset_cache.clear()
    reset_limits()


@router.get("/auth/callback", include_in_schema=False)
async def callback(request: Request) -> Response:
    if not auth_limits.allow(client_ip(request), AUTH_IP_LIMIT):
        return _too_many()
    config = oidc_config()
    if config is None:
        return _unavailable()
    try:
        login_, claims = await _sign_in(request, config)
    except Refusal as refusal:
        # The reason is always this module's own fixed text (at most an HTTP status number);
        # anything the identity provider supplies is logged with %r, never raw.
        _logger.warning("streams: sign-in refused (%s)", refusal.reason)
        response = plain_page(
            refusal.status, "Not signed in", refusal.text, sign_in=refusal.status < 500
        )
        response.delete_cookie(STATE_COOKIE, **_cookie_flags())
        return response
    session = mint(
        "session",
        {"sub": login_, "oid": claims["oid"].lower(), "tid": str(claims["tid"]).lower()},
        config.cookie_secret,
        SESSION_TTL_S,
    )
    _logger.info("streams: %r signed in", login_)
    response = RedirectResponse(f"{PREFIX}/", status_code=303)
    response.delete_cookie(STATE_COOKIE, **_cookie_flags())
    response.set_cookie(SESSION_COOKIE, session, max_age=SESSION_TTL_S, **_cookie_flags())
    return response


async def _sign_in(request: Request, config: Any) -> tuple[str, dict[str, Any]]:
    params = request.query_params
    code, state = params.get("code"), params.get("state")
    if not code or not state:
        raise Refusal(400, "no code or state", "The sign-in was cancelled or did not finish.")
    held = verify("state", request.cookies.get(STATE_COOKIE), config.cookie_secret)
    if held is None:
        raise Refusal(
            400,
            "state cookie missing or invalid",
            "The sign-in took too long or was started elsewhere.",
        )
    if not _same(str(held.get("state", "")), state):
        raise Refusal(400, "state mismatch", "The sign-in was started elsewhere.")
    tokens = await exchange_code(config, code, str(held.get("cv", "")))
    claims = await asyncio.to_thread(
        check_id_token, config, tokens.get("id_token"), str(held.get("nonce", ""))
    )
    oid = claims.get("oid")
    if not isinstance(oid, str) or not oid:
        raise Refusal(403, "no oid", "The sign-in could not be checked.")
    login_ = login_from(config, claims)
    if not domain_allowed(config, login_):
        raise Refusal(403, "domain not allowed", "This account's domain may not use this page.")
    listed = member_oid(login_)
    if listed is None:
        _logger.warning("streams: %r is not a member", login_)
        raise Refusal(403, "not a member", NOT_LISTED)
    if not _same(oid.lower(), listed):
        _logger.warning("streams: %r signed in with an oid the list does not name", login_)
        raise Refusal(403, "oid mismatch", NOT_LISTED)
    if not await is_member(config, login_, oid, claims.get("tid")):
        _logger.warning("streams: %r is not a member", login_)
        raise Refusal(403, "not a member", NOT_LISTED)
    return login_, claims


NOT_LISTED = "This account is not on the list for the schedule page."


@router.get("/auth/logout", include_in_schema=False)
async def logout() -> Response:
    """Clears this browser's cookie; nothing is kept on the server, so a copy of the cookie made
    before still works until its 12 h expiry. Taking the login off :data:`MEMBERS_ENV` ends every
    copy at once (the list is read on each request)."""
    response = plain_page(
        200, "Signed out", "You are signed out of the livestream schedule.", sign_in=True
    )
    response.delete_cookie(SESSION_COOKIE, **_cookie_flags())
    return response


# ── the API ─────────────────────────────────────────────────────────────────


async def _member(request: Request, config: Any) -> str | None:
    """The login of a verified streams cookie whose holder is still a member, else ``None``."""
    if "authorization" in request.headers:
        return None  # no OmniGent credential is read here, and none rides along
    payload = verify("session", request.cookies.get(SESSION_COOKIE), config.cookie_secret)
    if payload is None:
        return None
    login_ = payload.get("sub")
    if not isinstance(login_, str) or not login_:
        return None
    member = await is_member(config, login_, payload.get("oid"), payload.get("tid"))
    return login_ if member else None


def _unauthorized() -> Response:
    return _json_error(401, "sign_in", "Sign in to see the schedule.")


async def _caller(request: Request, *, write: bool) -> tuple[str | None, Response | None]:
    config = oidc_config()
    if config is None:
        return None, _json_error(503, "not_set_up", "Sign-in is not set up for this page.")
    login_ = await _member(request, config)
    if login_ is None:
        return None, _unauthorized()
    table, limit = (write_limits, WRITE_LIMIT) if write else (read_limits, READ_LIMIT)
    if not table.allow(login_, limit):
        return None, _too_many()
    return login_, None


def _error_from(exc: livestreams.LivestreamsError) -> Response:
    return _json_error(exc.status, "livestreams", str(exc))


@router.get("/api/schedule", include_in_schema=False)
async def schedule(request: Request) -> Response:
    login_, refused = await _caller(request, write=False)
    if refused is not None:
        return refused
    if not livestreams.enabled():
        return JSONResponse({**admin_cards.off_answer(livestreams.CARD_ID), "viewer": login_})
    answer = await livestreams.overview()
    answer.pop("site_url", None)  # the Admin Center's Copy link; nothing to copy here
    return JSONResponse({**answer, "viewer": login_})


@router.get("/api/slot/{key}", include_in_schema=False)
async def slot(request: Request, key: str) -> Response:
    _login, refused = await _caller(request, write=False)
    if refused is not None:
        return refused
    if not livestreams.enabled():
        return JSONResponse(admin_cards.off_answer(livestreams.CARD_ID))
    try:
        return JSONResponse(await livestreams.detail(key))
    except livestreams.LivestreamsError as exc:
        return _error_from(exc)


def write_refusal(request: Request) -> Response | None:
    """The CSRF checks on a write; each one alone refuses."""
    if request.headers.get("origin") != origin():
        return _json_error(403, "origin", "Writes come from the schedule page only.")
    if request.headers.get("sec-fetch-site") != "same-origin":
        return _json_error(403, "fetch_site", "Writes come from the schedule page only.")
    if request.headers.get("x-ae-streams") != "1":
        return _json_error(403, "header", "Writes come from the schedule page only.")
    kind = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if kind != "application/json":
        return _json_error(415, "content_type", "Send the tick as JSON.")
    return None


async def read_capped(request: Request, cap: int = BODY_MAX) -> bytes | None:
    """The body, or ``None`` past *cap* bytes: a declared ``Content-Length`` over the cap is
    refused before any byte is read, and reading stops at the first chunk past the cap (review
    round 1, 2026-12-11). An unreadable ``Content-Length`` counts as over the cap."""
    declared = request.headers.get("content-length")
    if declared is not None:
        declared = declared.strip()
        if not declared.isascii() or not declared.isdigit() or int(declared) > cap:
            return None
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > cap:
            return None
    return bytes(raw)


@router.post("/api/slot", include_in_schema=False)
async def tick(request: Request) -> Response:
    if (refused := write_refusal(request)) is not None:
        return refused
    login_, refused = await _caller(request, write=True)
    if refused is not None:
        return refused
    raw = await read_capped(request)
    if raw is None:
        return _json_error(413, "too_large", "The request is too large.")
    try:
        body = json.loads(raw)
    except ValueError:
        return _json_error(400, "invalid_input", "The body is not JSON.")
    if not isinstance(body, dict) or set(body) != {"key", "field", "value"}:
        return _json_error(400, "invalid_input", "Send {key, field, value}.")
    key, field, value = body["key"], body["field"], body["value"]
    if not isinstance(key, str) or not livestreams.SLOT_KEY.fullmatch(key):
        return _json_error(404, "livestreams", "No such livestream slot; reload the schedule.")
    if not isinstance(field, str) or field not in livestreams.FIELDS:
        return _json_error(
            400, "livestreams", f"Unknown field; use one of {', '.join(livestreams.FIELDS)}."
        )
    if not livestreams.enabled():
        return JSONResponse(admin_cards.off_answer(livestreams.CARD_ID))
    _logger.info("streams: write by %r: %s on %s", login_, field, key)
    try:
        return JSONResponse(await livestreams.set_field(key, field, value, login_ or ""))
    except livestreams.LivestreamsError as exc:
        return _error_from(exc)


# ── Shorts review (2026-12-19; shorts_review.py): AE-channel streams only ──────────────────

SHORTS_BODY_MAX = 24_000
RANGE_HEADER_MAX = 40
_BY_UNSAFE = re.compile(r"[^a-z0-9._@+-]")
_VIDEO = re.compile(shorts_review.VIDEO_ID)


def shorts_by(login_: str | None) -> str:
    """The member's login as the history's ``by``: short, and only characters that are safe in a
    log line, a JSON page and a file name."""
    return _BY_UNSAFE.sub("_", (login_ or "member").lower())[:64] or "member"


_CID = re.compile(shorts_review.CLIP_ID)
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _shorts_error(exc: shorts_review.ShortsError) -> Response:
    body: dict[str, Any] = {"error": {"code": "shorts_review", "message": exc.message}}
    if exc.state is not None:
        body["state"] = exc.state
    return JSONResponse(status_code=exc.status, content=body)


def _shorts_off() -> Response | None:
    return None if shorts_review.enabled() else _not_found()


async def _shorts_call(call: Callable[[], Any]) -> Response:
    try:
        return JSONResponse(await asyncio.to_thread(call))
    except shorts_review.ShortsError as exc:
        return _shorts_error(exc)
    except OSError:
        _logger.exception("streams: shorts review state not saved")
        return _json_error(500, "shorts_review", "The review could not be saved. Try again.")


@router.get("/api/shorts", include_in_schema=False)
async def shorts_list(request: Request) -> Response:
    _login, refused = await _caller(request, write=False)
    if refused is not None:
        return refused
    if (off := _shorts_off()) is not None:
        return off
    return await _shorts_call(lambda: shorts_review.list_streams(channel="ae"))


@router.get("/api/shorts/{video}", include_in_schema=False)
async def shorts_detail(request: Request, video: str) -> Response:
    _login, refused = await _caller(request, write=False)
    if refused is not None:
        return refused
    if (off := _shorts_off()) is not None:
        return off
    return await _shorts_call(lambda: shorts_review.detail(video, channel="ae"))


def _byte_range(header: str | None, size: int) -> tuple[int, int] | None | Literal[False]:
    """``(first, last)`` for one satisfiable ``bytes=a-b`` range, ``None`` for no header, and
    ``False`` for one that cannot be met (416). Several ranges are served as the whole file."""
    if header is None or "," in header:
        return None
    if len(header) > RANGE_HEADER_MAX:
        return False  # no real player sends this; refuse before int() sees a huge digit string
    match = _RANGE.match(header.strip())
    if match is None:
        return None
    start_s, end_s = match.groups()
    if not start_s and not end_s:
        return False
    if not start_s:  # the last N bytes
        count = int(end_s)
        if count == 0:
            return False
        return max(0, size - count), size - 1
    start = int(start_s)
    end = min(int(end_s), size - 1) if end_s else size - 1
    if start >= size or end < start:
        return False
    return start, end


@router.get("/api/shorts/{video}/{cid}/{name}", include_in_schema=False)
async def shorts_media(request: Request, video: str, cid: str, name: str) -> Response:
    """A clip's preview or stills for the page's own player, answered with ``Range``."""
    _login, refused = await _caller(request, write=False)
    if refused is not None:
        return refused
    if (off := _shorts_off()) is not None:
        return off
    kind = {"preview.mp4": "preview", "stills.png": "stills"}.get(name)
    if kind is None or not _CID.match(cid):
        return _not_found()
    try:
        handle, meta = await asyncio.to_thread(
            shorts_review.store().open_media, video, cid, kind, "ae"
        )
    except shorts_review.ShortsError as exc:
        return _shorts_error(exc)
    size, sha, kind_type = meta["size"], meta["sha256"], shorts_review.MEDIA_TYPES[kind]
    try:
        wanted = _byte_range(request.headers.get("range"), size)
        if wanted is False:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        first, last = wanted if wanted is not None else (0, size - 1)
        data = await asyncio.to_thread(shorts_review.read_media_range, handle, size, first, last)
    finally:
        handle.close()
    headers = {"Accept-Ranges": "bytes", "ETag": f'"{sha[:32]}"', "Content-Length": str(len(data))}
    if wanted is None:
        return Response(data, media_type=kind_type, headers=headers)
    headers["Content-Range"] = f"bytes {first}-{last}/{size}"
    return Response(data, status_code=206, media_type=kind_type, headers=headers)


async def _shorts_write(
    request: Request, video: str
) -> tuple[dict[str, Any] | None, str, Response | None]:
    """The checked JSON body of a Shorts write, and the login; or the response that refuses."""
    if (refused := write_refusal(request)) is not None:
        return None, "", refused
    login_, refused = await _caller(request, write=True)
    if refused is not None:
        return None, "", refused
    if (off := _shorts_off()) is not None:
        return None, "", off
    raw = await read_capped(request, SHORTS_BODY_MAX)
    if raw is None:
        return None, "", _json_error(413, "too_large", "The request is too large.")
    try:
        body = json.loads(raw)
    except ValueError:
        return None, "", _json_error(400, "invalid_input", "The body is not JSON.")
    rev = body.get("rev") if isinstance(body, dict) else None
    if isinstance(rev, bool) or not isinstance(rev, int):
        return None, "", _json_error(400, "invalid_input", "Send an object with the rev.")
    if not _VIDEO.match(video):
        return None, "", _not_found()
    _logger.info("streams: shorts write by %r on %r", login_, video)
    return body, shorts_by(login_), None


def _no_extra(body: dict[str, Any], allowed: set[str]) -> Response | None:
    if set(body) - allowed:
        return _json_error(
            400, "invalid_input", "The request has a field this page does not send."
        )
    return None


@router.post("/api/shorts/{video}/decide", include_in_schema=False)
async def shorts_decide(request: Request, video: str) -> Response:
    body, by, refused = await _shorts_write(request, video)
    if refused is not None or body is None:
        return refused or _not_found()
    choice = body.get("set")
    if (bad := _no_extra(body, {"rev", "set"})) is not None or not isinstance(choice, dict):
        return bad or _json_error(400, "invalid_input", "Send {rev, set}.")
    return await _shorts_call(
        lambda: shorts_review.decide(video, body["rev"], choice, by, channel="ae")
    )


@router.post("/api/shorts/{video}/publish", include_in_schema=False)
async def shorts_publish(request: Request, video: str) -> Response:
    body, by, refused = await _shorts_write(request, video)
    if refused is not None or body is None:
        return refused or _not_found()
    if (bad := _no_extra(body, {"rev", "date", "retry"})) is not None:
        return bad
    try:
        when = date.fromisoformat(body["date"]) if body.get("date") is not None else None
    except (TypeError, ValueError):
        return _json_error(400, "invalid_input", "The date is YYYY-MM-DD or null.")
    retry = body.get("retry", [])
    if (
        not isinstance(retry, list)
        or len(retry) > shorts_review.MAX_CLIPS
        or not all(isinstance(c, str) and _CID.match(c) for c in retry)
    ):
        return _json_error(400, "invalid_input", "retry is a list of clip ids.")
    return await _shorts_call(
        lambda: shorts_review.publish(video, body["rev"], when, retry, by, channel="ae")
    )


@router.post("/api/shorts/{video}/fix", include_in_schema=False)
async def shorts_fix(request: Request, video: str) -> Response:
    body, by, refused = await _shorts_write(request, video)
    if refused is not None or body is None:
        return refused or _not_found()
    if (bad := _no_extra(body, {"rev", "fix"})) is not None:
        return bad
    try:
        spec = TypeAdapter(shorts_review.FixSpec).validate_python(body.get("fix"))
    except ValidationError:
        return _json_error(400, "invalid_input", "The fix is not a row, swap or banner fix.")
    return await _shorts_call(
        lambda: shorts_review.fix(video, body["rev"], spec, by, channel="ae")
    )


# ── Blog post approval (2026-12-31; videos.py): AE posts only ───────────────────────────────

_SLUG = re.compile(videos.SLUG)
PICTURE_CACHE = "private, max-age=86400"


def _videos_off() -> Response | None:
    return None if videos.enabled() else _not_found()


def _videos_error(exc: videos.VideosError) -> Response:
    body: dict[str, Any] = {"error": {"code": "videos", "message": exc.message}}
    if exc.state is not None:
        body["state"] = exc.state
    return JSONResponse(status_code=exc.status, content=body)


async def _videos_call(call: Callable[[], Any]) -> Response:
    try:
        return JSONResponse(await asyncio.to_thread(call))
    except videos.VideosError as exc:
        return _videos_error(exc)
    except OSError:
        _logger.exception("streams: videos state not saved")
        return _json_error(500, "videos", "The answer could not be saved. Try again.")


async def _videos_read(request: Request) -> Response | None:
    _login, refused = await _caller(request, write=False)
    return refused if refused is not None else _videos_off()


@router.get("/api/blog", include_in_schema=False)
async def blog_list(request: Request) -> Response:
    if (refused := await _videos_read(request)) is not None:
        return refused
    return await _videos_call(videos.member_list)


@router.get("/api/blog/{slug}", include_in_schema=False)
async def blog_detail(request: Request, slug: str) -> Response:
    if (refused := await _videos_read(request)) is not None:
        return refused
    if not _SLUG.match(slug):
        return _not_found()
    return await _videos_call(lambda: videos.member_detail(slug))


@router.get("/api/blog/{slug}/{name}", include_in_schema=False)
async def blog_picture(request: Request, slug: str, name: str) -> Response:
    if (refused := await _videos_read(request)) is not None:
        return refused
    kind, _, ext = name.partition(".")
    if ext != "webp" or kind not in videos.KINDS or not _SLUG.match(slug):
        return _not_found()

    def load() -> tuple[bytes, str]:
        videos.member_detail(slug)  # only a post the list shows
        return videos.picture(slug, kind)

    try:
        data, sha = await asyncio.to_thread(load)
    except videos.VideosError as exc:
        return _videos_error(exc)
    if request.query_params.get("v") not in (None, sha):
        return _not_found()  # never cache other bytes under the asked-for sha256
    return Response(data, media_type="image/webp", headers={"Cache-Control": PICTURE_CACHE})


@router.post("/api/blog/{slug}/answer", include_in_schema=False)
async def blog_answer(request: Request, slug: str) -> Response:
    if (refused := write_refusal(request)) is not None:
        return refused
    login_, refused = await _caller(request, write=True)
    if refused is not None:
        return refused
    if (off := _videos_off()) is not None:
        return off
    raw = await read_capped(request)
    if raw is None:
        return _json_error(413, "too_large", "The request is too large.")
    try:
        body = videos.AnswerIn.model_validate_json(raw)
    except ValidationError:
        return _json_error(400, "invalid_input", "Send {rev, answer, credits, ai_voice, when}.")
    if not _SLUG.match(slug):
        return _not_found()
    by = shorts_by(login_)

    def save() -> dict[str, Any]:
        videos.member_detail(slug)
        return {"video": videos.answer(slug, body, by, "Steve", channel="ae")}

    return await _videos_call(save)


@router.api_route(
    "/{rest:path}",
    methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
async def nothing(rest: str) -> Response:  # noqa: ARG001 (the path is never used)
    """Every other path under the prefix, traversal spellings included."""
    return _not_found()
