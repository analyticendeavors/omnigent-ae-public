"""The check-in sweep: dead "AE orchestrator check-in" rows delete themselves.

Added 2026-12-09. Each chat owns one scheduled-task row named
:data:`schedules.CHECKIN_NAME`. A chat's own stop and a lead hand-off delete theirs
(PR 797), but a row whose chat was deleted, archived, or whose ``UNTIL`` passed was only
ever paused by the relay, so they piled up in the Automations list (ten were removed by
hand on 2026-12-09). A sweep every :data:`SWEEP_INTERVAL_S` deletes them through the
server's own ``DELETE /v1/scheduled-tasks/{id}`` route, as the row's owner. Off with
``AE_CHECKIN_SWEEP=0``.

Only a row whose name :func:`schedules.is_checkin_name` accepts is ever read, and the target chat
comes from the relay's own :func:`parse_checkin`. Rules, first match wins:

* R1 expired: active, ``UNTIL`` more than 15 minutes ago and no fire left in the rrule.
* R2 chat deleted: the named chat is gone; last write more than 10 minutes ago, any state.
* R3 archived, no live hand-off: paused, row and chat untouched for 24 hours.
* R4 duplicate after hand-off: the chat is archived, its hand-off reaches a live chat, and
  another active row of the same user already names that live chat.
* R5 malformed: check-in shaped but names no chat (or two): paused, untouched for 24 hours.
* R6 named like a check-in but not shaped like one, and R7 a live chat, are left alone.

A hand-off chain that hits the relay's hop limit, or any store read error, skips the row.
Right before each delete the row and the chat are read again and the rule is decided
again; a change aborts it. At most :data:`MAX_DELETES` rows go per pass. There is no state
file; one process sweeps (``/data/ae-checkin-sweep.lock``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, FastAPI

from ae_omni_policies import auto_archive, merge_watch, schedules

_logger = logging.getLogger(__name__)

ENABLED_ENV = "AE_CHECKIN_SWEEP"
SWEEP_INTERVAL_S = 600.0
MAX_DELETES = 20
MAX_FAILURES = 3
EXPIRED_GRACE_S = 15 * 60
DELETED_CHAT_GRACE_S = 10 * 60
IDLE_S = 24 * 3600
LOCK_PATH = Path("/data/ae-checkin-sweep.lock")

_UNTIL_RE = re.compile(r"(?:^|[:;])UNTIL=(\d{8}T\d{6}Z)(?:;|$)")
_HANDOFF_LABEL = "ae.handoff_to"
_HANDOFF_HOPS = 5

#: ``(status code or None when the call failed)`` for one DELETE of a row.
Delete = Callable[[Any], Awaitable[int | None]]


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the sweep runs (default on; ``0``, ``false``, ``off``, ``no`` turn it off)."""
    value = (environ if environ is not None else os.environ).get(ENABLED_ENV, "")
    return value.strip().lower() not in {"0", "false", "off", "no"}


def walk(store: Any, session_id: str) -> tuple[str, str, list[Any]]:
    """Follow ``ae.handoff_to`` exactly as the relay's ``_live_target`` does.

    :returns: ``(kind, last session id, conversations visited)``. *kind* is ``live`` (the last
        conversation is not archived), ``archived`` (it is), ``missing`` (a hop names a chat
        that does not exist; the last id is that chat) or ``hops`` (the relay's hop limit hit).
    """
    seen = {session_id}
    current = session_id
    visited: list[Any] = []
    for _ in range(_HANDOFF_HOPS):
        conv = store.get_conversation(current)
        if conv is None:
            return "missing", current, visited
        visited.append(conv)
        held = getattr(conv, "labels", None)
        nxt = str(held.get(_HANDOFF_LABEL) or "").strip() if isinstance(held, dict) else ""
        if not nxt or nxt in seen:
            return ("archived" if getattr(conv, "archived", False) else "live"), current, visited
        seen.add(nxt)
        current = nxt
    return "hops", current, visited


def _last_write(row: Any) -> float:
    return float(max(row.updated_at or 0, row.last_run_at or 0, row.created_at or 0))


def _chat_updated(convs: list[Any]) -> float:
    return float(max((getattr(c, "updated_at", 0) or 0 for c in convs), default=0))


def can_fire(row: Any, now: float) -> bool:
    """Whether the row's rrule still has a fire after *now* (no grace: a replacement must work)."""
    from omnigent.server.scheduled.rrule import get_next_fire_time

    after = datetime.fromtimestamp(now, UTC)
    return get_next_fire_time(row.rrule, after, ZoneInfo(row.timezone)) is not None


def expired(row: Any, now: float) -> bool:
    """Active, ``UNTIL`` more than 15 minutes ago, and the rrule has no fire left."""
    from omnigent.server.scheduled.rrule import get_next_fire_time

    if row.state != "active":
        return False
    found = _UNTIL_RE.search(row.rrule or "")
    if found is None:
        return False
    until = datetime.strptime(found.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).timestamp()
    if now - until <= EXPIRED_GRACE_S:
        return False
    after = datetime.fromtimestamp(now, UTC)
    return get_next_fire_time(row.rrule, after, ZoneInfo(row.timezone)) is None


def decide(row: Any, rows: list[Any], chats: Any, now: float) -> tuple[str, str] | None:
    """``(rule, target session id)`` when *row* is dead, else ``None`` (keep or skip).

    Reads the chat store; any read error propagates and the caller skips the row.
    """
    from omnigent.server.scheduled.checkin_relay import _CHECKIN_SHAPED, parse_checkin

    if not schedules.is_checkin_name(row.name) or not _CHECKIN_SHAPED.match(row.prompt or ""):
        return None  # R6
    if expired(row, now):
        return "R1", ""
    stale = now - _last_write(row)
    parsed = parse_checkin(row.prompt)
    if parsed is None:
        if row.state == "paused" and stale > IDLE_S:
            return "R5", ""
        return None
    session_id = parsed[0]
    kind, last, visited = walk(chats, session_id)
    if kind == "hops":
        return None
    if kind == "missing" and not visited:
        return ("R2", session_id) if stale > DELETED_CHAT_GRACE_S else None
    if kind == "live":
        if not getattr(visited[0], "archived", False):
            return None  # R7
        for other in rows:
            if other.id == row.id or other.user_id != row.user_id or other.state != "active":
                continue
            if not schedules.is_checkin_name(other.name) or other.prompt == row.prompt:
                continue
            theirs = parse_checkin(other.prompt or "")
            if theirs is not None and theirs[0] == last and can_fire(other, now):
                return "R4", last
        return None
    # archived, or a hand-off chain that ends at a deleted chat: no live hand-off (R3).
    # Only when the owner chat itself is archived: a live chat with a stale hand-off keeps its row.
    if not getattr(visited[0], "archived", False):
        return None
    if (
        row.state == "paused"
        and stale > IDLE_S
        and now - min(_chat_updated(visited), now) > IDLE_S
    ):
        return "R3", last
    return None


class Sweeper:
    """One sweep per :meth:`sweep`; :meth:`run` repeats it."""

    def __init__(
        self,
        *,
        tasks: Any,
        chats: Any,
        delete: Delete,
        clock: Callable[[], float] = time.time,
        lock: auto_archive.SweepLock | None = None,
        workspace: Callable[[], int] | None = None,
    ) -> None:
        self._tasks = tasks
        self._chats = chats
        self._delete = delete
        self._clock = clock
        self._lock = lock
        self._workspace = workspace or _workspace_id
        self._failures: dict[str, int] = {}

    async def _fresh(self, row: Any, rule: str, target: str) -> bool:
        """Read the row and the chat again; true only when nothing moved and the rule holds."""
        again = await asyncio.to_thread(self._tasks.get, row.id)
        if again is None or any(
            getattr(again, field) != getattr(row, field)
            for field in ("updated_at", "last_run_at", "state", "rrule", "prompt")
        ):
            return False
        rows = await asyncio.to_thread(self._tasks.list)
        verdict = await asyncio.to_thread(decide, again, rows, self._chats, self._clock())
        return verdict == (rule, target)

    async def sweep(self) -> list[str]:
        """Delete every dead row (at most :data:`MAX_DELETES` delete calls); returns the ids."""
        if self._lock is not None and not self._lock.acquire():
            return []
        if self._workspace() != 0:
            _logger.info("checkin-sweep: workspace is not 0; this pass is skipped")
            return []
        now = self._clock()
        rows = await asyncio.to_thread(self._tasks.list)
        deleted: list[str] = []
        attempts = 0
        for row in rows:
            if attempts >= MAX_DELETES:
                break
            if (
                not schedules.is_checkin_name(row.name)
                or self._failures.get(row.id, 0) >= MAX_FAILURES
            ):
                continue
            try:
                verdict = await asyncio.to_thread(decide, row, rows, self._chats, now)
                if verdict is None:
                    continue
                rule, target = verdict
                if rule == "R5":
                    _logger.warning(
                        "checkin-sweep: malformed check-in %s owner=%s prompt=%r",
                        row.id,
                        row.user_id,
                        (row.prompt or "")[:120],
                    )
                if not await self._fresh(row, rule, target):
                    continue
                attempts += 1
                status = await self._delete(row)
            except asyncio.CancelledError:
                raise
            except Exception:
                _logger.exception("checkin-sweep: could not process %s", row.id)
                continue
            if status == 200:
                self._failures.pop(row.id, None)
                deleted.append(row.id)
                _logger.info(
                    "checkin-sweep: deleted %s (%s) owner=%s target=%s",
                    row.id,
                    rule,
                    row.user_id,
                    target,
                )
                continue
            if status == 404:
                try:
                    gone = await asyncio.to_thread(self._tasks.get, row.id) is None
                except Exception:
                    _logger.exception("checkin-sweep: could not re-read %s after a 404", row.id)
                    gone = False
                if gone:
                    self._failures.pop(row.id, None)  # already gone (a stop or a hand-off won)
                    continue
            count = self._failures.get(row.id, 0) + 1
            self._failures[row.id] = count
            if count >= MAX_FAILURES:
                _logger.warning(
                    "checkin-sweep: %s not deleted after %d tries (last status %s); giving up",
                    row.id,
                    count,
                    status,
                )
        return deleted

    async def run(self) -> None:
        try:
            while True:
                try:
                    await self.sweep()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    _logger.exception("checkin-sweep: sweep failed")
                await asyncio.sleep(SWEEP_INTERVAL_S)
        finally:
            if self._lock is not None:
                self._lock.release()


def _workspace_id() -> int:
    from omnigent.db.db_models import current_workspace_id

    return current_workspace_id()


async def delete_live(app: FastAPI, identity: merge_watch.OwnerIdentity, row: Any) -> int | None:
    """``DELETE /v1/scheduled-tasks/{id}``, in process, as the row's owner."""
    headers = await identity.headers_for_user(row.user_id)
    if headers is None:
        _logger.warning("checkin-sweep: cannot act as %s for %s", row.user_id, row.id)
        return None
    try:
        response = await merge_watch._call(app, "DELETE", f"/v1/scheduled-tasks/{row.id}", headers)
    except httpx.HTTPError as exc:
        _logger.warning("checkin-sweep: deleting %s failed: %r", row.id, exc)
        return None
    return response.status_code


def start(app: FastAPI) -> asyncio.Task[None] | None:
    """Start the sweep on the running loop, or ``None`` when it is off or cannot start."""
    if not enabled():
        _logger.info("checkin-sweep off (%s=0)", ENABLED_ENV)
        return None
    try:
        from omnigent.runtime import get_conversation_store
        from omnigent.stores.scheduled_task_store.sqlalchemy_store import (
            SqlAlchemyScheduledTaskStore,
        )

        chats = get_conversation_store()
        # Same database as the conversation store; the engine is cached per URI, so shared.
        tasks = SqlAlchemyScheduledTaskStore(chats.storage_location)
        sweeper = Sweeper(
            tasks=tasks,
            chats=chats,
            delete=partial(delete_live, app, merge_watch.OwnerIdentity()),
            lock=auto_archive.SweepLock(LOCK_PATH),
        )
        return asyncio.get_running_loop().create_task(sweeper.run(), name="ae-checkin-sweep")
    except Exception:
        # Must never stop the server starting; the sweep stays off until a restart.
        _logger.exception("checkin-sweep: could not start; the sweep is off until a restart")
        return None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the sweep for the life of the server."""
    task = start(app)
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = ["Sweeper", "enabled", "lifespan_router", "walk"]
