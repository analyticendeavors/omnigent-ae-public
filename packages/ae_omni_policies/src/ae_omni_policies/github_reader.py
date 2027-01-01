"""Which account a GitHub read is asked with: the company's GitHub App or the server's token.

Why (2026-12-23): the server and every chat on the box share one bot account
(``AE_GITHUB_TOKEN``) and its 5,000 REST calls an hour, and the server's own reading (pull
request cards, merge watcher, Git mode sweep) took about 2,400 of them. A GitHub App installation
has 5,000 an hour of its own
(https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api), so those reads
move to it. ``github.GitHubClient`` asks this module before every GET; nobody else decides.

======================================  =======  ==================================================
Read (``GitHubClient`` method)          Account  Why
======================================  =======  ==================================================
pull, pull_following, pull_if_changed   App      the bulk of the calls; the answer names no viewer
open_pulls, open_pulls_between, _in     App      a list; "mine" is matched here by login
pull_commits, pull_files, reviews       App      the same rows for every reader
issue_comments, issue_events            App      the same rows for every reader
check_runs, statuses                    App      the same rows for every reader
compare, compare_status,                App      plain Git facts
commits_outside, tag_names
a card's refresh (``?fresh=true``)      App      a new answer, but nothing acts on it
any read with ``ask_now``               bot      a press that acts (merge, approve, update, ready)
any read of an ``app_reads=False`` one  bot      a gate says yes to a merge on the answer
token_login, login (``/user``)          bot      asks who the token is
repository                              bot      ``permissions`` and merge methods differ by reader
issue, workflow_run, workflow_runs      bot      read before an issue edit or a workflow start
branch_head, branch_exists,             bot      read before a workflow start or a Git mode gate
protected_branches
``/repositories/{id}`` (a moved name)   bot      names no owner, and decides which name is asked
every path not listed                   bot      a new read is the bot's until it is added here
every write and every GraphQL call      bot      GitHub shows who did it; merge rules depend on it
======================================  =======  ==================================================

Clients that act on issues (``git_issue_actions``, ``community_draft``) or read for a gate (the
merge checks and look cards in ``router.py``, ``git_mode_created``) are made with
``app_reads=False`` and stay on their own token throughout. What the App read may refuse, delay
or withdraw a merge, never allow one: ``git_mode_pulls.read`` asks again as the bot.

**The App never shows more than the bot could.** It may be installed on a repository the server's
token cannot read, so a kind of read moves to the App only after the server's own token was
answered that kind on that repository, and only for :data:`PROOF_S`; then the token is asked once
more. That costs about one bot call per repository and kind an hour. A refusal to the bot ends it
at once (:func:`heard`). Access taken away with no bot read since stays open to the App for that
hour, or up to :data:`PROOF_MAX_S` while the bot is in its reserve.

**The bot's reserve.** A background read is not sent when it would land on the bot with only the
calls kept for merges and buttons left (:func:`unplanned`, :func:`falls_back`). A press always is.

**Falling back.** No App token: the server's, as before. GitHub answers the App 401, 403 (not a
rate limit) or 404: the same read is asked once more with the server's token, and the bot keeps
that repository and kind for :data:`PIN_S` (after a 404 only when the bot could read it; else the
thing is missing for both). At the App's own limit a bulk read (one sent with an ETag, by a
poll) does not fall back, or it would empty the bot's budget again; any other read does while the
bot has more than its reserve. ``AE_GITHUB_APP_READS=0`` turns all of this off.

In memory only. No token is ever logged, raised or shown by ``repr``.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

import httpx

from ae_omni_policies import github_budget

ENABLED_ENV = "AE_GITHUB_APP_READS"
#: How long the server token's own answer lets the App read that repository and kind.
PROOF_S = 3600.0
#: While the bot is down to its reserve an older answer still counts, up to this age.
PROOF_MAX_S = 6 * 3600.0
#: How long the bot keeps a repository and kind the App was refused.
PIN_S = 3600.0

# Owner and name as GitHub spells them, and no query or fragment: what follows a "?" would be
# cut off the path when the request is built.
_REPO_PATH = re.compile(r"/repos/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/([^?#]+)")
_REPO_NAMED = re.compile(r"/repos/([^/]+)/([^/]+)/")
# What the App may read, below /repos/{owner}/{name}/. Anything else stays with the bot.
_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pull", re.compile(r"pulls/[0-9]+")),
    ("pulls", re.compile(r"pulls")),
    ("commits", re.compile(r"pulls/[0-9]+/commits")),
    ("files", re.compile(r"pulls/[0-9]+/files")),
    ("reviews", re.compile(r"pulls/[0-9]+/reviews")),
    ("comments", re.compile(r"issues/[0-9]+/comments")),
    ("events", re.compile(r"issues/[0-9]+/events")),
    ("checks", re.compile(r"commits/[^/]+/check-runs")),
    ("statuses", re.compile(r"commits/[^/]+/status")),
    ("compare", re.compile(r"compare/.+")),
    ("tags", re.compile(r"git/matching-refs/tags/.*")),
)


@dataclass(frozen=True)
class Reader:
    """Who asks. ``name`` is stable for the account and keys its ETags, waits and count: the
    token itself for the server's, the App's generation and installation for the App's, whose
    token changes every hour. An App reader is made for one read: ``read`` is the
    ``(owner/name, kind)`` it was chosen for, and :func:`guard` lets it make no other."""

    name: str = field(repr=False)
    token: str = field(repr=False)
    app: bool = False
    read: tuple[str, str] | None = None


class NotARead(RuntimeError):
    """A request that is not an allowed read was about to carry the App's token."""


class BotInReserve(Exception):
    """A background read would use one of the bot's last calls, kept for merges and buttons."""


# (API origin, server token, owner/name in lower case, kind) to the monotonic time.
_Key = tuple[str, str, str, str]
_proven: dict[_Key, float] = {}
_pinned: dict[_Key, float] = {}
#: (API origin, owner in lower case) to the App reader's name there, as last used.
_names: dict[tuple[str, str], str] = {}
#: The most entries each of these keeps; the oldest go first.
MAX_KEPT = 2048


def _keep(store: dict[_Key, float], key: _Key, now: float, lasts: float) -> None:
    """Write *key* as the newest entry, and drop what has expired or is past the cap."""
    for old in [k for k, at in store.items() if now - at >= lasts]:
        del store[old]
    store.pop(key, None)
    while len(store) >= MAX_KEPT:
        del store[next(iter(store))]
    store[key] = now


def reset() -> None:
    """Forget every proof and pin (tests, a changed setting)."""
    _proven.clear()
    _pinned.clear()
    _names.clear()


def enabled() -> bool:
    return (os.environ.get(ENABLED_ENV) or "1").strip() != "0"


def kind_of(path: str) -> tuple[str, str] | None:
    """``(owner/name in lower case, kind)`` of a read the App may make, else ``None``."""
    named = _REPO_PATH.fullmatch(path)
    # A dot segment could lead out of the repository the path names.
    if named is None or {".", ".."} & set(path.split("/")):
        return None
    for kind, pattern in _KINDS:
        if pattern.fullmatch(named[3]):
            return f"{named[1]}/{named[2]}".lower(), kind
    return None


def _key(api_url: str, bot: str, path: str) -> _Key | None:
    named = kind_of(path)
    return (api_url, bot, *named) if named is not None else None


def _allowed(key: _Key) -> bool:
    """Whether the App may make this read: the bot could, lately, and the App was not refused."""
    now = time.monotonic()
    pinned = _pinned.get(key)
    if pinned is not None and now - pinned < PIN_S:
        return False
    proven = _proven.get(key)
    if proven is None:
        return False
    age = now - proven
    return age < PROOF_S or (age < PROOF_MAX_S and github_budget.pace(key[1]) == "reserve")


async def choose(
    bot: Reader,
    api_url: str,
    path: str,
    *,
    bulk: bool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Reader:
    """The reader for a GET of *path*: the App's when it may and can, else *bot*. Never raises."""
    key = _key(api_url, bot.token, path)
    if key is None or not bot.token or not enabled() or not _allowed(key):
        return bot
    from ae_omni_policies import github_app  # it imports github, which imports this module

    owner = key[2].partition("/")[0]
    token, _reason = await github_app.token_for_owner(owner, api_url=api_url, transport=transport)
    name = github_app.reader_name(token, owner) if token else None
    if token is None or name is None:
        _names.pop((api_url, owner), None)
        return bot
    _names.pop((api_url, owner), None)
    while len(_names) >= MAX_KEPT:
        del _names[next(iter(_names))]
    _names[(api_url, owner)] = name
    # Known to be empty: do not ask only to be refused, when the bot will be asked anyway.
    if github_budget.view(name)["remaining"] == 0 and _bot_can_help(bot, bulk=bulk):
        return bot
    return Reader(name, token, app=True, read=key[2:])


def _bot_can_help(bot: Reader, *, bulk: bool) -> bool:
    """Whether the bot takes over a read while the App is at its limit."""
    return not bulk and github_budget.pace(bot.token) != "reserve"


def falls_back(
    reader: Reader, bot: Reader, api_url: str, path: str, status: int, limited: bool, *, bulk: bool
) -> bool:
    """Whether the read GitHub answered *reader* with *status* is asked again with *bot*.

    :raises BotInReserve: It would be, but it is a background read and the bot has only its
        reserve left.
    """
    if not reader.app:
        return False
    if limited:
        return _bot_can_help(bot, bulk=bulk)
    held = (bulk or _sparing.get()) and github_budget.pace(bot.token) == "reserve"
    # Nobody finds out now whether the bot is refused too: a kind that keeps no failure in
    # memory is left to the bot, or the App would be asked again at every poll.
    if status in (401, 403) or (status == 404 and held and "/commits/" in path):
        pin(bot, api_url, path)
    if status == 401:
        from ae_omni_policies import github_app

        github_app.forget_token(reader.token)
    if held and status in (401, 403, 404):
        raise BotInReserve
    return status in (401, 403, 404)


def pin(bot: Reader, api_url: str, path: str) -> None:
    """Keep this repository and kind of read with the bot for :data:`PIN_S`."""
    key = _key(api_url, bot.token, path)
    if key is not None:
        _keep(_pinned, key, time.monotonic(), PIN_S)


def heard(reader: Reader, api_url: str, path: str, status: int, *, limited: bool) -> None:
    """Note how GitHub answered the server's own token: a read it was given is open to the App
    too, and a refusal ends what the App may read there.

    A moved or missing repository and a refusal that is no rate limit (*limited*) end every kind
    of read of that repository; a refused token ends all of them."""
    if reader.app or limited:
        return
    if status in (200, 304):
        key = _key(api_url, reader.token, path)
        if key is not None:
            _keep(_proven, key, time.monotonic(), PROOF_MAX_S)
        return
    named = _REPO_NAMED.match(f"{path}/")
    repo = f"{named[1]}/{named[2]}".lower() if named is not None else None
    if status != 401 and (repo is None or status not in (301, 308, 403, 404)):
        return
    for key in list(_proven):
        if key[:2] == (api_url, reader.token) and (status == 401 or key[2] == repo):
            del _proven[key]


def count_key(api_url: str, token: str, repo: str, kind: str = "pull") -> str:
    """The account whose hourly count (``github_budget.py``) a read of this *kind* of *repo* uses
    now: the App's name while it makes that read, else the server *token*. From memory."""
    if not enabled() or not _allowed((api_url, token, repo.lower(), kind)):
        return token
    return _names.get((api_url, repo.lower().partition("/")[0]), token)


#: Set around a background read that was planned with no call of the bot's.
_sparing: ContextVar[bool] = ContextVar("ae_github_sparing_the_bot", default=False)


@contextmanager
def sparing_the_bot(spare: bool = True) -> Iterator[None]:
    """Within it a read that lands on the bot after all (:func:`unplanned`) is sent only while
    the bot has more than its reserve."""
    mark = _sparing.set(spare)
    try:
        yield
    finally:
        _sparing.reset(mark)


def unplanned(reader: Reader, *, poll: bool = False) -> bool:
    """Whether this read must leave the bot's reserve alone: a background read nobody planned on
    the bot, or a *poll* that would cost a call (one with an ETag to send is free while nothing
    changed, and stays as it was)."""
    return not reader.app and enabled() and (poll or _sparing.get())


def app_counts() -> list[dict[str, object]]:
    """The App's hourly count per installation used so far, with no name in it; none while the
    App's reads are switched off."""
    if not enabled():
        return []
    return [github_budget.view(name) for name in sorted(set(_names.values()))]


def tag_etag(reader: Reader, etag: str | None) -> str | None:
    """*etag* as a caller keeps it: the App's carries its reader's name, the bot's is GitHub's
    text as before, so an ETag one account got is never sent with the other."""
    return f"{reader.name} {etag}" if etag and reader.app else etag


def own_etag(reader: Reader, kept: str | None) -> str | None:
    """The ETag to send for a *kept* one (:func:`tag_etag`); ``None`` for another account's."""
    if not kept:
        return None
    if reader.app:
        prefix = f"{reader.name} "
        return kept.removeprefix(prefix) if kept.startswith(prefix) else None
    return None if kept.startswith("app:") else kept


def guard(request: httpx.Request, api_url: str, bot_header: str) -> None:
    """Refuse a request that carries any token but the server's, unless it is the very read its
    App reader was chosen for.

    Runs on every request of the client, on the URL as it is sent: the configured API's scheme,
    host and port, the reader's repository (so an installation of that owner) and its kind of
    read. So neither a write nor a GraphQL call, nor a path that became another one while the
    URL was built, goes out with the App's token whatever the code above it does.

    :raises NotARead: It names the method and path, never a token.
    """
    sent = request.headers.get("authorization")
    if sent == bot_header:
        return
    url, api = request.url, httpx.URL(api_url)
    reader = request.extensions.get("ae_reader")
    base = api.path.rstrip("/")
    raw = url.raw_path.decode("ascii").partition("?")[0]
    if (
        request.method == "GET"
        and isinstance(reader, Reader)
        and reader.app
        and reader.read is not None
        and sent == f"Bearer {reader.token}"
        and (url.scheme, url.host, url.port) == (api.scheme, api.host, api.port)
        and raw.startswith(f"{base}/")
        and not {".", ".."} & set(url.path.split("/"))
        and kind_of(raw.removeprefix(base)) == reader.read
    ):
        return
    raise NotARead(
        f"{request.method} {url.path} may only be sent with the server's own GitHub token"
    )


__all__ = [
    "ENABLED_ENV",
    "PIN_S",
    "PROOF_MAX_S",
    "PROOF_S",
    "BotInReserve",
    "NotARead",
    "Reader",
    "app_counts",
    "choose",
    "count_key",
    "enabled",
    "falls_back",
    "guard",
    "heard",
    "kind_of",
    "own_etag",
    "pin",
    "reset",
    "sparing_the_bot",
    "tag_etag",
    "unplanned",
]
