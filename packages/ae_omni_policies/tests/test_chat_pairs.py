"""A chat and the chat that opened it as its child: asking, the record and the free notes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from test_router import (  # noqa: F401 (home is a fixture)
    ALONE,
    START,
    _App,
    _creates,
    _master_lead,
    _session,
    home,
)

from ae_omni_policies import chat_pairs, git_mode, labels, preset_runs
from ae_omni_policies import router as router_module

LONE = ALONE | {"standalone": True}


@pytest.fixture
def loop(monkeypatch: pytest.MonkeyPatch, home: list[str]) -> _App:  # noqa: F811
    made = _App()
    monkeypatch.setattr(router_module, "_loopback", made)
    return made


async def _opener(client: httpx.AsyncClient) -> str:
    return await _session(client, "Opener", {labels.STATUS: "review"})


def _pairs() -> dict[str, Any]:
    data, _ = chat_pairs.shared_state().snapshot()
    return {child: row["opener"] for child, row in data["pairs"].items()}


async def _pair(client: httpx.AsyncClient, **child_labels: str) -> tuple[str, str]:
    """``(child, opener)``, recorded the way the create records them."""
    opener = await _opener(client)
    child = await _session(client, "Child", {labels.OPENED_BY: opener} | child_labels)
    chat_pairs.record(chat_pairs.shared_state(), child, opener)
    return child, opener


async def _note(client: httpx.AsyncClient, caller: str, target: str) -> dict[str, Any]:
    response = await client.post("/v1/ae/pair-notes", json={"caller": caller, "target": target})
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_standalone_start_with_an_opener_asks_where_it_goes(
    client: httpx.AsyncClient, loop: _App
) -> None:
    opener = await _opener(client)
    asked = LONE | {"orchestrator": opener, "caller": opener}
    response = await client.post("/v1/ae/sessions", json=asked)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "needs_place"
    assert "separate: true" in response.json()["error"]["message"]
    assert _creates(loop) == []


async def test_child_records_the_pair_and_standalone_records_nothing(
    client: httpx.AsyncClient, loop: _App
) -> None:
    opener = await _opener(client)
    mine = LONE | {"orchestrator": opener, "caller": opener}
    child = await client.post("/v1/ae/sessions", json=mine | {"key": "a", "place": "child"})
    assert child.status_code == 200, child.text
    assert child.json()["place"] == "child"
    assert _creates(loop)[-1]["labels"][labels.OPENED_BY] == opener
    assert _pairs() == {child.json()["session_id"]: opener}
    chat_pairs.reset_shared()
    for extra in ({"place": "standalone"}, {"separate": True}):
        alone = await client.post("/v1/ae/sessions", json=mine | {"key": str(extra)} | extra)
        assert alone.status_code == 200, alone.text
        assert alone.json()["place"] == "standalone"
        assert labels.OPENED_BY not in _creates(loop)[-1]["labels"]
        assert _pairs() == {}
    # A direct POST that names another chat as opener gets the label and no record.
    other = await client.post(
        "/v1/ae/sessions",
        json=LONE | {"orchestrator": opener, "caller": "conv_x", "key": "b", "place": "child"},
    )
    assert other.status_code == 200, other.text
    assert _creates(loop)[-1]["labels"][labels.OPENED_BY] == opener
    assert _pairs() == {}


@pytest.mark.parametrize(
    "extra", [{"place": "child"}, {"standalone": True, "place": "child", "separate": True}]
)
async def test_a_place_that_contradicts_the_start_is_refused(
    client: httpx.AsyncClient, loop: _App, extra: dict[str, Any]
) -> None:
    response = await client.post("/v1/ae/sessions", json=ALONE | extra)
    assert response.status_code == 422, response.text
    assert loop.calls == []


async def test_a_helper_the_master_chat_and_a_live_key_are_not_asked(
    client: httpx.AsyncClient, loop: _App
) -> None:
    opener = await _opener(client)
    helper = await client.post("/v1/ae/sessions", json=START | {"orchestrator": opener})
    assert helper.status_code == 200, helper.text
    assert "place" not in helper.json()
    master = await _master_lead(client)
    for extra in ({"orchestrator": master, "key": "m1"}, {"caller": master, "key": "m2"}):
        made = await client.post("/v1/ae/sessions", json=LONE | {"orchestrator": opener} | extra)
        assert made.status_code == 200, made.text
        assert made.json()["place"] == "standalone"
    live = await _session(client, "Live", {labels.ORCH_KEY: "live", labels.STATUS: "working"})
    again = await client.post(
        "/v1/ae/sessions", json=LONE | {"orchestrator": opener, "key": "live"}
    )
    assert again.status_code == 200, again.text
    assert again.json()["existing"] is True and again.json()["session_id"] == live


async def test_a_pair_is_free_both_ways_and_nothing_else_is(client: httpx.AsyncClient) -> None:
    child, opener = await _pair(client)
    assert await _note(client, child, opener) == {"free": True}
    assert await _note(client, opener, child) == {"free": True}
    sibling = await _session(client, "Sibling", {labels.OPENED_BY: opener})
    chat_pairs.record(chat_pairs.shared_state(), sibling, opener)
    forged = await _session(client, "Forged", {labels.OPENED_BY: opener})
    for caller, target in ((child, sibling), (forged, opener), (opener, forged), (child, child)):
        assert await _note(client, caller, target) == {"free": False, "why": "not_pair"}


async def test_a_cleared_or_changed_label_ends_the_pair(client: httpx.AsyncClient) -> None:
    from omnigent.runtime import get_conversation_store

    child, opener = await _pair(client)
    for value in ("", "conv_elsewhere"):
        get_conversation_store().set_labels(child, {labels.OPENED_BY: value})
        assert await _note(client, child, opener) == {"free": False, "why": "not_pair"}


@pytest.mark.parametrize("side", ["child", "opener"])
async def test_a_pair_follows_a_handoff_and_leaves_the_old_chat(
    client: httpx.AsyncClient, side: str
) -> None:
    child, opener = await _pair(client)
    old = child if side == "child" else opener
    new = await _session(
        client, "New lead", {labels.OPENED_BY: opener} if side == "child" else None
    )
    with git_mode.shared_state().locked() as data:
        data["successors"][old] = {"to": new, "at": 1.0}
    other = opener if side == "child" else child
    assert await _note(client, new, other) == {"free": True}
    assert await _note(client, other, new) == {"free": True}
    assert await _note(client, old, other) == {"free": False, "why": "not_pair"}


@pytest.mark.parametrize(
    ("step", "cap"), [(1.0, chat_pairs.HOUR_CAP), (1800.0, chat_pairs.DAY_CAP)]
)
async def test_the_notes_of_a_pair_are_capped_in_both_directions(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, step: float, cap: int
) -> None:
    child, opener = await _pair(client)
    now = [1_000_000.0]
    real = chat_pairs.take

    def spaced(state: Any, caller: str, target: str, latest: Any) -> str:
        now[0] += step
        return real(state, caller, target, latest, now[0])

    monkeypatch.setattr(chat_pairs, "take", spaced)
    sides = (child, opener)
    for n in range(cap):
        assert await _note(client, sides[n % 2], sides[(n + 1) % 2]) == {"free": True}, n
    for caller, target in (sides, sides[::-1]):
        assert await _note(client, caller, target) == {"free": False, "why": "limit"}
    now[0] += chat_pairs.DAY_S
    assert await _note(client, child, opener) == {"free": True}


async def test_an_unreadable_store_or_a_chat_not_yours_is_never_free(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    child, opener = await _pair(client)
    broken = tmp_path / "pairs.json"
    broken.write_text("{not json")
    monkeypatch.setenv(chat_pairs.STATE_FILE_ENV, str(broken))
    assert await _note(client, child, opener) == {"free": False, "why": "unavailable"}
    assert chat_pairs.record(chat_pairs.shared_state(), "c", "o") is False
    assert broken.read_text() == "{not json"

    async def denied(_user: Any, _session_id: str) -> bool:
        return False

    monkeypatch.setattr(router_module, "_may_write_session", denied)
    refused = await client.post("/v1/ae/pair-notes", json={"caller": child, "target": opener})
    assert refused.status_code == 403, refused.text


def test_a_write_the_disk_refused_counts_nothing_and_records_no_pair(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "pairs.json"
    state = chat_pairs.PairsState(path)
    assert chat_pairs.record(state, "c", "o", now=1.0) is True
    before = path.read_text()

    def refuse(*_: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(preset_runs.os, "replace", refuse)
    assert chat_pairs.take(state, "c", "o", str, now=2.0) == "unavailable"
    assert chat_pairs.record(state, "c2", "o", now=3.0) is False
    data, _ = state.snapshot()
    assert set(data["pairs"]) == {"c"} and data["sent"] == {}
    assert path.read_text() == before


def test_the_oldest_pair_is_dropped_past_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_pairs, "PAIRS_CAP", 2)
    state = chat_pairs.shared_state()
    for n in range(3):
        chat_pairs.record(state, f"c{n}", "o", now=float(n))
    assert set(_pairs()) == {"c1", "c2"}


def test_the_note_line_is_one_line_and_comes_off_again() -> None:
    posted = chat_pairs.with_note('A [x] "b"\n' + "y" * 200, "abc", "words\n\nmore")
    first = posted.split("\n")[0]
    assert "[" not in first and first.count('"') == 2 and len(first) < 180
    assert chat_pairs.strip_note(posted) == "words\n\nmore"
    assert chat_pairs.strip_note("words") == "words"
