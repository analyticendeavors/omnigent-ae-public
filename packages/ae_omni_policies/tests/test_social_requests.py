"""Social phase 3 (2026-12-04): "Draft it for me" requests, the box's claim-once hand-over."""

from __future__ import annotations

import io
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from ae_omni_policies import omni, social, social_relay

OWNER = {"X-Forwarded-Email": "owner@example.com"}
OTHER_USER = {"X-Forwarded-Email": "user-b@example.com"}
# Wednesday 2026-11-11, 12:00 in Los Angeles.
NOW = datetime(2026, 11, 11, 20, 0, tzinfo=UTC)
TOPIC = "Why a weekly plan beats a daily one"
ASKED = {"note", "refs", "picture_style", "picture_count"}
"""What a taken request names since 2026-12-22, beside the keys an older drafter reads."""


@pytest.fixture(autouse=True)
def _set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    monkeypatch.setenv(social.TOOLS_ENV, "[]")
    social.reset_store()


@pytest.fixture()
def admin(ae_admins: set[str]) -> dict[str, str]:
    return OWNER


def _new(**fields: Any) -> social.NewPostIn:
    body = {
        "kind": "own",
        "platform": "linkedin",
        "channel": "ae",
        "due": (NOW + timedelta(days=3)).isoformat(),
        "text": "",
        "topic": TOPIC,
    } | fields
    return social.NewPostIn.model_validate(body)


def _requested(pictures: bool = False) -> tuple[social.State, str]:
    state = social.plan(social.State(), NOW)
    sid = social.add_post(state, _new(pictures=pictures), NOW)
    return state, sid


def _draft(sid: str, run: str | None, text: str = "Drafted words") -> social.DraftIn:
    return social.DraftIn(id=sid, text=text, request=run)


# ── states ──────────────────────────────────────────────────────────────────


def test_request_state_follows_the_clock() -> None:
    state, sid = _requested()
    req = state.draft_requests[sid]
    assert social.request_state(req, NOW) == "queued"
    assert social.request_state(req, NOW + timedelta(hours=23, minutes=59)) == "queued"
    assert social.request_state(req, NOW + timedelta(hours=24)) == "expired"
    taken = social.take_request(state, NOW)
    assert taken["id"] == sid
    assert social.request_state(req, NOW + timedelta(minutes=29)) == "claimed"
    assert social.request_state(req, NOW + timedelta(minutes=30)) == "lost"
    social.finish_request(
        state, social.RequestDoneIn(id=sid, run=taken["run"], ok=True), NOW + timedelta(minutes=3)
    )
    assert social.request_state(req, NOW + timedelta(hours=2)) == "done"


def test_take_hands_a_request_over_once_in_the_contract_shape() -> None:
    state, sid = _requested(pictures=True)
    taken = social.take_request(state, NOW)
    old = {"id", "run", "kind", "platform", "channel", "due", "topic", "pictures"}
    assert set(taken) == old | ASKED
    assert taken["id"] == sid and taken["kind"] == "own" and taken["platform"] == "linkedin"
    assert taken["channel"] == "ae" and taken["topic"] == TOPIC and taken["pictures"] is True
    assert taken["due"].endswith("Z") and isinstance(taken["run"], str) and taken["run"]
    assert social.take_request(state, NOW) == {}
    assert social.take_request(state, NOW + timedelta(hours=1)) == {}


def test_take_hands_over_the_oldest_first_and_skips_an_expired_one() -> None:
    state = social.plan(social.State(), NOW)
    old = social.add_post(state, _new(), NOW - timedelta(hours=25))
    first = social.add_post(state, _new(), NOW - timedelta(minutes=2))
    second = social.add_post(state, _new(), NOW - timedelta(minutes=1))
    assert social.take_request(state, NOW)["id"] == first
    assert social.take_request(state, NOW)["id"] == second
    assert social.take_request(state, NOW) == {}
    assert social.request_state(state.draft_requests[old], NOW) == "expired"


def test_a_request_on_a_post_closed_or_written_meanwhile_fails_at_take() -> None:
    state, sid = _requested()
    social.skip(state, sid, NOW)
    assert social.take_request(state, NOW) == {}
    assert social.request_state(state.draft_requests[sid], NOW) == "failed"
    state, sid = _requested()
    social.edit_draft(state, sid, "My own words after all", None, NOW)
    assert social.take_request(state, NOW) == {}
    assert "you wrote the post" in (state.draft_requests[sid].error or "")


def test_done_refuses_a_stale_or_unknown_run() -> None:
    state, sid = _requested()
    taken = social.take_request(state, NOW)
    for body in (
        social.RequestDoneIn(id=sid, run="not-the-run", ok=True),
        social.RequestDoneIn(id="new-own-20261114-000000", run=taken["run"], ok=True),
    ):
        with pytest.raises(social.SocialError) as caught:
            social.finish_request(state, body, NOW)
        assert caught.value.status == 409
    social.finish_request(
        state,
        social.RequestDoneIn(id=sid, run=taken["run"], ok=False, error=" model failed "),
        NOW,
    )
    assert state.draft_requests[sid].error == "model failed"
    assert social._slot_row(state, state.slots[sid], NOW)["draft_request"]["state"] == "failed"
    # Finished once: a second done for the same run is stale too.
    with pytest.raises(social.SocialError):
        social.finish_request(state, social.RequestDoneIn(id=sid, run=taken["run"], ok=True), NOW)


# ── guards against writing into a changed post ──────────────────────────────


def test_drafts_with_a_stale_request_are_ignored() -> None:
    state, sid = _requested()
    taken = social.take_request(state, NOW)
    got = social.apply_drafts(state, [_draft(sid, "stale-run")], [], NOW)
    assert got["kept"] == [sid] and sid not in state.drafts
    # While the request is active, a draft with no run (the daily run's) is ignored too.
    got = social.apply_drafts(state, [_draft(sid, None)], [], NOW)
    assert got["kept"] == [sid] and sid not in state.drafts
    got = social.apply_drafts(state, [_draft(sid, taken["run"])], [], NOW)
    assert got["written"] == [sid]
    assert state.drafts[sid].by == "auto" and state.drafts[sid].text == "Drafted words"


def test_a_post_edited_skipped_or_pruned_meanwhile_is_never_overwritten() -> None:
    state, sid = _requested()
    run = social.take_request(state, NOW)["run"]
    social.edit_draft(state, sid, "Reid wrote this", None, NOW)
    assert social.apply_drafts(state, [_draft(sid, run)], [], NOW)["kept"] == [sid]
    assert state.drafts[sid].text == "Reid wrote this"

    state, sid = _requested()
    run = social.take_request(state, NOW)["run"]
    social.skip(state, sid, NOW)
    assert social.apply_drafts(state, [_draft(sid, run)], [], NOW)["kept"] == [sid]
    assert sid not in state.drafts

    state, sid = _requested()
    run = social.take_request(state, NOW)["run"]
    del state.slots[sid]
    state = social.plan(state, NOW)
    assert sid not in state.draft_requests
    assert social.apply_drafts(state, [_draft(sid, run)], [], NOW)["kept"] == [sid]


def test_pictures_for_an_own_post_need_its_current_run() -> None:
    state, sid = _requested(pictures=True)
    with pytest.raises(social.SocialError) as caught:
        social.visuals_allowed(state, sid, None, NOW)
    assert caught.value.status == 409
    run = social.take_request(state, NOW)["run"]
    with pytest.raises(social.SocialError):
        social.visuals_allowed(state, sid, "stale-run", NOW)
    assert social.visuals_allowed(state, sid, run, NOW).id == sid
    social.apply_visuals(state, sid, [("diagram", "Steps", "a" * 16, None)], NOW, run)
    assert state.visuals[sid].chosen == "c1"
    # A request that asked for text only takes no pictures.
    state, sid = _requested(pictures=False)
    run = social.take_request(state, NOW)["run"]
    with pytest.raises(social.SocialError):
        social.visuals_allowed(state, sid, run, NOW)


def test_pictures_are_refused_once_reid_has_the_text() -> None:
    state, sid = _requested(pictures=True)
    run = social.take_request(state, NOW)["run"]
    social.apply_drafts(state, [_draft(sid, run)], [], NOW)
    assert social.visuals_allowed(state, sid, run, NOW).id == sid
    # Reid edits the box's draft while the pictures upload: the final write refuses them.
    social.edit_draft(state, sid, "Reid's own words now", None, NOW)
    with pytest.raises(social.SocialError) as caught:
        social.apply_visuals(state, sid, [("diagram", "Steps", "a" * 16, None)], NOW, run)
    assert caught.value.status == 409
    assert sid not in state.visuals


def test_a_lost_claim_writes_nothing() -> None:
    state, sid = _requested(pictures=True)
    run = social.take_request(state, NOW)["run"]
    lost = NOW + social.REQUEST_LOST
    assert social.apply_drafts(state, [_draft(sid, run)], [], lost)["kept"] == [sid]
    assert sid not in state.drafts
    with pytest.raises(social.SocialError) as caught:
        social.visuals_allowed(state, sid, run, lost)
    assert caught.value.status == 409
    with pytest.raises(social.SocialError) as caught:
        social.finish_request(state, social.RequestDoneIn(id=sid, run=run, ok=True), lost)
    assert caught.value.status == 409
    assert social.request_state(state.draft_requests[sid], lost) == "lost"


def test_week_context_leaves_out_posts_with_an_active_request() -> None:
    state, sid = _requested()
    assert sid not in {row["id"] for row in social.week_context(state, NOW)["slots"]}
    social.take_request(state, NOW)
    assert sid not in {row["id"] for row in social.week_context(state, NOW)["slots"]}
    # Lost: the daily run drafts it from Reid's topic instead.
    later = NOW + timedelta(minutes=31)
    rows = {row["id"]: row for row in social.week_context(state, later)["slots"]}
    assert rows[sid]["context"] == {"topic": TOPIC}


def test_a_redraft_leaves_a_box_drafted_own_post_alone() -> None:
    state, sid = _requested()
    run = social.take_request(state, NOW)["run"]
    social.apply_drafts(state, [_draft(sid, run)], [], NOW)
    social.finish_request(state, social.RequestDoneIn(id=sid, run=run, ok=True), NOW)
    assert state.drafts[sid].by == "auto"
    ids = {row["id"] for row in social.week_context(state, NOW, redraft=True)["slots"]}
    assert sid not in ids


# ── the cap, cancel, Try again, pruning ─────────────────────────────────────


def test_at_most_three_requests_are_active() -> None:
    state = social.plan(social.State(), NOW)
    sids = [social.add_post(state, _new(), NOW) for _ in range(social.MAX_ACTIVE_REQUESTS)]
    with pytest.raises(social.SocialError) as caught:
        social.add_post(state, _new(), NOW)
    assert caught.value.status == 409
    assert caught.value.message.startswith("Three drafts are already in progress")
    # A claimed one still counts; a finished one frees its place.
    taken = social.take_request(state, NOW)
    with pytest.raises(social.SocialError):
        social.add_post(state, _new(), NOW)
    social.finish_request(
        state, social.RequestDoneIn(id=taken["id"], run=taken["run"], ok=True), NOW
    )
    assert social.add_post(state, _new(), NOW) not in sids


def test_a_request_on_a_skipped_post_does_not_hold_a_place() -> None:
    state = social.plan(social.State(), NOW)
    sids = [social.add_post(state, _new(), NOW) for _ in range(social.MAX_ACTIVE_REQUESTS)]
    social.skip(state, sids[0], NOW)
    assert social.add_post(state, _new(), NOW) not in sids


def _close(state: social.State, sid: str, how: str) -> None:
    if how == "posted":
        social.mark_posted(state, sid, None, NOW)
    else:
        social.skip(state, sid, NOW)


@pytest.mark.parametrize("how", ["posted", "skipped"])
def test_reopening_a_post_never_brings_a_fourth_request_back(how: str) -> None:
    state, sid, topic = _open("expert")
    social.queue_request(state, sid, topic, False, NOW)
    _close(state, sid, how)
    others = [social.add_post(state, _new(), NOW) for _ in range(social.MAX_ACTIVE_REQUESTS)]
    social.reopen(state, sid)
    assert social.request_state(state.draft_requests[sid], NOW) == "failed"
    active = [r for r in state.draft_requests.values() if social.request_state(r, NOW) == "queued"]
    assert len(active) == social.MAX_ACTIVE_REQUESTS
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, topic, False, NOW)
    assert caught.value.status == 409 and "Three drafts" in caught.value.message
    social.cancel_request(state, others[0], NOW)
    social.queue_request(state, sid, topic, False, NOW)


@pytest.mark.parametrize("how", ["posted", "skipped"])
def test_a_late_answer_for_a_closed_and_reopened_post_is_refused(how: str) -> None:
    state, sid, topic = _open("expert")
    social.queue_request(state, sid, topic, False, NOW)
    run = social.take_request(state, NOW)["run"]
    _close(state, sid, how)
    social.reopen(state, sid)
    assert "closed" in (state.draft_requests[sid].error or "")
    social.apply_drafts(state, [_draft(sid, run)], [], NOW)
    assert sid not in state.drafts
    with pytest.raises(social.SocialError) as caught:
        social.finish_request(state, social.RequestDoneIn(id=sid, run=run, ok=True), NOW)
    assert caught.value.status == 409


@pytest.mark.parametrize("kind", ["own", "expert"])
def test_the_stored_no_topic_mark_is_refused_as_a_typed_topic(kind: str) -> None:
    state, sid, _ = _open(kind)
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, social.NO_TOPIC, False, NOW)
    assert caught.value.status == 422 and "not a topic" in caught.value.message
    with pytest.raises(social.SocialError):
        social.add_post(state, _new(topic=social.NO_TOPIC), NOW)


def test_cancel_works_only_while_queued() -> None:
    state, sid = _requested()
    social.cancel_request(state, sid, NOW)
    assert social.request_state(state.draft_requests[sid], NOW) == "failed"
    with pytest.raises(social.SocialError) as caught:
        social.cancel_request(state, sid, NOW)
    assert caught.value.status == 409
    social.queue_request(state, sid, TOPIC, False, NOW)
    social.take_request(state, NOW)
    with pytest.raises(social.SocialError) as caught:
        social.cancel_request(state, sid, NOW)
    assert caught.value.status == 409


def test_try_again_is_refused_while_active_or_on_a_closed_or_written_post() -> None:
    state, sid = _requested()
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, TOPIC, False, NOW)
    assert caught.value.status == 409
    # Expired: Try again queues a fresh request.
    later = NOW + timedelta(hours=25)
    social.queue_request(state, sid, "A sharper topic", False, later)
    assert social.request_state(state.draft_requests[sid], later) == "queued"
    assert state.draft_requests[sid].topic == "A sharper topic"
    social.cancel_request(state, sid, later)
    social.skip(state, sid, NOW)
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, TOPIC, False, later)
    assert caught.value.status == 409


def test_finished_requests_are_dropped_after_a_day() -> None:
    state, sid = _requested()
    taken = social.take_request(state, NOW)
    social.finish_request(state, social.RequestDoneIn(id=sid, run=taken["run"], ok=True), NOW)
    state = social.plan(state, NOW + timedelta(hours=23))
    assert sid in state.draft_requests
    state = social.plan(state, NOW + timedelta(hours=24))
    assert sid not in state.draft_requests
    # An expired one goes a day after it expired.
    state, sid = _requested()
    assert sid in social.plan(state, NOW + timedelta(hours=47)).draft_requests
    assert sid not in social.plan(state, NOW + timedelta(hours=48)).draft_requests


# ── every planned kind (2026-12-21) ─────────────────────────────────────────

LONG, SHORT, LIVE = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"
KINDS = ["own", "video", "short", "live", "community tab", "tool", "expert"]
PICTURED = {"own", "tool", "expert"}


def _planned(kind: str) -> tuple[social.State, str]:
    """A week with every kind of post the plan makes, and the id of the one of *kind*."""
    soon = NOW + timedelta(days=3)
    items = [
        {"video_id": LONG, "title": "A long video", "kind": "long"},
        {"video_id": SHORT, "title": "A Short", "kind": "short"},
        {"video_id": LIVE, "title": "A stream", "kind": "live", "live_state": "upcoming"},
    ]
    state = social.State(
        tools=[
            social.Tool(id="alpha", name="Alpha", url="https://example.com/alpha", note="A tool."),
            social.Tool(id="beta", name="Beta", url="https://example.com/beta"),
        ],
        start_at=NOW - timedelta(days=1),
        uploads={
            "ae": social.ChannelReading(
                ok=True,
                read_at=NOW,
                items=[
                    social.Item.model_validate(
                        item | {"privacy": "private", "public_at": soon}
                    ).with_url()
                    for item in items
                ],
            )
        },
    )
    state = social.plan(state, NOW)
    if kind == "own":
        return state, social.add_post(state, _new(topic=None, text="x"), NOW)
    platform = "yt_community" if kind == "community tab" else "linkedin"
    wanted = "video" if kind == "community tab" else kind
    return state, next(
        sid for sid, s in state.slots.items() if s.kind == wanted and s.platform == platform
    )


def _open(kind: str) -> tuple[social.State, str, str]:
    """:func:`_planned` with no text on the post, and the topic its kind is asked with."""
    state, sid = _planned(kind)
    state.drafts.pop(sid, None)
    return state, sid, TOPIC if kind == "own" else ""


def _drafter_reads(taken: dict[str, Any]) -> None:
    """The checks of the box's drafter (``request_row`` and ``_slot_context`` in draft_week.py,
    in the private skills repo), which fails the request."""
    kind = taken["kind"]
    assert kind in ("own", "video", "short", "tool", "expert", "live")
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,79}", taken["id"])
    assert isinstance(taken["topic"], str) and len(taken["topic"]) <= 200
    assert isinstance(taken["pictures"], bool)
    if kind == "own":
        assert taken["topic"].strip() and taken["platform"] in ("linkedin", "yt_community")
        return
    assert set(taken) == {"id", "run", "kind", "topic", "pictures", "slot"} | ASKED
    slot = taken["slot"]
    assert slot["id"] == taken["id"] and slot["kind"] == kind
    assert slot["platform"] in ("linkedin", "yt_community")
    assert kind == "expert" or not taken["topic"]
    due = datetime.fromisoformat(slot["due"].replace("Z", "+00:00"))
    assert due.utcoffset() == timedelta(0)
    caps = {"title": 300, "kind": 20, "privacy": 20, "public_at": 40, "url": 500, "channel": 20}
    caps |= {"name": 200, "note": 1000}
    for key, cap in caps.items():
        value = slot["context"].get(key)
        assert value is None or (isinstance(value, str) and len(value) <= cap), key
    assert isinstance(slot["context"].get("collab", False), bool)


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_is_taken_in_the_shape_the_drafter_reads(kind: str) -> None:
    state, sid, topic = _open(kind)
    week_row = next((r for r in social.week_context(state, NOW)["slots"] if r["id"] == sid), None)
    social.queue_request(state, sid, topic, True, NOW)
    assert all(r["id"] != sid for r in social.week_context(state, NOW)["slots"])
    taken = social.take_request(state, NOW)
    _drafter_reads(taken)
    assert taken["id"] == sid and taken["pictures"] is (kind in PICTURED)
    if kind != "own":
        # The very row the weekly run would have read for the post.
        assert taken["slot"] == week_row
        assert taken["slot"]["context"].get("url") or kind == "expert"


@pytest.mark.parametrize("kind", KINDS)
def test_no_kind_replaces_the_owners_text(kind: str) -> None:
    state, sid, topic = _open(kind)
    social.edit_draft(state, sid, "My own words", None, NOW)
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, topic, False, NOW)
    assert caught.value.status == 409
    # Written between the press and the take.
    state, sid, topic = _open(kind)
    social.queue_request(state, sid, topic, False, NOW)
    social.edit_draft(state, sid, "My own words", None, NOW)
    assert social.take_request(state, NOW) == {}
    assert social.request_state(state.draft_requests[sid], NOW) == "failed"
    # Written while the box drafts.
    state, sid, topic = _open(kind)
    social.queue_request(state, sid, topic, False, NOW)
    run = social.take_request(state, NOW)["run"]
    social.edit_draft(state, sid, "My own words", None, NOW)
    assert social.apply_drafts(state, [_draft(sid, run)], [], NOW)["kept"] == [sid]
    assert state.drafts[sid].text == "My own words"


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_keeps_the_guards_around_a_request(kind: str) -> None:
    state, sid, topic = _open(kind)
    social.queue_request(state, sid, topic, False, NOW)
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, topic, False, NOW)
    assert caught.value.status == 409
    run = social.take_request(state, NOW)["run"]
    # A stale run, and the daily run's draft with none, are both left out.
    for stale in ("stale-run", None):
        assert social.apply_drafts(state, [_draft(sid, stale)], [], NOW)["written"] == []
    assert social.apply_drafts(state, [_draft(sid, run)], [], NOW)["written"] == [sid]
    social.finish_request(state, social.RequestDoneIn(id=sid, run=run, ok=True), NOW)
    # Draft again: the box may replace its own text that nobody edited.
    social.queue_request(state, sid, topic, False, NOW)
    social.cancel_request(state, sid, NOW)
    social.skip(state, sid, NOW)
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, topic, False, NOW)
    assert caught.value.status == 409


@pytest.mark.parametrize("kind", [k for k in KINDS if k != "own"])
def test_the_cap_counts_every_kind(kind: str) -> None:
    state, sid, topic = _open(kind)
    for _ in range(social.MAX_ACTIVE_REQUESTS):
        social.add_post(state, _new(), NOW)
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, topic, False, NOW)
    assert caught.value.status == 409 and "Three drafts" in caught.value.message


@pytest.mark.parametrize("kind", KINDS)
def test_a_topic_is_for_own_and_expert_posts(kind: str) -> None:
    state, sid, _ = _open(kind)
    if kind in ("own", "expert"):
        social.queue_request(state, sid, TOPIC, False, NOW)
        taken = social.take_request(state, NOW)
        _drafter_reads(taken)
        assert taken["topic"] == TOPIC
        return
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, TOPIC, False, NOW)
    assert caught.value.status == 422 and "leave the topic out" in caught.value.message


def test_an_own_post_still_needs_its_topic() -> None:
    state, sid, _ = _open("own")
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, "", False, NOW)
    assert caught.value.status == 422


def test_a_request_without_a_topic_is_stored_as_an_older_server_reads_it() -> None:
    """A server from before 2026-12-21 refuses an empty topic, and with it the whole file."""
    state, sid, _ = _open("tool")
    social.queue_request(state, sid, "", False, NOW)
    text = state.model_dump_json()
    stored = json.loads(text)["draft_requests"][sid]["topic"]
    assert stored == social.NO_TOPIC
    assert social.clean_request_topic(stored) == stored
    # Every reader here still sees no topic: the box, the screen and the next write.
    back = social.State.model_validate_json(text)
    assert back.draft_requests[sid].topic == ""
    assert back.model_dump_json() == text
    row = next(r for r in social.view(back, NOW)["slots"] if r["id"] == sid)
    assert row["draft_request"]["topic"] == ""
    assert social.take_request(back, NOW)["topic"] == ""


@pytest.mark.parametrize("kind", sorted(PICTURED))
def test_a_request_makes_no_pictures_for_a_post_that_has_some(kind: str) -> None:
    state, sid, topic = _open(kind)
    social.queue_request(state, sid, topic, True, NOW)
    # The owner adds a picture before the box looks.
    social.apply_upload(state, sid, "a" * 16, NOW)
    assert social.take_request(state, NOW)["pictures"] is False
    state, sid, topic = _open(kind)
    social.apply_upload(state, sid, "a" * 16, NOW)
    social.queue_request(state, sid, topic, True, NOW)
    assert state.draft_requests[sid].pictures is False


@pytest.mark.parametrize("kind", ["tool", "expert"])
def test_pictures_for_a_request_need_its_current_run(kind: str) -> None:
    state, sid, topic = _open(kind)
    social.queue_request(state, sid, topic, True, NOW)
    run = social.take_request(state, NOW)["run"]
    with pytest.raises(social.SocialError) as caught:
        social.visuals_allowed(state, sid, "stale-run", NOW)
    assert caught.value.status == 409
    assert social.visuals_allowed(state, sid, run, NOW).id == sid
    social.edit_draft(state, sid, "My own words", None, NOW)
    with pytest.raises(social.SocialError) as caught:
        social.visuals_allowed(state, sid, run, NOW)
    assert caught.value.status == 409
    # The weekly run, with no token, still makes pictures for the owner's text.
    assert social.visuals_allowed(state, sid, None, NOW).id == sid


def test_the_topics_to_avoid_leave_out_the_post_being_drafted() -> None:
    state, sid, _ = _open("expert")
    other = social.add_expert(state, NOW.date() + timedelta(days=5), NOW)
    for post, topic in ((sid, "Its own old topic"), (other, "Another post's topic")):
        state.drafts[post] = social.Draft(text="words", topic=topic, at=NOW)
    social.queue_request(state, sid, "", False, NOW)
    taken = social.take_request(state, NOW)
    assert taken["slot"]["redraft"] is True and "Its own old topic" not in json.dumps(taken)
    for redraft in (False, True):
        assert "Its own old topic" not in str(social.week_context(state, NOW, redraft=redraft))
    assert social.week_context(state, NOW)["recent_topics"] == ["Another post's topic"]


def test_the_plan_leaves_a_post_alone_while_the_box_drafts_it() -> None:
    state, sid, _ = _open("tool")
    named = state.slots[sid].anchor
    social.queue_request(state, sid, "", False, NOW)
    for tool in state.tools:
        tool.active = tool.id != named
    state = social.plan(state, NOW)
    assert state.slots[sid].anchor == named and sid in state.draft_requests
    # Nothing waits for it a day later: the plan follows the tools again.
    state = social.plan(state, NOW + timedelta(hours=25))
    assert state.slots[sid].anchor != named


def test_a_kind_the_box_does_not_draft_is_refused() -> None:
    state, sid, _ = _open("video")
    state.slots[sid].kind = "community"
    with pytest.raises(social.SocialError) as caught:
        social.queue_request(state, sid, "", False, NOW)
    assert caught.value.status == 422


# ── routes ──────────────────────────────────────────────────────────────────


async def _post_new(client: httpx.AsyncClient, **fields: Any) -> httpx.Response:
    body = {
        "kind": "own",
        "platform": "linkedin",
        "channel": "hc",
        "due": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        "text": "",
        "topic": TOPIC,
        "pictures": True,
    } | fields
    return await client.post("/v1/ae/social/new", json=body, headers=OWNER)


async def test_the_request_routes_run_a_request_end_to_end(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    got = await _post_new(client)
    assert got.status_code == 200, got.text
    row = got.json()
    sid = row["id"]
    assert row["draft"] is None
    assert row["draft_request"]["state"] == "queued" and row["draft_request"]["topic"] == TOPIC
    taken = (await client.post("/v1/ae/social/requests/take", json={}, headers=OWNER)).json()
    assert taken["id"] == sid and taken["pictures"] is True
    again = await client.post("/v1/ae/social/requests/take", json={}, headers=OWNER)
    assert again.json() == {}
    refused = await client.post(
        "/v1/ae/social/draft-request/cancel", json={"id": sid}, headers=OWNER
    )
    assert refused.status_code == 409, refused.text
    drafts = {"drafts": [{"id": sid, "text": "Drafted words", "request": taken["run"]}]}
    wrote = await client.post("/v1/ae/social/drafts", json=drafts, headers=OWNER)
    assert wrote.json()["written"] == [sid]
    stale = {"id": sid, "run": "stale-run", "ok": True, "error": None}
    assert (
        await client.post("/v1/ae/social/requests/done", json=stale, headers=OWNER)
    ).status_code == 409
    done = {"id": sid, "run": taken["run"], "ok": True, "error": None}
    finished = await client.post("/v1/ae/social/requests/done", json=done, headers=OWNER)
    assert finished.status_code == 200, finished.text
    slot = (await client.post("/v1/ae/social/slot", json={"id": sid}, headers=OWNER)).json()
    assert slot["draft_request"]["state"] == "done"
    assert slot["draft"]["text"] == "Drafted words"
    page = (await client.get("/v1/ae/social", headers=OWNER)).json()
    listed = next(r for r in page["slots"] if r["id"] == sid)
    assert listed["draft_request"]["state"] == "done"


async def test_try_again_and_cancel_routes(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    sid = (await _post_new(client)).json()["id"]
    body = {"id": sid, "topic": TOPIC, "pictures": False}
    busy = await client.post("/v1/ae/social/draft-request", json=body, headers=OWNER)
    assert busy.status_code == 409, busy.text
    cancel = await client.post(
        "/v1/ae/social/draft-request/cancel", json={"id": sid}, headers=OWNER
    )
    assert cancel.status_code == 200, cancel.text
    again = await client.post("/v1/ae/social/draft-request", json=body, headers=OWNER)
    assert again.status_code == 200, again.text
    assert again.json()["draft_request"]["state"] == "queued"
    bad = await client.post(
        "/v1/ae/social/draft-request", json=body | {"topic": "two\nlines"}, headers=OWNER
    )
    assert bad.status_code == 422, bad.text


async def test_the_route_queues_an_expert_post_with_no_topic(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    day = (datetime.now(UTC) + timedelta(days=3)).date().isoformat()
    made = await client.post("/v1/ae/social/expert", json={"date": day}, headers=OWNER)
    sid = made.json()["id"]
    path = "/v1/ae/social/draft-request"
    got = await client.post(path, json={"id": sid, "pictures": True}, headers=OWNER)
    assert got.status_code == 200, got.text
    assert got.json()["draft_request"]["topic"] == ""
    taken = (await client.post("/v1/ae/social/requests/take", json={}, headers=OWNER)).json()
    _drafter_reads(taken)
    assert taken["kind"] == "expert" and taken["pictures"] is True


async def test_the_fourth_request_is_refused(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    for _ in range(social.MAX_ACTIVE_REQUESTS):
        assert (await _post_new(client)).status_code == 200
    got = await _post_new(client)
    assert got.status_code == 409
    assert "Three drafts are already in progress" in got.text


async def test_the_request_routes_are_admin_only(
    client: httpx.AsyncClient, admin: dict[str, str]
) -> None:
    sid = "new-own-20261114-abcdef"
    for path, payload in (
        ("/v1/ae/social/draft-request", {"id": sid, "topic": TOPIC}),
        ("/v1/ae/social/draft-request/cancel", {"id": sid}),
        ("/v1/ae/social/requests/take", {}),
        ("/v1/ae/social/requests/done", {"id": sid, "run": "r", "ok": True, "error": None}),
        ("/v1/ae/social/requests/wait", {}),
        ("/v1/ae/social/requests/ref", {"id": sid, "run": "r", "ref": "0" * 16}),
        ("/v1/ae/social/requests/check-done", {"id": sid, "run": "r"}),
        ("/v1/ae/social/check", {"id": sid}),
        (
            "/v1/ae/social/ref-picture",
            {"token": "tokentoken", "part": 0, "parts": 1, "data": "AAAA"},
        ),
    ):
        refused = await client.post(path, json=payload, headers=OTHER_USER)
        assert refused.status_code == 403, (path, refused.text)


# ── the relay ───────────────────────────────────────────────────────────────


SETTINGS = omni.Settings(server_url="https://omni.test", token="secret-token-3")


def test_the_relay_lists_draft_requests(capsys: pytest.CaptureFixture[str]) -> None:
    assert social_relay.main(["capabilities"]) == 0
    assert json.loads(capsys.readouterr().out)["draft_requests"] is True


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {
            "id": "new-own-20261114-abcdef",
            "run": "0123456789abcdef",
            "kind": "own",
            "platform": "linkedin",
            "channel": "ae",
            "due": "2026-11-14T17:00:00Z",
            "topic": TOPIC,
            "pictures": True,
        },
    ],
)
async def test_take_request_prints_one_json_line(answer: dict[str, Any]) -> None:
    seen: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=answer)

    out = io.StringIO()
    code = await social_relay.run_take_request(
        SETTINGS, transport=httpx.MockTransport(handler), out=out
    )
    assert code == 0
    assert seen == [("POST", "/v1/ae/social/requests/take", {})]
    lines = out.getvalue().splitlines()
    assert len(lines) == 1 and json.loads(lines[0]) == answer
    assert "secret-token-3" not in out.getvalue()


async def test_finish_request_sends_ok_or_the_trimmed_error() -> None:
    seen: list[dict[str, Any]] = []
    status = {"code": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        if status["code"] == 409:
            return httpx.Response(409, json={"error": {"message": "not current any more"}})
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    sid = "new-own-20261114-abcdef"
    assert (
        await social_relay.run_finish_request(
            sid, "run1", None, SETTINGS, transport=transport, out=io.StringIO()
        )
        == 0
    )
    assert seen[-1] == {"id": sid, "run": "run1", "ok": True, "error": None}
    long = "  " + "x" * 400 + "  "
    assert (
        await social_relay.run_finish_request(
            sid, "run1", long, SETTINGS, transport=transport, out=io.StringIO()
        )
        == 0
    )
    assert seen[-1]["ok"] is False and seen[-1]["error"] == "x" * social.MAX_REQUEST_ERROR
    status["code"] = 409
    out = io.StringIO()
    assert (
        await social_relay.run_finish_request(
            sid, "run1", None, SETTINGS, transport=transport, out=out
        )
        == 1
    )
    assert "409" in out.getvalue() and "not current" in out.getvalue()


def test_finish_request_needs_ok_or_error() -> None:
    with pytest.raises(SystemExit):
        social_relay.main(["finish-request", "new-own-20261114-abcdef", "run1"])
    with pytest.raises(SystemExit):
        social_relay.main(
            ["finish-request", "new-own-20261114-abcdef", "run1", "--ok", "--error", "x"]
        )


async def test_put_drafts_and_put_visuals_pass_request_only_when_given(tmp_path: Path) -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    sid = "new-own-20261114-abcdef"
    for item in ({"id": sid, "text": "Words", "request": "run1"}, {"id": sid, "text": "Words"}):
        drafts = tmp_path / "drafts.json"
        drafts.write_text(json.dumps({"drafts": [item], "errors": []}), encoding="utf-8")
        assert (
            await social_relay.run_put_drafts(
                drafts, SETTINGS, transport=transport, out=io.StringIO()
            )
            == 0
        )
        assert seen[-1]["drafts"][0] == item
    (tmp_path / "c1.jpg").write_bytes(b"\xff\xd8\xff" + b"\x01" * 100)
    candidate = {"kind": "diagram", "label": "Steps", "full": "c1.jpg", "preview": "c1.jpg"}
    for extra in ({"request": "run1"}, {}):
        spec = tmp_path / "visuals.json"
        spec.write_text(json.dumps({"id": sid, "candidates": [candidate]} | extra), "utf-8")
        assert (
            await social_relay.run_put_visuals(
                spec, SETTINGS, transport=transport, out=io.StringIO()
            )
            == 0
        )
        assert seen[-1].get("request") == extra.get("request")
        assert ("request" in seen[-1]) == bool(extra)
