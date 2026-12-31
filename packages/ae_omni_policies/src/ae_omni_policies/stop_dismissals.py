"""The owner's dismissals of stopped chats (round 4 part S1.6, 2026-12-11).

Why: a chat that failed on a machine-injected turn after its work merged sat first in every list
with no way to clear it. A dismissal is kept here, in the server's own cards state file (key
``stop_dismissals``), so no agent can write it: the only writer is the owner's browser through
``POST /v1/ae/stopped/dismiss``. A label would have been writable by any agent, and writing a
label moves ``updated_at`` anyway.

Identity: ``{session_id: {episode, updated_at, at}}``. ``episode`` is :func:`your_move.episode_key`
(the runner and reason code of the failure) and ``updated_at`` is the chat's own stamp at the
moment it was dismissed. A dismissal hides the chat only while both still match, so a chat that
fails again (a new failure moves its stamp, often its reason) shows again. A later write to a
failed chat moves the stamp too and so shows it again: it fails open, never hiding work. A
chat seen not stopped by :func:`your_move.stopped_conversations` loses its dismissal (a failure
that repeats the same runner and reason without a write in between would otherwise stay hidden),
and an entry is never pruned by age alone, only by that or the cap.

Every read here touches a file: callers run it in a thread, never on the event loop.

The filter sits inside :func:`your_move.stopped_conversations`, the one list the brief, the
master alerts, the families and the waiting list all read, so they agree. That function is called
from threads and in loops, so the read is kept in memory and refreshed only when the file or a
write here changes it.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from ae_omni_policies import cards

MAX_ENTRIES = 2000

_lock = threading.Lock()
_writes = 0
#: ``(state id, file mtime, writes, entries)`` of the last read.
_seen: tuple[int, int | None, int, dict[str, dict[str, Any]]] | None = None


def _mtime(state: cards.CardsState) -> int | None:
    if state.path is None:
        return None
    try:
        return os.stat(state.path).st_mtime_ns
    except OSError:
        return None


def entries(state: cards.CardsState | None = None) -> dict[str, dict[str, Any]]:
    """Every dismissal, by chat (a copy), reread only when the state changed."""
    global _seen
    held = state or cards.shared_state()
    stamp = (id(held), _mtime(held), _writes)
    with _lock:
        if _seen is not None and _seen[:3] == stamp:
            return dict(_seen[3])
    with held.locked() as data:
        found = {k: dict(v) for k, v in data.get("stop_dismissals", {}).items()}
    with _lock:
        _seen = (*stamp, found)
    return dict(found)


def is_dismissed(entry: dict[str, Any] | None, episode: str, updated_at: float) -> bool:
    """Whether *entry* still covers the failure named by *episode* and *updated_at*."""
    return (
        entry is not None
        and entry.get("episode") == episode
        and float(entry.get("updated_at") or 0) == float(updated_at or 0)
    )


def dismiss(
    state: cards.CardsState,
    session_id: str,
    episode: str,
    updated_at: float,
    now: float | None = None,
) -> None:
    """Record that the owner cleared this failure of *session_id*."""
    global _writes
    stamp = time.time() if now is None else now
    with state.locked() as data:
        held = data.setdefault("stop_dismissals", {})
        held[session_id] = {"episode": episode, "updated_at": float(updated_at or 0), "at": stamp}
        for key in sorted(held, key=lambda k: held[k].get("at") or 0)[
            : max(0, len(held) - MAX_ENTRIES)
        ]:
            del held[key]
    with _lock:
        _writes += 1


def forget(session_ids: list[str]) -> None:
    """Drop the dismissals of chats seen not stopped: their next failure is a new one, however
    alike the runner and reason (round 1 review, item 7). Never pruned by age alone (item 11):
    an unchanged failed chat must not come back because a month passed."""
    global _writes
    with cards.shared_state().locked() as data:
        held = data.setdefault("stop_dismissals", {})
        for sid in session_ids:
            held.pop(sid, None)
    with _lock:
        _writes += 1


def reset() -> None:
    """Forget the read (tests)."""
    global _seen
    with _lock:
        _seen = None
