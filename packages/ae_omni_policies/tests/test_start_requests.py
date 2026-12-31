"""Start cards from other chats (session limit step 7, 2026-12-18).

A chat's ``create_session`` at a full count waits on a card in that chat instead of answering
``slots_full``; the card's press starts the chat once and tells the asking chat in a server note.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import Request
from omnigent.runtime import get_conversation_store
from test_router import (  # noqa: F401
    ALONE,
    START,
    _App,
    _master_lead,
    _session,
    _SlotCapStore,
    home,
)
from tests.server.helpers import create_test_session

from ae_omni_policies import (
    cards,
    chat_pairs,
    labels,
    merge_watch,
    preset_runs,
    slot_limit,
    start_card,
    start_requests,
)
from ae_omni_policies import router as router_module

APP = {"sec-fetch-site": "same-origin"}


class _Loop(_App):
    """The loopback, plus the park: ``PATCH /v1/sessions/{id}`` goes to the real route. With
    ``real`` set, a create makes a real chat with the create's labels, so a retry finds it
    through its session key, and a brief post answers ``post_status``."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        super().__init__()
        self.client = client
        self.real = False
        self.briefs: list[str] = []

    async def __call__(
        self, request: Request, method: str, path: str, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        if method == "PATCH" and path.startswith("/v1/sessions/"):
            self.calls.append((method, path, body))
            return await self.client.patch(path, json=body)
        if self.real and (method, path) == ("POST", "/v1/sessions"):
            self.calls.append((method, path, body))
            made = await create_test_session(
                self.client,
                title=(body or {}).get("title", "New"),
                labels=(body or {}).get("labels"),
            )
            return httpx.Response(self.create_status, json={"id": made["id"]})
        if self.real and method == "POST" and path.endswith("/events"):
            self.calls.append((method, path, body))
            self.briefs.append(path)
            return httpx.Response(self.post_status, json=self.post_body)
        return await super().__call__(request, method, path, body)


@pytest.fixture
def world(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    home: list[str],  # noqa: F811
) -> Iterator[dict[str, Any]]:
    path = tmp_path / "ae-cards.json"
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(path))
    monkeypatch.delenv(start_requests.ENABLED_ENV, raising=False)
    monkeypatch.delenv(start_card.ENABLED_ENV, raising=False)
    cards.reset_shared()
    start_card.reset()
    loop = _Loop(client)
    monkeypatch.setattr(router_module, "_loopback", loop)
    notes: list[tuple[str, str]] = []
    outcomes: list[str] = []

    async def post_live(_app: Any, _identity: Any, sid: str, text: str, **_: Any) -> str:
        notes.append((sid, text))
        return outcomes.pop(0) if outcomes else "posted"

    monkeypatch.setattr(merge_watch, "post_live", post_live)
    tasks: list[asyncio.Task[Any]] = []
    monkeypatch.setattr(
        router_module,
        "_note_start_card",
        lambda app, rid: tasks.append(
            asyncio.create_task(router_module._send_start_note(app, rid))
        ),
    )
    router_module._start_notes_pass["at"] = 0.0
    slot_limit.remember_store(_SlotCapStore(1))
    try:
        yield {"path": path, "loop": loop, "notes": notes, "outcomes": outcomes, "tasks": tasks}
    finally:
        slot_limit.remember_store(None)
        cards.reset_shared()
        start_card.reset()


async def _drain(world: dict[str, Any]) -> None:
    """Let every note the presses started finish."""
    while world["tasks"]:
        await world["tasks"].pop(0)


def _on_disk(path: Path) -> list[dict[str, Any]]:
    return list(json.loads(path.read_text()).get("start_requests", {}).values())


def _status(session_id: str) -> str | None:
    return labels.status_of(get_conversation_store().get_conversation(session_id).labels)


def _creates(loop: _App) -> int:
    return sum(1 for call in loop.calls if call[:2] == ("POST", "/v1/sessions"))


async def _full_and_asked(client: httpx.AsyncClient, world: dict[str, Any]) -> tuple[str, str]:
    """One chat at work (the limit is 1) and a lead that asks for a chat of its own."""
    busy = await _session(client, "Busy", {labels.STATUS: "working"})
    asker = await _session(client, "Asker", {labels.STATUS: "review"})
    answer = await client.post(
        "/v1/ae/sessions", json=ALONE | {"standalone": True, "caller": asker}
    )
    assert answer.status_code == 202, answer.text
    return busy, answer.json()["card_id"]


async def _press(client: httpx.AsyncClient, card: str, **body: Any) -> httpx.Response:
    return await client.post(f"/v1/ae/start-requests/{card}/press", json=body, headers=APP)


async def test_a_start_at_a_full_count_waits_on_a_card_and_a_retry_files_no_second(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    busy, card = await _full_and_asked(client, world)
    (saved,) = _on_disk(world["path"])
    assert saved["id"] == card and saved["state"] == "waiting"
    assert saved["title"] == ALONE["title"] and saved["body"]["brief"] == ALONE["brief"]
    assert _creates(world["loop"]) == 0
    asker = saved["session_id"]
    again = await client.post(
        "/v1/ae/sessions", json=ALONE | {"standalone": True, "caller": asker}
    )
    assert again.status_code == 202 and again.json()["card_id"] == card
    assert len(_on_disk(world["path"])) == 1
    listed = (await client.get("/v1/ae/cards/waiting")).json()
    (item,) = [i for i in listed["items"] if i["kind"] == "start"]
    assert item["id"] == f"start:{card}" and item["session_id"] == asker
    assert item["start_title"] == ALONE["title"]
    assert listed["counts_by_session"][asker] == 1
    facts = (await client.get(f"/v1/ae/start-requests/{card}", headers=APP)).json()
    assert facts["waiting"] is True and facts["title"] == ALONE["title"]
    assert [c["id"] for c in facts["chats"]] == [busy] and facts["used"] == 1


async def test_a_start_without_a_caller_or_switched_off_keeps_slots_full(
    client: httpx.AsyncClient, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    await _session(client, "Busy", {labels.STATUS: "working"})
    asker = await _session(client, "Asker", {labels.STATUS: "review"})
    plain = await client.post("/v1/ae/sessions", json=ALONE)
    assert plain.status_code == 409 and plain.json()["error"]["code"] == "slots_full"
    monkeypatch.setenv(start_requests.ENABLED_ENV, "0")
    off = await client.post("/v1/ae/sessions", json=ALONE | {"caller": asker})
    assert off.status_code == 409 and off.json()["error"]["code"] == "slots_full"
    monkeypatch.delenv(start_requests.ENABLED_ENV)
    monkeypatch.setenv(start_card.ENABLED_ENV, "0")
    swap_off = await client.post("/v1/ae/sessions", json=ALONE | {"caller": asker})
    assert swap_off.status_code == 409
    assert not world["path"].exists() or _on_disk(world["path"]) == []


async def test_a_saved_start_card_with_separate_starts_a_chat_without_an_opener_label(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    world["loop"].real = True
    busy = await _session(client, "Busy", {labels.STATUS: "working"})
    asker = await _session(client, "Asker", {labels.STATUS: "review"})
    asked = ALONE | {"standalone": True, "caller": asker, "orchestrator": asker, "separate": True}
    answer = await client.post("/v1/ae/sessions", json=asked)
    assert answer.status_code == 202, answer.text
    (saved,) = _on_disk(world["path"])
    assert saved["body"]["separate"] is True and busy
    pressed = await _press(client, answer.json()["card_id"], answer="start")
    assert pressed.status_code == 200, pressed.text
    (created,) = [b for m, p, b in world["loop"].calls if (m, p) == ("POST", "/v1/sessions")]
    assert created is not None and created["labels"][labels.ORCH] == "1"
    assert labels.OPENED_BY not in created["labels"]
    await _drain(world)


async def test_a_saved_start_card_keeps_the_child_pick(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    world["loop"].real = True
    await _session(client, "Busy", {labels.STATUS: "working"})
    asker = await _session(client, "Asker", {labels.STATUS: "review"})
    asked = ALONE | {
        "standalone": True,
        "caller": asker,
        "orchestrator": asker,
        "place": "child",
    }
    answer = await client.post("/v1/ae/sessions", json=asked)
    assert answer.status_code == 202, answer.text
    pressed = await _press(client, answer.json()["card_id"], answer="start")
    assert pressed.status_code == 200, pressed.text
    (created,) = [b for m, p, b in world["loop"].calls if (m, p) == ("POST", "/v1/sessions")]
    assert created is not None and created["labels"][labels.OPENED_BY] == asker
    data, _ = chat_pairs.shared_state().snapshot()
    assert [row["opener"] for row in data["pairs"].values()] == [asker]
    await _drain(world)


async def test_a_helper_of_a_lead_still_rides_and_never_waits(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    lead = await _session(client, "Lead", {labels.STATUS: "working"})
    helper = await client.post(
        "/v1/ae/sessions",
        json=START | {"orchestrator": lead, "caller": lead, "role": "builder"},
    )
    assert helper.status_code == 200, helper.text
    assert not world["path"].exists() or _on_disk(world["path"]) == []


async def test_a_master_chat_start_waits_on_its_card(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    master = await _master_lead(client)
    await _session(client, "Lead", {labels.STATUS: "working"})
    answer = await client.post(
        "/v1/ae/sessions", json=START | {"orchestrator": master, "caller": master}
    )
    assert answer.status_code == 202, answer.text
    assert answer.json()["waiting_on_card"] is True


async def test_start_it_starts_once_under_two_presses_and_tells_the_asking_chat(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    _, card = await _full_and_asked(client, world)
    first, second = await asyncio.gather(
        _press(client, card, answer="start"), _press(client, card, answer="start")
    )
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    done = first if first.status_code == 200 else second
    other = second if done is first else first
    assert other.json()["error"]["same"] is True
    assert done.json()["session_id"] == "conv_resumed"
    assert _creates(world["loop"]) == 1
    (saved,) = _on_disk(world["path"])
    assert saved["state"] == "started" and saved["started_id"] == "conv_resumed"
    await _drain(world)
    ((sid, text),) = world["notes"]
    assert sid == saved["session_id"]
    assert text.startswith("Server note:") and "conv_resumed" in text and "/c/conv_resumed" in text
    listed = (await client.get("/v1/ae/cards/waiting")).json()
    assert not [i for i in listed["items"] if i["kind"] == "start"]
    # A restart forgets this process's presses; the record on disk still answers the repeat.
    start_card.reset()
    repeat = await _press(client, card, answer="start")
    assert repeat.status_code == 409 and repeat.json()["error"]["same"] is True
    declined = await _press(client, card, answer="not_now")
    assert declined.status_code == 409 and "same" not in declined.json()["error"]
    assert _creates(world["loop"]) == 1


async def test_not_now_drops_the_start_and_says_so(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    _, card = await _full_and_asked(client, world)
    answer = await _press(client, card, answer="not_now")
    assert answer.status_code == 200, answer.text
    assert _creates(world["loop"]) == 0
    (saved,) = _on_disk(world["path"])
    assert saved["state"] == "declined"
    await _drain(world)
    ((_, text),) = world["notes"]
    assert "Not now" in text and "was not started" in text
    late = await _press(client, card, answer="start")
    assert late.status_code == 409 and "same" not in late.json()["error"]


async def test_park_it_parks_the_chat_then_starts(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    busy, card = await _full_and_asked(client, world)
    asker = _on_disk(world["path"])[0]["session_id"]
    own = await _press(client, card, answer="park", park_id=asker)
    assert own.status_code == 422
    answer = await _press(client, card, answer="park", park_id=busy)
    assert answer.status_code == 200, answer.text
    assert answer.json()["parked"] == busy and _status(busy) == "parked"
    assert _creates(world["loop"]) == 1
    (saved,) = _on_disk(world["path"])
    assert saved["park_id"] == busy and saved["answered"] == f"park:{busy}"


async def test_a_failed_start_leaves_the_card_to_press_again(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    _, card = await _full_and_asked(client, world)
    world["loop"].create_status = 500
    failed = await _press(client, card, answer="start")
    assert failed.status_code == 502 and failed.json()["error"]["message"].startswith(
        "Not started:"
    )
    assert _on_disk(world["path"])[0]["state"] == "waiting" and world["notes"] == []
    world["loop"].create_status = 201
    again = await _press(client, card, answer="start")
    assert again.status_code == 200, again.text


def test_the_switch_reads_zero_as_off_and_needs_the_swap_card() -> None:
    assert start_requests.enabled({})
    assert not start_requests.enabled({start_requests.ENABLED_ENV: "0"})
    assert not start_requests.enabled({start_card.ENABLED_ENV: "0"})


def test_a_record_the_disk_refused_is_not_kept() -> None:
    state = cards.CardsState(None)
    with pytest.raises(start_requests.NotSaved):
        start_requests.file(state, "conv_a", None, "T", "k", {})
    assert start_requests.waiting(state) == []


@pytest.mark.parametrize(("first", "last"), [("child", "standalone"), ("standalone", "child")])
def test_a_retry_with_another_pick_changes_the_waiting_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, first: str, last: str
) -> None:
    state = cards.CardsState(tmp_path / "cards.json")
    one = start_requests.file(state, "conv_a", None, "T", "k", {"place": first})
    two = start_requests.file(state, "conv_a", None, "T", "k", {"place": last})
    assert two["id"] == one["id"] and two["body"] == {"place": last}
    (saved,) = _on_disk(tmp_path / "cards.json")
    assert saved["body"] == {"place": last}

    def refuse(*_: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(preset_runs.os, "replace", refuse)
    with pytest.raises(start_requests.NotSaved):
        start_requests.file(state, "conv_a", None, "T", "k", {"place": first})
    assert start_requests.waiting(state)[0]["body"] == {"place": last}


# ------------------------------------------------------------------ PR 964 fix round 1


def _edit(card: str, **fields: Any) -> None:
    state = cards.shared_state()
    with state.locked() as data:
        data["start_requests"][card].update(fields)
        state.checkpoint(data)


async def test_only_the_asker_may_see_or_press_its_card(
    client: httpx.AsyncClient, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """F1: a second user with edit access to the asking chat gets the 404 of a missing card."""
    _, card = await _full_and_asked(client, world)
    _edit(card, user="alice")

    async def may(_user: Any, _sid: str) -> bool:
        return True

    monkeypatch.setattr(router_module, "_may_write_session", may)
    monkeypatch.setattr(router_module, "_may_type_in", may)
    facts = await client.get(f"/v1/ae/start-requests/{card}", headers=APP)
    assert facts.status_code == 404
    pressed = await _press(client, card, answer="start")
    assert pressed.status_code == 404
    assert _creates(world["loop"]) == 0 and _on_disk(world["path"])[0]["state"] == "waiting"
    listed = (await client.get("/v1/ae/cards/waiting")).json()
    assert not [i for i in listed["items"] if i["kind"] == "start"]
    _edit(card, user=None)
    assert (await _press(client, card, answer="start")).status_code == 200


async def test_a_child_or_a_helper_chat_keeps_slots_full(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    """F2: only a top-level lead or the master chat files a card."""
    lead = await _session(client, "Busy", {labels.STATUS: "working"})
    child = await _session(
        client, "Child", {labels.STATUS: "review", labels.ORCH: lead, labels.ROLE: "builder"}
    )
    helper = await _session(client, "Helper", {labels.STATUS: "review", labels.ROLE: "reviewer"})
    for caller in (child, helper):
        answer = await client.post(
            "/v1/ae/sessions", json=ALONE | {"standalone": True, "caller": caller}
        )
        assert answer.status_code == 409 and answer.json()["error"]["code"] == "slots_full"
    assert not world["path"].exists() or _on_disk(world["path"]) == []


async def test_a_retry_posts_a_brief_the_first_press_did_not_get_in_once(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    """F3: the chat was made but its brief failed; the next press finds it and posts it."""
    _, card = await _full_and_asked(client, world)
    world["loop"].real = True
    world["loop"].post_status = 500
    failed = await _press(client, card, answer="start")
    assert failed.status_code == 502 and "Press Start it again" in failed.text
    (saved,) = _on_disk(world["path"])
    made = saved["started_id"]
    assert saved["state"] == "waiting" and made and saved["brief_posted"] is False
    world["loop"].post_status = 202
    again = await _press(client, card, answer="start")
    assert again.status_code == 200, again.text
    assert again.json()["session_id"] == made
    assert _creates(world["loop"]) == 1
    assert world["loop"].briefs == [f"/v1/sessions/{made}/events"] * 2
    (saved,) = _on_disk(world["path"])
    assert saved["state"] == "started" and saved["brief_posted"] is True


async def test_not_now_the_disk_refused_keeps_the_card_and_says_nothing(
    client: httpx.AsyncClient, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """F4: a refused decline is a 503; the card stays and no note goes out."""
    _, card = await _full_and_asked(client, world)
    refused_on = {"on": True}
    real = start_requests._saved
    monkeypatch.setattr(
        start_requests,
        "_saved",
        lambda state, data: False if refused_on["on"] else real(state, data),
    )
    refused = await _press(client, card, answer="not_now")
    assert refused.status_code == 503
    assert start_requests.get(cards.shared_state(), card)["state"] == "waiting"
    await _drain(world)
    assert world["notes"] == []
    refused_on["on"] = False
    assert (await _press(client, card, answer="not_now")).status_code == 200


async def test_a_start_the_disk_refused_is_told_once(
    client: httpx.AsyncClient, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """F4: the chat exists, so the press stands; its note is posted once for the record."""
    _, card = await _full_and_asked(client, world)
    refused = {"on": True}
    real = start_requests._saved
    monkeypatch.setattr(
        start_requests,
        "_saved",
        lambda state, data: False if refused["on"] else real(state, data),
    )
    pressed = await _press(client, card, answer="start")
    assert pressed.status_code == 200, pressed.text
    await _drain(world)
    start_card.reset()
    repeat = await _press(client, card, answer="start")
    assert repeat.status_code == 409 and repeat.json()["error"]["same"] is True
    router_module._start_notes_pass["at"] = 0.0
    await client.get("/v1/ae/cards/waiting")
    await _drain(world)
    assert len(world["notes"]) == 1 and _creates(world["loop"]) == 1


async def test_a_note_that_did_not_post_is_tried_again_once(
    client: httpx.AsyncClient, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """F5: the note waits on the record until it posted, and a later pass posts it once."""
    _, card = await _full_and_asked(client, world)
    world["outcomes"].append("retry")
    assert (await _press(client, card, answer="start")).status_code == 200
    await _drain(world)
    assert len(world["notes"]) == 1 and _on_disk(world["path"])[0]["note_pending"] is True
    # Inside the try window nothing is tried again.
    await router_module.retry_start_notes(None, force=True)
    await _drain(world)
    assert len(world["notes"]) == 1
    monkeypatch.setattr(start_requests, "NOTE_RETRY_S", 0.0)
    router_module._start_notes_pass["at"] = 0.0
    await client.get("/v1/ae/cards/waiting")
    await _drain(world)
    assert len(world["notes"]) == 2 and world["notes"][0] == world["notes"][1]
    (saved,) = _on_disk(world["path"])
    assert saved["note_pending"] is False and saved["note_posted"] is True
    await router_module.retry_start_notes(None, force=True)
    await _drain(world)
    assert len(world["notes"]) == 2


async def test_a_card_whose_chat_is_gone_or_a_week_old_is_dropped_and_filed_afresh(
    client: httpx.AsyncClient, world: dict[str, Any]
) -> None:
    """F6: declined without a note, so the next create files a new card."""
    _, card = await _full_and_asked(client, world)
    asker = _on_disk(world["path"])[0]["session_id"]
    get_conversation_store().update_conversation(asker, archived=True)
    listed = (await client.get("/v1/ae/cards/waiting")).json()
    assert not [i for i in listed["items"] if i["kind"] == "start"]
    assert start_requests.get(cards.shared_state(), card)["state"] == "declined"
    await _drain(world)
    assert world["notes"] == []
    get_conversation_store().update_conversation(asker, archived=False)
    fresh = await client.post(
        "/v1/ae/sessions", json=ALONE | {"standalone": True, "caller": asker}
    )
    assert fresh.status_code == 202 and fresh.json()["card_id"] != card
    week = fresh.json()["card_id"]
    _edit(week, asked_at=start_requests.time.time() - start_requests.EXPIRE_S - 1)
    newer = await client.post(
        "/v1/ae/sessions", json=ALONE | {"standalone": True, "caller": asker}
    )
    assert newer.status_code == 202 and newer.json()["card_id"] not in (card, week)
    assert start_requests.get(cards.shared_state(), week)["state"] == "declined"


async def test_a_settle_that_raises_leaves_the_card_to_finish_on_the_next_press(
    client: httpx.AsyncClient, world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """F8: the chat was made but settling failed; the press is taken back, the next one
    settles it without a second chat."""
    _, card = await _full_and_asked(client, world)
    world["loop"].real = True
    real = start_requests.settle
    calls = {"n": 0}

    def settle(*args: Any, **kw: Any) -> bool:
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk")
        return real(*args, **kw)

    monkeypatch.setattr(start_requests, "settle", settle)
    first = await _press(client, card, answer="start")
    assert first.status_code == 503 and "Press Start it again" in first.text
    assert start_card.pressed_as(start_requests.PRESS_PREFIX + card) is None
    assert _on_disk(world["path"])[0]["state"] == "waiting"
    second = await _press(client, card, answer="start")
    assert second.status_code == 200, second.text
    assert _creates(world["loop"]) == 1 and len(world["loop"].briefs) == 1
    await _drain(world)
    assert len(world["notes"]) == 1


def test_a_new_pick_replaces_an_older_tools_separate(tmp_path) -> None:
    """A stored ``separate`` beside ``place: child`` is refused, so the card could never start."""
    state = cards.CardsState(tmp_path / "cards.json")
    start_requests.file(state, "conv_a", None, "T", "k", {"standalone": True, "separate": True})
    again = start_requests.file(
        state, "conv_a", None, "T", "k", {"standalone": True, "place": "child"}
    )
    assert again["body"] == {"standalone": True, "place": "child"}
