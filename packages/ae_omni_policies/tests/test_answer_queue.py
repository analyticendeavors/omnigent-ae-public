"""Round 4 S1.2: owner acts recorded at once, posted as one message when the chat is idle."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from omnigent.runtime import pending_elicitations
from test_cards import BROWSER, _file, _popup, _put, _steps, _World

from ae_omni_policies import answer_queue, cards, progress
from ae_omni_policies import router as router_module


@pytest.fixture(autouse=True)
def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> cards.CardsState:
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(tmp_path / "cards.json"))
    monkeypatch.setenv(progress.STATE_FILE_ENV, str(tmp_path / "progress.json"))
    monkeypatch.setattr(router_module, "_text_cache", {})
    monkeypatch.setattr(router_module, "_stuck_cache", {})
    cards.reset_shared()
    progress.reset_shared()
    pending_elicitations.reset_for_tests()
    yield cards.shared_state()
    cards.reset_shared()
    progress.reset_shared()
    pending_elicitations.reset_for_tests()


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    router_module._progress_facts.reset()
    router_module._progress_sizes.reset()
    made = _World(monkeypatch)
    for sid in ("conv_a", "conv_b"):
        made.add(sid)
    return made


async def _list(client: httpx.AsyncClient) -> dict[str, Any]:
    got = await client.get("/v1/ae/cards/waiting")
    assert got.status_code == 200
    return got.json()


async def _queue(client: httpx.AsyncClient, card: dict[str, Any], answer: str = "Yes") -> Any:
    return await client.post(
        f"/v1/ae/cards/{card['id']}/answer",
        json={"answer": answer, "deliver": "queue"},
        headers=BROWSER,
    )


class _Driver:
    """The queue driver with a fake chat read, post and clock."""

    def __init__(self, state: cards.CardsState) -> None:
        self.state = state
        self.reads: dict[str, str | None] = {}
        self.posts: list[tuple[str, str]] = []
        self.reply: tuple[int, str] = (200, "{}")
        self.now = time.time()
        self.is_stopped = False
        self.queue = answer_queue.AnswerQueue(
            lambda: state,
            idle=lambda sid: self.reads.get(sid, "idle"),
            post=self._post,
            still_open=router_module.queue_still_open,
            apply=router_module.queue_apply,
            stopped=self._stopped,
            clock=lambda: self.now,
        )

    async def _post(self, sid: str, text: str) -> tuple[int, str]:
        self.posts.append((sid, text))
        return self.reply

    async def _stopped(self, sid: str) -> bool:
        return self.is_stopped

    async def settle_ticks(self, step_s: float = 2.0, ticks: int = 3) -> None:
        for _ in range(ticks):
            self.now += step_s
            await self.queue.tick()


def _stamp_old(state: cards.CardsState, seconds: float) -> None:
    with state.locked() as data:
        for rows in data["queue"].values():
            for entry in rows:
                entry["queued_at"] -= seconds


# ── recorded at once ─────────────────────────────────────────────────────────────────────────


async def test_a_queued_answer_leaves_the_counted_list_at_once_and_posts_nothing(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a", text="Ship it?")
    before = await _list(client)
    assert before["total"] == 1 and before["items"][0]["state"] == "open"
    got = await _queue(client, card)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["queued"] is True and body["queue_id"]
    assert f"[card {card['id']}]" in body["message"] and body["message"].startswith("Answer")
    again = await _list(client)  # another tab, a second request
    assert again["items"] == [] and again["total"] == 0
    assert again["counts_by_session"] == {} and again["counts_by_family"] == {}
    assert again["counts"]["decide"] == 0
    [held] = again["queued"]
    assert held["state"] == "queued" and held["id"] == card["id"]
    assert held["queue_id"] == body["queue_id"] and held["session_id"] == "conv_a"
    assert world.posts == []  # nothing went into the chat yet
    assert cards.get_card(_state, card["id"])["answered_at"] is None


async def test_the_queued_list_changes_the_etag(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    first = await client.get("/v1/ae/cards/waiting")
    await _queue(client, card)
    second = await client.get(
        "/v1/ae/cards/waiting", headers={"If-None-Match": first.headers["etag"]}
    )
    assert second.status_code == 200 and second.headers["etag"] != first.headers["etag"]


async def test_undo_reopens_the_item_and_a_second_undo_is_refused(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    queued = (await _queue(client, card)).json()
    path = f"/v1/ae/queue/{queued['queue_id']}/undo"
    assert (await client.post(path, json={}, headers=BROWSER)).status_code == 200
    data = await _list(client)
    assert [i["id"] for i in data["items"]] == [card["id"]] and data["queued"] == []
    assert data["total"] == 1
    assert (await client.post(path, json={}, headers=BROWSER)).status_code == 404


async def test_undo_is_refused_once_the_message_is_being_sent(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    queued = (await _queue(client, card)).json()
    answer_queue.claim(_state, "conv_a", [queued["queue_id"]], 5.0)
    got = await client.post(f"/v1/ae/queue/{queued['queue_id']}/undo", json={}, headers=BROWSER)
    assert got.status_code == 409


async def test_only_the_owners_browser_can_queue_or_undo(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    body = {"answer": "Yes", "deliver": "queue"}
    path = f"/v1/ae/cards/{card['id']}/answer"
    assert (await client.post(path, json=body)).status_code in (401, 403)  # no browser marker
    world.owned = set()  # no write permission on the chat
    assert (await client.post(path, json=body, headers=BROWSER)).status_code == 404
    world.owned = None
    queued = (await _queue(client, card)).json()
    undo = f"/v1/ae/queue/{queued['queue_id']}/undo"
    assert (await client.post(undo, json={})).status_code in (401, 403)
    world.owned = set()
    assert (await client.post(undo, json={}, headers=BROWSER)).status_code == 404
    assert answer_queue.find(_state, queued["queue_id"]) is not None


async def test_queueing_twice_is_one_entry_and_a_different_answer_is_a_conflict(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    one = (await _queue(client, card, "Yes")).json()
    two = (await _queue(client, card, "Yes")).json()
    assert one["queue_id"] == two["queue_id"]
    assert (await _queue(client, card, "No")).status_code == 409
    assert len(answer_queue.snapshot(_state)["conv_a"]) == 1


async def test_a_queued_dismiss_and_a_queued_step_done_list_apart_and_undo(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    _put(_steps(), "conv_b")
    _popup("conv_b")  # a cardless step is the user's only while the chat has a pop-up open
    dis = await client.post(
        f"/v1/ae/cards/{card['id']}/dismiss",
        json={"reason": "not_needed", "deliver": "queue"},
        headers=BROWSER,
    )
    step = await client.post(
        "/v1/ae/steps/dismiss",
        json={
            "session_id": "conv_b",
            "step_id": "c1",
            "reason": "already_done",
            "as": "done",
            "deliver": "queue",
        },
        headers=BROWSER,
    )
    assert dis.status_code == 200 and step.status_code == 200, (dis.text, step.text)
    data = await _list(client)
    assert [i["kind"] for i in data["items"]] == ["prompt"] and data["total"] == 1
    assert sorted(i["queued_act"] for i in data["queued"]) == ["dismiss", "step"]
    stored, _ = progress.find_step(progress.shared_state(), "conv_b", "c1")
    assert stored["state"] != "done"  # recorded as queued only; the chat has not heard it yet
    await client.post(f"/v1/ae/queue/{step.json()['queue_id']}/undo", json={}, headers=BROWSER)
    data = await _list(client)
    assert sorted(i["kind"] for i in data["items"]) == ["prompt", "task"]
    assert len(data["queued"]) == 1


# ── posted as one message when the chat is idle ──────────────────────────────────────────────


async def test_three_acts_post_as_one_message_each_line_with_its_own_marker(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    one = _file(_state, "conv_a", text="First?")
    two = _file(_state, "conv_a", text="Second?")
    _put(_steps())
    await _queue(client, one, "Alpha")
    await client.post(
        f"/v1/ae/cards/{two['id']}/dismiss",
        json={"reason": "wrong_ask", "deliver": "queue"},
        headers=BROWSER,
    )
    await client.post(
        "/v1/ae/steps/dismiss",
        json={
            "session_id": "conv_a",
            "step_id": "c1",
            "reason": "already_done",
            "as": "done",
            "deliver": "queue",
        },
        headers=BROWSER,
    )
    driver = _Driver(_state)
    driver.reads["conv_a"] = "busy"
    await driver.settle_ticks()
    assert driver.posts == []  # the chat is busy: nothing goes out
    assert len(answer_queue.snapshot(_state)["conv_a"]) == 3
    driver.reads["conv_a"] = "idle"
    await driver.settle_ticks()
    [(sid, text)] = driver.posts  # one message
    lines = text.split("\n")
    assert sid == "conv_a" and len(lines) == 3
    assert f"[card {one['id']}]" in lines[0] and "Alpha" in lines[0]
    assert f"[card {two['id']}]" in lines[1] and "[card " + one["id"] not in lines[1]
    assert "[step c1]" in lines[2]
    assert answer_queue.snapshot(_state) == {}
    assert cards.get_card(_state, one["id"])["answer"] == "Alpha"
    assert cards.get_card(_state, two["id"])["closed_by"] == "user"
    stored, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
    assert stored["state"] == "done"
    _put(_steps())  # the agent still holds the step as open: it stays done
    stored, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
    assert stored["state"] == "done"
    data = await _list(client)
    assert data["items"] == [] and data["queued"] == []


async def test_acts_a_moment_apart_fold_into_one_message(
    world: _World, _state: cards.CardsState
) -> None:
    one = _file(_state, "conv_a", text="One?")
    two = _file(_state, "conv_a", text="Two?")
    driver = _Driver(_state)
    answer_queue.enqueue(
        _state, session_id="conv_a", item_id=one["id"], kind="answer",
        line="x [card a]", extra={"answer": "x"}, now=driver.now,
    )  # fmt: skip
    await driver.queue.tick()  # first idle sighting
    answer_queue.enqueue(
        _state, session_id="conv_a", item_id=two["id"], kind="answer",
        line="y [card b]", extra={"answer": "y"}, now=driver.now + 1,
    )  # fmt: skip
    driver.now += 2.5
    await driver.queue.tick()
    assert driver.posts == []  # the oldest is not BATCH_S old yet
    await driver.settle_ticks()
    assert len(driver.posts) == 1 and driver.posts[0][1].count("\n") == 1


@pytest.mark.parametrize(
    ("kind", "settled", "sent"),
    [
        ("answer", {"closed_by": "agent"}, True),  # the chat never saw the answer: it goes out
        ("dismiss", {"closed_by": "agent"}, False),
        ("answer", {"answer": "typed"}, False),  # answered by a typed line
        ("answer", {"closed_by": "user"}, False),
    ],
)
async def test_an_item_settled_meanwhile_leaves_the_message_unless_it_is_an_unseen_answer(
    world: _World, _state: cards.CardsState, kind: str, settled: dict[str, str], sent: bool
) -> None:
    one = _file(_state, "conv_a", text="One?")
    two = _file(_state, "conv_a", text="Two?")
    driver = _Driver(_state)
    for card, word in ((one, "x"), (two, "y")):
        answer_queue.enqueue(
            _state, session_id="conv_a", item_id=card["id"], kind=kind,
            line=f"{word} [card {card['id']}]", extra={"answer": word, "reason": "not_needed"},
            now=driver.now,
        )  # fmt: skip
    cards.settle(_state, one["id"], **settled)
    await driver.settle_ticks()
    [(_, text)] = driver.posts
    assert (f"[card {one['id']}]" in text) is sent and f"[card {two['id']}]" in text
    assert answer_queue.snapshot(_state) == {}


async def test_a_failed_post_returns_every_item_to_open_with_a_note(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    one = _file(_state, "conv_a", text="One?")
    await _queue(client, one)
    driver = _Driver(_state)
    driver.reply = (500, "boom")
    await driver.settle_ticks()
    assert len(driver.posts) == 1 and answer_queue.snapshot(_state) == {}
    assert cards.get_card(_state, one["id"])["answered_at"] is None
    data = await _list(client)
    [item] = data["items"]
    assert item["id"] == one["id"] and "Could not send" in item["queue_error"]
    assert data["queued"] == [] and data["total"] == 1
    driver.reply = (200, json.dumps({"queued": False, "denied": True, "reason": "slots full"}))
    await _queue(client, one)  # asked again: the old note goes
    assert "queue_error" not in (await _list(client))["queued"][0]
    await driver.settle_ticks()
    data = await _list(client)
    assert "slots full" in data["items"][0]["queue_error"]
    assert cards.get_card(_state, one["id"])["answered_at"] is None


async def test_a_stopped_chat_gets_its_queued_acts_back_after_thirty_minutes(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    await _queue(client, card)
    driver = _Driver(_state)
    driver.reads["conv_a"] = "skip"
    driver.is_stopped = True
    await driver.settle_ticks()
    assert len(answer_queue.snapshot(_state)["conv_a"]) == 1  # still young
    _stamp_old(_state, answer_queue.STOPPED_RETURN_S)
    await driver.settle_ticks()
    assert answer_queue.snapshot(_state) == {} and driver.posts == []
    data = await _list(client)
    assert [i["id"] for i in data["items"]] == [card["id"]]
    assert "stopped" in data["items"][0]["queue_error"]


async def test_a_busy_chat_that_is_not_stopped_keeps_its_acts_past_thirty_minutes(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    await _queue(client, card)
    driver = _Driver(_state)
    driver.reads["conv_a"] = "busy"
    _stamp_old(_state, answer_queue.STOPPED_RETURN_S + 60)
    await driver.settle_ticks()
    assert len(answer_queue.snapshot(_state)["conv_a"]) == 1


async def test_queued_acts_survive_a_restart_and_a_dead_sending_mark_is_queued_again(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    queued = (await _queue(client, card)).json()
    died = time.time()
    answer_queue.claim(_state, "conv_a", [queued["queue_id"]], died)  # died mid-post
    cards.reset_shared()  # a new process reads the file
    state = cards.shared_state()
    assert answer_queue.snapshot(state)["conv_a"][0]["id"] == queued["queue_id"]
    driver = _Driver(state)
    driver.now = died + answer_queue.SENDING_STALE_S + 1
    await driver.settle_ticks()
    assert len(driver.posts) == 1 and cards.get_card(state, card["id"])["answer"] == "Yes"


async def test_a_chat_that_cannot_be_posted_to_keeps_its_acts_until_it_is_listed_stopped(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, "conv_a")
    await _queue(client, card)
    driver = _Driver(_state)
    driver.reads["conv_a"] = "skip"
    driver.is_stopped = False
    _stamp_old(_state, answer_queue.STOPPED_RETURN_S)
    await driver.settle_ticks()
    assert driver.posts == [] and len(answer_queue.snapshot(_state)["conv_a"]) == 1
