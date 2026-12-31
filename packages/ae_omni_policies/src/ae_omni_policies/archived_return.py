"""A person who types into an archived chat brings it back (2026-12-17).

A chat in ``reference`` is archived ten minutes after it is closed
(:mod:`ae_omni_policies.auto_archive`). The composer is not blocked for it, so a line typed
there ran while the chat stayed out of the session list and out of the count. Now the line
brings the chat back: unarchived and ``working``, and the line always goes in, never with a
question, also when the limit is full.

The hook is :func:`ae_omni_policies.held_messages.HeldMessages.before`'s sibling: core calls it
first for every user message (:mod:`omnigent.server.ae_input_hold`). A line counts when the
page itself sent it (:func:`ae_omni_policies.auth.browser_problem`): typed lines, pictures,
card answers and votes. Background notes, check-ins, scheduled runs and posts by a lead, a
helper or an agent come from the server or carry a bearer credential, so they do not.

The chat comes back through ``PATCH /v1/sessions/{id}`` ``{"archived": false}`` as the sender,
in process, the way the sweep archives it, so the sidebar and the runtime restart as for a
manual unarchive. The status goes in the same call. Only the owner's own line counts (a person
with edit rights gets the PATCH refused anyway), sub-agent rows are left alone, and a master
chat comes back with no status. A failed or slow PATCH (limit :data:`LIMIT_S`) is logged and
the line goes in as before. Two lines at once share one PATCH.

The sweep does not archive the chat again while it works: its status leaves ``reference``, so
the next sweep drops its "archived by the sweep" record and clock, and a later close starts a
fresh ten minutes. A line saved before the chat was archived is still given back and the chat
stays archived: archiving it said the person is done with it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import FastAPI, Request
from omnigent.server.auth import RESERVED_USER_LOCAL

from ae_omni_policies import auth, master_chat, merge_watch, slot_cap

_logger = logging.getLogger(__name__)

#: The longest a line waits for the chat to come back.
LIMIT_S = 2.0


def _is_owner(owner: str | None, user: str | None) -> bool:
    single = (None, RESERVED_USER_LOCAL)
    return owner == user or (owner in single and user in single)


class Returner:
    """Brings an archived chat back when its owner types into it."""

    def __init__(
        self,
        app: FastAPI,
        identity: merge_watch.OwnerIdentity | None = None,
        waiting: Callable[[str], bool] | None = None,
    ) -> None:
        """*waiting* says a chat has a saved line waiting: a new line leaves such a chat archived,
        so the hold sees the archive and gives the old line back."""
        self._app = app
        self._waiting = waiting
        self._identity = identity or merge_watch.OwnerIdentity()
        self._flight: dict[tuple[str, str | None], asyncio.Task[bool]] = {}

    @staticmethod
    def _row(session_id: str) -> Any | None:
        from omnigent.runtime import get_conversation_store

        return get_conversation_store().get_conversation(session_id)

    async def before(self, request: Request, session_id: str) -> None:
        """Never raises and never refuses, and takes at most :data:`LIMIT_S` in all."""
        try:
            await asyncio.wait_for(self._before(request, session_id), LIMIT_S)
        except Exception:  # noqa: BLE001 (the line goes in as it did before)
            _logger.warning("archived chat: could not bring %s back", session_id, exc_info=True)

    async def _before(self, request: Request, session_id: str) -> None:
        conv = await asyncio.to_thread(self._row, session_id)  # the one read per message
        if conv is None or not conv.archived:
            return
        if self._waiting is not None and self._waiting(session_id):
            return
        user = await auth.require_ae_user(request)
        if (await auth.browser_problem(request, user))[0] is not None:
            return
        await self.revive(session_id, user)

    async def revive(self, session_id: str, user: str | None) -> bool:
        """Bring the chat back as *user*; ``True`` when it is no longer archived."""
        key = (session_id, user)  # an editor's line must not stand in for the owner's
        task = self._flight.get(key)
        if task is None:
            task = asyncio.get_running_loop().create_task(self._patch(session_id, user))
            self._flight[key] = task
            task.add_done_callback(lambda _: self._flight.pop(key, None))
        try:
            return await asyncio.shield(task)
        except Exception:  # noqa: BLE001
            _logger.warning("archived chat: could not bring %s back", session_id, exc_info=True)
            return False

    async def _patch(self, session_id: str, user: str | None) -> bool:
        conv = await asyncio.to_thread(self._row, session_id)
        if conv is None:
            return False
        if not conv.archived:
            return True  # another line got there first
        if conv.parent_conversation_id is not None or conv.kind != "default":
            return False
        owner = await asyncio.to_thread(self._identity.owner, session_id)
        if not _is_owner(owner, user):
            return False
        headers = await self._identity.headers_for_user(
            None if user == RESERVED_USER_LOCAL else user
        )
        if headers is None:
            _logger.warning("archived chat: cannot act as the sender for %s", session_id)
            return False
        body: dict[str, Any] = {"archived": False}
        if not master_chat.is_master(session_id):
            body["labels"] = slot_cap._claim()
        try:
            response = await asyncio.wait_for(
                merge_watch._call(
                    self._app,
                    "PATCH",
                    f"/v1/sessions/{session_id}",
                    {**headers, "content-type": "application/json"},
                    body,
                    timeout=LIMIT_S,
                ),
                LIMIT_S,
            )
        except (httpx.HTTPError, TimeoutError) as exc:
            _logger.warning("archived chat: bringing %s back failed: %r", session_id, exc)
            return False
        if response.status_code < 300:
            _logger.info("archived chat: %s came back, its owner typed into it", session_id)
            return True
        _logger.warning(
            "archived chat: %s refused to come back: %s %s",
            session_id,
            response.status_code,
            response.text[:200],
        )
        return False


_current: Returner | None = None


def use(back: Returner | None) -> None:
    """The server's own :class:`Returner`, for the card routes (``None`` at shutdown)."""
    global _current
    _current = back


def current() -> Returner | None:
    return _current


__all__ = ["LIMIT_S", "Returner", "current", "use"]
