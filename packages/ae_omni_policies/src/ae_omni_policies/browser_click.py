"""Who sent one pop-up answer: the owner's browser (or desktop app), or something else.

2026-11-30, second round: once :func:`install` has run, every kind of master chat pop-up ticket
(relay, deploy, hold_end, close, fix) books a pick only from such a click (:func:`installed`).
Where it is false (header sign-in, single-user, plain http, a plain ``omnigent server``), the
first four take any caller's answer as before and the fix list books nothing.

Why (2026-11-30, https://github.com/analyticendeavors/omnigent-ae/pull/704): upstream lets any
caller with edit access answer a pending pop-up, so a session holding the owner's stored login
could answer the watcher's fix list and run its fixes without a click. This middleware watches
only ``POST /v1/sessions/{id}/elicitations/{eid}/resolve``, runs the checks of
:func:`ae_omni_policies.auth.require_browser_caller` and, when the cookie and proof checks ran
and passed, holds ``(user, session id, elicitation id)`` in :data:`came_from_browser` for that
request. Upstream starts its answer observers with ``create_task``, which copies the context, so
:func:`ae_omni_policies.owner_confirm.record` reads it there. It never refuses a request: the
answer still reaches upstream for every caller. What it cannot tell apart is listed under "What
stays open" in ``docs/features/master-chat.md``.
"""

from __future__ import annotations

import logging
import re
from contextvars import ContextVar
from typing import Any

from omnigent.server.auth import RESERVED_USER_LOCAL
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from ae_omni_policies import auth

_logger = logging.getLogger(__name__)

_RESOLVE = re.compile(r"/v1/sessions/([^/]+)/elicitations/([^/]+)/resolve")

#: ``(verified user, session id, elicitation id)`` of a browser answer being handled, else None.
came_from_browser: ContextVar[tuple[str, str, str] | None] = ContextVar(
    "ae_came_from_browser", default=None
)

#: Why the pop-up answer being handled does not count as a browser click, else None.
why_not_browser: ContextVar[str | None] = ContextVar("ae_why_not_browser", default=None)

_installed = False


def installed() -> bool:
    """Whether every pop-up kind needs a browser click: :func:`install` ran, not on plain http."""
    return _installed


async def _verdict(
    request: Request, session_id: str, eid: str
) -> tuple[tuple[str, str, str] | None, str | None]:
    """``(the mark of a browser answer, None)`` or ``(None, why it is not one)``."""
    try:
        user = await auth.require_ae_user(request)
        if user is None or user == RESERVED_USER_LOCAL:
            return None, "the caller has no signed-in user"
        why, cookie_checked = await auth.browser_problem(request, user)
    except Exception:  # noqa: BLE001 (fail closed; upstream still judges the request itself)
        _logger.info("browser click: a pop-up answer's sign-in could not be checked")
        return None, "its sign-in could not be checked"
    if why is not None:
        return None, why
    if not cookie_checked:
        return None, "this sign-in has no session cookie to check"
    return (user, session_id, eid), None


class BrowserClick:
    """ASGI middleware: mark a pop-up answer that came from the owner's browser."""

    def __init__(self, app: ASGIApp, *, base_path: str = "") -> None:
        self.app = app
        self._base_path = base_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        found = None
        if scope["type"] == "http" and scope["method"] == "POST":
            path = scope["path"]
            if self._base_path and path.startswith(self._base_path + "/"):
                path = path[len(self._base_path) :]
            found = _RESOLVE.fullmatch(path)
        if found is None:
            await self.app(scope, receive, send)
            return
        mark, why = await _verdict(Request(scope), found[1], found[2])
        token, why_token = came_from_browser.set(mark), why_not_browser.set(why)
        try:
            await self.app(scope, receive, send)
        finally:
            came_from_browser.reset(token)
            why_not_browser.reset(why_token)


def install(app: Any) -> None:
    """Add the middleware to *app*. In a mode with no session cookie it never marks anything.

    On plain http (the session cookie without ``__Host-``) browsers send no ``Sec-Fetch-Site``,
    so :func:`installed` stays false there and only the fix list asks for the mark.
    """
    base_path = str(getattr(getattr(app, "state", None), "base_path", "") or "")
    app.add_middleware(BrowserClick, base_path=base_path)
    global _installed
    try:
        cookie = getattr(auth.provider(), "session_cookie_name", None)
    except Exception:  # noqa: BLE001 (create_app must not fail here; the gate stays on)
        _logger.warning("browser click: the sign-in setup could not be read; the check stays on")
        _installed = True
        return
    _installed = isinstance(cookie, str) and cookie.startswith("__Host-")
