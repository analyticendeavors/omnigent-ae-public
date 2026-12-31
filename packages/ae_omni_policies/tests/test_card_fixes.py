"""Review round 1 on cards that close and replace themselves, and on conflicts (2026-12-10)."""

# ruff: noqa: F811 (fixtures imported from other test files are named again as arguments)

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from test_card_settle import _item, _state, _stored, world  # noqa: F401 (fixtures)
from test_cards import BROWSER, NOW, _file, _World
from test_merge_watch import FakeGitHub, Harness
from test_pr_conflicts import KEY, SHA, _ok, _open, gh, harness  # noqa: F401 (fixtures)

from ae_omni_policies import card_markers, cards, github, labels, pr_conflicts
from ae_omni_policies import router as router_module


@pytest.mark.parametrize(
    "text",
    [
        "````\n```\n[card abc]\n```\n````",
        "````\n```\n[card abc]\n````",
        "~~~\n[card abc]\n~~~",
        "~~~\n```\n[card abc]\n~~~",
        "```\n~~~\n[card abc]\n```",
        "```\n``` not a closing fence\n[card abc]\n```",
    ],
)
def test_a_marker_inside_any_fence_does_not_count(text: str) -> None:
    assert card_markers.markers_in(text) == set()


@pytest.mark.parametrize(
    "text",
    [
        "````\n```\n````\n[card abc]",
        "~~~~\ncode\n~~~~~  \n[card abc]",
        "```inline``` then\n[card abc]",
    ],
)
def test_a_marker_after_a_closed_fence_counts(text: str) -> None:
    assert card_markers.markers_in(text) == {"[card abc]"}


def _replace(state: cards.CardsState, old: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return _file(state, supersedes=[old["id"]], **kw)


async def test_a_late_answer_is_found_after_the_replacement_settled(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old = _file(_state)
    new = _replace(_state, old)
    cards.settle(_state, new["id"], answer="B")
    _stored(monkeypatch, {"conv_a": [_item(f"A after all [card {old['id']}]")]})
    assert (await client.get("/v1/ae/cards/waiting")).status_code == 200
    assert cards.get_card(_state, old["id"])["answer"] == "A after all"


def test_the_cap_never_evicts_a_replaced_card_whose_question_is_open(
    _state: cards.CardsState, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cards, "MAX_CARDS", 0)
    old = _file(_state)
    _replace(_state, old)
    _file(_state)
    assert cards.get_card(_state, old["id"]) is not None


def test_no_restore_once_the_replacing_card_is_settled(_state: cards.CardsState) -> None:
    old = _file(_state)
    new = _replace(_state, _replace(_state, old))
    assert old["id"] in {c["id"] for c in cards.recently_replaced(_state, NOW)}
    cards.settle(_state, new["id"], answer="B", now=NOW)
    assert cards.recently_replaced(_state, NOW) == []
    assert cards.restore(_state, old["id"], NOW) == "refused"


def test_answering_a_replaced_card_settles_the_card_that_carries_it(
    _state: cards.CardsState,
) -> None:
    old = _file(_state)
    new = _replace(_state, _replace(_state, old))
    assert cards.settle(_state, old["id"], answer="Yes") == "ok"
    assert cards.get_card(_state, new["id"])["answer"] == "Yes"


def test_only_an_open_card_holds_a_tag(_state: cards.CardsState) -> None:
    first = _file(_state, kind="vote", tag="round-3")
    cards.settle(_state, first["id"], answer="1B")
    second = _file(_state, kind="vote", tag="round-3")
    _replace(_state, second, kind="vote", tag="round-4")
    assert _file(_state, kind="vote", tag="round-3")


async def test_a_reused_tag_does_not_answer_the_card_replaced_before_it(
    world: _World, _state: cards.CardsState
) -> None:
    old = _file(_state, kind="vote", tag="round-3")
    other = _replace(_state, old, kind="vote", tag="round-4")
    held = _file(_state, kind="vote", tag="round-3")
    line = _item("1B [vote round-3]")
    assert await router_module.settle_from_message("conv_a", line) == [held["id"]]
    assert await router_module.settle_from_message("conv_a", line) == []
    assert cards.get_card(_state, other["id"])["answered_at"] is None


async def test_an_answered_line_is_not_reported_for_the_next_card_of_its_tag(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _file(_state, kind="vote", tag="round-3", now=1_000.0 + 10**9)
    line = _item("1B [vote round-3]", at=first["asked_at"] + 1)
    cards.settle(_state, first["id"], answer="1B", now=first["asked_at"] + 2)
    monkeypatch.setattr(router_module, "_delivered_items", lambda *_: [line])
    monkeypatch.setattr(cards.time, "time", lambda: first["asked_at"] + 60)
    filed = await client.post(
        "/v1/ae/sessions/conv_a/cards",
        json={"kind": "vote", "question": "Again?", "tag": "round-3", "page": "/tmp/p.html"},
    )
    assert filed.status_code == 200, filed.text
    assert "answered_here" not in filed.json()


async def test_a_line_from_just_before_the_card_in_the_same_second_closes_nothing(
    world: _World, _state: cards.CardsState
) -> None:
    card = _file(_state, now=2_000_000_000.7)
    early = _item(f"[card {card['id']}]", at=2_000_000_000)
    assert await router_module.settle_from_message("conv_a", early) == []


async def test_supersedes_cannot_settle_another_chats_task_card(
    world: _World, _state: cards.CardsState, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.add("conv_p", labels={labels.HANDOFF_TO: "conv_a"})
    world.add("conv_a", labels={labels.HANDOFF_FROM: "conv_p"})
    theirs = _file(_state, "conv_p", kind="task")
    _file(_state, "conv_a")
    _stored(monkeypatch, {"conv_a": [_item(f"Done [card {theirs['id']}]")]})
    assert await router_module.settle_delivered("conv_a", also=[theirs["id"]]) == []


async def test_a_bare_cooldown_entry_is_read_again_and_pruned(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [_ok(_open(False), '"1"')]
    await harness.tick()
    assert pr_conflicts.COOLDOWN_S == 300
    harness.watcher.conflicts[KEY] = {"sent_head": SHA, "sent_at": harness.clock[0]}
    harness.watcher.claim_fix("octo/repo#999", SHA, harness.clock[0])
    await harness.tick()
    assert "if-none-match" not in gh.seen[-1].headers
    await harness.tick(pr_conflicts.COOLDOWN_S + 1)
    await harness.tick()
    assert "octo/repo#999" not in harness.watcher.conflicts


async def test_logins_ignore_case_and_a_failed_lookup_is_not_repeated(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert pr_conflicts.ours({"author": "OctoCat"}, {"octocat"})
    asked: list[int] = []

    async def failing() -> str:
        asked.append(1)
        raise github.GitHubError("GET /user failed")

    monkeypatch.setattr(harness.watcher._client, "token_login", failing)
    await harness.watcher.own_authors()
    await harness.watcher.own_authors()
    assert len(asked) == 1
    harness.clock[0] += 301
    await harness.watcher.own_authors()
    assert len(asked) == 2


async def test_a_handoff_packet_that_would_close_a_card_is_a_422(
    client: httpx.AsyncClient, world: _World
) -> None:
    refused = await client.post(
        "/v1/ae/sessions/conv_a/handoff",
        json={"packet": "State.\nShip it? [card abc]\nSTART ON: Opus"},
        headers=BROWSER,
    )
    assert refused.status_code == 422, refused.text


def test_the_send_policy_reads_arguments_given_as_a_json_string() -> None:
    event = {
        "type": "tool_call",
        "target": "sys_session_send",
        "data": {"arguments": json.dumps({"input": "Yes\n[card abc]"})},
    }
    assert card_markers.refuse_card_markers(event)["result"] == "DENY"


async def test_a_card_answered_while_the_list_is_read_is_not_listed_open(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The list reads the cards first and takes seconds: an answer that settles meanwhile must
    not come back as an open card on the page that just sent it."""
    answered, waiting = _file(_state, text="First?"), _file(_state, text="Second?")
    real = router_module._prompt_items

    async def slow(user: Any, held: Any) -> list[dict[str, Any]]:
        cards.settle(_state, answered["id"], answer="yes", delivery="queue")
        return await real(user, held)

    monkeypatch.setattr(router_module, "_prompt_items", slow)
    body = (await client.get("/v1/ae/cards/waiting")).json()
    assert [i["id"] for i in body["items"]] == [waiting["id"]]
    assert body["queued"] == [] and body["total"] == 1
