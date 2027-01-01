"""The Git mode gate's GitHub reads of a pull request (2026-12-11).

``GET /v1/ae/git-mode`` reads the pull request on GitHub before it answers, and any agent can
call it. Three things keep that from burning the token's shared rate limit or answering from a
read that is too old:

1. A short cache per pull request URL (:data:`CACHE_S`, at most :data:`CACHE_MAX` entries; a
   failed read is cached too). A stale head only makes ``ae-merge``'s head-matched merge fail;
   it never widens a mode.
2. Concurrent reads of one URL share one GitHub call, except a ``fresh`` one (2026-12-31): a
   look approval that carried counts only on a read begun for that answer
   (:mod:`.look_carry`), so it skips the cache and any read in flight and spends the budget.
3. A global budget of :data:`MISS_BUDGET` cache misses per :data:`MISS_WINDOW_S`; past it the
   read answers ``over_budget`` and the gate asks (``ask_reason`` ``github``). The scan's
   checks of ``created`` claims (:mod:`.git_mode_created`) spend a budget of their own,
   :data:`SCAN_BUDGET` per window (``budget="scan"``), so neither can starve the other.

Every other fresh read the server makes (the look approval, the card filing, the sweep and the
merge watcher) puts its answer in the cache with :func:`remember`, so the gate never answers
from an older read than the server already holds. The sweep and the watcher read as the GitHub
App where they can; what that account read can turn an ask down, never answer yes (2026-12-23).
Each entry carries its wall-clock read time:
the store never lets an observation older than a look approval void it
(:func:`git_mode.gate_read`'s ``observed_at``).
"""

from __future__ import annotations

import asyncio
import collections
import copy
import time
from collections.abc import Awaitable, Callable
from typing import Any, NamedTuple

CACHE_S = 30.0
CACHE_MAX = 256
MISS_BUDGET = 60
MISS_WINDOW_S = 60.0
#: Cache misses per :data:`MISS_WINDOW_S` for the scan's created-claim checks.
SCAN_BUDGET = 30
#: Cache misses per :data:`MISS_WINDOW_S` for the Merge for me events check (each read is at
#: most ten pages): only a pull request with an otherwise valid owner's yes spends it.
EVENTS_BUDGET = 30

Fetch = Callable[[str], Awaitable[dict[str, Any] | None]]


class PullRead(NamedTuple):
    """One answer: GitHub's pull request (``None`` when it could not be read or the budget was
    spent), the wall-clock time it was read, and whether the budget refused the read."""

    pull: dict[str, Any] | None
    read_at: float | None
    over_budget: bool = False


# url -> (monotonic time stored, wall-clock read time, pull or None, read by the App)
_cache: dict[str, tuple[float, float, dict[str, Any] | None, bool]] = {}
_inflight: dict[str, asyncio.Task[tuple[dict[str, Any] | None, float]]] = {}
_misses: dict[str, collections.deque[float]] = {}


def reset() -> None:
    """Forget every cached read, read in flight and counted miss (tests)."""
    _cache.clear()
    _inflight.clear()
    _misses.clear()


def _limit(budget: str) -> int:
    return {"scan": SCAN_BUDGET, "events": EVENTS_BUDGET}.get(budget, MISS_BUDGET)


def forget_events(url: str) -> None:
    """Drop the cached events of canonical *url* (a new press: the next read is fresh)."""
    _cache.pop(f"events:{url}", None)


async def read_events(url: str, fetch: Fetch) -> PullRead:
    """Canonical *url*'s issue events, shared and cached like :func:`read` (under their own
    key, so a pull read never answers for them) and spending :data:`EVENTS_BUDGET`. *fetch*
    answers ``{"events": [...]}``, or ``None`` when GitHub cannot be read; the answer's
    ``pull`` is that mapping."""
    return await read(f"events:{url}", fetch, budget="events")


def _store(url: str, read_at: float, pull: dict[str, Any] | None, by_app: bool = False) -> None:
    now = time.monotonic()
    held = _cache.get(url)
    if held is not None and held[1] > read_at:
        return  # a newer read is already held
    for old in [u for u, (at, *_) in _cache.items() if now - at >= CACHE_S]:
        del _cache[old]
    _cache.pop(url, None)
    while len(_cache) >= CACHE_MAX:
        del _cache[next(iter(_cache))]
    _cache[url] = (now, read_at, copy.deepcopy(pull), by_app)


def remember(
    url: str, pull: dict[str, Any], read_at: float | None = None, *, by_app: bool = False
) -> None:
    """A fresh read of canonical *url* made elsewhere in the server (*read_at*: when it was
    read, wall clock; now by default): the gate answers from it until it expires, unless it
    already holds a newer one. *by_app*: the GitHub App read it (``github_reader.py``)."""
    _store(url, time.time() if read_at is None else read_at, pull, by_app)


async def read(url: str, fetch: Fetch, *, budget: str = "gate", fresh: bool = False) -> PullRead:
    """Canonical *url*'s pull request from the cache, from a read already in flight, or from
    *fetch* (which answers ``None`` when GitHub cannot be read) while *budget* lasts
    (``gate``: :data:`MISS_BUDGET`; ``scan``: :data:`SCAN_BUDGET`). *fresh*: from *fetch* only.

    An open pull request the App read is no answer here: it may refuse (closed, merged), but a
    yes needs a state and head the server's own account just read, so *fetch* is asked."""
    now = time.monotonic()
    held = None if fresh else _cache.get(url)
    unproven = held is not None and held[3] and (held[2] or {}).get("state") == "open"
    if held is not None and now - held[0] < CACHE_S and not unproven:
        return PullRead(copy.deepcopy(held[2]), held[1])
    task = None if fresh else _inflight.get(url)
    if task is None:
        spent = _misses.setdefault(budget, collections.deque())
        while spent and now - spent[0] >= MISS_WINDOW_S:
            spent.popleft()
        if len(spent) >= _limit(budget):
            return PullRead(None, None, over_budget=True)
        spent.append(now)
        read_at = time.time()

        async def one() -> tuple[dict[str, Any] | None, float]:
            try:
                pull = await fetch(url)
            except Exception:  # noqa: BLE001 (any failure is an unread pull request: ask)
                pull = None
            _store(url, read_at, pull)
            return pull, read_at

        task = asyncio.ensure_future(one())
        _inflight[url] = task

        def forget(done: asyncio.Task[Any]) -> None:
            if _inflight.get(url) is done:
                del _inflight[url]

        task.add_done_callback(forget)
    pull, read_at = await asyncio.shield(task)
    return PullRead(copy.deepcopy(pull), read_at)


__all__ = [
    "CACHE_MAX",
    "CACHE_S",
    "EVENTS_BUDGET",
    "MISS_BUDGET",
    "MISS_WINDOW_S",
    "SCAN_BUDGET",
    "PullRead",
    "forget_events",
    "read",
    "read_events",
    "remember",
    "reset",
]
