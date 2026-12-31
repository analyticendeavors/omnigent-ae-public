"""Proof that the owner's pick was a click on a pop-up in his registered master chat (2026-11-27).

Every session on the box carries the owner's login, and the master chat reads text other
sessions wrote (titles, questions, option labels). So a pick that travels through the master
chat's agent proves nothing. Here the server records the pick itself: a **ticket** holds the
exact pop-up text and the allowed values; an elicitation observer (upstream patch 0216, the
registry :mod:`ae_omni_policies.child_wake` also uses) records a pick on a ticket only when the
verdict resolves a pop-up on the ticket's own master chat whose message equals the ticket's
frame, with action accept and one of the ticket's values. A later call that acts on the pick
presents the ticket and nothing else.

Rules, each held by ``tests/test_owner_confirm.py``:

- A ticket has a ``kind`` (``relay``, ``deploy``, ``hold_end``, ``close``, ``fix``,
  ``reply``, ``act``). Reading one needs the id, the expected kind and the caller's key; any
  mismatch reads as "no such ticket".
- The frame carries the ticket's own 4 character nonce (``ref 7Q2K``, an alphabet without
  look-alikes), so two tickets never share a frame and a pop-up matches only its own ticket.
- A ticket lives :data:`TTL_S` seconds and is used once. At most :data:`OPEN_CAP` are open per
  user; opening one never closes another.
- A pick of a *closing* value (Skip, Stop) closes the ticket, so skipping through a list never
  fills the cap.
- The first pick wins; the observer never raises into the resolve path.
- A ticket takes an answer only when :mod:`ae_omni_policies.browser_click` marked it as the
  owner's own browser or desktop app. Any other answer books nothing and closes nothing; the
  ticket notes why, stops counting toward the cap, and the call that acts on it says so. A
  server without that check (:func:`ae_omni_policies.browser_click.installed`) takes any
  caller's answer for every kind but ``fix``, ``reply`` and ``act``, which then book nothing.

Tickets live in memory. A server restart drops them; the owner is asked again.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, FastAPI

from ae_omni_policies import browser_click, walk_run

try:  # Patch 0216; absent on an unpatched upstream.
    from omnigent.server.elicitation_observers import (
        register_elicitation_observer,
        unregister_elicitation_observer,
    )
except ImportError:  # pragma: no cover - exercised only on an unpatched upstream
    register_elicitation_observer = None  # type: ignore[assignment]
    unregister_elicitation_observer = None  # type: ignore[assignment]

_logger = logging.getLogger(__name__)

#: Seconds a ticket stays usable.
TTL_S = 600.0
#: Open tickets one user may hold at once.
OPEN_CAP = 5
#: The most tickets kept per user, whatever their state (2026-11-30): flagged and closed ones
#: sit outside :data:`OPEN_CAP`, so a prepare loop would otherwise grow the store.
HELD_CAP = 50
#: No 0, 1, I, L or O: a nonce is read aloud and compared by eye.
NONCE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
NONCE_LEN = 4
#: The key of the one field the master chat's pop-up carries (``ask_user`` uses the same).
FIELD = "choice"
#: The ticket kind whose pick carries one tick per list row (:mod:`ae_omni_policies.finished`).
CLOSE_KIND = "close"
#: The kind of the watcher's fix list (:mod:`ae_omni_policies.watch_fix`).
FIX_KIND = "fix"
#: A Draft reply post (2026-12-11, :mod:`ae_omni_policies.community_draft`): like ``fix``, it books
#: only the owner's own browser click, also on a server where the browser check is not installed.
REPLY_KIND = "reply"
#: An issues Review proposal (2026-12-18, :mod:`ae_omni_policies.review_act`): a GitHub write
#: proposed by a chat that read outside text, so it too books only the owner's own click.
ACT_KIND = "act"
#: Kinds that always need the browser click (:func:`_unclicked`).
CLICK_ONLY_KINDS = frozenset({FIX_KIND, REPLY_KIND, ACT_KIND})
#: The kinds whose pick carries one tick per list row. A ticket is read by its own kind.
ROW_KINDS = frozenset({CLOSE_KIND, FIX_KIND})
#: The key of the question card's data inside a pop-up schema (2026-11-29).
CARD_KEY = "x-ae-card"

_clock: Callable[[], float] = time.monotonic


class TicketError(ValueError):
    """A ticket could not be opened; the message is a plain sentence for the owner."""


@dataclass
class Ticket:
    """One confirmation: the pop-up it shows, what may be picked, and the pick once seen."""

    id: str
    kind: str
    user: str
    master_id: str
    nonce: str
    message: str
    options: tuple[str, ...]
    closing: frozenset[str]
    data: dict[str, Any]
    created: float
    #: The whole pop-up schema the card draws from (2026-11-29); ``None`` for a plain pop-up.
    schema: dict[str, Any] | None = None
    picked: str | None = None
    used: bool = False
    closed: bool = False

    def state(self) -> str:
        """``open``, ``used``, ``closed`` (Skip or Stop was picked) or ``expired``."""
        if self.used:
            return "used"
        if self.closed:
            return "closed"
        if _clock() - self.created >= TTL_S:
            return "expired"
        return "open"


_lock = threading.Lock()
_tickets: dict[str, Ticket] = {}


def new_nonce() -> str:
    """A fresh nonce no live ticket uses (a frame must match only its own ticket)."""
    with _lock:
        return _fresh_nonce()


def _fresh_nonce() -> str:
    live = {t.nonce for t in _tickets.values()}
    while True:
        nonce = "".join(secrets.choice(NONCE_ALPHABET) for _ in range(NONCE_LEN))
        if nonce not in live:
            return nonce


def _purge() -> None:
    """Forget tickets that can no longer matter (caller holds the lock)."""
    for key in [k for k, t in _tickets.items() if _clock() - t.created >= 2 * TTL_S]:
        del _tickets[key]


def _make_room(user: str) -> None:
    """Keep *user* under :data:`HELD_CAP` (caller holds the lock).

    Dead tickets go first (expired, or closed with no pick or already used), then flagged ones
    with no pick, oldest first. Within its life, a ticket that is open and unflagged or picked
    (a closing pick such as Leave all still waits for its apply), or used and not closed (a
    failed send gives it back), is never dropped.
    """
    held = [t for t in _tickets.values() if t.user == user]
    excess = len(held) - HELD_CAP + 1
    if excess <= 0:
        return
    dead = [
        t
        for t in held
        if _clock() - t.created >= TTL_S or (t.closed and (t.picked is None or t.used))
    ]
    flagged = [
        t for t in held if t.state() == "open" and t.picked is None and t.data.get("unclicked")
    ]
    spare = sorted(dead, key=lambda t: t.created) + sorted(flagged, key=lambda t: t.created)
    if len(spare) < excess:
        raise TicketError(
            f"{HELD_CAP} master chat pop-ups are already held. One frees up within "
            f"{int(2 * TTL_S // 60)} minutes."
        )
    for ticket in spare[:excess]:
        del _tickets[ticket.id]


def open_ticket(
    kind: str,
    user: str,
    master_id: str,
    build: Callable[[str], tuple[str, list[str], list[str]]],
    data: Mapping[str, Any] | None = None,
    schema: Callable[[str, str, tuple[str, ...]], dict[str, Any]] | None = None,
) -> Ticket:
    """Open a ticket whose frame the server builds around its nonce.

    :param kind: What the ticket is for (``"relay"``); required, and checked on every read.
    :param user: The caller's key (the master chat registry's key for them).
    :param master_id: The caller's registered master chat; picks count only there.
    :param build: ``build(nonce)`` returns ``(message, options, closing)``: the exact pop-up
        text (it must contain ``ref <nonce>``), every value the pop-up offers, and the values
        (Skip, Stop) whose pick closes the ticket. Called once the nonce is reserved.
    :param data: What the caller needs again at deliver time; never shown.
    :param schema: ``schema(nonce, message, options)`` builds the whole pop-up schema the ticket
        stores; a pick then counts only when the pending pop-up carries exactly that schema.
    :raises TicketError: *user* already has :data:`OPEN_CAP` open tickets, or *build* made a
        frame without its nonce or with no options.
    """
    if not kind:
        raise TicketError("a ticket needs a kind")
    with _lock:
        _purge()
        waiting = sum(
            1
            for t in _tickets.values()
            if t.user == user
            and t.state() == "open"
            and t.picked is None
            and not t.data.get("unclicked")
        )
        if waiting >= OPEN_CAP:
            raise TicketError(
                f"{OPEN_CAP} master chat pop-ups (relays and deploys) were opened in the last "
                f"{int(TTL_S // 60)} minutes and are still unanswered. One frees up within "
                f"{int(TTL_S // 60)} minutes."
            )
        _make_room(user)
        nonce = _fresh_nonce()
        message, options, closing = build(nonce)
        if f"ref {nonce}" not in message or not options or not set(closing) <= set(options):
            raise TicketError("the pop-up was built without its reference or its options")
        built = schema(nonce, message, tuple(options)) if schema is not None else None
        ticket = Ticket(
            id=secrets.token_urlsafe(16),
            kind=kind,
            user=user,
            master_id=master_id,
            nonce=nonce,
            message=message,
            options=tuple(options),
            closing=frozenset(closing),
            data=dict(data or {}),
            created=_clock(),
            schema=built,
        )
        _tickets[ticket.id] = ticket
        return ticket


def waiting(kind: str, master_id: str) -> int:
    """How many tickets of *kind* on *master_id* still wait: open, unused and not flagged as an
    answer that was no click (a flagged one can book nothing)."""
    with _lock:
        return sum(
            1
            for t in _tickets.values()
            if t.kind == kind
            and t.master_id == master_id
            and t.state() == "open"
            and not t.data.get("unclicked")
        )


def get(ticket_id: str, kind: str, user: str) -> Ticket | None:
    """The ticket, or ``None`` ("no such ticket") on an unknown id, other kind or other user."""
    with _lock:
        ticket = _tickets.get(ticket_id)
    if ticket is None or ticket.kind != kind or ticket.user != user:
        return None
    return ticket


def claim(ticket: Ticket) -> bool:
    """Mark *ticket* used if it is open and has a pick; ``False`` for a second caller."""
    with _lock:
        if ticket.state() != "open" or ticket.picked is None:
            return False
        ticket.used = True
        return True


def claim_closing(ticket: Ticket, value: str) -> bool:
    """Take a recorded closing pick *value* once, within the ticket's life."""
    with _lock:
        if ticket.used or ticket.picked != value or _clock() - ticket.created >= TTL_S:
            return False
        ticket.used = True
        return True


def close(ticket: Ticket) -> None:
    """Close *ticket* for good (a retry cannot cure what went wrong)."""
    with _lock:
        ticket.closed = True


def release(ticket: Ticket) -> None:
    """Give a claimed ticket back (the delivery failed before anything changed)."""
    with _lock:
        ticket.used = False


def _offered(pending: Mapping[str, Any]) -> list[Any] | None:
    """The enum of the choice property the pending prompt offered, or ``None``."""
    params = pending.get("params")
    schema = params.get("requestedSchema") if isinstance(params, Mapping) else None
    props = schema.get("properties") if isinstance(schema, Mapping) else None
    prop = props.get(FIELD) if isinstance(props, Mapping) else None
    enum = prop.get("enum") if isinstance(prop, Mapping) else None
    return list(enum) if isinstance(enum, list) else None


def _canonical(value: Any) -> str | None:
    """Stable JSON of *value* for comparing two schemas; ``None`` when it is not JSON."""
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        return None


def _pending_schema(pending: Mapping[str, Any]) -> Any:
    params = pending.get("params")
    return params.get("requestedSchema") if isinstance(params, Mapping) else None


def _matches(ticket: Ticket, pending: Mapping[str, Any], offered: list[Any] | None) -> bool:
    """Whether the pending pop-up is the one *ticket* built.

    A ticket with a schema needs the whole schema equal (every word the card draws); one
    without keeps the options comparison and refuses a pop-up that carries card data.
    """
    pending_schema = _pending_schema(pending)
    if ticket.schema is not None:
        mine = _canonical(ticket.schema)
        return mine is not None and mine == _canonical(pending_schema)
    if isinstance(pending_schema, Mapping) and CARD_KEY in pending_schema:
        return False
    return offered == list(ticket.options)


def _unclicked(ticket: Ticket, session_id: str, elicitation_id: str | None) -> bool:
    """Whether *ticket* needs the owner's browser for this answer and did not get it. The
    ticket then stays open and notes why, so the lead is told and asks again."""
    if ticket.kind not in CLICK_ONLY_KINDS and not browser_click.installed():
        return False
    mark = browser_click.came_from_browser.get()
    if mark == (ticket.user, session_id, elicitation_id):
        return False
    if mark is not None:
        why = "the browser sign-in was not the ticket owner's, or was for another pop-up"
    else:
        why = browser_click.why_not_browser.get() or "it did not come through the resolve route"
    ticket.data["unclicked"] = why
    _logger.info(
        "owner confirm: a %s answer was not booked: no browser click recorded (%s)",
        ticket.kind,
        why,
    )
    return True


def refuse_unclicked(ticket: Ticket, nothing: str) -> str | None:
    """When the only answer to *ticket* was not the owner's click: close it and return the
    refusal, saying with *nothing* what did not happen. Else ``None``."""
    if ticket.picked is not None or not ticket.data.get("unclicked"):
        return None
    close(ticket)
    return (
        f"The pop-up was answered with {walk_run.NO_CLICK} ({ticket.data['unclicked']}). "
        f"{nothing} Ask again and answer from the desktop app or a browser."
    )


def wait_for_pick(ticket: Ticket | None, seconds: float) -> None:
    """In a worker thread: give the observer a moment to record the answer to *ticket*."""
    if (
        ticket is not None
        and ticket.picked is None
        and not ticket.data.get("unclicked")
        and ticket.state() == "open"
    ):
        time.sleep(seconds)


def record(
    session_id: str,
    data: Mapping[str, Any],
    pending: Mapping[str, Any] | None,
    elicitation_id: str | None = None,
) -> None:
    """Record the pick of one verdict on the ticket it belongs to, if any (the observer's work).

    Accept needs, all at once: the verdict's session is the ticket's master chat, the pending
    prompt's ``params.message`` equals the ticket's frame, the prompt offered exactly the
    ticket's options in order (a ticket with a schema: the pending ``requestedSchema`` equals
    it, compared as canonical JSON), and the picked value is one of them. A decline or cancel with
    the frame's message on the master chat closes the ticket and records no pick. Anything
    else is ignored. A ``close`` ticket's accept also carries one boolean per list row (see
    :func:`_ticks`); they are stored on the ticket with the pick.
    """
    if pending is None:
        return
    params = pending.get("params")
    message = params.get("message") if isinstance(params, Mapping) else None
    if not isinstance(message, str):
        return
    action = data.get("action")
    if action != "accept":
        if action in ("decline", "cancel"):
            with _lock:
                for ticket in _tickets.values():
                    if (
                        ticket.master_id == session_id
                        and ticket.message == message
                        and ticket.picked is None
                        and ticket.state() == "open"
                        and not _unclicked(ticket, session_id, elicitation_id)
                    ):
                        ticket.closed = True
        return
    content = data.get("content")
    value = content.get(FIELD) if isinstance(content, Mapping) else None
    if not isinstance(value, str) or not isinstance(content, Mapping):
        return
    offered = _offered(pending)
    with _lock:
        for ticket in _tickets.values():
            if (
                ticket.master_id == session_id
                and ticket.message == message
                and ticket.picked is None
                and ticket.state() == "open"
                and _matches(ticket, pending, offered)
                and value in ticket.options
            ):
                ticks = _ticks(ticket, content)
                if ticks is None:
                    continue  # this content shape does not fit this ticket
                if _unclicked(ticket, session_id, elicitation_id):
                    return
                if ticket.kind in ROW_KINDS:
                    ticket.data["ticks"] = ticks
                ticket.picked = value
                if value in ticket.closing:
                    ticket.closed = True
                return


def _ticks(ticket: Ticket, content: Mapping[str, Any]) -> dict[str, bool] | None:
    """The row ticks in *content* for a row kind, ``{}`` for any other kind, or ``None``.

    Any other kind takes exactly ``{choice}``. A :data:`ROW_KINDS` ticket takes ``choice`` plus
    tick keys:
    every other key must be one of the ticket's row keys with a value that is exactly ``true``
    or ``false``, or the whole answer is refused (``None``). A row key left out is not ticked.
    """
    if ticket.kind not in ROW_KINDS:
        return {} if len(content) == 1 else None
    rows = ticket.data.get("rows")
    keys = set(rows) if isinstance(rows, Mapping) else set()
    others = {k: v for k, v in content.items() if k != FIELD}
    if any(k not in keys or not isinstance(v, bool) for k, v in others.items()):
        return None
    return {key: others.get(key) is True for key in keys}


async def on_resolved(
    session_id: str,
    elicitation_id: str,
    data: dict[str, Any],
    pending: dict[str, Any] | None,
) -> None:
    """Elicitation observer: :func:`record`, never raising into the resolve path."""
    try:
        record(session_id, data, pending, elicitation_id)
    except Exception:  # an observer must never break the resolve (logged, so BLE001 is quiet)
        _logger.exception("owner confirm could not record a verdict for session=%s", session_id)


def reset() -> None:
    """Forget every ticket (tests)."""
    with _lock:
        _tickets.clear()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:  # noqa: ARG001
    """Register the observer for the life of the server."""
    if not browser_click.installed():
        _logger.info(
            "owner confirm: no browser check on this server, so relay, deploy, hold_end and "
            "close pop-ups accept an answer from any caller (the fix list accepts none)"
        )
    if register_elicitation_observer is None or unregister_elicitation_observer is None:
        _logger.info("owner confirm off: upstream has no elicitation observers (patch 0216)")
        yield
        return
    register_elicitation_observer(on_resolved)
    try:
        yield
    finally:
        unregister_elicitation_observer(on_resolved)


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = [
    "FIELD",
    "OPEN_CAP",
    "TTL_S",
    "Ticket",
    "TicketError",
    "claim",
    "get",
    "lifespan_router",
    "new_nonce",
    "on_resolved",
    "open_ticket",
    "record",
    "refuse_unclicked",
    "release",
    "reset",
    "wait_for_pick",
    "waiting",
]
