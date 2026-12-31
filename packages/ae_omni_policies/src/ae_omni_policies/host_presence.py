"""How long the box host has been gone, as this server process saw it (2026-12-23).

Needs you listed the box host only when its sign-in was rejected or a reconnect failed
(:mod:`ae_omni_policies.host_relink`). A host that was simply gone (the box off, the service
stopped, the network down) showed on the Box tab alone. This module looks at the host every
:data:`LOOK_EVERY_S` seconds, and :func:`ae_omni_policies.attention.read_host` lists a card once
the host has been offline for :data:`OFFLINE_AFTER_S`.

The clock starts when this process first sees the host offline and lives in memory. So a restart
of the server or a deploy, which takes the host's connection down for a moment, raises nothing.

"Not known" is an answer of its own: the store failed, no host is registered, or more than one
host could be the box (``AE_RESUME_HOST`` names it then). It never raises a card, and it takes a
card down only once nothing has been known for :data:`OFFLINE_AFTER_S`. A store that cannot be
read makes the page say the host could not be read instead of repeating an old answer.

The box is picked per admin from that admin's own hosts (the tile asks ``/v1/hosts`` as the
viewing admin), or the single user's where the server has no sign-in. So two admins with a host
of the same name never hide each other's outage.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, FastAPI
from omnigent.server.auth import RESERVED_USER_LOCAL
from omnigent.stores.host_store import host_is_live

from ae_omni_policies import host_relink

_logger = logging.getLogger(__name__)

#: The same variable ``router.RESUME_HOST_ENV`` names (importing the router here is a cycle).
RESUME_HOST_ENV = "AE_RESUME_HOST"
LOOK_EVERY_S = 30.0
#: Offline this long, seen by this process, is a card.
OFFLINE_AFTER_S = 300.0
#: An answer older than this is not known: the loop is stuck or gone.
STALE_S = 3 * LOOK_EVERY_S


@dataclass(frozen=True)
class Presence:
    """What is known of the box host now."""

    #: "offline" is a host that is gone, however long; "unknown" is neither.
    state: str = "unknown"
    #: Offline long enough for a card. It can outlive one missed look (``state`` "unknown").
    down: bool = False
    #: When the host was last seen, epoch seconds.
    last_seen: int | None = None
    #: The hosts could not be read, as opposed to there being none to pick.
    failed: bool = False


class Watch:
    """The looks at one admin's box. *clock* counts seconds and never goes back."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._started_at = clock()
        self._state = "unknown"
        self._failed = False
        #: The last good read of the store, and the last one that also picked a host.
        self._read_at: float | None = None
        self._answered_at: float | None = None
        self._offline_since: float | None = None
        self._down = False
        self._last_seen: int | None = None

    def _silent_for(self) -> float:
        return float("inf") if self._answered_at is None else self._clock() - self._answered_at

    def note(
        self, online: bool | None, *, last_seen: int | None = None, failed: bool = False
    ) -> None:
        """One look: online, offline, or ``None`` for not known."""
        silent = self._silent_for()
        now = self._clock()
        self._failed = failed
        if not failed:
            self._read_at = now
        if online is None:
            self._state = "unknown"
            return
        if online:
            self._state, self._offline_since, self._down = "online", None, False
        else:
            # Count again after a long silence, or when the host was seen since the last look
            # (a reconnect between two looks): it may have been back in between.
            seen_again = (
                last_seen is not None
                and self._last_seen is not None
                and last_seen > self._last_seen
            )
            if self._offline_since is None or silent >= OFFLINE_AFTER_S or seen_again:
                self._offline_since, self._down = now, False
            self._state = "offline"
            self._down = now - self._offline_since >= OFFLINE_AFTER_S
        self._answered_at, self._last_seen = now, last_seen

    def presence(self) -> Presence:
        silent = self._silent_for()
        read_at = self._started_at if self._read_at is None else self._read_at
        return Presence(
            state=self._state if silent <= STALE_S else "unknown",
            down=self._down and silent < OFFLINE_AFTER_S,
            last_seen=self._last_seen,
            # A loop that stopped reading, or never read at all, is a failure too.
            failed=self._failed or self._clock() - read_at > STALE_S,
        )


class Watches:
    """One :class:`Watch` per admin who has had a box, and one for the reads themselves."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._reads = Watch(clock)
        self._by_owner: dict[str, Watch] = {}

    def failed(self) -> None:
        for watch_ in (self._reads, *self._by_owner.values()):
            watch_.note(None, failed=True)

    def looked(self, found: dict[str, Any | None], now: int | None = None) -> None:
        """A good read: each owner's box row, or ``None`` where it cannot be told."""
        self._reads.note(None)
        self._by_owner = {o: w for o, w in self._by_owner.items() if o in found}
        for owner, host in found.items():
            if host is not None:
                seen = self._by_owner.setdefault(owner, Watch(self._clock))
                seen.note(host_is_live(host, now), last_seen=host.updated_at)
            elif owner in self._by_owner:
                self._by_owner[owner].note(None)

    def presence(self, login: str | None = None) -> Presence:
        """*login*'s own box; with no login, every admin's box together (the cleanup)."""
        if login is not None or not self._by_owner:
            return self._by_owner.get(login or "", self._reads).presence()
        each = [watch_.presence() for watch_ in self._by_owner.values()]
        down = next((one for one in each if one.down), None)
        states = {one.state for one in each}
        # One box not known leaves the lot not known: an absent card is then not believed.
        if "unknown" in states:
            state = "unknown"
        else:
            state = "offline" if "offline" in states else "online"
        return Presence(
            state=state,
            down=down is not None,
            last_seen=down.last_seen if down is not None else None,
            failed=any(one.failed for one in each),
        )


_watches = Watches()


def watch() -> Watches:
    return _watches


def reset(replacement: Watches | None = None) -> None:
    """Start over, as a restart of the server does (tests)."""
    global _watches
    _watches = replacement or Watches()


def _owners() -> list[str]:
    """The admins, or the reserved single user where nobody signs in."""
    from omnigent.runtime import get_conversation_store
    from omnigent.stores.permission_store.sqlalchemy_store import SqlAlchemyPermissionStore

    # The permission store lives in the server's main database (as merge_watch.OwnerIdentity).
    store = SqlAlchemyPermissionStore(get_conversation_store().storage_location)
    return [user.id for user in store.list_users() if user.is_admin] or [RESERVED_USER_LOCAL]


def pick(host_store: Any, owner: str, wanted: str | None, now: int | None = None) -> Any | None:
    """*owner*'s box row, or ``None`` when it cannot be told which one that is."""
    rows = {host.host_id: host for host in host_store.list_hosts(owner)}
    listed = [
        {
            "host_id": host.host_id,
            "name": host.name,
            "status": "online" if host_is_live(host, now) else "offline",
            "sandbox_provider": host.sandbox_provider,
        }
        # The most recently seen first: of two rows with one name, the living one.
        for host in sorted(rows.values(), key=lambda host: host.updated_at, reverse=True)
    ]
    # Unlike a Resume, which may take the only one online, an unnamed box among several hosts
    # cannot be told apart once it is the one that went away.
    if not wanted and len(host_relink.real_hosts(listed)) > 1:
        return None
    found = host_relink.pick_host(listed, wanted)
    return rows[found["host_id"]] if found else None


def look(
    host_store: Any, owners: Callable[[], list[str]] = _owners, now: int | None = None
) -> None:
    """One look at the store; a failure is "not known" and logged by its type alone."""
    try:
        wanted = (os.environ.get(RESUME_HOST_ENV) or "").strip() or None
        found = (
            {owner: pick(host_store, owner, wanted, now) for owner in owners()}
            if host_store is not None
            else {}
        )
    except Exception as exc:  # noqa: BLE001 (a store that fails is an answer: not known)
        _logger.warning("host presence: the hosts could not be read (%s)", type(exc).__name__)
        _watches.failed()
        return
    _watches.looked(found, now)


async def _loop(app: FastAPI) -> None:
    while True:
        await asyncio.to_thread(look, getattr(app.state, "host_store", None))
        await asyncio.sleep(LOOK_EVERY_S)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Look at the host beside the server, from a clean start."""
    reset()
    task = asyncio.get_running_loop().create_task(_loop(app), name="ae-host-presence")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


#: No routes; included for its lifespan (see ``router.DEBUG_ROUTERS``).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = [
    "Presence",
    "Watch",
    "Watches",
    "lifespan_router",
    "look",
    "pick",
    "reset",
    "watch",
]
