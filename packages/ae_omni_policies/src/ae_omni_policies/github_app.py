"""A GitHub App's installation tokens for the Git card's company reads (2026-12-18).

Why: ``AE_GITHUB_TOKEN`` is an OAuth token of one user, and every token of that user (the box's
``gh`` CLI in each chat, CI's PAT) shares one 5,000-point GraphQL budget per hour. A GitHub App
installation token has its own budget, so the Git card's reads move to it, and since 2026-12-23
the server's pull request reads too (:mod:`ae_omni_policies.github_reader`). Merges, issue
actions and replies stay with ``AE_GITHUB_TOKEN`` because they act as a person, not a bot.

The App ID and private key come from ``AE_GITHUB_APP_ID`` / ``AE_GITHUB_APP_PRIVATE_KEY`` (the
environment wins) or from the two records saved in the Cards panel
(:func:`card_secrets.app_id_record`, :func:`card_secrets.app_key_record`).

The flow: sign a short JWT with the key (RS256), look up the App's installation on an account
(``GET /users/{owner}/installation``, which also answers for organisations), then mint an
installation token (``POST /app/installations/{id}/access_tokens``). Each step is cached. A key,
JWT or token is never logged, raised or returned except the installation token that
:func:`token_for_owner` hands to the server's own GitHub reads.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import httpx

from ae_omni_policies import card_secrets, github

_logger = logging.getLogger(__name__)

APP_ID_ENV = "AE_GITHUB_APP_ID"
APP_KEY_ENV = "AE_GITHUB_APP_PRIVATE_KEY"

#: A test sets this to a ``httpx.MockTransport``.
TRANSPORT: httpx.AsyncBaseTransport | None = None

TIMEOUT = 15.0
#: How long "not installed" is remembered, so a new install is picked up within this time.
NOT_INSTALLED_TTL = 15 * 60
#: How long an installation id is remembered.
INSTALL_TTL = 60 * 60
#: An installation token is replaced this long before GitHub expires it.
REFRESH_BEFORE = 10 * 60
#: JWT lifetime: GitHub allows 10 minutes at most; ``iat`` is set back a minute for clock skew.
JWT_BACK = 60
JWT_LIFE = 540

#: A failed installation lookup (outage, rejected key) is remembered this long per owner, so a
#: bad key or a GitHub outage does not make every Cards read wait for a new probe.
FAILURE_TTL = 2 * 60
#: An owner that had an installation keeps it this long when GitHub answers 5xx afterwards.
GRACE = 6 * 60 * 60

REASON_NOT_CONFIGURED = "the GitHub App is not set up"
REASON_REJECTED = "GitHub rejected the App key"
REASON_DOWN = "GitHub did not answer"

_APP_ID = re.compile(r"^[0-9]{1,12}$")
_PEM_LABELS = ("PRIVATE KEY", "RSA PRIVATE KEY")

# Every cache below is keyed by the App's generation (:func:`generation`: a hash of the App ID
# and the key), so a read still in flight for a replaced App can only write entries nobody
# reads any more, never a token of the old App under the new App's key.
# Cache entries: (value, expires at epoch seconds).
_installs: dict[tuple[str, str, str], tuple[int | None, float]] = {}
_tokens: dict[tuple[str, str, int], tuple[str, float]] = {}
_locks: dict[tuple[int, str, str, str], asyncio.Lock] = {}
_slug: dict[tuple[str, str], str] = {}
#: The App's display name per generation and API base, from ``GET /app``.
_name: dict[tuple[str, str], str] = {}
#: When ``GET /app`` last failed, so a probe does not ask again before this.
_info_retry: dict[tuple[str, str], float] = {}
#: ``GET /app`` calls in flight, so concurrent callers share one.
_info_flight: dict[tuple[str, str], asyncio.Task[tuple[str, str] | None]] = {}
#: Failed installation lookups: (plain reason, remembered until).
_failures: dict[tuple[str, str, str], tuple[str, float]] = {}
#: Failed token requests, remembered alike (2026-12-23): the server's own reads ask for a token at
#: every call, and each would wait out a GitHub outage in turn.
_mint_failures: dict[tuple[str, str, str], tuple[str, float]] = {}
#: The most failed token requests kept; the oldest go first.
MAX_MINT_FAILURES = 256
#: The last installation id seen per owner, with when: kept through a GitHub outage.
_last_good: dict[tuple[str, str, str], tuple[int, float]] = {}
#: What the Git card's last load really read each account with: (source, reason).
_used: dict[tuple[str, str, str], tuple[str, str]] = {}
#: Parsed keys by hash of the raw text, so a PEM is not parsed on every call.
_pem_memo: dict[str, str] = {}
#: Background setup probes, held so the loop does not drop them mid-flight.
_tasks: set[asyncio.Task[None]] = set()


def _clock() -> float:
    return time.time()


def clear_caches() -> None:
    """Forget every cached installation and token (a new key, or the App was removed)."""
    for cache in (
        _installs,
        _tokens,
        _locks,
        _slug,
        _name,
        _info_retry,
        _failures,
        _mint_failures,
        _last_good,
        _used,
        _pem_memo,
    ):
        cache.clear()
    # In-flight ``GET /app`` calls belong to the old generation; their keys no longer match.
    _info_flight.clear()


def generation(cfg: tuple[str, str] | None) -> str:
    """A short fingerprint of the App ID and key; ``""`` when there is no App.

    It names the App for the caches. It is one-way and never shown or logged.
    """
    if cfg is None:
        return ""
    return hashlib.sha256(f"{cfg[0]}\0{cfg[1]}".encode()).hexdigest()[:16]


def valid_app_id(value: str) -> bool:
    return bool(_APP_ID.fullmatch(value.strip()))


def _find_pem(text: str) -> tuple[str, str] | None:
    """``(label, body)`` of the first key block in *text*, in linear time.

    That is the earliest BEGIN line that has an END line of its own label after it, with the
    body running to the first such END. A label's later BEGIN can have an END only if its
    first one does, so one search per label is enough.
    """
    found: list[tuple[int, str, str]] = []
    for label in _PEM_LABELS:
        begin = f"-----BEGIN {label}-----"
        start = text.find(begin)
        if start < 0:
            continue
        end = text.find(f"-----END {label}-----", start + len(begin))
        if end >= 0:
            found.append((start, label, text[start + len(begin) : end]))
    if not found:
        return None
    _, label, body = min(found)
    return label, body


def normalize_pem(raw: str) -> str:
    """The RSA private key in *raw* as a clean PEM.

    Accepts the key with its newlines turned into spaces (a single-line input sends it so).

    :raises ValueError: With a plain message when it is not an RSA private key.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    match = _find_pem(raw or "")
    if not match:
        raise ValueError("That is not a PEM private key (it starts with -----BEGIN).")
    label, body = match[0], re.sub(r"\s+", "", match[1])
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    pem = f"-----BEGIN {label}-----\n" + "\n".join(lines) + f"\n-----END {label}-----\n"
    try:
        key = serialization.load_pem_private_key(pem.encode("ascii"), password=None)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ValueError("That private key could not be read; paste the whole .pem file.") from exc
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("The private key must be an RSA key, as GitHub gives for an App.")
    return pem


def _env_pair(env: Mapping[str, str]) -> tuple[str, str] | None:
    app_id = (env.get(APP_ID_ENV) or "").strip()
    pem = (env.get(APP_KEY_ENV) or "").strip()
    return (app_id, pem) if app_id and pem else None


def config(environ: Mapping[str, str] | None = None) -> tuple[str, str] | None:
    """``(app id, PEM)`` or ``None``.

    The pair comes from the environment when both variables are set, else from the two saved
    records; never one half from each (a replaced key must not pair with an old ID). The parsed
    key is remembered by its raw text, so it is not parsed on every call.
    """
    env = os.environ if environ is None else environ
    pair = _env_pair(env)
    if pair is None and env is os.environ:
        try:
            app_id = card_secrets.get_token(card_secrets.app_id_record()) or ""
            pem = card_secrets.get_token(card_secrets.app_key_record()) or ""
        except card_secrets.CardSecretsError:
            return None
        pair = (app_id.strip(), pem.strip()) if app_id.strip() and pem.strip() else None
    if pair is None:
        return None
    app_id, raw = pair
    memo_key = hashlib.sha256(raw.encode()).hexdigest()
    pem = _pem_memo.get(memo_key)
    if pem is None:
        try:
            pem = normalize_pem(raw)
        except ValueError:
            return None
        _pem_memo[memo_key] = pem
    return app_id, pem


def make_jwt(app_id: str, pem: str) -> str:
    """A signed App JWT: RS256, ``iss`` the App ID, valid about 9 minutes."""
    import jwt

    now = int(_clock())
    claims = {"iat": now - JWT_BACK, "exp": now + JWT_LIFE, "iss": str(app_id)}
    return jwt.encode(claims, pem, algorithm="RS256")


def _api(api_url: str | None) -> str:
    return (api_url or github.API_URL).rstrip("/")


async def _call(
    method: str,
    url: str,
    jwt_token: str,
    transport: httpx.AsyncBaseTransport | None,
) -> httpx.Response | None:
    headers = {
        "Authorization": f"Bearer {jwt_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        async with httpx.AsyncClient(transport=transport or TRANSPORT, timeout=TIMEOUT) as client:
            return await client.request(method, url, headers=headers)
    except httpx.HTTPError:
        return None


def _lock(gen: str, api: str, owner: str) -> asyncio.Lock:
    # Keyed by the App too (2026-12-18): a read for a replaced App that is still waiting on
    # GitHub must not hold up the new App's reads, which share no cache with it.
    key = (id(asyncio.get_running_loop()), gen, api, owner)
    lock = _locks.get(key)
    if lock is None:
        lock = _locks[key] = asyncio.Lock()
    return lock


def _expiry(value: Any) -> float:
    """Epoch seconds of GitHub's ``expires_at``; an unreadable value counts as one hour."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return _clock() + 3600


async def _installation(
    gen: str, api: str, owner: str, jwt_token: str, transport: httpx.AsyncBaseTransport | None
) -> tuple[int | None, str]:
    """``(id, "")``; ``(None, "")`` when not installed; ``(None, reason)`` on failure."""
    now = _clock()
    key = (gen, api, owner)
    cached = _installs.get(key)
    if cached and cached[1] > now:
        return cached[0], ""
    failed = _failures.get(key)
    if failed and failed[1] > now:
        return None, failed[0]
    resp = await _call("GET", f"{api}/users/{owner}/installation", jwt_token, transport)
    if resp is None or resp.status_code >= 500:
        return _outage(key, now)
    if resp.status_code in (401, 403):
        _failures[key] = (REASON_REJECTED, now + FAILURE_TTL)
        return None, REASON_REJECTED
    if resp.status_code == 404:
        _installs[key] = (None, now + NOT_INSTALLED_TTL)
        _last_good.pop(key, None)
        return None, ""
    if resp.status_code != 200:
        return _outage(key, now)
    try:
        found = int(resp.json()["id"])
    except (ValueError, KeyError, TypeError):
        return _outage(key, now)
    _installs[key] = (found, now + INSTALL_TTL)
    _last_good[key] = (found, now)
    _failures.pop(key, None)
    return found, ""


def _outage(key: tuple[str, str, str], now: float) -> tuple[int | None, str]:
    """GitHub did not answer: an owner seen installed lately keeps its installation for a
    while (:data:`GRACE`), else the failure is remembered for :data:`FAILURE_TTL`."""
    good = _last_good.get(key)
    if good and good[1] + GRACE > now:
        _installs[key] = (good[0], now + FAILURE_TTL)
        return good[0], ""
    _failures[key] = (REASON_DOWN, now + FAILURE_TTL)
    return None, REASON_DOWN


async def token_for_owner(
    owner: str,
    *,
    api_url: str | None = None,
    environ: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str | None, str]:
    """``(installation token, "")`` for GitHub account *owner*, or ``(None, plain reason)``.

    Never raises; never logs or returns the key or the JWT.
    """
    name = (owner or "").strip().lower()
    try:
        cfg = await asyncio.to_thread(config, environ)
    except Exception:  # noqa: BLE001
        return None, REASON_DOWN
    if cfg is None:
        return None, REASON_NOT_CONFIGURED
    gen = generation(cfg)
    api = _api(api_url)
    try:
        async with _lock(gen, api, name):
            known = _from_memory(gen, api, name, owner)
            if known is not None:
                return known
            jwt_token = make_jwt(*cfg)
            install_id, reason = await _installation(gen, api, name, jwt_token, transport)
            if install_id is None:
                return None, reason or f"the GitHub App is not installed on {owner}"
            cached = _tokens.get((gen, api, install_id))
            if cached and cached[1] - REFRESH_BEFORE > _clock():
                return cached[0], ""
            key = (gen, api, name)
            resp = await _call(
                "POST", f"{api}/app/installations/{install_id}/access_tokens", jwt_token, transport
            )
            token, body = None, {}
            if resp is not None and resp.status_code == 201:
                try:
                    body = resp.json()
                    token = body["token"]
                except (ValueError, KeyError, TypeError):
                    token = None
            if not isinstance(token, str) or not token:
                return _mint_failed(key, resp, cached, owner)
            _tokens[(gen, api, install_id)] = (token, _expiry(body.get("expires_at")))
            return token, ""
    except Exception as exc:  # noqa: BLE001 (a card read must never fail on the App)
        _logger.warning("ae github app: token lookup failed (%s)", type(exc).__name__)
        return None, REASON_DOWN


def _mint_failed(
    key: tuple[str, str, str],
    resp: httpx.Response | None,
    cached: tuple[str, float] | None,
    owner: str,
) -> tuple[str | None, str]:
    """GitHub gave no token: remembered whatever the answer was, so the next read does not ask
    again, for the wait GitHub names or :data:`FAILURE_TTL`."""
    status = 0 if resp is None else resp.status_code
    limited = resp is not None and github.is_rate_limited(status, resp.headers)
    refused = status in (401, 403) and not limited
    reason = REASON_REJECTED if refused else REASON_DOWN
    if status == 404:
        reason = f"the GitHub App is not installed on {owner}"
        _installs.pop(key, None)
        _last_good.pop(key, None)
    named = resp is not None and _names_a_wait(resp.headers)
    now = _clock()
    for old in [k for k, held in _mint_failures.items() if held[1] <= now]:
        del _mint_failures[old]
    while len(_mint_failures) >= MAX_MINT_FAILURES:
        del _mint_failures[next(iter(_mint_failures))]
    wait = github._rate_wait(resp.headers) if resp is not None and named else FAILURE_TTL
    _mint_failures[key] = (reason, now + wait)
    if refused or status == 404:
        return None, reason
    return _still_valid(cached) or (None, reason)


def _names_a_wait(headers: Mapping[str, str]) -> bool:
    return "retry-after" in headers or headers.get("x-ratelimit-remaining") == "0"


def _from_memory(gen: str, api: str, name: str, owner: str) -> tuple[str | None, str] | None:
    """:func:`token_for_owner`'s answer when no call to GitHub is due, else ``None``.

    Asked before a JWT is signed (2026-12-23): signing took about 45 ms on the box, on the event
    loop, and the server's reads ask for the token at every call.
    """
    now = _clock()
    key = (gen, api, name)
    install = _installs.get(key)
    if install is None or install[1] <= now:
        # A token request answered 404 dropped the installation, so its failure counts here too.
        for failed in (_failures.get(key), _mint_failures.get(key)):
            if failed and failed[1] > now:
                return None, failed[0]
        return None
    if install[0] is None:
        return None, f"the GitHub App is not installed on {owner}"
    cached = _tokens.get((gen, api, install[0]))
    if cached and cached[1] - REFRESH_BEFORE > now:
        return cached[0], ""
    failed = _mint_failures.get(key)
    if failed and failed[1] > now:
        return _still_valid(cached) or (None, failed[0])
    return None


def reader_name(token: str, owner: str) -> str | None:
    """A name for the App and installation *token* was made for, which stays the same when the
    token is replaced; ``None`` for a token this process did not make or has dropped, or one of
    an installation that is not *owner*'s."""
    for (gen, api, install_id), (held, _until) in _tokens.items():
        if held == token and _installs.get((gen, api, owner.lower()), (None,))[0] == install_id:
            return f"app:{gen}:{install_id}"
    return None


def forget_token(token: str) -> None:
    """Drop *token*: GitHub refused it before its time, so the next read makes a new one."""
    for key, (held, _until) in list(_tokens.items()):
        if held == token:
            del _tokens[key]


def _still_valid(cached: tuple[str, float] | None) -> tuple[str, str] | None:
    """The cached token when GitHub has not yet expired it (a refresh failed early)."""
    if cached and cached[1] > _clock():
        return cached[0], ""
    return None


def record_use(
    owner: str,
    ok: bool,
    reason: str = "",
    *,
    api_url: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Note what the Git card's load really read *owner* with: the App's token (*ok*) or the
    server token because the App's token could not be had (*reason*). Never raises."""
    try:
        cfg = config(environ)
        if cfg is None:
            return
        key = (generation(cfg), _api(api_url), (owner or "").strip().lower())
        _used[key] = ("app", "") if ok else ("server", reason)
    except Exception:  # noqa: BLE001
        return


async def fetch_info(
    app_id: str,
    pem: str,
    *,
    api_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str, str]:
    """``(slug, name)`` of the App when GitHub accepts the pair. Changes no cache.

    :raises ValueError: With a plain message when GitHub refuses or does not answer.
    """
    resp = await _call("GET", f"{_api(api_url)}/app", make_jwt(app_id, pem), transport)
    if resp is None or resp.status_code >= 500:
        raise ValueError("GitHub did not answer; try again in a minute. Nothing was saved.")
    if resp.status_code != 200:
        raise ValueError(
            "GitHub refused the App ID and key pair: check the ID and paste the key that "
            "belongs to it. Nothing was saved."
        )
    try:
        body = resp.json()
        return str(body.get("slug") or ""), str(body.get("name") or "")
    except (ValueError, AttributeError):
        return "", ""


async def verify(
    app_id: str,
    pem: str,
    *,
    api_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """The App's slug when GitHub accepts the pair; changes no cache.

    :raises ValueError: With a plain message when GitHub refuses or does not answer.
    """
    return (await fetch_info(app_id, pem, api_url=api_url, transport=transport))[0]


def remember_info(
    app_id: str, pem: str, slug: str, name: str, *, api_url: str | None = None
) -> None:
    """Keep the App's slug and name for its generation, once its pair is saved."""
    key = (generation((app_id, pem)), _api(api_url))
    _slug[key] = slug
    _name[key] = name


async def probe_owners(
    owners: list[str],
    *,
    api_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[str]:
    """The owners the App is installed on (also warms the install cache)."""
    results = await asyncio.gather(
        *(token_for_owner(o, api_url=api_url, transport=transport) for o in owners)
    )
    return [o for o, (token, _) in zip(owners, results, strict=True) if token]


async def warm(
    owners: list[str],
    *,
    api_url: str | None = None,
    environ: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    wait: float = 4.0,
) -> None:
    """Fill the caches :func:`status` reads: the App's slug and name, and whether it is
    installed on each of *owners* that is not cached yet. Never raises.

    Why (2026-12-18): :func:`status` reads caches only, so after a restart every account read
    as unknown until a Git card read or a save asked GitHub. The setup answer calls this
    first. Installations stay cached (15 minutes when not installed, an hour when installed,
    two minutes when GitHub failed), so a panel refresh costs no GitHub call, and the
    ``GET /app`` lookup is shared by concurrent callers. The caller waits at most *wait*
    seconds; a slow GitHub keeps filling the cache in the background for the next answer.
    """
    try:
        cfg = await asyncio.to_thread(config, environ)
    except Exception:  # noqa: BLE001 (a setup answer must never fail on the App)
        return
    if cfg is None:
        return
    gen = generation(cfg)
    api = _api(api_url)
    info_key = (gen, api)

    async def lookup() -> tuple[str, str] | None:
        try:
            found = await fetch_info(*cfg, api_url=api_url, transport=transport)
        except ValueError:
            _info_retry[info_key] = _clock() + NOT_INSTALLED_TTL
            return None
        # Stored here, before the flight is done, not by its awaiters: a caller that arrives
        # after the flight finished but before an awaiter resumed would otherwise see no slug
        # and a done flight, and ask GitHub again (CI on 2026-12-18).
        if found is not None:
            _slug[info_key], _name[info_key] = found
        return found

    async def info() -> None:
        if info_key in _slug or _info_retry.get(info_key, 0.0) > _clock():
            return
        flight = _info_flight.get(info_key)
        if flight is None or flight.done() or flight.get_loop() is not asyncio.get_running_loop():
            flight = _info_flight[info_key] = asyncio.ensure_future(lookup())
        await flight

    async def install(owner: str) -> None:
        name = owner.strip().lower()
        async with _lock(gen, api, name):
            hit = _installs.get((gen, api, name))
            if hit and hit[1] > _clock():
                return
            await _installation(gen, api, name, make_jwt(*cfg), transport)

    async def run() -> None:
        try:
            await asyncio.gather(info(), *(install(o) for o in owners if o))
        except Exception as exc:  # noqa: BLE001
            _logger.warning("ae github app: setup probe failed (%s)", type(exc).__name__)

    task = asyncio.ensure_future(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    await asyncio.wait({task}, timeout=wait)


def status(
    owners: list[str],
    *,
    api_url: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """What the setup screen shows, from caches only (no GitHub call, no secret).

    ``installed`` per owner is ``True`` or ``False`` once looked up, else ``None``
    (:func:`warm` fills it). ``used`` per owner says what the Git card's last load really read
    that account with: ``{"source": "app"}``, ``{"source": "server", "reason": ...}`` when the
    App's token could not be had, or ``None`` when no load has run since this App was set (so
    an installed App is not yet proven). ``source`` is ``env`` when both ``AE_GITHUB_APP_*``
    variables set the App, else ``saved``; ``saved_by`` and ``saved_at`` describe the saved
    records.
    """
    api = _api(api_url)
    now = _clock()
    cfg = config(environ)
    gen = generation(cfg)
    rows: dict[str, bool | None] = {}
    used: dict[str, dict[str, str] | None] = {}
    for owner in owners:
        hit = _installs.get((gen, api, owner.lower())) if cfg else None
        rows[owner] = None if not hit or hit[1] <= now else hit[0] is not None
        seen = _used.get((gen, api, owner.lower())) if cfg else None
        used[owner] = None if seen is None else {"source": seen[0], "reason": seen[1]}
    env = os.environ if environ is None else environ
    source = None
    saved: dict[str, Any] = {}
    if cfg is not None:
        source = "env" if _env_pair(env) else "saved"
        if source == "saved":
            try:
                saved = card_secrets.meta(card_secrets.app_id_record())
            except card_secrets.CardSecretsError:
                saved = {}
    return {
        "configured": cfg is not None,
        "source": source,
        "app_id": cfg[0] if cfg else None,
        "app_slug": _slug.get((gen, api)) or None,
        "app_name": _name.get((gen, api)) or None,
        "saved_by": saved.get("saved_by") or None,
        "saved_at": saved.get("saved_at") or None,
        "installed": rows,
        "installed_on": [o for o, v in rows.items() if v],
        "used": used,
    }
