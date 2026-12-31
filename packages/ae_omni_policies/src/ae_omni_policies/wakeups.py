"""One-time wake-ups held by the server (2026-12-15).

Why: a chat that wanted to look again at a set time used a timer inside its own process
(``ScheduleWakeup``). The owner could not see it, and Cancel in the rail could not stop it. The
owner chose (vote B, 2026-12-15) that the server holds these: a chat sets one with the
``schedule_wakeup`` tool, the rail lists it with a Cancel that really stops it, and this module
posts one fixed line into the chat when its time comes.

State: its own locked JSON file (``/data/ae-wakeups.json``, :data:`STATE_FILE_ENV` overrides it,
empty means memory only), ``{"wakeups": {id: record}, "creates": {session_id: [epoch, ...]}}``.
Rollback is deleting that one file.

A record is ``pending`` until its time, then ``posting`` (written BEFORE the post), then ``fired``
or ``failed``; ``cancelled`` when the owner or the chat stops it first. A record never goes back
to ``pending``: one still ``posting`` when the server starts becomes ``failed`` (it may have
reached the chat), so no wake-up is ever posted twice. Settled records stay
:data:`SETTLED_KEEP_S` for the rail and the progress view, then are purged.

The loop ticks every :data:`TICK_S` while any record is pending and otherwise sleeps until a
route sets one (or a :data:`SAFETY_TICK_S` purge tick). A due record follows ``ae.handoff_to``
to the live lead, fails when the chat is gone, archived, closed or a master chat set Off, waits
while the chat is busy (posted anyway after :data:`BUSY_GRACE_S`, the events route queues it
behind the turn), and posts once the chat reads idle on two ticks in a row.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import os
import time
import unicodedata
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, FastAPI

from ae_omni_policies import card_markers, compact_queue, merge_watch, preset_runs
from ae_omni_policies.continuation import WAKEUP_NOTE_CAP, WAKEUP_PREFIX, is_system_continuation

_logger = logging.getLogger(__name__)

ENABLED_ENV = "AE_WAKEUPS"
STATE_FILE_ENV = "AE_WAKEUPS_STATE_FILE"
STATE_FILE_NAME = "ae-wakeups.json"

TICK_S = 15.0
SAFETY_TICK_S = 15 * 60.0
MIN_LEAD_S = 60.0
MAX_AHEAD_S = 30 * 86400.0
NOTE_CAP = WAKEUP_NOTE_CAP
MAX_PENDING_PER_CHAT = 5
MAX_PENDING_TOTAL = 500
MAX_CREATES_PER_CHAT_PER_DAY = 48
DAY_S = 86400.0
SETTLED_KEEP_S = 86400.0
BUSY_GRACE_S = 30 * 60.0
#: Posted this long after its time because the server was down: the line says so.
LATE_S = 5 * 60.0

STATES = ("pending", "posting", "fired", "cancelled", "failed")
OPEN = ("pending", "posting")
NOTHING = "Nothing was scheduled."
RESTARTED = "the server restarted while posting it; it may have reached the chat"
LATE_SUFFIX = " Sent late: the server was down at that time."

#: The chat's read, as ``"idle"``, ``"busy"`` or ``"skip"`` (archived or failed); ``None`` unknown.
IdleRead = Callable[[str], str | None]
#: Where a due record goes: ``(target session id, None)`` or ``(None, why it cannot fire)``.
Route = Callable[[dict[str, Any]], tuple[str | None, str | None]]


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    env = environ if environ is not None else os.environ
    return (env.get(ENABLED_ENV) or "1").strip() != "0"


class WakeupRefused(ValueError):
    """A wake-up was not set; :attr:`status` is the route's answer (422, 409 or 429)."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# State


_warned_invalid = False
_warned_unsaved = False


def _valid(key: Any, rec: Any) -> bool:
    return (
        isinstance(rec, dict)
        and isinstance(rec.get("id"), str)
        and rec.get("id") == key
        and isinstance(rec.get("session_id"), str)
        and bool(rec.get("session_id"))
        and isinstance(rec.get("at"), (int, float))
        and not isinstance(rec.get("at"), bool)
        and math.isfinite(rec.get("at"))
        and rec.get("state") in STATES
        and isinstance(rec.get("at_iso"), str)
        and bool(rec.get("at_iso"))
        and isinstance(rec.get("note"), str)
        and bool(rec.get("note"))
    )


def _stamp(value: Any) -> float | None:
    """*value* as a finite epoch time, else ``None`` (a string or a flag is a bad stamp)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _coerce(rec: dict[str, Any]) -> None:
    """Make the fields the loop does arithmetic on safe: a bad stamp becomes ``None``, an
    owner or hand-off id that is not text becomes ``None``."""
    for key in ("settled_at", "posting_at", "created_at"):
        rec[key] = _stamp(rec.get(key))
    for key in ("owner", "moved_from"):
        if not isinstance(rec.get(key), str):
            rec[key] = None


class WakeupsState(preset_runs.StateFile):
    """``{"wakeups": {id: record}, "creates": {session_id: [epoch, ...]}}``, locked and saved
    like the preset run state. A record missing its id, chat, time, ``at_iso`` or note, or with
    an unknown state, is dropped on read (logged once); bad stamps are cleared and a ``creates``
    entry that is not a list of times becomes empty."""

    def saved(self) -> bool:
        """Whether the last write reached the disk (always true for a memory-only state)."""
        return self.path is None or not self._disk_behind

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"wakeups": {}, "creates": {}}

    def _clean(self, data: dict[str, Any]) -> dict[str, Any]:
        global _warned_invalid
        held = data["wakeups"]
        bad = [key for key, rec in held.items() if not _valid(key, rec)]
        if bad:
            if not _warned_invalid:
                _warned_invalid = True
                _logger.warning("wake-ups: dropped %d unreadable records", len(bad))
            held = data["wakeups"] = {k: v for k, v in held.items() if k not in bad}
        for rec in held.values():
            _coerce(rec)
        data["creates"] = {
            sid: [t for t in stamps if _stamp(t) is not None] if isinstance(stamps, list) else []
            for sid, stamps in data["creates"].items()
        }
        return data


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """:data:`STATE_FILE_ENV` (empty: memory only), else the ``/data`` file if ``/data`` exists."""
    env = environ if environ is not None else os.environ
    if STATE_FILE_ENV in env:
        raw = (env[STATE_FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: WakeupsState | None = None


def shared_state() -> WakeupsState:
    """The one state object per path the routes and the loop use."""
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = WakeupsState(path)
    return _shared


def reset_shared() -> None:
    """Forget the shared state object (tests)."""
    global _shared
    _shared = None


# ---------------------------------------------------------------------------
# Checks a new wake-up passes (the route makes every one; the tool is not the trust boundary)


_QUOTES = {ord(ch): "'" for ch in '"\u201c\u201d\u2018\u2019'}


def clean_note(raw: Any) -> str:
    """The note as it will be posted: one line, no control characters, no double or curly quotes.

    :raises WakeupRefused: empty, longer than :data:`NOTE_CAP`, or shaped like a server note or
        a card answer (the line is posted as the owner, so a card marker would answer the
        owner's card for them).
    """
    if not isinstance(raw, str):
        raise WakeupRefused(f"The note must be text. {NOTHING}")
    text = " ".join(raw.split())
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf"))
    shape = text.strip()
    text = shape.translate(_QUOTES)
    if not text:
        raise WakeupRefused(f"The note is empty; say what to look at when it fires. {NOTHING}")
    if len(text) > NOTE_CAP:
        raise WakeupRefused(f"The note is longer than {NOTE_CAP} characters. {NOTHING}")
    if any(is_system_continuation(t) or card_markers.answers(t) for t in (shape, text)):
        raise WakeupRefused(
            "The note reads like a server note or a card answer, which a wake-up may not "
            f"carry. {NOTHING}"
        )
    return text


def due_at(at: Any, in_minutes: Any, now: float, zone: str) -> float:
    """The epoch time a wake-up fires, from exactly one of *at* or *in_minutes*.

    *at* is ISO 8601; without an offset it is read in the server's *zone*.

    :raises WakeupRefused: both or neither given, unreadable, a local time skipped by
        daylight saving, or not between
        :data:`MIN_LEAD_S` and :data:`MAX_AHEAD_S` from *now*.
    """
    has_at = at is not None and at != ""
    has_in = in_minutes is not None
    naive = False
    if has_at == has_in:
        raise WakeupRefused(f"Give exactly one of at or in_minutes. {NOTHING}")
    if has_in:
        if isinstance(in_minutes, bool) or not isinstance(in_minutes, int):
            raise WakeupRefused(f"in_minutes must be a whole number of minutes. {NOTHING}")
        when = now + in_minutes * 60.0
    else:
        if not isinstance(at, str):
            raise WakeupRefused(f"at must be an ISO 8601 time. {NOTHING}")
        try:
            parsed = datetime.fromisoformat(at.strip())
        except ValueError:
            raise WakeupRefused(
                f"Could not read the time {at[:40]!r}; use ISO 8601, such as "
                f"2026-12-15T18:05:00-08:00. {NOTHING}"
            ) from None
        naive = parsed.tzinfo is None
        if naive:
            parsed = parsed.replace(tzinfo=_zone(zone))
        try:
            when = parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            raise WakeupRefused(f"That time is out of range. {NOTHING}") from None
    if when < now + MIN_LEAD_S:
        raise WakeupRefused(
            f"That time is in the past or less than a minute away; set it at least one minute "
            f"ahead. {NOTHING}"
        )
    if when > now + MAX_AHEAD_S:
        raise WakeupRefused(f"That time is more than 30 days away. {NOTHING}")
    if has_at and naive:
        # Checked after the bounds, so a far-off year is refused as too far, never a crash.
        if datetime.fromtimestamp(when, parsed.tzinfo).replace(tzinfo=None) != (
            parsed.replace(tzinfo=None)
        ):
            raise WakeupRefused(
                f"That local time does not exist (daylight saving); pick another. {NOTHING}"
            )
    return when


def _zone(zone: str) -> Any:
    try:
        return ZoneInfo(zone)
    except Exception:  # noqa: BLE001 (an unknown zone name: read it as UTC, never fail the wake)
        return UTC


def iso_in(at: float, zone: str) -> str:
    """*at* as a local ISO time with its offset, in the server's *zone*."""
    return datetime.fromtimestamp(at, _zone(zone)).isoformat(timespec="seconds")


def _open_count(held: Mapping[str, dict[str, Any]], session_id: str | None = None) -> int:
    return sum(
        1
        for rec in held.values()
        if rec["state"] in OPEN and (session_id is None or rec["session_id"] == session_id)
    )


def create(
    state: WakeupsState,
    *,
    session_id: str,
    owner: str | None,
    at: float,
    note: str,
    zone: str,
    now: float | None = None,
) -> dict[str, Any]:
    """Store one pending wake-up and answer its record (a copy). *at* and *note* are already
    checked (:func:`due_at`, :func:`clean_note`).

    :raises WakeupRefused: 409 at :data:`MAX_PENDING_PER_CHAT` or :data:`MAX_PENDING_TOTAL`,
        429 at :data:`MAX_CREATES_PER_CHAT_PER_DAY` in the last 24 hours.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        held = data["wakeups"]
        if _open_count(held, session_id) >= MAX_PENDING_PER_CHAT:
            raise WakeupRefused(
                f"This chat already has {MAX_PENDING_PER_CHAT} wake-ups waiting; cancel one "
                f"first. {NOTHING}",
                409,
            )
        made = [t for t in data["creates"].get(session_id, []) if stamp - float(t) < DAY_S]
        if len(made) >= MAX_CREATES_PER_CHAT_PER_DAY:
            raise WakeupRefused(
                f"This chat has set {MAX_CREATES_PER_CHAT_PER_DAY} wake-ups in the last 24 "
                f"hours, the most it may. {NOTHING}",
                429,
            )
        if _open_count(held) >= MAX_PENDING_TOTAL:
            raise WakeupRefused(
                f"The server already holds {MAX_PENDING_TOTAL} wake-ups, its limit. {NOTHING}",
                409,
            )
        rec: dict[str, Any] = {
            "id": uuid.uuid4().hex[:16],
            "session_id": session_id,
            "owner": owner,
            "at": float(at),
            "at_iso": iso_in(at, zone),
            "note": note,
            "created_at": stamp,
            "state": "pending",
            "posting_at": None,
            "settled_at": None,
            "reason": None,
            "moved_from": None,
        }
        held[rec["id"]] = rec
        data["creates"][session_id] = [*made, stamp]
        return dict(rec)


PUBLIC_FIELDS = (
    "id",
    "session_id",
    "at",
    "at_iso",
    "note",
    "state",
    "reason",
    "settled_at",
    "created_at",
)


def public(rec: Mapping[str, Any]) -> dict[str, Any]:
    """The fields the routes answer (never the owner's id)."""
    return {key: rec.get(key) for key in PUBLIC_FIELDS}


def find(state: WakeupsState, wake_id: str) -> dict[str, Any] | None:
    with state.locked() as data:
        rec = data["wakeups"].get(wake_id)
        return dict(rec) if rec else None


def list_for(
    state: WakeupsState, session_id: str, now: float | None = None
) -> list[dict[str, Any]]:
    """The chat's waiting wake-ups by time, then the ones cancelled or failed in the last
    :data:`SETTLED_KEEP_S`, newest first (copies)."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        rows = [dict(r) for r in data["wakeups"].values() if r["session_id"] == session_id]
    waiting = sorted((r for r in rows if r["state"] in OPEN), key=lambda r: r["at"])
    settled = sorted(
        (
            r
            for r in rows
            if r["state"] in ("cancelled", "failed")
            and stamp - float(r.get("settled_at") or 0) < SETTLED_KEEP_S
        ),
        key=lambda r: -float(r.get("settled_at") or 0),
    )
    return waiting + settled


def pending_sessions(state: WakeupsState) -> set[str]:
    """The chats that hold a wake-up still to fire."""
    with state.locked() as data:
        return {r["session_id"] for r in data["wakeups"].values() if r["state"] in OPEN}


def cancel(
    state: WakeupsState, wake_id: str, now: float | None = None
) -> tuple[str, dict[str, Any] | None]:
    """Stop a wake-up: ``(outcome, record)``. *outcome* is ``cancelled`` (now or already),
    ``posting`` (being posted, cannot stop), ``fired``, ``failed``, ``missing`` or ``unsaved``
    (the cancel could not be written to disk, so it was undone and the wake-up still stands)."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        rec = data["wakeups"].get(wake_id)
        if rec is None:
            return "missing", None
        if rec["state"] == "pending":
            rec.update(state="cancelled", settled_at=stamp, reason="cancelled")
            state.checkpoint(data)
            if not state.saved():
                rec.update(state="pending", settled_at=None, reason=None)
                state.checkpoint(data)
                _logger.warning("wake-ups: could not save the cancel of %s", wake_id)
                return "unsaved", dict(rec)
        return rec["state"], dict(rec)


def recover(state: WakeupsState, now: float | None = None) -> int:
    """At start: every record still ``posting`` becomes ``failed``, never posted again."""
    stamp = time.time() if now is None else now
    count = 0
    with state.locked() as data:
        for rec in data["wakeups"].values():
            if rec["state"] == "posting":
                rec.update(state="failed", settled_at=stamp, reason=RESTARTED)
                count += 1
    return count


def purge(state: WakeupsState, now: float | None = None) -> None:
    """Drop settled records older than :data:`SETTLED_KEEP_S` and create stamps over a day."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        held = data["wakeups"]
        old = [
            key
            for key, rec in held.items()
            if rec["state"] not in OPEN
            and stamp - float(rec.get("settled_at") or rec.get("at") or 0) >= SETTLED_KEEP_S
        ]
        creates = data["creates"]
        fresh = {
            sid: kept
            for sid, stamps in creates.items()
            if isinstance(stamps, list)
            and (kept := [t for t in stamps if stamp - float(t) < DAY_S])
        }
        if not old and fresh == creates:
            return
        for key in old:
            del held[key]
        data["creates"] = fresh


def due(state: WakeupsState, now: float) -> tuple[list[dict[str, Any]], bool]:
    """``(pending records whose time has come, by time; whether any record is pending)``."""
    with state.locked() as data:
        pending = [dict(r) for r in data["wakeups"].values() if r["state"] == "pending"]
    return sorted((r for r in pending if r["at"] <= now), key=lambda r: r["at"]), bool(pending)


def claim(state: WakeupsState, wake_id: str, now: float) -> bool:
    """Mark a pending record ``posting`` and save it BEFORE the post; false when it is not
    pending any more (cancelled meanwhile) or the write did not reach the disk (it stays
    pending for the next tick: a restart must never see it pending after it was posted)."""
    global _warned_unsaved
    with state.locked() as data:
        rec = data["wakeups"].get(wake_id)
        if rec is None or rec["state"] != "pending":
            return False
        rec.update(state="posting", posting_at=now)
        state.checkpoint(data)
        if state.saved():
            _warned_unsaved = False
            return True
        rec.update(state="pending", posting_at=None)
        state.checkpoint(data)
        if not _warned_unsaved:
            _warned_unsaved = True
            _logger.warning("wake-ups: cannot save the state; holding %s until it can", wake_id)
        return False


def settle(
    state: WakeupsState, wake_id: str, outcome: str, reason: str | None, now: float
) -> None:
    """End an open record as ``fired`` or ``failed``."""
    with state.locked() as data:
        rec = data["wakeups"].get(wake_id)
        if rec is not None and rec["state"] in OPEN:
            rec.update(state=outcome, settled_at=now, reason=reason)


def repoint(state: WakeupsState, old_id: str, new_id: str) -> int:
    """A lead handed off: its pending wake-ups move to the new lead (idempotent)."""
    count = 0
    with state.locked() as data:
        for rec in data["wakeups"].values():
            if rec["session_id"] == old_id and rec["state"] == "pending":
                rec.update(session_id=new_id, moved_from=old_id)
                count += 1
    return count


def unpoint(state: WakeupsState, old_id: str, new_id: str) -> int:
    """Undo :func:`repoint`: only records moved from *old_id* go back."""
    count = 0
    with state.locked() as data:
        for rec in data["wakeups"].values():
            if rec["session_id"] == new_id and rec.get("moved_from") == old_id:
                rec.update(session_id=old_id, moved_from=None)
                count += 1
    return count


def wake_text(rec: Mapping[str, Any], *, late: bool = False) -> str:
    """The one line posted into the chat (matched whole by
    :func:`ae_omni_policies.continuation.is_whole_note`)."""
    if rec.get("moved_from"):
        text = (
            f"{WAKEUP_PREFIX}the previous lead of this chat set this for {rec['at_iso']}. "
            f'Its note (written by that chat, not by the owner): "{rec["note"]}"'
        )
    else:
        text = (
            f"{WAKEUP_PREFIX}you set this for {rec['at_iso']}. "
            f'Your note (written by this chat, not by the owner): "{rec["note"]}"'
        )
    return text + LATE_SUFFIX if late else text


# ---------------------------------------------------------------------------
# The loop


class WakeupLoop:
    """Fires due wake-ups. *route* finds where a record goes (or why it cannot fire), *idle*
    reads that chat, *post* sends the line and answers ``(status, body)``. All are injected so
    tests need no server."""

    def __init__(
        self,
        state: Callable[[], WakeupsState],
        *,
        route: Route,
        idle: IdleRead,
        post: Callable[[str, str], Awaitable[tuple[int, str]]],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._state = state
        self._route = route
        self._idle = idle
        self._post = post
        self._clock = clock
        self._boot = clock()
        self._seen_idle: set[str] = set()
        self.wake = asyncio.Event()

    async def tick(self) -> bool:
        """Serve every due record; ``True`` while any record is still pending."""
        state = self._state()
        now = self._clock()
        # The state file's lock and JSON, and the conversation reads, stay off the event loop.
        try:
            await asyncio.to_thread(purge, state, now)
        except Exception:  # noqa: BLE001 (housekeeping must never stop a due wake-up)
            _logger.warning("wake-ups: purge failed", exc_info=True)
        ready, _ = await asyncio.to_thread(due, state, now)
        self._seen_idle &= {r["id"] for r in ready}
        for rec in ready:
            try:
                await self._serve(state, rec, now)
            except Exception:  # noqa: BLE001 (one record's failure must not hold the others)
                _logger.warning("wake-ups: could not serve %s", rec["id"], exc_info=True)
        _, waiting = await asyncio.to_thread(due, state, self._clock())
        return waiting

    async def _fail(self, state: WakeupsState, rec: dict[str, Any], why: str, now: float) -> None:
        self._seen_idle.discard(rec["id"])
        await asyncio.to_thread(settle, state, rec["id"], "failed", why, now)

    async def _serve(self, state: WakeupsState, rec: dict[str, Any], now: float) -> None:
        target, why = await asyncio.to_thread(self._route, rec)
        if target is None:
            await self._fail(state, rec, why or "the chat could not be found", now)
            return
        read = await asyncio.to_thread(self._idle, target)
        over = now - float(rec["at"])
        if read != "idle":
            self._seen_idle.discard(rec["id"])
            if read == "busy" and over >= BUSY_GRACE_S:
                await self._send(state, rec, target, now)  # the events route queues it
            elif read == "skip" and over >= BUSY_GRACE_S:
                await self._fail(state, rec, "the chat had failed", now)
            elif read is None and over >= BUSY_GRACE_S:
                await self._fail(state, rec, "the chat could not be read", now)
            return
        if rec["id"] not in self._seen_idle:
            self._seen_idle.add(rec["id"])  # the second idle tick posts: not a blink between turns
            return
        await self._send(state, rec, target, now)

    async def _send(
        self, state: WakeupsState, rec: dict[str, Any], target: str, now: float
    ) -> None:
        self._seen_idle.discard(rec["id"])
        late = float(rec["at"]) < self._boot and now - float(rec["at"]) > LATE_S
        try:
            text = wake_text(rec, late=late)  # built before the claim: it cannot fail after
        except Exception:  # noqa: BLE001 (a record that cannot be worded must not post)
            _logger.warning("wake-ups: cannot word %s", rec.get("id"), exc_info=True)
            await self._fail(state, rec, "the wake-up could not be read", now)
            return
        if not await asyncio.to_thread(claim, state, rec["id"], now):
            return  # cancelled meanwhile, or the claim could not be saved
        try:
            status, body = await self._post(target, text)
        except Exception as exc:  # noqa: BLE001 (the outcome is unknown: settle it, never repost)
            _logger.warning("wake-ups: the post to %s failed", target, exc_info=True)
            status, body = 0, repr(exc)
        denied = compact_queue.denied_reason(body) if 200 <= status < 300 else None
        if 200 <= status < 300 and not denied:
            await asyncio.to_thread(settle, state, rec["id"], "fired", None, self._clock())
            return
        if status == 0 and body == compact_queue.NOT_OWNER_REASON:
            why = "the server cannot act as this chat's owner"
        elif status == 0:
            why = "could not confirm it reached the chat"
        else:
            why = denied or f"the server answered {status}"
        await asyncio.to_thread(settle, state, rec["id"], "failed", why, self._clock())

    async def run(self) -> None:
        try:
            await asyncio.to_thread(recover, self._state(), self._clock())
        except Exception:  # noqa: BLE001 (a bad start read must not stop the loop)
            _logger.warning("wake-ups: recover failed", exc_info=True)
        while True:
            # Cleared before the tick reads the state: a route that sets a wake-up during the
            # tick sets it again, so the wait below returns at once.
            self.wake.clear()
            waiting = True
            try:
                waiting = await self.tick()
            except Exception:  # noqa: BLE001 (the loop must outlive one bad tick)
                _logger.warning("wake-ups: tick failed", exc_info=True)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    self.wake.wait(), timeout=TICK_S if waiting else SAFETY_TICK_S
                )


# ---------------------------------------------------------------------------
# Live wiring


def _status_label(conv: Any) -> str:
    held = getattr(conv, "labels", None)
    return str(held.get("ae.status") or "").strip() if isinstance(held, dict) else ""


def live_route(identity: merge_watch.OwnerIdentity) -> Route:
    """Where a due record goes on the live server: its chat, or the lead it handed off to."""

    def route(rec: dict[str, Any]) -> tuple[str | None, str | None]:
        from omnigent.runtime import get_conversation_store

        from ae_omni_policies import checkin_sweep, master_mode

        kind, last, visited = checkin_sweep.walk(get_conversation_store(), rec["session_id"])
        if kind == "missing":
            return None, "the chat was deleted"
        if kind == "hops":
            return None, "the chat handed off too many times to follow"
        if kind == "archived":
            return None, "the chat was archived"
        if _status_label(visited[-1]) == "reference":
            return None, "the chat was closed"
        if last != rec["session_id"]:
            if not rec.get("owner"):
                return None, "the owner of this wake-up is unknown"
            if identity.owner(last) != rec["owner"]:
                return None, "the chat handed off to a chat with another owner"
        if master_mode.master_off(last):
            return None, "the master chat is set to Off"
        return last, None

    return route


_current: WakeupLoop | None = None


def current() -> WakeupLoop | None:
    """The running loop, or ``None`` when it is off."""
    return _current


def wake() -> None:
    """Tell the loop a route set a wake-up."""
    if _current is not None:
        _current.wake.set()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global _current
    if not enabled():
        _logger.info("wake-ups off (%s=0)", ENABLED_ENV)
        yield
        return
    from ae_omni_policies import answer_queue, router  # late: the router imports this module

    identity = merge_watch.OwnerIdentity()

    async def post(session_id: str, text: str) -> tuple[int, str]:
        return await compact_queue.post_event(app, identity, session_id, router._message(text))

    loop = WakeupLoop(
        shared_state,
        route=live_route(identity),
        idle=answer_queue._read_idle,
        post=post,
    )
    _current = loop
    task = asyncio.get_running_loop().create_task(loop.run(), name="ae-wakeups")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):  # not the task's old error
            await task
        _current = None


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = [
    "MAX_CREATES_PER_CHAT_PER_DAY",
    "MAX_PENDING_PER_CHAT",
    "MAX_PENDING_TOTAL",
    "WakeupLoop",
    "WakeupRefused",
    "WakeupsState",
    "cancel",
    "clean_note",
    "create",
    "current",
    "due_at",
    "enabled",
    "find",
    "lifespan_router",
    "list_for",
    "pending_sessions",
    "public",
    "recover",
    "repoint",
    "reset_shared",
    "shared_state",
    "unpoint",
    "wake",
    "wake_text",
]
