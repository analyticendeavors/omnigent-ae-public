"""The master chat routes, its server-side registry and the rules that ask it (2026-11-27)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from fastapi import Request
from omnigent.runtime import get_conversation_store
from tests.server.helpers import create_test_session

from ae_omni_policies import labels, master_chat
from ae_omni_policies import router as router_module

OLD_LABEL = {"ae.master": "1"}  # the label of the first draft: it means nothing now
ADMIN = {"X-Forwarded-Email": "owner@example.com"}
OTHER = {"X-Forwarded-Email": "other@example.com"}
AGENTS = {"data": [{"id": "ag_orch", "name": "orchestrator"}]}
GONE = "0" * 32  # a well-formed id no session has
BOX = {"host_id": "host_box", "name": "example-box", "status": "online"}


class _App:
    """Stands in for the loopback: agents, hosts and the session create."""

    def __init__(self, *, agents: Any = AGENTS, create_status: int = 201) -> None:
        self.agents = agents
        self.create_status = create_status
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    async def __call__(
        self, request: Request, method: str, path: str, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        self.calls.append((method, path, body))
        if (method, path) == ("GET", "/v1/agents?limit=1000"):
            return httpx.Response(200, json=self.agents)
        if (method, path) == ("GET", "/v1/hosts"):
            return httpx.Response(200, json={"hosts": [BOX]})
        if (method, path) == ("POST", "/v1/sessions"):
            return httpx.Response(self.create_status, json={"id": "conv_master"})
        return httpx.Response(404, json={"detail": "not stubbed"})

    @property
    def creates(self) -> list[dict[str, Any] | None]:
        return [
            body for method, path, body in self.calls if (method, path) == ("POST", "/v1/sessions")
        ]


@pytest.fixture(autouse=True)
def _fresh_your_move() -> None:
    from ae_omni_policies import your_move

    your_move.reset_cache()
    # The permission store is cached per process; each test has its own database.
    router_module._owner_identity._permissions = None


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _home(request: Request, host_id: str) -> str | None:
        return "/home/user"

    monkeypatch.setattr(router_module, "_host_home", _home)


async def _session(
    client: httpx.AsyncClient, title: str, seed: dict[str, str] | None = None
) -> str:
    return (await create_test_session(client, title=title, labels=seed))["id"]


async def _register(session_id: str, user: str = master_chat.SINGLE_USER_KEY) -> None:
    master_chat.store().set(user, session_id)


async def test_get_without_a_master_chat_has_no_id(client: httpx.AsyncClient) -> None:
    body = (await client.get("/v1/ae/master-chat")).json()
    assert body == {"session_id": None, "waiting": 0, "unseen": False}


async def test_get_returns_the_registered_one_and_counts_waiting(
    client: httpx.AsyncClient,
) -> None:
    store = get_conversation_store()
    master = await _session(client, "Master chat", {labels.STATUS: "review"})
    await _register(master)
    store.set_pending_elicitation_count(master, 3)  # it asks as pop-ups; it must not count itself
    await _session(client, "Needs me", {labels.STATUS: "review"})
    await _session(client, "Blocked", {labels.STATUS: "blocked"})
    await _session(client, "Plain")
    body = (await client.get("/v1/ae/master-chat")).json()
    assert body == {"session_id": master, "waiting": 2, "unseen": False}


async def test_a_label_alone_never_makes_a_master_chat(client: httpx.AsyncClient) -> None:
    await _session(client, "Labelled", OLD_LABEL)
    assert (await client.get("/v1/ae/master-chat")).json()["session_id"] is None


async def test_a_stale_label_is_ordinary_everywhere(client: httpx.AsyncClient) -> None:
    labelled = await _session(client, "Labelled", OLD_LABEL | {labels.STATUS: "working"})
    review = await _session(client, "Review", OLD_LABEL | {labels.STATUS: "review"})
    get_conversation_store().set_pending_elicitation_count(review, 1)
    capacity = (await client.get("/v1/ae/capacity")).json()
    assert [row["id"] for row in capacity["working"]] == [labelled]
    assert capacity["slots_used"] == 1
    with respx.mock(assert_all_called=False):
        items = (await client.get("/v1/ae/your-move")).json()["sessions"]["items"]
    assert [item["id"] for item in items] == [review]
    assert (await client.get("/v1/ae/master-chat")).json()["session_id"] is None


async def test_a_fork_of_the_master_chat_is_ordinary(client: httpx.AsyncClient) -> None:
    """A fork copies the labels, not the registry entry, so it holds a slot and is listed."""
    master = await _session(client, "Master chat", {labels.STATUS: "working"})
    await _register(master)
    # Built the way the server forks: the source's labels are copied and the source is named.
    copied = {labels.STATUS: "working", "omnigent.fork.source_id": master}
    fork = await _session(client, "Fork", copied)
    review = await _session(client, "Fork review", copied | {labels.STATUS: "review"})
    get_conversation_store().set_pending_elicitation_count(review, 1)
    capacity = (await client.get("/v1/ae/capacity")).json()
    assert [row["id"] for row in capacity["working"]] == [fork]
    with respx.mock(assert_all_called=False):
        items = (await client.get("/v1/ae/your-move")).json()["sessions"]["items"]
    assert [item["id"] for item in items] == [review]
    assert (await client.get("/v1/ae/master-chat")).json()["session_id"] == master


async def test_the_master_chat_holds_no_slot_and_is_not_listed(client: httpx.AsyncClient) -> None:
    master = await _session(client, "Master chat", {labels.STATUS: "working"})
    await _register(master)
    ordinary = await _session(client, "Ordinary", {labels.STATUS: "working"})
    body = (await client.get("/v1/ae/capacity")).json()
    assert body["slots_used"] == 1
    assert [row["id"] for row in body["working"]] == [ordinary]
    waiting = await _session(client, "Master asks", {labels.STATUS: "review"})
    await _register(waiting, "second-user")
    get_conversation_store().set_pending_elicitation_count(waiting, 1)
    with respx.mock(assert_all_called=False):
        part = (await client.get("/v1/ae/your-move")).json()["sessions"]
    assert part["items"] == []


async def test_get_drops_an_archived_one(client: httpx.AsyncClient) -> None:
    gone = await _session(client, "Archived master")
    await _register(gone)
    archived = await client.patch(f"/v1/sessions/{gone}", json={"archived": True})
    assert archived.status_code < 300, archived.text
    assert (await client.get("/v1/ae/master-chat")).json()["session_id"] is None
    assert master_chat.store().get(master_chat.SINGLE_USER_KEY) is None


async def test_get_drops_a_deleted_one(client: httpx.AsyncClient) -> None:
    await _register(GONE)
    response = await client.get("/v1/ae/master-chat")
    assert response.status_code == 200, response.text
    assert response.json()["session_id"] is None
    assert not master_chat.is_master(GONE)


async def test_post_replaces_an_archived_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, home: None
) -> None:
    old = await _session(client, "Old master")
    await _register(old)
    await client.patch(f"/v1/sessions/{old}", json={"archived": True})
    app = _App()
    monkeypatch.setattr(router_module, "_loopback", app)
    response = await client.post("/v1/ae/master-chat")
    assert response.json() == {"session_id": "conv_master", "created": True}
    assert master_chat.store().get(master_chat.SINGLE_USER_KEY) == "conv_master"


async def test_the_session_is_found_among_600_newer_top_level_ones(
    client: httpx.AsyncClient,
) -> None:
    master = await _session(client, "Master chat")
    await _register(master)
    store = get_conversation_store()
    for index in range(600):
        store.create_conversation(title=f"Newer {index}")
    assert (await client.get("/v1/ae/master-chat")).json()["session_id"] == master


async def _as(client: httpx.AsyncClient, headers: dict[str, str], title: str) -> str:
    saved = dict(client.headers)
    client.headers.update(headers)
    try:
        return await _session(client, title)
    finally:
        client.headers.clear()
        client.headers.update(saved)


async def test_a_session_shared_to_an_admin_is_never_their_master_chat(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    ae_permissions: None,
    monkeypatch: pytest.MonkeyPatch,
    home: None,
) -> None:
    from omnigent.server.auth import LEVEL_EDIT, LEVEL_MANAGE

    theirs = await _as(client, OTHER, "Their session")
    store = router_module._permission_store()
    for level in (LEVEL_EDIT, LEVEL_MANAGE):
        store.grant("owner@example.com", theirs, level)
        master_chat.store().set("owner@example.com", theirs)
        got = await client.get("/v1/ae/master-chat", headers=ADMIN)
        assert got.json()["session_id"] is None
        master_chat.store().set("owner@example.com", theirs)
        router_module._MASTER_VIEW.clear()
    app = _App()
    monkeypatch.setattr(router_module, "_loopback", app)
    master_chat.store().set("owner@example.com", theirs)
    opened = await client.post("/v1/ae/master-chat", headers=ADMIN)
    assert opened.json() == {"session_id": "conv_master", "created": True}
    assert master_chat.store().get("owner@example.com", multi_user=True) == "conv_master"


async def test_an_admin_owning_it_gets_it_back(
    client: httpx.AsyncClient, ae_admins: set[str], ae_permissions: None
) -> None:
    mine = await _as(client, ADMIN, "Admin master")
    grant = router_module._permission_store().get("owner@example.com", mine)
    assert grant is not None, "the creator is granted owner at create"
    master_chat.store().set("owner@example.com", mine)
    assert (await client.get("/v1/ae/master-chat", headers=ADMIN)).json()["session_id"] == mine
    router_module._MASTER_VIEW.clear()
    # Another user asking never sees the admin's entry.
    assert (await client.get("/v1/ae/master-chat", headers=OTHER)).json()["session_id"] is None


async def test_without_a_permission_store_nothing_is_owned(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    ae_permissions: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mine = await _as(client, ADMIN, "Admin master")
    master_chat.store().set("owner@example.com", mine)
    monkeypatch.setattr(router_module, "_permission_store", lambda: None)
    assert (await client.get("/v1/ae/master-chat", headers=ADMIN)).json()["session_id"] is None


async def test_get_without_a_count_when_the_source_fails(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _boom(now: float, user: str | None = None) -> dict[str, Any]:
        raise RuntimeError("store down")

    monkeypatch.setattr(router_module.your_move, "sessions_source", _boom)
    assert (await client.get("/v1/ae/master-chat")).json() == {
        "session_id": None,
        "waiting": None,
        "unseen": False,
    }


async def test_a_second_get_within_five_seconds_reads_no_store(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = (await client.get("/v1/ae/master-chat")).json()

    def _boom() -> Any:
        raise AssertionError("the store was read")

    monkeypatch.setattr(master_chat, "store", _boom)
    monkeypatch.setattr(router_module, "get_conversation_store", _boom)
    assert (await client.get("/v1/ae/master-chat")).json() == first


async def test_post_that_creates_drops_the_get_cache(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, home: None
) -> None:
    assert (await client.get("/v1/ae/master-chat")).json()["session_id"] is None
    monkeypatch.setattr(router_module, "_loopback", _App())
    assert (await client.post("/v1/ae/master-chat")).json()["created"] is True
    assert router_module._MASTER_VIEW == {}


async def test_post_creates_it_once_and_the_second_click_finds_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, home: None
) -> None:
    app = _App()
    monkeypatch.setattr(router_module, "_loopback", app)
    first = await client.post("/v1/ae/master-chat")
    assert first.status_code == 200, first.text
    assert first.json() == {"session_id": "conv_master", "created": True}
    assert app.creates == [
        {
            "agent_id": "ag_orch",
            "host_id": "host_box",
            "workspace": "/home/user",
            "title": "Master chat",
        }
    ]
    assert master_chat.is_master("conv_master")
    # The stub creates no real row, so seed the one the first click would have made.
    seeded = await _session(client, "Master chat")
    await _register(seeded)
    second = await client.post("/v1/ae/master-chat")
    assert second.json() == {"session_id": seeded, "created": False}
    assert len(app.creates) == 1


async def test_two_clicks_at_once_create_one_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, home: None
) -> None:
    """The per-caller lock: the second POST waits, then finds the first one's session."""
    creates: list[int] = []

    async def _slow(
        request: Request, method: str, path: str, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        if (method, path) == ("GET", "/v1/agents?limit=1000"):
            return httpx.Response(200, json=AGENTS)
        if (method, path) == ("GET", "/v1/hosts"):
            return httpx.Response(200, json={"hosts": [BOX]})
        if (method, path) == ("POST", "/v1/sessions"):
            creates.append(1)
            await asyncio.sleep(0.05)  # yields before the row exists
            row = await create_test_session(client, title="Master chat")
            return httpx.Response(201, json={"id": row["id"]})
        return httpx.Response(404, json={"detail": "not stubbed"})

    monkeypatch.setattr(router_module, "_loopback", _slow)
    first, second = await asyncio.gather(
        client.post("/v1/ae/master-chat"), client.post("/v1/ae/master-chat")
    )
    assert len(creates) == 1
    assert first.json()["session_id"] == second.json()["session_id"]
    assert sorted([first.json()["created"], second.json()["created"]]) == [False, True]


async def test_post_without_an_agent_is_a_503_sentence(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, home: None
) -> None:
    monkeypatch.setattr(router_module, "_loopback", _App(agents={"data": []}))
    response = await client.post("/v1/ae/master-chat")
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "master_chat_no_target"
    assert "no built-in agent named orchestrator" in error["message"]
    assert "click Master chat again" in error["message"]
    assert "Resume" not in error["message"]


async def test_post_create_failure_is_a_502(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, home: None
) -> None:
    monkeypatch.setattr(router_module, "_loopback", _App(create_status=422))
    response = await client.post("/v1/ae/master-chat")
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "master_chat_not_created"
    assert not master_chat.is_master("conv_master")


# ── the registry ─────────────────────────────────────────────────────────


def test_the_registry_survives_a_reload_from_its_file(tmp_path: Path) -> None:
    path = tmp_path / "master.json"
    master_chat.MasterChatStore(path).set("a@example.com", "conv_a")
    again = master_chat.MasterChatStore(path)
    assert again.get("a@example.com") == "conv_a"
    assert again.ids() == frozenset({"conv_a"})
    again.clear("a@example.com")
    assert master_chat.MasterChatStore(path).ids() == frozenset()


def test_is_master_loads_the_file_before_anyone_asks(tmp_path: Path) -> None:
    path = tmp_path / "master.json"
    path.write_text(json.dumps({"version": 1, "users": {"a": "conv_a"}}), encoding="utf-8")
    master_chat.reset_store(master_chat.MasterChatStore(path))
    assert master_chat.is_master("conv_a")
    assert not master_chat.is_master("conv_b")
    assert not master_chat.is_master(None)


def test_the_registry_works_in_memory_with_no_path() -> None:
    store = master_chat.MasterChatStore(None)
    store.set("a", "conv_a")
    assert store.get("a") == "conv_a"


def test_the_default_path_is_none_without_a_data_folder() -> None:
    assert master_chat._default_path() is None


def test_a_failed_write_keeps_the_entry_and_does_not_raise(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _refuse(*_args: Any) -> None:
        raise OSError("read-only file system")

    store = master_chat.MasterChatStore(tmp_path / "master.json")
    monkeypatch.setattr(master_chat.os, "replace", _refuse)
    store.set("a", "conv_a")
    store.set("b", "conv_b")
    assert store.ids() == frozenset({"conv_a", "conv_b"})
    assert len([r for r in caplog.records if "could not write" in r.message]) == 1


def test_a_bad_file_is_moved_aside(tmp_path: Path) -> None:
    path = tmp_path / "master.json"
    path.write_text("{not json", encoding="utf-8")
    store = master_chat.MasterChatStore(path)
    assert store.ids() == frozenset()
    assert list(tmp_path.glob("master.json.corrupt-*"))


def test_a_multi_user_read_drops_the_single_user_key(tmp_path: Path) -> None:
    path = tmp_path / "master.json"
    store = master_chat.MasterChatStore(path)
    store.set(master_chat.SINGLE_USER_KEY, "conv_old")
    assert store.get("a@example.com", multi_user=True) is None
    assert not store.ids()
    assert master_chat.MasterChatStore(path).ids() == frozenset()


# ── the red dot: ``unseen`` and ``POST /v1/ae/master-chat/seen`` (2026-11-28) ──


def _note_at(*keys: str, at: float | None = None) -> None:
    import time

    from ae_omni_policies import master_notes

    moment = time.time() if at is None else at
    master_notes._write(master_notes.state_path(), {k: {"note_at": moment} for k in keys})


async def test_unseen_is_true_after_a_note_and_false_after_seen(client: httpx.AsyncClient) -> None:

    key = master_chat.SINGLE_USER_KEY
    assert (await client.get("/v1/ae/master-chat")).json()["unseen"] is False
    _note_at(key)
    router_module.reset_master_chat_view()
    assert (await client.get("/v1/ae/master-chat")).json()["unseen"] is True
    # The cached answer is dropped by `seen`: the very next read is already false.
    assert (await client.post("/v1/ae/master-chat/seen")).json() == {"unseen": False}
    assert (await client.get("/v1/ae/master-chat")).json()["unseen"] is False


async def test_a_note_newer_than_the_last_open_shows_the_dot_again(
    client: httpx.AsyncClient,
) -> None:
    import time

    key = master_chat.SINGLE_USER_KEY
    await client.post("/v1/ae/master-chat/seen")
    _note_at(key, at=time.time() + 5)
    router_module.reset_master_chat_view()
    assert (await client.get("/v1/ae/master-chat")).json()["unseen"] is True


async def test_unseen_is_per_user_and_another_users_seen_changes_nothing(
    client: httpx.AsyncClient, ae_admins: set[str], ae_permissions: None
) -> None:

    _note_at("owner@example.com", "other@example.com")
    assert (await client.post("/v1/ae/master-chat/seen", headers=OTHER)).json() == {
        "unseen": False
    }
    mine = (await client.get("/v1/ae/master-chat", headers=ADMIN)).json()
    theirs = (await client.get("/v1/ae/master-chat", headers=OTHER)).json()
    assert mine["unseen"] is True
    assert theirs["unseen"] is False


async def test_unseen_is_false_when_notes_are_off(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:

    from ae_omni_policies import role_prefs

    _note_at(master_chat.SINGLE_USER_KEY)
    real = role_prefs.store()
    monkeypatch.setattr(real, "master_alerts", lambda user: False)
    assert (await client.get("/v1/ae/master-chat")).json()["unseen"] is False


async def test_seen_refuses_a_foreign_origin(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/v1/ae/master-chat/seen", headers={"Origin": "https://evil.example"}
    )
    assert response.status_code == 403
