"""A delivered message of the owner's closes the card it answers (2026-12-10)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from omnigent.server import item_observers
from test_cards import BROWSER, _file, _put, _step_post, _steps, _World

from ae_omni_policies import cards, labels, progress, waiting_nudge
from ae_omni_policies import router as router_module

#: An answer pasted from a vote page, with notes written under the vote line.
PASTED = (
    "[Attached: ~/.omnigent/attachments/image_1.png]\n\n"
    "Busy inbox: grouped by chat (1B). Buttons: filled (2A). Desktop space: wraps (5A). "
    "[vote waiting-cards-r3]\n\n"
    "Just a couple things:\n"
    "1. The list should appear only in one chat\n"
    "2. Match the mockups"
)


@pytest.fixture(autouse=True)
def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> cards.CardsState:
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(tmp_path / "cards.json"))
    monkeypatch.setenv(progress.STATE_FILE_ENV, str(tmp_path / "progress.json"))
    monkeypatch.setattr(router_module, "_text_cache", {})
    cards.reset_shared()
    progress.reset_shared()
    return cards.shared_state()


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    router_module._progress_facts.reset()
    router_module._progress_sizes.reset()
    made = _World(monkeypatch)
    made.add("conv_a")
    return made


def _item(text: str, at: float | None = None, **over: Any) -> Any:
    data = {"role": "user", "content": [{"type": "input_text", "text": text}]}
    data |= over.pop("data", {})
    return SimpleNamespace(
        id=over.pop("id", "item_1"),
        type="message",
        created_at=int(time.time() + 1 if at is None else at),
        created_by=over.pop("created_by", None),
        data=SimpleNamespace(**data),
    )


def _vote(state: cards.CardsState, sid: str = "conv_a", **kw: Any) -> dict[str, Any]:
    return _file(state, sid, kind="vote", tag="waiting-cards-r3", **kw)


def _stored(monkeypatch: pytest.MonkeyPatch, chats: dict[str, list[Any]]) -> None:
    def list_items(session_id: str, limit: int = 100, **kw: Any) -> Any:
        return SimpleNamespace(
            data=chats.get(session_id, [])[:limit], has_more=False, last_id=None
        )

    store = SimpleNamespace(list_items=list_items)
    monkeypatch.setattr(router_module, "get_conversation_store", lambda: store)


async def test_a_pasted_vote_with_notes_under_it_closes_its_card(
    world: _World, _state: cards.CardsState
) -> None:
    card = _vote(_state)
    assert await router_module.settle_from_message("conv_a", _item(PASTED)) == [card["id"]]
    stored = cards.get_card(_state, card["id"])
    assert stored["answered_at"] and stored["delivery"] == "chat"
    assert "Match the mockups" in stored["answer"] and "[vote" not in stored["answer"]
    assert await router_module.settle_from_message("conv_a", _item(PASTED)) == []


async def test_the_item_observer_settles_and_ticks_the_linked_step(
    world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, kind="decide")
    progress.write_record(
        progress.shared_state(), "conv_a", _step_post(card["id"]), progress.Facts(), time.time()
    )
    assert router_module.register_card_observer()
    item_observers.notify_items_persisted("conv_a", [_item(f"Yes. [card {card['id']}]")])
    states: list[str] = []
    for _ in range(500):  # the observer runs as a task and ticks the step after settling
        await asyncio.sleep(0.01)
        with progress.shared_state().locked() as data:
            steps = data["sessions"]["conv_a"]["checkpoints"]
            states = [s["state"] for s in steps if s.get("card_id") == card["id"]]
        if states == ["done"]:
            break
    assert cards.get_card(_state, card["id"])["answer"] == "Yes."
    assert states == ["done"]


@pytest.mark.parametrize(
    "item",
    [
        _item("> [vote waiting-cards-r3]"),
        _item("```\n[vote waiting-cards-r3]\n```"),
        _item("Child report: x (/c/conv_b) ended its turn.\n1B. [vote waiting-cards-r3]"),
        _item("What is [vote waiting-cards-r3] about?"),
        _item("1B. [vote waiting-cards-r3]", data={"is_meta": True}),
        _item("1B. [vote waiting-cards-r3]", data={"subagent_return_id": "r1"}),
        _item("1B. [vote waiting-cards-r3]", data={"role": "assistant"}),
        _item("1B. [vote waiting-cards-r3]", at=1.0),
    ],
    ids=["quoted", "fenced", "child-report", "mid-line", "meta", "hand-back", "assistant", "old"],
)
async def test_these_messages_close_nothing(
    world: _World, _state: cards.CardsState, item: Any
) -> None:
    card = _vote(_state)
    assert await router_module.settle_from_message("conv_a", item) == []
    assert cards.get_card(_state, card["id"])["answered_at"] is None


@pytest.mark.parametrize("kind", ["task", "look"])
async def test_task_and_look_cards_stay_open(
    world: _World, _state: cards.CardsState, kind: str
) -> None:
    card = _file(_state, kind=kind)
    assert await router_module.settle_from_message("conv_a", _item(f"[card {card['id']}]")) == []


async def test_an_authorless_message_counts_only_on_a_single_user_server(
    world: _World, _state: cards.CardsState, monkeypatch: pytest.MonkeyPatch
) -> None:
    card = _vote(_state)
    monkeypatch.delenv("OMNIGENT_LOCAL_SINGLE_USER")
    assert await router_module.settle_from_message("conv_a", _item(PASTED)) == []
    world.owned = set()
    other = _item(PASTED, created_by="someone@example.com")
    assert await router_module.settle_from_message("conv_a", other) == []
    world.owned = {"conv_a"}
    assert await router_module.settle_from_message("conv_a", other) == [card["id"]]


async def test_an_archived_chat_and_another_chats_card_stay_open(
    world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_b")
    card = _vote(_state)
    assert await router_module.settle_from_message("conv_b", _item(PASTED)) == []
    world.convs["conv_a"].archived = True
    assert await router_module.settle_from_message("conv_a", _item(PASTED)) == []
    assert cards.get_card(_state, card["id"])["answered_at"] is None


async def test_a_message_settles_cards_of_the_chats_that_handed_off_to_it(
    world: _World, _state: cards.CardsState
) -> None:
    card = _vote(_state)
    world.add("conv_b", labels={labels.HANDOFF_FROM: "conv_a"})
    # One label alone is not a handoff.
    assert await router_module.settle_from_message("conv_b", _item(PASTED)) == []
    world.convs["conv_a"].labels = {labels.HANDOFF_TO: "conv_b"}
    world.add("conv_c", labels={labels.HANDOFF_FROM: "conv_b"})
    world.convs["conv_b"].labels[labels.HANDOFF_TO] = "conv_c"
    assert await router_module.settle_from_message("conv_c", _item(PASTED)) == [card["id"]]


async def test_the_waiting_list_settles_chats_with_no_observer(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    card = _vote(_state)
    _stored(monkeypatch, {"conv_a": [_item(PASTED, at=time.time() + 1)]})
    listed = (await client.get("/v1/ae/cards/waiting")).json()
    assert listed["items"] == [] and listed["total"] == 0
    assert cards.get_card(_state, card["id"])["delivery"] == "chat"


async def test_the_pages_own_answer_after_the_server_settled_it_is_a_200(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, kind="decide", text="Ship?")
    line = f"{cards.answer_text(card, 'Yes')} [card {card['id']}]"
    await router_module.settle_from_message("conv_a", _item(line))
    path = f"/v1/ae/cards/{card['id']}/answer"
    again = await client.post(path, json={"answer": "Yes", "deliver": "client"}, headers=BROWSER)
    assert again.status_code == 200, again.text
    other = await client.post(path, json={"answer": "No", "deliver": "client"}, headers=BROWSER)
    assert other.status_code == 409


async def test_the_nudge_settles_before_it_reads_the_cards(
    world: _World, _state: cards.CardsState, monkeypatch: pytest.MonkeyPatch
) -> None:
    card = _file(_state, kind="decide")
    _put(_steps())
    _stored(monkeypatch, {"conv_a": [_item(f"Yes [card {card['id']}]", at=time.time() + 1)]})
    monkeypatch.setattr(router_module._owner_identity, "owner", lambda sid: None)
    await waiting_nudge.live_steps("conv_a")
    assert cards.get_card(_state, card["id"])["answered_at"]


async def test_filing_after_the_line_arrived_says_so_and_closes_nothing(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stored(monkeypatch, {"conv_a": [_item(PASTED, at=time.time() - 60)]})
    body = {"kind": "vote", "question": "Vote", "tag": "waiting-cards-r3"}
    filed = (await client.post("/v1/ae/sessions/conv_a/cards", json=body)).json()
    assert filed["answered_here"] is True
    assert cards.get_card(_state, filed["card_id"])["answered_at"] is None
