"""PR 869 review round 1: one test per finding, each failing on the head it reviewed."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from omnigent.runtime import get_conversation_store, pending_elicitations
from test_cards import BROWSER, _file, _put, _steps, _World
from test_your_move import _failed, _mock_store

from ae_omni_policies import cards, labels, progress, waiting_nudge, your_move
from ae_omni_policies import router as router_module


def _reset() -> None:
    try:
        from ae_omni_policies import stop_dismissals
    except ImportError:
        return
    stop_dismissals.reset()


@pytest.fixture(autouse=True)
def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> cards.CardsState:
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(tmp_path / "cards.json"))
    monkeypatch.setenv(progress.STATE_FILE_ENV, str(tmp_path / "progress.json"))
    monkeypatch.setattr(router_module, "_stuck_cache", {})
    monkeypatch.setattr(router_module, "_waiting_cache", {}, raising=False)
    cards.reset_shared()
    progress.reset_shared()
    _reset()
    your_move.reset_cache()
    pending_elicitations.reset_for_tests()
    yield cards.shared_state()
    cards.reset_shared()
    progress.reset_shared()
    _reset()
    pending_elicitations.reset_for_tests()


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    router_module._progress_facts.reset()
    router_module._progress_sizes.reset()
    made = _World(monkeypatch)
    for sid in ("conv_a", "conv_b"):
        made.add(sid)
    return made


async def _dismiss(client: httpx.AsyncClient, sid: str) -> httpx.Response:
    return await client.post("/v1/ae/stopped/dismiss", json={"session_id": sid}, headers=BROWSER)


async def _brief_ids(client: httpx.AsyncClient) -> list[str]:
    your_move.reset_cache()
    with respx.mock(assert_all_called=False) as mock:
        _mock_store(mock)
        body = (await client.get("/v1/ae/your-move")).json()
    return [row["id"] for row in body["stopped"]["items"]]


def _degraded(monkeypatch: pytest.MonkeyPatch, by_session: dict[str, int], bad: list[str]) -> None:
    async def fake(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {
            "counts": {},
            "counts_by_session": by_session,
            "counts_by_family": {},
            "total": sum(by_session.values()),
            "degraded": bad,
        }

    monkeypatch.setattr(router_module, "owner_counts", fake)


# Items 1 and 9 (one design: a short cache the writes invalidate) --------------------------


async def test_get_progress_does_not_rebuild_the_list_on_every_call(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _file(_state, "conv_a", text="first")
    built = []
    real = router_module._waiting_view

    async def counting(*a: Any, **k: Any) -> dict[str, Any]:
        built.append(1)
        return await real(*a, **k)

    monkeypatch.setattr(router_module, "_waiting_view", counting)
    # A loaded runner can take longer than the real reuse window across three calls.
    monkeypatch.setattr(router_module, "WAITING_TTL_S", 600.0)
    for _ in range(3):
        assert (await client.get("/v1/ae/sessions/conv_a/progress")).status_code == 200
    assert len(built) == 1


async def test_a_card_dismissal_is_seen_by_the_cached_readers_at_once(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a", text="first")
    with respx.mock(assert_all_called=False) as mock:
        _mock_store(mock)
        before = (await client.get("/v1/ae/your-move")).json()["owner"]["total"]
        done = await client.post(
            f"/v1/ae/cards/{card['id']}/dismiss", json={"reason": "not_needed"}, headers=BROWSER
        )
        assert done.status_code == 200, done.text
        after = (await client.get("/v1/ae/your-move")).json()["owner"]["total"]
    assert before == 1 and after == 0


async def test_fresh_on_your_move_skips_the_cached_counts(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        _mock_store(mock)
        assert (await client.get("/v1/ae/your-move")).json()["owner"]["total"] == 0
        _file(_state, "conv_a", text="first")  # written outside any request
        got = (await client.get("/v1/ae/your-move", params={"fresh": "true"})).json()
    assert got["owner"]["total"] == 1


# Item 2 ------------------------------------------------------------------------------------


async def test_a_degraded_list_never_reads_as_nothing_waiting(
    client: httpx.AsyncClient,
    world: _World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _put(_steps(), "conv_a")
    router_module._progress_facts.reset()
    own = (await client.get("/v1/ae/sessions/conv_a/progress")).json()["counts"]
    router_module._progress_facts.reset()
    _degraded(monkeypatch, {"conv_a": 0}, ["cards"])
    got = (await client.get("/v1/ae/sessions/conv_a/progress")).json()
    assert got["counts"] == own
    assert got["counts_degraded"] == ["cards"]


# Item 3 ------------------------------------------------------------------------------------


async def test_waiting_is_the_steps_own_and_ignores_the_lists_extra_items(
    client: httpx.AsyncClient,
    world: _World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _put(_steps(), "conv_a")
    router_module._progress_facts.reset()
    _degraded(monkeypatch, {}, ["cards"])  # the view's own counts, untouched
    own = (await client.get("/v1/ae/sessions/conv_a/progress")).json()["counts"]["waiting"]
    router_module._progress_facts.reset()
    _degraded(monkeypatch, {"conv_a": 5}, [])
    got = (await client.get("/v1/ae/sessions/conv_a/progress")).json()["counts"]
    assert got["on_you"] == 5 and got["waiting"] == own


# Item 4 ------------------------------------------------------------------------------------


async def test_a_build_that_raced_a_write_is_not_reused_by_a_later_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow(*_a: Any, **_k: Any) -> dict[str, Any]:
        await asyncio.sleep(0)
        # a write request lands while the list is being built
        router_module._waiting_gen = getattr(router_module, "_waiting_gen", 0) + 1
        return {
            "counts": {},
            "counts_by_session": {},
            "counts_by_family": {},
            "total": 7,
            "degraded": [],
        }

    built = 0

    async def counted(*a: Any, **k: Any) -> dict[str, Any]:
        nonlocal built
        built += 1
        return await slow(*a, **k)

    monkeypatch.setattr(router_module, "_waiting_view", counted)
    await router_module.owner_counts(None, None)
    await router_module.owner_counts(None, None)  # asked after the raced build: its own build
    assert built == 2


def _counts(total: int, degraded: list[str] | None = None) -> dict[str, Any]:
    empty: dict[str, int] = {}
    return {
        "counts": empty,
        "counts_by_session": empty,
        "counts_by_family": empty,
        "total": total,
        "degraded": degraded or [],
    }


@pytest.mark.parametrize("degraded", [[], ["cards"]])
async def test_readers_that_wait_together_share_the_next_build_while_writes_land(
    monkeypatch: pytest.MonkeyPatch, degraded: list[str]
) -> None:
    """Six chats ask during a slow build and writes never stop: one more build answers all six
    (2026-12-16, each built its own and the timelines went minutes without a read)."""
    built = 0
    release = asyncio.Event()

    async def slow(*_a: Any, **_k: Any) -> dict[str, Any]:
        nonlocal built
        built += 1
        mine = built
        if mine == 1:
            await release.wait()
        router_module._waiting_gen += 1  # a write lands during every build
        return _counts(mine, degraded)

    monkeypatch.setattr(router_module, "_waiting_view", slow)
    monkeypatch.setattr(router_module, "_waiting_locks", {})  # a lock belongs to one test's loop
    first = asyncio.create_task(router_module.owner_counts(None, None))
    await asyncio.sleep(0.01)
    waiting = [asyncio.create_task(router_module.owner_counts(None, None)) for _ in range(6)]
    await asyncio.sleep(0.01)
    release.set()
    assert (await first)["total"] == 1
    # Never the first build: it started before they asked, so it may miss a write they saw.
    assert [got["total"] for got in await asyncio.gather(*waiting)] == [2] * 6
    assert built == 2


async def test_a_degraded_build_is_not_reused_by_a_later_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bodies = iter([_counts(0, ["cards"]), _counts(3)])

    async def view(*_a: Any, **_k: Any) -> dict[str, Any]:
        return next(bodies)

    monkeypatch.setattr(router_module, "_waiting_view", view)
    monkeypatch.setattr(router_module, "WAITING_TTL_S", 600.0)
    assert (await router_module.owner_counts(None, None))["degraded"] == ["cards"]
    assert (await router_module.owner_counts(None, None))["total"] == 3


# Item 5 ------------------------------------------------------------------------------------


async def test_a_dismissal_hides_the_item_not_the_fact_that_the_chat_is_stopped(
    client: httpx.AsyncClient,
) -> None:
    sid = await _failed(client, "Failed one", {labels.STATUS: "working"}, code="boom")
    assert (await _dismiss(client, sid)).status_code == 200
    conv = get_conversation_store().get_conversation(sid)
    assert your_move.stopped_conversations([conv]) == []
    assert waiting_nudge.quiet(conv) is True
    assert [c.id for c in your_move.failed_conversations([conv])] == [sid]


# Items 6 and 8 (one fix: no file read on the event loop) -----------------------------------


async def test_the_list_reads_the_dismissal_store_off_the_event_loop(
    client: httpx.AsyncClient,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import stop_dismissals

    sid = await _failed(client, "Failed one", {labels.STATUS: "working"}, code="boom")
    _file(_state, sid, text="first")
    on_loop: list[int] = []
    calls: list[int] = []
    real = stop_dismissals.entries

    def watching(*a: Any, **k: Any) -> Any:
        calls.append(1)
        try:
            asyncio.get_running_loop()
            on_loop.append(1)
        except RuntimeError:
            pass
        return real(*a, **k)

    monkeypatch.setattr(stop_dismissals, "entries", watching)
    assert (await client.get("/v1/ae/cards/waiting")).status_code == 200
    assert calls and on_loop == []


# Item 7 ------------------------------------------------------------------------------------


async def test_a_repeat_failure_alike_in_every_label_shows_again(
    client: httpx.AsyncClient,
) -> None:
    sid = await _failed(client, "Failed one", {labels.STATUS: "working"}, code="boom")
    assert (await _dismiss(client, sid)).status_code == 200
    assert sid not in await _brief_ids(client)
    store = get_conversation_store()
    store.set_session_live_status(sid, "running")
    assert sid not in await _brief_ids(client)  # seen not stopped: the dismissal is dropped
    store.set_session_live_status(sid, "failed")
    assert sid in await _brief_ids(client)


# Item 10 -----------------------------------------------------------------------------------


async def test_a_family_with_only_an_open_card_still_gets_its_count(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    _file(_state, "conv_a", text="first")
    with respx.mock(assert_all_called=False) as mock:
        _mock_store(mock)
        got = (await client.get("/v1/ae/your-move/families")).json()
    assert got["counts_by_session"]["conv_a"] == 1
    assert got["families"]["conv_a"]["on_you"] == 1


# Item 11 -----------------------------------------------------------------------------------


def test_an_old_dismissal_of_a_chat_still_failed_is_not_pruned_by_age(
    _state: cards.CardsState,
) -> None:
    from ae_omni_policies import stop_dismissals

    stop_dismissals.dismiss(_state, "old", "r:c", 5.0, now=10.0)
    stop_dismissals.dismiss(_state, "new", "r:c", 5.0, now=10.0 + 90 * 24 * 3600)
    assert "old" in stop_dismissals.entries(_state)
