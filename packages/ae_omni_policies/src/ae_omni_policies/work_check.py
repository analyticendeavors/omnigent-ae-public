"""How long a chat really worked, and the rabbit hole card that number asks for (2026-12-17).

Why: the rabbit hole check measured the hours since a chat claimed its slot, nights included, and
asked by holding whatever message came next. This module adds up the time the chat's own turns
ran, and past a threshold files one ask that waits beside the chat as a card. Nothing is held.

The clock follows the turn edges (``omnigent.server.ae_turn_edges``). ``running`` starts it;
``idle``, ``waiting``, ``failed`` and ``interrupted`` stop it, so a helper still at work after the
turn ended does not count. A chat waiting on its own pop-up also reads as ``running``, so the
30-second tick skips the interval when one is open. The observer may be called on any thread: it
takes a lock and does no I/O.

A clock whose stop edge got lost must not count the night. Upstream publishes ``failed`` when a
runner is gone (its ``runner_offline_sweep``). The tick is the second net: it drops the clock of a
chat that is deleted, or whose row says it is not running any more.

The ask is decided at the end of a turn from what is stored: the worked time here, the messages
on the chat's row, and the enabled ``rabbit_hole`` policies in the policy store
(:func:`thresholds`). So a restart during the turn changes nothing, and a policy switched off on
the settings page files nothing. A turn that failed or was interrupted files nothing, and neither
does the ``idle`` that trails it; the next turn that completes may.

State: ``/data/ae-work.json`` (:data:`STATE_FILE_ENV` overrides it, empty means memory only), its
own file because the tick writes every 30 seconds. A restart in the middle of a turn loses at
most one tick: at boot the clock of each chat the server still reads as running starts again, and
stops after :data:`RESUME_S` without a sign of life, in case the host died meanwhile.

``AE_RABBIT_CARD=0`` turns all of it off: no clock, no ask, no card.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI

from ae_omni_policies import labels, master_chat, preset_runs, sessions, slot_limit, waiting
from ae_omni_policies.rabbit_hole import ACK_KEY, DEFAULT_HOURS, DEFAULT_TURNS, TURNS_KEY
from ae_omni_policies.report_push import DEBOUNCE_S

_logger = logging.getLogger(__name__)

ENABLED_ENV = "AE_RABBIT_CARD"
STATE_FILE_ENV = "AE_WORK_STATE_FILE"
STATE_FILE_NAME = "ae-work.json"
#: Seconds between two writes of the running clocks.
TICK_S = 30.0
#: How long a clock restarted at boot runs without a turn edge.
RESUME_S = 1800.0
#: Chats remembered without an ask; the oldest go first. A chat that was asked stays, since its
#: record is what keeps it from being asked again.
MAX_CHATS = 2000
#: The policy's handler, as the policy store records it.
HANDLER = "ae_omni_policies.rabbit_hole.rabbit_hole"
#: A Claude native chat sends a Stop edge; its bare ``idle`` is a guess and never a turn end.
CLAUDE_NATIVE = "claude-code-native-ui"
STOPS = frozenset({"idle", "waiting", "failed", "interrupted"})


def _now() -> float:
    """The clock, as a function so tests can pin it."""
    return time.time()


def is_on(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the clock and the card run (default on; ``0``, ``false``, ``off``, ``no``)."""
    value = (environ if environ is not None else os.environ).get(ENABLED_ENV, "")
    return value.strip().lower() not in {"0", "false", "off", "no"}


# ---------------------------------------------------------------------------
# The records


class WorkState(preset_runs.StateFile):
    """``{"chats": {session_id: record}}``; a record holds ``work_s``, ``open`` (a turn was
    running at the last write), ``updated_at``, ``asked_at``, ``asked_work_s``,
    ``asked_messages``, ``settled_at`` and ``choice``."""

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"chats": {}}


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """:data:`STATE_FILE_ENV` (empty: memory only), else the ``/data`` file if ``/data`` exists."""
    env = environ if environ is not None else os.environ
    if STATE_FILE_ENV in env:
        raw = (env[STATE_FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: WorkState | None = None


def shared_state() -> WorkState:
    """The one state object per path the clock and the routes use."""
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = WorkState(path)
    return _shared


def _trim(chats: dict[str, Any]) -> None:
    unasked = [sid for sid, rec in chats.items() if not rec.get("asked_at")]
    for sid in sorted(unasked, key=lambda s: chats[s].get("updated_at") or 0)[:-MAX_CHATS]:
        del chats[sid]


def record(session_id: str) -> dict[str, Any] | None:
    """The chat's record, or ``None``."""
    with shared_state().locked() as data:
        found = data["chats"].get(session_id)
        return dict(found) if found else None


def open_asks() -> list[dict[str, Any]]:
    """Each ask that waits for an answer, as its record plus ``session_id``, newest first."""
    with shared_state().locked() as data:
        rows = [
            {**rec, "session_id": sid}
            for sid, rec in data["chats"].items()
            if rec.get("asked_at") and not rec.get("settled_at")
        ]
    return sorted(rows, key=lambda r: r["asked_at"], reverse=True)


def settle(session_id: str, choice: str) -> bool:
    """Record the owner's *choice*; ``False`` when no ask was waiting."""
    with shared_state().locked() as data:
        rec = data["chats"].get(session_id)
        if not rec or not rec.get("asked_at") or rec.get("settled_at"):
            return False
        rec.update(settled_at=_now(), choice=choice)
        return True


def time_text(work_s: float) -> str:
    """``4 h``, or ``35 min`` under one hour."""
    return f"{int(work_s // 3600)} h" if work_s >= 3600 else f"{max(1, int(work_s // 60))} min"


def ask_text(work_s: float, messages: int) -> str:
    """The ask in one line, for every list that shows no progress rows."""
    noun = "message" if messages == 1 else "messages"
    return f"{time_text(work_s)} of work in this chat, {messages} {noun}. Still one task?"


# ---------------------------------------------------------------------------
# The clock (memory, one lock, no I/O)


@dataclass
class _Run:
    """A turn that runs now: started at *since*, counted up to *mark*; *until* is set on a clock
    restarted at boot."""

    since: float
    mark: float
    until: float | None = None


_lock = threading.Lock()
_runs: dict[str, _Run] = {}
#: Seconds counted and not written yet.
_carry: dict[str, float] = {}
#: Chats whose last turn failed or was interrupted, until the next one starts.
_broken: OrderedDict[str, None] = OrderedDict()
_loop: asyncio.AbstractEventLoop | None = None
_tasks: set[asyncio.Task[None]] = set()


def on_edge(edge: Any) -> None:
    """Turn-edge observer: start or stop the chat's clock, and hand a turn end to the loop."""
    # An edge carries the id as its caller wrote it; every record uses the row's bare one.
    sid, status, now = edge.session_id.removeprefix("conv_"), edge.status, _now()
    if status == "running":
        with _lock:
            _runs.setdefault(sid, _Run(now, now)).until = None
            _broken.pop(sid, None)
        return
    if status not in STOPS:
        return
    with _lock:
        run = _runs.pop(sid, None)
        if run is not None:
            _carry[sid] = _carry.get(sid, 0.0) + max(0.0, now - run.mark)
        if status in ("failed", "interrupted"):
            _broken[sid] = None
            while len(_broken) > MAX_CHATS:
                _broken.popitem(last=False)
    if _loop is not None:
        with contextlib.suppress(RuntimeError):  # the loop closed under a late edge
            _loop.call_soon_threadsafe(_spawn, sid, status, bool(edge.turn_completed))


def _spawn(session_id: str, status: str, turn_completed: bool) -> None:
    task = asyncio.get_running_loop().create_task(_stopped(session_id, status, turn_completed))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ---------------------------------------------------------------------------
# Writing and asking (off the event loop)


def _store() -> Any:
    from omnigent.runtime import get_conversation_store

    return get_conversation_store()


def _counts(conv: Any) -> bool:
    """Whether *conv* is a chat the check is for: not a sub-agent, a helper or a master chat."""
    return (
        conv is not None
        and sessions.is_top_level(conv)
        and labels.orch_parent(conv.labels) is None
        and not master_chat.is_master(conv.id)
    )


def _asking() -> set[str]:
    """Chats with a pop-up of their own open (bare ids). A helper's pop-up copied into its
    lead's stream names the helper as its owner, so it never stops the lead's clock."""
    from omnigent.runtime import pending_elicitations

    found = waiting.popups(
        pending_elicitations.pending_session_ids(), pending_elicitations.snapshot_for
    )
    return {popup["owner"].removeprefix("conv_") for popup in found}


def _read(ids: Iterable[str]) -> dict[str, Any]:
    """Each of *ids* with its chat, or ``None`` when the chat is gone; one query for all."""
    wanted = list(ids)
    rows = _store().get_conversations(wanted) if wanted else {}
    return {sid: rows.get(sid) for sid in wanted}


def _save(chats_read: Mapping[str, Any]) -> None:
    """Move the counted seconds of the chats in *chats_read* to disk.

    The seconds leave memory only under the state's own lock, so whoever reads the record next
    sees them: a tick that is slow here cannot hide them from the turn end that follows.
    """
    kept = {sid for sid, conv in chats_read.items() if _counts(conv)}
    with shared_state().locked() as data:
        chats = data["chats"]
        with _lock:
            counted = {sid: _carry.pop(sid) for sid in chats_read if sid in _carry}
            running = set(_runs)
        for sid in kept & set(counted):
            rec = chats.setdefault(sid, {"work_s": 0.0})
            rec["work_s"] = round(float(rec.get("work_s") or 0.0) + counted[sid], 1)
            rec["updated_at"] = _now()
            rec["open"] = sid in running
        _trim(chats)


def tick() -> None:
    """Count every running turn up to now and write it, so a restart loses one tick at most.

    Also the second net under a lost stop edge (see the module docstring). The row is written a
    moment after the edge, so it is believed only about a turn older than one tick.
    """
    try:
        asking = _asking()
    except Exception:  # noqa: BLE001 (then the wait counts, as it did before)
        _logger.warning("work check: could not read the open pop-ups", exc_info=True)
        asking = set()
    with _lock:
        ids = {*_runs, *_carry}
    try:
        found = _read(ids)
    except Exception:  # noqa: BLE001 (the seconds wait in memory for the next write)
        _logger.warning("work check: could not read the running chats", exc_info=True)
        found = {}
    with _lock:
        now = _now()
        for sid, run in list(_runs.items()):
            elapsed, run.mark = max(0.0, now - run.mark), now
            _carry.setdefault(sid, 0.0)  # written even at zero, so ``open`` is right
            if sid in found:
                conv = found[sid]
                stopped = conv is not None and conv.live_status not in (None, "running")
                if conv is None or (stopped and now - run.since >= TICK_S):
                    del _runs[sid]
                    continue
            if run.until is not None and now >= run.until:
                del _runs[sid]
            if sid not in asking:
                _carry[sid] += elapsed
    if found:
        _save(found)


def resume() -> None:
    """At boot: run the clock again for each chat that was in a turn and still reads as running."""
    with shared_state().locked() as data:
        was_open = [sid for sid, rec in data["chats"].items() if rec.get("open")]
    ended = []
    for sid, conv in _read(was_open).items():
        if conv is None or conv.live_status != "running":
            ended.append(sid)
            continue
        now = _now()
        with _lock:
            if sid not in _runs:
                _runs[sid] = _Run(now, now, until=now + RESUME_S)
    if ended:
        with shared_state().locked() as data:
            for sid in ended:
                if sid in data["chats"] and sid not in _runs:
                    data["chats"][sid]["open"] = False


def _number(value: Any, default: float) -> float:
    """A policy parameter the factory would take, else the factory's *default*."""
    valid = isinstance(value, int | float) and not isinstance(value, bool) and value >= 0
    return value if valid else default


def thresholds() -> tuple[float, float] | None:
    """``(hours, turns)`` of the enabled global rabbit hole policies, or ``None`` for no check.

    Read from the policy store afresh, like the slot rules (:func:`slot_limit.resolve`). Several
    policies: the lowest of each, where ``turns`` 0 sets no message limit and ``hours`` 0 is a
    policy switched off. No store (``just dev``) holds no policy. A store that cannot be read
    raises: no card this time, and the next turn end looks again.
    """
    store = slot_limit.current_store()
    limits = []
    for policy in store.list_defaults() if store is not None else ():
        if getattr(policy, "handler", None) != HANDLER or not getattr(policy, "enabled", False):
            continue
        params = getattr(policy, "factory_params", None) or {}
        hours = _number(params.get("hours"), DEFAULT_HOURS)
        if hours > 0:
            limits.append((hours, _number(params.get("turns"), DEFAULT_TURNS)))
    if not limits:
        return None
    return min(h for h, _ in limits), min((t for _, t in limits if t > 0), default=0)


def _file(session_id: str, conv: Any) -> bool:
    """File the one ask of *conv* when it is past a threshold; whether it did."""
    if not _counts(conv):
        return False
    state = conv.session_state if isinstance(conv.session_state, dict) else {}
    if state.get(ACK_KEY) or (record(session_id) or {}).get("asked_at"):
        return False
    limits = thresholds()
    if limits is None:
        return False
    hours, turns = limits
    count = state.get(TURNS_KEY)
    count = count if isinstance(count, int) else 0
    with shared_state().locked() as data:
        rec = data["chats"].get(session_id) or {"work_s": 0.0, "open": False}
        work_s = float(rec.get("work_s") or 0.0)
        if rec.get("asked_at") or not (work_s >= hours * 3600 or 0 < turns <= count):
            return False
        now = _now()
        rec.update(asked_at=now, asked_work_s=work_s, asked_messages=count, updated_at=now)
        data["chats"][session_id] = rec
    return True


async def _stopped(session_id: str, status: str, turn_completed: bool) -> None:
    """The clock of *session_id* stopped: write its time, then ask if a turn really ended."""
    try:
        conv = (await asyncio.to_thread(_read, [session_id]))[session_id]
        await asyncio.to_thread(_save, {session_id: conv})
        if status != "idle" or conv is None:
            return
        if not turn_completed:
            wrapper = str((conv.labels or {}).get("omnigent.wrapper") or "")
            if wrapper.startswith(CLAUDE_NATIVE):
                return
            await asyncio.sleep(DEBOUNCE_S)  # other harnesses go idle between two steps
            if session_id in _runs or session_id in _broken:
                return
            conv = (await asyncio.to_thread(_read, [session_id]))[session_id]
        await asyncio.to_thread(_file, session_id, conv)
    except Exception:  # noqa: BLE001 (a lost check costs one ask, never the turn)
        _logger.warning("work check: the turn end of %s failed", session_id, exc_info=True)


async def _run_ticks() -> None:
    try:
        await asyncio.to_thread(resume)
    except Exception:  # noqa: BLE001 (the clocks then start at the next turn)
        _logger.warning("work check: could not resume the clocks", exc_info=True)
    while True:
        await asyncio.sleep(TICK_S)
        try:
            await asyncio.to_thread(tick)
        except Exception:  # noqa: BLE001 (the next tick counts from here)
            _logger.warning("work check: a tick failed", exc_info=True)


def reset() -> None:
    """Forget every clock and state object (shutdown and tests)."""
    global _shared
    with _lock:
        for book in (_runs, _carry, _broken):
            book.clear()
    _shared = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:  # noqa: ARG001 (the router's signature)
    """Register the clock and run its tick for the life of the server."""
    global _loop
    if not is_on():
        yield
        return
    try:
        from omnigent.server import ae_turn_edges
    except ImportError:  # pragma: no cover - exercised only on an unpatched upstream
        _logger.info("work check off: upstream has no turn-edge observers")
        yield
        return
    _loop = asyncio.get_running_loop()
    ae_turn_edges.register_turn_edge_observer(on_edge)
    ticks = asyncio.create_task(_run_ticks())
    try:
        yield
    finally:
        ae_turn_edges.unregister_turn_edge_observer(on_edge)
        _loop = None
        for task in (ticks, *_tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        with contextlib.suppress(Exception):
            await asyncio.to_thread(tick)  # the last part of each running turn
        reset()


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = [
    "ask_text",
    "is_on",
    "lifespan_router",
    "on_edge",
    "open_asks",
    "record",
    "resume",
    "settle",
    "shared_state",
    "thresholds",
    "tick",
    "time_text",
]
