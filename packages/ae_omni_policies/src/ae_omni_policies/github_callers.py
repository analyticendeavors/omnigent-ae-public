"""Who used the bot account's GitHub limit in the last hour (2026-12-23).

On 2026-12-23 the GraphQL calls ran out and nobody could say who had used them. The server
notes each of its own calls under the job that made it (:func:`labelled`, :func:`answered`);
the chats and scripts on the box come from ``gh_calls.py``. ``GET /v1/ae/github-limit`` lists
the biggest few, and the header badge names the first.

Counted from GitHub's answers, so it costs no call. A 304 ("nothing changed") is left out, since
GitHub does not charge it, and so is a call made with the GitHub App, which has a limit of its
own. In memory only, as minutes of the last hour.
"""

from __future__ import annotations

import functools
import threading
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from ae_omni_policies import gh_calls, github_budget

if TYPE_CHECKING:
    from ae_omni_policies import github

#: How many callers the answer lists.
TOP = 5
CARDS = "Server: pull request cards"
MERGE_WATCH = "Server: merge watch"
GIT_MODE = "Server: Git mode sweep"
GIT_CARD = "Server: Git card"
#: A press, a page or a job with no name of its own.
UNNAMED = "Server: other"
SCRIPTS = "Scripts"
#: A chat the caller may not open: its calls count, its title stays hidden.
HIDDEN = "Another chat"

_job: ContextVar[str | None] = ContextVar("ae_github_job", default=None)
_lock = threading.Lock()
#: (token, label, resource) to {minute: calls}.
_minutes: dict[tuple[str, str, str], Counter[int]] = {}


def reset() -> None:
    """Forget every call (tests)."""
    with _lock:
        _minutes.clear()


def labelled[**P, R](
    label: str,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """Name the job whose GitHub calls an async function makes. The outermost name holds, so a
    card the merge watcher reads is the watcher's."""

    def wrap(run: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(run)
        async def named(*args: P.args, **kwargs: P.kwargs) -> R:
            if _job.get() is not None:
                return await run(*args, **kwargs)
            mark = _job.set(label)
            try:
                return await run(*args, **kwargs)
            finally:
                _job.reset(mark)

        return named

    return wrap


def answered(account: str, status: int, headers: Mapping[str, str], *, app: bool = False) -> None:
    """Take in one GitHub answer to *account* (a token, or an App reader's name): its hourly
    count, and for the server's token the job that asked."""
    github_budget.note(account, headers)
    resource = headers.get("x-ratelimit-resource")
    if app or status == 304 or resource not in ("core", "graphql"):
        return
    minute = int(time.time() // 60)
    key = (account, _job.get() or UNNAMED, resource)
    with _lock:
        for old in [k for k, held in _minutes.items() if max(held) <= minute - 60]:
            del _minutes[old]
        held = _minutes.setdefault(key, Counter())
        held[minute] += 1
        for gone in [m for m in held if m <= minute - 60]:
            del held[gone]


def _server_calls(token: str) -> dict[str, Counter[str]]:
    since = int(time.time() // 60) - 60
    found: dict[str, Counter[str]] = {}
    with _lock:
        for (account, label, resource), held in _minutes.items():
            calls = sum(n for minute, n in held.items() if minute > since)
            if account == token and calls:
                found.setdefault(label, Counter())[resource] += calls
    return found


def top(token: str) -> list[tuple[str | None, str, Counter[str]]]:
    """The biggest callers of the last hour: ``(chat id or None, label, calls per counter)``.
    A chat's label is :data:`HIDDEN`; the caller puts its title there when the viewer may open
    it. The biggest of each counter is always listed, whatever the other counter adds up to."""
    rows = [(None, label, calls) for label, calls in _server_calls(token).items()]
    for chat, calls in gh_calls.by_chat().items():
        rows.append((chat, HIDDEN, calls) if chat else (None, SCRIPTS, calls))
    if not rows:
        return []

    def size(row: tuple[str | None, str, Counter[str]]) -> tuple[int, str, str]:
        return -row[2].total(), row[1], row[0] or ""

    rows.sort(key=size)
    firsts = [max(rows, key=lambda row: row[2][counter]) for counter in ("core", "graphql")]
    kept: list[tuple[str | None, str, Counter[str]]] = []
    for row in [*firsts, *rows]:
        if len(kept) < TOP and row not in kept:
            kept.append(row)
    return sorted(kept, key=size)


def graphql_view(settings: github.GitHubSettings) -> dict[str, Any]:
    """The bot's GraphQL count with the ``gh`` commands since GitHub's last word added."""
    return github_budget.view(settings.token, None, "graphql", gh_calls.graphql_since)


def held_back(token: str) -> str | None:
    """Why background GraphQL reads with *token* wait now (the last calls are kept for merges
    and buttons), or ``None`` when they may go on."""
    counted = gh_calls.graphql_since
    if github_budget.pace(token, None, "graphql", counted) != "reserve":
        return None
    return github_budget.reserve_text(token, None, "graphql", counted)


__all__ = [
    "CARDS",
    "GIT_CARD",
    "GIT_MODE",
    "HIDDEN",
    "MERGE_WATCH",
    "SCRIPTS",
    "TOP",
    "UNNAMED",
    "answered",
    "graphql_view",
    "held_back",
    "labelled",
    "reset",
    "top",
]
