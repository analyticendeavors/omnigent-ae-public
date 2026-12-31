"""Round 4 part S1: one server list for everything that waits on the owner (2026-12-11)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from omnigent.runtime import pending_elicitations
from test_card_settle import _item, _stored
from test_cards import BROWSER, _file, _put, _step_post, _steps, _World

from ae_omni_policies import card_markers, cards, progress, sessions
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
    pending_elicitations.set_count_persist_hook(None)
    yield cards.shared_state()
    cards.reset_shared()
    progress.reset_shared()
    pending_elicitations.reset_for_tests()


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    router_module._progress_facts.reset()
    router_module._progress_sizes.reset()
    made = _World(monkeypatch)
    for sid in ("conv_a", "conv_b", "conv_c"):
        made.add(sid)
    return made


def _publish(session: str, eid: str = "e1", **params: Any) -> None:
    pending_elicitations.record_publish(
        session,
        {
            "type": "response.elicitation_request",
            "elicitation_id": eid,
            "params": {"message": "Run it?", **params},
        },
    )


async def _list(client: httpx.AsyncClient) -> dict[str, Any]:
    got = await client.get("/v1/ae/cards/waiting")
    assert got.status_code == 200
    return got.json()


async def test_a_live_popup_lists_as_a_prompt_with_its_chat_and_family(
    client: httpx.AsyncClient, world: _World
) -> None:
    _publish("conv_a")
    data = await _list(client)
    [item] = [i for i in data["items"] if i["kind"] == "prompt"]
    assert item["session_id"] == "conv_a" and item["family_root"] == "conv_a"
    assert item["elicitation_id"] == "e1" and item["text"] == "Run it?"
    assert data["counts_by_session"] == {"conv_a": 1}
    assert data["counts"]["prompt"] == 1 and data["total"] == 1


async def test_a_helper_popup_mirrored_into_its_lead_lists_once(
    client: httpx.AsyncClient, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        router_module, "_family_roots", lambda user, ids: _roots({"conv_b": "conv_a"}, ids)
    )
    params = {"ae_family_child": True, "target_session_id": "conv_b"}
    _publish("conv_b", "e1", **params)
    _publish("conv_a", "e1", **params)  # upstream copies it into the lead's stream
    _publish("conv_a", "e1", **{**params, "target_session_id": "conv_b"})
    data = await _list(client)
    prompts = [i for i in data["items"] if i["kind"] == "prompt"]
    assert [(p["session_id"], p["family_root"]) for p in prompts] == [("conv_b", "conv_a")]
    assert data["counts_by_session"] == {"conv_b": 1}
    assert data["counts_by_family"] == {"conv_a": 1}


async def _roots(table: dict[str, str], ids: Any) -> dict[str, str]:
    return {sid: table.get(sid, sid) for sid in ids}


async def test_a_waiting_chat_with_an_empty_index_lists_as_stuck(
    client: httpx.AsyncClient, world: _World
) -> None:
    world.add("conv_s", live_status="waiting")
    data = await _list(client)
    [item] = [i for i in data["items"] if i["kind"] == "stuck"]
    assert item["session_id"] == "conv_s" and item["choices"] == []
    assert data["counts_by_session"] == {"conv_s": 1}
    _publish("conv_s")  # a live prompt explains the wait
    kinds = [i["kind"] for i in (await _list(client))["items"]]
    assert kinds == ["prompt"]


async def test_counts_by_family_sum_a_parent_and_two_children(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState, monkeypatch: Any
) -> None:
    table = {"conv_b": "conv_a", "conv_c": "conv_a"}
    monkeypatch.setattr(router_module, "_family_roots", lambda user, ids: _roots(table, ids))
    _file(_state, "conv_a", text="parent card")
    _publish("conv_b", "e2")
    _publish("conv_c", "e3")
    data = await _list(client)
    assert data["counts_by_session"] == {"conv_a": 1, "conv_b": 1, "conv_c": 1}
    assert data["counts_by_family"] == {"conv_a": 3}
    assert all(i["family_root"] == "conv_a" for i in data["items"])


async def test_conflict_items_list_without_the_query_flag(
    client: httpx.AsyncClient, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def conflicts(user: Any, held: Any) -> list[dict[str, Any]]:
        return [
            {
                "id": "conflict:k",
                "kind": "conflict",
                "text": "PR #1 conflicts",
                "choices": [],
                "pictures": [],
                "session_id": "conv_a",
                "session_title": "A",
                "asked_at": 1.0,
                "url": "https://example.test/1",
            }
        ]

    monkeypatch.setattr(router_module, "_conflict_items", conflicts)
    data = await _list(client)
    assert data["counts"]["conflict"] == 1 and data["counts_by_session"] == {"conv_a": 1}


async def test_the_etag_is_a_content_hash_and_a_match_is_a_304(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    first = await client.get("/v1/ae/cards/waiting")
    tag = first.headers["etag"]
    again = await client.get("/v1/ae/cards/waiting", headers={"If-None-Match": tag})
    assert again.status_code == 304 and again.headers["etag"] == tag
    _file(_state, "conv_a", text="new question")
    moved = await client.get("/v1/ae/cards/waiting", headers={"If-None-Match": tag})
    assert moved.status_code == 200 and moved.headers["etag"] != tag


async def test_batched_answers_each_record_only_their_own_line(
    world: _World, _state: cards.CardsState, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = _file(_state, "conv_a", kind="vote", tag="first-vote", now=None)
    two = _file(_state, "conv_a", kind="vote", tag="second-vote", now=None)
    text = "Layout: 1A. [vote first-vote]\nColour: 2B. [vote second-vote]"
    item = _item(text)
    _stored(monkeypatch, {"conv_a": [item]})
    done = await router_module.settle_from_message("conv_a", item)
    assert sorted(done) == sorted([one["id"], two["id"]])
    assert cards.get_card(_state, one["id"])["answer"] == "Layout: 1A."
    assert cards.get_card(_state, two["id"])["answer"] == "Colour: 2B."


async def test_a_step_done_through_dismiss_survives_a_set_progress_that_omits_the_mark(
    client: httpx.AsyncClient, world: _World
) -> None:
    _put(_steps())
    body = {"session_id": "conv_a", "step_id": "c1", "reason": "already_done", "as": "done"}
    got = await client.post("/v1/ae/steps/dismiss", json=body, headers=BROWSER)
    assert got.status_code == 200
    step, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
    assert step["state"] == "done"
    for _ in range(2):  # the agent still holds the step as open
        _put(_steps())
        step, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
        assert step["state"] == "done"
    assert (await _list(client))["items"] == []
    again = await client.post("/v1/ae/steps/dismiss", json=body, headers=BROWSER)
    assert again.status_code == 200  # the same Done again is a 200


async def test_a_three_card_chain_freezes_the_step_of_its_last_card(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    x = _file(_state, "conv_a", text="x", now=None)
    y = _file(_state, "conv_a", text="y", now=None, supersedes=[x["id"]])
    z = _file(_state, "conv_a", text="z", now=None, supersedes=[y["id"]])
    _put(_step_post(z["id"]))
    got = await client.post(
        f"/v1/ae/cards/{x['id']}/answer", json={"answer": "Yes"}, headers=BROWSER
    )
    assert got.status_code == 200
    step, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
    assert step["state"] == "done"


def test_the_time_helper_is_whole_seconds_safe() -> None:
    assert int(time.time()) <= time.time()


def test_a_quoted_line_is_never_the_answer_or_a_second_marker() -> None:
    card = {"text": "Which?"}
    text = "> No. [card a]\nYes. [card a]\nBlue. [card b]"
    assert card_markers.answer_from(text, card, "[card a]") == "Yes."
    assert card_markers.answer_from(text, card, "[card b]") == "Blue."
    fenced = "```\nNo. [card a]\n```\nYes. [card a]\nBlue. [card b]"
    assert card_markers.answer_from(fenced, card, "[card a]") == "Yes."


async def test_a_native_ancestor_mirror_without_the_family_flag_is_credited_to_the_child(
    client: httpx.AsyncClient, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        router_module, "_family_roots", lambda user, ids: _roots({"conv_b": "conv_a"}, ids)
    )
    _publish("conv_a", "own", message="Lead question")  # the lead already has a prompt
    _publish("conv_a", "kid", target_session_id="conv_b")  # mirror: no ae_family_child
    _publish("conv_b", "kid", target_session_id="conv_b")
    data = await _list(client)
    owners = {i["elicitation_id"]: i["session_id"] for i in data["items"] if i["kind"] == "prompt"}
    assert owners == {"own": "conv_a", "kid": "conv_b"}
    assert data["counts_by_session"] == {"conv_a": 1, "conv_b": 1}


async def test_a_lead_whose_only_wait_is_a_mirrored_child_popup_is_not_stuck(
    client: httpx.AsyncClient, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.add("conv_lead", live_status="waiting")
    world.add("conv_kid", live_status="waiting")
    _publish("conv_lead", "kid", target_session_id="conv_kid")
    data = await _list(client)
    assert [(i["kind"], i["session_id"]) for i in data["items"]] == [("prompt", "conv_kid")]


class _Page:
    def __init__(self, data: list[Any], last: str | None) -> None:
        self.data, self.has_more, self.last_id = data, last is not None, last


class _PagedStore:
    """1,100 chats, newest first; only the oldest is waiting."""

    def __init__(self) -> None:
        from types import SimpleNamespace

        self.rows = [
            SimpleNamespace(id=f"conv_{i:04d}", live_status="waiting" if i == 1099 else "idle")
            for i in range(1100)
        ]

    def list_conversations(self, limit: int, after: str | None = None, **_kw: Any) -> _Page:
        start = 0 if after is None else int(after.removeprefix("conv_")) + 1
        data = self.rows[start : start + limit]
        return _Page(data, data[-1].id if start + limit < len(self.rows) else None)


async def test_stuck_rows_page_through_every_chat_not_the_newest_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sessions, "get_conversation_store", lambda: _PagedStore())
    rows = await router_module._stuck_rows(None)
    assert len(rows) == 1100 and rows[-1].live_status == "waiting"


async def test_the_family_resolver_is_built_off_the_event_loop(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[int] = []
    real = router_module.families.Resolver

    class Spy(real):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            seen.append(threading.get_ident())
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(router_module.families, "Resolver", Spy)
    await router_module._family_roots(None, ["conv_a"])
    assert seen and threading.get_ident() not in seen


def test_prompt_and_stuck_items_queue_no_marker_reads() -> None:
    for kind in ("prompt", "stuck"):
        assert router_module._markers({"kind": kind, "id": f"{kind}:x"}) == []


async def test_stuck_rows_walk_once_inside_the_window_and_again_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    walks: list[int] = []
    clock = [100.0]
    monkeypatch.setattr(router_module.time, "monotonic", lambda: clock[0])

    def walk(store: Any = None, **_kw: Any) -> tuple[list[Any], bool]:
        walks.append(1)
        return [], False

    monkeypatch.setattr(sessions, "list_every_top_level", walk)
    await router_module._stuck_rows("u")
    clock[0] += router_module.STUCK_ROWS_TTL_S - 0.5
    await router_module._stuck_rows("u")
    assert len(walks) == 1
    await router_module._stuck_rows("other")  # another user has its own entry
    assert len(walks) == 2
    clock[0] += 1.0
    await router_module._stuck_rows("u")
    assert len(walks) == 3


async def test_a_cut_short_or_failed_walk_is_never_served_from_the_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(router_module.time, "monotonic", lambda: clock[0])
    results: list[Any] = [([], False), ([], True), RuntimeError("store down"), ([], False)]
    walks: list[int] = []

    def walk(store: Any = None, **_kw: Any) -> tuple[list[Any], bool]:
        walks.append(1)
        got = results.pop(0)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(sessions, "list_every_top_level", walk)
    await router_module._stuck_rows("u")  # a good walk is kept
    await router_module._stuck_rows("u")
    assert len(walks) == 1
    clock[0] += router_module.STUCK_ROWS_TTL_S + 1
    with pytest.raises(router_module._SourceDown):  # then a truncated one
        await router_module._stuck_rows("u")
    with pytest.raises(RuntimeError):  # the next call walks again, it is not served from memory
        await router_module._stuck_rows("u")
    assert len(walks) == 3
    assert await router_module._stuck_rows("u") == []
    await router_module._stuck_rows("u")
    assert len(walks) == 4  # only the complete walk is kept


async def test_expired_stuck_walks_of_other_users_are_evicted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(router_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(sessions, "list_every_top_level", lambda store=None, **_kw: ([], False))
    for user in ("a", "b", "c"):
        await router_module._stuck_rows(user)
    assert len(router_module._stuck_cache) == 3
    clock[0] += router_module.STUCK_ROWS_TTL_S + 1
    await router_module._stuck_rows("d")
    assert set(router_module._stuck_cache) == {"d"}


async def test_a_popup_whose_target_chat_is_hidden_falls_back_to_a_visible_stream_chat(
    client: httpx.AsyncClient, world: _World
) -> None:
    world.hidden.add("conv_b")
    _publish("conv_a", "kid", target_session_id="conv_b")
    _publish("conv_b", "kid", target_session_id="conv_b")
    data = await _list(client)
    prompts = [i for i in data["items"] if i["kind"] == "prompt"]
    assert [(p["elicitation_id"], p["session_id"]) for p in prompts] == [("kid", "conv_a")]
    assert "conv_b" not in data["counts_by_session"]
    world.hidden.add("conv_a")  # no visible chat carried it: it is not listed at all
    assert [i for i in (await _list(client))["items"] if i["kind"] == "prompt"] == []


# ── S1.5: step and card link ──────────────────────────────────────────────────────────────


async def _file_via_route(client: httpx.AsyncClient, sid: str, **over: Any) -> dict[str, Any]:
    body = {"kind": "decide", "question": "Which venue?"} | over
    got = await client.post(f"/v1/ae/sessions/{sid}/cards", json=body, headers=BROWSER)
    assert got.status_code == 200, got.text
    return got.json()


async def test_ask_later_with_step_id_links_the_step_and_a_set_progress_keeps_the_link(
    client: httpx.AsyncClient, world: _World
) -> None:
    _put(_steps())
    filed = await _file_via_route(client, "conv_a", step_id="c1")
    assert filed["step_linked"] is True and "link_note" not in filed
    step, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
    assert step["card_id"] == filed["card_id"]
    _put(_steps())  # the agent writes the step again without the card
    step, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
    assert step["card_id"] == filed["card_id"]
    _put(_steps(name="A different step"))  # a renamed step is a new ask: no carried link
    step, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
    assert not step.get("card_id")


async def test_ask_later_names_unlinked_user_steps_and_never_links_by_itself(
    client: httpx.AsyncClient, world: _World
) -> None:
    _put(_steps())
    filed = await _file_via_route(client, "conv_a")
    assert "c1" in filed["link_note"] and "Sign in on the phone" in filed["link_note"]
    step, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
    assert not step.get("card_id")  # no auto-link
    missing = await _file_via_route(client, "conv_a", question="Another?", step_id="nope")
    assert missing["step_linked"] is False and "not linked" in missing["link_note"]


async def test_the_ask_later_tool_passes_step_id_and_returns_the_link_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ae_omni_policies import mcp

    seen: list[dict[str, Any]] = []

    class _Client:
        async def call(self, method: str, path: str, json_body: Any = None) -> Any:
            seen.append(json_body)
            return 200, {"card_id": "c", "link_note": "Open user steps with no card: c1"}

    assert "step_id" in mcp.ASK_LATER_SCHEMA["properties"]
    monkeypatch.setattr(mcp, "_caller_session", lambda: "conv_a")
    monkeypatch.setattr(mcp, "_asking_message_id", lambda client, caller: _none())
    got = await mcp.ask_later(_Client(), {"kind": "decide", "question": "Q?", "step_id": "c1"})  # type: ignore[arg-type]
    assert seen[0]["step_id"] == "c1" and "c1" in got["link_note"]


async def _none() -> None:
    return None


async def test_a_merging_wait_is_listed_but_never_counted(
    client: httpx.AsyncClient, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A merge wait whose Merge for me yes is in at the head merges on its own (2026-12-14):
    the list keeps it, marked, for the timeline's row; no count holds it."""

    def item(step: str, **extra: Any) -> dict[str, Any]:
        return {
            "id": f"prstep:conv_a:{step}",
            "step_id": step,
            "kind": "task",
            "text": "Merge",
            "choices": [],
            "pictures": [],
            "session_id": "conv_a",
            "session_title": "A",
            "asked_at": 1.0,
            "url": "/c/conv_a",
            "pr": {"repo": "acme/widgets", "number": 5},
            **extra,
        }

    async def pr_steps(user: Any, held: Any, degraded: Any) -> list[dict[str, Any]]:
        return [item("m1", merging=True), item("m2")]

    monkeypatch.setattr(router_module, "_pr_step_items", pr_steps)
    data = await _list(client)
    listed = {i["id"]: i.get("merging", False) for i in data["items"]}
    assert listed == {"prstep:conv_a:m1": True, "prstep:conv_a:m2": False}
    assert data["counts"]["task"] == 1 and data["total"] == 1
    assert data["counts_by_session"] == {"conv_a": 1}
    assert data["counts_by_family"] == {"conv_a": 1}
