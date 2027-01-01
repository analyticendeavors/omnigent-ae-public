"""GitHub client for the Your move pull requests and the PR cards' Merge button.

Added 2026-09-24. The owner merges from their phone and kept asking
which pull requests were theirs to act on; the server had no GitHub credential,
so this reads an optional one from the environment:

- ``AE_GITHUB_TOKEN``: a fine-grained personal access token on the repos
  below. A secret: it reaches the server through ``deploy/pull-secrets.sh``
  (Key Vault ``omnigent-ae-github-token``), never through the repo, and is
  never logged or returned. Read-only (Pull requests, Checks) was enough for
  Your move; the PR cards' Merge button (2026-09-24, :mod:`ae_omni_policies.prs`)
  needs Contents and Pull requests read and write, Checks and Commit statuses
  read, and Workflows read and write for a pull request that changes
  ``.github/workflows`` (deploy/README.md, "The GitHub token", has the list).
- ``AE_GITHUB_REPOS``: comma-separated ``owner/repo`` list for Your move's
  pull requests; none by default, and the section says to set it
  (:data:`NO_REPOS`).
- ``AE_GITHUB_LOGIN``: whose pull requests count; by default the token's own
  login, read from ``GET /user`` once per token for the life of the process
  (2026-10-22: the defaults used to name Analytic Endeavors' repos and login).
  A token that cannot read ``/user`` (a GitHub App token) needs it set.
- ``AE_GITHUB_API_URL``: the API origin, default ``https://api.github.com``;
  set only for a local mock (the screenshots) or GitHub Enterprise.

Without a token the section reports how to turn it on instead of failing.

Per repo, one ``GET /repos/{repo}/pulls?state=open`` (author and requested
reviewers are on every row), then one ``GET .../commits/{sha}/check-runs``
per matching pull request for its CI state. Every call is bounded by
:data:`REQUEST_TIMEOUT_S`; one repo failing is reported next to the others'
results, never instead of them.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import re
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import httpx

from ae_omni_policies import USER_AGENT, github_budget, github_callers, github_reader, key_health
from ae_omni_policies.github_reader import Reader

_logger = logging.getLogger(__name__)

API_URL = "https://api.github.com"
DEFAULT_REPOS: tuple[str, ...] = ()
DEFAULT_LOGIN = ""
REQUEST_TIMEOUT_S = 10.0
#: The whole ``/rate_limit`` read may take this long; the answer that asked for it waits this
#: long at most, and only while a count is missing.
RATE_TIMEOUT_S = 5.0
RATE_WAIT_S = 2.0
#: Takes the place of the caller's transport for that read (tests).
RATE_TRANSPORT: httpx.AsyncBaseTransport | None = None
# One person's open pull requests across a handful of repos; a cap keeps a
# busy repo from turning one page load into a hundred check-run calls.
MAX_PULLS = 30
TOKEN_ENV = "AE_GITHUB_TOKEN"
REPOS_ENV = "AE_GITHUB_REPOS"
LOGIN_ENV = "AE_GITHUB_LOGIN"
API_URL_ENV = "AE_GITHUB_API_URL"
# Owner and name as GitHub spells them; no dot-only segment, so never a path walk.
_REPO = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*$")

CiState = Literal["passing", "failing", "pending", "none", "unknown"]
# Check-run conclusions that need a person (GitHub's list). "neutral" and
# "skipped" pass; "stale" is GitHub giving up on a run, which reads as failing.
_FAILING = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}

HOW_TO_ENABLE = (
    "Pull requests are off: the server has no GitHub token. Create a fine-grained token "
    "(Contents and Pull requests: read and write; Checks and Commit statuses: read; "
    "Workflows: read and write) for the repos in AE_GITHUB_REPOS, set it as "
    "AE_GITHUB_TOKEN in the server's environment, then restart the stack "
    "(deploy/README.md, 'The GitHub token')."
)
# (API origin, token) to the token's own login; a token's login never changes.
_logins: dict[tuple[str, str], str] = {}


def reset_login_cache() -> None:
    _logins.clear()


# Conditional reads (2026-11-08). The PR cards read the pull, its reviews and the
# head's check runs and statuses about once a minute per card on screen; a 304
# does not count against the token's 5,000 calls an hour, and those four calls
# used it up on 2026-11-08 (the card cache in ``prs.py`` has the story). Per
# process: (API origin, path, sorted params, reader) to (GitHub's ETag, the raw body); the
# reader is the account that got it (``github_reader.py``), and it is sent with no other.
# The raw bytes are parsed again on every 304, so no caller can change what
# another one is served. Least recently used entries go first past the cap.
ETAG_CACHE_MAX_BYTES = 16 * 1024 * 1024
_EtagKey = tuple[str, str, tuple[tuple[str, str], ...], str]
_etags: OrderedDict[_EtagKey, tuple[str, bytes]] = OrderedDict()
_etag_bytes = 0


def reset_etag_cache() -> None:
    """Forget every stored ETag and body (tests, a changed setting)."""
    global _etag_bytes
    _etags.clear()
    _etag_bytes = 0


def _etag_key(
    api_url: str, path: str, params: Mapping[str, Any] | None, reader: str = ""
) -> _EtagKey:
    sorted_params = tuple(sorted((str(k), str(v)) for k, v in (params or {}).items()))
    return (api_url, path, sorted_params, reader)


def _forget_etag(key: _EtagKey) -> None:
    global _etag_bytes
    held = _etags.pop(key, None)
    if held is not None:
        _etag_bytes -= len(held[1])


def _remember_etag(key: _EtagKey, etag: str, body: bytes) -> None:
    global _etag_bytes
    _forget_etag(key)
    if len(body) > ETAG_CACHE_MAX_BYTES:
        return
    _etags[key] = (etag, body)
    _etag_bytes += len(body)
    while _etag_bytes > ETAG_CACHE_MAX_BYTES:
        _, (_, dropped) = _etags.popitem(last=False)
        _etag_bytes -= len(dropped)


# Reads of a pull request GitHub did not answer normally (2026-12-22). Only a success was ever
# remembered, so the tracked pull request list asked again on every poll: 11 pull requests of a
# renamed repository, each answered 301 every 3 seconds, used up the 5,000 calls an hour in
# under 20 minutes. Now every reader shares one memory of the failure and GitHub is not asked
# about that read again until its wait is over: first COOLDOWN_FIRST_S (COOLDOWN_SERVER_S for
# GitHub's own 5xx), doubling to COOLDOWN_MAX_S; a rate limit waits until GitHub's own reset.
# In memory only, per (API origin, reader, path, params): what one account may not read says
# nothing about another's.
COOLDOWN_FIRST_S = 60.0
COOLDOWN_SERVER_S = 10.0
COOLDOWN_MAX_S = 3600.0
COOLDOWN_MAX_ENTRIES = 2048
# A renamed or transferred repository's new name is used this long, then GitHub is asked again:
# the old name can be given to another repository, and the new one can move once more.
MOVED_TTL_S = 3600.0
# Readers answered 301 within this long of each other share one lookup of the new name.
MOVED_SHARE_S = 60.0
_MOVED_HOPS = 5
_COOLED_READ = re.compile(r"/repos/([^/]+/[^/]+)/pulls/([0-9]+)(?:/.*)?|/repositories/[0-9]+")
_MOVED_PATH = re.compile(r"/repositories/([0-9]+)(?:/.*)?")


@dataclass(frozen=True)
class _Cooldown:
    """One read GitHub did not answer: until when it is not asked again, and what it said."""

    until: float
    failures: int
    status: int
    message: str
    headers: dict[str, str]


_CooldownKey = tuple[str, str, str, tuple[tuple[str, str], ...]]
_cooldowns: OrderedDict[_CooldownKey, _Cooldown] = OrderedDict()
# (API origin, server token, old owner/name in lower case) to (monotonic time learned, new
# owner/name). The server token looks the new name up, whoever was told of the move.
_moved: dict[tuple[str, str, str], tuple[float, str]] = {}


def forget_failures(repo: str, number: int) -> None:
    """Ask GitHub again about this pull request at once: a write to it just went through."""
    for key in list(_cooldowns):
        named = _COOLED_READ.fullmatch(key[2])
        if named is not None and (named[1], named[2]) == (repo.lower(), str(number)):
            _cooldowns.pop(key, None)


def reset_read_memory() -> None:
    """Forget every failed read and every moved repository (tests)."""
    _cooldowns.clear()
    _moved.clear()
    github_reader.reset()


def count_key(settings: GitHubSettings, repo: str, kind: str = "pull") -> str:
    """Whose hourly count a background read of this *kind* of *repo* uses now, under the name
    the repository goes by."""
    repo = moved_name(settings, repo) or repo
    return github_reader.count_key(settings.api_url, settings.token, repo, kind)


def moved_name(settings: GitHubSettings, repo: str) -> str | None:
    """The name *repo* goes by now when GitHub said it moved, else ``None``. From memory."""
    name: str | None = None
    for _ in range(_MOVED_HOPS):
        held = _moved.get((settings.api_url, settings.token, (name or repo).lower()))
        if held is None or time.monotonic() - held[0] >= MOVED_TTL_S:
            break
        name = held[1]
    return name


NO_REPOS = (
    "Pull requests are off: no repos to read. Set AE_GITHUB_REPOS to a comma-separated "
    "owner/repo list in the server's environment, then restart the stack."
)


@dataclass(frozen=True)
class GitHubSettings:
    """Where to look and with what; all from the environment."""

    token: str = ""
    repos: tuple[str, ...] = DEFAULT_REPOS
    login: str = DEFAULT_LOGIN
    api_url: str = API_URL

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> GitHubSettings:
        """Read ``AE_GITHUB_TOKEN``, ``AE_GITHUB_REPOS`` and ``AE_GITHUB_LOGIN``.

        A malformed repo entry is dropped rather than sent to GitHub as a path.
        """
        env = os.environ if environ is None else environ
        raw = env.get(REPOS_ENV) or ""
        repos = tuple(item.strip() for item in raw.split(",") if _REPO.match(item.strip()))
        return cls(
            token=(env.get(TOKEN_ENV) or "").strip(),
            repos=repos or DEFAULT_REPOS,
            login=(env.get(LOGIN_ENV) or "").strip() or DEFAULT_LOGIN,
            api_url=(env.get(API_URL_ENV) or "").strip().rstrip("/") or API_URL,
        )

    @property
    def configured(self) -> bool:
        return bool(self.token)


class GitHubError(Exception):
    """A GitHub call that did not answer 200; the message says which and why, never the token.

    ``limited_until`` is the epoch second GitHub takes calls again when it refused this one for
    its rate limit, else ``None``.
    """

    limited_until: float | None = None


class HeldBack(GitHubError):
    """A background read that was not sent: it would have used the server's token while only the
    calls kept for merges and buttons are left. Whoever asked keeps what it has."""


def ci_state(check_runs: list[dict[str, Any]]) -> CiState:
    """Fold a commit's check runs into one state: any failing, else any running, else passing."""
    if not check_runs:
        return "none"
    if any(run.get("conclusion") in _FAILING for run in check_runs):
        return "failing"
    if any(run.get("status") != "completed" for run in check_runs):
        return "pending"
    return "passing"


def _without_token(text: str, response: httpx.Response) -> str:
    """*text* from GitHub's answer without the token the request carried: an answer that echoed
    it would end up in an error on a page, a log or a remembered failure (2026-12-23)."""
    sent = response.request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    return text.replace(sent, "[token]") if sent else text


def _why(response: httpx.Response, *, write_issues: bool = False) -> str:
    try:
        message = response.json().get("message")
    except (ValueError, AttributeError):
        message = None
    message = _without_token(str(message or response.reason_phrase), response)
    hint = ""
    if response.status_code == 401:
        hint = "; the token is invalid or expired, replace it in Key Vault"
    elif response.status_code in (403, 404) and write_issues:
        hint = "; the token needs Issues: write on that repo"
    elif response.status_code in (403, 404):
        hint = "; check the token can read this repo (Pull requests and Checks: read)"
    return f"{response.status_code} {message}{hint}"


@dataclass(frozen=True)
class ConditionalPull:
    """What a conditional ``GET .../pulls/{n}`` answered, for the merge watcher.

    ``status`` is GitHub's code (200, 304, 403, 429, ...); ``pull`` is the body
    on a 200 only; ``etag`` is the validator to send next time (GitHub's, or the
    one sent when a 304 carried none); ``headers`` holds the rate-limit headers
    (``retry-after``, ``x-ratelimit-remaining``, ``x-ratelimit-reset``). ``moved_to`` is the
    repository's new name when the read followed a rename.
    """

    status: int
    etag: str | None
    pull: dict[str, Any] | None
    headers: dict[str, str]
    moved_to: str | None = None
    #: The name of the account that answered (``github_reader.Reader.name``): never shown, for
    #: the server's own it is the token.
    account: str = field(default="", repr=False)
    by_app: bool = False


_RATE_HEADERS = ("retry-after", "x-ratelimit-remaining", "x-ratelimit-reset")


def _rate_headers(response: httpx.Response) -> dict[str, str]:
    return {name: response.headers[name] for name in _RATE_HEADERS if name in response.headers}


def is_rate_limited(status: int, headers: Mapping[str, str]) -> bool:
    """Whether GitHub answered with a rate limit, not a refusal of this one read."""
    return status == 429 or (
        status == 403 and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers)
    )


def _rate_wait(headers: Mapping[str, str]) -> float:
    """How long a rate limit answer asks to wait, an hour at most."""
    retry_after, reset = headers.get("retry-after", ""), headers.get("x-ratelimit-reset", "")
    wait = COOLDOWN_FIRST_S
    if retry_after.isdigit():
        wait = float(retry_after)
    elif headers.get("x-ratelimit-remaining") == "0" and reset.isdigit():
        wait = float(reset) - time.time()
    # Still refused at or past the reset (a clock that differs): wait, never ask every second.
    return min(wait, COOLDOWN_MAX_S) if wait > 0 else COOLDOWN_FIRST_S


# The merge methods a card offers, in the order the default is picked from.
MergeMethod = Literal["squash", "merge"]
MERGE_METHODS: tuple[MergeMethod, ...] = ("squash", "merge")


@dataclass(frozen=True)
class MergeOutcome:
    """What ``PUT .../merge`` answered: merged or not, and GitHub's own sentence."""

    status: int
    merged: bool
    sha: str | None
    message: str


@dataclass(frozen=True)
class UpdateBranchOutcome:
    """A 202 acknowledges a queued update; it does not confirm a changed head."""

    status: int
    accepted: bool
    message: str


def _reader_of(response: httpx.Response) -> Reader | None:
    """The App's reader when *response* answers it, else ``None``: the server's own token."""
    reader = response.request.extensions.get("ae_reader")
    return reader if isinstance(reader, Reader) and reader.app else None


async def _observe(response: httpx.Response) -> None:
    """Tell the Admin Center's secrets list how the token fared (``key_health.py``).

    A 401 is the token refused; any other answer below 500 means GitHub took it
    (a 404 or 422 is about the request, not the token). The token's own expiry
    rides on every answer in GitHub's ``github-authentication-token-expiration``
    header (fine-grained and classic tokens with an expiry). An answer to the App's token says
    nothing about this one.
    """
    if _reader_of(response) is not None:
        return
    status = response.status_code
    if status == 401:
        key_health.record("github", False, status)
    elif status < 500:
        key_health.record("github", True)
        when = key_health.parse_github_expiry(
            response.headers.get(key_health.GITHUB_EXPIRY_HEADER)
        )
        if when is not None:
            key_health.note_expiry(TOKEN_ENV, when)


# The read under way per token: a caller who comes meanwhile waits for it, and asks nothing.
_rate_reads: dict[str, asyncio.Task[None]] = {}


async def read_rate_limit(
    token: str,
    api_url: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    wait: bool = False,
) -> None:
    """Give both of the bot *token*'s counts to ``github_budget``, when a read is due
    (:func:`github_budget.read_due`). Never raises. With both counts known already it answers at
    once and the read goes on by itself, unless *wait*: a load that decides on the reserve wants
    the new count, not the last one. Then it is waited for, :data:`RATE_WAIT_S` at most.

    A client of its own, without :class:`GitHubClient`'s hooks: the read is free, so it is no
    caller's call, and a refusal of it says nothing about the calls that count.
    """
    if not token:
        return
    task = _rate_reads.get(token)
    if task is None or task.done():
        if not github_budget.read_due(token):
            return
        task = _rate_reads[token] = asyncio.create_task(
            _read_rate_limit(token, api_url, RATE_TRANSPORT or transport)
        )
    if not wait and github_budget.known(token):
        return
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(asyncio.shield(task), RATE_WAIT_S)


async def _read_rate_limit(
    token: str, api_url: str, transport: httpx.AsyncBaseTransport | None
) -> None:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": USER_AGENT,
    }
    try:
        async with asyncio.timeout(RATE_TIMEOUT_S):
            async with httpx.AsyncClient(transport=transport, timeout=RATE_TIMEOUT_S) as client:
                response = await client.get(f"{api_url}/rate_limit", headers=headers)
        if response.status_code == 200:
            github_budget.note_rate_limit(token, response.json())
        else:
            _logger.info("github limit: GET /rate_limit answered %s", response.status_code)
    except Exception as exc:  # noqa: BLE001 (the count is a help; what asked goes on)
        # The type only: an error's text may quote the request, and the token is in it.
        _logger.info("github limit: GET /rate_limit failed (%s)", type(exc).__name__)


class GitHubClient:
    """An async context manager over ``httpx.AsyncClient`` with the token in the header.

    A read may go out with the company's GitHub App instead, chosen per call by
    ``github_reader.py``; *app_reads* ``False`` keeps this client on its own token, for one whose
    reads decide what it writes. Writes always carry the client's own token.
    """

    def __init__(
        self,
        settings: GitHubSettings,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        app_reads: bool = True,
    ):
        self._settings = settings
        self._transport = transport
        self._app_reads = app_reads
        self._bot = Reader(settings.token, settings.token)
        self._http = httpx.AsyncClient(
            base_url=settings.api_url,
            timeout=REQUEST_TIMEOUT_S,
            transport=transport,
            headers={
                "Authorization": f"Bearer {settings.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": USER_AGENT,
            },
            event_hooks={"request": [self._guard], "response": [_observe, self._count]},
        )

    async def _guard(self, request: httpx.Request) -> None:
        """Every request passes here: the App's token goes only with the read it was chosen for."""
        github_reader.guard(request, self._settings.api_url, f"Bearer {self._settings.token}")

    async def _count(self, response: httpx.Response) -> None:
        """Keep the hourly count the answer carries (``github_budget.py``), per account."""
        reader = _reader_of(response) or self._bot
        github_callers.answered(
            reader.name, response.status_code, response.headers, app=reader.app
        )

    def count_key(self, repo: str, kind: str = "pull") -> str:
        """Whose hourly count a read of this *kind* of *repo* uses now (``github_budget.py``)."""
        return count_key(self._settings, repo, kind) if self._app_reads else self._settings.token

    async def _choose(self, path: str, *, bulk: bool, press: bool = False) -> Reader:
        """Who asks GitHub for *path*. *press* is a person's, so the account that acts reads."""
        if press or not self._app_reads:
            return self._bot
        return await github_reader.choose(
            self._bot, self._settings.api_url, path, bulk=bulk, transport=self._transport
        )

    async def _ask(
        self,
        reader: Reader,
        path: str,
        params: Mapping[str, Any] | None = None,
        etag: str | None = None,
        *,
        poll: bool = False,
    ) -> httpx.Response:
        """The one place a read is sent from.

        :raises HeldBack: A background read (*poll*, or one within
            :func:`github_reader.sparing_the_bot`) would use one of the bot's last calls.
        :raises GitHubError: The request itself failed (network, timeout).
        """
        extra = github_reader.unplanned(reader, poll=poll and not etag)
        if extra:
            if github_budget.pace(self._bot.token) == "reserve":
                raise self._held_back()
            github_budget.claim(self._bot.token, 1)
        headers = {"If-None-Match": etag} if etag else {}
        if reader.app:
            headers["Authorization"] = f"Bearer {reader.token}"
        try:
            response = await self._http.get(
                path, params=params, headers=headers, extensions={"ae_reader": reader}
            )
        except httpx.HTTPError as exc:
            raise GitHubError(f"GET {path} failed: {type(exc).__name__}") from exc
        finally:
            if extra:
                github_budget.release(self._bot.token, 1)
        status = response.status_code
        limited = is_rate_limited(status, response.headers)
        github_reader.heard(reader, self._settings.api_url, path, status, limited=limited)
        return response

    def _held_back(self) -> HeldBack:
        return HeldBack(github_budget.reserve_text(self._bot.token))

    def _falls_back(
        self, reader: Reader, path: str, status: int, headers: Mapping[str, str], *, bulk: bool
    ) -> bool:
        """Whether a read the App was refused is asked again with the server's token.

        :raises HeldBack: It would be, but only the bot's last calls are left.
        """
        limited = is_rate_limited(status, headers)
        try:
            return github_reader.falls_back(
                reader, self._bot, self._settings.api_url, path, status, limited, bulk=bulk
            )
        except github_reader.BotInReserve:
            raise self._held_back() from None

    @property
    def token(self) -> str:
        """The token whose hourly count this client's answers feed (``github_budget.py``)."""
        return self._settings.token

    async def __aenter__(self) -> GitHubClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self._http.aclose()

    # ── failed reads and moved repositories (2026-12-22) ───────────────

    def _cooldown_key(
        self, path: str, params: Mapping[str, Any] | None, reader: Reader
    ) -> _CooldownKey | None:
        """The key a failure of *path* is kept under; ``None`` for a path that keeps none."""
        if _COOLED_READ.fullmatch(path) is None:
            return None
        api_url, _path, sorted_params, name = _etag_key(
            self._settings.api_url, path, params, reader.name
        )
        return (api_url, name, path.lower(), sorted_params)

    def _cooling(self, key: _CooldownKey | None) -> _Cooldown | None:
        """The failure under *key* while its wait lasts."""
        held = _cooldowns.get(key) if key is not None else None
        return held if held is not None and time.monotonic() < held.until else None

    async def _note_answer(
        self, key: _CooldownKey | None, path: str, response: httpx.Response
    ) -> str:
        """Remember a failed answer (or forget the last one on a 200 or 304) and return the
        sentence for it. A 301 looks the repository's new name up first."""
        status = response.status_code
        named = _COOLED_READ.fullmatch(path)
        old = named[1] if named is not None else None
        if status in (200, 304):
            if key is not None:
                _cooldowns.pop(key, None)
            if old is not None:
                # The name answers for itself, so it is no longer (or not any more) a moved one.
                _moved.pop(self._moved_key(old), None)
            return ""
        message = f"GET {path} answered {_why(response)}"
        if key is None:
            return message
        if status in (301, 308) and old is not None:
            # Never the new name here: this text reaches callers who may only know the old one.
            message = f"{message}: {old} was renamed or moved on GitHub"
            await self._learn_move(old, response.headers.get("location", ""))
        now = time.monotonic()
        held = _cooldowns.get(key)
        failures = held.failures if held is not None else 0
        headers = _rate_headers(response)
        if is_rate_limited(status, headers):
            wait = _rate_wait(headers)
        else:
            # Readers that were in flight together are one failure, not several.
            if held is None or now >= held.until:
                failures += 1
            first = COOLDOWN_SERVER_S if status >= 500 else COOLDOWN_FIRST_S
            wait = min(first * 2 ** min(max(failures - 1, 0), 12), COOLDOWN_MAX_S)
        _cooldowns[key] = _Cooldown(now + wait, failures, status, message, headers)
        _cooldowns.move_to_end(key)
        while len(_cooldowns) > COOLDOWN_MAX_ENTRIES:
            _cooldowns.popitem(last=False)
        return message

    def _moved_key(self, repo: str) -> tuple[str, str, str]:
        return (self._settings.api_url, self._settings.token, repo.lower())

    def moved_name(self, repo: str) -> str | None:
        """The name *repo* goes by now when GitHub said it moved, else ``None``. From memory."""
        return moved_name(self._settings, repo)

    async def _learn_move(self, repo: str, location: str) -> None:
        """Remember the new name of moved *repo*, from GitHub's redirect *location*.
        Only the repository's number is taken from *location*, and only when it is on the
        configured API: the token goes to no other address."""
        held = _moved.get(self._moved_key(repo))
        if held is not None and time.monotonic() - held[0] < MOVED_SHARE_S:
            return  # another reader just looked it up
        api, target = urlsplit(self._settings.api_url), urlsplit(location)
        if (target.scheme, target.netloc) != (api.scheme, api.netloc):
            return
        base = api.path.rstrip("/")
        match = _MOVED_PATH.fullmatch(target.path.removeprefix(base))
        if match is None or not target.path.startswith(base):
            return
        try:
            found = await self._get(f"/repositories/{match[1]}")
        except GitHubError:
            return
        new = found.get("full_name") if isinstance(found, dict) else None
        if not isinstance(new, str) or not _REPO.match(new) or new.lower() == repo.lower():
            return
        _moved[self._moved_key(repo)] = (time.monotonic(), new)
        # GitHub's word on the current name: an older move away from it no longer holds.
        _moved.pop(self._moved_key(new), None)

    async def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        conditional: bool = False,
        remember: bool = False,
        ask_now: bool = False,
        reader: Reader | None = None,
    ) -> Any:
        """GET *path* as JSON; raises :class:`GitHubError` on anything but a 200.

        *conditional* sends the ETag stored from the last 200 (``If-None-Match``)
        and serves that answer's body again on a 304, which GitHub answers only
        when the body is unchanged. Without a stored ETag it is a plain GET.
        *remember* stores a 200's ETag without sending one, so an unconditional
        read still lets the next conditional read answer 304.

        A read of one pull request that failed is not sent again while its wait lasts; the
        same error is raised from memory, for every reader (:data:`COOLDOWN_FIRST_S`).
        *ask_now* is a person's press: it asks GitHub whatever the wait, so an outage that is
        over never refuses the press (2026-12-22).

        *reader* is only passed by the one retry with the server's token after the App was
        refused; every other call lets :meth:`_choose` decide.
        """
        if reader is None:
            reader = await self._choose(path, bulk=conditional, press=ask_now)

        async def with_bot(status: int) -> Any:
            payload = await self._get(
                path,
                params,
                conditional=conditional,
                remember=remember,
                ask_now=ask_now,
                reader=self._bot,
            )
            if status == 404:
                github_reader.pin(self._bot, self._settings.api_url, path)
            return payload

        cooldown_key = self._cooldown_key(path, params, reader)
        cooling = None if ask_now else self._cooling(cooldown_key)
        if cooling is not None:
            if self._falls_back(reader, path, cooling.status, cooling.headers, bulk=conditional):
                return await with_bot(cooling.status)
            raise GitHubError(cooling.message)
        keyed = conditional or remember
        key = _etag_key(self._settings.api_url, path, params, reader.name) if keyed else None
        held = _etags.get(key) if key is not None and conditional else None
        response = await self._ask(reader, path, params, held[0] if held is not None else None)
        failed = await self._note_answer(cooldown_key, path, response)
        if self._falls_back(
            reader, path, response.status_code, response.headers, bulk=conditional
        ):
            return await with_bot(response.status_code)
        if response.status_code == 304 and held is not None and key is not None:
            body = held[1]
            if _etags.get(key) is held:
                _etags.move_to_end(key)
        elif response.status_code != 200:
            refused = GitHubError(failed or f"GET {path} answered {_why(response)}")
            rate = _rate_headers(response)
            if is_rate_limited(response.status_code, rate):
                refused.limited_until = time.time() + _rate_wait(rate)
            raise refused
        else:
            body = response.content
        try:
            payload = json.loads(body)
        except ValueError as exc:
            raise GitHubError(f"GET {path} answered invalid JSON") from exc
        if key is not None and response.status_code == 200:
            etag = response.headers.get("etag")
            if etag:
                _remember_etag(key, etag, body)
            else:
                _forget_etag(key)
        return payload

    async def tag_names(self, repo: str, prefix: str) -> list[str]:
        """Every tag name starting with *prefix*, through the matching-refs call.

        For the Session Dashboard's release row. Unlike ``/tags`` this is every
        match in one answer, not a page in GitHub's own order.
        """
        refs = await self._get(f"/repos/{repo}/git/matching-refs/tags/{quote(prefix)}")
        if not isinstance(refs, list):
            raise GitHubError(f"GET matching-refs for {repo} answered with no list")
        names: list[str] = []
        for ref in refs:
            name = ref.get("ref") if isinstance(ref, dict) else None
            if isinstance(name, str) and name.startswith("refs/tags/"):
                names.append(name.removeprefix("refs/tags/"))
        return names

    async def pull(
        self, repo: str, number: int, *, conditional: bool = True, ask_now: bool = False
    ) -> dict[str, Any]:
        """``GET /repos/{repo}/pulls/{number}``: the one call that carries mergeability.

        Conditional by default; pass ``conditional=False`` to always get GitHub's
        latest 200 (a fresh card read, a write's gate, and the card's retry while
        mergeability is being computed). Either way a 200's ETag is stored. *ask_now* is a
        person's press (:meth:`_get`).
        """
        payload = await self._get(
            f"/repos/{repo}/pulls/{number}",
            conditional=conditional,
            remember=True,
            ask_now=ask_now,
        )
        if not isinstance(payload, dict):
            raise GitHubError(f"GET /repos/{repo}/pulls/{number} answered a non-object")
        return payload

    async def pull_following(
        self, repo: str, number: int, *, conditional: bool = True
    ) -> tuple[str, dict[str, Any]]:
        """:meth:`pull`, read under the repository's new name when it moved: ``(name, pull)``.

        For showing a pull request only. Git mode, the merge approvals and every write read
        with :meth:`pull`, which fails on a moved repository: their rules are kept by
        ``owner/repo``, and a rename must never let one name's rules answer for the other.
        """
        name = self.moved_name(repo) or repo
        try:
            return name, await self.pull(name, number, conditional=conditional)
        except GitHubError:
            new = self.moved_name(repo)
            if new is None or new == name:
                raise
        return new, await self.pull(new, number, conditional=conditional)

    async def open_pulls_between(self, repo: str, head: str, base: str) -> list[dict[str, Any]]:
        """Open pull requests in *repo* from branch *head* (same repository) into *base*."""
        owner = repo.split("/", 1)[0]
        rows = await self._get(
            f"/repos/{repo}/pulls", {"state": "open", "head": f"{owner}:{head}", "base": base}
        )
        if not isinstance(rows, list):
            raise GitHubError(f"GET /repos/{repo}/pulls answered with no list")
        return [row for row in rows if isinstance(row, dict)]

    async def open_pulls_in(
        self, repo: str, *, head: str | None = None, max_pages: int = 5
    ) -> list[dict[str, Any]]:
        """Open pull requests in *repo*, newest first (those from branch *head* of the same
        repository when given). More than *max_pages* of 100 raises, so a long list is never
        read as a short one."""
        params: dict[str, Any] = {
            "state": "open",
            "sort": "created",
            "direction": "desc",
            "per_page": 100,
        }
        if head is not None:
            params["head"] = f"{repo.split('/', 1)[0]}:{head}"
        found: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            rows = await self._get(f"/repos/{repo}/pulls", {**params, "page": page})
            if not isinstance(rows, list):
                raise GitHubError(f"GET /repos/{repo}/pulls answered with no list")
            found.extend(row for row in rows if isinstance(row, dict))
            if len(rows) < 100:
                return found
        raise GitHubError(f"GET /repos/{repo}/pulls has more than {max_pages * 100} open")

    async def pull_commits(self, repo: str, number: int, page: int = 1) -> list[dict[str, Any]]:
        """One page (100, by default the first) of a pull request's commits, oldest first."""
        path = f"/repos/{repo}/pulls/{number}/commits"
        params = {"per_page": 100} | ({"page": page} if page > 1 else {})
        payload = await self._get(path, params)
        if not isinstance(payload, list) or any(not isinstance(r, dict) for r in payload):
            raise GitHubError(f"GET {path} answered malformed commits")
        return payload

    async def pull_if_changed(
        self, repo: str, number: int, etag: str | None, *, follow: bool = False
    ) -> ConditionalPull:
        """``GET /repos/{repo}/pulls/{number}`` with ``If-None-Match`` when *etag* is set.

        For the merge watcher (``merge_watch.py``, 2026-10-21), which asks every
        10 seconds: GitHub answers 304 while nothing changed, and a 304 does not
        count against the token's rate limit. Every status is returned, not
        raised, so the caller can back off on 403 and 429. *follow* reads a moved
        repository under its new name (``moved_to``); without it a move is a 301.

        :raises GitHubError: Only when the request itself failed (network,
            timeout) or a 200 carried no JSON object.

        While a failed read's wait lasts, *follow* (the watcher, every 10 seconds) is
        answered its status again from memory. Without it (the Git mode sweep, every 6
        hours per pull request) only a rate limit is: the sweep drops the record of a pull
        request that is missing, so it must hear that from GitHub now.
        """
        name = (self.moved_name(repo) if follow else None) or repo
        answer = await self._pull_if_changed(name, number, etag, remembered=follow)
        if follow and answer.status in (301, 308):
            new = self.moved_name(repo)
            if new is not None and new != name:
                name = new
                answer = await self._pull_if_changed(new, number, None, remembered=True)
        return replace(answer, moved_to=name) if name != repo else answer

    async def _pull_if_changed(
        self,
        repo: str,
        number: int,
        etag: str | None,
        *,
        remembered: bool,
        reader: Reader | None = None,
    ) -> ConditionalPull:
        path = f"/repos/{repo}/pulls/{number}"
        if reader is None:
            reader = await self._choose(path, bulk=True)

        async def with_bot(status: int) -> ConditionalPull:
            answer = await self._pull_if_changed(
                repo, number, etag, remembered=remembered, reader=self._bot
            )
            if status == 404 and answer.status in (200, 304):
                github_reader.pin(self._bot, self._settings.api_url, path)
            return answer

        key = self._cooldown_key(path, None, reader)
        cooling = self._cooling(key)
        if cooling is not None and self._falls_back(
            reader, path, cooling.status, cooling.headers, bulk=True
        ):
            return await with_bot(cooling.status)
        if cooling is not None:
            headers = dict(cooling.headers)
            limited = is_rate_limited(cooling.status, headers)
            if limited:
                # What is left of the wait, never the whole of it again.
                headers["retry-after"] = str(math.ceil(cooling.until - time.monotonic()))
            if limited or remembered:
                return ConditionalPull(
                    cooling.status, etag, None, headers, account=reader.name, by_app=reader.app
                )
        response = await self._ask(
            reader, path, etag=github_reader.own_etag(reader, etag), poll=True
        )
        await self._note_answer(key, path, response)
        rate = _rate_headers(response)
        if self._falls_back(reader, path, response.status_code, rate, bulk=True):
            return await with_bot(response.status_code)
        fresh = github_reader.tag_etag(reader, response.headers.get("etag"))
        validator = fresh or etag
        if response.status_code != 200:
            return ConditionalPull(
                response.status_code, validator, None, rate, account=reader.name, by_app=reader.app
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise GitHubError(f"GET {path} answered invalid JSON") from exc
        if not isinstance(payload, dict):
            raise GitHubError(f"GET {path} answered a non-object")
        return ConditionalPull(200, fresh, payload, rate, account=reader.name, by_app=reader.app)

    async def reviews(
        self, repo: str, number: int, *, conditional: bool = True, ask_now: bool = False
    ) -> list[dict[str, Any]]:
        """Every review on the pull request, oldest first (GitHub's order)."""
        payload = await self._get(
            f"/repos/{repo}/pulls/{number}/reviews",
            {"per_page": 100},
            conditional=conditional,
            remember=True,
            ask_now=ask_now,
        )
        rows = payload if isinstance(payload, list) else []
        return [row for row in rows if isinstance(row, dict)]

    async def issue_comments(self, repo: str, number: int) -> list[dict[str, Any]]:
        """Read all comment pages, or fail instead of presenting a partial latest report.

        Construct each path locally, never forward credentials to pagination URLs.
        Ten full pages is an explicit failure, even if exactly 1,000 comments exist.
        """
        path = f"/repos/{repo}/issues/{number}/comments"
        rows: list[dict[str, Any]] = []
        for page in range(1, 11):
            payload = await self._get(path, {"per_page": 100, "page": page})
            if not isinstance(payload, list) or any(not isinstance(r, dict) for r in payload):
                raise GitHubError(f"GET {path} answered malformed comments")
            rows.extend(payload)
            if len(payload) < 100:
                return rows
        raise GitHubError("Compliance comments exceed the safe pagination limit; open GitHub.")

    async def pull_files(self, repo: str, number: int) -> list[dict[str, Any]]:
        """Every changed file of a pull request, or fail: GitHub lists at most 3,000 files
        (30 pages of 100), so a full thirtieth page may be a cut-off list and is a failure,
        never a partial answer."""
        path = f"/repos/{repo}/pulls/{number}/files"
        rows: list[dict[str, Any]] = []
        for page in range(1, 31):
            payload = await self._get(path, {"per_page": 100, "page": page})
            if not isinstance(payload, list) or any(not isinstance(r, dict) for r in payload):
                raise GitHubError(f"GET {path} answered malformed files")
            rows.extend(payload)
            if len(payload) < 100:
                return rows
        raise GitHubError("The pull request lists 3,000 files, GitHub's cap; open GitHub.")

    async def issue_events(self, repo: str, number: int) -> list[dict[str, Any]]:
        """Read every page of a pull request's issue events (oldest first), or fail: a partial
        list could hide a force-push. Ten full pages is an explicit failure."""
        path = f"/repos/{repo}/issues/{number}/events"
        rows: list[dict[str, Any]] = []
        for page in range(1, 11):
            payload = await self._get(path, {"per_page": 100, "page": page})
            if not isinstance(payload, list) or any(not isinstance(r, dict) for r in payload):
                raise GitHubError(f"GET {path} answered malformed events")
            rows.extend(payload)
            if len(payload) < 100:
                return rows
        raise GitHubError(f"GET {path} has more than ten pages of events; open GitHub.")

    async def update_branch(self, repo: str, number: int, sha: str) -> UpdateBranchOutcome:
        """Queue one update pinned to the displayed head, without retrying a write."""
        path = f"/repos/{repo}/pulls/{number}/update-branch"
        try:
            response = await self._http.put(path, json={"expected_head_sha": sha})
        except httpx.HTTPError as exc:
            raise GitHubError(
                f"PUT {path} failed: {type(exc).__name__}; the update outcome is unknown. "
                "Refresh the card before trying again."
            ) from exc
        if response.status_code == 202:
            return UpdateBranchOutcome(
                202, True, "Branch update accepted; GitHub is processing it."
            )
        return UpdateBranchOutcome(response.status_code, False, _why(response))

    async def check_runs(
        self, repo: str, sha: str, *, conditional: bool = True, ask_now: bool = False
    ) -> list[dict[str, Any]]:
        """The latest check run per check on *sha* (GitHub's default ``filter=latest``)."""
        payload = await self._get(
            f"/repos/{repo}/commits/{quote(sha, safe='')}/check-runs",
            {"per_page": 100},
            conditional=conditional,
            remember=True,
            ask_now=ask_now,
        )
        runs = payload.get("check_runs") if isinstance(payload, dict) else None
        return [run for run in runs or [] if isinstance(run, dict)]

    async def statuses(
        self, repo: str, sha: str, *, conditional: bool = True, ask_now: bool = False
    ) -> list[dict[str, Any]]:
        """Commit statuses on *sha*, one per context (the combined status's rows)."""
        payload = await self._get(
            f"/repos/{repo}/commits/{quote(sha, safe='')}/status",
            {"per_page": 100},
            conditional=conditional,
            remember=True,
            ask_now=ask_now,
        )
        rows = payload.get("statuses") if isinstance(payload, dict) else None
        return [row for row in rows or [] if isinstance(row, dict)]

    async def compare_status(self, repo: str, base: str, head: str) -> str:
        """GitHub's compare ``status`` of *head* against *base*.

        ``ahead`` or ``identical`` means *head* contains *base*; ``behind`` or
        ``diverged`` means it does not. For the action dock's deploy line
        (``pr_deploy.py``, 2026-10-20).
        """
        path = f"/repos/{repo}/compare/{quote(base, safe='/:')}...{quote(head, safe='/:')}"
        payload = await self._get(path, {"per_page": 1})
        status = payload.get("status") if isinstance(payload, dict) else None
        if not isinstance(status, str):
            raise GitHubError(f"GET {path} answered with no status")
        return status

    async def compare(self, repo: str, base: str, head: str) -> dict[str, Any]:
        """GitHub's whole compare of *head* against *base*: ``status``, ``behind_by`` and
        ``files``, which the first page lists in full up to 300 whatever the page size."""
        path = f"/repos/{repo}/compare/{quote(base, safe='/:')}...{quote(head, safe='/:')}"
        payload = await self._get(path, {"per_page": 1})
        if not isinstance(payload, dict):
            raise GitHubError(f"GET {path} answered no comparison")
        return payload

    async def protected_branches(self, repo: str) -> list[str]:
        """The names of *repo*'s protected branches (the first 100)."""
        path = f"/repos/{repo}/branches"
        payload = await self._get(path, {"protected": "true", "per_page": 100})
        names = [r.get("name") if isinstance(r, dict) else None for r in payload or []]
        if not isinstance(payload, list) or not all(isinstance(n, str) and n for n in names):
            raise GitHubError(f"GET {path} answered malformed branches")
        return [name for name in names if name]

    async def commits_outside(
        self, repo: str, base: str, head: str
    ) -> tuple[int, list[dict[str, Any]]]:
        """How many commits *head* has that *base* lacks, and the first page (100) of them."""
        path = f"/repos/{repo}/compare/{quote(base, safe='/:')}...{quote(head, safe='/:')}"
        payload = await self._get(path, {"per_page": 100})
        found = payload if isinstance(payload, dict) else {}
        total, rows = found.get("total_commits"), found.get("commits")
        if (
            not isinstance(total, int)
            or not isinstance(rows, list)
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise GitHubError(f"GET {path} answered malformed commits")
        return total, rows

    async def branch_exists(self, repo: str, branch: str) -> bool:
        """Whether *branch* exists in *repo* (``GET /repos/{repo}/branches/{branch}``). A 404
        counts as missing only when the repository itself reads (:meth:`repository`), so a
        token that cannot see the repository is never read as "no such branch".

        :raises GitHubError: GitHub could not be read, or answered anything else.
        """
        path = f"/repos/{repo}/branches/{quote(branch, safe='')}"
        response = await self._ask(self._bot, path)
        if response.status_code == 200:
            return True
        if response.status_code != 404:
            raise GitHubError(f"GET {path} answered {_why(response)}")
        await self.repository(repo)
        return False

    async def repository(self, repo: str) -> dict[str, Any]:
        """``GET /repos/{repo}``: the merge methods the repo allows."""
        payload = await self._get(f"/repos/{repo}")
        if not isinstance(payload, dict):
            raise GitHubError(f"GET /repos/{repo} answered a non-object")
        return payload

    async def merge(self, repo: str, number: int, method: MergeMethod, sha: str) -> MergeOutcome:
        """``PUT /repos/{repo}/pulls/{number}/merge`` pinned to *sha*.

        GitHub refuses (409) when the head moved past *sha*, so a commit pushed
        after the card was read is never merged unseen. Any answer is returned,
        not raised: 405, 409 and 422 carry the sentence the card shows.
        """
        path = f"/repos/{repo}/pulls/{number}/merge"
        try:
            response = await self._http.put(path, json={"merge_method": method, "sha": sha})
        except httpx.HTTPError as exc:
            raise GitHubError(f"PUT {path} failed: {type(exc).__name__}") from exc
        try:
            body = response.json()
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        if response.status_code == 200:
            return MergeOutcome(
                status=200,
                merged=bool(body.get("merged", True)),
                sha=body.get("sha") if isinstance(body.get("sha"), str) else None,
                message=_without_token(
                    str(body.get("message") or "Pull Request successfully merged"), response
                ),
            )
        return MergeOutcome(
            status=response.status_code, merged=False, sha=None, message=_why(response)
        )

    async def mark_ready(self, node_id: str) -> None:
        """Mark a draft pull request ready using its REST ``node_id``."""
        path = "/graphql"
        query = (
            "mutation($pullRequestId: ID!) { "
            "markPullRequestReadyForReview(input: {pullRequestId: $pullRequestId}) "
            "{ pullRequest { isDraft } } }"
        )
        try:
            response = await self._http.post(
                path, json={"query": query, "variables": {"pullRequestId": node_id}}
            )
        except httpx.HTTPError as exc:
            raise GitHubError(f"POST {path} failed: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise GitHubError(f"POST {path} answered {_why(response)}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise GitHubError(f"POST {path} answered invalid JSON") from exc
        if not isinstance(payload, dict) or payload.get("errors"):
            raise GitHubError(f"POST {path} answered GraphQL errors")
        data = payload.get("data")
        mutation = data.get("markPullRequestReadyForReview") if isinstance(data, dict) else None
        pull = mutation.get("pullRequest") if isinstance(mutation, dict) else None
        if not isinstance(pull, dict) or pull.get("isDraft") is not False:
            raise GitHubError(f"POST {path} did not confirm a ready pull request")

    async def close_issue(
        self, repo: str, number: int, reason: Literal["completed", "not_planned"], comment: str
    ) -> None:
        """Comment on the issue, then close it with *reason*.

        Needs Issues read and write on the token (added 2026-09-28 for the
        ``complete_task`` tool). An issue already closed is closed again,
        which GitHub accepts; the comment still lands. An empty *comment* posts
        none (the issues Review's Close, 2026-12-18, writes no text).
        """
        base = f"/repos/{repo}/issues/{number}"
        steps: list[tuple[str, str, dict[str, Any]]] = [
            ("PATCH", base, {"state": "closed", "state_reason": reason})
        ]
        if comment:
            steps.insert(0, ("POST", f"{base}/comments", {"body": comment}))
        for method, path, body in steps:
            try:
                response = await self._http.request(method, path, json=body)
            except httpx.HTTPError as exc:
                raise GitHubError(f"{method} {path} failed: {type(exc).__name__}") from exc
            if response.status_code not in (200, 201):
                raise GitHubError(f"{method} {path} answered {_why(response)}")

    async def create_issue(self, repo: str, title: str, body: str) -> str:
        """Open an issue in *repo* and return its ``html_url``.

        Needs Issues write on the token. No labels are sent, so a label missing from the
        repo cannot turn the call into a 422 (added 2026-10-24, the preset reviewer).
        """
        path = f"/repos/{repo}/issues"
        try:
            response = await self._http.post(path, json={"title": title, "body": body})
        except httpx.HTTPError as exc:
            raise GitHubError(f"POST {path} failed: {type(exc).__name__}") from exc
        if response.status_code != 201:
            raise GitHubError(f"POST {path} answered {_why(response, write_issues=True)}")
        url = response.json().get("html_url")
        if not isinstance(url, str) or not url:
            raise GitHubError(f"POST {path} answered no issue url")
        return url

    async def _ci(self, repo: str, sha: str) -> CiState:
        if not sha:
            return "unknown"
        try:
            payload = await self._get(
                f"/repos/{repo}/commits/{quote(sha, safe='')}/check-runs", {"per_page": 100}
            )
        except GitHubError:
            return "unknown"
        runs = payload.get("check_runs") if isinstance(payload, dict) else None
        return ci_state([run for run in runs or [] if isinstance(run, dict)])

    async def issue(self, repo: str, number: int) -> dict[str, Any]:
        """``GET /repos/{repo}/issues/{number}``, never from the ETag cache (an action's read)."""
        payload = await self._get(f"/repos/{repo}/issues/{number}")
        if not isinstance(payload, dict):
            raise GitHubError(f"GET /repos/{repo}/issues/{number} answered a non-object")
        return payload

    async def edit_issue_body(self, repo: str, number: int, body: str) -> None:
        """``PATCH /repos/{repo}/issues/{number}`` with only ``body`` (needs Issues write)."""
        path = f"/repos/{repo}/issues/{number}"
        try:
            response = await self._http.patch(path, json={"body": body})
        except httpx.HTTPError as exc:
            raise GitHubError(f"PATCH {path} failed: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise GitHubError(f"PATCH {path} answered {_why(response, write_issues=True)}")

    async def comment(self, repo: str, number: int, body: str) -> dict[str, Any]:
        """Post one issue comment and return GitHub's comment object (needs Issues write)."""
        path = f"/repos/{repo}/issues/{number}/comments"
        try:
            response = await self._http.post(path, json={"body": body})
        except httpx.HTTPError as exc:
            raise GitHubError(f"POST {path} failed: {type(exc).__name__}") from exc
        if response.status_code != 201:
            raise GitHubError(f"POST {path} answered {_why(response, write_issues=True)}")
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        return payload if isinstance(payload, dict) else {}

    async def workflow_runs(
        self, repo: str, workflow: str, branch: str | None = None
    ) -> list[dict[str, Any]]:
        """The workflow's 20 newest runs, on *branch* only when given (needs Actions read)."""
        path = f"/repos/{repo}/actions/workflows/{workflow}/runs"
        params: dict[str, Any] = {"per_page": 20}
        if branch:
            params["branch"] = branch
        payload = await self._get(path, params)
        runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
        if not isinstance(runs, list):
            raise GitHubError(f"GET {path} answered with no runs list")
        return [run for run in runs if isinstance(run, dict)]

    async def workflow_run(self, repo: str, run_id: int) -> dict[str, Any]:
        """``GET /repos/{repo}/actions/runs/{run_id}``: one run (needs Actions read)."""
        path = f"/repos/{repo}/actions/runs/{int(run_id)}"
        payload = await self._get(path)
        if not isinstance(payload, dict):
            raise GitHubError(f"GET {path} answered a non-object")
        return payload

    async def branch_head(self, repo: str, branch: str) -> str:
        """The commit *branch* points at now (``GET /repos/{repo}/branches/{branch}``)."""
        path = f"/repos/{repo}/branches/{quote(branch, safe='')}"
        payload = await self._get(path)
        sha = (
            ((payload or {}).get("commit") or {}).get("sha") if isinstance(payload, dict) else None
        )
        if not isinstance(sha, str) or not sha:
            raise GitHubError(f"GET {path} answered no commit")
        return sha

    async def rerun_failed_jobs(self, repo: str, run_id: int) -> tuple[int, str]:
        """``POST .../actions/runs/{run_id}/rerun-failed-jobs``: GitHub's status and why.

        201 is started and a 4xx is GitHub refusing; a 5xx is returned as it is and may have
        landed. A failed request (timeout, dropped connection) raises.
        """
        path = f"/repos/{repo}/actions/runs/{int(run_id)}/rerun-failed-jobs"
        try:
            response = await self._http.post(path)
        except httpx.HTTPError as exc:
            raise GitHubError(f"POST {path} failed: {type(exc).__name__}") from exc
        if response.status_code == 201:
            return 201, ""
        hint = (
            "; the token needs Actions: write on that repo"
            if response.status_code in (403, 404)
            else ""
        )
        return response.status_code, f"{_why(response)}{hint}"

    async def dispatch_workflow(
        self, repo: str, workflow: str, ref: str, inputs: Mapping[str, str]
    ) -> tuple[int, str]:
        """``POST .../actions/workflows/{workflow}/dispatches``: GitHub's status and why.

        204 is started and a 4xx is GitHub refusing, so nothing started; a 5xx is returned as
        it is and may have landed. A failed request (timeout, dropped connection) raises.
        """
        path = f"/repos/{repo}/actions/workflows/{workflow}/dispatches"
        try:
            response = await self._http.post(path, json={"ref": ref, "inputs": dict(inputs)})
        except httpx.HTTPError as exc:
            raise GitHubError(f"POST {path} failed: {type(exc).__name__}") from exc
        if response.status_code == 204:
            return 204, ""
        hint = (
            "; the token needs Actions: write on that repo"
            if response.status_code
            in (
                403,
                404,
            )
            else ""
        )
        return response.status_code, f"{_why(response)}{hint}"

    async def token_login(self) -> str:
        """The token's own login from ``GET /user``, whatever ``AE_GITHUB_LOGIN`` says (cached)."""
        key = (self._settings.api_url, self._settings.token)
        if key in _logins:
            return _logins[key]
        payload = await self._get("/user")
        login = payload.get("login") if isinstance(payload, dict) else None
        if not isinstance(login, str) or not login:
            raise GitHubError("GET /user answered without a login")
        _logins[key] = login
        return login

    async def login(self) -> str:
        """``AE_GITHUB_LOGIN``, else the token's own login from ``GET /user``."""
        if self._settings.login:
            return self._settings.login
        return await self.token_login()

    @staticmethod
    def _mine(pull: dict[str, Any], login: str) -> list[str]:
        """Why this pull request is waiting on *login*: authored, review requested, or both."""
        login = login.lower()
        why: list[str] = []
        author = (pull.get("user") or {}).get("login") or ""
        if author.lower() == login:
            why.append("author")
        reviewers = pull.get("requested_reviewers") or []
        if any(((reviewer or {}).get("login") or "").lower() == login for reviewer in reviewers):
            why.append("review_requested")
        return why

    async def open_pulls(self) -> dict[str, Any]:
        """Open pull requests authored by or awaiting a review from the login, with CI state.

        :returns: ``{"login", "repos", "pulls": [...], "errors": [{"repo", "message"}]}``;
            ``pulls`` newest first, capped at :data:`MAX_PULLS`.
        """
        settings = self._settings
        try:
            login = await self.login()
        except GitHubError as exc:
            return {
                "login": "",
                "repos": list(settings.repos),
                "pulls": [],
                "errors": [
                    {
                        "repo": "GitHub",
                        "message": f"could not read the token's own login ({exc}); "
                        "set AE_GITHUB_LOGIN to whose pull requests count",
                    }
                ],
            }

        async def one_repo(repo: str) -> list[dict[str, Any]]:
            rows = await self._get(
                f"/repos/{repo}/pulls",
                {"state": "open", "per_page": 100, "sort": "updated", "direction": "desc"},
            )
            found: list[dict[str, Any]] = []
            for pull in rows if isinstance(rows, list) else []:
                if not isinstance(pull, dict):
                    continue
                why = self._mine(pull, login)
                if why:
                    found.append({"repo": repo, "why": why, "raw": pull})
            return found

        results = await asyncio.gather(
            *(one_repo(repo) for repo in settings.repos), return_exceptions=True
        )
        matches: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        for repo, result in zip(settings.repos, results, strict=True):
            if isinstance(result, GitHubError):
                errors.append({"repo": repo, "message": str(result)})
            elif isinstance(result, BaseException):
                errors.append({"repo": repo, "message": f"{type(result).__name__}"})
            else:
                matches.extend(result)
        matches.sort(key=lambda row: str(row["raw"].get("updated_at") or ""), reverse=True)
        matches = matches[:MAX_PULLS]
        states = await asyncio.gather(
            *(
                self._ci(row["repo"], str((row["raw"].get("head") or {}).get("sha") or ""))
                for row in matches
            )
        )
        pulls = []
        for row, state in zip(matches, states, strict=True):
            raw = row["raw"]
            pulls.append(
                {
                    "repo": row["repo"],
                    "number": raw.get("number"),
                    "title": raw.get("title"),
                    "url": raw.get("html_url"),
                    "author": (raw.get("user") or {}).get("login"),
                    "draft": bool(raw.get("draft")),
                    "updated_at": raw.get("updated_at"),
                    "why": row["why"],
                    "ci": state,
                }
            )
        return {
            "login": login,
            "repos": list(settings.repos),
            "pulls": pulls,
            "errors": errors,
        }


__all__ = [
    "DEFAULT_LOGIN",
    "DEFAULT_REPOS",
    "HOW_TO_ENABLE",
    "MERGE_METHODS",
    "NO_REPOS",
    "ConditionalPull",
    "GitHubClient",
    "GitHubError",
    "GitHubSettings",
    "MergeMethod",
    "MergeOutcome",
    "ci_state",
    "reset_login_cache",
]
