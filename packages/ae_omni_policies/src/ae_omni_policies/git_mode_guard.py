"""Git mode at server start: the one-time default for existing chats, the guard on upstream's
tracked pull request route, and the background tracking scan (2026-12-11).

Upstream's ``POST /v1/sessions/{id}/resources/github/prs`` (``{"url", "action": "attach" |
"remove"}``) checks only edit access, so any agent can move a pull request between chats. The
guard runs in front of that route, with no upstream edit. In order:

1. The URL is normalized with upstream's own parser (``PullRequestRef.from_url``: whitespace,
   ``/files``, ``/commits``, ``/checks`` and a trailing slash all reach the same pull request).
   A string URL it cannot parse is refused with 400 and never forwarded.
2. The caller's edit access to the session is checked as upstream checks it; a refusal answers
   upstream's own 401, 403 or 404 and nothing is recorded.
3. Guarded writes are capped per :data:`RATE_WINDOW_S`: :data:`RATE_LIMIT` per session,
   :data:`CALLER_RATE_LIMIT` refused attaches per signed-in caller and :data:`TOTAL_RATE_LIMIT`
   in all; past any of them, 429. So a token cannot fill the store by spreading attaches of
   pull requests upstream refuses over many chats, and a caller's accepted attaches never lock
   its own chats out.
4. The session's lead is recorded in the pull request's floor
   (:func:`git_mode.record_tracking`, relationship ``attached``), for an attach and a remove
   alike, so detaching a pull request from an Ask chat leaves Ask in its floor. A new floor made
   this way seeds ``ask``: an attach never decides a mode. A floor that cannot be saved refuses
   the request with 503 and nothing is forwarded.
5. The request runs; when it succeeded, the session is added to (attach) or taken out of
   (remove) the pull request's trackers (:func:`git_mode.set_tracker`).

Branch claims (2026-12-14, :func:`claim_branch`): ``POST /v1/ae/sessions/{id}/branch-claim``
(the ``claim_branch`` MCP tool) and the AE create route record which chat claimed
``owner/repo:branch`` first, while GitHub still had no such branch (:func:`git_mode.put_claim`).
The same edit check and the session and total buckets apply, plus a per-caller claim bucket
(:data:`CLAIM_CALLER_LIMIT`). A claim is refused for a name ``git check-ref-format`` refuses, an
automation branch (:data:`AUTOMATION_PREFIXES`), or a repository the installed ``ae-merge``
policy does not list (an unreadable policy refuses every claim). GitHub or the store unreadable
writes nothing and answers 503.

The guard is a route of its own, put first in the app's route list at start
(:class:`GuardRoute`). It answers only this POST, and hands the request back to the same router
with a mark in the scope, so the second pass skips it and reaches upstream's route with upstream's
own dependencies. An AE route on the same path would never match, because upstream's routers are
included before the debug routers, and middleware cannot be added once the app has started.

Until 2026-12-23 the guard replaced the ``app`` of upstream's route object instead. FastAPI
0.168 keeps included routers nested, so on the live image the route was not found and the guard
never ran, while the tests, on the older locked FastAPI, passed. Replacing the nested object's
``app`` does not help: that version does not call it. :func:`install` therefore asks the routes
whether they match, never what they are. A test builds upstream's real app and sends a request
through, and the image build runs :func:`self_check` on the FastAPI version that ships.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import APIRouter, FastAPI
from fastapi import __version__ as fastapi_version
from starlette.routing import Match, Mount, Route

from ae_omni_policies import git_mode, git_mode_scan, master_mode

_logger = logging.getLogger(__name__)

ROUTE_SUFFIX = "/sessions/{session_id}/resources/github/prs"
ROUTE_PATH = "/v1" + ROUTE_SUFFIX
_PASSED = "ae_omni_policies.git_mode_guarded"  # in the scope: the guard already ran
#: Guarded attach or remove calls per :data:`RATE_WINDOW_S`: one session, one signed-in caller,
#: and every caller together.
RATE_LIMIT = 60
CALLER_RATE_LIMIT = 240
TOTAL_RATE_LIMIT = 600
RATE_WINDOW_S = 3600.0
MAX_BODY_BYTES = 64 * 1024  # the body is read before the caller's access is checked
#: Branch claims per :data:`RATE_WINDOW_S` by one signed-in caller (2026-12-14), counted on top
#: of the session and total buckets.
CLAIM_CALLER_LIMIT = 120
#: Branches automation opens pull requests from; a chat never claims one (any case).
AUTOMATION_PREFIXES = (
    "dependabot/",
    "renovate/",
    "release-please--",
    "gh-readonly-queue/",
    "pre-commit-ci-",
    "snyk-",
    "imgbot",
    "mergify/",
    "github-actions/",
    "copilot/",
)
_calls: dict[str, collections.deque[float]] = {}
_TOTAL = "\x00total"

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def _store() -> Any:
    from omnigent.runtime import get_conversation_store

    return get_conversation_store()


async def _refuse(send: Send, detail: str, status: int = 503) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body})


def canonical(raw_url: str) -> tuple[bool, str | None]:
    """``(recognized, github_url)`` for an attach or remove URL, normalized by upstream's
    ``PullRequestRef.from_url``. ``recognized`` is false when upstream's parser rejects it;
    ``github_url`` is the canonical github.com URL, ``None`` for another provider or host."""
    from omnigent.runner.session_prs import PullRequestRef

    try:
        ref = PullRequestRef.from_url(raw_url)
    except ValueError:
        return False, None
    if ref.provider != "github" or ref.host != "github.com":
        return True, None
    return True, master_mode.canonical_pr(ref.url)


def record_one(session_id: str, url: str) -> None:
    """Record *session_id*'s lead mode in the floor of canonical pull request *url*, when the
    session exists. Blocking.

    :raises git_mode.StoreError: The floor could not be read or saved.
    """
    store = _store()
    if store.get_conversation(session_id) is None:
        return
    git_mode.record_tracking(git_mode.shared_state(), store, {url: {session_id: "attached"}})


def edit_refusal(scope: Scope, session_id: str) -> tuple[int, str] | None:
    """``(status, detail)`` when the caller may not edit *session_id*, as upstream's route
    decides it (``get_user_id`` and ``_require_access_and_level_sync`` at edit level); ``None``
    when it may. A single-user runtime skips the check, as upstream does. Blocking."""
    from omnigent.errors import OmnigentError
    from omnigent.server.auth import LEVEL_EDIT, RESERVED_USER_LOCAL
    from omnigent.server.routes import _auth_helpers
    from starlette.requests import Request

    from ae_omni_policies import auth, merge_watch

    try:
        user = _auth_helpers.get_user_id(Request(scope), auth.provider())
        if user == RESERVED_USER_LOCAL:
            return None
        permissions = merge_watch.OwnerIdentity()._permission_store()
        if permissions is None:
            return 503, "Could not check access to this chat, so nothing changed. Try again."
        _auth_helpers._require_access_and_level_sync(
            user, session_id, LEVEL_EDIT, permissions, _store()
        )
    except OmnigentError as exc:
        return exc.http_status, str(exc)
    return None


def caller_of(scope: Scope) -> str:
    """The signed-in caller's user id as upstream reads it (``local`` in single-user mode);
    ``unknown`` when it cannot be read (one shared bucket)."""
    from starlette.requests import Request

    from ae_omni_policies import auth

    try:
        from omnigent.server.routes import _auth_helpers

        return str(_auth_helpers.get_user_id(Request(scope), auth.provider()) or "unknown")
    except Exception:  # noqa: BLE001 (an unreadable caller shares one bucket)
        return "unknown"


def _caller_key(caller: str) -> str:
    return f"\x00caller:{caller}"


def _rate_limited(session_id: str, caller: str, now: float) -> str | None:
    """Count one guarded write against the session and total buckets; answers which limit it is
    over (``session``, ``caller`` or ``total``), and then counts nothing, else ``None``. The
    caller bucket is only checked here: :func:`_count_refused` fills it, so a caller's ordinary
    attaches across many chats never lock it out, while attaches upstream refuses (which still
    left a floor) are capped."""
    buckets = (
        (session_id, RATE_LIMIT, "session"),
        (_caller_key(caller), CALLER_RATE_LIMIT, "caller"),
        (_TOTAL, TOTAL_RATE_LIMIT, "total"),
    )
    for key, limit, name in buckets:
        calls = _calls.setdefault(key, collections.deque())
        while calls and now - calls[0] > RATE_WINDOW_S:
            calls.popleft()
        if len(calls) >= limit:
            return name
    for key, _limit, name in buckets:
        if name != "caller":
            _calls[key].append(now)
    if len(_calls) > 10_000:
        for sid in [k for k, v in _calls.items() if not v or now - v[-1] > RATE_WINDOW_S]:
            del _calls[sid]
    return None


def _count_refused(caller: str, now: float) -> None:
    """Count one guarded write upstream refused against *caller*'s bucket."""
    _calls.setdefault(_caller_key(caller), collections.deque()).append(now)


@dataclass(frozen=True)
class ClaimAnswer:
    """What :func:`claim_branch` decided: an HTTP status, the words for the caller, and the
    store's outcome (:data:`git_mode.ClaimOutcome`) when it got that far."""

    status: int
    detail: str
    outcome: str | None = None


BranchExists = Callable[[str, str], Awaitable[bool]]


async def _github_branch_exists(repo: str, branch: str) -> bool:
    """GitHub's answer whether *branch* exists in *repo*.

    :raises github.GitHubError: GitHub cannot be read or no token is set.
    """
    from ae_omni_policies import github

    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        raise github.GitHubError("the server has no GitHub token")
    async with github.GitHubClient(settings) as client:
        return await client.branch_exists(repo, branch)


def _claim_limited(caller: str, now: float) -> bool:
    """Whether *caller* made :data:`CLAIM_CALLER_LIMIT` claims this window (counts nothing)."""
    calls = _calls.setdefault(f"\x00claim:{caller}", collections.deque())
    while calls and now - calls[0] > RATE_WINDOW_S:
        calls.popleft()
    return len(calls) >= CLAIM_CALLER_LIMIT


def _shape_refusal(repo: str, branch: str) -> str | None:
    """Why *repo* or *branch* cannot be claimed by its shape, else ``None``."""
    from omnigent.host.git_worktree import WorktreeError, validate_branch_name

    from ae_omni_policies import github

    if not github._REPO.match(repo):
        return f"{repo!r} is not an owner/repo name"
    try:
        validate_branch_name(branch)
    except WorktreeError as exc:
        return exc.message
    if branch.lower().startswith(AUTOMATION_PREFIXES):
        return f"{branch!r} is an automation branch, which no chat claims"
    return None


async def claim_branch(
    scope: Scope,
    session_id: str,
    repo: str,
    branch: str,
    *,
    exists: BranchExists | None = None,
) -> ClaimAnswer:
    """Claim *branch* of *repo* for *session_id*: the checks in the module docstring, then
    GitHub's answer whether the branch exists, then :func:`git_mode.put_claim`. Nothing is
    written unless every check passed and GitHub and the store both read. *exists* replaces the
    GitHub read (tests)."""
    repo, branch = repo.strip().lower(), branch.strip()
    if (why := _shape_refusal(repo, branch)) is not None:
        return ClaimAnswer(422, f"The branch was not claimed: {why}.")
    covered = git_mode.policy_repos()
    if covered is None:
        return ClaimAnswer(
            503,
            "The server cannot read the ae-merge policy, so it cannot tell which repositories "
            "take branch claims; nothing was claimed. Check the server log.",
        )
    if repo not in covered:
        return ClaimAnswer(
            422, f"{repo} is not in the ae-merge policy, so its branches are not claimed."
        )
    refused = await asyncio.to_thread(edit_refusal, scope, session_id)
    if refused is not None:
        return ClaimAnswer(refused[0], refused[1])
    caller = caller_of(scope)
    now = time.monotonic()
    if _claim_limited(caller, now):
        return ClaimAnswer(
            429,
            f"Your chats claimed {CLAIM_CALLER_LIMIT} branches in the last hour, so this one "
            "was not claimed. Try again later.",
        )
    over = _rate_limited(session_id, caller, now)
    if over is not None:
        return ClaimAnswer(
            429, f"{_RATE_WORDS[over]} in the last hour, so this branch was not claimed."
        )
    _calls.setdefault(f"\x00claim:{caller}", collections.deque()).append(now)
    from ae_omni_policies import github

    try:
        found = await (exists or _github_branch_exists)(repo, branch)
    except github.GitHubError as exc:
        _logger.warning("git mode: branch claim of %s:%s not checked: %s", repo, branch, exc)
        return ClaimAnswer(
            503,
            "GitHub could not be read to check the branch is new, so nothing was claimed. "
            "Try again.",
        )
    try:
        outcome = await asyncio.to_thread(
            git_mode.put_claim,
            git_mode.shared_state(),
            repo,
            branch,
            session_id,
            missing=not found,
        )
    except git_mode.StoreError:
        _logger.warning("git mode: branch claim of %s:%s not saved", repo, branch, exc_info=True)
        return ClaimAnswer(
            503, "The server's Git mode file cannot be read or saved, so nothing was claimed."
        )
    except ValueError as exc:
        return ClaimAnswer(422, f"The branch was not claimed: {exc}.")
    return ClaimAnswer(*_CLAIM_WORDS[outcome], outcome=outcome)


_CLAIM_WORDS: dict[str, tuple[int, str]] = {
    "claimed": (200, "Claimed: this chat is recorded as the first to claim this branch."),
    "held": (200, "This chat already holds the claim on this branch."),
    "contested": (
        409,
        "Another chat claimed this branch first, so the claim is now contested and counts for "
        "no chat. Use a new branch name.",
    ),
    "exists": (
        409,
        "This branch already exists on GitHub, so it cannot be claimed. Claim a new branch "
        "before its first commit.",
    ),
    "full": (
        503,
        f"The server already holds {git_mode.MAX_CLAIMS} branch claims, so no new one is "
        "kept until old ones expire.",
    ),
}


_RATE_WORDS = {
    "session": f"This chat changed its tracked pull requests {RATE_LIMIT} times",
    "caller": f"Your chats changed their tracked pull requests {CALLER_RATE_LIMIT} times",
    "total": f"Chats on this server changed their tracked pull requests {TOTAL_RATE_LIMIT} times",
}


def guard(inner: ASGIApp) -> ASGIApp:
    """*inner* (the route's app) behind the checks and records the module docstring lists."""

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or scope.get("method") != "POST":
            await inner(scope, receive, send)
            return
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            chunks.append(message.get("body", b""))
            size += len(chunks[-1])
            if size > MAX_BODY_BYTES:
                await _refuse(
                    send,
                    "The request is too large for a pull request URL and an action, so the "
                    "tracked pull requests were not changed.",
                    413,
                )
                return
            if not message.get("more_body"):
                break
        body = b"".join(chunks)
        try:
            parsed = json.loads(body or b"null")
        except ValueError:
            parsed = None
        session_id = (scope.get("path_params") or {}).get("session_id")
        url: str | None = None
        action = parsed.get("action", "attach") if isinstance(parsed, dict) else None
        if isinstance(parsed, dict) and isinstance(parsed.get("url"), str):
            recognized, url = canonical(parsed["url"])
            if not recognized:
                await _refuse(
                    send,
                    "The url is not a pull request URL this server recognizes, so the tracked "
                    "pull requests were not changed.",
                    400,
                )
                return
        if url is not None and isinstance(session_id, str):
            refused = await asyncio.to_thread(edit_refusal, scope, session_id)
            if refused is not None:
                await _refuse(send, refused[1], refused[0])
                return
            over = _rate_limited(session_id, caller_of(scope), time.monotonic())
            if over is not None:
                await _refuse(
                    send,
                    f"{_RATE_WORDS[over]} in the last hour, so this one was not changed. Try "
                    "again later.",
                    429,
                )
                return
            try:
                await asyncio.to_thread(record_one, session_id, url)
            except git_mode.StoreError:
                _logger.warning(
                    "git mode guard: floor not saved for %s", session_id, exc_info=True
                )
                await _refuse(
                    send,
                    "The server could not record this pull request's Git mode, so the tracked "
                    "pull requests were not changed. Try again; if it persists, check the "
                    "server log.",
                )
                return
        sent = False
        status: list[int] = []

        async def replay() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        async def watch(message: Message) -> None:
            if message.get("type") == "http.response.start":
                status.append(int(message.get("status") or 0))
            await send(message)

        await inner(scope, replay, watch)
        if url is None or not isinstance(session_id, str) or action not in ("attach", "remove"):
            return
        if not status or not 200 <= status[0] < 300:
            _count_refused(caller_of(scope), time.monotonic())
            return
        try:
            await asyncio.to_thread(
                git_mode.set_tracker,
                git_mode.shared_state(),
                _store(),
                url,
                session_id,
                action == "attach",
            )
        except Exception:  # noqa: BLE001 (the change went through; the next scan records it)
            _logger.warning("git mode guard: tracker not saved for %s", session_id, exc_info=True)

    return app


class GuardRoute(Route):
    """The guard, in front of upstream's route: it matches this POST once per request."""

    def __init__(self, app: FastAPI) -> None:
        async def upstream(scope: Scope, receive: Receive, send: Send) -> None:
            scope[_PASSED] = True
            try:
                await app.router(scope, receive, send)
            finally:
                scope.pop(_PASSED, None)

        super().__init__(
            ROUTE_PATH,
            upstream,
            methods=["POST"],
            name="update_session_github_pr",
            include_in_schema=False,
        )
        self.app = guard(upstream)  # Route would wrap a function as a request handler

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        # Another method is upstream's to answer, its 405 included, so never a partial match.
        if scope.get(_PASSED) or scope.get("method") != "POST":
            return Match.NONE, {}
        match, child = super().matches(scope)
        if match is Match.FULL:
            child["route"] = self  # upstream labels its metrics from it, a refused request too
        return match, child


def _upstream_answers(app: FastAPI) -> bool:
    """Whether a route other than the guard takes the POST. A mount (the web app at ``/``)
    takes every path, so it does not count."""
    scope: Scope = {
        "type": "http",
        "method": "POST",
        "path": ROUTE_PATH.replace("{session_id}", "probe"),
        "root_path": "",
        "headers": [],
        "query_string": b"",
        _PASSED: True,
    }
    return any(
        not isinstance(route, Mount) and route.matches(dict(scope))[0] is Match.FULL
        for route in app.router.routes
    )


def install(app: FastAPI) -> bool:
    """Put the guard in front of upstream's tracked pull request POST route; answers whether
    that route was found (the guard is added once however often this runs)."""
    if not _upstream_answers(app):
        _logger.error(
            "git mode guard: upstream's %s POST route was not found, so moving a pull request "
            "between chats is not recorded; the floor still comes from the scans",
            ROUTE_SUFFIX,
        )
        return False
    if not any(isinstance(route, GuardRoute) for route in app.router.routes):
        app.router.routes.insert(0, GuardRoute(app))
    return True


def migrate() -> None:
    """Run :func:`git_mode.migrate_defaults`; a failure is logged and retried next start (until
    then every chat with no row reads Ask, the strict side)."""
    try:
        written = git_mode.migrate_defaults(git_mode.shared_state(), _store())
    except Exception:
        _logger.exception("git mode: the one-time default for existing chats did not run")
        return
    if written is not None:
        _logger.info("git mode: %d existing chats kept Merge when ready", written)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    install(app)
    await asyncio.to_thread(migrate)
    task = git_mode_scan.start(app)
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


lifespan_router = APIRouter(lifespan=lifespan)


def self_check() -> None:
    """Fail unless the guard runs in front of an included route on this FastAPI version. The
    image build calls it, because the image's FastAPI is newer than the one the tests lock. A
    URL the guard refuses with 400 needs no store and no sign-in."""
    routes = APIRouter()

    @routes.post(ROUTE_SUFFIX)
    async def upstream(session_id: str) -> dict[str, str]:
        return {"reached": session_id}

    app = FastAPI()
    app.include_router(routes, prefix="/v1")
    found = install(app)
    path = ROUTE_PATH.replace("{session_id}", "probe")

    async def post(body: dict[str, str]) -> int:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://check") as client:
            return (await client.post(path, json=body)).status_code

    async def both() -> tuple[int, int]:
        return await post({"url": "not a pull request"}), await post({})

    refused, forwarded = asyncio.run(both())
    if not found or (refused, forwarded) != (400, 200):
        raise SystemExit(
            f"git mode guard: it does not run on FastAPI {fastapi_version} (route found: {found}, "
            f"a bad URL answered {refused} instead of 400, a plain request {forwarded} instead of "
            "200). Fix ae_omni_policies.git_mode_guard before shipping this image."
        )


__all__ = [
    "AUTOMATION_PREFIXES",
    "CALLER_RATE_LIMIT",
    "CLAIM_CALLER_LIMIT",
    "RATE_LIMIT",
    "ROUTE_PATH",
    "ROUTE_SUFFIX",
    "TOTAL_RATE_LIMIT",
    "ClaimAnswer",
    "GuardRoute",
    "caller_of",
    "canonical",
    "claim_branch",
    "edit_refusal",
    "guard",
    "install",
    "lifespan_router",
    "migrate",
    "record_one",
    "self_check",
]
