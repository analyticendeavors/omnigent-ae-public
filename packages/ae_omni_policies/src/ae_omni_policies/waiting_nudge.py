"""The still-needed note: a chat is asked about a step it has held for the user for a day.

Added 2026-12-10. The waiting list kept steps nobody meant any more: the user had done the
thing or the work had moved on, and the chat never wrote it down. A pass every
:data:`SWEEP_INTERVAL_S` stamps when each step was first seen actionable
(:func:`progress.actionable_user_steps`), and one older than :data:`STALE_S` gets its chat one
message asking to confirm or drop it. Never on a read of the list: a GET must not post.

* Posted as the chat's owner, only into that chat (no hand-off is followed).
* At most one note per chat per :data:`CHAT_GAP_S`, and each step is asked about once.
* Never to a stopped, parked, reference or archived chat, and not about a step the user has
  already replied to.
* The stamps live in the ``nudges`` map of the cards store. The chat's day is claimed under the
  store's lock before the post, so a restart or a second process cannot send a second note; a
  post that fails waits for the next day.

The note names each step by id without the ``[step <id>]`` marker: that marker means "the user
answered", and this is not the user answering. Off with ``AE_WAITING_NUDGE=0``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI

from ae_omni_policies import auto_archive, cards, labels, merge_watch, progress, your_move

_logger = logging.getLogger(__name__)

ENABLED_ENV = "AE_WAITING_NUDGE"
SWEEP_INTERVAL_S = 600.0
STALE_S = 24 * 3600
CHAT_GAP_S = 24 * 3600
MAX_NAMED = 5


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the note is sent (default on; ``0``, ``false``, ``off``, ``no`` turn it off)."""
    value = (environ if environ is not None else os.environ).get(ENABLED_ENV, "")
    return value.strip().lower() not in {"0", "false", "off", "no"}


def note_text(steps: list[Mapping[str, Any]]) -> str:
    named = "; ".join(f"{cards.quoted(s['name'])} (step id {s['id']})" for s in steps)
    return (
        f"{cards.NOTE_LEAD}These steps have waited on the user for over a day: {named}. For each, "
        "confirm it is still needed, or mark it done or dropped in set_progress. This is an "
        "automatic note, not the user's answer."
    )


def observe(
    state: cards.CardsState, session_id: str, steps: list[Mapping[str, Any]], now: float
) -> list[str]:
    """Stamp when each actionable step was first seen, forget the ones no longer actionable
    (their clock starts over), and answer the ids that are due a note. A renamed step is a
    new one."""
    with state.locked() as data:
        row = data["nudges"].get(session_id) or {}
        old = row.get("steps") or {}
        seen = {}
        for step in steps:
            held = old.get(step["id"])
            if not held or held.get("name") != step["name"]:
                held = {"name": step["name"], "first_seen": now, "asked": False}
            elif held["first_seen"] is None:  # the chat was quiet; see rest()
                held["first_seen"] = now
            seen[step["id"]] = held
        row["steps"] = seen
        if seen or now - (row.get("at") or 0) < CHAT_GAP_S:
            data["nudges"][session_id] = row
        else:
            data["nudges"].pop(session_id, None)
        if now - (row.get("at") or 0) < CHAT_GAP_S:
            return []
        return [
            step_id
            for step_id, held in seen.items()
            if not held["asked"] and now - held["first_seen"] >= STALE_S
        ]


def rest(state: cards.CardsState, session_id: str) -> None:
    """Stop the clocks of a quiet chat, so the day starts again when it can be woken. What was
    already asked stays asked."""
    with state.locked() as data:
        for held in ((data["nudges"].get(session_id) or {}).get("steps") or {}).values():
            held["first_seen"] = None


def claim(state: cards.CardsState, session_id: str, now: float) -> bool:
    """Take the chat's one note of the day (compare and set under the cards lock)."""
    with state.locked() as data:
        row = data["nudges"].get(session_id)
        if row is None or now - (row.get("at") or 0) < CHAT_GAP_S:
            return False
        row["at"] = now
        return True


def mark_asked(state: cards.CardsState, session_id: str, step_ids: list[str]) -> None:
    with state.locked() as data:
        held = (data["nudges"].get(session_id) or {}).get("steps") or {}
        for step_id in step_ids:
            if step_id in held:
                held[step_id]["asked"] = True


def quiet(conv: Any) -> bool:
    """Whether *conv* must not be woken: gone, archived, parked, reference or stopped."""
    return (
        conv is None
        or bool(getattr(conv, "archived", False))
        or labels.status_of(conv.labels) in (labels.REFERENCE, labels.PARKED)
        or bool(your_move.failed_conversations([conv]))
    )


#: The steps of one chat the user can act on now and has not replied to.
Steps = Callable[[str], Awaitable[list[dict[str, Any]]]]
Post = Callable[[str, str], Awaitable[str]]


async def sweep(
    *,
    chats: Any,
    steps: Steps,
    post: Post,
    clock: Callable[[], float] = time.time,
) -> list[str]:
    """One pass; answers the chats a note was posted into."""
    state = cards.shared_state()
    holding = await asyncio.to_thread(progress.user_step_sessions, progress.shared_state())
    with state.locked() as data:
        stamped = list(data["nudges"])
    posted: list[str] = []
    for session_id in dict.fromkeys([*holding, *stamped]):
        try:
            conv = await asyncio.to_thread(chats.get_conversation, session_id)
            now = clock()
            if conv is None or session_id not in holding:
                await asyncio.to_thread(observe, state, session_id, [], now)
                continue
            if quiet(conv):
                await asyncio.to_thread(rest, state, session_id)
                continue
            found = await steps(session_id)
            due = await asyncio.to_thread(observe, state, session_id, found, now)
            if not due or not await asyncio.to_thread(claim, state, session_id, now):
                continue
            named = [s for s in found if s["id"] in due][:MAX_NAMED]
            # Read again: the chat may have stopped during the reads above, and a post into a
            # stopped chat can start its runner again.
            if quiet(await asyncio.to_thread(chats.get_conversation, session_id)):
                await asyncio.to_thread(rest, state, session_id)
                continue
            if await post(session_id, note_text(named)) == "posted":
                await asyncio.to_thread(mark_asked, state, session_id, [s["id"] for s in named])
                posted.append(session_id)
        except Exception:  # noqa: BLE001 (one chat's failure must not stop the others)
            _logger.warning("waiting nudge: could not process %s", session_id, exc_info=True)
    return posted


async def live_steps(session_id: str) -> list[dict[str, Any]]:
    """:data:`Steps` from the server's own progress view, read as the chat's owner."""
    from ae_omni_policies import router

    await router.settle_delivered(session_id)
    owner = await asyncio.to_thread(router._owner_identity.owner, session_id)
    view = await router._progress_view(session_id, owner)
    covered = await asyncio.to_thread(cards.covered_ids, cards.shared_state(), session_id)
    found = progress.actionable_user_steps(view, covered)
    if not found:
        return []
    texts = await asyncio.to_thread(
        router._delivered_texts, session_id, min(s["at"] for s in found)
    )
    return [s for s in found if not progress.answered_by(texts, [f"[step {s['id']}]"], s["at"])]


async def _run(app: FastAPI, lock: auto_archive.SweepLock) -> None:
    from omnigent.runtime import get_conversation_store

    identity = merge_watch.OwnerIdentity()

    async def post(session_id: str, text: str) -> str:
        return await merge_watch.post_live(app, identity, session_id, text, follow=False)

    try:
        while True:
            await asyncio.sleep(SWEEP_INTERVAL_S)
            try:
                if lock.acquire():
                    await sweep(chats=get_conversation_store(), steps=live_steps, post=post)
            except Exception:  # noqa: BLE001 (a failed pass must not end the loop for good)
                _logger.warning("waiting nudge: a pass failed", exc_info=True)
    finally:
        lock.release()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the pass for the life of the server. Without a state file there is nowhere to keep
    the stamps over a restart, so nothing is sent."""
    path = cards.state_path()
    task = None
    if enabled() and path is not None:
        lock = auto_archive.SweepLock.beside(path.with_name("ae-waiting-nudge"))
        task = asyncio.get_running_loop().create_task(_run(app, lock), name="ae-waiting-nudge")
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = ["claim", "lifespan_router", "observe", "sweep"]
