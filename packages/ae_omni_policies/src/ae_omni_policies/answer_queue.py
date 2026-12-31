"""The server-side answer queue (round 4 part S1.2, 2026-12-11).

Why: an answer, a dismissal or a step Done pressed while a chat was busy waited in one browser's
send queue, so other tabs and the phone kept listing the item and a closed tab lost the act. Now
the act is written to the server when the owner presses it. The item moves to ``queued`` (listed
apart, uncounted, with Undo) and this module posts every queued act of a chat as ONE message, one
line per act, each line carrying its own marker, when the chat is idle.

State: the cards state file (``ae-cards.json``) key ``queue``, ``{session_id: [entry]}``, plus
``queue_notes`` (``{item_id: {text, at}}``, why an item came back open). One file, one lock, so a
restart loses nothing.

Idle: one driver task, as for the queued Compact. It wakes when a route queues something, ticks
every :data:`TICK_S` over the chats that HAVE entries only (never the whole box), and sleeps when
there are none. A chat is idle when it is not archived or failed, its status is not running or
waiting and no response is active (the read the child wake uses), seen so on two ticks in a row,
and its oldest entry is :data:`BATCH_S` old so acts given a moment apart fold into one message.

Failure: a post that does not answer 2xx, is denied, or a chat that cannot take messages returns
every entry of the batch to open with a note. A chat that is stopped with entries older than
:data:`STOPPED_RETURN_S` returns them to open too. ``sending_at`` is written before the post; an
entry still ``sending`` after a restart is queued again (a repeated line is harmless, a lost one
is not).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI

from ae_omni_policies import cards, compact_queue, merge_watch

_logger = logging.getLogger(__name__)

ENABLED_ENV = "AE_ANSWER_QUEUE"
TICK_S = 2.0
#: An entry must be this old before its chat's batch goes out, so acts a moment apart fold.
BATCH_S = 3.0
STOPPED_RETURN_S = 30 * 60
#: A ``sending`` mark this old (the process died mid-post) is queued again.
SENDING_STALE_S = 120.0
NOTE_KEEP_S = 3600
MAX_PER_CHAT = 50

KINDS = ("answer", "dismiss", "step")

#: The chat's read, as ``"idle"``, ``"busy"`` or ``"skip"`` (archived or failed); ``None`` unknown.
IdleRead = Callable[[str], str | None]


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    env = environ if environ is not None else os.environ
    return (env.get(ENABLED_ENV) or "1").strip() != "0"


# ---------------------------------------------------------------------------
# State: pure reads and writes on the cards state file


class QueueFull(ValueError):
    """The chat already holds :data:`MAX_PER_CHAT` queued acts."""


def _queue(data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return data.setdefault("queue", {})


def _purge_notes(data: dict[str, Any], now: float) -> None:
    notes = data.setdefault("queue_notes", {})
    for key in [k for k, n in notes.items() if now - float(n.get("at") or 0) > NOTE_KEEP_S]:
        del notes[key]


def enqueue(
    state: cards.CardsState,
    *,
    session_id: str,
    item_id: str,
    kind: str,
    line: str,
    extra: Mapping[str, Any] | None = None,
    now: float | None = None,
) -> tuple[dict[str, Any], bool]:
    """Queue one act: ``(entry, created)``. An act already queued for *item_id* is returned
    unchanged with ``created`` false."""
    if kind not in KINDS:
        raise ValueError(f"unknown queue kind {kind!r}")
    stamp = time.time() if now is None else now
    with state.locked() as data:
        held = _queue(data)
        for entry in held.get(session_id, []):
            if entry["item_id"] == item_id:
                return dict(entry), False
        rows = held.setdefault(session_id, [])
        if len(rows) >= MAX_PER_CHAT:
            raise QueueFull(f"{MAX_PER_CHAT} acts are already queued for this chat")
        entry = {
            "id": uuid.uuid4().hex[:16],
            "item_id": item_id,
            "kind": kind,
            "session_id": session_id,
            "line": line,
            "queued_at": stamp,
            **(dict(extra) if extra else {}),
        }
        rows.append(entry)
        data.setdefault("queue_notes", {}).pop(item_id, None)
        return dict(entry), True


def snapshot(state: cards.CardsState) -> dict[str, list[dict[str, Any]]]:
    """Every queued entry, by chat (copies)."""
    with state.locked() as data:
        return {sid: [dict(e) for e in rows] for sid, rows in _queue(data).items() if rows}


def by_item(
    state: cards.CardsState,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """``({item id: entry}, {item id: note})`` for the list."""
    stamp = time.time()
    with state.locked() as data:
        _purge_notes(data, stamp)
        found = {e["item_id"]: dict(e) for rows in _queue(data).values() for e in rows}
        notes = {k: dict(v) for k, v in data.get("queue_notes", {}).items()}
    return found, notes


def find(state: cards.CardsState, queue_id: str) -> dict[str, Any] | None:
    with state.locked() as data:
        for rows in _queue(data).values():
            for entry in rows:
                if entry["id"] == queue_id:
                    return dict(entry)
    return None


def undo(state: cards.CardsState, queue_id: str) -> tuple[str, dict[str, Any] | None]:
    """Take a queued act back: ``ok``, ``sending`` (its message is being posted) or ``missing``
    (never queued, or already delivered)."""
    with state.locked() as data:
        held = _queue(data)
        for sid, rows in held.items():
            for entry in rows:
                if entry["id"] != queue_id:
                    continue
                if entry.get("sending_at"):
                    return "sending", dict(entry)
                rows.remove(entry)
                if not rows:
                    del held[sid]
                return "ok", dict(entry)
    return "missing", None


def claim(state: cards.CardsState, session_id: str, ids: list[str], now: float) -> list[str]:
    """Mark entries as being posted (written before the post, so Undo refuses from here).

    Returns the ids it marked, in queue order: an entry undone meanwhile, or already sending,
    is not among them, and the message is built from these only (round 1 review, 2026-12-11)."""
    marked: list[str] = []
    with state.locked() as data:
        for entry in _queue(data).get(session_id, []):
            if entry["id"] in ids and not entry.get("sending_at"):
                entry["sending_at"] = now
                marked.append(entry["id"])
    return marked


def release_stale(state: cards.CardsState, now: float) -> None:
    """Queue again the entries a dead process left ``sending``."""
    with state.locked() as data:
        for rows in _queue(data).values():
            for entry in rows:
                if entry.get("sending_at") and now - entry["sending_at"] > SENDING_STALE_S:
                    entry.pop("sending_at", None)


def remove(
    state: cards.CardsState, session_id: str, ids: list[str], note: str | None = None
) -> None:
    """Drop entries; with *note*, keep it for their items (they are open again, with why)."""
    stamp = time.time()
    with state.locked() as data:
        held = _queue(data)
        rows = held.get(session_id, [])
        for entry in [e for e in rows if e["id"] in ids]:
            rows.remove(entry)
            if note:
                data.setdefault("queue_notes", {})[entry["item_id"]] = {"text": note, "at": stamp}
        if not rows:
            held.pop(session_id, None)


# ---------------------------------------------------------------------------
# The driver


class AnswerQueue:
    """One tick per :data:`TICK_S` over the chats that hold entries.

    *idle* reads a chat, *post* sends the batch's message and answers ``(status, body)``,
    *still_open* says whether an entry's item still waits (a chat may settle it meanwhile),
    *apply* records the act on the card or step after its line went out, *stopped* says whether a
    chat is stopped (for the 30 minute return). All are injected so tests need no server.
    """

    def __init__(
        self,
        state: Callable[[], cards.CardsState],
        *,
        idle: IdleRead,
        post: Callable[[str, str], Awaitable[tuple[int, str]]],
        still_open: Callable[[dict[str, Any]], Awaitable[bool]],
        apply: Callable[[dict[str, Any]], Awaitable[None]],
        stopped: Callable[[str], Awaitable[bool]],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._state = state
        self._idle = idle
        self._post = post
        self._still_open = still_open
        self._apply = apply
        self._stopped = stopped
        self._clock = clock
        self._seen_idle: set[str] = set()
        self.wake = asyncio.Event()

    async def tick(self) -> bool:
        """Serve every chat that holds entries; ``True`` when any chat still does."""
        state = self._state()
        now = self._clock()
        # The state file's lock and JSON, and the conversation reads, stay off the event loop.
        await asyncio.to_thread(release_stale, state, now)
        queues = await asyncio.to_thread(snapshot, state)
        self._seen_idle &= set(queues)
        waiting = False
        for sid, rows in queues.items():
            try:
                waiting = await self._tick_chat(state, sid, rows, now) or waiting
            except Exception:  # noqa: BLE001 (one chat's failure must not hold the others)
                _logger.warning("answer queue: could not serve %s", sid, exc_info=True)
                waiting = True
        return waiting

    async def _return(
        self, state: cards.CardsState, sid: str, rows: list[dict[str, Any]], note: str
    ) -> bool:
        await asyncio.to_thread(remove, state, sid, [e["id"] for e in rows], note)
        self._seen_idle.discard(sid)
        return False

    async def _tick_chat(
        self, state: cards.CardsState, sid: str, rows: list[dict[str, Any]], now: float
    ) -> bool:
        """Serve one chat; ``True`` when it still holds entries afterwards."""
        if any(e.get("sending_at") for e in rows):
            return True
        read = await asyncio.to_thread(self._idle, sid)
        oldest = min(e["queued_at"] for e in rows)
        if read == "skip" or read is None:
            if read == "skip" and now - oldest >= STOPPED_RETURN_S and await self._stopped(sid):
                return await self._return(
                    state,
                    sid,
                    rows,
                    "Returned: the chat stopped before it could take your answers. Answer again "
                    "after you open it.",
                )
            if read is None and now - oldest >= STOPPED_RETURN_S:
                return await self._return(
                    state, sid, rows, "Returned: the chat could not be read."
                )
            self._seen_idle.discard(sid)
            return True
        if read != "idle":
            self._seen_idle.discard(sid)
            if now - oldest >= STOPPED_RETURN_S and await self._stopped(sid):
                return await self._return(
                    state,
                    sid,
                    rows,
                    "Returned: the chat stopped before it could take your answers.",
                )
            return True
        if sid not in self._seen_idle:
            self._seen_idle.add(sid)  # the second idle tick sends: not a blink between turns
            return True
        if now - oldest < BATCH_S:
            return True
        return await self._send(state, sid, rows, now)

    async def _send(
        self, state: cards.CardsState, sid: str, rows: list[dict[str, Any]], now: float
    ) -> bool:
        """Post the chat's batch; ``True`` when entries remain queued."""
        live: list[dict[str, Any]] = []
        gone: list[str] = []
        for entry in rows:
            if await self._still_open(entry):
                live.append(entry)
            else:
                gone.append(entry["id"])
        if gone:
            # settled meanwhile (a typed line, or a close that needs no answer): nothing to say
            await asyncio.to_thread(remove, state, sid, gone)
        if not live:
            self._seen_idle.discard(sid)
            return False
        # The check above awaited with the lock free: an Undo may have taken an entry back since.
        # Claim marks only entries still queued, and the message holds exactly those.
        claimed = await asyncio.to_thread(claim, state, sid, [e["id"] for e in live], now)
        batch = [e for e in live if e["id"] in claimed]
        if not batch:
            self._seen_idle.discard(sid)
            return False
        ids = [e["id"] for e in batch]
        text = "\n".join(e["line"] for e in batch)
        try:
            status, body = await self._post(sid, text)
        except Exception as exc:  # noqa: BLE001 (the outcome is unknown: never leave it sending)
            _logger.warning("answer queue: the post to %s failed", sid, exc_info=True)
            status, body = 0, repr(exc)
        denied = compact_queue.denied_reason(body) if 200 <= status < 300 else None
        if not 200 <= status < 300 or denied:
            if status == 0 and body == compact_queue.NOT_OWNER_REASON:
                # The call was never made (the server has no identity to speak as this chat's
                # owner): definitely not sent, so say so and do not tell the owner to check.
                note = (
                    "Your answers were not sent: the server cannot act as this chat's owner. "
                    "They are open again; answer in the chat or try again."
                )
            elif status == 0:
                # No answer (a timeout or a dropped call): the line may have landed. Return the
                # acts open and say so; never post them again by ourselves, which could repeat
                # a line the chat already has.
                note = (
                    f"Could not confirm your answers reached the chat ({body[:120]}). They are "
                    "open again; check the chat before you answer again."
                )
            else:
                why = denied or f"the server answered {status}"
                note = f"Could not send your answers: {why}. They are open again."
            await asyncio.to_thread(remove, state, sid, ids, note)
            self._seen_idle.discard(sid)
            return False
        for entry in batch:
            try:
                await self._apply(entry)
            except Exception:  # noqa: BLE001 (the line is out; the typed-line settle is the net)
                _logger.warning(
                    "answer queue: could not record %s", entry["item_id"], exc_info=True
                )
        await asyncio.to_thread(remove, state, sid, ids)
        self._seen_idle.discard(sid)
        return True  # entries queued meanwhile may remain; the next tick reads them

    async def run(self) -> None:
        while True:
            # Cleared before the tick reads the queue: a route that queues during the tick sets
            # it again, so the wait below returns at once and no act is left asleep.
            self.wake.clear()
            waiting = True
            try:
                waiting = await self.tick()
            except Exception:  # noqa: BLE001 (the loop must outlive one bad tick)
                _logger.warning("answer queue: tick failed", exc_info=True)
            if not waiting:
                await self.wake.wait()
            else:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.wake.wait(), timeout=TICK_S)


# ---------------------------------------------------------------------------
# Live wiring


_BOOT_MONO = time.monotonic()


def edge_read(info: compact_queue.SessionEdges, now: float, boot: float) -> str:
    """``"idle"`` or ``"busy"`` by the turn-edge rule queued Compact uses (round 1 review,
    2026-12-11).

    Why: the claude-native watcher reports ``idle`` during a long silent think and clears the
    active-response cache, so the status alone read a working chat as free. Only a Stop edge
    (an ``idle`` with ``turn_completed``, a failure or an interrupt) ends a turn: a turn
    opened by a running or prompt edge stays open until one, however quiet, unless nothing at
    all has happened for :data:`compact_queue.PROMPT_STUCK_QUIET_S` (an Esc posts no Stop). After
    a Stop the chat must stay quiet :data:`compact_queue.STABLE_S`. A chat this process has seen
    no edge of must stay quiet :data:`compact_queue.UNKNOWN_QUIET_S` since it started.
    """
    last = info.last_edge_mono
    # A prompt edge opens a turn only once a reply followed it (last_reply_seq), as the queued
    # Compact reads it; a bare prompt edge with no reply falls to the short unknown branch below
    # instead of reading busy for PROMPT_STUCK_QUIET_S (round 4 PR 860 nit, 2026-12-11).
    prompt_open = info.last_prompt_seq > info.last_end_seq and info.last_reply_seq > (
        info.last_prompt_seq
    )
    if info.last_open_seq > info.last_end_seq or prompt_open:
        quiet = last is not None and now - last >= compact_queue.PROMPT_STUCK_QUIET_S
        return "idle" if quiet else "busy"
    if info.last_end_seq > info.last_open_seq and info.last_end_seq > info.last_prompt_seq:
        return "idle" if last is not None and now - last >= compact_queue.STABLE_S else "busy"
    quiet_from = max(boot, last if last is not None else boot)
    return "idle" if now - quiet_from >= compact_queue.UNKNOWN_QUIET_S else "busy"


def _read_idle(session_id: str) -> str | None:
    from omnigent.runtime import get_conversation_store
    from omnigent.server.routes._sessions.common import (
        _session_active_response_cache,
        _session_status_cache,
    )

    conv = get_conversation_store().get_conversation(session_id)
    if conv is None:
        return None
    if conv.archived:
        return "skip"
    status = _session_status_cache.get(conv.id, conv.live_status)
    if status == "failed":
        return "skip"
    if status in ("running", "waiting") or _session_active_response_cache.get(conv.id):
        return "busy"
    queue = compact_queue.current()
    if queue is None:
        return "idle"  # no edge book (queued Compact is off): the status alone is all there is
    return edge_read(queue.book.info(session_id), time.monotonic(), _BOOT_MONO)


_current: AnswerQueue | None = None


def current() -> AnswerQueue | None:
    """The running driver, or ``None`` when it is off."""
    return _current


def wake() -> None:
    """Tell the driver a route queued something."""
    if _current is not None:
        _current.wake.set()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global _current
    if not enabled():
        _logger.info("answer queue off (%s=0)", ENABLED_ENV)
        yield
        return
    from ae_omni_policies import router  # late: the router imports this module

    identity = merge_watch.OwnerIdentity()

    async def post(session_id: str, text: str) -> tuple[int, str]:
        return await compact_queue.post_event(app, identity, session_id, router._message(text))

    queue = AnswerQueue(
        cards.shared_state,
        idle=_read_idle,
        post=post,
        still_open=router.queue_still_open,
        apply=router.queue_apply,
        stopped=router.queue_chat_stopped,
    )
    _current = queue
    if snapshot(cards.shared_state()):
        queue.wake.set()
    task = asyncio.get_running_loop().create_task(queue.run(), name="ae-answer-queue")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        _current = None


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = [
    "AnswerQueue",
    "QueueFull",
    "by_item",
    "claim",
    "current",
    "enabled",
    "enqueue",
    "find",
    "lifespan_router",
    "remove",
    "snapshot",
    "undo",
    "wake",
]
