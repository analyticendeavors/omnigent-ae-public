"""The posts Reid asked for, remembered as long as the post (2026-12-22, "Your posts")."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import create_model

from ae_omni_policies import social

# Wednesday 2026-11-11, 12:00 in Los Angeles.
NOW = datetime(2026, 11, 11, 20, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=25)
TOPIC = "Why a weekly plan beats a daily one"


@pytest.fixture(autouse=True)
def _set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    monkeypatch.setenv(social.TOOLS_ENV, "[]")
    social.reset_store()


def _new(kind: str = "own", **fields: Any) -> social.NewPostIn:
    body: dict[str, Any] = {
        "kind": kind,
        "platform": "linkedin",
        "channel": "ae",
        "due": (NOW + timedelta(days=3)).isoformat(),
        "topic": TOPIC,
    }
    return social.NewPostIn.model_validate(body | fields)


def _asked(kind: str = "own", topic: str = TOPIC) -> tuple[social.State, str]:
    state = social.plan(social.State(), NOW)
    if kind == "own":
        return state, social.add_post(state, _new(topic=topic), NOW)
    sid = social.add_post(state, _new(kind, topic=None), NOW)
    social.queue_request(state, sid, topic, False, NOW)
    return state, sid


def _planned(tools: tuple[str, ...] = ()) -> social.State:
    """A state whose weeks are planned: tool and expert posts fill them."""
    state = social.State(
        start_at=NOW - timedelta(days=1),
        tools=[social.Tool(id=t, name=t.title(), url=f"https://example.com/{t}") for t in tools],
    )
    return social.plan(state, NOW)


def _slot_of(state: social.State, kind: str) -> str:
    return next(s.id for s in state.slots.values() if s.kind == kind and s.due > LATER)


def _finish(state: social.State, sid: str, *, ok: bool, now: datetime = NOW) -> None:
    run = social.take_request(state, now)["run"]
    if ok:
        social.apply_drafts(
            state, [social.DraftIn(id=sid, text="Drafted words", request=run)], [], now
        )
    error = None if ok else "down"
    social.finish_request(state, social.RequestDoneIn(id=sid, run=run, ok=ok, error=error), now)


def _row(state: social.State, sid: str, now: datetime = NOW) -> dict[str, Any] | None:
    rows = social.view(state, now)["slots"]
    return next(r for r in rows if r["id"] == sid)["asked"]


def test_an_ask_is_on_the_row_and_outlives_its_request() -> None:
    state, sid = _asked()
    want = {"at": "2026-11-11T20:00:00Z", "topic": TOPIC}
    assert _row(state, sid) == want
    _finish(state, sid, ok=True)
    state = social.plan(state, LATER)
    assert sid not in state.draft_requests
    assert _row(state, sid, LATER) == want


def test_a_post_nobody_asked_for_has_none() -> None:
    state = _planned()
    assert _row(state, _slot_of(state, "expert")) is None
    sid = social.add_post(state, _new(topic=None, text="My own words"), NOW)
    assert _row(state, sid) is None


def test_asking_again_names_the_newest() -> None:
    state, sid = _asked()
    _finish(state, sid, ok=True)
    for hours in (1, 2):
        at = NOW + timedelta(hours=hours)
        social.queue_request(state, sid, f"Topic {hours}", False, at)
        _finish(state, sid, ok=True, now=at)
    assert _row(state, sid) == {"at": "2026-11-11T22:00:00Z", "topic": "Topic 2"}
    before = state.asked[sid].before
    assert before is not None and before.topic == "Topic 1" and before.before is None


def test_a_long_topic_is_cut_when_it_is_written() -> None:
    state, sid = _asked(topic="w" * social.MAX_REQUEST_TOPIC)
    assert state.asked[sid].topic == "w" * social.MAX_TOPIC
    # Stored longer (a limit that changed), it still loads.
    raw = json.loads(state.model_dump_json())
    raw["asked"][sid]["topic"] = "w" * 5000
    assert len(social.State.model_validate(raw).asked[sid].topic) == 5000


def test_a_cancelled_ask_on_an_expert_post_without_a_text_is_gone() -> None:
    state, sid = _asked("expert")
    social.cancel_request(state, sid, NOW)
    assert _row(state, sid) is None
    assert _row(social.plan(state, NOW), sid) is None
    social.queue_again(state, sid, NOW)
    assert _row(state, sid) == {"at": "2026-11-11T20:00:00Z", "topic": TOPIC}


def test_a_cancelled_ask_on_an_own_post_keeps_its_name() -> None:
    state, sid = _asked()
    social.cancel_request(state, sid, NOW)
    assert _row(social.plan(state, NOW), sid) == {"at": "2026-11-11T20:00:00Z", "topic": TOPIC}


@pytest.mark.parametrize("kind", ["own", "expert"])
def test_cancelling_draft_again_puts_the_ask_before_back(kind: str) -> None:
    state, sid = _asked(kind)
    _finish(state, sid, ok=True)
    first = _row(state, sid)
    at = NOW + timedelta(hours=2)
    social.queue_request(state, sid, "Another angle", False, at)
    assert _row(state, sid) == {"at": "2026-11-11T22:00:00Z", "topic": "Another angle"}
    social.cancel_request(state, sid, at)
    assert _row(social.plan(state, at), sid, at) == first


@pytest.mark.parametrize("kind", ["own", "expert"])
def test_cancelling_the_only_ask_on_a_post_with_a_text_leaves_none(kind: str) -> None:
    state = _planned()
    if kind == "own":
        sid = social.add_post(state, _new(topic=None, text="My own words"), NOW)
    else:
        sid = _slot_of(state, "expert")
    state.drafts[sid] = social.Draft(text="Weekly words", at=NOW)
    social.queue_request(state, sid, "Another angle", False, NOW)
    social.cancel_request(state, sid, NOW)
    assert _row(state, sid) is None


def test_a_failed_ask_on_a_weekly_post_is_still_listed_after_a_day() -> None:
    state = _planned()
    sid = _slot_of(state, "expert")
    social.queue_request(state, sid, TOPIC, False, NOW)
    _finish(state, sid, ok=False)
    state = social.plan(state, LATER)  # the request goes
    state = social.plan(state, LATER)  # and the week is filled again without it
    assert sid not in state.draft_requests
    assert _row(state, sid, LATER) == {"at": "2026-11-11T20:00:00Z", "topic": TOPIC}


def test_a_tool_post_that_changed_its_tool_was_never_asked_for() -> None:
    state = _planned(("pan", "kettle"))
    sid = _slot_of(state, "tool")
    was = state.slots[sid].anchor
    social.queue_request(state, sid, "", False, NOW)
    assert _row(state, sid) == {"at": "2026-11-11T20:00:00Z", "topic": ""}
    _finish(state, sid, ok=False)
    for tool in state.tools:
        tool.active = tool.id != was
    # The failed request is still there, and must not bring the ask back.
    for _ in range(2):
        state = social.plan(state, NOW)
        assert state.slots[sid].anchor not in (None, was) and sid in state.draft_requests
        assert sid not in state.asked and _row(state, sid) is None


def test_an_ask_goes_with_its_post() -> None:
    state, sid = _asked()
    due = state.slots[sid].due
    assert sid in social.plan(state, due + timedelta(days=62)).asked
    assert sid not in social.plan(state, due + timedelta(days=64)).asked


def _old_file(state: social.State) -> str:
    raw = json.loads(state.model_dump_json())
    del raw["asked"]
    return json.dumps(raw)


def _nothing(state: social.State, sid: str) -> None:
    del state, sid


def _cancel(state: social.State, sid: str) -> None:
    social.cancel_request(state, sid, NOW)


@pytest.mark.parametrize(("act", "listed"), [(_nothing, True), (_cancel, False)])
def test_a_file_from_before_names_its_asks_once(
    act: Callable[[social.State, str], None], listed: bool, tmp_path: Path
) -> None:
    state, sid = _asked(topic="w" * social.MAX_REQUEST_TOPIC)
    act(state, sid)
    path = tmp_path / "social.json"
    path.write_text(_old_file(state), encoding="utf-8")
    store = social.SocialStore(path)
    want = {"at": "2026-11-11T20:00:00Z", "topic": "w" * social.MAX_TOPIC} if listed else None
    assert _row(store.read(), sid) == want  # also before the first save
    store.mutate(lambda _: None, now=NOW)
    assert _row(store.read(), sid) == want
    # Kept past the request it was made from.
    # (never picked up: it expires after a day and is held for one more)
    gone = NOW + timedelta(hours=49)
    store.mutate(lambda _: None, now=gone)
    assert sid not in store.read().draft_requests
    assert _row(store.read(), sid, gone) == want


def test_a_request_without_its_post_names_nothing() -> None:
    state, sid = _asked()
    del state.slots[sid]
    assert social.State.model_validate_json(_old_file(state)).asked == {}


def test_cancelling_a_request_without_its_post_says_so_and_changes_nothing() -> None:
    state, sid = _asked()
    del state.slots[sid]
    before = state.model_dump_json()
    with pytest.raises(social.SocialError) as caught:
        social.cancel_request(state, sid, NOW)
    assert caught.value.status == 404
    assert state.model_dump_json() == before


def test_a_server_from_before_reads_the_file_and_drops_the_asks() -> None:
    known = {k: (f.annotation, f) for k, f in social.State.model_fields.items() if k != "asked"}
    before = create_model("Before", **known)  # type: ignore[call-overload]
    state, sid = _asked()
    text = state.model_dump_json()
    assert sid in json.loads(text)["asked"]
    saved = before.model_validate_json(text).model_dump_json()
    assert "asked" not in json.loads(saved)
    # Back on this server, what is still requested is named again.
    assert _row(social.State.model_validate_json(saved), sid) is not None


def test_the_view_stays_under_its_cap_with_an_ask_on_every_row() -> None:
    state = _planned()
    for n in range(150):
        due = (NOW + timedelta(days=1, hours=n)).isoformat()
        sid = social.add_post(state, _new(topic=None, text="t" * 400, due=due), NOW)
        state.asked[sid] = social.Asked(at=NOW, topic="é" * social.MAX_TOPIC)
    page = social.view(state, NOW)
    assert page["truncated"] is True and page["slot_count"] >= 150
    assert len(json.dumps(page, ensure_ascii=False)) < social.RESPONSE_CAP
    assert sum(row["asked"] is not None for row in page["slots"]) > 20


def test_a_cut_view_keeps_the_posts_that_were_asked_for() -> None:
    state = _planned()

    def add(day: float, **fields: Any) -> str:
        due = (NOW + timedelta(days=day)).isoformat()
        return social.add_post(state, _new("expert", topic=None, due=due, **fields), NOW)

    for n in range(150):
        add(1 + n / 24)
    far = add(social.VIEW_DAYS - 0.1)
    social.queue_request(state, far, TOPIC, False, NOW)
    posted = add(1)
    state.asked[posted] = social.Asked(at=NOW, topic=TOPIC)
    state.slots[posted].state = "posted"
    own = social.add_post(state, _new(text="t", topic=None), NOW)
    page = social.view(state, NOW)
    ids = [row["id"] for row in page["slots"]]
    assert page["truncated"] is True
    window = [s for s in state.slots.values() if s.due <= NOW + timedelta(days=social.VIEW_DAYS)]
    assert max(window, key=lambda s: s.due).id == far
    assert {far, posted, own} <= set(ids)
    # Behind them the order is as it was: the soonest open posts, sent by date.
    dues = [row["due"] for row in page["slots"]]
    assert dues == sorted(dues)
    rest = sorted(
        (s for s in state.slots.values() if s.state == "planned" and s.id not in {far, own}),
        key=lambda s: s.due,
    )
    assert {s.id for s in rest[: len(ids) - 3]} == set(ids) - {far, posted, own}
