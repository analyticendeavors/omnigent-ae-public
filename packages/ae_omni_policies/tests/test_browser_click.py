"""Only the owner's browser books a fix-list pick (2026-11-30, PR 704 fix round 1).

Drives upstream's real resolve and events routes on the production-shaped OIDC app of
``test_desktop_signin``, wrapped in :class:`browser_click.BrowserClick`, with upstream's real
answer observers. Nothing here reaches a live server.

https://github.com/analyticendeavors/omnigent-ae/pull/704
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from omnigent.runtime import pending_elicitations, session_stream
from omnigent.server.elicitation_observers import (
    drain_elicitation_observers,
    register_elicitation_observer,
    unregister_elicitation_observer,
)
from omnigent.stores.permission_store.sqlalchemy_store import SqlAlchemyPermissionStore
from test_browser_proof import OWNER, Oidc
from test_desktop_signin import base_path_env, desk  # noqa: F401 (fixtures)

from ae_omni_policies import auth, browser_click, owner_confirm

OTHER = "someone-else"


KINDS = ["relay", "deploy", "hold_end", "close", "fix"]


@pytest.fixture(autouse=True)
def _observer(browser_check: None) -> Iterator[None]:
    owner_confirm.reset()
    pending_elicitations.reset_for_tests()
    register_elicitation_observer(owner_confirm.on_resolved)
    yield
    unregister_elicitation_observer(owner_confirm.on_resolved)
    owner_confirm.reset()


def _ticket(master: str, kind: str = owner_confirm.FIX_KIND) -> owner_confirm.Ticket:
    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        return f"Fixes\nref {nonce}", ["Fix ticked", "Stop"], ["Stop"]

    def schema(nonce: str, message: str, options: tuple[str, ...]) -> dict[str, Any]:
        return {"properties": {"choice": {"enum": list(options)}}}

    rows = {"rows": {}}
    ticket = owner_confirm.open_ticket(kind, OWNER, master, build, rows, schema=schema)
    params = {"message": ticket.message, "requestedSchema": ticket.schema}
    event = {"type": "response.elicitation_request", "elicitation_id": "e1", "params": params}
    session_stream.publish(master, event)
    return ticket


def _master(stack: Oidc, ae_stores: dict[str, Any]) -> str:
    sid = ae_stores["conversation_store"].create_conversation().id
    permissions = SqlAlchemyPermissionStore(stack.db_uri)  # type: ignore[attr-defined]
    for user in (OWNER, OTHER):
        permissions.ensure_user(user)
    permissions.grant(OWNER, sid, 4)
    permissions.grant(OTHER, sid, 2)
    return sid


def _signed_in(stack: Oidc, email: str = OWNER) -> tuple[str, str]:
    """``(session token, browser cookie header with its proof)`` of a real browser sign-in."""
    response = stack.sign_in(email=email)
    token = response.cookies[stack.session_name]
    return token, stack.cookie(token, response.cookies[stack.proof_name])


def _browser(stack: Oidc, cookie: str) -> dict[str, str]:
    return {"Sec-Fetch-Site": "same-origin", "Origin": stack.origin, "Cookie": cookie}


async def _post(stack: Oidc, path: str, headers: dict[str, str], body: Any) -> int:
    base_path = str(getattr(stack.app.state, "base_path", "") or "")
    wrapped = browser_click.BrowserClick(stack.app, base_path=base_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wrapped), base_url=stack.origin
    ) as client:
        # Not ``.post``: the OIDC fixture fakes that for its identity provider.
        response = await client.request("POST", base_path + path, headers=headers, json=body)
    await drain_elicitation_observers()
    assert browser_click.came_from_browser.get() is None
    return response.status_code


def _resolve(master: str, eid: str = "e1") -> str:
    return f"/v1/sessions/{master}/elicitations/{eid}/resolve"


PICK = {"action": "accept", "content": {"choice": "Fix ticked"}}


async def _booked_by_a_browser(
    stack: Oidc, stores: dict[str, Any], kind: str = owner_confirm.FIX_KIND
) -> None:
    master = _master(stack, stores)
    ticket = _ticket(master, kind)
    _token, cookie = _signed_in(stack)
    assert await _post(stack, _resolve(master), _browser(stack, cookie), PICK) == 202
    assert ticket.picked == "Fix ticked"


@pytest.mark.parametrize("kind", KINDS)
async def test_a_browser_click_books_the_pick(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    kind: str,
) -> None:
    await _booked_by_a_browser(desk, ae_stores, kind)


async def test_a_browser_click_books_under_a_base_path(
    base_path_env: str,  # noqa: F811 (before desk, so create_app reads it)
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
) -> None:
    assert desk.app.state.base_path == base_path_env
    await _booked_by_a_browser(desk, ae_stores)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    ("who", "why"),
    [
        ("bearer", "did not come from a page of this server"),
        ("no_proof", auth.PROOF_MISSING),
        ("another_user", "not the ticket owner's"),
        ("other_prompt", ""),
        ("events_route", "resolve route"),
    ],
)
async def test_nothing_else_books_the_pick(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    kind: str,
    who: str,
    why: str,
) -> None:
    master = _master(desk, ae_stores)
    ticket = _ticket(master, kind)
    token, cookie = _signed_in(desk)
    headers, path, body = _browser(desk, cookie), _resolve(master), PICK
    if who == "bearer":
        headers = {"Authorization": f"Bearer {token}"}
    elif who == "no_proof":
        headers = _browser(desk, desk.cookie(token))
    elif who == "another_user":
        headers = _browser(desk, _signed_in(desk, OTHER)[1])
    elif who == "other_prompt":
        path = _resolve(master, "e2")
    else:  # the approval event, even from the browser
        path = f"/v1/sessions/{master}/events"
        body = {"type": "approval", "data": {"elicitation_id": "e1", **PICK}}
    assert await _post(desk, path, headers, body) == 202
    assert ticket.picked is None and ticket.state() == "open"
    assert why in ticket.data.get("unclicked", "")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("action", ["decline", "cancel"])
async def test_a_bearer_dismissal_does_not_close_the_ticket(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    action: str,
    kind: str,
) -> None:
    master = _master(desk, ae_stores)
    ticket = _ticket(master, kind)
    token, _cookie = _signed_in(desk)
    headers = {"Authorization": f"Bearer {token}"}
    await _post(desk, _resolve(master), headers, {"action": action})
    assert ticket.state() == "open" and ticket.data["unclicked"]


@pytest.mark.parametrize("kind", KINDS)
async def test_without_the_check_only_the_fix_list_refuses_a_bearer_caller(
    desk: Oidc,  # noqa: F811
    ae_stores: Any,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    monkeypatch.setattr(browser_click, "_installed", False)
    master = _master(desk, ae_stores)
    ticket = _ticket(master, kind)
    token, _cookie = _signed_in(desk)
    await _post(desk, _resolve(master), {"Authorization": f"Bearer {token}"}, PICK)
    assert ticket.picked == (None if kind == "fix" else "Fix ticked")


@pytest.mark.parametrize("installed", [True, False])
async def test_startup_says_when_any_caller_can_answer(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, installed: bool
) -> None:
    monkeypatch.setattr(browser_click, "_installed", installed)
    with caplog.at_level("INFO", logger=owner_confirm.__name__):
        async with owner_confirm.lifespan(FastAPI()):
            pass
    assert ("from any caller" in caplog.text) is not installed


@pytest.mark.parametrize("user", [OWNER, "local", None])
async def test_a_mode_without_a_session_cookie_never_counts_as_a_browser(
    monkeypatch: pytest.MonkeyPatch, user: str | None
) -> None:
    async def who(request: Any) -> str | None:
        return user

    monkeypatch.setattr(auth, "require_ae_user", who)
    monkeypatch.setattr(auth, "provider", lambda: SimpleNamespace())  # header mode
    request = SimpleNamespace(headers={"sec-fetch-site": "same-origin"}, cookies={})
    mark, why = await browser_click._verdict(request, "conv_1", "e1")  # type: ignore[arg-type]
    assert mark is None and why


def test_install_adds_the_middleware_with_the_base_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser_click, "_installed", False)
    https = SimpleNamespace(session_cookie_name="__Host-ap_session")
    monkeypatch.setattr(auth, "provider", lambda: https)
    app = FastAPI()
    app.state.base_path = "/proxy/ae"
    assert not browser_click.installed()
    browser_click.install(app)
    assert browser_click.installed()
    added = app.user_middleware[0]
    assert added.cls is browser_click.BrowserClick
    assert added.kwargs == {"base_path": "/proxy/ae"}


@pytest.mark.parametrize(
    ("cookie", "gates"), [("__Host-ap_session", True), ("ap_session", False), (None, False)]
)
def test_plain_http_leaves_the_other_kinds_open(
    monkeypatch: pytest.MonkeyPatch, cookie: str, gates: bool
) -> None:
    monkeypatch.setattr(auth, "provider", lambda: SimpleNamespace(session_cookie_name=cookie))
    browser_click.install(FastAPI())
    assert browser_click.installed() is gates


def test_an_unreadable_sign_in_setup_leaves_the_check_on(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken() -> None:
        raise RuntimeError("misconfigured")

    monkeypatch.setattr(browser_click, "_installed", False)
    monkeypatch.setattr(auth, "provider", broken)
    browser_click.install(FastAPI())
    assert browser_click.installed() is True
    assert "the check stays on" in caplog.text
