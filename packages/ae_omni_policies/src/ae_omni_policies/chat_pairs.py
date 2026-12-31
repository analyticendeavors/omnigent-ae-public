"""Which chat was opened as a child of which, and the free notes between the two (2026-12-24).

A chat and the chat that opened it as a child may message each other with ``post_message``
without the owner pressing Send, up to :data:`HOUR_CAP` and :data:`DAY_CAP` notes. The record
here is written only by the server's own create; no label ever grants it. ``ae.opened_by``,
which any agent can write, only narrows: cleared or changed, the pair is over.

State: ``{"pairs": {child_id: {"opener": id, "at": t}}, "sent": {child_id: [t, ...]}}``.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ae_omni_policies import preset_runs

STATE_FILE_ENV = "AE_CHAT_PAIRS_FILE"
STATE_FILE_NAME = "ae-chat-pairs.json"
#: Free notes per pair, both directions together. Measured 2026-12-24: the busiest hour so far
#: held 4 notes in one pair and 11 messages between a lead and its helper. The caps stop two
#: chats answering each other without end.
HOUR_CAP = 8
DAY_CAP = 30
HOUR_S = 3600
DAY_S = 86400
#: Pairs kept; the oldest is dropped past this.
PAIRS_CAP = 2000
#: Characters of the sender's title in the note's first line.
TITLE_CHARS = 80

_TITLE_DROP = re.compile(r"[\"`\[\](){}<>\u201c\u201d]")
_NOTE = re.compile(
    r"\A\s*Note from the chat \"[^\"\n]*\" \(/c/[\w-]+\), not from the user:[ \t]*\n\n"
)


def with_note(title: str, session_id: str, text: str) -> str:
    """*text* as a free note is posted: a first line that names the sending chat."""
    name = " ".join(_TITLE_DROP.sub("", title).split())[:TITLE_CHARS].strip() or session_id
    return f'Note from the chat "{name}" (/c/{session_id}), not from the user:\n\n{text}'


def strip_note(text: str) -> str:
    """The sender's own words of a posted free note; any other text as it came."""
    return _NOTE.sub("", text, count=1)


class PairsState(preset_runs.StateFile):
    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"pairs": {}, "sent": {}}

    def _clean(self, data: dict[str, Any]) -> dict[str, Any]:
        data["pairs"] = {
            child: row
            for child, row in data["pairs"].items()
            if isinstance(row, dict)
            and isinstance(row.get("opener"), str)
            and isinstance(row.get("at"), (int, float))
        }
        data["sent"] = {
            child: [t for t in times if isinstance(t, (int, float))]
            for child, times in data["sent"].items()
            if isinstance(times, list)
        }
        return data


def record(state: PairsState, child_id: str, opener_id: str, now: float | None = None) -> bool:
    """Keep that *child_id* was opened as a child of *opener_id*. ``False`` when the store
    cannot be read, so it is not overwritten, or the disk refused the write."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        if state.read_failed:
            return False
        before = dict(data["pairs"]), dict(data["sent"])
        pairs = data["pairs"]
        pairs[child_id] = {"opener": opener_id, "at": stamp}
        for old in sorted(pairs, key=lambda c: pairs[c]["at"])[: max(len(pairs) - PAIRS_CAP, 0)]:
            del pairs[old]
            data["sent"].pop(old, None)
        if not state.wrote(data):
            data["pairs"], data["sent"] = before
            state.checkpoint(data)
            return False
    return True


def find(
    state: PairsState, caller: str, target: str, latest: Callable[[str], str]
) -> list[tuple[str, str]] | None:
    """The ``(child_id, opener_id)`` records whose two chats, each at its *latest* successor,
    are exactly *caller* and *target*; ``None`` when the store cannot be read."""
    data, failed = state.snapshot()
    if failed:
        return None
    if caller == target:
        return []
    return [
        (child, row["opener"])
        for child, row in data["pairs"].items()
        if {latest(child), latest(row["opener"])} == {caller, target}
    ]


def take(state: PairsState, child_id: str, now: float | None = None) -> str:
    """Count one free note for *child_id*'s pair: ``free``, ``limit`` (nothing counted) or
    ``unavailable``."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        if state.read_failed:
            return "unavailable"
        sent = {
            child: kept
            for child, times in data["sent"].items()
            if (kept := [t for t in times if stamp - t < DAY_S])
        }
        mine = sent.get(child_id, [])
        if len(mine) >= DAY_CAP or sum(stamp - t < HOUR_S for t in mine) >= HOUR_CAP:
            return "limit"
        before = data["sent"]
        data["sent"] = sent | {child_id: [*mine, stamp]}
        if not state.wrote(data):
            data["sent"] = before
            state.checkpoint(data)
            return "unavailable"
    return "free"


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """:data:`STATE_FILE_ENV` (empty: memory only), else the ``/data`` file if ``/data`` exists."""
    env = environ if environ is not None else os.environ
    if STATE_FILE_ENV in env:
        raw = (env[STATE_FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: PairsState | None = None


def shared_state() -> PairsState:
    """The one state object per path the routes use."""
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = PairsState(path)
    return _shared


def reset_shared() -> None:
    """Forget the shared state object (tests)."""
    global _shared
    _shared = None
