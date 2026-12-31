"""The one-time wake-up routes (2026-12-15): list, set and cancel, owner only."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest
from omnigent.runtime import get_conversation_store
from tests.server.helpers import create_test_session

from ae_omni_policies import labels, wakeups
from ae_omni_policies import router as router_module
from ae_omni_policies.router import DEBUG_ROUTERS


async def _make(client: httpx.AsyncClient) -> str:
    return (await create_test_session(client, title="Lead"))["id"]


async def _set(client: httpx.AsyncClient, sid: str, **body: Any) -> httpx.Response:
    return await client.post(f"/v1/ae/sessions/{sid}/wakeups", json={"note": "look again", **body})


def test_the_loop_is_registered() -> None:
    assert any(entry[0] is wakeups.lifespan_router for entry in DEBUG_ROUTERS)


async def test_set_list_and_cancel(client: httpx.AsyncClient) -> None:
    sid = await _make(client)
    made = await _set(client, sid, in_minutes=10)
    assert made.status_code == 200, made.text
    rec = made.json()
    assert rec["state"] == "pending"
    assert rec["note"] == "look again"
    assert abs(rec["at"] - (time.time() + 600)) < 30
    assert [r["id"] for r in rec["pending"]] == [rec["id"]]
    assert "owner" not in rec
    listed = (await client.get(f"/v1/ae/sessions/{sid}/wakeups")).json()
    assert [r["id"] for r in listed["wakeups"]] == [rec["id"]]
    gone = await client.delete(f"/v1/ae/wakeups/{rec['id']}")
    assert gone.status_code == 200
    assert gone.json()["state"] == "cancelled"
    again = await client.delete(f"/v1/ae/wakeups/{rec['id']}")
    assert again.status_code == 200
    listed = (await client.get(f"/v1/ae/sessions/{sid}/wakeups")).json()
    assert [r["state"] for r in listed["wakeups"]] == ["cancelled"]


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"in_minutes": 0}, 422),
        ({"at": "2000-01-01T00:00:00+00:00"}, 422),
        ({"in_minutes": 5, "at": "2099-01-01T00:00:00+00:00"}, 422),
        ({"in_minutes": 5, "note": ""}, 422),
        ({"in_minutes": 5, "note": "yes [card k1]"}, 422),
        ({"in_minutes": 5, "extra": 1}, 422),
    ],
)
async def test_set_refuses_bad_times_and_notes(
    client: httpx.AsyncClient, body: dict[str, Any], status: int
) -> None:
    sid = await _make(client)
    got = await _set(client, sid, **body)
    assert got.status_code == status, got.text
    assert not wakeups.list_for(wakeups.shared_state(), sid)


async def test_set_refuses_archived_handed_off_and_full_chats(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = get_conversation_store()
    archived = await _make(client)
    store.update_conversation(archived, archived=True)
    got = await _set(client, archived, in_minutes=5)
    assert got.status_code == 409
    assert "Nothing was scheduled." in got.text
    moved = await _make(client)
    store.set_labels(moved, {labels.HANDOFF_TO: "conv_new"})
    assert (await _set(client, moved, in_minutes=5)).status_code == 409
    full = await _make(client)
    for _ in range(wakeups.MAX_PENDING_PER_CHAT):
        assert (await _set(client, full, in_minutes=5)).status_code == 200
    assert (await _set(client, full, in_minutes=5)).status_code == 409
    monkeypatch.setattr(wakeups, "MAX_CREATES_PER_CHAT_PER_DAY", 1)
    busy = await _make(client)
    assert (await _set(client, busy, in_minutes=5)).status_code == 200
    assert (await _set(client, busy, in_minutes=5)).status_code == 429


async def test_delete_answers_409_for_posting_fired_and_failed(client: httpx.AsyncClient) -> None:
    sid = await _make(client)
    state = wakeups.shared_state()
    ids = [(await _set(client, sid, in_minutes=5)).json()["id"] for _ in range(3)]
    now = time.time()
    for wake_id in ids:
        wakeups.claim(state, wake_id, now)
    wakeups.settle(state, ids[1], "fired", None, now)
    wakeups.settle(state, ids[2], "failed", "the chat was archived", now)
    for wake_id, kind in zip(ids, ("posting", "fired", "failed"), strict=True):
        got = await client.delete(f"/v1/ae/wakeups/{wake_id}")
        assert got.status_code == 409
        assert got.json()["error"]["state"] == kind
    assert "cannot be stopped" in (await client.delete(f"/v1/ae/wakeups/{ids[0]}")).text


async def test_another_owner_gets_404_everywhere(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await _make(client)
    wake_id = (await _set(client, sid, in_minutes=5)).json()["id"]

    async def never(*_args: Any) -> bool:
        return False

    monkeypatch.setattr(router_module, "_may_write_session", never)
    assert (await client.get(f"/v1/ae/sessions/{sid}/wakeups")).status_code == 404
    assert (await _set(client, sid, in_minutes=5)).status_code == 404
    gone = await client.delete(f"/v1/ae/wakeups/{wake_id}")
    assert gone.status_code == 404
    assert gone.json()["error"]["message"] == f"no wake-up {wake_id}"
    assert (await client.delete("/v1/ae/wakeups/unknown")).json()["error"]["message"] == (
        "no wake-up unknown"
    )
    assert wakeups.find(wakeups.shared_state(), wake_id)["state"] == "pending"  # type: ignore[index]


async def test_a_cancel_that_cannot_be_saved_is_a_503(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await _make(client)
    wake_id = (await _set(client, sid, in_minutes=5)).json()["id"]
    monkeypatch.setattr(wakeups, "cancel", lambda *_a: ("unsaved", {"state": "pending"}))
    got = await client.delete(f"/v1/ae/wakeups/{wake_id}")
    assert got.status_code == 503
    assert got.json()["error"]["state"] == "pending"
