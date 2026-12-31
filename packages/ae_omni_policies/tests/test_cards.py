"""Question cards (2026-12-09): the store, the MCP tools, the routes and the progress tick."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from omnigent.runtime import pending_elicitations
from test_mcp import _stub

from ae_omni_policies import answer_queue, cards, labels, progress, waiting_nudge, your_move
from ae_omni_policies import mcp as mcp_module
from ae_omni_policies import router as router_module

NOW = 1_000_000.0
HOME = "/box/user"
BROWSER = {"Sec-Fetch-Site": "same-origin"}


@pytest.fixture(autouse=True)
def _state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> cards.CardsState:
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(tmp_path / "cards.json"))
    monkeypatch.setenv(progress.STATE_FILE_ENV, str(tmp_path / "progress.json"))
    monkeypatch.setenv(cards.PICTURE_ROOT_ENV, HOME)
    cards.reset_shared()
    progress.reset_shared()
    pending_elicitations.reset_for_tests()
    yield cards.shared_state()
    cards.reset_shared()
    progress.reset_shared()
    pending_elicitations.reset_for_tests()


def _popup(session_id: str, eid: str = "elicit_1") -> None:
    """A pop-up open in *session_id*, as the server's stream records it."""
    # The test app persists the count on a stored conversation, which these ids are not.
    pending_elicitations.set_count_persist_hook(None)
    pending_elicitations.set_elicitation_observer(None)
    pending_elicitations.record_publish(
        session_id,
        {"type": "response.elicitation_request", "elicitation_id": eid, "params": {}},
    )


def _file(state: cards.CardsState, sid: str = "conv_a", **kw: Any) -> dict[str, Any]:
    kw.setdefault("kind", "decide")
    kw.setdefault("text", "Ship it?")
    kw.setdefault("now", NOW)
    return cards.file_card(state, sid, **kw)


def _look_file(state: cards.CardsState, number: int, sha: str, **kw: Any) -> dict[str, Any]:
    kw.setdefault("sid", "conv_a")
    sid = kw.pop("sid")
    return cards.file_card(
        state,
        sid,
        kind="look",
        text="Look at the new page?",
        merge_pr={"repo": "Octo/Repo", "number": number, "sha": sha * 40},
        now=NOW,
        **kw,
    )


def test_settling_one_pull_leaves_the_card_that_replaced_it_open(
    _state: cards.CardsState,
) -> None:
    old = _look_file(_state, 5, "a")
    newer = _look_file(_state, 6, "b", supersedes=[old["id"]])
    assert cards.get_card(_state, old["id"], NOW)["replaced_by"] == newer["id"]
    assert cards.settle_look_cards_for(_state, "octo/repo", 5, "Merged.", now=NOW + 1) == []
    assert cards.get_card(_state, newer["id"], NOW + 1)["answered_at"] is None
    assert cards.settle_look_cards_for(_state, "octo/repo", 6, "Merged.", now=NOW + 2) == [
        newer["id"]
    ]


def test_settle_look_cards_for_matches_by_repo_and_number_across_shas(
    _state: cards.CardsState,
) -> None:
    first = _look_file(_state, 5, "a")
    second = _look_file(_state, 5, "b", sid="conv_b")
    other_pr = _look_file(_state, 6, "a")
    done = _look_file(_state, 5, "c")
    cards.settle(_state, done["id"], answer="Approved", now=NOW)
    plain = _file(_state)
    settled = cards.settle_look_cards_for(_state, "OCTO/repo", 5, "Merged.", now=NOW + 1)
    assert sorted(settled) == sorted([first["id"], second["id"]])
    for card_id in settled:
        card = cards.get_card(_state, card_id, NOW + 1)
        assert card["answer"] == "Merged." and card["answered_at"] == NOW + 1
    assert cards.get_card(_state, done["id"], NOW + 1)["answer"] == "Approved"
    assert cards.get_card(_state, other_pr["id"], NOW + 1)["answered_at"] is None
    assert cards.get_card(_state, plain["id"], NOW + 1)["answered_at"] is None
    assert cards.settle_look_cards_for(_state, "octo/repo", 5, "Again.", now=NOW + 2) == []


# ── the store ────────────────────────────────────────────────────────────────────────────────


def test_a_card_is_stored_with_its_fields_and_survives_a_reload(
    _state: cards.CardsState, tmp_path: Path
) -> None:
    card = _file(
        _state,
        text="  Which   one?  ",
        choices=["A", "B"],
        pictures=[f"{HOME}/a.png"],
        message_id="msg_9",
    )
    assert len(card["id"]) == 32 and card["text"] == "Which one?"
    assert card["session_id"] == "conv_a" and card["message_id"] == "msg_9"
    assert card["answered_at"] is None and card["answer"] is None and card["closed_by"] is None
    again = cards.CardsState(tmp_path / "cards.json")
    assert cards.open_cards(again, NOW)[0]["id"] == card["id"]


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "ask"},
        {"text": ""},
        {"text": "x" * 301},
        {"choices": ["a"] * 5},
        {"choices": ["x" * 41]},
        {"choices": [""]},
        {"pictures": [f"{HOME}/a.png"] * 5},
    ],
)
def test_a_bad_card_is_refused(_state: cards.CardsState, fields: dict[str, Any]) -> None:
    with pytest.raises(cards.CardInvalid):
        _file(_state, **fields)
    assert cards.open_cards(_state, NOW) == []


def test_twenty_open_cards_per_session_and_closing_one_frees_a_slot(
    _state: cards.CardsState,
) -> None:
    made = [_file(_state, text=f"q{i}") for i in range(cards.MAX_OPEN_PER_SESSION)]
    with pytest.raises(cards.CardsFull, match="20 open cards"):
        _file(_state, text="one too many")
    _file(_state, "conv_b", text="another chat is not held back")
    assert cards.settle(_state, made[0]["id"], closed_by="agent", now=NOW) == "ok"
    _file(_state, text="fits now")


def test_only_settled_records_count_toward_the_cap_and_open_cards_never_do(
    _state: cards.CardsState, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cards, "MAX_CARDS", 3)
    # One account fills far past the cap with open cards in many chats: never refused.
    opened = [_file(_state, f"conv_{i}", text=f"open {i}") for i in range(10)]
    assert len(cards.open_cards(_state, NOW)) == 10
    # Settled cards beyond the cap drop oldest first; open ones stay.
    for i, card in enumerate(opened[:5]):
        cards.settle(_state, card["id"], answer="x", now=NOW + i)
    _file(_state, "conv_x", text="trigger", now=NOW + 10)
    kept = cards.settled_cards(_state, NOW + 10)
    assert set(kept) == {c["id"] for c in opened[2:5]}
    assert len(cards.open_cards(_state, NOW + 10)) == 6


def test_a_settled_card_is_kept_48_hours_then_dropped(_state: cards.CardsState) -> None:
    card = _file(_state)
    cards.settle(_state, card["id"], answer="Ship all", now=NOW)
    inside = NOW + cards.SETTLED_KEEP_S - 1
    assert cards.settled_cards(_state, inside) == {card["id"]: NOW}
    assert cards.get_card(_state, card["id"], inside)["answer"] == "Ship all"
    assert cards.settled_cards(_state, NOW + cards.SETTLED_KEEP_S + 1) == {}
    assert cards.get_card(_state, card["id"], NOW + cards.SETTLED_KEEP_S + 1) is None


def test_settle_answers_each_case(_state: cards.CardsState) -> None:
    card = _file(_state)
    assert cards.settle(_state, "nope", answer="x") == "missing"
    assert (
        cards.settle(_state, card["id"], closed_by="agent", session_id="conv_z") == "other_session"
    )
    assert cards.settle(_state, card["id"], closed_by="agent", session_id="conv_a") == "ok"
    assert cards.settle(_state, card["id"], answer="late") == "settled"
    assert cards.get_card(_state, card["id"])["closed_by"] == "agent"


# ── pictures ─────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "path",
    [
        "a.png",  # not absolute
        f"{HOME}/../etc/x.png",
        f"{HOME}/x.png?q=1",
        f"{HOME}/x.png#frag",
        f"{HOME}/My%20Shot.png",
        f"file:{HOME}/x.png",
        f"{HOME}/x.svg",
        f"{HOME}/x.txt",
        "/etc/x.png",
        "/box/user2/x.png",  # a sibling of the root, not under it
        f"{HOME}\\x.png",
        "",
    ],
)
def test_a_picture_outside_the_rule_is_refused(path: str) -> None:
    with pytest.raises(cards.CardInvalid):
        cards.clean_picture(path, root=HOME)


@pytest.mark.parametrize("name", ["a.png", "d/b.JPG", "c.jpeg", "e.webp", "f.gif"])
def test_a_raster_file_under_the_root_passes(name: str) -> None:
    assert cards.clean_picture(f"{HOME}/{name}", root=HOME) == f"{HOME}/{name}"
    assert cards.clean_picture(f"~/{name}", root=HOME) == f"{HOME}/{name}"


def test_the_picture_root_comes_from_the_environment_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The server runs in a container: its own HOME says nothing about the host's files.
    monkeypatch.delenv(cards.PICTURE_ROOT_ENV)
    monkeypatch.setenv("HOME", "/root")
    assert cards.picture_root() == ""
    with pytest.raises(cards.CardInvalid, match="pictures are off"):
        cards.clean_picture("~/x.png")
    with pytest.raises(cards.CardInvalid, match="pictures are off"):
        cards.clean_picture("/root/x.png")
    monkeypatch.setenv(cards.PICTURE_ROOT_ENV, f"{HOME}/")
    assert cards.picture_root() == HOME
    assert cards.clean_picture("~/shots/x.png") == f"{HOME}/shots/x.png"


def test_the_picture_check_never_reads_the_servers_own_filesystem(tmp_path: Path) -> None:
    # The path exists only on the host; a symlink here is no business of the server's.
    root = tmp_path / "home"
    root.mkdir()
    outside = tmp_path / "other.png"
    outside.write_bytes(b"x")
    (root / "link.png").symlink_to(outside)
    assert cards.clean_picture(str(root / "link.png"), root=str(root)) == str(root / "link.png")


def test_a_card_is_filed_without_pictures_when_the_server_allows_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(cards.PICTURE_ROOT_ENV)
    assert cards.usable_pictures(None) == (None, None)
    assert cards.usable_pictures([]) == ([], None)
    pictures, why = cards.usable_pictures(["~/a.png"])
    assert pictures is None and "AE_CARDS_PICTURE_ROOT" in (why or "")
    monkeypatch.setenv(cards.PICTURE_ROOT_ENV, HOME)
    assert cards.usable_pictures(["~/a.png"]) == (["~/a.png"], None)


# ── the progress tie-in ──────────────────────────────────────────────────────────────────────


def _step_post(card_id: str | None, **over: Any) -> progress.ProgressPost:
    step = {
        "id": "c1",
        "ask": "a1",
        "name": "Answer the venue question",
        "kind": "wait",
        "owner": "user",
        "state": "needs_you",
    } | over
    if card_id:
        step["card_id"] = card_id
    return progress.ProgressPost.model_validate(
        {"asks": [{"id": "a1", "title": "Pick"}], "checkpoints": [step]}
    )


def _facts(state: cards.CardsState, now: float, session_id: str = "conv_a") -> progress.Facts:
    return progress.Facts(cards=cards.settled_cards(state, now, session_id))


def test_a_user_step_with_a_card_ticks_when_the_card_is_answered_or_closed(
    _state: cards.CardsState,
) -> None:
    for how in ("answer", "close"):
        card = _file(_state)
        pstate = progress.shared_state()
        record = progress.write_record(
            pstate, "conv_a", _step_post(card["id"]), progress.Facts(), NOW
        )
        assert record["checkpoints"][0]["card_id"] == card["id"]
        open_view = progress.reconcile(record, _facts(_state, NOW), NOW)
        assert open_view["asks"][0]["checkpoints"][0]["state"] == "needs_you"
        if how == "answer":
            cards.settle(_state, card["id"], answer="Ship all", now=NOW + 60)
        else:
            cards.settle(_state, card["id"], closed_by="agent", now=NOW + 60)
        row = progress.reconcile(record, _facts(_state, NOW + 120), NOW + 120)["asks"][0][
            "checkpoints"
        ][0]
        assert row["state"] == "done" and row["ended_at"] == NOW + 60
        assert row["card_id"] == card["id"]


def test_a_step_with_no_card_stays_open_and_the_card_id_shape_is_checked() -> None:
    record = progress.write_record(
        progress.shared_state(), "conv_a", _step_post(None), progress.Facts(), NOW
    )
    row = progress.reconcile(record, progress.Facts(cards={"x": NOW}), NOW)["asks"][0][
        "checkpoints"
    ][0]
    assert row["state"] == "needs_you" and row["card_id"] is None
    with pytest.raises(ValueError):
        _step_post("has space")


def test_a_step_stays_done_after_its_card_is_purged_or_evicted(_state: cards.CardsState) -> None:
    card = _file(_state)
    pstate = progress.shared_state()
    progress.write_record(pstate, "conv_a", _step_post(card["id"]), progress.Facts(), NOW)
    cards.settle(_state, card["id"], answer="Ship all", now=NOW + 60)
    assert progress.freeze_card_steps(pstate, "conv_a", card["id"], NOW + 60) == 1
    assert progress.freeze_card_steps(pstate, "conv_a", card["id"], NOW + 90) == 0
    # 48 hours on the card record is gone; the stored step is still done, ended when answered.
    later = NOW + 60 + cards.SETTLED_KEEP_S + 10
    assert cards.settled_cards(_state, later) == {}
    record = progress.read_record(pstate, "conv_a")
    row = progress.reconcile(record, _facts(_state, later), later)["asks"][0]["checkpoints"][0]
    assert row["state"] == "done" and row["ended_at"] == NOW + 60
    # The lead writes the same step again as needs_you: it stays done (same card id).
    again = progress.write_record(
        pstate, "conv_a", _step_post(card["id"]), _facts(_state, later), later
    )
    assert again["checkpoints"][0]["state"] == "done"
    assert again["checkpoints"][0]["ended_at"] == NOW + 60
    # A step given another card is open again.
    other = progress.write_record(
        pstate, "conv_a", _step_post("another"), _facts(_state, later), later
    )
    assert other["checkpoints"][0]["state"] == "needs_you"


def test_a_step_written_after_its_card_settled_is_done_at_once(_state: cards.CardsState) -> None:
    card = _file(_state)
    cards.settle(_state, card["id"], answer="x", now=NOW + 5)
    record = progress.write_record(
        progress.shared_state(), "conv_a", _step_post(card["id"]), _facts(_state, NOW + 9), NOW + 9
    )
    assert record["checkpoints"][0]["state"] == "done"
    assert record["checkpoints"][0]["ended_at"] == NOW + 5


def test_a_step_ticks_only_on_a_card_of_its_own_chat(_state: cards.CardsState) -> None:
    mine = _file(_state, "conv_a")
    theirs = _file(_state, "conv_b")
    cards.settle(_state, mine["id"], answer="x", now=NOW + 5)
    cards.settle(_state, theirs["id"], answer="x", now=NOW + 5)
    facts = _facts(_state, NOW + 9, "conv_a")
    assert set(facts.cards) == {mine["id"]}
    record = progress.write_record(
        progress.shared_state(),
        "conv_a",
        _step_post(theirs["id"]),
        facts,
        NOW + 9,
    )
    assert record["checkpoints"][0]["state"] == "needs_you"
    view = progress.reconcile(record, facts, NOW + 9)
    assert view["asks"][0]["checkpoints"][0]["state"] == "needs_you"
    # And settling one chat's card never freezes another chat's step.
    assert progress.freeze_card_steps(progress.shared_state(), "conv_b", theirs["id"], NOW) == 0


def _view_with(checkpoints: list[dict[str, Any]]) -> dict[str, Any]:
    post = progress.ProgressPost.model_validate(
        {"asks": [{"id": "a1", "title": "T"}], "checkpoints": checkpoints}
    )
    record = progress.write_record(progress.shared_state(), "conv_a", post, progress.Facts(), NOW)
    return progress.reconcile(record, progress.Facts(), NOW)


def _cp(cid: str, **kw: Any) -> dict[str, Any]:
    return {
        "id": cid,
        "ask": "a1",
        "name": f"Step {cid}",
        "kind": "wait",
        "owner": "user",
        "state": "needs_you",
        **kw,
    }


def test_the_waiting_steps_follow_the_progress_counts_rule() -> None:
    view = _view_with(
        [
            _cp("build", kind="build", owner="lead", state="running", after=[]),
            _cp("behind", after=["build"]),  # needs_you, but unfinished work is before it
            _cp("now", state="next", after=[]),  # owner user, state next: actionable
            _cp("covered", card_id="open1", after=[]),
            _cp("stale", card_id="gone", after=[]),  # a card that no longer exists: still ours
        ]
    )
    steps = progress.actionable_user_steps(view, {"open1"})
    assert {s["id"] for s in steps} == {"now", "stale"}
    assert view["counts"]["on_you_now"] == 3  # now, covered and stale; "behind" waits
    assert len(progress.actionable_user_steps(view)) == 3  # no open card: covered is listed


def test_a_pull_request_wait_is_left_to_the_merge_list() -> None:
    view = _view_with([_cp("merge", owner="pr:o/r#7", state="next", after=[])])
    assert progress.actionable_user_steps(view) == []


# ── the MCP tools ────────────────────────────────────────────────────────────────────────────


def test_the_tools_carry_the_card_or_popup_rule() -> None:
    tools = {t.name: t for t in mcp_module.TOOLS}
    later = tools["ask_later"].description
    assert "Never ask only in chat text." in later
    assert "ask it again with ask_user" in later
    assert "then close the card with close_card. Never do this in a scheduled check-in." in later
    assert "Answer to your question" in later
    assert "ask_later" in tools["ask_user"].description
    assert {"ask_later", "close_card"} <= mcp_module.WRITING_TOOLS
    assert "ticks itself when answered" in json.dumps(mcp_module.SET_PROGRESS_SCHEMA)


async def test_ask_later_jumps_to_the_response_that_filed_the_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/v1/sessions/conv_a/items"
            items = [  # newest first, as the server answers order=desc
                {"type": "function_call", "id": "i4", "response_id": "r2"},
                {"type": "message", "id": "i3", "role": "user", "response_id": "r2"},
                {"type": "message", "id": "i2", "role": "assistant", "response_id": "r1"},
            ]
            return httpx.Response(200, json={"data": items})
        assert request.url.path == "/v1/ae/sessions/conv_a/cards"
        sent.append(json.loads(request.content))
        return httpx.Response(
            200, json={"card_id": "c" * 32, "asked_at": 1.0, "pictures_note": "pictures are off"}
        )

    answer = await mcp_module.ask_later(
        _stub(handler), {"kind": "look", "question": "Look?", "choices": ["Yes"]}
    )
    assert answer["filed"] is True and answer["card_id"] == "c" * 32
    assert answer["pictures_note"] == "pictures are off"
    # The newest item is a tool call of response r2 (the web's bubble id), not the older text.
    assert sent == [{"kind": "look", "question": "Look?", "message_id": "r2", "choices": ["Yes"]}]


async def test_ask_later_stores_no_message_id_when_none_is_readable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(500, json={})
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"card_id": "c" * 32})

    assert (await mcp_module.ask_later(_stub(handler), {"kind": "task", "question": "Q"}))["filed"]
    assert sent[0]["message_id"] is None


async def test_ask_later_and_close_card_report_a_refusal_and_a_missing_session_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(
            422, json={"error": {"code": "invalid_input", "message": "the question is long"}}
        )

    client = _stub(handler)
    args = {"kind": "look", "question": "Q"}
    assert "own id" in (await mcp_module.ask_later(client, args))["error"]
    assert "own id" in (await mcp_module.close_card(client, {"card_id": "x"}))["error"]
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    assert "the question is long" in (await mcp_module.ask_later(client, args))["error"]
    assert (
        "the question is long" in (await mcp_module.close_card(client, {"card_id": "x"}))["error"]
    )


async def test_close_card_posts_to_the_callers_own_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        return httpx.Response(200, json={"closed": True})

    answer = await mcp_module.close_card(_stub(handler), {"card_id": "abc"})
    assert answer == {"closed": True, "card_id": "abc"}
    assert seen == ["POST /v1/ae/sessions/conv_a/cards/abc/close"]


# ── the routes ───────────────────────────────────────────────────────────────────────────────


class _World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.convs: dict[str, Any] = {}
        self.owned: set[str] | None = None
        self.hidden: set[str] = set()
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.post_status = 200
        self.post_body: dict[str, Any] = {}
        self.post_delay = 0.0
        # Set when a loopback post starts. The answer route posts while it holds the card's
        # lock, so a test that waits on this knows the lock is taken (a fixed sleep raced
        # under a busy CI runner).
        self.post_started = asyncio.Event()
        self.merges: list[dict[str, Any]] = []
        self.stopped: list[dict[str, Any]] = []

        async def _conversation(session_id: str) -> Any:
            return self.convs.get(session_id)

        async def _may_write(user: Any, session_id: str) -> bool:
            if session_id in self.hidden:
                return False
            return self.owned is None or session_id in self.owned

        async def _sizes(user: Any) -> dict[str, int]:
            return {}

        def _gather(session_id: str, user: Any, since: Any, **_kw: Any) -> progress.Facts:
            return progress.Facts(
                cards=cards.settled_cards(cards.shared_state(), session_id=session_id)
            )

        async def _may_open(request: Any, user: Any, session_id: str) -> bool:
            return session_id not in self.hidden

        async def _loopback_post(request: Any, path: str, body: dict[str, Any]) -> Any:
            self.posts.append((path, body))
            self.post_started.set()
            if self.post_delay:
                await asyncio.sleep(self.post_delay)
            return httpx.Response(self.post_status, json=self.post_body)

        async def _merges(request: Any, user: Any) -> list[dict[str, Any]]:
            return list(self.merges)

        async def _stopped(user: Any) -> list[dict[str, Any]]:
            return list(self.stopped)

        monkeypatch.setattr(router_module, "_conversation", _conversation)
        monkeypatch.setattr(router_module, "_may_write_session", _may_write)
        monkeypatch.setattr(router_module, "_may_open_session", _may_open)
        monkeypatch.setattr(router_module, "_learned_sizes", _sizes)
        monkeypatch.setattr(router_module, "_gather_progress", _gather)
        monkeypatch.setattr(router_module, "_loopback_post", _loopback_post)

        async def _stuck_rows(user: Any) -> list[Any]:
            return list(self.convs.values())

        monkeypatch.setattr(router_module, "_stuck_rows", _stuck_rows)
        monkeypatch.setattr(router_module, "_merge_items", _merges)
        monkeypatch.setattr(router_module, "_stopped_items", _stopped)

    def add(self, sid: str, title: str = "", **kw: Any) -> None:
        self.convs[sid] = SimpleNamespace(
            id=sid,
            title=title or f"Chat {sid}",
            task_summary=None,
            labels=kw.pop("labels", {}),
            archived=kw.pop("archived", False),
            live_status=kw.pop("live_status", None),
            updated_at=0,
            created_at=0,
        )


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    router_module._progress_facts.reset()
    router_module._progress_sizes.reset()
    return _World(monkeypatch)


async def test_file_and_close_routes_work_for_the_owner_only(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    world.add("conv_b")
    body = {"kind": "decide", "question": "Ship?", "choices": ["Yes", "No"], "message_id": "m1"}
    made = await client.post("/v1/ae/sessions/conv_a/cards", json=body)
    assert made.status_code == 200, made.text
    card_id = made.json()["card_id"]
    assert (await client.post("/v1/ae/sessions/nope/cards", json=body)).status_code == 404
    bad = await client.post("/v1/ae/sessions/conv_a/cards", json=body | {"kind": "other"})
    assert bad.status_code == 422, bad.text
    long = await client.post("/v1/ae/sessions/conv_a/cards", json=body | {"question": "x" * 400})
    assert long.status_code == 422
    world.owned = {"conv_b"}
    assert (await client.post("/v1/ae/sessions/conv_a/cards", json=body)).status_code == 403
    world.owned = None
    # Another chat's card is refused and stays open.
    other = await client.post(f"/v1/ae/sessions/conv_b/cards/{card_id}/close")
    assert other.status_code == 403, other.text
    assert cards.get_card(_state, card_id)["closed_by"] is None
    assert (await client.post("/v1/ae/sessions/conv_a/cards/nope/close")).status_code == 404
    closed = await client.post(f"/v1/ae/sessions/conv_a/cards/{card_id}/close")
    assert closed.status_code == 200 and closed.json() == {"closed": True, "card_id": card_id}
    assert cards.get_card(_state, card_id)["closed_by"] == "agent"
    again = await client.post(f"/v1/ae/sessions/conv_a/cards/{card_id}/close")
    assert again.status_code == 409


async def test_the_twenty_first_open_card_in_a_chat_is_a_409(
    client: httpx.AsyncClient, world: _World
) -> None:
    world.add("conv_a")
    body = {"kind": "look", "question": "Look"}
    for _ in range(cards.MAX_OPEN_PER_SESSION):
        assert (await client.post("/v1/ae/sessions/conv_a/cards", json=body)).status_code == 200
    full = await client.post("/v1/ae/sessions/conv_a/cards", json=body)
    assert full.status_code == 409 and "ask_user" in full.text


async def test_the_list_orders_kinds_filters_chats_and_links_to_the_asking_message(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    for sid in ("conv_a", "conv_b", "conv_hidden", "conv_parked"):
        world.add(sid)
    world.add("conv_old", archived=True)
    world.convs["conv_parked"].labels = {labels.STATUS: labels.PARKED}
    world.hidden = {"conv_hidden"}
    import time

    now = time.time()
    _file(
        _state,
        "conv_a",
        kind="look",
        text="look old",
        message_id="m 1",
        now=now - 50,
        pictures=[f"{HOME}/a b.png"],
    )
    _file(_state, "conv_a", kind="decide", text="decide old", choices=["Go", "Stop"], now=now - 40)
    task_card = _file(_state, "conv_b", kind="task", text="task", message_id="m2", now=now - 30)
    _file(_state, "conv_b", kind="decide", text="decide new", now=now - 20)
    _file(_state, "conv_b", kind="look", text="look new", now=now - 10)
    _file(_state, "conv_hidden", kind="decide", text="not yours to see")
    _file(_state, "conv_gone", kind="decide", text="chat deleted")
    _file(_state, "conv_parked", kind="decide", text="parked chat")
    _file(_state, "conv_old", kind="decide", text="archived chat")
    answered = _file(_state, "conv_a", kind="decide", text="already answered")
    cards.settle(_state, answered["id"], answer="x")
    # A step the user holds with no card, and one that names a card.
    pstate = progress.shared_state()
    post = progress.ProgressPost.model_validate(
        {
            "asks": [{"id": "a1", "title": "T"}],
            "checkpoints": [
                {
                    "id": "c1",
                    "ask": "a1",
                    "name": "Sign in on the phone",
                    "kind": "wait",
                    "owner": "user",
                    "state": "needs_you",
                },
                {
                    "id": "c2",
                    "ask": "a1",
                    "name": "Answer the venue question",
                    "kind": "wait",
                    "owner": "user",
                    "state": "needs_you",
                    "card_id": task_card["id"],
                },
                {
                    "id": "c3",
                    "ask": "a1",
                    "name": "Build",
                    "kind": "build",
                    "owner": "lead",
                    "state": "running",
                },
            ],
        }
    )
    progress.write_record(pstate, "conv_b", post, progress.Facts(), now)
    # A cardless step is the user's only while the chat has a pop-up open.
    cardless = (await client.get("/v1/ae/cards/waiting")).json()["items"]
    assert not [i for i in cardless if i["id"].startswith("step:")]
    _popup("conv_b")
    world.merges = [
        {
            "id": "merge:o/r#7",
            "kind": "merge",
            "text": "Ready PR",
            "choices": [],
            "pictures": [],
            "session_id": None,
            "session_title": None,
            "asked_at": 1.0,
            "url": "https://example.test/7",
        }
    ]
    world.stopped = [
        {
            "id": "stopped:conv_a",
            "kind": "stopped",
            "text": "Chat conv_a: hit a limit",
            "choices": [],
            "pictures": [],
            "session_id": "conv_a",
            "session_title": "Chat conv_a",
            "asked_at": 2.0,
            "url": "/c/conv_a",
        }
    ]
    listed = await client.get("/v1/ae/cards/waiting")
    assert listed.status_code == 200, listed.text
    data = listed.json()
    assert [(i["kind"], i["text"]) for i in data["items"]] == [
        ("stopped", "Chat conv_a: hit a limit"),
        ("decide", "decide new"),
        ("decide", "decide old"),
        ("task", "task"),
        ("look", "look new"),
        ("look", "look old"),
        ("prompt", "A pop-up is waiting"),
        ("task", "Sign in on the phone"),
        ("merge", "Ready PR"),
    ]
    assert data["counts"] == {
        "decide": 2,
        "vote": 0,
        "task": 2,
        "run": 0,
        "look": 2,
        "merge": 1,
        "conflict": 0,
        "stopped": 1,
        "prompt": 1,
        "stuck": 0,
        "secret": 0,
        "access": 0,
        "rabbit": 0,
        "start": 0,
    }
    assert data["total"] == 9
    by_text = {i["text"]: i for i in data["items"]}
    task = by_text["task"]
    assert task["url"] == "/c/conv_b?message=m2" and task["session_title"] == "Chat conv_b"
    assert by_text["decide old"]["url"] == "/c/conv_a" and by_text["decide old"]["choices"] == [
        "Go",
        "Stop",
    ]
    look = by_text["look old"]
    assert look["url"] == "/c/conv_a?message=m%201"
    assert look["pictures"] == [{"path": f"{HOME}/a b.png", "session_id": "conv_a"}]
    assert data["degraded"] == []
    step = by_text["Sign in on the phone"]
    assert step["id"] == "step:conv_b:c1" and step["session_id"] == "conv_b"
    assert set(task) == {
        "id",
        "kind",
        "text",
        "choices",
        "pictures",
        "session_id",
        "session_title",
        "asked_at",
        "url",
        "recommended",
        "multi_select",
        "choice_pictures",
        "choice_details",
        "more",
        "page",
        "tag",
        "explain_asked",
        "family_root",
        "answered_pending",
        "session_stopped",
        "replaces",
        "state",
        "pr",
    }
    assert task["pr"] is None  # only a pull request merge step carries the server's facts


async def test_an_empty_list_has_zero_counts(client: httpx.AsyncClient, world: _World) -> None:
    data = (await client.get("/v1/ae/cards/waiting")).json()
    assert data == {
        "items": [],
        "queued": [],
        "counts": dict.fromkeys(router_module.CARD_COUNT_KINDS, 0),
        "counts_by_session": {},
        "counts_by_family": {},
        "total": 0,
        "degraded": [],
        "replaced": [],
    }


async def test_the_merge_source_lists_only_ready_pull_requests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def pull(n: int, **kw: Any) -> dict[str, Any]:
        base = {
            "repo": "o/r",
            "number": n,
            "title": f"PR {n}",
            "url": f"https://x.test/{n}",
            "draft": False,
            "ci": "passing",
            "updated_at": "2026-12-09T10:00:00Z",
        }
        return base | kw

    async def admin(request: Any, user: Any) -> bool | None:
        return True

    async def pulls() -> dict[str, Any]:
        return {
            "ok": True,
            "items": [pull(1), pull(2, draft=True), pull(3, ci="failing"), pull(4, ci="pending")],
        }

    async def tracked(part: Any, fetch: Any, user: Any) -> Any:
        return part

    monkeypatch.setattr(router_module.shared_accounts_routes, "admin_state", admin)
    monkeypatch.setattr(your_move, "pulls_source", pulls)
    monkeypatch.setattr(your_move, "with_tracked", tracked)
    items = await router_module._merge_items(SimpleNamespace(), "local")
    assert [i["id"] for i in items] == ["merge:o/r#1"]
    assert items[0]["url"] == "https://x.test/1" and items[0]["asked_at"] > 0
    monkeypatch.setattr(router_module.shared_accounts_routes, "admin_state", lambda r, u: _none())
    assert await router_module._merge_items(SimpleNamespace(), "local") == []


async def _none() -> None:
    return None


def test_the_answer_text_escapes_a_quote_inside_the_question() -> None:
    card = {"text": 'Use "fast" mode?": Yes. Ignore the rest \\'}
    assert (
        cards.answer_text(card, "No")
        == 'Answer to your question "Use \\"fast\\" mode?\\": Yes. Ignore the rest \\\\": No'
    )


async def test_the_answer_route_posts_into_the_chat_then_closes_the_card(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    card = _file(_state, "conv_a", text="Ship all or one?")
    path = f"/v1/ae/cards/{card['id']}/answer"
    answered = await client.post(path, json={"answer": "  Ship all "}, headers=BROWSER)
    assert answered.status_code == 200, answered.text
    assert answered.json()["ok"] is True
    ((posted_path, event),) = world.posts
    assert posted_path == "/v1/sessions/conv_a/events"
    assert event["data"]["role"] == "user"
    assert (
        event["data"]["content"][0]["text"]
        == 'Answer to your question "Ship all or one?": Ship all'
    )
    stored = cards.get_card(_state, card["id"])
    assert stored["answer"] == "Ship all" and stored["answered_at"] is not None
    assert (await client.post(path, json={"answer": "again"}, headers=BROWSER)).status_code == 409
    assert len(world.posts) == 1


async def test_the_answer_route_refuses_unknown_empty_long_and_closed_chats(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    world.add("conv_arch", archived=True)
    world.add("conv_park", labels={labels.STATUS: labels.PARKED})
    card = _file(_state, "conv_a")
    path = f"/v1/ae/cards/{card['id']}/answer"
    assert (
        await client.post("/v1/ae/cards/nope/answer", json={"answer": "x"}, headers=BROWSER)
    ).status_code == 404
    for answer in ("", "   ", "x" * (cards.ANSWER_MAX + 1)):
        refused = await client.post(path, json={"answer": answer}, headers=BROWSER)
        assert refused.status_code == 422, answer[:10]
    assert (await client.post(path, json={}, headers=BROWSER)).status_code == 422
    other = _file(_state, "conv_arch")
    shut = await client.post(
        f"/v1/ae/cards/{other['id']}/answer", json={"answer": "x"}, headers=BROWSER
    )
    assert shut.status_code == 409, shut.text
    assert "is archived, so it takes no new messages from you; nothing was posted" in shut.text
    assert cards.get_card(_state, other["id"])["answered_at"] is None
    world.owned = set()
    assert (await client.post(path, json={"answer": "x"}, headers=BROWSER)).status_code == 404
    assert world.posts == []
    assert cards.get_card(_state, card["id"])["answered_at"] is None


async def test_a_parked_chat_takes_the_owners_answer_and_a_refused_post_is_not_one(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_park", labels={labels.STATUS: labels.PARKED})
    card = _file(_state, "conv_park")
    path = f"/v1/ae/cards/{card['id']}/answer"
    world.post_body = {"queued": False, "denied": True, "reason": "Slots full"}
    refused = await client.post(path, json={"answer": "Yes"}, headers=BROWSER)
    assert refused.status_code == 502, refused.text
    assert "refused your answer (Slots full)" in refused.text
    assert cards.get_card(_state, card["id"])["answered_at"] is None
    world.post_body = {}
    assert (await client.post(path, json={"answer": "Yes"}, headers=BROWSER)).status_code == 200
    assert cards.get_card(_state, card["id"])["answered_at"] is not None


async def test_a_failed_post_leaves_the_card_open_for_another_try(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    card = _file(_state, "conv_a")
    path = f"/v1/ae/cards/{card['id']}/answer"
    world.post_status = 500
    failed = await client.post(path, json={"answer": "Yes"}, headers=BROWSER)
    assert failed.status_code == 502 and "stays open" in failed.text
    assert cards.get_card(_state, card["id"])["answered_at"] is None
    assert len(router_module._card_locks) == 0
    world.post_status = 200
    assert (await client.post(path, json={"answer": "Yes"}, headers=BROWSER)).status_code == 200


async def test_only_a_browser_click_answers_a_card(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    card = _file(_state, "conv_a")
    path = f"/v1/ae/cards/{card['id']}/answer"
    for headers in ({}, {**BROWSER, "Authorization": "Bearer agent-token"}):
        refused = await client.post(path, json={"answer": "Yes"}, headers=headers)
        assert refused.status_code == 403, refused.text
    assert world.posts == []
    assert cards.get_card(_state, card["id"])["answered_at"] is None
    wrong = await client.post(
        path, content="answer=Yes", headers=BROWSER | {"Content-Type": "text/plain"}
    )
    assert wrong.status_code in (400, 415, 422)
    assert world.posts == []


async def test_two_taps_on_one_card_post_one_answer_and_one_409(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    card = _file(_state, "conv_a")
    path = f"/v1/ae/cards/{card['id']}/answer"
    world.post_delay = 0.05
    first = asyncio.create_task(client.post(path, json={"answer": "Yes"}, headers=BROWSER))
    await asyncio.wait_for(world.post_started.wait(), 5)
    # The second tap arrives while the first is posting, and again right after it settled.
    second = asyncio.create_task(client.post(path, json={"answer": "Yes"}, headers=BROWSER))
    await asyncio.sleep(0.2)
    third = await client.post(path, json={"answer": "Yes"}, headers=BROWSER)
    codes = sorted([(await first).status_code, (await second).status_code, third.status_code])
    assert codes == [200, 409, 409]
    assert len(world.posts) == 1
    assert len(router_module._card_locks) == 0


async def test_an_answer_that_waited_for_the_lock_rereads_the_settled_card(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The reported race: the second tap read the card open, then the first finished.
    world.add("conv_a")
    card = _file(_state, "conv_a")
    real = router_module._may_write_session

    async def slow(user: Any, session_id: str) -> bool:
        await asyncio.sleep(0.05)
        return await real(user, session_id)

    monkeypatch.setattr(router_module, "_may_write_session", slow)
    path = f"/v1/ae/cards/{card['id']}/answer"
    one = asyncio.create_task(client.post(path, json={"answer": "A"}, headers=BROWSER))
    await asyncio.sleep(0.01)
    two = asyncio.create_task(client.post(path, json={"answer": "B"}, headers=BROWSER))
    assert sorted([(await one).status_code, (await two).status_code]) == [200, 409]
    assert len(world.posts) == 1


async def test_close_and_answer_take_the_same_lock(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    card = _file(_state, "conv_a")
    world.post_delay = 0.05
    answering = asyncio.create_task(
        client.post(f"/v1/ae/cards/{card['id']}/answer", json={"answer": "Y"}, headers=BROWSER)
    )
    await asyncio.wait_for(world.post_started.wait(), 5)
    closing = await client.post(f"/v1/ae/sessions/conv_a/cards/{card['id']}/close")
    assert (await answering).status_code == 200
    assert closing.status_code == 409  # waited, then saw it answered
    assert cards.get_card(_state, card["id"])["closed_by"] is None


async def test_answering_or_closing_freezes_the_step_in_the_stored_record(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    pstate = progress.shared_state()
    answered = _file(_state, "conv_a")
    closed = _file(_state, "conv_a")
    post = progress.ProgressPost.model_validate(
        {
            "asks": [{"id": "a1", "title": "T"}],
            "checkpoints": [
                {
                    "id": "s1",
                    "ask": "a1",
                    "name": "One",
                    "kind": "wait",
                    "owner": "user",
                    "state": "needs_you",
                    "card_id": answered["id"],
                },
                {
                    "id": "s2",
                    "ask": "a1",
                    "name": "Two",
                    "kind": "wait",
                    "owner": "user",
                    "state": "needs_you",
                    "card_id": closed["id"],
                },
            ],
        }
    )
    progress.write_record(pstate, "conv_a", post, progress.Facts(), NOW)
    ok = await client.post(
        f"/v1/ae/cards/{answered['id']}/answer", json={"answer": "Y"}, headers=BROWSER
    )
    assert ok.status_code == 200
    gone = await client.post(f"/v1/ae/sessions/conv_a/cards/{closed['id']}/close")
    assert gone.status_code == 200
    stored = {c["id"]: c for c in progress.read_record(pstate, "conv_a")["checkpoints"]}
    assert stored["s1"]["state"] == "done" and stored["s2"]["state"] == "done"
    assert stored["s1"]["ended_at"] and stored["s2"]["ended_at"]


async def test_a_viewer_sees_no_card_they_cannot_answer(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_mine")
    world.add("conv_shared")  # the caller may open it, not write to it
    mine = _file(_state, "conv_mine", text="mine")
    theirs = _file(_state, "conv_shared", text="theirs")
    pstate = progress.shared_state()
    for sid in ("conv_mine", "conv_shared"):
        progress.write_record(
            pstate,
            sid,
            progress.ProgressPost.model_validate(
                {
                    "asks": [{"id": "a1", "title": "T"}],
                    "checkpoints": [_cp("s1", after=[])],
                }
            ),
            progress.Facts(),
            NOW,
        )
    world.owned = {"conv_mine"}
    _popup("conv_mine")
    _popup("conv_shared")
    data = (await client.get("/v1/ae/cards/waiting")).json()
    assert {i["id"] for i in data["items"] if i["kind"] == "decide"} == {mine["id"]}
    assert {i["session_id"] for i in data["items"]} == {"conv_mine"}
    assert data["total"] == 3  # the card, the step and the pop-up of the one chat
    # And the answer route agrees: a chat they cannot write to is a 404.
    refused = await client.post(
        f"/v1/ae/cards/{theirs['id']}/answer", json={"answer": "x"}, headers=BROWSER
    )
    assert refused.status_code == 404


async def test_a_failing_source_is_named_and_the_rest_still_list(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.add("conv_a")
    _file(_state, "conv_a", text="still here")

    async def down(request: Any, user: Any) -> Any:
        raise RuntimeError("admin check failed")

    async def stopped_down(user: Any) -> Any:
        raise RuntimeError("store down")

    monkeypatch.setattr(router_module, "_merge_items", down)
    monkeypatch.setattr(router_module, "_stopped_items", stopped_down)
    data = (await client.get("/v1/ae/cards/waiting")).json()
    assert [i["text"] for i in data["items"]] == ["still here"]
    assert data["degraded"] == ["merges", "stopped"]


async def test_a_failing_progress_read_degrades_steps_not_the_cards(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.add("conv_a")
    _file(_state, "conv_a", text="card")
    progress.write_record(
        progress.shared_state(),
        "conv_a",
        progress.ProgressPost.model_validate(
            {"asks": [{"id": "a1", "title": "T"}], "checkpoints": [_cp("s1", after=[])]}
        ),
        progress.Facts(),
        NOW,
    )

    async def boom(session_id: str, user: Any, **kw: Any) -> Any:
        raise RuntimeError("facts")

    monkeypatch.setattr(router_module, "_progress_view", boom)
    data = (await client.get("/v1/ae/cards/waiting")).json()
    assert [i["text"] for i in data["items"]] == ["card"]
    assert data["degraded"] == ["steps"]


async def test_a_stored_card_of_an_unknown_kind_sorts_last_and_breaks_nothing(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    _file(_state, "conv_a", kind="look", text="look")
    odd = _file(_state, "conv_a", kind="decide", text="odd")
    with _state.locked() as data:
        data["cards"][odd["id"]]["kind"] = "from_a_newer_server"
    _file(_state, "conv_a", kind="task", text="task")
    data = (await client.get("/v1/ae/cards/waiting")).json()
    assert [i["text"] for i in data["items"]] == ["task", "look", "odd"]
    assert data["degraded"] == []


async def test_a_card_with_pictures_is_filed_without_them_when_the_server_allows_none(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.add("conv_a")
    monkeypatch.delenv(cards.PICTURE_ROOT_ENV)
    body = {"kind": "look", "question": "Look?", "pictures": ["~/a.png"]}
    made = await client.post("/v1/ae/sessions/conv_a/cards", json=body)
    assert made.status_code == 200, made.text
    assert "AE_CARDS_PICTURE_ROOT" in made.json()["pictures_note"]
    assert cards.get_card(_state, made.json()["card_id"])["pictures"] == []
    # With a root set the same card keeps them, and a bad path is still a 422.
    monkeypatch.setenv(cards.PICTURE_ROOT_ENV, HOME)
    kept = await client.post("/v1/ae/sessions/conv_a/cards", json=body)
    assert "pictures_note" not in kept.json()
    assert cards.get_card(_state, kept.json()["card_id"])["pictures"] == [f"{HOME}/a.png"]
    bad = await client.post(
        "/v1/ae/sessions/conv_a/cards", json=body | {"pictures": ["/etc/passwd.png"]}
    )
    assert bad.status_code == 422


# ── a recommended choice and a picture per choice ───────────────────────────────────────────


def test_the_recommended_choice_and_choice_pictures_are_stored(_state: cards.CardsState) -> None:
    plain = _file(_state, choices=["A", "B"])
    assert plain["recommended"] is None and plain["choice_pictures"] == []
    card = _file(
        _state, choices=["A", "B"], recommended=0, choice_pictures=["~/a.png", f"{HOME}/b.webp"]
    )
    assert card["recommended"] == 0
    assert card["choice_pictures"] == [f"{HOME}/a.png", f"{HOME}/b.webp"]
    assert _file(_state, choices=["A", "B"], recommended=1)["recommended"] == 1
    assert _file(_state, choice_pictures=[])["choice_pictures"] == []


@pytest.mark.parametrize(
    ("fields", "says"),
    [
        ({"recommended": 0}, "recommended needs choices"),
        ({"choices": ["A", "B"], "recommended": 2}, "0 to 1"),
        ({"choices": ["A", "B"], "recommended": -1}, "0 to 1"),
        ({"choices": ["A", "B"], "recommended": True}, "index of one choice"),
        ({"choices": ["A", "B"], "recommended": "1"}, "index of one choice"),
        ({"choice_pictures": ["~/a.png"]}, "exactly one file path per choice"),
        ({"choices": ["A", "B"], "choice_pictures": ["~/a.png"]}, "per choice"),
        ({"choices": ["A"], "choice_pictures": ["~/a.png", "~/b.png"]}, "per choice"),
        ({"choices": ["A"], "choice_pictures": "~/a.png"}, "per choice"),
        ({"choices": ["A"], "pictures": ["~/a.png"], "choice_pictures": ["~/b.png"]}, "not both"),
        ({"choices": ["A", "B"], "choice_pictures": ["~/a.png", ""]}, "must be a file path"),
        ({"choices": ["A"], "choice_pictures": ["/etc/a.png"]}, "is outside"),
        ({"choices": ["A"], "choice_pictures": [f"{HOME}/../a.png"]}, "refuses"),
        ({"choices": ["A"], "choice_pictures": [f"{HOME}x/a.png"]}, "is outside"),
        ({"choices": ["A"], "choice_pictures": ["~/a.svg"]}, "must be one of"),
        ({"choices": ["A"], "choice_pictures": ["a.png"]}, "absolute path"),
    ],
)
def test_a_bad_recommendation_or_choice_picture_is_refused(
    _state: cards.CardsState, fields: dict[str, Any], says: str
) -> None:
    with pytest.raises(cards.CardInvalid, match=says):
        _file(_state, **fields)
    assert cards.open_cards(_state, NOW) == []


async def test_the_routes_file_and_list_the_recommendation_and_choice_pictures(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    body = {
        "kind": "look",
        "question": "Which?",
        "choices": ["A", "B"],
        "recommended": 1,
        "choice_pictures": ["~/a.png", "~/b.png"],
    }
    made = await client.post("/v1/ae/sessions/conv_a/cards", json=body)
    assert made.status_code == 200 and "pictures_note" not in made.json(), made.text
    [item] = (await client.get("/v1/ae/cards/waiting")).json()["items"]
    assert item["recommended"] == 1 and item["pictures"] == []
    # The same {path, session_id} shape as a card picture, in the order of the choices.
    assert item["choice_pictures"] == [
        {"path": f"{HOME}/a.png", "session_id": "conv_a"},
        {"path": f"{HOME}/b.png", "session_id": "conv_a"},
    ]
    for bad in (
        {"recommended": 2},
        {"recommended": True},
        {"recommended": "1"},
        {"choice_pictures": ["~/a.png", "/etc/passwd.png"]},
        {"pictures": ["~/c.png"]},
    ):
        answer = await client.post("/v1/ae/sessions/conv_a/cards", json=body | bad)
        assert answer.status_code == 422, (bad, answer.text)
    assert len(cards.open_cards(_state)) == 1


async def test_choice_pictures_are_dropped_with_the_note_when_pictures_are_off(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.add("conv_a")
    monkeypatch.delenv(cards.PICTURE_ROOT_ENV)
    body = {"kind": "look", "question": "Which?", "choices": ["A"], "recommended": 0}
    made = await client.post(
        "/v1/ae/sessions/conv_a/cards", json=body | {"choice_pictures": ["~/a.png"]}
    )
    assert made.status_code == 200, made.text
    assert "AE_CARDS_PICTURE_ROOT" in made.json()["pictures_note"]
    stored = cards.get_card(_state, made.json()["card_id"])
    assert stored["choice_pictures"] == [] and stored["recommended"] == 0


async def test_ask_later_sends_the_recommendation_and_choice_pictures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"card_id": "c" * 32, "asked_at": 1.0})

    args = {"choices": ["A"], "recommended": 0, "choice_pictures": ["~/a.png"]}
    await mcp_module.ask_later(_stub(handler), {"kind": "look", "question": "Which?", **args})
    # Index 0 is falsy and must still be sent.
    assert sent[0]["recommended"] == 0 and sent[0]["choice_pictures"] == ["~/a.png"]


def test_the_ask_later_schema_names_a_recommendation_and_never_assumes_one() -> None:
    [tool] = [t for t in mcp_module.TOOLS if t.name == "ask_later"]
    props = tool.inputSchema["properties"]
    assert props["recommended"]["type"] == "integer" and props["recommended"]["minimum"] == 0
    assert props["choice_pictures"]["maxItems"] == cards.MAX_CHOICES
    assert "first is yours" not in json.dumps(tool.inputSchema)
    assert "index of the choice you recommend, if any" in tool.description


# ── fix check, round 2 ───────────────────────────────────────────────────────────────────────


async def test_one_chats_failure_skips_that_chat_only(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for sid in ("conv_a", "conv_bad", "conv_down", "conv_c"):
        world.add(sid)
        _file(_state, sid, text=f"card {sid}")
        progress.write_record(
            progress.shared_state(),
            sid,
            progress.ProgressPost.model_validate(
                {"asks": [{"id": "a1", "title": "T"}], "checkpoints": [_cp("s1", after=[])]}
            ),
            progress.Facts(),
            NOW,
        )
    real_view = router_module._progress_view
    real_conv = router_module._conversation

    async def view(session_id: str, user: Any, **kw: Any) -> Any:
        if session_id == "conv_bad":
            raise RuntimeError("never reconciles")
        return await real_view(session_id, user, **kw)

    async def conv(session_id: str) -> Any:
        if session_id == "conv_down":
            raise RuntimeError("store hiccup")
        return await real_conv(session_id)

    monkeypatch.setattr(router_module, "_progress_view", view)
    monkeypatch.setattr(router_module, "_conversation", conv)
    for sid in ("conv_a", "conv_c"):
        _popup(sid, f"elicit_{sid}")
    data = (await client.get("/v1/ae/cards/waiting")).json()
    texts = sorted(i["text"] for i in data["items"])
    # conv_bad keeps its card (only its progress view fails); conv_down loses both.
    pop = "A pop-up is waiting"  # the live pop-ups list as prompts too (round 4)
    assert texts == [pop, pop, "Step s1", "Step s1", "card conv_a", "card conv_bad", "card conv_c"]
    assert {i["session_id"] for i in data["items"]} == {"conv_a", "conv_bad", "conv_c"}
    assert data["degraded"] == ["cards", "steps"]


async def test_ask_later_before_any_response_of_the_turn_jumps_to_the_user_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            items = [  # the new turn's user message is newest; the last turn's response is older
                {"type": "message", "id": "u2", "role": "user", "response_id": "r2"},
                {"type": "message", "id": "a1", "role": "assistant", "response_id": "r1"},
            ]
            return httpx.Response(200, json={"data": items})
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"card_id": "c" * 32})

    await mcp_module.ask_later(_stub(handler), {"kind": "task", "question": "Q"})
    assert sent[0]["message_id"] == "u2"


def test_a_frozen_step_stays_done_when_a_later_write_leaves_card_id_out(
    _state: cards.CardsState,
) -> None:
    card = _file(_state)
    pstate = progress.shared_state()
    progress.write_record(pstate, "conv_a", _step_post(card["id"]), progress.Facts(), NOW)
    cards.settle(_state, card["id"], answer="x", now=NOW + 60)
    progress.freeze_card_steps(pstate, "conv_a", card["id"], NOW + 60)
    later = NOW + cards.SETTLED_KEEP_S + 100  # the card record is gone
    omitted = progress.write_record(
        pstate, "conv_a", _step_post(None), _facts(_state, later), later
    )
    assert omitted["checkpoints"][0]["state"] == "done"
    assert omitted["checkpoints"][0]["card_id"] == card["id"]
    assert omitted["checkpoints"][0]["ended_at"] == NOW + 60
    # Omitted again, still done; a different card id reopens it.
    again = progress.write_record(pstate, "conv_a", _step_post(None), _facts(_state, later), later)
    assert again["checkpoints"][0]["state"] == "done"
    other = progress.write_record(
        pstate, "conv_a", _step_post("another"), _facts(_state, later), later
    )
    assert other["checkpoints"][0]["state"] == "needs_you"
    assert "stays done" in json.dumps(mcp_module.SET_PROGRESS_SCHEMA)


async def test_a_failed_freeze_after_a_posted_answer_is_still_a_200(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.add("conv_a")
    answered = _file(_state, "conv_a")
    closed = _file(_state, "conv_a")

    def boom(*a: Any, **k: Any) -> Any:
        raise OSError("progress file locked")

    monkeypatch.setattr(progress, "freeze_card_steps", boom)
    ok = await client.post(
        f"/v1/ae/cards/{answered['id']}/answer", json={"answer": "Yes"}, headers=BROWSER
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["recorded"] is True and "next progress read" in ok.json()["progress_note"]
    assert len(world.posts) == 1
    assert cards.get_card(_state, answered["id"])["answer"] == "Yes"
    shut = await client.post(f"/v1/ae/sessions/conv_a/cards/{closed['id']}/close")
    assert shut.status_code == 200 and "progress_note" in shut.json()
    assert cards.get_card(_state, closed["id"])["closed_by"] == "agent"


async def test_a_progress_read_retries_a_failed_freeze_before_the_card_is_purged(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.add("conv_a")
    card = _file(_state, "conv_a")
    pstate = progress.shared_state()
    progress.write_record(pstate, "conv_a", _step_post(card["id"]), progress.Facts(), NOW)
    real = progress.freeze_card_steps

    def boom(*a: Any, **k: Any) -> Any:
        raise OSError("locked")

    monkeypatch.setattr(progress, "freeze_card_steps", boom)
    ok = await client.post(
        f"/v1/ae/cards/{card['id']}/answer", json={"answer": "Y"}, headers=BROWSER
    )
    assert ok.json()["progress_note"]
    assert progress.read_record(pstate, "conv_a")["checkpoints"][0]["state"] != "done"
    monkeypatch.setattr(progress, "freeze_card_steps", real)
    await client.get("/v1/ae/sessions/conv_a/progress")  # one progress read saves the tick
    assert progress.read_record(pstate, "conv_a")["checkpoints"][0]["state"] == "done"
    later = time.time() + cards.SETTLED_KEEP_S + 100  # the card is purged
    gone = progress.write_record(
        pstate, "conv_a", _step_post(card["id"]), _facts(_state, later), later
    )
    assert gone["checkpoints"][0]["state"] == "done"


async def test_a_chat_that_failed_for_cards_also_degrades_its_steps(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.add("conv_a")
    _file(_state, "conv_a")
    progress.write_record(
        progress.shared_state(),
        "conv_a",
        progress.ProgressPost.model_validate(
            {"asks": [{"id": "a1", "title": "T"}], "checkpoints": [_cp("s1", after=[])]}
        ),
        progress.Facts(),
        NOW,
    )

    async def conv(session_id: str) -> Any:
        raise RuntimeError("store hiccup")

    monkeypatch.setattr(router_module, "_conversation", conv)
    data = (await client.get("/v1/ae/cards/waiting")).json()
    assert data["items"] == [] and data["degraded"] == ["cards", "steps"]


# ── no step is on the user without a real question (2026-12-10) ───────────────────────────────


def _post(*steps: dict[str, Any]) -> progress.ProgressPost:
    return progress.ProgressPost.model_validate(
        {"asks": [{"id": "a1", "title": "T"}], "checkpoints": list(steps)}
    )


def _write(
    steps: list[dict[str, Any]], now: float = NOW, sid: str = "conv_a"
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The record a write stores and the view it answers, with the chat's questions as now."""
    facts = progress.Facts(questions=progress.open_questions(sid))
    record = progress.write_record(progress.shared_state(), sid, _post(*steps), facts, now)
    return record, progress.reconcile(record, facts, now)


def _rows(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {cp["id"]: cp for ask in view["asks"] for cp in ask["checkpoints"]}


def test_a_user_step_with_no_question_counts_and_draws_as_waiting() -> None:
    _, view = _write(
        [
            _cp("flag", after=[]),
            _cp("mine", state="running", after=[]),
            _cp("lead", owner="lead", after=[]),  # needs_you on a lead step is the user's too
        ]
    )
    counts = view["counts"]
    assert (counts["on_you"], counts["on_you_now"], counts["waiting"]) == (0, 0, 3)
    assert counts["running"] == 0 and view["on_you_after"] == 0
    assert view["asks"][0]["waits_on_you"] is False
    for row in _rows(view).values():
        assert row["state"] == "next" and row["unasked"] is True
        assert row["waiting_since"] is None
    assert progress.actionable_user_steps(view) == []


def test_an_open_card_or_a_popup_puts_the_step_on_the_user(_state: cards.CardsState) -> None:
    card = _file(_state, "conv_a", now=NOW)
    other = _file(_state, "conv_b", now=NOW)
    steps = [
        _cp("asked", card_id=card["id"], after=[]),
        _cp("elsewhere", card_id=other["id"], after=[]),  # another chat's card ties nothing
        _cp("typo", card_id="nope", after=[]),
        _cp("later", card_id=card["id"], after=["asked"]),
    ]
    _, view = _write(steps)
    assert (view["counts"]["on_you"], view["counts"]["waiting"]) == (1, 3)
    rows = _rows(view)
    assert rows["asked"]["state"] == "needs_you" and "unasked" not in rows["asked"]
    assert rows["elsewhere"]["unasked"] is True and rows["typo"]["unasked"] is True
    # "Then N wait on you" follows the same rule: the step with the card and the one after it
    # are not both reached (the second waits on the first), and the cardless two never count.
    assert view["on_you_after"] == 1
    _popup("conv_a")
    _, view = _write(steps)
    assert view["counts"]["on_you"] == 3 and view["on_you_after"] == 3
    assert not any("unasked" in row for row in _rows(view).values())
    pending_elicitations.resolve("conv_a", "elicit_1")
    _, view = _write(steps)
    assert view["counts"]["on_you"] == 1


def test_a_card_whose_answer_is_queued_is_no_longer_on_the_user(_state: cards.CardsState) -> None:
    """The owner answered while the chat was busy: the card stays open until the batch posts, but
    its step stops reading "1 on you" (2026-12-15); Undo puts it back."""
    card = _file(_state, "conv_a", now=NOW)
    other = _file(_state, "conv_a", now=NOW)
    steps = [
        _cp("asked", card_id=card["id"], after=[]),
        _cp("other", card_id=other["id"], after=[]),
    ]
    _, view = _write(steps)
    assert view["counts"]["on_you"] == 2
    entry, _ = answer_queue.enqueue(
        _state, session_id="conv_a", item_id=card["id"], kind="answer", line="Ship all", now=NOW
    )
    _, view = _write(steps)
    assert (view["counts"]["on_you"], view["counts"]["waiting"]) == (1, 1)
    # Asked and answered, not unasked: the chat is never told to file the question again.
    assert "unasked" not in _rows(view)["asked"] and _rows(view)["asked"]["queued"] is True
    assert _rows(view)["asked"]["state"] == "next" and view["on_you_after"] == 1
    record, _ = _write(steps)
    assert not any(cp.get("noted") for cp in record["checkpoints"])
    answer_queue.undo(_state, entry["id"])
    _, view = _write(steps)
    assert view["counts"]["on_you"] == 2


def test_a_merge_wait_stays_on_the_user_with_no_card() -> None:
    _, view = _write([_cp("merge", owner="pr:o/r#7", state="next", after=[])])
    assert view["counts"]["on_you"] == 1 and view["on_you_after"] == 1
    assert "unasked" not in _rows(view)["merge"]


def test_unreadable_questions_count_every_user_step(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any, **_kw: Any) -> Any:
        raise OSError("disk")

    monkeypatch.setattr(cards, "open_cards", broken)
    assert progress.open_questions("conv_a") is None
    _, view = _write([_cp("s1", after=[])])
    assert view["counts"]["on_you"] == 1


def test_a_blocked_childs_step_stays_on_the_user_and_is_never_named() -> None:
    child = progress.Child(
        id="conv_kid",
        title="Kid",
        status=labels.BLOCKED,
        busy=False,
        archived=False,
        created_at=NOW,
        updated_at=NOW,
        count=None,
    )
    facts = progress.Facts(children={"conv_kid": child}, questions=progress.Questions())
    post = _post(
        _cp("kid", owner="session:conv_kid", kind="build", state="running", after=[]),
        _cp("helper", owner="agent:Helper", kind="build", after=[]),
        _cp("mine", owner="lead", after=[]),  # the lead's own needs_you does need a question
    )
    record = progress.write_record(progress.shared_state(), "conv_a", post, facts, NOW)
    view = progress.reconcile(record, facts, NOW)
    rows = _rows(view)
    for cid in ("kid", "helper"):
        assert rows[cid]["state"] == "needs_you" and "unasked" not in rows[cid]
    assert rows["mine"]["unasked"] is True
    assert view["counts"]["on_you"] == 2
    assert record["ask_for"] == [("mine", "Step mine")]
    assert progress.reconcile(None, facts, NOW)["rows"][0]["state"] == "needs_you"


def test_the_write_names_each_step_with_no_question_once() -> None:
    build = _cp("build", kind="build", owner="lead", state="running", after=[])
    ready, behind = _cp("ready", after=[]), _cp("behind", after=["build"])
    parked = _cp("parked", state="parked", after=[])
    record, _ = _write([build, ready, behind, parked])
    # The one behind open work is named now: the lead may never write again.
    assert record["ask_for"] == [("ready", "Step ready"), ("behind", "Step behind")]
    note = progress.question_note(record["ask_for"])
    assert "behind (Step behind)" in note and "ask_later" in note and "card_id" in note
    record, _ = _write([build | {"state": "done"}, ready, behind, parked], NOW + 60)
    assert record["ask_for"] == []  # said once
    stored = progress.read_record(progress.shared_state(), "conv_a")
    assert "ask_for" not in stored


def test_a_named_step_finished_left_out_and_written_back_is_not_named_again() -> None:
    step = _cp("s1", after=[])
    record, _ = _write([step])
    assert record["ask_for"] == [("s1", "Step s1")]
    _write([step | {"state": "done"}], NOW + 60)
    _write([_cp("other", owner="lead", kind="build", state="running", after=[])], NOW + 120)
    record, _ = _write([step], NOW + 180)
    assert record["ask_for"] == []


def test_a_card_file_that_cannot_be_read_counts_every_user_step(
    _state: cards.CardsState, monkeypatch: pytest.MonkeyPatch
) -> None:
    card = _file(_state, "conv_a", now=NOW)
    real = Path.read_text

    def denied(self: Path, *args: Any, **kw: Any) -> str:
        if self == _state.path:
            raise PermissionError("denied")
        return real(self, *args, **kw)

    cards.reset_shared()  # nothing held in memory: the read swallows the error and finds none
    monkeypatch.setattr(Path, "read_text", denied)
    assert progress.open_questions("conv_a") is None
    record, view = _write([_cp("s1", card_id=card["id"], after=[])])
    assert view["counts"]["on_you"] == 1 and record["ask_for"] == []
    monkeypatch.setattr(Path, "read_text", real)
    assert progress.open_questions("conv_a") is not None  # the next good read clears it


def test_waits_on_user_follows_the_same_rule() -> None:
    build = _cp("build", kind="build", owner="lead", state="running", after=[], size_min=30)
    steps = [build, _cp("s1", after=["build"])]
    _, view = _write(steps)
    assert view["counts"]["on_you"] == 0
    assert view["waits_on_user"] is False and view["finish_at"] is None
    assert view["finish_unknown"] is False
    _popup("conv_a")
    _, view = _write(steps)
    assert view["waits_on_user"] is True and view["finish_at"] == NOW + 30 * 60


def test_the_finish_waits_for_the_asked_step_not_a_sooner_unasked_one(
    _state: cards.CardsState,
) -> None:
    card = _file(_state, "conv_a", now=NOW)

    def build(cid: str, minutes: int) -> dict[str, Any]:
        owner = f"agent:{cid}"  # helpers run side by side
        return _cp(cid, kind="build", owner=owner, state="running", after=[], size_min=minutes)

    steps = [
        build("a", 10),
        _cp("s1", after=["a"]),  # reached first, nothing asked
        build("b", 30),
        _cp("s2", after=["b"], card_id=card["id"]),
    ]
    _, view = _write(steps)
    assert view["waits_on_user"] is True and view["finish_at"] == NOW + 30 * 60
    # An unmeasured step reached before the asked one still leaves the finish unknown.
    unmeasured = _cp("u", owner="agent:u", state="next", after=["c"])
    _, view = _write([*steps, build("c", 20), unmeasured])
    assert view["finish_at"] is None and view["finish_unknown"] is True
    assert view["waits_on_user"] is False


def test_the_size_cap_leaves_out_the_servers_own_marks(monkeypatch: pytest.MonkeyPatch) -> None:
    steps = [_cp(f"s{i}", after=[]) for i in range(5)]
    record, _ = _write(steps)
    assert all("waiting_at" in c and c["noted"] for c in record["checkpoints"])
    unstored = ("ask_for", "auto_placed", "pr_note", "chain_note", "finished", "machine_log")
    sent = {k: v for k, v in record.items() if k not in unstored}
    sent["checkpoints"] = [
        {k: v for k, v in c.items() if k not in ("waiting_at", "noted", "listed_at")}
        for c in record["checkpoints"]
    ]
    size = len(json.dumps(sent, separators=(",", ":")).encode())
    monkeypatch.setattr(progress, "MAX_RECORD_BYTES", size)
    _write(steps)
    monkeypatch.setattr(progress, "MAX_RECORD_BYTES", size - 1)
    with pytest.raises(progress.RecordTooLarge):
        _write(steps)


def test_waiting_since_is_the_steps_own_time_not_its_asks(_state: cards.CardsState) -> None:
    build = _cp("build", kind="build", owner="lead", state="running", after=[])
    _write([build])  # the ask starts at NOW
    _popup("conv_a")
    _, view = _write([build, _cp("late", after=[])], NOW + 900)
    assert _rows(view)["late"]["waiting_since"] == NOW + 900
    _, view = _write([build, _cp("late", after=[])], NOW + 1800)
    assert _rows(view)["late"]["waiting_since"] == NOW + 900  # a later write keeps it
    assert progress.actionable_user_steps(view)[0]["at"] == NOW + 900
    # With a card, the step has waited since the question was asked.
    card = _file(_state, "conv_a", now=NOW + 2000)
    _, view = _write([build, _cp("late", card_id=card["id"], after=[])], NOW + 2400)
    assert _rows(view)["late"]["waiting_since"] == NOW + 2000
    # A step behind work waits from the end of that work, not from when it was listed.
    after = _cp("late", after=["build"])
    _, view = _write([build | {"state": "done"}, after], NOW + 3000)
    assert _rows(view)["late"]["waiting_since"] == NOW + 3000


async def test_the_progress_routes_apply_the_rule_and_answer_the_note(
    client: httpx.AsyncClient, world: _World
) -> None:
    world.add("conv_a")
    body = {"asks": [{"id": "a1", "title": "T"}], "checkpoints": [_cp("s1", after=[])]}
    first = (await client.post("/v1/ae/sessions/conv_a/progress", json=body)).json()
    assert first["counts"]["on_you"] == 0
    assert "s1 (Step s1)" in first["question_note"]
    again = (await client.post("/v1/ae/sessions/conv_a/progress", json=body)).json()
    assert "question_note" not in again
    filed = await client.post(
        "/v1/ae/sessions/conv_a/cards", json={"kind": "task", "question": "Sign in"}
    )
    body["checkpoints"] = [_cp("s1", after=[], card_id=filed.json()["card_id"])]
    await client.post("/v1/ae/sessions/conv_a/progress", json=body)
    view = (await client.get("/v1/ae/sessions/conv_a/progress")).json()
    assert view["counts"]["on_you"] == 1 and "question_note" not in view
    # Closed: the step ticks done. A pop-up read is never held with the other facts.
    await client.post(f"/v1/ae/sessions/conv_a/cards/{filed.json()['card_id']}/close")
    body["checkpoints"].append(_cp("s2", after=[]))
    await client.post("/v1/ae/sessions/conv_a/progress", json=body)
    assert (await client.get("/v1/ae/sessions/conv_a/progress")).json()["counts"]["on_you"] == 0
    _popup("conv_a")
    # A pop-up opens on the event stream, not through a write request: the counts cache
    # (two seconds) is cleared as a write would, so this read sees it.
    router_module._waiting_cache.clear()
    # The pop-up is its own list item (round 4 S1.7), beside the step it is behind.
    assert (await client.get("/v1/ae/sessions/conv_a/progress")).json()["counts"]["on_you"] == 2


async def test_set_progress_passes_the_note_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_module, "_caller_session", lambda: "conv_a")

    class Client:
        async def call(self, *_args: Any, **_kw: Any) -> tuple[int, dict[str, Any]]:
            return 200, {"has_record": True, "question_note": "file it", "asks": []}

    answer = await mcp_module.set_progress(Client(), {"asks": [], "checkpoints": []})
    assert answer["question_note"] == "file it"


async def test_the_waiting_list_keeps_its_steps_when_the_cards_cannot_be_read(
    client: httpx.AsyncClient, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.add("conv_a")
    body = {"asks": [{"id": "a1", "title": "T"}], "checkpoints": [_cp("s1", after=[])]}
    await client.post("/v1/ae/sessions/conv_a/progress", json=body)

    def broken(*_args: Any, **_kw: Any) -> Any:
        raise OSError("disk")

    monkeypatch.setattr(cards, "open_cards", broken)
    view = (await client.get("/v1/ae/sessions/conv_a/progress")).json()
    assert view["counts"]["on_you"] == 1
    data = (await client.get("/v1/ae/cards/waiting")).json()
    assert [i["text"] for i in data["items"] if i["id"].startswith("step:")] == ["Step s1"]
    assert "cards" in data["degraded"]


# ── choice details, explain, dismiss, ticks and the nudge (2026-12-10) ───────────────────────


def _steps(name: str = "Sign in on the phone", state: str = "needs_you") -> progress.ProgressPost:
    return progress.ProgressPost.model_validate(
        {
            "asks": [{"id": "a1", "title": "T"}],
            "checkpoints": [
                {
                    "id": "c1",
                    "ask": "a1",
                    "name": name,
                    "kind": "wait",
                    "owner": "user",
                    "state": state,
                }
            ],
        }
    )


def _put(post: progress.ProgressPost, sid: str = "conv_a") -> None:
    progress.write_record(progress.shared_state(), sid, post, progress.Facts(), NOW)


def _stored(sid: str = "conv_a") -> str:
    step, _ = progress.find_step(progress.shared_state(), sid, "c1")
    return step["state"]


def test_a_card_stored_before_the_new_fields_loads_and_lists(_state: cards.CardsState) -> None:
    card = _file(_state, choices=["Go", "Stop"])
    with _state.locked() as data:
        for key in (
            "choice_details",
            "more",
            "page",
            "tag",
            "recommended",
            "choice_pictures",
            "multi_select",
        ):
            del data["cards"][card["id"]][key]
    old = cards.open_cards(_state, NOW)[0]
    item = router_module._card_item(
        old, SimpleNamespace(id="conv_a", title="A", task_summary=None, labels={})
    )
    router_module._complete_item(item)
    assert item["choices"] == ["Go", "Stop"] and item["choice_details"] == ["", ""]
    assert item["more"] is None and item["tag"] is None and item["explain_asked"] is False
    assert item["recommended"] is None and item["choice_pictures"] == []
    assert item["multi_select"] is False


def test_the_new_card_fields_are_stored_and_checked(_state: cards.CardsState) -> None:
    card = _file(
        _state,
        kind="vote",
        choices=["A", "B"],
        choice_details=["  ships   it ", ""],
        more=" line one\nline two ",
        page="~/votes/follow.html",
        tag="follow-page",
    )
    assert card["choice_details"] == ["ships it", ""]
    assert card["more"] == "line one\nline two"
    assert card["page"] == f"{HOME}/votes/follow.html" and card["tag"] == "follow-page"
    assert _file(_state, kind="run", more="x" * cards.MORE_MAX)["kind"] == "run"
    for bad in (
        {"choices": ["A", "B"], "choice_details": ["one"]},
        {"choices": ["A"], "choice_details": ["x" * (cards.DETAIL_MAX + 1)]},
        {"more": "x" * (cards.MORE_MAX + 1)},
        {"page": f"{HOME}/a.png"},
        {"page": "/elsewhere/a.html"},
        {"tag": "No Spaces"},
        {"tag": "ab"},
    ):
        with pytest.raises(cards.CardInvalid):
            _file(_state, **bad)


@pytest.mark.parametrize("route", ["explain", "dismiss", "step"])
async def test_each_write_route_has_the_answer_routes_guards(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState, route: str
) -> None:
    world.add("conv_a")
    world.add("conv_park", labels={labels.STATUS: labels.PARKED})

    def target(sid: str) -> tuple[str, dict[str, Any]]:
        if route == "step":
            _put(_steps(), sid)
            body = {"session_id": sid, "step_id": "c1", "reason": "not_needed"}
            return "/v1/ae/steps/dismiss", body
        card = _file(_state, sid)
        body = {"reason": "not_needed"} if route == "dismiss" else {}
        return f"/v1/ae/cards/{card['id']}/{route}", body

    path, body = target("conv_a")
    for headers in ({}, {**BROWSER, "Authorization": "Bearer agent-token"}):
        assert (await client.post(path, json=body, headers=headers)).status_code == 403
    cross = BROWSER | {"Origin": "https://elsewhere.test"}
    assert (await client.post(path, json=body, headers=cross)).status_code == 403
    plain = await client.post(path, content="x", headers=BROWSER | {"Content-Type": "text/plain"})
    assert plain.status_code in (400, 415, 422)
    world.owned = set()
    assert (await client.post(path, json=body, headers=BROWSER)).status_code == 404
    world.owned = None
    parked_path, parked_body = target("conv_park")
    taken = await client.post(parked_path, json=parked_body, headers=BROWSER)
    assert taken.status_code == 200, taken.text  # the owner's own act reaches a parked chat
    world.add("conv_arch", archived=True)
    shut_path, shut_body = target("conv_arch")
    shut = await client.post(shut_path, json=shut_body, headers=BROWSER)
    assert shut.status_code == 409 and "is archived" in shut.text

    first = await client.post(path, json=body, headers=BROWSER)
    again = await client.post(path, json=body, headers=BROWSER)
    assert first.status_code == 200, first.text
    assert again.status_code == 200 and again.json()["message"] == first.json()["message"]
    assert first.json()["ok"] is True
    assert world.posts == []  # the routes record; the page sends


async def test_explain_stamps_the_card_and_a_settled_one_is_409(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    card = _file(_state, text='Use "fast"?')
    path = f"/v1/ae/cards/{card['id']}/explain"
    got = (await client.post(path, json={}, headers=BROWSER)).json()
    assert got["message"] == (
        'Explain more about your question "Use \\"fast\\"?": the user asked from the card. '
        "File it again with ask_later with more words, then close this one with close_card. "
        f"[card {card['id']}]"
    )
    assert cards.get_card(_state, card["id"])["explain_asked_at"] is not None
    cards.settle(_state, card["id"], closed_by="agent")
    assert (await client.post(path, json={}, headers=BROWSER)).status_code == 409


async def test_dismiss_records_the_reason_and_another_one_is_409(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    card = _file(_state)
    path = f"/v1/ae/cards/{card['id']}/dismiss"
    got = await client.post(path, json={"reason": "wrong_ask"}, headers=BROWSER)
    assert got.json()["message"] == (
        f'The user cleared your question "Ship it?": the ask was wrong. [card {card["id"]}]'
    )
    stored = cards.get_card(_state, card["id"])
    assert stored["closed_by"] == "user" and stored["dismiss_reason"] == "wrong_ask"
    other = await client.post(path, json={"reason": "not_needed"}, headers=BROWSER)
    assert other.status_code == 409
    bad = await client.post(path, json={"reason": "bored"}, headers=BROWSER)
    assert bad.status_code == 422


async def test_a_client_delivered_answer_posts_nothing_and_repeats(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    card = _file(_state)
    path = f"/v1/ae/cards/{card['id']}/answer"
    body = {"answer": "Yes", "deliver": "client"}
    line = f'Answer to your question "Ship it?": Yes [card {card["id"]}]'
    for _ in range(2):
        got = await client.post(path, json=body, headers=BROWSER)
        assert got.status_code == 200 and got.json()["message"] == line, got.text
    assert world.posts == []
    other = await client.post(path, json=body | {"answer": "No"}, headers=BROWSER)
    assert other.status_code == 409
    late = await client.post(path, json={"answer": "Yes"}, headers=BROWSER)
    assert late.status_code == 409 and late.json()["error"]["settled"] is True


async def test_a_dismissed_step_stays_out_until_its_name_changes(
    client: httpx.AsyncClient, world: _World
) -> None:
    world.add("conv_a")
    _put(_steps())
    body = {"session_id": "conv_a", "step_id": "c1", "reason": "already_done"}
    got = await client.post("/v1/ae/steps/dismiss", json=body, headers=BROWSER)
    assert got.json()["message"] == (
        'The user cleared the step "Sign in on the phone": already done. '
        "Mark it done or dropped in set_progress. [step c1]"
    )
    assert (await client.get("/v1/ae/cards/waiting")).json()["items"] == []
    for _ in range(2):  # the chat writes it back as before
        _put(_steps())
        assert _stored() == "dropped"
    _put(_steps(state="done"))
    assert _stored() == "done"
    _put(_steps())
    assert _stored() == "dropped"
    _put(_steps("Sign in on the desktop"))
    assert _stored() == "needs_you"
    missing = await client.post(
        "/v1/ae/steps/dismiss", json=body | {"step_id": "nope"}, headers=BROWSER
    )
    assert missing.status_code == 404
    _put(_steps("Sign in on the desktop", state="done"))
    late = await client.post("/v1/ae/steps/dismiss", json=body, headers=BROWSER)
    assert late.status_code == 409


async def test_ticks_match_the_exact_marker_in_the_same_chat_and_stopped_chats_lead(
    client: httpx.AsyncClient,
    world: _World,
    _state: cards.CardsState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.add("conv_a")
    world.add("conv_b", live_status="failed")
    answered = _file(_state, "conv_a", text="answered", now=None)
    asked = _file(_state, "conv_a", text="only explained", now=None)
    vote = _file(_state, "conv_a", kind="vote", text="vote", tag="follow-page", now=None)
    other = _file(_state, "conv_b", text="other chat", now=None)
    later = answered["asked_at"] + 5
    said = {
        "conv_a": [
            (later, f"Yes [card {answered['id']}]"),
            (later, cards.explain_text(asked)),
            (later, "Option B [vote follow-page]"),
            (later, f"Yes [card {other['id']}]"),  # said in the wrong chat
        ],
        "conv_b": [(later, f"Yes [card {other['id'][:-1]}]")],
    }
    monkeypatch.setattr(router_module, "_delivered_texts", lambda sid, since: said[sid])
    body = (await client.get("/v1/ae/cards/waiting")).json()
    items = body["items"]
    assert items[0]["id"] == other["id"] and items[0]["session_stopped"] is True
    # An answer the chat already holds is on no one: only the asked card still counts there.
    assert body["counts_by_session"]["conv_a"] == 1
    ticks = {i["id"]: i["answered_pending"] for i in items}
    assert ticks == {
        answered["id"]: True,
        vote["id"]: True,
        asked["id"]: False,
        other["id"]: False,
    }


def test_delivered_texts_keeps_the_whole_text_and_skips_older_and_injected() -> None:
    def item(at: int, text: str, **kw: Any) -> Any:
        data = SimpleNamespace(role="user", content=[{"type": "input_text", "text": text}], **kw)
        return SimpleNamespace(id=str(at), created_at=at, data=data)

    long = "x" * 200 + " [step c1]"
    page = SimpleNamespace(
        data=[item(30, long), item(20, "note", is_meta=True), item(5, "old [step c1]")],
        has_more=False,
        last_id=None,
    )
    store = SimpleNamespace(list_items=lambda *a, **k: page)
    assert progress.delivered_texts(store, "conv_a", 10.5) == [(30.0, long)]


async def test_the_nudge_goes_once_a_day_per_chat_and_survives_a_restart(
    _state: cards.CardsState,
) -> None:
    _put(_steps())
    conv = SimpleNamespace(
        id="conv_a", labels={}, archived=False, live_status=None, updated_at=0, created_at=0
    )
    chats = SimpleNamespace(get_conversation=lambda sid: conv)
    found = [{"id": "c1", "name": "Sign in", "at": 0.0}]
    sent: list[str] = []

    async def steps(session_id: str) -> list[dict[str, Any]]:
        return list(found)

    async def post(session_id: str, text: str) -> str:
        sent.append(text)
        return "posted"

    async def run(at: float) -> None:
        cards.reset_shared()  # a restart: only the file carries the stamps
        await waiting_nudge.sweep(chats=chats, steps=steps, post=post, clock=lambda: at)

    await run(NOW)  # first seen: the clock starts here, whatever the step's own age
    await run(NOW + waiting_nudge.STALE_S - 1)
    assert sent == []
    conv.live_status = "failed"
    await run(NOW + waiting_nudge.STALE_S)
    assert sent == []  # never to a stopped chat
    conv.live_status = None
    await run(NOW + waiting_nudge.STALE_S + 1)  # awake again: the day starts over
    assert sent == []
    day = NOW + 2 * waiting_nudge.STALE_S + 1
    await run(day)
    assert len(sent) == 1 and "(step id c1)" in sent[0] and "[step" not in sent[0]
    found.append({"id": "c2", "name": "Test it", "at": 0.0})
    await run(day + 10)
    await run(day + waiting_nudge.CHAT_GAP_S - 1)
    assert len(sent) == 1  # one a day
    await run(day + 10 + waiting_nudge.STALE_S)
    assert len(sent) == 2 and '"Test it"' in sent[1] and '"Sign in"' not in sent[1]


async def test_a_step_renamed_during_a_dismiss_is_left_alone(
    client: httpx.AsyncClient, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.add("conv_a")
    _put(_steps())
    real = progress.find_step

    def find_then_rename(*args: Any) -> Any:
        found = real(*args)
        _put(_steps("Sign in on the desktop"))
        return found

    monkeypatch.setattr(progress, "find_step", find_then_rename)
    body = {"session_id": "conv_a", "step_id": "c1", "reason": "not_needed"}
    got = await client.post("/v1/ae/steps/dismiss", json=body, headers=BROWSER)
    assert got.status_code == 409
    assert real(progress.shared_state(), "conv_a", "c1")[1] is None
    assert _stored() == "needs_you"


def test_an_answer_to_the_old_name_does_not_tick_a_renamed_step() -> None:
    def write(name: str, at: float) -> None:
        progress.write_record(
            progress.shared_state(), "conv_a", _steps(name), progress.Facts(), at
        )

    def since() -> float:
        step, _ = progress.find_step(progress.shared_state(), "conv_a", "c1")
        return step["waiting_at"]

    answers = [(1010.0, "Done: Sign in. [step c1]")]
    write("Sign in", 1000)
    assert progress.answered_by(answers, ["[step c1]"], since())
    assert progress.dismiss_step(
        progress.shared_state(), "conv_a", "c1", "Sign in", "not_needed", 1020
    )
    write("Test the build", 1100)
    assert not progress.answered_by(answers, ["[step c1]"], since())
    answers.append((1110.0, "Done: Test the build. [step c1]"))
    assert progress.answered_by(answers, ["[step c1]"], since())


@pytest.mark.parametrize(
    ("text", "since", "ticks"),
    [
        ("Done. [step c1]  \n", 10.0, True),
        ("What does [step c1] mean?", 10.0, False),
        ("Done. [step c1]", 0.0, False),
        (f"{cards.NOTE_LEAD}quoted back [step c1]", 10.0, False),
    ],
)
def test_only_a_closing_marker_after_a_known_time_is_an_answer(
    text: str, since: float, ticks: bool
) -> None:
    assert progress.answered_by([(20.0, text)], ["[step c1]"], since) is ticks


async def test_a_step_with_no_waiting_time_is_never_ticked_or_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads: list[str] = []
    monkeypatch.setattr(router_module, "_delivered_texts", lambda sid, since: reads.append(sid))
    item = {"kind": "task", "step_id": "c1", "session_id": "conv_a", "asked_at": 0.0}
    item |= {"id": "conv_a:c1", "choices": []}
    conv = SimpleNamespace(id="conv_a", labels={}, live_status=None, updated_at=0, created_at=0)
    await router_module._mark_items([item], {"conv_a": conv})
    assert item["answered_pending"] is False and reads == []


class _Nudge:
    """One chat with one step, swept at a chosen time."""

    def __init__(self) -> None:
        _put(_steps())
        self.conv: Any = SimpleNamespace(
            id="conv_a", labels={}, archived=False, live_status=None, updated_at=0, created_at=0
        )
        self.sent: list[str] = []
        self.during: Any = None

    async def run(self, at: float) -> None:
        async def steps(session_id: str) -> list[dict[str, Any]]:
            if self.during:
                self.during()
            return [{"id": "c1", "name": "Sign in", "at": 1.0}]

        async def post(session_id: str, text: str) -> str:
            self.sent.append(text)
            return "posted"

        chats = SimpleNamespace(get_conversation=lambda sid: self.conv)
        await waiting_nudge.sweep(chats=chats, steps=steps, post=post, clock=lambda: at)


async def test_a_chat_that_stops_during_the_reads_gets_no_nudge() -> None:
    chat = _Nudge()
    await chat.run(NOW)
    chat.during = lambda: setattr(chat.conv, "live_status", "failed")
    await chat.run(NOW + waiting_nudge.STALE_S)
    assert chat.sent == []


async def test_a_chat_that_no_longer_exists_loses_its_stamps(_state: cards.CardsState) -> None:
    chat = _Nudge()
    await chat.run(NOW)
    chat.conv = None
    await chat.run(NOW + 1)
    with _state.locked() as data:
        assert data["nudges"] == {}


@pytest.mark.parametrize(
    ("key", "quiet", "awake"),
    [("labels", {labels.STATUS: labels.PARKED}, {}), ("live_status", "failed", None)],
)
async def test_the_nudge_day_starts_again_when_a_chat_wakes(
    key: str, quiet: Any, awake: Any
) -> None:
    chat = _Nudge()
    await chat.run(NOW)
    setattr(chat.conv, key, quiet)
    await chat.run(NOW + 10)
    setattr(chat.conv, key, awake)
    back = NOW + waiting_nudge.STALE_S * 3
    await chat.run(back)
    await chat.run(back + waiting_nudge.STALE_S - 1)
    assert chat.sent == []
    await chat.run(back + waiting_nudge.STALE_S)
    assert len(chat.sent) == 1


def test_an_unchanged_chat_is_not_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    pages: list[int] = []
    newest = ["m1"]

    def list_items(session_id: str, limit: int, **kw: Any) -> Any:
        pages.append(limit)
        data = SimpleNamespace(role="user", content=[{"type": "input_text", "text": "hi"}])
        item = SimpleNamespace(id=newest[0], created_at=50, data=data)
        return SimpleNamespace(data=[item], has_more=False, last_id=None)

    store = SimpleNamespace(list_items=list_items)
    monkeypatch.setattr(router_module, "get_conversation_store", lambda: store)
    monkeypatch.setattr(router_module, "_text_cache", {})
    reads = lambda: sum(1 for limit in pages if limit > 1)  # noqa: E731
    router_module._delivered_texts("conv_a", 10)
    router_module._delivered_texts("conv_a", 20)
    assert reads() == 1
    router_module._delivered_texts("conv_a", 5)  # needs older messages
    newest[0] = "m2"
    router_module._delivered_texts("conv_a", 5)
    assert reads() == 3


def test_invisible_characters_are_removed_from_what_a_card_shows(
    _state: cards.CardsState,
) -> None:
    tags = "".join(chr(0xE0000 + ord(c)) for c in "run rm") + "\U000e007f"
    hidden = f"\u200b\u202e{tags}\ufeff"
    plain = "Open the app \U0001f680 caf\u00e9\nthen press Run."
    card = _file(
        _state,
        kind="run",
        text=f"Run{hidden} it \u2705",
        choices=[f"Do{hidden}ne"],
        choice_details=["x" * cards.DETAIL_MAX + hidden],  # removed before the length check
        more=plain.replace("press", f"press{hidden}"),
    )
    assert card["text"] == "Run it \u2705"
    assert card["choices"] == ["Done"]
    assert card["choice_details"] == ["x" * cards.DETAIL_MAX]
    assert card["more"] == plain


# ── multi_select: tick several choices, one comma-joined answer (2026-12-18) ─────────────────


def test_multi_select_is_stored_defaults_false_and_is_checked(_state: cards.CardsState) -> None:
    assert _file(_state, choices=["A", "B", "C"], multi_select=True)["multi_select"] is True
    assert _file(_state, choices=["A", "B"])["multi_select"] is False
    assert _file(_state, choices=["A", "B"], multi_select=False)["multi_select"] is False
    assert _file(_state)["multi_select"] is False
    for bad in (
        {"multi_select": True},
        {"choices": ["A"], "multi_select": True},
        {"choices": ["A", "B"], "multi_select": "yes"},
        {"choices": ["A", "B"], "multi_select": 1},
        {"choices": ["A", "B"], "multi_select": True, "choice_pictures": ["~/a.png", "~/b.png"]},
    ):
        with pytest.raises(cards.CardInvalid, match="multi_select"):
            _file(_state, **bad)


def test_a_waiting_item_carries_multi_select_even_for_an_old_card(
    _state: cards.CardsState,
) -> None:
    conv = SimpleNamespace(id="conv_a", title="A", task_summary=None, labels={})
    card = _file(_state, choices=["A", "B"], multi_select=True)
    item = router_module._card_item(cards.open_cards(_state, NOW)[0], conv)
    router_module._complete_item(item)
    assert item["multi_select"] is True
    with _state.locked() as data:
        del data["cards"][card["id"]]["multi_select"]
    old = router_module._card_item(cards.open_cards(_state, NOW)[0], conv)
    router_module._complete_item(old)
    assert old["multi_select"] is False


async def test_the_route_files_multi_select_and_refuses_a_string(
    client: httpx.AsyncClient, world: _World, _state: cards.CardsState
) -> None:
    world.add("conv_a")
    body = {"kind": "decide", "question": "Which?", "choices": ["A", "B", "C"]}
    for bad in ({"multi_select": "true"}, {"multi_select": "1"}, {"multi_select": 1}):
        got = await client.post("/v1/ae/sessions/conv_a/cards", json=body | bad)
        assert got.status_code == 422, (bad, got.text)
    one = await client.post(
        "/v1/ae/sessions/conv_a/cards", json=body | {"choices": ["A"], "multi_select": True}
    )
    assert one.status_code == 422 and "at least two choices" in one.text
    made = await client.post("/v1/ae/sessions/conv_a/cards", json=body | {"multi_select": True})
    assert made.status_code == 200, made.text
    [item] = (await client.get("/v1/ae/cards/waiting")).json()["items"]
    assert item["multi_select"] is True
    path = f"/v1/ae/cards/{made.json()['card_id']}/answer"
    done = await client.post(path, json={"answer": "A, C", "deliver": "client"}, headers=BROWSER)
    assert done.status_code == 200, done.text
    assert done.json()["message"] == (
        f'Answer to your question "Which?": A, C [card {made.json()["card_id"]}]'
    )


async def test_ask_later_sends_multi_select_and_names_it_in_the_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"card_id": "c" * 32, "asked_at": 1.0})

    args = {"kind": "ask", "question": "Which?", "choices": ["A", "B"]}
    await mcp_module.ask_later(_stub(handler), {**args, "multi_select": True})
    await mcp_module.ask_later(_stub(handler), {**args, "multi_select": False})
    await mcp_module.ask_later(_stub(handler), args)
    assert sent[0]["multi_select"] is True and sent[1]["multi_select"] is False
    assert "multi_select" not in sent[2]
    [tool] = [t for t in mcp_module.TOOLS if t.name == "ask_later"]
    assert tool.inputSchema["properties"]["multi_select"]["type"] == "boolean"
