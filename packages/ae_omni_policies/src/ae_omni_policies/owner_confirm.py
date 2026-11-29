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

- A ticket has a ``kind`` (``relay``, ``deploy``, ``hold_end``). Reading one needs
  the id, the expected kind and the caller's key; any mismatch reads as "no such ticket".
- The frame carries the ticket's own 4 character nonce (``ref 7Q2K``, an alphabet without
  look-alikes), so two tickets never share a frame and a pop-up matches only its own ticket.
- A ticket lives :data:`TTL_S` seconds and is used once. At most :data:`OPEN_CAP` are open per
  user; opening one never closes another.
- A pick of a *closing* value (Skip, Stop) closes the ticket, so skipping through a list never
  fills the cap.
- The first pick wins; the observer never raises into the resolve path.

Tickets live in memory. A server restart drops them; the owner is asked again.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, FastAPI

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
#: No 0, 1, I, L or O: a nonce is read aloud and compared by eye.
NONCE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
NONCE_LEN = 4
#: The key of the one field the master chat's pop-up carries (``ask_user`` uses the same).
FIELD = "choice"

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


def open_ticket(
    kind: str,
    user: str,
    master_id: str,
    build: Callable[[str], tuple[str, list[str], list[str]]],
    data: Mapping[str, Any] | None = None,
) -> Ticket:
    """Open a ticket whose frame the server builds around its nonce.

    :param kind: What the ticket is for (``"relay"``); required, and checked on every read.
    :param user: The caller's key (the master chat registry's key for them).
    :param master_id: The caller's registered master chat; picks count only there.
    :param build: ``build(nonce)`` returns ``(message, options, closing)``: the exact pop-up
        text (it must contain ``ref <nonce>``), every value the pop-up offers, and the values
        (Skip, Stop) whose pick closes the ticket. Called once the nonce is reserved.
    :param data: What the caller needs again at deliver time; never shown.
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
            if t.user == user and t.state() == "open" and t.picked is None
        )
        if waiting >= OPEN_CAP:
            raise TicketError(
                f"{OPEN_CAP} master chat pop-ups (relays and deploys) were opened in the last "
                f"{int(TTL_S // 60)} minutes and are still unanswered. One frees up within "
                f"{int(TTL_S // 60)} minutes."
            )
        nonce = _fresh_nonce()
        message, options, closing = build(nonce)
        if f"ref {nonce}" not in message or not options or not set(closing) <= set(options):
            raise TicketError("the pop-up was built without its reference or its options")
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
        )
        _tickets[ticket.id] = ticket
        return ticket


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


def record(session_id: str, data: Mapping[str, Any], pending: Mapping[str, Any] | None) -> None:
    """Record the pick of one verdict on the ticket it belongs to, if any (the observer's work).

    Accept needs, all at once: the verdict's session is the ticket's master chat, the pending
    prompt's ``params.message`` equals the ticket's frame, the prompt offered exactly the
    ticket's options in order, and the picked value is one of them. A decline or cancel with
    the frame's message on the master chat closes the ticket and records no pick. Anything
    else is ignored.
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
                    ):
                        ticket.closed = True
        return
    content = data.get("content")
    value = content.get(FIELD) if isinstance(content, Mapping) and len(content) == 1 else None
    if not isinstance(value, str):
        return
    offered = _offered(pending)
    with _lock:
        for ticket in _tickets.values():
            if (
                ticket.master_id == session_id
                and ticket.message == message
                and ticket.picked is None
                and ticket.state() == "open"
                and offered == list(ticket.options)
                and value in ticket.options
            ):
                ticket.picked = value
                if value in ticket.closing:
                    ticket.closed = True
                return


async def on_resolved(
    session_id: str,
    elicitation_id: str,  # noqa: ARG001 (the observer signature)
    data: dict[str, Any],
    pending: dict[str, Any] | None,
) -> None:
    """Elicitation observer: :func:`record`, never raising into the resolve path."""
    try:
        record(session_id, data, pending)
    except Exception:  # an observer must never break the resolve (logged, so BLE001 is quiet)
        _logger.exception("owner confirm could not record a verdict for session=%s", session_id)


def reset() -> None:
    """Forget every ticket (tests)."""
    with _lock:
        _tickets.clear()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:  # noqa: ARG001
    """Register the observer for the life of the server."""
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
    "release",
    "reset",
]
