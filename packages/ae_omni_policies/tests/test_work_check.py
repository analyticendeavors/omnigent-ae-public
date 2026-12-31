"""The work clock, the one ask it files, and the routes the rabbit hole card uses (2026-12-17)."""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from omnigent.runtime import get_conversation_store, pending_elicitations
from omnigent.server.ae_turn_edges import TurnEdge
from tests.server.helpers import create_test_session

from ae_omni_policies import labels, master_chat, release, slot_limit, work_check
from ae_omni_policies import router as router_module
from ae_omni_policies.rabbit_hole import ACK_KEY, TURNS_KEY, rabbit_hole

HOUR = 3600.0
CLAUDE = {"omnigent.wrapper": "claude-code-native-ui"}


class Policies:
    """The policy store's one call the check makes, with the rows the Settings page would hold."""

    def __init__(self) -> None:
        self.rows: list[Any] = []
        self.error: Exception | None = None
        self.set(4, 60)

    def set(self, hours: Any, turns: Any, *, enabled: bool = True, more: bool = False) -> None:
        row = SimpleNamespace(
            handler=work_check.HANDLER,
            enabled=enabled,
            factory_params={"hours": hours, "turns": turns},
        )
        self.rows = [*self.rows, row] if more else [row]

    def list_defaults(self) -> list[Any]:
        if self.error is not None:
            raise self.error
        return self.rows


@pytest.fixture()
def policies() -> Iterator[Policies]:
    made = Policies()
    slot_limit.remember_store(made)
    yield made
    slot_limit.remember_store(None)


class Rig:
    """A clock to move by hand, over a real conversation store."""

    def __init__(self, store: Any, policies: Policies) -> None:
        self.store = store
        self.policies = policies
        self.now = 1_800_000_000.0

    def chat(self, held: dict[str, str] | None = None, **kw: Any) -> str:
        return self.store.create_conversation(
            title="Long haul",
            agent_id=uuid.uuid4().hex,
            labels=CLAUDE if held is None else held,
            **kw,
        ).id

    def edge(self, sid: str, status: str, **kw: Any) -> None:
        work_check.on_edge(TurnEdge(sid, status, **kw))

    async def end(self, sid: str, status: str = "idle", completed: bool = True) -> None:
        """A stop edge and what the event loop does with it."""
        self.edge(sid, status, turn_completed=completed)
        await work_check._stopped(sid, status, completed)

    async def turn(self, sid: str, seconds: float) -> None:
        self.edge(sid, "running")
        self.now += seconds
        await self.end(sid)

    def work(self, sid: str) -> float:
        return (work_check.record(sid) or {}).get("work_s", 0.0)

    def asked(self, sid: str) -> bool:
        return any(row["session_id"] == sid for row in work_check.open_asks())


@pytest.fixture()
def rig(
    ae_stores: dict[str, Any],
    policies: Policies,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[Rig]:
    made = Rig(ae_stores["conversation_store"], policies)
    monkeypatch.setenv(work_check.STATE_FILE_ENV, str(tmp_path / "work.json"))
    monkeypatch.setattr(work_check, "_store", lambda: made.store)
    monkeypatch.setattr(work_check, "_now", lambda: made.now)
    monkeypatch.setattr(work_check, "DEBOUNCE_S", 0)
    pending_elicitations.reset_for_tests()
    pending_elicitations.set_count_persist_hook(None)
    pending_elicitations.set_elicitation_observer(None)
    yield made
    pending_elicitations.reset_for_tests()


def _popup(stream: str, eid: str, **params: Any) -> None:
    pending_elicitations.record_publish(
        stream, {"type": "response.elicitation_request", "elicitation_id": eid, "params": params}
    )


# ── the clock ────────────────────────────────────────────────────────────


async def test_turns_add_up_and_the_gap_between_them_does_not(rig: Rig) -> None:
    sid = rig.chat()
    await rig.turn(sid, 600)
    rig.now += 14 * HOUR  # the night
    await rig.turn(sid, 300)
    assert rig.work(sid) == 900
    assert work_check.record(sid)["open"] is False


@pytest.mark.parametrize("status", ["waiting", "failed", "interrupted"])
async def test_every_other_stop_ends_the_clock_and_files_nothing(rig: Rig, status: str) -> None:
    sid = rig.chat()
    rig.edge(sid, "running")
    rig.now += 5 * HOUR
    await rig.end(sid, status, completed=False)
    rig.now += 5 * HOUR
    work_check.tick()
    assert rig.work(sid) == 5 * HOUR
    assert not rig.asked(sid)


async def test_a_stop_with_a_live_helper_stops_the_clock(rig: Rig) -> None:
    sid = rig.chat()
    rig.edge(sid, "running")
    rig.now += 100
    rig.edge(sid, "idle", turn_completed=True, background_task_count=1)
    rig.now += 2 * HOUR
    rig.edge(sid, "prompt")  # opens no clock: the first real work publishes ``running``
    rig.now += 50
    work_check.tick()
    assert rig.work(sid) == 100


async def test_an_own_pop_up_is_not_work_and_a_helpers_copy_is(rig: Rig) -> None:
    sid, helper = rig.chat(), rig.chat()
    rig.edge(sid, "running")
    rig.now += 30
    work_check.tick()
    _popup(sid, "own")
    rig.now += 30
    work_check.tick()
    assert rig.work(sid) == 30
    pending_elicitations.resolve(sid, "own")
    _popup(sid, "copy", target_session_id=helper, ae_family_child=True)
    rig.now += 30
    work_check.tick()
    assert rig.work(sid) == 60


async def test_a_restart_in_a_turn_keeps_the_total_and_goes_on(rig: Rig) -> None:
    sid, ended = rig.chat(), rig.chat()
    for one in (sid, ended):
        rig.edge(one, "running")
    rig.now += 60
    work_check.tick()
    rig.now += 20  # lost: less than one tick
    work_check.reset()
    rig.store.set_session_live_status(sid, "running")
    rig.now += 100
    work_check.resume()
    assert work_check.record(ended)["open"] is False
    rig.now += 40
    await rig.end(sid)
    assert (rig.work(sid), rig.work(ended)) == (100, 60)


async def test_a_clock_resumed_for_a_dead_host_stops_after_half_an_hour(rig: Rig) -> None:
    dead, alive = rig.chat(), rig.chat()
    for one in (dead, alive):
        rig.store.set_session_live_status(one, "running")
        rig.edge(one, "running")
    rig.now += 60
    work_check.tick()
    work_check.reset()
    work_check.resume()
    rig.edge(alive, "running")
    for _ in range(100):
        rig.now += 30
        work_check.tick()
    assert rig.work(dead) == 60 + work_check.RESUME_S
    assert rig.work(alive) == 60 + 3000
    assert work_check.record(dead)["open"] is False


async def test_the_clock_of_a_deleted_chat_stops(rig: Rig) -> None:
    gone, kept = rig.chat(), rig.chat()
    for sid in (gone, kept):
        rig.edge(sid, "running")
    await rig.store.delete_conversation(gone)
    rig.now += 30
    work_check.tick()
    assert set(work_check._runs) == {kept} and work_check._carry == {}
    assert work_check.record(gone) is None and rig.work(kept) == 30


def test_a_lost_stop_edge_does_not_count_the_night(rig: Rig) -> None:
    sid = rig.chat()
    rig.store.set_session_live_status(sid, "idle")
    rig.edge(sid, "running")
    rig.now += 5
    work_check.tick()  # the row is written a moment after the edge, so it is not believed yet
    rig.store.set_session_live_status(sid, "running")
    for _ in range(4):
        rig.now += 30
        work_check.tick()
    assert rig.work(sid) == 125
    rig.store.set_session_live_status(sid, "failed")
    for _ in range(100):
        rig.now += 30
        work_check.tick()
    assert rig.work(sid) == 125 and work_check.record(sid)["open"] is False


def test_a_tick_reads_every_chat_in_one_query(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[int] = []
    real = rig.store.get_conversations
    monkeypatch.setattr(rig.store, "get_conversations", lambda ids: reads.append(1) or real(ids))
    for _ in range(3):
        rig.edge(rig.chat(), "running")
    rig.now += 30
    work_check.tick()
    assert reads == [1]


# ── the one ask ──────────────────────────────────────────────────────────


async def test_it_asks_at_a_turn_end_and_once(rig: Rig) -> None:
    sid = rig.chat()
    rig.store.set_session_state(sid, {TURNS_KEY: 12})
    rig.edge(sid, "running")
    rig.now += 5 * HOUR
    work_check.tick()
    await rig.end(sid, completed=False)  # a bare idle of a Claude chat is a guess
    assert not rig.asked(sid)
    await rig.end(sid)
    [row] = work_check.open_asks()
    assert (row["asked_work_s"], row["asked_messages"]) == (5 * HOUR, 12)
    assert work_check.settle(sid, "keep") and not work_check.settle(sid, "park")
    await rig.turn(sid, 5 * HOUR)
    assert work_check.open_asks() == []


async def test_the_message_threshold_asks_alone(rig: Rig) -> None:
    sid = rig.chat()
    rig.store.set_session_state(sid, {TURNS_KEY: 60})
    rig.policies.set(4, 0)
    await rig.turn(sid, 60)
    assert not rig.asked(sid)  # turns: 0 drops that threshold
    rig.policies.set(4, 60)
    await rig.turn(sid, 60)
    assert rig.asked(sid)


async def test_another_harness_asks_on_an_idle_that_holds(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(work_check, "DEBOUNCE_S", 0.05)
    sid = rig.chat({})
    rig.edge(sid, "running")
    rig.now += 5 * HOUR
    rig.edge(sid, "idle")
    between = asyncio.create_task(work_check._stopped(sid, "idle", False))
    await asyncio.sleep(0.01)
    rig.edge(sid, "running")  # only a pause between two steps
    await between
    assert not rig.asked(sid)
    await rig.end(sid, completed=False)
    assert rig.asked(sid)


async def test_a_restart_in_a_turn_still_asks_at_its_end(rig: Rig) -> None:
    sid = rig.chat()
    rig.edge(sid, "running")
    rig.now += 5 * HOUR
    work_check.tick()
    work_check.reset()
    await rig.end(sid)  # before the clocks resumed
    assert rig.asked(sid)


async def test_a_policy_switched_off_during_a_turn_asks_nothing(rig: Rig) -> None:
    sid = rig.chat()
    rabbit_hole()({"type": "request", "context": {"conversation_id": sid}, "data": {}})
    rig.edge(sid, "running")
    rig.now += 5 * HOUR
    rig.policies.set(4, 60, enabled=False)
    await rig.end(sid)
    assert not rig.asked(sid)
    rig.policies.set(4, 60)
    await rig.turn(sid, 1)
    assert rig.asked(sid)


@pytest.mark.parametrize("broken", ["failed", "interrupted"])
async def test_the_idle_that_trails_a_broken_turn_asks_nothing(rig: Rig, broken: str) -> None:
    sid = rig.chat({})  # not a Claude chat, whose bare idle never asks
    rig.store.set_session_state(sid, {TURNS_KEY: 60})
    rig.edge(sid, "running")
    await rig.end(sid, broken, completed=False)
    await rig.end(sid, completed=False)
    assert not rig.asked(sid)
    rig.edge(sid, "running")
    await rig.end(sid, completed=False)
    assert rig.asked(sid)


async def test_an_unreadable_policy_store_asks_at_the_next_turn_end(rig: Rig) -> None:
    sid = rig.chat()
    rig.policies.error = RuntimeError("down")
    await rig.turn(sid, 5 * HOUR)
    assert not rig.asked(sid) and rig.work(sid) == 5 * HOUR
    rig.policies.error = None
    await rig.turn(sid, 1)
    assert rig.asked(sid)


def test_the_thresholds_are_the_strictest_enabled_policy(policies: Policies) -> None:
    assert work_check.thresholds() == (4, 60)
    policies.set(3, 0, more=True)  # turns: 0 sets no message limit
    policies.set(0, 5, more=True)  # hours: 0 is a policy switched off
    policies.set(1, 1, enabled=False, more=True)
    policies.rows.append(SimpleNamespace(handler="other.policy", enabled=True, factory_params={}))
    assert work_check.thresholds() == (3, 60)
    policies.set(0, 60)
    assert work_check.thresholds() is None
    policies.set(None, "many")  # what the factory would not take: its defaults
    assert work_check.thresholds() == (4, 60)
    policies.rows[0].factory_params = None
    assert work_check.thresholds() == (4, 60)
    policies.rows = []
    assert work_check.thresholds() is None
    slot_limit.remember_store(None)
    assert work_check.thresholds() is None


async def test_a_slow_tick_hides_no_seconds_from_the_turn_end(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """14,380 s saved, 30 s in a tick that stands still after its read, then the turn ends."""
    sid = rig.chat()
    rig.edge(sid, "running")
    rig.now += 14_380
    work_check.tick()
    rig.now += 30
    reading, go_on = threading.Event(), threading.Event()
    ticker: list[int] = []

    class Slow:
        def __getattr__(self, name: str) -> Any:
            real = getattr(rig.store, name)

            def call(*args: Any) -> Any:
                found = real(*args)
                if threading.get_ident() in ticker:
                    reading.set()
                    assert go_on.wait(10)
                return found

            return call

    def slow_tick() -> None:
        ticker.append(threading.get_ident())
        work_check.tick()

    monkeypatch.setattr(work_check, "_store", Slow)
    thread = threading.Thread(target=slow_tick)
    thread.start()
    try:
        assert await asyncio.to_thread(reading.wait, 10)
        rig.now += 1
        await rig.end(sid)
        assert rig.asked(sid)
    finally:
        go_on.set()
        thread.join(10)
    assert rig.work(sid) == 14_411


async def test_an_old_yes_means_no_card(rig: Rig) -> None:
    sid = rig.chat()
    rig.store.set_session_state(sid, {ACK_KEY: "1", TURNS_KEY: 90})
    await rig.turn(sid, 9 * HOUR)
    assert not rig.asked(sid)


async def test_helpers_sub_agents_and_the_master_chat_are_never_asked(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    lead = rig.chat()
    helper = rig.chat({**CLAUDE, labels.ORCH: lead})
    sub = rig.chat(kind="sub_agent", parent_conversation_id=lead)
    master = rig.chat()
    registry = master_chat.MasterChatStore()
    registry.set("owner", master)
    monkeypatch.setattr(master_chat, "_store", registry)
    for sid in (helper, sub, master):
        await rig.turn(sid, 9 * HOUR)
        assert work_check.record(sid) is None


async def test_the_lifespan_hears_edges_from_a_worker_thread(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from omnigent.server import ae_turn_edges

    sid = rig.chat()
    async with work_check.lifespan(None):
        ae_turn_edges.notify_turn_edge(sid, "running")
        rig.now += 5 * HOUR
        await asyncio.to_thread(ae_turn_edges.notify_turn_edge, sid, "idle", turn_completed=True)
        async with asyncio.timeout(5):
            while not rig.asked(sid):
                await asyncio.sleep(0.01)
        other = rig.chat()
        ae_turn_edges.notify_turn_edge(other, "running")
        rig.now += 70
    assert work_check.record(other)["work_s"] == 70  # written on the way down
    assert work_check.record(other)["open"] is True
    monkeypatch.setenv(work_check.ENABLED_ENV, "0")
    async with work_check.lifespan(None):
        assert work_check.on_edge not in ae_turn_edges._observers


def test_the_file_keeps_the_newest_chats_and_each_one_asked(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(work_check, "MAX_CHATS", 2)
    first, *rest = [rig.chat() for _ in range(5)]
    with work_check.shared_state().locked() as data:
        data["chats"][first] = {"work_s": 4 * HOUR, "asked_at": 1.0, "settled_at": 2.0}
    for sid in rest:
        rig.edge(sid, "running")
        rig.now += 30
        work_check.tick()
        work_check._runs.clear()
    with work_check.shared_state().locked() as data:
        assert set(data["chats"]) == {first, *rest[-2:]}


def test_the_words() -> None:
    assert work_check.time_text(4.9 * HOUR) == "4 h"
    assert work_check.time_text(35 * 60) == "35 min"
    assert work_check.time_text(0) == "1 min"
    assert work_check.ask_text(4 * HOUR, 62) == (
        "4 h of work in this chat, 62 messages. Still one task?"
    )


# ── the list and the buttons ─────────────────────────────────────────────


async def _asked(client: httpx.AsyncClient, **kwargs: Any) -> str:
    """A chat with an open check: 4 hours, 62 messages."""
    sid = (await create_test_session(client, title="Long haul", **kwargs))["id"]
    with work_check.shared_state().locked() as data:
        data["chats"][sid] = {
            "work_s": 4 * HOUR,
            "asked_at": 1_800_000_000.0,
            "asked_work_s": 4 * HOUR,
            "asked_messages": 62,
        }
    return sid


async def _items(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    body = (await client.get("/v1/ae/cards/waiting")).json()
    return [i for i in body["items"] if i["kind"] == "rabbit"]


async def _press(client: httpx.AsyncClient, sid: str, choice: str, **kw: Any) -> httpx.Response:
    kw.setdefault("headers", {"Sec-Fetch-Site": "same-origin"})
    return await client.post(f"/v1/ae/sessions/{sid}/rabbit", json={"choice": choice}, **kw)


@pytest.fixture()
def posts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    sent: list[tuple[str, dict[str, Any]]] = []

    async def post(_request: Any, path: str, body: dict[str, Any]) -> httpx.Response:
        sent.append((path, body))
        return httpx.Response(202, json={"queued": True})

    monkeypatch.setattr(router_module, "_loopback_post", post)
    return sent


async def test_the_check_is_listed_and_counted_and_blocks_nothing(
    client: httpx.AsyncClient,
) -> None:
    sid = await _asked(client)
    body = (await client.get("/v1/ae/cards/waiting")).json()
    [item] = [i for i in body["items"] if i["kind"] == "rabbit"]
    assert item["id"] == f"rabbit:{sid}"
    assert item["text"] == "4 h of work in this chat, 62 messages. Still one task?"
    assert (item["work_s"], item["messages"], item["can_hand_off"]) == (4 * HOUR, 62, False)
    assert (item["choices"], item["pr"], item["answered_pending"]) == ([], None, False)
    assert body["counts"]["rabbit"] == 1 and body["counts_by_session"][sid] == 1
    row = get_conversation_store().get_conversation(sid)
    assert not row.pending_elicitation_count and not release.is_mid_turn(row)


async def test_a_parked_closed_or_archived_chat_does_not_list_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await _asked(client)
    store = get_conversation_store()
    for status in (labels.PARKED, labels.REFERENCE):
        store.set_labels(sid, {labels.STATUS: status})
        assert await _items(client) == []
    store.set_labels(sid, {labels.STATUS: labels.REVIEW})
    assert len(await _items(client)) == 1
    monkeypatch.setenv(work_check.ENABLED_ENV, "0")
    assert await _items(client) == []
    monkeypatch.delenv(work_check.ENABLED_ENV)
    await client.patch(f"/v1/sessions/{sid}", json={"archived": True})
    assert await _items(client) == []


async def test_keep_going_posts_nothing_and_a_second_press_does_nothing(
    client: httpx.AsyncClient, posts: list[Any]
) -> None:
    sid = await _asked(client)
    before = get_conversation_store().get_conversation(sid)
    both = await asyncio.gather(_press(client, sid, "keep"), _press(client, sid, "keep"))
    late = await _press(client, sid, "park")
    assert [r.status_code for r in (*both, late)] == [200, 200, 200]
    assert sorted(r.json()["recorded"] for r in both) == [False, True]
    assert (late.json()["choice"], late.json()["recorded"]) == ("keep", False)
    after = get_conversation_store().get_conversation(sid)
    assert (after.labels, after.session_state) == (before.labels, before.session_state)
    assert posts == [] and await _items(client) == []


async def test_park_sets_only_the_status(client: httpx.AsyncClient, posts: list[Any]) -> None:
    sid = await _asked(client)
    before = get_conversation_store().get_conversation(sid).labels or {}
    assert (await _press(client, sid, "park")).json()["recorded"] is True
    after = get_conversation_store().get_conversation(sid).labels
    assert after == {**before, labels.STATUS: labels.PARKED}
    assert posts == [] and work_check.record(sid)["choice"] == "park"


async def test_hand_off_posts_one_line_and_a_refused_one_keeps_the_check(
    client: httpx.AsyncClient, posts: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await _asked(client)
    assert (await _press(client, sid, "handoff")).status_code == 422  # not a Claude chat
    assert posts == [] and len(await _items(client)) == 1

    monkeypatch.setattr(router_module, "_handoff_refusal", lambda _conv: None)
    sent = router_module._loopback_post

    async def refuse(*_a: Any) -> httpx.Response:
        return httpx.Response(202, json={"queued": False, "denied": True, "reason": "full"})

    monkeypatch.setattr(router_module, "_loopback_post", refuse)
    refused = await _press(client, sid, "handoff")
    assert refused.status_code == 502 and "full" in refused.json()["error"]["message"]
    assert (await _items(client))[0]["can_hand_off"] is True

    monkeypatch.setattr(router_module, "_loopback_post", sent)
    assert (await _press(client, sid, "handoff")).status_code == 200
    assert (await _press(client, sid, "handoff")).json()["recorded"] is False
    [(path, body)] = posts
    assert path == f"/v1/sessions/{sid}/events"
    assert body["data"]["content"][0]["text"] == router_module.RABBIT_HANDOFF_TEXT
    assert await _items(client) == []
    # A button wrote the line, so it is no message of the owner's.
    event = {"type": "request", "data": {"user_content": router_module.RABBIT_HANDOFF_TEXT}}
    assert rabbit_hole()(event) is None


async def test_an_agent_and_a_bad_body_are_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await _asked(client)
    assert (await _press(client, sid, "later")).status_code == 422
    assert (await _press(client, "no-such-chat", "keep")).status_code == 404
    plain = (await create_test_session(client, title="Short"))["id"]
    assert (await _press(client, plain, "keep")).status_code == 404
    assert (await _press(client, sid, "keep", headers={})).status_code == 403  # no browser
    assert len(await _items(client)) == 1


async def test_only_who_may_write_the_chat_sees_and_answers_its_check(
    client: httpx.AsyncClient, ae_permissions: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import auth

    async def signed_in(_request: Any, _user: str | None) -> tuple[None, None]:
        return None, None

    monkeypatch.setattr(auth, "browser_problem", signed_in)
    same = {"Sec-Fetch-Site": "same-origin"}
    ann = {**same, "X-Forwarded-Email": "ann@example.com"}
    bob = {**same, "X-Forwarded-Email": "bob@example.com"}
    client.headers.update(ann)
    sid = await _asked(client)

    async def listed(who: dict[str, str]) -> list[str]:
        body = (await client.get("/v1/ae/cards/waiting", headers=who)).json()
        return [i["session_id"] for i in body["items"] if i["kind"] == "rabbit"]

    assert (await listed(ann), await listed(bob)) == ([sid], [])
    assert (await _press(client, sid, "park", headers=bob)).status_code == 404
    assert work_check.record(sid).get("settled_at") is None
    assert (await _press(client, sid, "keep", headers=ann)).json()["recorded"] is True


async def test_from_a_message_to_the_card_through_the_events_route(
    client: httpx.AsyncClient, policies: Policies, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One chat whose status edges name it with and without its prefix: the route takes both."""
    from omnigent.runtime import get_caps
    from omnigent.runtime.caps import RuntimeCaps
    from omnigent.server.routes import sessions as sessions_module
    from omnigent.server.routes._sessions.helpers import _NativeTerminalEnsureOutcome
    from omnigent.spec.types import FunctionPolicySpec, FunctionRef

    policies.set(4, 1)
    spec = FunctionPolicySpec(
        name="ae_rabbit_hole",
        on=None,
        function=FunctionRef(path=work_check.HANDLER, arguments={"hours": 4, "turns": 1}),
    )
    caps = RuntimeCaps(execution_timeout=get_caps().execution_timeout, default_policies=[spec])
    monkeypatch.setattr("omnigent.server.routes.sessions.get_caps", lambda: caps)
    ready = AsyncMock(return_value=_NativeTerminalEnsureOutcome(error=None))
    monkeypatch.setattr(sessions_module, "_ensure_native_terminal_ready", ready)
    started = AsyncMock(return_value=True)
    monkeypatch.setattr(sessions_module, "_ensure_runner_session_initialized", started)
    sid = (await create_test_session(client, title="Long haul", labels=CLAUDE))["id"]

    async def post(name: str, kind: str, **data: Any) -> None:
        answer = await client.post(
            f"/v1/sessions/{name}/events", json={"type": kind, "data": data}
        )
        assert answer.status_code == 202, answer.text

    taken = httpx.MockTransport(lambda _request: httpx.Response(202, json={}))
    async with (
        work_check.lifespan(None),
        httpx.AsyncClient(transport=taken, base_url="http://runner") as runner,
    ):
        for module in ("sessions", "_sessions.orchestration"):
            monkeypatch.setattr(
                f"omnigent.server.routes.{module}._get_runner_client",
                AsyncMock(return_value=runner),
            )
        words = [{"type": "input_text", "text": "go"}]
        await post(sid, "message", role="user", content=words)
        assert get_conversation_store().get_conversation(sid).session_state[TURNS_KEY] == 1
        await post(f"conv_{sid}", "external_session_status", status="running")
        assert set(work_check._runs) == {sid}
        # The status file's own idle comes a moment before the Stop hook's.
        await post(sid, "external_session_status", status="idle")
        assert work_check._runs == {} and await _items(client) == []
        await post(f"conv_{sid}", "external_session_status", status="idle", turn_completed=True)
        async with asyncio.timeout(5):
            while not (items := await _items(client)):
                await asyncio.sleep(0.01)
    assert [(i["session_id"], i["messages"]) for i in items] == [(sid, 1)]
