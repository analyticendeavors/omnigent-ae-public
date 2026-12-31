"""Chats one chat asked to start while every slot was taken, waiting for the owner's press.

Why (2026-12-18, session limit step 7): a chat that called ``create_session`` at a full count got
``slots_full`` and stopped to ask, which stopped the master chat for the length of the question.
Now the start is saved here, the tool answers at once that it waits on a card, and the asking chat
keeps working. The owner sees the swap card in that chat's action bar; Start it (or Park it) makes
the server start the chat once and tell the asking chat its link in a server note, and Not now
drops the start and tells the chat it was declined.

Saved in the cards state file (``ae-cards.json``, key ``start_requests``), each change checked on
disk inside the lock, the way :mod:`ae_omni_policies.held_messages` keeps its holds. A record:
``id``, ``session_id`` (the chat that asked), ``user``, ``title``, ``key`` (the create's session
key, which also makes the start itself idempotent), ``body`` (the create's arguments),
``asked_at``, ``state`` (:data:`WAITING`, :data:`STARTED` or :data:`DECLINED`), ``park_id`` (the
chat parked for it, written before the park), ``answered`` (the press, once settled),
``started_id`` and ``settled_at``. A settled record is kept for :data:`KEEP_S`, so a repeat of the
same press is answered as done.

Fix round 1 (2026-12-18, PR 964 review): ``started_id`` is written as soon as the chat exists,
before its brief, and ``brief_posted`` once the brief went in, so a retry after a failed brief
posts it once. The server note waits on the record (``note_text``, ``note_pending``,
``note_tried_at``, ``note_posted``) until it posted, so a restart or a failed post retries it
(:func:`claim_note`, at most once per :data:`NOTE_RETRY_S`). A start still waiting after
:data:`EXPIRE_S`, or whose asking chat is gone, is declined without a note (:func:`expire`).

:data:`ENABLED_ENV` set to ``0`` turns this off, and so does the swap card's own switch
(:data:`ae_omni_policies.start_card.ENABLED_ENV`): ``create_session`` then answers ``slots_full``
as before. Cards already waiting stay and can still be pressed.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Mapping
from typing import Any

from ae_omni_policies import cards, start_card
from ae_omni_policies.held_messages import NotSaved

#: ``0`` keeps ``slots_full`` for a start from a chat (the answer before 2026-12-18).
ENABLED_ENV = "AE_START_CARDS_FROM_CHATS"
WAITING, STARTED, DECLINED = "waiting", "started", "declined"
#: How long a settled record is kept to answer a repeat press.
KEEP_S = 24 * 3600
#: The press key a card's answers are recorded under in :mod:`ae_omni_policies.start_card`.
PRESS_PREFIX = "req:"
#: A start still waiting this long is declined without a note, so a retry files a fresh card.
EXPIRE_S = 7 * 24 * 3600
#: The least time between two tries of one record's server note.
NOTE_RETRY_S = 120.0
#: :func:`expire`'s answer: no press, the start was dropped.
EXPIRED = "expired"

Data = dict[str, Any]


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether a start from a chat at a full count waits on a card instead of ``slots_full``."""
    env = environ if environ is not None else os.environ
    return start_card.enabled(env) and (env.get(ENABLED_ENV) or "").strip() != "0"


def _all(data: Data) -> dict[str, Data]:
    return data.setdefault("start_requests", {})


def _saved(state: cards.CardsState, data: Data) -> bool:
    return state.wrote(data) and state.path is not None


def _copy(record: Data | None) -> Data | None:
    return json.loads(json.dumps(record)) if record is not None else None


def _prune(data: Data, now: float) -> None:
    every = _all(data)
    for key in [
        k for k, r in every.items() if r["state"] != WAITING and now - r["settled_at"] > KEEP_S
    ]:
        del every[key]


def file(
    state: cards.CardsState,
    session_id: str,
    user: str | None,
    title: str,
    key: str,
    body: Data,
    now: float | None = None,
) -> Data:
    """Save a start for the owner's card; a waiting one with the same *key* from the same chat
    is returned instead (a retry files no second card), with the retry's ``place`` if that
    differs: the owner's latest pick wins.

    :raises NotSaved: the disk refused; nothing is saved.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        _prune(data, stamp)
        for record in _all(data).values():
            if (
                record["state"] == WAITING
                and record["key"] == key
                and record["session_id"] == session_id
            ):
                if stamp - record["asked_at"] <= EXPIRE_S:
                    before = record["body"]
                    if before.get("place") == body.get("place"):
                        return _copy(record) or {}
                    # ``separate`` is an older tool's way to say standalone; the pick replaces it.
                    after = {k: v for k, v in before.items() if k not in ("place", "separate")}
                    if body.get("place") is not None:
                        after["place"] = body["place"]
                    record["body"] = after
                    if _saved(state, data):
                        return _copy(record) or {}
                    record["body"] = before
                    state.checkpoint(data)
                    raise NotSaved
                # Never pressed in a week: drop it and file afresh (a card is shown again).
                _settle_fields(record, EXPIRED, None, stamp)
        record = {
            "id": uuid.uuid4().hex,
            "session_id": session_id,
            "user": user,
            "title": title,
            "key": key,
            "body": body,
            "asked_at": stamp,
            "state": WAITING,
            "park_id": None,
            "answered": None,
            "started_id": None,
            "brief_posted": False,
            "settled_at": None,
            "note_text": None,
            "note_pending": False,
            "note_tried_at": None,
            "note_posted": False,
        }
        _all(data)[record["id"]] = record
        if _saved(state, data):
            return _copy(record) or {}
        del _all(data)[record["id"]]
        state.checkpoint(data)
        raise NotSaved


def get(state: cards.CardsState, request_id: str) -> Data | None:
    with state.locked() as data:
        return _copy(_all(data).get(request_id))


def waiting(state: cards.CardsState) -> list[Data]:
    """Every start still waiting for a press, oldest first (copies)."""
    with state.locked() as data:
        found = [r for r in _all(data).values() if r["state"] == WAITING]
        found.sort(key=lambda r: r["asked_at"])
        return [_copy(r) or {} for r in found]


def note_park(state: cards.CardsState, request_id: str, park_id: str) -> str | None:
    """Record, on disk, the chat Park it parks for this start, before it is parked.

    Returns the chat recorded already when there is one (reused, nothing new parked), else
    ``None`` once *park_id* is written, or when the record is gone.

    :raises NotSaved: the record is not on disk; nothing may be parked.
    """
    with state.locked() as data:
        record = _all(data).get(request_id)
        if record is None:
            return None
        if record.get("park_id"):
            return str(record["park_id"])
        record["park_id"] = park_id
        if _saved(state, data):
            return None
        record["park_id"] = None
        state.checkpoint(data)
        raise NotSaved


def forget_park(state: cards.CardsState, request_id: str, park_id: str) -> None:
    """Drop the record of *park_id* when it is not to be reused, so another chat may be chosen."""
    with state.locked() as data:
        record = _all(data).get(request_id)
        if record is not None and record.get("park_id") == park_id:
            record["park_id"] = None
            state.checkpoint(data)


def _settle_fields(record: Data, answered: str, started_id: str | None, now: float) -> None:
    record["state"] = STARTED if started_id else DECLINED
    record["answered"] = answered
    record["started_id"] = started_id
    record["settled_at"] = now


def note_started(state: cards.CardsState, request_id: str, session_id: str) -> bool:
    """Record, before its brief, the chat a press made, so a retry knows the brief may be owed.
    Whether it reached the disk."""
    with state.locked() as data:
        record = _all(data).get(request_id)
        if record is None:
            return False
        record["started_id"] = session_id
        record["brief_posted"] = False
        return _saved(state, data)


def note_brief(state: cards.CardsState, request_id: str) -> bool:
    """Record that the started chat's brief went in. Whether it reached the disk."""
    with state.locked() as data:
        record = _all(data).get(request_id)
        if record is None:
            return False
        record["brief_posted"] = True
        return _saved(state, data)


def settle(
    state: cards.CardsState,
    request_id: str,
    answered: str,
    *,
    started_id: str | None = None,
    note: str | None = None,
    now: float | None = None,
) -> bool:
    """Mark the start answered: :data:`STARTED` with *started_id*, else :data:`DECLINED`, with
    the server *note* waiting to be posted, in one write. Whether it reached the disk.

    A decline the disk refused is undone (the card stays and nothing is said). A start the disk
    refused stays in memory, since the chat exists: after a restart the session key finds it, and
    the note waits on the record, so this process never posts it twice. A record already settled
    is left as it is (its note is not armed again)."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        record = _all(data).get(request_id)
        if record is None:
            return False
        if record["state"] != WAITING:
            return record["state"] == (STARTED if started_id else DECLINED)
        before = dict(record)
        _settle_fields(record, answered, started_id, stamp)
        if started_id:
            record["brief_posted"] = True
        if note is not None:
            record["note_text"] = note
            record["note_pending"] = True
        if _saved(state, data):
            return True
        if not started_id:
            record.clear()
            record.update(before)
            state.checkpoint(data)
        return False


def expire(state: cards.CardsState, request_id: str, now: float | None = None) -> bool:
    """Decline a waiting start without a note: its asking chat is gone, or it waited
    :data:`EXPIRE_S`. Whether it was waiting."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        record = _all(data).get(request_id)
        if record is None or record["state"] != WAITING:
            return False
        _settle_fields(record, EXPIRED, None, stamp)
        state.checkpoint(data)
        return True


def claim_note(state: cards.CardsState, request_id: str, now: float | None = None) -> Data | None:
    """The record when its server note is owed and was not tried in the last
    :data:`NOTE_RETRY_S`; the try is written first, so it is made once per window."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        record = _all(data).get(request_id)
        if record is None or not record.get("note_pending") or not record.get("note_text"):
            return None
        tried = record.get("note_tried_at")
        if tried is not None and stamp - tried < NOTE_RETRY_S:
            return None
        record["note_tried_at"] = stamp
        state.checkpoint(data)
        return _copy(record)


def note_done(state: cards.CardsState, request_id: str) -> None:
    """The note posted, or will never post (the chat takes no notes): stop retrying it."""
    with state.locked() as data:
        record = _all(data).get(request_id)
        if record is not None:
            record["note_pending"] = False
            record["note_posted"] = True
            state.checkpoint(data)


def notes_owed(state: cards.CardsState) -> list[str]:
    """Ids of the records whose server note has not posted yet."""
    with state.locked() as data:
        return [rid for rid, r in _all(data).items() if r.get("note_pending")]


WAITING_TEXT = (
    "Nothing was started yet: every slot is taken, so the owner has a start card for it in this "
    "chat. Keep working on what you were doing. A server note in this chat brings you the link "
    "when the owner starts it, or says it was declined. Do not ask the user about it and do not "
    "start it again."
)


def started_note(title: str, session_id: str, path: str) -> str:
    """The server note into the asking chat once its start went in."""
    return (
        f"Server note: the owner pressed Start it on your start card. '{title}' is started as "
        f"session {session_id}, link {path}. Do not start it again."
    )


def declined_note(title: str) -> str:
    """The server note into the asking chat when the owner pressed Not now."""
    return (
        f"Server note: the owner pressed Not now on your start card. '{title}' was not started. "
        "Do not start it again unless the owner asks."
    )


__all__ = [
    "DECLINED",
    "ENABLED_ENV",
    "EXPIRED",
    "EXPIRE_S",
    "KEEP_S",
    "NOTE_RETRY_S",
    "PRESS_PREFIX",
    "STARTED",
    "WAITING",
    "WAITING_TEXT",
    "claim_note",
    "declined_note",
    "enabled",
    "expire",
    "file",
    "forget_park",
    "get",
    "note_brief",
    "note_done",
    "note_park",
    "note_started",
    "notes_owed",
    "settle",
    "started_note",
    "waiting",
]
