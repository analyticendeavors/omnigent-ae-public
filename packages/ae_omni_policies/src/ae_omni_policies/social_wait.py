"""What a store needs so a box worker can hold one request open for work (2026-12-22).

Both Social stores use it: the comments inbox (:mod:`.social_comments`) since 2026-12-15 and the
draft requests (:mod:`.social`) since 2026-12-22. ``social_comments.wait_for_job`` does the wait.

A wait holds no lock while it sleeps. It registers an event here and every ``mutate`` sets it
after the save, so queued work wakes a waiter at once. The server is one process (``omnigent
server`` runs one uvicorn with no ``workers``), so this in-process wake-up sees every change;
the wait also re-reads the store every few seconds as a safety net.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
from datetime import datetime, timedelta

LIVE_FOR = timedelta(seconds=90)
"""A worker counts as live when it asked for work within this long."""


class Wakeable:
    """The waiters of one store, and when its worker last asked for work (memory only)."""

    def __init__(self) -> None:
        self._wake_lock = threading.Lock()
        self._waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        self._live_at: datetime | None = None

    def add_waiter(self, loop: asyncio.AbstractEventLoop, event: asyncio.Event) -> None:
        with self._wake_lock:
            self._waiters.add((loop, event))

    def remove_waiter(self, loop: asyncio.AbstractEventLoop, event: asyncio.Event) -> None:
        with self._wake_lock:
            self._waiters.discard((loop, event))

    def _wake(self) -> None:
        with self._wake_lock:
            waiters = list(self._waiters)
        for loop, event in waiters:
            with contextlib.suppress(RuntimeError):  # that loop already closed
                loop.call_soon_threadsafe(event.set)

    def touch_live(self, now: datetime) -> None:
        """The worker asked for work: the screen shows it as live."""
        self._live_at = now

    def is_live(self, now: datetime) -> bool:
        return self._live_at is not None and timedelta(0) <= now - self._live_at <= LIVE_FOR
