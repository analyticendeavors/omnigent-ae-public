"""Ends a chat's deploy hold when that chat goes idle, closes or fails (2026-12-11).

``deploy_hold.py`` says why chat holds exist. A server lifespan loop, every :data:`POLL_S`
seconds, reads the one hold; when it is a chat hold it reads that chat with
:func:`ae_omni_policies.deploy_wrapup.session_state` and ends the hold:

- the chat is archived or gone: reason ``closed``;
- the chat failed: reason ``failed``;
- the chat is idle: reason ``idle``, but only once the chat has ended a turn since the hold was
  set (the turn-edge observer notes it), or has been seen idle for :data:`GRACE_S` seconds, so
  the turn that sets the hold never drops it. A chat that is mid-turn keeps its hold.

An owner hold is never touched here. A read or write that fails is logged and tried again on the
next pass; the hold's own time limit is the backstop.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI

from ae_omni_policies import deploy_hold, deploy_wrapup

_logger = logging.getLogger(__name__)

POLL_S = deploy_wrapup.POLL_S
GRACE_S = 120

#: ``session id -> epoch`` of the last turn that ended, from the turn-edge observer.
_turn_ended: dict[str, int] = {}
#: ``session id -> epoch`` of the first pass that saw the chat idle since it last ran.
_idle_since: dict[str, int] = {}


def reset_state() -> None:
    """Forget the observer's notes (tests)."""
    _turn_ended.clear()
    _idle_since.clear()


def on_edge(edge: Any) -> None:
    """Turn-edge observer: note when a chat's turn ends."""
    if getattr(edge, "turn_completed", False):
        _turn_ended[str(getattr(edge, "session_id", ""))] = int(time.time())


def decide(hold: deploy_hold.Hold, state: str, *, archived: bool, now: int) -> str | None:
    """The release reason for chat hold *hold* given the chat's *state* now, or ``None``.

    *state* is :func:`~ae_omni_policies.deploy_wrapup.session_state`'s word, or ``"gone"`` for a
    chat the store does not know. Keeps ``_idle_since`` current.
    """
    sid = hold.session_id or ""
    if state == "gone" or (state == "skip" and archived):
        return "closed"
    if state == "skip":
        return "failed"
    if state != "idle":
        _idle_since.pop(sid, None)
        return None
    seen = _idle_since.setdefault(sid, now)
    if _turn_ended.get(sid, 0) >= hold.set_at or now - max(seen, hold.set_at) >= GRACE_S:
        return "idle"
    return None


def check(*, now: int | None = None) -> str | None:
    """One pass: end the chat hold when its chat has gone idle, closed or failed.

    Returns the reason it ended the hold with, else ``None``.
    """
    at = int(time.time()) if now is None else now
    store = deploy_hold.store()
    hold = store.read(now=at).hold
    if hold is None or hold.kind != deploy_hold.KIND_CHAT or not hold.session_id:
        return None
    conv = deploy_wrapup._store().get_conversation(hold.session_id)
    state = "gone" if conv is None else deploy_wrapup.session_state(conv)
    reason = decide(hold, state, archived=bool(conv is not None and conv.archived), now=at)
    if reason is None:
        return None
    ended = store.release_chat(hold.session_id, reason, set_at=hold.set_at, now=at)
    if ended is None:
        return None
    _idle_since.pop(hold.session_id, None)
    _logger.info(
        "deploy hold for chat %s (%s) ended: %s", hold.session_id, hold.title or "untitled", reason
    )
    return reason


async def _loop() -> None:
    while True:
        try:
            await asyncio.to_thread(check)
        except Exception:  # noqa: BLE001 (the loop must outlive one bad pass)
            _logger.warning("deploy hold release: a pass failed", exc_info=True)
        await asyncio.sleep(POLL_S)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:  # noqa: ARG001 (the lifespan signature)
    """Register the turn-edge observer and run the release loop for the life of the server."""
    registered = False
    try:
        from omnigent.server import ae_turn_edges

        ae_turn_edges.register_turn_edge_observer(on_edge)
        registered = True
    except Exception:  # noqa: BLE001 (turn-edge hook is optional; the poll still runs)
        _logger.info(
            "deploy hold release: no turn-edge observers; a chat hold ends after the grace",
            exc_info=True,
        )
    task = asyncio.get_running_loop().create_task(_loop())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        if registered:
            from omnigent.server import ae_turn_edges

            ae_turn_edges.unregister_turn_edge_observer(on_edge)


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)
