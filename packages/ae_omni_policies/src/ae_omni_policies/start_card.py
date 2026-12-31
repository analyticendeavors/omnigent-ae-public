"""The swap card's facts: which chats are at work, why each counts, and one press per hold.

Why (2026-12-18, session limit step 6): the slot limit's question was an approval card in the
chat, in code words, with no sign of the held message. The owner voted for a card above the
message box that says how many chats are at work, offers Start it and Not now, and lists each
chat at work with a Park it button. This module answers what that card shows, from the one count
(:func:`sessions.slot_count`), and makes a press count once when two devices press.

The why of each chat reads the same signals :func:`sessions.split_working` reads, so the card
never says a chat is at work for a reason the count does not use.

:data:`ENABLED_ENV` set to ``0`` turns the card off: ``GET /v1/ae/start-card`` answers
``on: false``, the page shows the approval card as before, and the press route refuses.
:data:`MOON_ENV` set to ``0`` turns the sidebar's moon off (``moon`` on ``GET /v1/ae/capacity``).
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Mapping, Sequence
from typing import Any

from omnigent.entities.conversation import Conversation
from omnigent.stores.conversation_store import runner_seen_is_fresh

from ae_omni_policies import sessions

#: ``0`` keeps the approval card in the chat (the prompt before 2026-12-18).
ENABLED_ENV = "AE_START_CARD"
#: ``0`` keeps every working row's play icon, resting or not.
MOON_ENV = "AE_RESTING_MOON"

ANSWERING = "answering now"
JOB = "a job is running"
HELPER = "a helper is at work"
#: Presses remembered per process; a hold id is never reused, so old ones only cost memory.
PRESSED_KEEP = 1024

_lock = threading.Lock()
_pressed: dict[str, tuple[float, str]] = {}


def _on(name: str, environ: Mapping[str, str] | None = None) -> bool:
    env = environ if environ is not None else os.environ
    return (env.get(name) or "").strip() != "0"


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the swap card replaces the approval card."""
    return _on(ENABLED_ENV, environ)


def moon(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the sidebar draws a moon on resting chats."""
    return _on(MOON_ENV, environ)


def _runs(row: Conversation, now: float) -> bool:
    return runner_seen_is_fresh(row.runner_last_seen, int(now)) and row.live_status in (
        "running",
        "waiting",
    )


def _job(row: Conversation, now: float) -> bool:
    from ae_omni_policies.background_shells import pending as has_shells

    return runner_seen_is_fresh(row.runner_last_seen, int(now)) and bool(has_shells(row))


def why(row: Conversation, group: Sequence[Conversation], now: float) -> str:
    """One line on why *row* counts: its own turn, a job, a helper, else how long it was quiet."""
    if _runs(row, now):
        return ANSWERING
    if _job(row, now):
        return JOB
    others = [member for member in group if member.id != row.id]
    quiet = sessions.quiet_s() or float("inf")
    if (
        any(_runs(m, now) or _job(m, now) or now - sessions.last_moved(m) < quiet for m in others)
        and now - sessions.last_moved(row) >= 60
    ):
        return HELPER
    minutes = int(max(0, now - sessions.last_moved(row)) // 60)
    return f"quiet for {minutes} min" if minutes else "moved a moment ago"


def chats(
    rows: Sequence[Conversation],
    count: sessions.SlotCount,
    mine: set[str] | None,
    now: float | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """The chats holding a slot, oldest start first, as ``{id, title, why}``, and how many of
    them are another user's (counted, never named). *mine* ``None`` means every row is the
    caller's (a single-user server)."""
    stamp = time.time() if now is None else now
    groups = sessions.activity_groups(rows)
    shown: list[dict[str, Any]] = []
    others = 0
    for row in count.working:
        if row.id not in count.held:
            continue
        if mine is not None and row.id not in mine:
            others += 1
            continue
        shown.append(
            {
                "id": row.id,
                "title": sessions.display_title(row),
                "why": why(row, groups.get(row.id, [row]), stamp),
            }
        )
    return shown, others


def press(hold_id: str, key: str = "", now: float | None = None) -> bool:
    """Record the one press of *hold_id*'s card, as *key* (what was pressed); ``False`` when it
    was pressed already."""
    stamp = time.time() if now is None else now
    with _lock:
        if hold_id in _pressed:
            return False
        _pressed[hold_id] = (stamp, key)
        while len(_pressed) > PRESSED_KEEP:
            del _pressed[min(_pressed, key=lambda name: _pressed[name][0])]
        return True


def pressed_as(hold_id: str) -> str | None:
    """The key *hold_id*'s card was pressed with, or ``None`` when this process saw no press."""
    with _lock:
        found = _pressed.get(hold_id)
        return found[1] if found else None


def unpress(hold_id: str) -> None:
    """Forget a press that changed nothing (its card closed meanwhile), so a retry may go."""
    with _lock:
        _pressed.pop(hold_id, None)


def reset() -> None:
    """Forget every press (tests)."""
    with _lock:
        _pressed.clear()


__all__ = [
    "ENABLED_ENV",
    "MOON_ENV",
    "chats",
    "enabled",
    "moon",
    "press",
    "pressed_as",
    "reset",
    "unpress",
    "why",
]
