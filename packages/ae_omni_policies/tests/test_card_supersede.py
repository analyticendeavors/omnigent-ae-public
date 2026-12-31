"""A newer question closes the older one it replaces (``supersedes``, 2026-12-10)."""

# ruff: noqa: F811 (fixtures imported from test_cards are named again as arguments)

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest
from test_card_settle import _item, _state, _stored, world  # noqa: F401 (fixtures)
from test_cards import BROWSER, _file, _step_post, _World

from ae_omni_policies import cards, progress
from ae_omni_policies import mcp as mcp_module
from ae_omni_policies import router as router_module


async def _ask(client: httpx.AsyncClient, **body: Any) -> httpx.Response:
    body.setdefault("kind", "decide")
    body.setdefault("question", "Newer?")
    return await client.post("/v1/ae/sessions/conv_a/cards", json=body)


def _step_states(card_id: str) -> list[str]:
    record_step = progress.shared_state()
    with record_step.locked() as data:
        record = data["sessions"]["conv_a"]
        return [c["state"] for c in record["checkpoints"] if c.get("card_id") == card_id]


def test_replacing_closes_in_one_write_and_frees_the_cap(_state: cards.CardsState) -> None:
    held = [_file(_state) for _ in range(cards.MAX_OPEN_PER_SESSION)]
    with pytest.raises(cards.CardsFull):
        _file(_state)
    other = _file(_state, "conv_b")
    new = _file(_state, supersedes=[held[0]["id"], other["id"], "0" * 32])
    assert new["superseded"] == [held[0]["id"]]
    assert [n["why"] for n in new["not_superseded"]] == ["other_session", "missing"]
    old = cards.get_card(_state, held[0]["id"])
    assert old["closed_reason"] == "replaced" and old["replaced_by"] == new["id"]
    assert cards.get_card(_state, other["id"])["closed_by"] is None


def test_a_held_tag_is_refused_unless_its_card_is_replaced(_state: cards.CardsState) -> None:
    first = _file(_state, kind="vote", tag="round-3")
    with pytest.raises(cards.CardInvalid, match="supersedes"):
        _file(_state, kind="vote", tag="round-3")
    second = _file(_state, kind="vote", tag="round-3", supersedes=[first["id"]])
    third = _file(_state, kind="vote", tag="round-3", supersedes=[second["id"]])
    assert _file(_state, "conv_b", kind="vote", tag="round-3")
    cards.settle(_state, third["id"], answer="1B")
    assert _file(_state, kind="vote", tag="round-3")  # only an open card holds a tag


async def test_a_late_answer_to_a_replaced_card_is_accepted(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    old = _file(_state)
    await _ask(client, supersedes=[old["id"]])
    with _state.locked() as data:  # long past the restore window
        data["cards"][old["id"]]["replaced_at"] -= 3600
    answered = await client.post(
        f"/v1/ae/cards/{old['id']}/answer",
        json={"answer": "Yes", "deliver": "client"},
        headers=BROWSER,
    )
    assert answered.status_code == 200, answered.text
    stored = cards.get_card(_state, old["id"])
    assert stored["answer"] == "Yes" and stored["replaced_by"]


async def test_steps_follow_the_replacing_card_without_a_rewrite(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    old = _file(_state)
    progress.write_record(
        progress.shared_state(), "conv_a", _step_post(old["id"]), progress.Facts(), time.time()
    )
    new = (await _ask(client, supersedes=[old["id"]])).json()["card_id"]
    assert cards.settled_cards(_state, session_id="conv_a") == {}
    assert cards.covered_ids(_state, "conv_a") == {old["id"], new}
    assert _step_states(old["id"]) != ["done"]
    closed = await client.post(f"/v1/ae/sessions/conv_a/cards/{new}/close")
    assert closed.status_code == 200
    assert old["id"] in cards.settled_cards(_state, session_id="conv_a")
    assert _step_states(old["id"]) == ["done"]


def test_a_replaced_card_outlives_48_hours_while_its_successor_waits(
    _state: cards.CardsState,
) -> None:
    old = _file(_state, now=1000.0)
    _file(_state, supersedes=[old["id"]], now=1001.0)
    assert cards.get_card(_state, old["id"], now=1000.0 + 72 * 3600) is not None


async def test_restore_is_the_owners_and_lasts_ten_minutes(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    old, late = _file(_state, text="Older?"), _file(_state)
    new = (await _ask(client, supersedes=[old["id"], late["id"]])).json()["card_id"]
    listed = (await client.get("/v1/ae/cards/waiting")).json()
    assert {r["id"] for r in listed["replaced"]} == {old["id"], late["id"]}
    assert listed["total"] == 1 and set(listed["items"][0]["replaces"]) == {old["id"], late["id"]}
    path = f"/v1/ae/cards/{old['id']}/restore"
    assert (await client.post(path, json={})).status_code == 403  # not a browser
    done = await client.post(path, json={}, headers=BROWSER)
    assert done.status_code == 200, done.text
    assert done.json()["message"].endswith(f"[card {old['id']}]")
    assert (await client.post(path, json={}, headers=BROWSER)).json() == done.json()
    assert {c["id"] for c in cards.open_cards(_state)} == {old["id"], new}
    # The restore line is not an answer.
    assert await router_module.settle_from_message("conv_a", _item(done.json()["message"])) == []
    with _state.locked() as data:
        data["cards"][late["id"]]["replaced_at"] -= cards.REPLACED_UNDO_S
    gone = await client.post(f"/v1/ae/cards/{late['id']}/restore", json={}, headers=BROWSER)
    assert gone.status_code == 409


async def test_an_answer_already_in_the_chat_beats_the_replacement(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = _file(_state, kind="task")
    _stored(monkeypatch, {"conv_a": [_item(f"Done [card {old['id']}]", at=time.time() + 1)]})
    filed = (await _ask(client, supersedes=[old["id"]])).json()
    assert filed["superseded"] == []
    assert filed["not_superseded"] == [{"card_id": old["id"], "why": "settled"}]
    assert cards.get_card(_state, old["id"])["answer"] == "Done"


async def test_the_filing_reply_lists_the_chats_other_open_cards(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    old = _file(_state, text="x" * 200)
    filed = (await _ask(client)).json()
    assert filed["open_here"] == [{"card_id": old["id"], "kind": "decide", "text": "x" * 80}]


async def test_supersede_is_refused_in_a_parked_chat(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    old = _file(_state)
    world.convs["conv_a"].archived = True
    assert (await _ask(client, supersedes=[old["id"]])).status_code == 409


def test_ask_later_offers_supersedes_and_tells_agents_to_use_it() -> None:
    tool = {t.name: t for t in mcp_module.TOOLS}["ask_later"]
    assert tool.inputSchema["properties"]["supersedes"]["maxItems"] == cards.MAX_SUPERSEDES
    assert "supersedes" in tool.description
