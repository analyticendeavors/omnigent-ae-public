"""The question guard: a chat that ends a turn listing questions it never filed is told so.

Added 2026-12-21. A chat listed three open questions in every reply for hours while the dock
said "All done": it had asked them in chat text only, so no card and no pop-up existed, and
nothing on the server could tell. The rule against that lived only in the tool descriptions.

At a turn end the guard reads the chat's last reply and counts its question lines
(:func:`question_lines`: a line that starts with ``Question:``, bullet or bold included). When
there are more of them than the chat has open question cards and pop-ups, the chat gets one
note that names the lines and asks it to file each one that still needs an answer.

* Posted as the chat's owner, only into that chat (no hand-off is followed).
* Once per set of question lines: a reply that repeats lines the chat was told about in the
  last :data:`WINDOW_S` gets nothing, and a chat gets at most :data:`MAX_NOTES` notes in any
  :data:`WINDOW_S`.
* Never to a stopped, parked, reference or archived chat, a helper, a sub-agent or a master
  chat, never after a turn that was stopped or failed, and never while the chat runs again.
* What was sent lives in the ``question_notes`` map of the cards store, claimed under the
  store's lock before the post, so a restart cannot send a second note. A post that could not
  be delivered gives its claim back and is tried at the next turn end.

Known gap: a question written without the word ``Question:`` is not seen. The count is a
count, so a chat with one open card and one new unfiled question is not told either.
Off with ``AE_QUESTION_GUARD=0``.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import itertools
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI

from ae_omni_policies import (
    cards,
    labels,
    master_chat,
    merge_watch,
    progress,
    sessions,
    waiting,
    waiting_nudge,
)
from ae_omni_policies.continuation import QUESTION_NOTE_REST, SERVER_NOTE_PREFIX

_logger = logging.getLogger(__name__)

ENABLED_ENV = "AE_QUESTION_GUARD"
#: The cards store map that holds what each chat was already told.
STATE_KEY = "question_notes"
#: Wait this long after the turn end before reading: the last reply is stored by another path
#: than the edge, and a message the user sends in the meantime starts the next turn.
SETTLE_S = 8.0
WINDOW_S = 24 * 3600
MAX_NOTES = 3
#: Question lines read from one reply, named in one note, and the characters shown of each.
MAX_LINES = 20
MAX_NAMED = 5
LINE_MAX = 200
#: Chats with a note in the window. Past this no new chat is told: a full map never drops a
#: chat's record, because the record is what keeps that chat from being told again.
MAX_CHATS = 500
#: Chats remembered as stopped or failed until they run again; the oldest go first.
MAX_BROKEN = 2000
#: The newest messages read to find the last reply.
READ_ITEMS = 8
#: A Claude native chat sends a Stop edge; its bare ``idle`` is a guess and never a turn end.
CLAUDE_NATIVE = "claude-code-native-ui"

_MARK = r"(?:\*\*|__)?"
_QUESTION = re.compile(
    r"^[ \t]*(?:(?:[-*+]|\d{1,3}[.)])[ \t]+)?"
    + _MARK
    + r"Question(?:[ \t]+\d{1,3})?"
    + _MARK
    + r"[ \t]*:"
    + _MARK
    + r"[ \t]*(\S.*)$"
)
_CLOSING_MARK = re.compile(r"[ \t]*(?:\*\*|__)$")
#: A code fence: backticks or tildes, three or more, and what follows them on the line.
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the note is sent (default on; ``0``, ``false``, ``off``, ``no`` turn it off)."""
    value = (environ if environ is not None else os.environ).get(ENABLED_ENV, "")
    return value.strip().lower() not in {"0", "false", "off", "no"}


def question_lines(text: str) -> list[str]:
    """The words after ``Question:`` on each line of *text* that starts with it, in order,
    each one once, at most :data:`MAX_LINES`. Fenced code and quoted lines are someone else's
    words and never count; a bare ``Question:`` heading has no words and is not a question."""
    found: dict[str, str] = {}
    opened: str | None = None  # the open fence
    for line in text.split("\n"):
        fence = _FENCE.match(line.rstrip())
        if opened is not None:
            # CommonMark: only the same character, at least as long, with nothing after it.
            if fence and fence[1].startswith(opened) and not fence[2].strip():
                opened = None
            continue
        # A backtick fence's info string holds no backtick, else it is inline code.
        if fence and not (fence[1][0] == "`" and "`" in fence[2]):
            opened = fence[1]
            continue
        if line.lstrip().startswith(">"):
            continue
        hit = _QUESTION.match(line.rstrip())
        if not hit:
            continue
        words = _CLOSING_MARK.sub("", " ".join(hit[1].split()))
        if re.search(r"\w", words) and len(found) < MAX_LINES:
            found.setdefault(words.lower(), words)
    return list(found.values())


def _mark_of(line: str) -> str:
    return hashlib.sha256(line.lower().encode()).hexdigest()[:16]


def note_text(lines: list[str], open_items: int) -> str:
    """The note for a reply whose question *lines* outnumber the chat's *open_items*. Its whole
    shape is ``continuation._WHOLE_QUESTION_NOTE``: change both together."""
    named = "; ".join(cards.quoted(line[:LINE_MAX]) for line in lines[:MAX_NAMED])
    more = len(lines) - MAX_NAMED
    rest = f" and {more} more" if more > 0 else ""
    count = "1 question" if len(lines) == 1 else f"{len(lines)} questions"
    held = {0: "none is", 1: "only 1 is"}.get(open_items, f"only {open_items} are")
    return (
        f"{SERVER_NOTE_PREFIX}: your last reply lists {count} for the user ({named}{rest}), and "
        f"{held} open as a question card or pop-up in this chat. {QUESTION_NOTE_REST}"
    )


def counts(conv: Any) -> bool:
    """Whether *conv* is a chat the guard is for: a chat of its own that may be woken."""
    return (
        not waiting_nudge.quiet(conv)
        and sessions.is_top_level(conv)
        and labels.orch_parent(conv.labels) is None
        and not master_chat.is_master(conv.id)
    )


def _told(held: Mapping[str, Any], session_id: str, floor: float) -> tuple[list, dict[str, Any]]:
    """What *session_id* was told after *floor*: the times of its notes, and its lines."""
    row = held.get(session_id)
    row = row if isinstance(row, dict) else {}
    notes = [at for at in row.get("notes") or [] if at > floor]
    seen = {mark: at for mark, at in (row.get("lines") or {}).items() if at > floor}
    return notes, seen


def claim(state: cards.CardsState, session_id: str, lines: list[str], now: float) -> list[str]:
    """Take the note for *lines* (compare and set under the cards lock) and answer the marks
    it took, for :func:`release`. Nothing is taken when every line was already named to this
    chat in the window, the chat has had its notes for the window, the map is full, or the
    stored file could not be read (a write then would replace it with what memory holds)."""
    marks = list(dict.fromkeys(_mark_of(line) for line in lines))
    floor = now - WINDOW_S
    with state.locked() as data:
        if state.read_failed:
            return []
        held = data[STATE_KEY]
        notes, seen = _told(held, session_id, floor)
        new = [mark for mark in marks if mark not in seen]
        if not new or len(notes) >= MAX_NOTES:
            return []
        if not notes:
            for sid in [s for s in held if s != session_id and not _told(held, s, floor)[0]]:
                del held[sid]
            if len(held) >= MAX_CHATS and session_id not in held:
                return []
        seen.update((mark, now) for mark in new)
        held[session_id] = {"notes": [*notes, now], "lines": seen}
        return new


def release(state: cards.CardsState, session_id: str, marks: list[str], at: float) -> None:
    """Give back a claim whose note was not delivered, so the next turn end tries again."""
    with state.locked() as data:
        row = data[STATE_KEY].get(session_id)
        if state.read_failed or not isinstance(row, dict):
            return
        row["lines"] = {m: t for m, t in (row.get("lines") or {}).items() if m not in marks}
        row["notes"] = [stamp for stamp in row.get("notes") or [] if stamp != at]
        if not row["notes"] and not row["lines"]:
            del data[STATE_KEY][session_id]


# ---------------------------------------------------------------------------
# What the guard reads


def _store() -> Any:
    from omnigent.runtime import get_conversation_store

    return get_conversation_store()


def _now() -> float:
    """The clock, as a function so tests can pin it."""
    return time.time()


def last_reply(session_id: str) -> str:
    """The text of the chat's newest message when the agent wrote it, else nothing: a reply
    with a user message after it is no longer the last word."""
    page = _store().list_items(session_id, limit=READ_ITEMS, order="desc", type="message")
    for item in page.data:
        role = getattr(item.data, "role", None)
        if role == "assistant":
            text = progress.message_text(item.data)
            if text.strip():
                return text
        elif role == "user":
            break
    return ""


def open_items(session_id: str) -> int:
    """How many question cards and pop-ups of its own *session_id* has open. A look card
    bound to a pull request is its Approve button, not a question, and does not count."""
    from omnigent.runtime import pending_elicitations

    held = sum(
        1
        for card in cards.open_cards(cards.shared_state())
        if card["session_id"] == session_id and not card.get("merge_pr")
    )
    found = waiting.popups(
        pending_elicitations.pending_session_ids(), pending_elicitations.snapshot_for
    )
    return held + sum(1 for p in found if p["owner"].removeprefix("conv_") == session_id)


Post = Callable[[str, str], Awaitable[str]]


async def check(session_id: str, post: Post) -> bool:
    """One turn end of *session_id*; answers whether a note was posted."""
    conv = await asyncio.to_thread(_store().get_conversation, session_id)
    if conv is None or not counts(conv):
        return False
    lines = question_lines(await asyncio.to_thread(last_reply, session_id))
    if not lines:
        return False
    held = await asyncio.to_thread(open_items, session_id)
    if len(lines) <= held:
        return False
    # Read again: the chat may have stopped during the reads above, and a post into a stopped
    # chat can start its runner again.
    conv = await asyncio.to_thread(_store().get_conversation, session_id)
    if conv is None or not counts(conv) or session_id in _running:
        return False
    state, now = cards.shared_state(), _now()
    marks = await asyncio.to_thread(claim, state, session_id, lines, now)
    if not marks:
        return False
    outcome = "retry"
    try:
        # A turn that started while the claim waited for the lock answers the reply itself.
        if session_id not in _running:
            outcome = await post(session_id, note_text(lines, held))
    finally:
        if outcome == "retry":
            await asyncio.to_thread(release, state, session_id, marks, now)
    return outcome == "posted"


# ---------------------------------------------------------------------------
# The turn edges

_running: set[str] = set()
#: Chats whose turn was stopped or failed, until they run again: the idle that trails such a
#: turn is not a turn end, and a note then would start a runner the owner just stopped.
_broken: dict[str, None] = {}
#: The newest turn end of each chat that still waits out :data:`SETTLE_S`. An older end, or
#: one a new turn overtook, finds another token here and does nothing.
_ends: dict[str, int] = {}
_tokens = itertools.count(1)
_tasks: set[asyncio.Task[None]] = set()
_loop: asyncio.AbstractEventLoop | None = None
_post: Post | None = None


def on_edge(edge: Any) -> None:
    """Turn-edge observer: note which chats run, and hand a finished turn to the loop."""
    sid, status = edge.session_id.removeprefix("conv_"), edge.status
    if status in ("running", "prompt"):
        _running.add(sid)
        _broken.pop(sid, None)
        _ends.pop(sid, None)
        return
    if status in ("failed", "interrupted"):
        _running.discard(sid)
        _ends.pop(sid, None)
        _broken[sid] = None
        while len(_broken) > MAX_BROKEN:
            _broken.pop(next(iter(_broken)), None)
        return
    if status == "waiting":
        _running.discard(sid)
        return
    if status != "idle":
        return
    _running.discard(sid)
    completed = bool(edge.turn_completed)
    if not completed and sid in _broken:
        return
    token = _ends[sid] = next(_tokens)
    if _loop is not None:
        with contextlib.suppress(RuntimeError):  # the loop closed under a late edge
            _loop.call_soon_threadsafe(_spawn, sid, completed, token)


def _spawn(session_id: str, turn_completed: bool, token: int) -> None:
    if _loop is None:  # queued before the lifespan ended
        return
    task = asyncio.get_running_loop().create_task(_stopped(session_id, turn_completed, token))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _stopped(session_id: str, turn_completed: bool, token: int) -> None:
    try:
        if not turn_completed:
            conv = await asyncio.to_thread(_store().get_conversation, session_id)
            wrapper = str((getattr(conv, "labels", None) or {}).get("omnigent.wrapper") or "")
            if conv is None or wrapper.startswith(CLAUDE_NATIVE):
                return
        await asyncio.sleep(SETTLE_S)
        if _ends.get(session_id) != token or session_id in _running or _post is None:
            return
        await check(session_id, _post)
    except Exception:  # noqa: BLE001 (a lost check costs one note, never the turn)
        _logger.warning("question guard: the turn end of %s failed", session_id, exc_info=True)
    finally:
        if _ends.get(session_id) == token:
            _ends.pop(session_id, None)


def reset() -> None:
    """Forget every chat's edges (shutdown and tests)."""
    _running.clear()
    _broken.clear()
    _ends.clear()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Hear the turn edges for the life of the server. Without a state file there is nowhere
    to keep what was sent over a restart, so nothing is sent."""
    global _loop, _post
    if not enabled() or cards.state_path() is None:
        yield
        return
    try:
        from omnigent.server import ae_turn_edges
    except ImportError:  # pragma: no cover - exercised only on an unpatched upstream
        _logger.info("question guard off: upstream has no turn-edge observers")
        yield
        return
    identity = merge_watch.OwnerIdentity()

    async def post(session_id: str, text: str) -> str:
        return await merge_watch.post_live(app, identity, session_id, text, follow=False)

    _loop, _post = asyncio.get_running_loop(), post
    ae_turn_edges.register_turn_edge_observer(on_edge)
    try:
        yield
    finally:
        ae_turn_edges.unregister_turn_edge_observer(on_edge)
        _loop = _post = None
        for task in list(_tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        _tasks.clear()  # a task that had just finished still waits for its discard callback
        reset()


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = [
    "check",
    "claim",
    "enabled",
    "lifespan_router",
    "note_text",
    "on_edge",
    "question_lines",
    "release",
]
