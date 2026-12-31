"""Messages the slot limit asks about, saved on the server until the owner answers.

Why (2026-12-17): a message over the limit waited inside the sender's request. A closed page, a
slow answer or a restart ended that request, the gate read the end as "no", and the words were
gone. Now the message is written to the cards state file (``ae-cards.json``, key ``held``) first,
the request is answered ``held`` at once, and one task per hold keeps the approval card open. The
press goes through the ordinary resolve route, so every place that can answer a card still can.

The promise: a message the owner sends from the app is never lost and never sent twice by the
server, order is kept, and nothing passes the slot question without a press from someone with edit
access to the chat (the level the approval card's resolve route asks) unless the chat became open
another way. A "not now" still returns each line to the person who typed it. A line whose arrival
the server cannot know is marked ``unsure`` and never posted again.

State, per hold: ``held`` (the card is open), ``releasing`` (lines are going out, ``sending_at``
written before each post), ``returned`` (no card; a device collects the words through
``GET /v1/ae/held``, ``take`` and ``ack``). ``delivered`` remembers sent ids for
:data:`DELIVERED_KEEP_S`, so a client that retries a delivered line is answered, not obeyed.

Giving back (2026-12-17, after review: a browser that kept its own record of what it took could
delete words no box held): this file owns the record. A hold can mix senders, and each person
sees, takes and deletes only the lines they typed, whoever else may open the chat.

* ``take`` claims the caller's lines for :data:`TAKE_LEASE_S` under a random ``take_id``. The page
  reads the pictures, renews with that id, and puts the words in the box only when the renewal
  succeeds, so a slow device that lost its claim inserts nothing. ``taken_before`` says that an
  earlier claim was never acknowledged: the words may already be in another box.
* ``ack`` deletes the named lines of that claim, and answers no when the disk did not take it.
* An ``unsure`` line is never claimed. It stays listed, pictures and all, until the person
  dismisses it, which is an ``ack`` of that one line without a claim.

Only an ask by the slot limit alone, on a message the app itself sent
(:func:`ae_omni_policies.auth.browser_problem`), is saved; everything else keeps the ordinary
gate. A server without a state file on disk saves nothing.

One server process only: the sets of chats with a hold, the delivered ids and the release
tokens live in this process's memory.

The app shows each waiting line as the person's own message, with a short note under it. Every
line has a ``stable_id`` (minted here when its sender gave none), which the real message or its
receipt carries too, and :func:`delivered` tells a page which of them went in.

:data:`ENABLED_ENV` set to ``0`` switches this off; it is on by default. Off, the hooks are not
registered and every hold left from before is ``returned`` at boot; the three routes stay on either
way.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import APIRouter, FastAPI, Request
from omnigent.server.auth import RESERVED_USER_LOCAL

from ae_omni_policies import (
    archived_return,
    auth,
    card_markers,
    cards,
    labels,
    merge_watch,
    slot_cap,
    slot_limit,
)

_logger = logging.getLogger(__name__)

ENABLED_ENV = "AE_HELD_MESSAGES"
PASS_HEADER = "x-ae-hold-pass"
CARD_PREFIX = "elicit_hold_"
MAX_LINES = 50
MAX_BYTES = 256 * 1024
DELIVERED_KEEP_S = 24 * 3600
#: A runner start can take minutes; the loopback's usual 30 s would read as "unclear".
POST_TIMEOUT_S = 300.0
#: How often a waiting hold looks at its chat: opened another way, archived or deleted.
POLL_S = 10.0
#: How long one wait on the card lasts before the same card is published again.
CARD_WAIT_S = 3600.0
#: How long a device has to put taken words in its box before another may take them.
TAKE_LEASE_S = 60.0
#: The policy's name in ``config/server.yaml``; a copy saved in Settings may have another.
POLICY_NAME = "ae_slot_cap"

HELD, RELEASING, RETURNED = "held", "releasing", "returned"
_ACTIVE = (HELD, RELEASING)
#: Lines a native chat never answers with a ``pending_id`` (nothing mirrors them back).
_NO_PENDING_ID = re.compile(r"\s*/(btw|side)(\s|$)")

FULL = f"This chat already has {MAX_LINES} saved messages, or 256 KB of them."
NOT_SAVED = "The server could not save this message (its disk refused the write). Try again."
NOTE_DECLINED = "Not started. Your words are back."
NOTE_ARCHIVED = "The chat was archived before this message went in."
NOTE_OFF = "Saving messages was switched off on the server."
NOTE_UNSURE = "The server could not confirm the first line arrived. Check the chat."
NOTE_DISK = "The server could not save its progress (its disk refused the write), so it stopped."
NOTE_NO_RUNNER = "The chat took one message but could not start. The rest was not sent."

Data = dict[str, Any]


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    env = environ if environ is not None else os.environ
    return (env.get(ENABLED_ENV) or "").strip() != "0"


# ---------------------------------------------------------------------------
# Store: every change is checked on disk inside the lock, and undone there if it is not

#: Chats with a hold in ``held`` or ``releasing``, and sent ids, so that an ordinary message
#: never reads the file.
_holding: set[str] = set()
_delivered: dict[str, float] = {}


def _holds(data: Data) -> dict[str, Data]:
    return data.setdefault("held", {})


def _saved(state: cards.CardsState, data: Data) -> bool:
    """Write *data* now; whether it is on disk."""
    state.checkpoint(data)
    return state.path is not None and not state._disk_behind


def _active(data: Data, session_id: str) -> Data | None:
    for hold in _holds(data).values():
        if hold["session_id"] == session_id and hold["state"] in _ACTIVE:
            return hold
    return None


def _size(holds: Iterable[Data]) -> tuple[int, int]:
    lines = [line for hold in holds for line in hold["lines"]]
    return len(lines), len(json.dumps(lines).encode())


def save(
    state: cards.CardsState,
    session_id: str,
    user: str | None,
    event: Data,
    *,
    create: bool,
    reason: str = "",
    policies: Iterable[str] = (),
    now: float | None = None,
) -> Data | None:
    """Add a line to the chat's active hold, or with *create* to a new one.

    ``None`` when there is nothing to join and *create* is false, else a verdict for
    :mod:`omnigent.server.ae_input_hold`: ``held``, ``duplicate`` or ``hold_refused``.
    """
    stamp = time.time() if now is None else now
    stable_id = event["data"].get("stable_id") or uuid.uuid4().hex
    event = {**event, "data": {**event["data"], "stable_id": stable_id}}
    with state.locked() as data:
        if stable_id in _delivered:
            return {"verdict": "duplicate"}
        hold = _active(data, session_id)
        if hold is None and not create:
            return None
        fresh = hold is None
        if hold is None:
            hold = {
                "id": uuid.uuid4().hex,
                "session_id": session_id,
                "state": HELD,
                "policies": list(policies),
                "reason": reason,
                "created_at": stamp,
                "note": None,
                "lines": [],
            }
        for line in hold["lines"]:
            if line["stable_id"] == stable_id:
                return {"verdict": "held", "hold_id": hold["id"], "line_id": line["id"]}
        line = {
            "id": uuid.uuid4().hex,
            "stable_id": stable_id,
            "user": user,
            "event": event,
            "saved_at": stamp,
            "sending_at": None,
            "unsure": False,
        }
        hold["lines"].append(line)
        _holds(data)[hold["id"]] = hold
        # Returned lines wait for a box, not for the limit: they must not block new ones.
        own = [
            h
            for h in _holds(data).values()
            if h["session_id"] == session_id and h["state"] in _ACTIVE
        ]
        count, size = _size(own)
        why = FULL if count > MAX_LINES or size > MAX_BYTES else None
        if why is None and not _saved(state, data):
            why = NOT_SAVED
        if why is not None:
            hold["lines"].remove(line)
            if fresh:
                del _holds(data)[hold["id"]]
            if why == NOT_SAVED:
                state.checkpoint(data)  # memory must forget the line too
            return {"verdict": "hold_refused", "reason": why, "joining": not fresh}
        _holding.add(session_id)
        return {"verdict": "held", "hold_id": hold["id"], "line_id": line["id"]}


def get(state: cards.CardsState, hold_id: str) -> Data | None:
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        return json.loads(json.dumps(hold)) if hold else None


def _theirs(hold: Data, user: str | None) -> list[Data]:
    """The lines *user* typed."""
    return [line for line in hold["lines"] if line["user"] == user]


def _seen_by(hold: Data, lines: list[Data]) -> Data:
    """A copy of *hold* for one person: *lines* only, and nobody's claim."""
    return json.loads(
        json.dumps({**{k: v for k, v in hold.items() if k != "takes"}, "lines": lines})
    )


def for_session(
    session_id: str, user: str | None, state: cards.CardsState | None = None
) -> list[Data]:
    """The lines *user* has waiting in a chat, by hold, oldest first (copies)."""
    with (state or cards.shared_state()).locked() as data:
        own = [h for h in _holds(data).values() if h["session_id"] == session_id]
        own.sort(key=lambda h: h["created_at"])
        return [_seen_by(h, lines) for h in own if (lines := _theirs(h, user))]


def delivered(stable_ids: Iterable[str]) -> list[str]:
    """Those of *stable_ids* that went in during the last day."""
    return [key for key in stable_ids if key in _delivered]


def begin(state: cards.CardsState, hold_id: str) -> bool:
    """``held`` to ``releasing``; ``False`` when that did not reach the disk."""
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        if hold is None or hold["state"] == RETURNED:
            return False
        hold["state"] = RELEASING
        if _saved(state, data):
            return True
        hold["state"] = HELD
        state.checkpoint(data)
        return False


def next_line(state: cards.CardsState, hold_id: str, now: float) -> Data | None:
    """The next line, marked as being sent on disk; ``None`` when there is nothing to post: none
    is left and the hold is gone, or the mark did not reach the disk and the rest is returned.
    It never waits for a second press: the owner has answered."""
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        if hold is None or hold["state"] != RELEASING:
            return None
        if not hold["lines"]:
            _drop(data, hold)
            return None
        line = hold["lines"][0]
        line["sending_at"] = now
        if _saved(state, data):
            return json.loads(json.dumps(line))
        _logger.warning("held messages: hold %s is given back, the disk refused", hold_id)
        _return(data, hold, NOTE_DISK, False)
        return None


def mark_delivered(state: cards.CardsState, hold_id: str, line_id: str, now: float) -> None:
    """Drop a sent line and remember its id, in one write."""
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        if hold is None:
            return
        sent = data.setdefault("delivered", {})
        for line in [x for x in hold["lines"] if x["id"] == line_id]:
            hold["lines"].remove(line)
            if line["stable_id"]:
                sent[line["stable_id"]] = now
                _delivered[line["stable_id"]] = now
        for book in (sent, _delivered):
            for key in [k for k, at in book.items() if now - at > DELIVERED_KEEP_S]:
                del book[key]


def _drop(data: Data, hold: Data) -> None:
    _holds(data).pop(hold["id"], None)
    _holding.discard(hold["session_id"])


def _return(data: Data, hold: Data, note: str, unsure: bool) -> None:
    _holding.discard(hold["session_id"])
    if not hold["lines"]:
        _drop(data, hold)
        return
    hold["state"] = RETURNED
    hold["note"] = note
    for line in hold["lines"]:
        line["sending_at"] = None
    hold["lines"][0]["unsure"] = unsure


def give_back(state: cards.CardsState, hold_id: str, note: str, *, unsure: bool = False) -> None:
    """``returned``: the words wait for a device. *unsure*: the first line may have arrived."""
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        if hold is not None and hold["state"] != RETURNED:
            _return(data, hold, note, unsure)


def drop(state: cards.CardsState, hold_id: str) -> None:
    """Forget a hold whose chat was deleted."""
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        if hold is not None:
            _drop(data, hold)


class NotSaved(Exception):
    """The disk refused a write that must not be lost; nothing changed."""


def note_park(state: cards.CardsState, hold_id: str, park_id: str) -> str | None:
    """Record on the hold, on disk, the chat the swap card parks for it, before it is parked.

    Returns the chat recorded already when there is one (the caller reuses it and parks nothing
    new), else ``None`` once *park_id* is written. ``None`` too when the hold is gone.

    :raises NotSaved: the record is not on disk; nothing may be parked, since a restart would not
        know of it and a later press could park a second chat.
    """
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        if hold is None:
            return None
        if hold.get("park_id"):
            return str(hold["park_id"])
        hold["park_id"] = park_id
        if _saved(state, data):
            return None
        del hold["park_id"]
        state.checkpoint(data)
        raise NotSaved


def forget_park(state: cards.CardsState, hold_id: str, park_id: str) -> None:
    """Drop the record of *park_id* when the park did not take, so another chat may be chosen."""
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        if hold is not None and hold.get("park_id") == park_id:
            del hold["park_id"]
            state.checkpoint(data)


def _answers(data: Data) -> dict[str, Data]:
    return data.setdefault("answered", {})


def note_answer(state: cards.CardsState, hold_id: str, key: str, now: float | None = None) -> None:
    """Record, on disk, how the swap card answered a hold (``start``, ``not_now`` or
    ``park:<id>``), so a repeat press after a restart is told apart from another answer
    (2026-12-18, step 6 fix check). Written before the card is settled, into a book beside
    ``delivered`` (PR 964 fix round 1): delivering the message drops the hold, and the answer
    must outlive it. Kept for :data:`DELIVERED_KEEP_S`. A write the disk refused leaves a
    repeat refused, the safe side."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        if hold is None:
            return
        book = _answers(data)
        for old in [k for k, v in book.items() if stamp - v.get("at", 0) > DELIVERED_KEEP_S]:
            del book[old]
        book[hold_id] = {"key": key, "session_id": hold["session_id"], "at": stamp}
        state.checkpoint(data)


def forget_answer(state: cards.CardsState, hold_id: str) -> None:
    """Take back an answer the card did not take (it was settled another way meanwhile)."""
    with state.locked() as data:
        if _answers(data).pop(hold_id, None) is not None:
            state.checkpoint(data)


def answered_as(state: cards.CardsState, hold_id: str) -> Data | None:
    """The swap card's recorded answer for a hold, ``{key, session_id, at}``, even once the
    hold is gone; ``None`` when none was recorded."""
    with state.locked() as data:
        found = _answers(data).get(hold_id)
        return dict(found) if found is not None else None


def take(
    state: cards.CardsState,
    hold_id: str,
    user: str | None,
    take_id: str | None = None,
    now: float | None = None,
) -> Data | None:
    """Claim *user*'s lines of a returned hold for one device, or renew the claim *take_id*.

    ``None`` when the hold is not returned, another claim is younger than
    :data:`TAKE_LEASE_S`, or *take_id* is no longer the claim. Unsure lines are never part of it.

    :raises NotSaved: the claim is not on disk. Words given out on it could be sent as well by a
        restart that finds the older file.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        if hold is None or hold["state"] != RETURNED:
            return None
        lines = [line for line in _theirs(hold, user) if not line["unsure"]]
        takes = hold.setdefault("takes", {})
        key = user or ""
        old = takes.get(key)
        if not lines:
            return None
        if take_id is not None:
            if old is None or old["id"] != take_id:
                return None
            takes[key] = {**old, "at": stamp}
        elif old is not None and stamp - old["at"] < TAKE_LEASE_S:
            return None
        else:
            takes[key] = {"id": secrets.token_urlsafe(16), "at": stamp, "before": old is not None}
        claim = takes[key]
        if not _saved(state, data):
            if old is None:
                del takes[key]
            else:
                takes[key] = old
            state.checkpoint(data)
            raise NotSaved
        return {
            "hold": _seen_by(hold, lines),
            "take_id": claim["id"],
            "taken_before": claim["before"],
        }


def ack(
    state: cards.CardsState,
    hold_id: str,
    user: str | None,
    line_ids: Iterable[str],
    take_id: str | None = None,
) -> bool:
    """Delete the *line_ids* that *user* typed: with *take_id* the claimed ones, which are in a
    message box now; without it only unsure ones, which the person dismissed. ``False`` while the
    hold still waits or when the claim is another's; a line that is gone already is fine.

    :raises NotSaved: the lines are still there, and the caller must ask again.
    """
    wanted = set(line_ids)
    with state.locked() as data:
        hold = _holds(data).get(hold_id)
        lines = [x for x in _theirs(hold, user) if x["id"] in wanted] if hold else []
        if hold is None or not lines:
            return True
        takes = hold.get("takes") or {}
        claim = takes.get(user or "")
        if hold["state"] != RETURNED:
            return False
        if take_id is None:
            if not all(x["unsure"] for x in lines):
                return False
        elif claim is None or claim["id"] != take_id or any(x["unsure"] for x in lines):
            return False
        before = json.loads(json.dumps(hold))
        hold["lines"] = [x for x in hold["lines"] if x not in lines]
        if take_id is not None and all(x["unsure"] for x in _theirs(hold, user)):
            del takes[user or ""]
        if not hold["lines"]:
            del _holds(data)[hold_id]
        if _saved(state, data):
            return True
        _holds(data)[hold_id] = before
        state.checkpoint(data)
        raise NotSaved


def load(
    state: cards.CardsState, chat: Callable[[str], str], *, on: bool, now: float | None = None
) -> list[str]:
    """Read the file at boot; the ids of the holds to go on with.

    A line whose post was under way when the process ended is ``unsure``. With the switch off
    every hold is given back."""
    stamp = time.time() if now is None else now
    _holding.clear()
    _delivered.clear()
    with state.locked() as data:
        sent = data.setdefault("delivered", {})
        for key in [k for k, at in sent.items() if stamp - at > DELIVERED_KEEP_S]:
            del sent[key]
        _delivered.update(sent)
        for hold in list(_holds(data).values()):
            seen = chat(hold["session_id"])
            if seen == "gone":
                _drop(data, hold)
            elif hold["state"] == RETURNED:
                continue
            elif hold["lines"] and hold["lines"][0].get("sending_at"):
                _return(data, hold, NOTE_UNSURE, True)
            elif seen == "archived" or not on:
                _return(data, hold, NOTE_ARCHIVED if on else NOTE_OFF, False)
            else:
                _holding.add(hold["session_id"])
        return [h["id"] for h in _holds(data).values() if h["state"] in _ACTIVE]


# ---------------------------------------------------------------------------
# Reading what a post did

ARRIVED, STORED, REFUSED, UNCLEAR = "arrived", "stored", "refused", "unclear"


def _text(event: Mapping[str, Any]) -> str:
    content = event["data"].get("content")
    if isinstance(content, str):
        return content
    blocks = content if isinstance(content, list) else []
    return "\n".join(
        b["text"] for b in blocks if isinstance(b, dict) and isinstance(b.get("text"), str)
    )


def outcome(status: int, body: str, event: Mapping[str, Any], native: bool) -> tuple[str, str]:
    """``(what happened to a posted line, why)`` from the events route's answer."""
    try:
        answer = json.loads(body)
    except ValueError:
        answer = None
    answer = answer if isinstance(answer, dict) else {}
    error = answer.get("error")
    error = error if isinstance(error, dict) else {}
    if 400 <= status < 500 or (status == 503 and error.get("code") == "runner_unavailable"):
        return REFUSED, str(error.get("message") or f"The server answered {status}.")
    if not 200 <= status < 300:
        return UNCLEAR, f"The server answered {status}."
    if answer.get("denied") is True:
        return REFUSED, str(answer.get("reason") or "A policy refused this message.")
    if answer.get("queued") is not True:
        return UNCLEAR, "The server's answer could not be read."
    # Slash, /btw and /side lines never get a pending id.
    exempt = event["type"] != "message" or _NO_PENDING_ID.match(_text(event))
    if native and not exempt and answer.get("item_id") and not answer.get("pending_id"):
        return STORED, NOTE_NO_RUNNER
    return ARRIVED, ""


# ---------------------------------------------------------------------------
# The task per hold


class HeldMessages:
    """Keeps each hold's card open and is the only thing that releases it or gives it back.

    *card* publishes the hold's card and answers ``accept``, ``decline`` or ``None`` (cancelled
    or timed out); *settle* answers that card from here and says whether one was open; *chat*
    reads a chat as ``working``, ``open``, ``archived`` or ``gone``; *post* sends one line with a
    release token and answers what :func:`outcome` says. Injected, so tests need no server.
    """

    def __init__(
        self,
        state: Callable[[], cards.CardsState],
        *,
        card: Callable[[Data], Awaitable[str | None]],
        settle: Callable[[str, str], bool],
        chat: Callable[[str], str],
        post: Callable[[str, Data, str], Awaitable[tuple[str, str]]],
        poll_s: float = POLL_S,
        back: archived_return.Returner | None = None,
    ) -> None:
        self.state = state
        self._card = card
        self._settle = settle
        self._chat = chat
        self._post = post
        self._poll_s = poll_s
        self._back = back
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._go: dict[str, asyncio.Event] = {}
        self._saves: set[asyncio.Task[Any]] = set()
        self._passes: dict[str, tuple[str, Data]] = {}
        self._logged: set[str] = set()

    # -- the two hooks -----------------------------------------------------

    async def before(self, request: Request, session_id: str, body: Any) -> Data | None:
        if self._back is not None:
            await self._back.before(request, session_id)
        stable_id = body.data.get("stable_id")
        if session_id not in _holding and stable_id not in _delivered:
            return None
        user = await auth.require_ae_user(request)
        if (await auth.browser_problem(request, user))[0] is not None:
            return None
        return await self._keep(session_id, user, _event(body), create=False)

    async def on_ask(
        self, request: Request, session_id: str, body: Any, result: Any
    ) -> Data | None:
        from omnigent.server import ae_input_hold

        names = list(result.deciding_policies or [])
        ours = len(names) == 1 and names[0] in await asyncio.to_thread(slot_policy_names)
        token = request.headers.get(PASS_HEADER)
        if token is not None:
            if self._passes.get(token) != (session_id, _event(body)):
                return None
            del self._passes[token]
            if ours:
                return ae_input_hold.PASS
            return {"verdict": "deny", "reason": result.reason or "Another policy asks first."}
        if not ours:
            return None
        user = await auth.require_ae_user(request)
        why = (await auth.browser_problem(request, user))[0]
        if why is not None:
            if request.cookies and "authorization" not in request.headers:
                self._log_once(session_id, why)
            return None
        kept = await self._keep(
            session_id,
            user,
            _event(body),
            create=True,
            reason=result.reason or "Approval required",
            policies=names,
        )
        # A first message that cannot be saved gets the ordinary gate, as before. One that could
        # not join is refused: the gate would let it pass the messages that wait.
        if kept and kept["verdict"] == "hold_refused" and not kept["joining"]:
            return None
        return kept

    def _log_once(self, session_id: str, why: str) -> None:
        if session_id not in self._logged:
            self._logged.add(session_id)
            _logger.info("held messages: %s keeps the ordinary gate: %s", session_id, why)

    async def _keep(
        self, session_id: str, user: str | None, event: Data, *, create: bool, **why: Any
    ) -> Data | None:
        """Save, then start the hold's task, even when the sender hangs up meanwhile."""

        async def work() -> Data | None:
            kept = await asyncio.to_thread(
                save, self.state(), session_id, user, event, create=create, **why
            )
            if kept and kept["verdict"] == "held":
                self.start(kept["hold_id"])
                # An answer to one of the chat's cards always goes in, and takes the lines
                # before it along.
                if await asyncio.to_thread(
                    card_markers.is_card_answer, session_id, _text(event), time.time()
                ):
                    self._event(kept["hold_id"]).set()
            return kept

        task = asyncio.get_running_loop().create_task(work())
        self._saves.add(task)
        task.add_done_callback(self._saves.discard)
        return await asyncio.shield(task)

    # -- the task ----------------------------------------------------------

    def _event(self, hold_id: str) -> asyncio.Event:
        return self._go.setdefault(hold_id, asyncio.Event())

    def start(self, hold_id: str) -> None:
        if hold_id in self._tasks:
            return
        task = asyncio.get_running_loop().create_task(self._run(hold_id), name=f"hold-{hold_id}")
        self._tasks[hold_id] = task

        def done(_: asyncio.Task[None]) -> None:
            self._tasks.pop(hold_id, None)
            self._go.pop(hold_id, None)

        task.add_done_callback(done)

    async def stop(self) -> None:
        """Shutdown: the holds stay on disk and go on at the next boot."""
        await asyncio.gather(*self._saves, return_exceptions=True)
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, hold_id: str) -> None:
        while True:
            try:
                hold = await asyncio.to_thread(get, self.state(), hold_id)
                if hold is None or hold["state"] == RETURNED:
                    return
                if hold["state"] == HELD:
                    said = await self._ask(hold)
                    if said == "gone":
                        await asyncio.to_thread(drop, self.state(), hold_id)
                        return
                    if said in ("decline", "archived"):
                        note = NOTE_DECLINED if said == "decline" else NOTE_ARCHIVED
                        await asyncio.to_thread(give_back, self.state(), hold_id, note)
                        return
                    if said != "accept":
                        await asyncio.sleep(min(1.0, self._poll_s))
                        continue  # cancelled or timed out: the same card again
                    if not await asyncio.to_thread(begin, self.state(), hold_id):
                        await asyncio.to_thread(give_back, self.state(), hold_id, NOTE_DISK)
                        return
                await self._release(hold)
            except Exception:  # noqa: BLE001 (the hold must outlive one bad round)
                _logger.warning("held messages: hold %s failed a round", hold_id, exc_info=True)
                await asyncio.sleep(self._poll_s)

    async def _ask(self, hold: Data) -> str | None:
        """Keep the card open until it is answered or the chat settles it another way."""
        go = self._event(hold["id"])
        card = asyncio.ensure_future(self._card(hold))
        try:
            while True:
                nudge = asyncio.ensure_future(go.wait())
                await asyncio.wait(
                    {card, nudge}, timeout=self._poll_s, return_when=asyncio.FIRST_COMPLETED
                )
                nudge.cancel()
                if card.done():
                    return card.result()
                seen = await asyncio.to_thread(self._chat, hold["session_id"])
                if go.is_set() and seen not in ("gone", "archived"):
                    seen = "working"
                if seen == "open":
                    continue
                # Answer the card from here, or the chat keeps counting as waiting on the owner.
                opened = seen == "working"
                if self._settle(hold["id"], "accept" if opened else "decline"):
                    await card
                    return "accept" if opened else seen
                await asyncio.sleep(min(0.05, self._poll_s))  # not published yet
        finally:
            if not card.done():
                card.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await card

    async def _release(self, hold: Data) -> None:
        """Post every line in order, once. Stops at the first that did not plainly arrive."""
        hold_id, session_id = hold["id"], hold["session_id"]
        while True:
            if await asyncio.to_thread(self._chat, session_id) in ("gone", "archived"):
                await asyncio.to_thread(give_back, self.state(), hold_id, NOTE_ARCHIVED)
                return
            line = await asyncio.to_thread(next_line, self.state(), hold_id, time.time())
            if line is None:
                return
            token = secrets.token_urlsafe(32)
            self._passes[token] = (session_id, line["event"])
            try:
                said, why = await self._post(session_id, line, token)
            except Exception as exc:  # noqa: BLE001 (no answer: it may have arrived)
                _logger.warning("held messages: a post to %s failed", session_id, exc_info=True)
                said, why = UNCLEAR, repr(exc)
            finally:
                self._passes.pop(token, None)
            if said in (ARRIVED, STORED):
                await asyncio.to_thread(
                    mark_delivered, self.state(), hold_id, line["id"], time.time()
                )
            if said == ARRIVED:
                continue
            if said == REFUSED and (await asyncio.to_thread(self._chat, session_id) == "gone"):
                await asyncio.to_thread(drop, self.state(), hold_id)
                return
            note = NOTE_UNSURE if said == UNCLEAR else why
            await asyncio.to_thread(give_back, self.state(), hold_id, note, unsure=said == UNCLEAR)
            return


def _event(body: Any) -> Data:
    """The client's event as it is saved and posted again."""
    return json.loads(body.model_dump_json(exclude_none=True, exclude={"created_by"}))


def slot_policy_names() -> set[str]:
    """The names the slot limit asks under: the seeded one and any saved in Settings."""
    names = {POLICY_NAME}
    store = slot_limit.current_store()
    if store is not None:
        names |= {p.name for p in store.list_defaults() if p.handler == slot_limit.HANDLER}
    return names


# ---------------------------------------------------------------------------
# Live wiring


def _read_chat(session_id: str) -> str:
    from omnigent.runtime import get_conversation_store

    try:
        conv = get_conversation_store().get_conversation(session_id)
    except slot_cap.STORE_ERRORS:
        _logger.warning("held messages: could not read %s", session_id, exc_info=True)
        return "open"
    if conv is None:
        return "gone"
    if conv.archived:
        return "archived"
    return "working" if labels.status_of(conv.labels) == labels.WORKING else "open"


class _NeverLeaves:
    """The request a card's wait watches for a hang-up; a saved message has no sender to lose."""

    async def receive(self) -> Any:
        await asyncio.Event().wait()


async def _publish_card(hold: Data) -> str | None:
    """Publish the hold's card and wait for the press. Its parameters never change, or a press
    between two waits would not match and be lost."""
    from omnigent.runtime import get_conversation_store
    from omnigent.server.routes._sessions.orchestration import (
        _publish_and_wait_for_harness_elicitation,
    )
    from omnigent.server.schemas import ElicitationRequestParams

    verdict = await _publish_and_wait_for_harness_elicitation(
        _NeverLeaves(),  # type: ignore[arg-type]
        session_id=hold["session_id"],
        params=ElicitationRequestParams(
            mode="form",
            message=hold["reason"],
            requestedSchema={},
            phase="request",
            policy_name=(hold["policies"] or [POLICY_NAME])[0],
            content_preview="",
        ),
        timeout_s=CARD_WAIT_S,
        conversation_store=get_conversation_store(),
        elicitation_id=CARD_PREFIX + hold["id"],
    )
    return verdict.action if verdict is not None else None


def _settle_card(hold_id: str, action: str) -> bool:
    from omnigent.server._elicitation_registry import _harness_elicitation_registry
    from omnigent.server.schemas import ElicitationResult

    future = _harness_elicitation_registry.get(CARD_PREFIX + hold_id)
    if future is None or future.done():
        return False
    future.set_result(ElicitationResult(action=action))
    return True


def card_open(hold_id: str) -> bool:
    """Whether the hold's card waits for a press now (published and not answered)."""
    from omnigent.server._elicitation_registry import _harness_elicitation_registry

    future = _harness_elicitation_registry.get(CARD_PREFIX + hold_id)
    return future is not None and not future.done()


def settle_card(hold_id: str, action: str) -> bool:
    """Answer the hold's card from the server (the swap card's press); whether one was open."""
    return _settle_card(hold_id, action)


def _poster(app: FastAPI) -> Callable[[str, Data, str], Awaitable[tuple[str, str]]]:
    identity = merge_watch.OwnerIdentity()

    def is_native(session_id: str) -> bool:
        from omnigent.runtime import get_conversation_store
        from omnigent.server.routes._sessions.orchestration import _is_native_terminal_session

        conv = get_conversation_store().get_conversation(session_id)
        return conv is not None and _is_native_terminal_session(conv)

    async def post(session_id: str, line: Data, token: str) -> tuple[str, str]:
        # The single user is never named in a header: the server refuses the reserved name.
        user = None if line["user"] == RESERVED_USER_LOCAL else line["user"]
        headers = await identity.headers_for_user(user)
        if headers is None:
            return REFUSED, "The server cannot act as the person who sent this."
        native = await asyncio.to_thread(is_native, session_id)
        try:
            # The in-process transport ignores its timeout, so the limit is kept here.
            response = await asyncio.wait_for(
                merge_watch._call(
                    app,
                    "POST",
                    f"/v1/sessions/{session_id}/events",
                    {**headers, PASS_HEADER: token},
                    line["event"],
                    timeout=POST_TIMEOUT_S,
                ),
                POST_TIMEOUT_S,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            return REFUSED, f"The server could not be reached ({exc!r})."
        return outcome(response.status_code, response.text, line["event"], native)

    return post


async def _answering(app: FastAPI) -> None:
    """Wait until the server answers requests: lifespans run before it does."""
    while True:
        with contextlib.suppress(httpx.HTTPError):
            if (await merge_watch._call(app, "GET", "/health", {})).status_code == 200:
                return
        await asyncio.sleep(1.0)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    from omnigent.server import ae_input_hold

    on = enabled()
    back = archived_return.Returner(app, waiting=_holding.__contains__)
    archived_return.use(back)
    waiting = await asyncio.to_thread(load, cards.shared_state(), _read_chat, on=on)
    if not on:
        _logger.info("held messages off (%s is 0)", ENABLED_ENV)

        async def never_asks(*_: Any) -> None:
            return None

        # Typing into an archived chat brings it back with saving off too.
        async def only_back(request: Request, session_id: str, _: Any) -> None:
            await back.before(request, session_id)

        ae_input_hold.register_input_hold(only_back, never_asks)
        try:
            yield
        finally:
            ae_input_hold.reset_input_hold()
            archived_return.use(None)
        return
    box = HeldMessages(
        cards.shared_state,
        card=_publish_card,
        settle=_settle_card,
        chat=_read_chat,
        post=_poster(app),
        poll_s=POLL_S,
        back=back,
    )

    async def resume() -> None:
        await _answering(app)
        for hold_id in waiting:
            box.start(hold_id)

    ae_input_hold.register_input_hold(box.before, box.on_ask)
    starter = asyncio.get_running_loop().create_task(resume(), name="ae-held-messages")
    try:
        yield
    finally:
        ae_input_hold.reset_input_hold()
        archived_return.use(None)
        starter.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await starter
        await box.stop()


#: No routes; included for its lifespan (the three routes are in ``router.py``).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = [
    "HeldMessages",
    "NotSaved",
    "ack",
    "answered_as",
    "card_open",
    "enabled",
    "for_session",
    "forget_answer",
    "forget_park",
    "get",
    "lifespan_router",
    "note_answer",
    "note_park",
    "outcome",
    "settle_card",
    "take",
]
