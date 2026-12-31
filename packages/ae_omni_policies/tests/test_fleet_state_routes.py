"""The fleet-state routes: scoped digest, the check-in gate, open items, the started set."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from test_router import START, _App, _session, home  # noqa: F401

from ae_omni_policies import fleet_state, labels, master_chat, sessions
from ae_omni_policies import router as router_module

pytestmark = pytest.mark.usefixtures("home")

WORKING = {labels.STATUS: "working"}


@pytest.fixture(autouse=True)
def _stores(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fleet_state.reset_store(fleet_state.SeenStore(tmp_path / "seen.json"))
    master_chat.reset_store(master_chat.MasterChatStore(tmp_path / "master.json"))
    router_module._owner_identity._permissions = None
    yield
    fleet_state.reset_store()
    master_chat.reset_store()


async def _master(client: httpx.AsyncClient) -> str:
    sid = await _session(client, "Master chat", {labels.STATUS: "reference"})
    master_chat.store().set(master_chat.SINGLE_USER_KEY, sid)
    return sid


async def test_the_digest_lists_open_sessions_and_folds_the_rest(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    work = await _session(client, "Build it", WORKING)
    await _session(client, "Finished", {labels.STATUS: "reference"})
    body = (await client.get("/v1/ae/fleet-state", params={"session_id": master})).json()
    assert body["full"] is True and body["why"] == "first look"
    assert [row["id"] for row in body["sessions"]] == [work]
    assert body["counts"]["reference"] >= 1
    again = (await client.get("/v1/ae/fleet-state", params={"session_id": master})).json()
    assert again["changes"] is None and again["since"] == body["v"]


async def test_a_diff_names_what_changed_and_a_stale_token_gets_the_whole_digest(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    await _session(client, "Build it", WORKING)
    first = (await client.get("/v1/ae/fleet-state", params={"session_id": master})).json()
    added = await _session(client, "Second", WORKING)
    diff = (await client.get("/v1/ae/fleet-state", params={"session_id": master})).json()
    assert [row["id"] for row in diff["changes"]["added"]] == [added]
    stale = (
        await client.get("/v1/ae/fleet-state", params={"session_id": master, "since": first["v"]})
    ).json()
    assert stale["full"] is True and "no longer held" in stale["why"]


async def test_an_unknown_asking_chat_is_a_404_and_records_nothing(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/v1/ae/fleet-state", params={"session_id": "conv_nobody"})
    assert response.status_code == 404
    assert fleet_state.store().get(master_chat.SINGLE_USER_KEY, "conv_nobody") is None


async def test_the_gate_skips_a_quiet_master_chat_and_wakes_for_news_and_for_others(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    other = await _session(client, "Another lead", WORKING)
    gate = "/v1/ae/fleet-state/gate"
    assert (await client.get(gate, params={"session_id": other})).json()["wake"] is True
    # Never looked: wakes. After a look with nothing new: quiet.
    assert (await client.get(gate, params={"session_id": master})).json()["wake"] is True
    await client.get("/v1/ae/fleet-state", params={"session_id": master})
    quiet = (await client.get(gate, params={"session_id": master})).json()
    assert quiet == {"wake": False, "reason": "no change"}
    # The gate marks nothing seen: news keeps waking the chat until it looks.
    await _session(client, "Fresh work", WORKING)
    for _ in range(2):
        assert (await client.get(gate, params={"session_id": master})).json()["wake"] is True
    await client.get("/v1/ae/fleet-state", params={"session_id": master})
    assert (await client.get(gate, params={"session_id": master})).json()["wake"] is False
    held = (await client.get("/v1/ae/fleet-state", params={"session_id": master})).json()
    assert held["quiet_checkins"] == 1


async def test_open_items_are_kept_shown_and_finished_only_by_the_master_chat(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    other = await _session(client, "Not the master", WORKING)
    items = "/v1/ae/fleet-state/items"
    refused = await client.post(items, json={"session_id": other, "text": "x"})
    assert refused.status_code == 403
    added = await client.post(
        items, json={"session_id": master, "text": "draft the plan", "due": "2000-01-01T00:00:00Z"}
    )
    assert added.status_code == 200, added.text
    item_id = added.json()["item"]["id"]
    body = (await client.get("/v1/ae/fleet-state", params={"session_id": master})).json()
    assert [(i["text"], i["overdue"]) for i in body["items"]] == [("draft the plan", True)]
    for bad in ({"text": "x", "done": item_id}, {}, {"text": "x", "due": "tomorrow"}):
        response = await client.post(items, json={"session_id": master, **bad})
        assert response.status_code == 422, bad
    assert (
        await client.post(items, json={"session_id": master, "done": "nope"})
    ).status_code == 404
    assert (
        await client.post(items, json={"session_id": master, "done": item_id})
    ).status_code == 200
    after = (
        await client.get("/v1/ae/fleet-state", params={"session_id": master, "full": True})
    ).json()
    assert after["items"] == []


async def test_only_the_users_own_master_chat_records_a_started_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    stranger = await _session(client, "Claims to lead", WORKING)
    app = _App()
    monkeypatch.setattr(router_module, "_loopback", app)
    mine = {k: v for k, v in START.items() if k != "orchestrator"}
    by_master = await client.post(
        "/v1/ae/sessions",
        json=mine | {"orchestrator": master, "caller": master, "standalone": True},
    )
    assert by_master.status_code == 200, by_master.text
    assert master_chat.store().is_started(master_chat.SINGLE_USER_KEY, "conv_resumed")
    master_chat.reset_store(master_chat.MasterChatStore(None))
    master_chat.store().set(master_chat.SINGLE_USER_KEY, master)
    by_other = await client.post(
        "/v1/ae/sessions",
        json=mine
        | {
            "orchestrator": stranger,
            "caller": stranger,
            "standalone": True,
            "place": "standalone",
            "key": "other-key",
        },
    )
    assert by_other.status_code == 200, by_other.text
    assert not master_chat.store().is_started(master_chat.SINGLE_USER_KEY, "conv_resumed")


async def test_a_non_master_caller_claiming_the_masters_id_is_not_recorded(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    stranger = await _session(client, "Claims the master", WORKING)
    monkeypatch.setattr(router_module, "_loopback", _App())
    mine = {k: v for k, v in START.items() if k != "orchestrator"}
    claimed = await client.post(
        "/v1/ae/sessions",
        json=mine | {"orchestrator": master, "caller": stranger, "standalone": True},
    )
    assert claimed.status_code == 200, claimed.text
    assert not master_chat.store().is_started(master_chat.SINGLE_USER_KEY, "conv_resumed")


async def test_the_card_views_never_mark_anything_seen_and_never_move_the_gate(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    await _session(client, "Build it", WORKING)
    await client.get("/v1/ae/fleet-state", params={"session_id": master})
    gate = "/v1/ae/fleet-state/gate"
    assert (await client.get(gate, params={"session_id": master})).json()["wake"] is False
    held_before = fleet_state.store().get(master_chat.SINGLE_USER_KEY, master)
    fresh = await _session(client, "Fresh work", WORKING)
    # The live card and the brief both read the new session; neither marks it seen.
    card = (await client.get("/v1/ae/fleet-state", params={"view": "card"})).json()
    assert card["working"]["n"] == 2 and card["v"] == 1
    brief = (
        await client.get("/v1/ae/fleet-state", params={"view": "brief", "session_id": master})
    ).json()
    assert brief["card"]["kind"] == "brief"
    assert fleet_state.store().get(master_chat.SINGLE_USER_KEY, master) == held_before
    assert (await client.get(gate, params={"session_id": master})).json()["wake"] is True
    after = (await client.get("/v1/ae/fleet-state", params={"session_id": master})).json()
    assert [row["id"] for row in after["changes"]["added"]] == [fresh]


async def test_the_card_views_do_not_prune_the_rebrief_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        master_chat.MasterChatStore, "prune_rebriefs", lambda self, *a, **k: calls.append("prune")
    )

    async def clean_lot(*_a: object, **_k: object) -> dict[str, object]:
        return {"lot": {"ok": True, "items": []}}  # no failed source: a read may prune

    monkeypatch.setattr(router_module, "your_move_view", clean_lot)
    await _master(client)
    await client.get("/v1/ae/fleet-state")
    assert calls == ["prune"]  # control: the tool's own read prunes
    calls.clear()
    await client.get("/v1/ae/fleet-state", params={"view": "card"})
    await client.get("/v1/ae/fleet-state", params={"view": "brief"})
    assert calls == []  # a 60-second poll must not forget a re-brief while CI re-runs


async def test_an_unknown_view_is_refused(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/ae/fleet-state", params={"view": "everything"})
    assert response.status_code == 422


async def test_the_gate_skips_the_check_in_while_off_and_wakes_again_in_ask_first(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    gate = "/v1/ae/fleet-state/gate"
    key = master_chat.SINGLE_USER_KEY
    master_chat.store().set_mode(key, "off")
    # Never looked would wake in Ask first; Off skips it and counts no wake.
    assert (await client.get(gate, params={"session_id": master})).json() == {
        "wake": False,
        "reason": "the master chat is Off",
    }
    assert int((fleet_state.store().get(key, master) or {}).get("wakes") or 0) == 0
    master_chat.store().set_mode(key, "ask")
    assert (await client.get(gate, params={"session_id": master})).json()["wake"] is True


async def test_the_digest_counts_slots_as_capacity_does(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    for n in range(3):
        await _session(client, f"Busy {n}", WORKING)
    quiet = {await _session(client, f"Quiet {n}", WORKING) for n in range(3)}
    real = sessions.last_moved
    monkeypatch.setattr(sessions, "_STARTED_AT", 0.0)
    monkeypatch.setattr(sessions, "last_moved", lambda row: 1000 if row.id in quiet else real(row))
    capacity = (await client.get("/v1/ae/capacity")).json()
    digest = (await client.get("/v1/ae/fleet-state", params={"session_id": master})).json()
    assert capacity["slots_used"] == digest["slots"]["used"] == 3
