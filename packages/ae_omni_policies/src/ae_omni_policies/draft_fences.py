"""Fences around a Draft reply chat that its draft routes cannot put up themselves (2026-12-11).

A ``community-drafter`` chat and, since 2026-12-12, an ``issues-reviewer`` chat (agent id one of
the server-registered agents', or, as a fallback, label ``ae.attention_action`` ``draft`` or
``issues-review``) are confined by their agent and their tool gate. Three upstream routes
reach it from outside that confinement, so this ASGI middleware guards them:

- ``POST /v1/sessions/{id}/fork``: refused outright, before upstream runs. A copy would carry
  the strangers' thread text, and one under another agent would carry it to an agent with a
  shell. A new draft starts from the item's row instead.
- ``POST /v1/sessions/{id}/mcp``: only a caller holding that chat's own direct owner grant may
  drive its tools; an admin passing through upstream's access check is refused.
- ``POST /v1/sessions/{id}/events``: a message carrying client tools (a non-empty ``tools``
  list, on the one event or on any event of a list) is refused. Upstream merges such tools
  into the runner's tool list and relays their calls without the server's tool gate, so they
  would slip past ``draft_guard``.

Every other request, and every request on any other chat, passes untouched. Installed by
``docker_entrypoint`` next to :mod:`ae_omni_policies.browser_click`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from omnigent.runtime import get_agent_store, get_conversation_store
from omnigent.server.auth import RESERVED_USER_LOCAL
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ae_omni_policies import auth, labels

_logger = logging.getLogger(__name__)

AGENT = "community-drafter"
#: Every confined agent and its action label: both read text written outside the team.
AGENTS = (AGENT, "issues-reviewer")
ACTIONS = frozenset({"draft", "issues-review"})
_ROUTE = re.compile(r"/v1/sessions/([^/]+)/(fork|mcp|events)")
#: Largest request body read to look for ``agent_id`` or ``tools`` (a bigger one is refused).
BODY_MAX = 8 * 1024 * 1024
FORK_REFUSED = (
    "A Draft reply or GitHub issues Review chat cannot be forked. Start a new one from its row "
    "instead."
)
MCP_REFUSED = "Only this confined chat's own owner can drive its tools."
TOOLS_REFUSED = (
    "A Draft reply or Review chat takes no client tools; send the message without them."
)
TOO_BIG = "The request is too large for a confined chat."


def _confined_agent_ids() -> set[str]:
    store = get_agent_store()
    return {agent.id for name in AGENTS if (agent := store.get_by_name(name)) is not None}


def drafter_session(session_id: str) -> tuple[bool, str | None]:
    """``(is a confined chat, its agent id)`` for *session_id*: the registered agent's id
    first, the action label as a fallback. Unknown chats are not confined."""
    conv = get_conversation_store().get_conversation(session_id)
    if conv is None:
        return False, None
    by_agent = conv.agent_id in _confined_agent_ids()
    by_label = (conv.labels or {}).get(labels.ATTENTION_ACTION) in ACTIONS
    return by_agent or by_label, conv.agent_id


def owner_grant(user: str | None, session_id: str) -> bool:
    """Whether *user* holds *session_id*'s own owner grant, read directly from the permission
    store. A single-user runtime (no user, or the reserved local user) has no owners and passes,
    as ``router._master_session_ok`` does."""
    if user is None or user == RESERVED_USER_LOCAL:
        return True
    from omnigent.server.auth import LEVEL_OWNER

    from ae_omni_policies import router

    store = router._permission_store()
    grant = store.get(user, session_id) if store is not None else None
    return grant is not None and grant.level >= LEVEL_OWNER


async def _refuse(send: Send, status: int, message: str) -> None:
    body = json.dumps({"error": {"code": "forbidden", "message": message}}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _read_body(receive: Receive) -> tuple[bytes, list[Message]] | None:
    """The whole request body and the messages it came in, or ``None`` past :data:`BODY_MAX`."""
    messages: list[Message] = []
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request":
            break
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > BODY_MAX:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            break
    return b"".join(chunks), messages


def _replay(messages: list[Message], receive: Receive) -> Receive:
    pending = list(messages)

    async def again() -> Message:
        return pending.pop(0) if pending else await receive()

    return again


def _parsed(body: bytes) -> Any:
    try:
        return json.loads(body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return None


def carries_tools(body: bytes) -> bool:
    """Whether an events body (one event or a list of them) carries client tools. A body that
    does not parse carries none here; upstream refuses it."""
    value = _parsed(body)
    events = value if isinstance(value, list) else [value]
    return any(isinstance(event, dict) and event.get("tools") for event in events)


class DraftFences:
    """ASGI middleware: the three fences in the module docstring."""

    def __init__(self, app: ASGIApp, *, base_path: str = "") -> None:
        self.app = app
        self._base_path = base_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        found = None
        if scope["type"] == "http" and scope["method"] == "POST":
            path = scope["path"]
            if self._base_path and path.startswith(self._base_path + "/"):
                path = path[len(self._base_path) :]
            found = _ROUTE.fullmatch(path)
        if found is None:
            await self.app(scope, receive, send)
            return
        session_id, route = found[1], found[2]
        try:
            drafter, _agent = await asyncio.to_thread(drafter_session, session_id)
        except Exception:  # noqa: BLE001 (cannot tell: refuse rather than let a drafter through)
            _logger.warning("draft fences: session %s could not be read", session_id)
            await _refuse(send, 503, "The chat could not be checked; try again.")
            return
        if not drafter:
            await self.app(scope, receive, send)
            return
        if route == "mcp":
            await self._mcp(scope, receive, send, session_id)
            return
        if route == "fork":
            _logger.info("draft fences: fork of %s refused", session_id)
            await _refuse(send, 403, FORK_REFUSED)
            return
        read = await _read_body(receive)
        if read is None:
            await _refuse(send, 413, TOO_BIG)
            return
        body, messages = read
        if carries_tools(body):
            _logger.info("draft fences: client tools refused on session %s", session_id)
            await _refuse(send, 403, TOOLS_REFUSED)
            return
        await self.app(scope, _replay(messages, receive), send)

    async def _mcp(self, scope: Scope, receive: Receive, send: Send, session_id: str) -> None:
        try:
            user = await auth.require_ae_user(Request(scope))
            allowed = await asyncio.to_thread(owner_grant, user, session_id)
        except Exception:  # noqa: BLE001 (an unknown caller is refused)
            allowed = False
        if not allowed:
            _logger.info("draft fences: tools call by a non-owner refused on %s", session_id)
            await _refuse(send, 403, MCP_REFUSED)
            return
        await self.app(scope, receive, send)


def install(app: Any) -> None:
    """Add the middleware to *app* (``docker_entrypoint``'s ``create_app`` wrapper)."""
    base_path = str(getattr(getattr(app, "state", None), "base_path", "") or "")
    app.add_middleware(DraftFences, base_path=base_path)
