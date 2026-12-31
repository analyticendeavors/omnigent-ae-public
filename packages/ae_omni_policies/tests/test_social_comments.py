"""YouTube comments inbox (2026-12-09): the store, its routes, the relay and the Needs you row."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from ae_omni_policies import (
    admin_cards,
    attention,
    attention_dismissals,
    omni,
    social,
    social_relay,
)
from ae_omni_policies import social_comments as sc

OWNER = {"X-Forwarded-Email": "owner@example.com"}
OTHER_USER = {"X-Forwarded-Email": "user-b@example.com"}
NOW = datetime(2026, 12, 10, 16, 15, tzinfo=UTC)
AFTER_HOLD = NOW + sc.SEND_HOLD + timedelta(seconds=1)
"""Just past the undo window of a send queued at :data:`NOW`."""


@pytest.fixture(autouse=True)
def _set_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AE_PRIVATE_CARDS", "social")
    monkeypatch.setenv(social.TOOLS_ENV, "[]")
    monkeypatch.setenv(social.STATE_FILE_ENV, "")
    social.reset_store()
    sc.reset_store()


def _item(cid: str, **over: Any) -> dict[str, Any]:
    return {
        "id": cid,
        "channel": "hc",
        "thread": f"T{cid}",
        "parent": f"T{cid}",
        "video": "-Qw4w9WgXcQ",
        "video_title": "Model Your Data in Power BI",
        "author": "@viewer",
        "text": "Where is the link?",
        "published_at": (NOW - timedelta(days=3)).isoformat(),
        "likes": 0,
        "follow_up": False,
        "kind": None,
        "draft": None,
        "options": None,
        "needs": None,
    } | over


def _sync(state: sc.State, items: list[dict[str, Any]], **over: Any) -> dict[str, Any]:
    at = over.pop("at", NOW)
    body = {"channel": "hc", "checked_at": NOW.isoformat(), "items": items, "final": True} | over
    return sc.sync(state, sc.SyncIn.model_validate(body), at)


def _done(cid: str, run: str, ok: bool = True, **over: Any) -> sc.DoneIn:
    return sc.DoneIn.model_validate({"id": cid, "run": run, "ok": ok} | over)


# ── sync ────────────────────────────────────────────────────────────────────


def test_sync_adds_then_updates_and_never_nulls_a_draft() -> None:
    state = sc.State()
    assert _sync(state, [_item("a")]) == {
        "ok": True,
        "added": 1,
        "updated": 0,
        "ignored": 0,
        "rejected": 0,
        "ignored_ids": [],
    }
    drafted = _item("a", kind="question", draft="Here you go.", needs="the link", likes=2)
    assert _sync(state, [drafted])["updated"] == 1
    assert _sync(state, [_item("a", text="edited", likes=5)])["updated"] == 1
    entry = state.items["a"]
    assert (entry.kind, entry.draft, entry.needs) == ("question", "Here you go.", "the link")
    assert (entry.text, entry.likes) == ("edited", 5)
    assert state.checked_at["hc"] == NOW


def test_sync_keeps_reids_queued_state_and_clips_long_text() -> None:
    state = sc.State()
    _sync(state, [_item("a", kind="question", draft="d")])
    sc.queue_send(state, "a", "my reply", False, NOW)
    _sync(state, [_item("a", text="x" * 20_000, author="y" * 400, draft="z" * 3_000)])
    entry = state.items["a"]
    assert entry.job is not None and entry.job.text == "my reply"
    assert len(entry.text) == sc.MAX_TEXT and len(entry.author) == sc.MAX_LABEL
    assert len(entry.draft or "") == sc.MAX_DRAFT


def test_answered_closes_an_item_and_a_later_sync_ignores_it() -> None:
    state = sc.State()
    _sync(state, [_item("a"), _item("b")])
    # An id the inbox does not have is settled too: the worker can stop sending it.
    assert _sync(state, [], answered=["a", "nope"])["ignored_ids"] == ["nope"]
    assert (state.items["a"].status, state.items["a"].reason) == ("done", "answered elsewhere")
    assert _sync(state, [_item("a"), _item("b")], answered=["a"]) == {
        "ok": True,
        "added": 0,
        "updated": 1,
        "ignored": 1,
        "rejected": 0,
        "ignored_ids": ["a"],
    }
    assert [e.id for e in sc.open_items(state)] == ["b"]


def test_a_closed_thread_never_pings_again() -> None:
    state = sc.State()
    _sync(state, [_item("g", kind="generic", options=["one", "two", "three"])])
    sc.queue_send(state, "g", "one", False, NOW)  # generic: close forced on
    job = sc.take(state, AFTER_HOLD)
    assert job["close"] is True
    sc.finish(state, _done("g", job["run"], reply_id="R1"), NOW)
    assert state.closed == ["Tg"]
    later = _item("g2", thread="Tg", follow_up=True)
    assert _sync(state, [later])["ignored"] == 1
    assert sc.open_items(state) == []


def test_partial_read_lands_items_but_keeps_the_old_check_time() -> None:
    state = sc.State()
    _sync(state, [_item("a")], checked_at=(NOW - timedelta(minutes=15)).isoformat())
    _sync(state, [_item("b")], seen_ok=False)
    assert state.checked_at["hc"] == NOW - timedelta(minutes=15)
    assert len(sc.open_items(state)) == 2


def test_options_are_kept_for_every_kind_and_at_most_three() -> None:
    state = sc.State()
    _sync(
        state,
        [
            _item("q", kind="question", draft="d", options=["x", "y", "z"]),
            _item("g", kind="generic", options=["1", "2", "3", "4"]),
        ],
    )
    assert state.items["q"].options == ["x", "y", "z"]
    assert state.items["g"].options == ["1", "2", "3"]


def test_one_bad_item_is_rejected_and_the_rest_are_stored() -> None:
    """Review round 1 (S2): items, answered ids and posted replies are checked one by one."""
    state = sc.State()
    _sync(state, [_item("x")])
    got = _sync(
        state,
        [
            _item("a"),
            _item("bad id!"),
            "not an object",
            {k: v for k, v in _item("b").items() if k != "published_at"},
            _item("c", video="short"),
        ],
        answered=[123, {"id": "x"}, "x"],
        posted=[{"id": "a"}, "nope"],
    )
    assert (got["added"], got["rejected"]) == (1, 8)
    assert [e.id for e in sc.open_items(state)] == ["a"]
    assert state.items["x"].reason == "answered elsewhere"


def test_chunk_limits_refuse_an_oversized_chunk() -> None:
    """The addendum's limits: 100 items, 1,000 answered ids, 100 posted replies per chunk."""
    base = {"channel": "ae", "checked_at": NOW.isoformat(), "final": True}
    sc.SyncIn.model_validate(base | {"items": [{}] * 100, "posted": [{}] * 100})
    for over in ({"items": [{}] * 101}, {"answered": ["a"] * 1001}, {"posted": [{}] * 101}):
        with pytest.raises(ValueError, match="at most"):
            sc.SyncIn.model_validate(base | over)
    with pytest.raises(ValueError, match="final"):
        sc.SyncIn.model_validate({"channel": "ae", "checked_at": NOW.isoformat()})


def test_only_the_final_chunk_moves_the_check_time() -> None:
    state = sc.State()
    _sync(state, [_item("a")], final=False)
    assert "hc" not in state.checked_at
    _sync(state, [_item("b")], final=True, seen_ok=False)
    assert "hc" not in state.checked_at
    _sync(state, [], final=True)
    assert state.checked_at["hc"] == NOW


def test_posted_marks_the_item_replied_and_keeps_its_job_text() -> None:
    """Review round 1 (S4): the worker found the reply posted though its finish never landed."""
    state = sc.State()
    _sync(state, [_item("a", kind="question", draft="d"), _item("b", thread="Ta")])
    sc.queue_send(state, "a", "my reply", False, NOW)
    sc.take(state, AFTER_HOLD)
    got = _sync(state, [], posted=[{"id": "a", "reply_id": "Ta.r1"}])
    assert got["ignored_ids"] == []
    entry = state.items["a"]
    assert (entry.status, entry.reason, entry.reply_id) == ("done", "replied", "Ta.r1")
    assert (entry.sent_text, entry.job) == ("my reply", None)
    assert state.closed == [] and state.sent == []
    assert state.items["b"].status == "open"
    # Reported again (its finish still lost): now settled, so named in ignored_ids.
    again = _sync(
        state, [], posted=[{"id": "a", "reply_id": "Ta.r1"}, {"id": "gone", "reply_id": "R"}]
    )
    assert again["ignored_ids"] == ["a", "gone"]
    assert sc.view(state, NOW)["month"]["replied"] == 1


def test_posted_generic_closes_the_thread_and_joins_the_sent_lines() -> None:
    state = sc.State()
    _sync(
        state, [_item("g", kind="generic", options=["Thanks!", "b", "c"]), _item("h", thread="Tg")]
    )
    sc.queue_send(state, "g", "Thanks!", False, NOW)
    sc.take(state, NOW + timedelta(minutes=30))  # long past the lease: reads as SEND_LOST
    _sync(state, [], posted=[{"id": "g", "reply_id": "Tg.r"}])
    assert state.closed == ["Tg"] and state.sent == ["Thanks!"]
    assert (state.items["h"].status, state.items["h"].reason) == ("done", sc.THREAD_CLOSED)
    assert _sync(state, [_item("h", thread="Tg")])["ignored_ids"] == ["h"]


def test_posted_with_no_job_left_uses_the_ledger_close_and_text() -> None:
    """Contract addendum 2: the send failed or was lost before the worker found it posted, so no
    job is left; the posted entry's ``close`` and ``text`` stand in for it."""
    state = sc.State()
    _sync(
        state,
        [
            _item("q", kind="question", draft="d"),
            _item("q2", thread="Tq", kind="thanks", draft="d"),
            _item("g", kind="generic", options=["Thanks!", "b", "c"]),
            _item("r", kind="remark", draft="d"),
        ],
    )
    sc.queue_send(state, "q", "answer", False, NOW)
    run = sc.take(state, AFTER_HOLD)["run"]
    sc.finish(state, _done("q", run, ok=False, error="timed out"), NOW)
    assert state.items["q"].job is None
    got = _sync(
        state,
        [],
        posted=[
            {"id": "q", "reply_id": "Tq.r", "close": True, "text": "answer"},
            {"id": "g", "reply_id": "Tg.r", "text": "  Thanks!  "},
            {"id": "r", "reply_id": "Tr.r", "text": "x" * 3_000},
        ],
    )
    assert got["rejected"] == 0
    assert (state.items["q"].sent_text, state.items["q"].reply_id) == ("answer", "Tq.r")
    assert state.items["q2"].reason == sc.THREAD_CLOSED
    # A generic item closes without being asked, and its line joins the sent history.
    assert state.closed == ["Tq", "Tg"]
    assert state.sent == ["Thanks!"]
    # Not generic and no close: the thread stays open, the text is kept but cut to 2,000.
    assert "Tr" not in state.closed and len(state.items["r"].sent_text or "") == sc.MAX_DRAFT


def test_posted_prefers_the_job_left_over_the_ledger_fields() -> None:
    """An older worker sends neither field; a job still on the item always wins."""
    state = sc.State()
    _sync(state, [_item("a", kind="question", draft="d"), _item("b", kind="thanks", draft="d")])
    sc.queue_send(state, "a", "from the job", True, NOW)
    sc.take(state, AFTER_HOLD)
    _sync(state, [], posted=[{"id": "a", "reply_id": "Ta.r", "close": False, "text": "other"}])
    assert state.items["a"].sent_text == "from the job" and state.closed == ["Ta"]
    _sync(state, [], posted=[{"id": "b", "reply_id": "Tb.r"}])
    assert state.items["b"].sent_text is None and "Tb" not in state.closed and state.sent == []


def test_closing_a_thread_retires_its_other_items_but_not_a_taken_send() -> None:
    """Review round 1 (S1)."""
    state = sc.State()
    _sync(
        state,
        [
            _item("a", kind="question", draft="d"),
            _item("b", thread="Ta", kind="thanks", draft="d"),
            _item("c", thread="Ta", kind="remark", draft="d"),
            _item("d", thread="Ta", kind="question", draft="d"),
            _item("z", kind="thanks", draft="d"),
        ],
    )
    sc.queue_send(state, "d", "for d", False, NOW)
    taken_d = sc.take(state, AFTER_HOLD)
    sc.queue_send(state, "a", "closing", True, NOW + timedelta(minutes=1))
    sc.queue_redraft(state, "c", NOW + timedelta(minutes=2))
    job = sc.take(state, NOW + timedelta(minutes=3))
    assert job["id"] == "a"
    sc.finish(state, _done("a", job["run"], reply_id="Ta.r"), NOW)
    assert state.closed == ["Ta"]
    for cid in ("b", "c"):
        entry = state.items[cid]
        assert (entry.status, entry.reason, entry.job) == ("done", sc.THREAD_CLOSED, None)
    assert state.items["z"].status == "open"
    assert sc.take(state, NOW + timedelta(minutes=4)) == {}  # c's redraft was dropped
    # d's send was already taken: it stays open so its finish lands.
    sc.finish(state, _done("d", taken_d["run"], ok=False, error="quota"), NOW)
    assert state.items["d"].status == "open"
    for refused in (
        lambda: sc.queue_send(state, "d", "again", False, NOW),
        lambda: sc.queue_redraft(state, "d", NOW),
    ):
        with pytest.raises(sc.CommentsError, match="thread was closed") as err:
            refused()
        assert err.value.status == 409
    # A job already in a closed thread (an older file) is never handed out; Skip still works.
    state.items["d"].job = sc.Job(job="send", queued_at=NOW, text="x")
    assert sc.take(state, AFTER_HOLD) == {}
    state.items["d"].job = None
    sc.skip(state, "d", NOW)
    assert state.items["d"].status == "skipped"


def test_cancel_send_takes_back_a_queued_reply_only() -> None:
    """Review round 1 (S3)."""
    state = sc.State()
    _sync(state, [_item("a", kind="question", draft="d"), _item("b", kind="thanks", draft="d")])
    sc.queue_send(state, "a", "  my words  ", False, NOW)
    assert sc.view(state, NOW)["items"][0]["reply"] == "my words"
    assert sc.cancel_send(state, "a") == {"ok": True, "text": "my words"}
    row = sc.view(state, NOW)["items"][0]
    assert (row["state"], row["reply"]) == ("open", None)
    sc.queue_send(state, "a", "my words", False, NOW)
    sc.take(state, AFTER_HOLD)
    for cid, status, match in (
        ("a", 409, "already took"),
        ("b", 409, "no queued reply"),
        ("zz", 404, "not in the inbox"),
    ):
        with pytest.raises(sc.CommentsError, match=match) as err:
            sc.cancel_send(state, cid)
        assert err.value.status == status


def test_to_reply_leaves_out_sends_and_the_row_says_sending() -> None:
    """Review round 1 (S5): a queued or running send is not waiting on Reid."""
    state = sc.State()
    _sync(state, [_item("a", kind="question", draft="d"), _item("b", kind="thanks", draft="d")])
    sc.queue_send(state, "a", "reply", False, NOW)
    page = sc.view(state, NOW)
    assert (page["to_reply"], page["sending"]) == (1, 1)
    [row] = attention.comments_items(state, NOW)
    assert row["title"] == "YouTube comments: 1 to reply"
    assert row["meta"] == "1 thanks and remarks, 1 sending"
    assert row["comments"] == {"total": 1, "questions": 0, "sending": 1}
    # A send past its lease reads as an error: to reply again.
    sc.take(state, AFTER_HOLD)
    later = AFTER_HOLD + sc.LEASE
    assert sc.attention_counts(state, later)[:3] == (2, 1, 0)
    sc.queue_send(state, "b", "x", False, NOW)
    assert attention.comments_items(state, NOW) == []


def test_answering_the_newest_comment_never_resurfaces_a_dismissed_row() -> None:
    state = sc.State()
    _sync(state, [_item("a")])
    _sync(state, [_item("b")], at=NOW + timedelta(minutes=15))
    [row] = attention.comments_items(state, NOW)
    compare = attention_dismissals.COMPARATORS["yt-comments"]
    sc.skip(state, "b", NOW)
    [after] = attention.comments_items(state, NOW)
    assert compare(row["state"], after["state"]) is None
    _sync(state, [_item("c")], at=NOW + timedelta(minutes=30))
    [newer] = attention.comments_items(state, NOW)
    assert compare(row["state"], newer["state"]) == "a new comment came in"


# ── view ────────────────────────────────────────────────────────────────────


def test_view_puts_questions_first_then_oldest_and_counts() -> None:
    state = sc.State()
    _sync(
        state,
        [
            _item("old", kind="thanks", published_at=(NOW - timedelta(days=30)).isoformat()),
            _item("q2", kind="question", published_at=(NOW - timedelta(days=2)).isoformat()),
            _item("q1", kind="question", published_at=(NOW - timedelta(days=9)).isoformat()),
            _item("new", published_at=(NOW - timedelta(days=1)).isoformat()),
        ],
    )
    sc.skip(state, "old", NOW)
    _sync(state, [_item("x", kind="noise")])
    got = sc.view(state, NOW)
    assert [r["id"] for r in got["items"]] == ["q1", "q2", "x", "new"]
    assert got["counts"] == {
        "question": 2,
        "remark": 0,
        "thanks": 0,
        "generic": 0,
        "noise": 1,
        "unclassified": 1,
    }
    assert got["checked_at"] == {"ae": None, "hc": "2026-12-10T16:15:00Z"}
    assert got["month"] == {"replied": 0, "skipped": 1}
    assert got["items"][0]["state"] == "open"


# ── send, lease and finish ──────────────────────────────────────────────────


def test_send_lifecycle_queued_sending_done_and_sent_history() -> None:
    state = sc.State()
    _sync(state, [_item("g", kind="generic", options=["a", "b", "c"])])
    sc.queue_send(state, "g", "  Thanks for watching!  ", False, NOW)
    assert sc.view(state, NOW)["items"][0]["state"] == "queued"
    with pytest.raises(sc.CommentsError) as err:
        sc.queue_send(state, "g", "again", False, NOW)
    assert err.value.status == 409
    job = sc.take(state, AFTER_HOLD)
    assert job["text"] == "Thanks for watching!" and job["parent"] == "Tg"
    assert sc.view(state, NOW)["items"][0]["state"] == "sending"
    assert sc.take(state, AFTER_HOLD) == {}
    sc.finish(state, _done("g", job["run"], reply_id="Ugx.reply"), NOW)
    entry = state.items["g"]
    assert (entry.status, entry.reason, entry.reply_id) == ("done", "replied", "Ugx.reply")
    assert sc.sent_lines(state) == {"lines": ["Thanks for watching!"]}
    assert sc.view(state, NOW)["month"]["replied"] == 1


def test_only_generic_lines_join_the_sent_history() -> None:
    state = sc.State()
    _sync(state, [_item("q", kind="question", draft="d")])
    sc.queue_send(state, "q", "Here is the deck.", False, NOW)
    sc.finish(state, _done("q", sc.take(state, AFTER_HOLD)["run"]), NOW)
    assert state.sent == [] and state.closed == []


def test_stale_run_is_409_and_a_send_error_reopens_the_item() -> None:
    state = sc.State()
    _sync(state, [_item("a", kind="question", draft="d")])
    sc.queue_send(state, "a", "reply", True, NOW)
    job = sc.take(state, AFTER_HOLD)
    with pytest.raises(sc.CommentsError) as err:
        sc.finish(state, _done("a", "r_wrong"), NOW)
    assert err.value.status == 409
    sc.finish(state, _done("a", job["run"], ok=False, error="quota " * 100), NOW)
    row = sc.view(state, NOW)["items"][0]
    assert row["state"] == "error" and len(row["error"]) <= sc.MAX_ERROR
    assert state.closed == []
    sc.queue_send(state, "a", "reply", False, NOW)  # an error item can be sent again
    with pytest.raises(sc.CommentsError):
        sc.finish(state, _done("a", job["run"]), NOW)  # the old run is stale now


def test_a_send_past_its_lease_is_never_handed_out_again_but_still_finishes() -> None:
    state = sc.State()
    _sync(state, [_item("a", kind="question", draft="d")])
    sc.queue_send(state, "a", "reply", False, NOW)
    job = sc.take(state, AFTER_HOLD)
    later = AFTER_HOLD + sc.LEASE + timedelta(seconds=1)
    assert sc.take(state, later) == {}
    row = sc.view(state, later)["items"][0]
    assert row["state"] == "error" and row["error"] == sc.SEND_LOST
    sc.finish(state, _done("a", job["run"], reply_id="R"), later)
    assert state.items["a"].status == "done"


def test_a_redraft_past_its_lease_is_handed_out_again_with_a_new_run() -> None:
    state = sc.State()
    _sync(state, [_item("a", kind="question", draft="first")])
    sc.queue_redraft(state, "a", NOW)
    assert sc.view(state, NOW)["items"][0]["redrafting"] is True
    first = sc.take(state, NOW)
    assert first["job"] == "redraft" and first["avoid"] == ["first"]
    assert first["item"]["id"] == "a"
    assert sc.take(state, NOW + timedelta(minutes=5)) == {}
    second = sc.take(state, NOW + sc.LEASE)
    assert second["run"] != first["run"]
    with pytest.raises(sc.CommentsError):
        sc.finish(state, _done("a", first["run"]), NOW)
    sc.finish(
        state,
        _done("a", second["run"], kind="generic", draft=None, options=["x", "y", "z"]),
        NOW,
    )
    entry = state.items["a"]
    assert (entry.kind, entry.options, entry.job) == ("generic", ["x", "y", "z"], None)


def test_a_redraft_error_keeps_the_old_draft() -> None:
    state = sc.State()
    _sync(state, [_item("a", kind="question", draft="first")])
    sc.queue_redraft(state, "a", NOW)
    run = sc.take(state, AFTER_HOLD)["run"]
    sc.finish(state, _done("a", run, ok=False, error="claude timed out"), NOW)
    entry = state.items["a"]
    assert (entry.draft, entry.error) == ("first", "claude timed out")


@pytest.mark.parametrize("text", ["", "   ", "x" * (sc.MAX_DRAFT + 1)])
def test_send_text_is_one_to_two_thousand_characters(text: str) -> None:
    state = sc.State()
    _sync(state, [_item("a")])
    with pytest.raises(sc.CommentsError) as err:
        sc.queue_send(state, "a", text, False, NOW)
    assert err.value.status == 422


def test_skip_and_unknown_ids() -> None:
    state = sc.State()
    _sync(state, [_item("a")])
    sc.skip(state, "a", NOW)
    with pytest.raises(sc.CommentsError) as err:
        sc.skip(state, "a", NOW)
    assert err.value.status == 409
    with pytest.raises(sc.CommentsError) as err:
        sc.queue_redraft(state, "nope", NOW)
    assert err.value.status == 404


def test_the_store_saves_beside_the_social_file(tmp_path: Path) -> None:
    store = sc.CommentsStore(tmp_path / sc.DATA_FILE_NAME)
    store.mutate(lambda s: _sync(s, [_item("a")]))
    assert store.read().items["a"].text == "Where is the link?"
    (tmp_path / sc.DATA_FILE_NAME).write_text("{not json", encoding="utf-8")
    with pytest.raises(sc.CommentsSaveError):
        store.read()


# ── Needs you ───────────────────────────────────────────────────────────────


def test_needs_you_row_counts_and_comes_back_on_a_new_comment() -> None:
    state = sc.State()
    assert attention.comments_items(state, NOW) == []
    _sync(state, [_item("a", kind="question"), _item("b", kind="thanks"), _item("c")])
    [row] = attention.comments_items(state, NOW)
    assert row["kind"] == "yt-comments" and row["source"] == "social"
    assert row["title"] == "YouTube comments: 3 to reply"
    assert row["meta"] == "1 question, 2 thanks and remarks"
    assert row["tone"] == "review" and "review" not in row["actions"]
    assert row["dismissible"] is True
    old = row["state"]
    _sync(state, [], channel="ae")
    assert attention_dismissals.COMPARATORS["yt-comments"](old, row["state"]) is None
    _sync(state, [_item("d")], at=NOW + timedelta(minutes=15))
    [again] = attention.comments_items(state, NOW)
    assert attention_dismissals.COMPARATORS["yt-comments"](old, again["state"])


# ── routes ──────────────────────────────────────────────────────────────────


async def test_the_comment_routes_run_end_to_end(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    del ae_admins
    sync = {
        "channel": "ae",
        "checked_at": datetime.now(UTC).isoformat(),
        "items": [_item("g", channel="ae", kind="generic", options=["a", "b", "c"])],
        "final": True,
    }
    got = await client.post("/v1/ae/social/comments/sync", json=sync, headers=OWNER)
    assert got.status_code == 200 and got.json()["added"] == 1, got.text
    page = (await client.get("/v1/ae/social/comments", headers=OWNER)).json()
    assert [r["id"] for r in page["items"]] == ["g"] and page["checked_at"]["ae"]
    bad = await client.post(
        "/v1/ae/social/comments/send", json={"id": "g", "text": "  "}, headers=OWNER
    )
    assert bad.status_code == 422
    sent = await client.post(
        "/v1/ae/social/comments/send", json={"id": "g", "text": "b", "close": False}, headers=OWNER
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["hold_until"]
    again = await client.post(
        "/v1/ae/social/comments/send", json={"id": "g", "text": "b"}, headers=OWNER
    )
    assert again.status_code == 409
    # Inside the undo window nothing is handed out; just after it, the send is.
    assert (await client.post("/v1/ae/social/comments/take", json={}, headers=OWNER)).json() == {}
    after_hold = datetime.fromisoformat(sent.json()["hold_until"]) + timedelta(seconds=1)
    monkeypatch.setattr(social, "utcnow", lambda: after_hold)
    job = (await client.post("/v1/ae/social/comments/take", json={}, headers=OWNER)).json()
    assert job["job"] == "send" and job["close"] is True
    stale = {"id": "g", "run": "r_old", "ok": True}
    assert (
        await client.post("/v1/ae/social/comments/done", json=stale, headers=OWNER)
    ).status_code == 409
    done = {"id": "g", "run": job["run"], "ok": True, "reply_id": "Ugx.r"}
    assert (
        await client.post("/v1/ae/social/comments/done", json=done, headers=OWNER)
    ).status_code == 200
    lines = (await client.post("/v1/ae/social/comments/sent", json={}, headers=OWNER)).json()
    assert lines == {"lines": ["b"]}
    page = (await client.get("/v1/ae/social/comments", headers=OWNER)).json()
    assert page["items"] == [] and page["month"]["replied"] == 1


async def test_skip_and_redraft_routes(client: httpx.AsyncClient, ae_admins: set[str]) -> None:
    del ae_admins
    sync = {
        "channel": "hc",
        "checked_at": NOW.isoformat(),
        "items": [_item("a"), _item("b")],
        "final": True,
    }
    await client.post("/v1/ae/social/comments/sync", json=sync, headers=OWNER)
    ok = await client.post("/v1/ae/social/comments/redraft", json={"id": "a"}, headers=OWNER)
    assert ok.status_code == 200, ok.text
    assert (
        await client.post("/v1/ae/social/comments/skip", json={"id": "b"}, headers=OWNER)
    ).status_code == 200
    page = (await client.get("/v1/ae/social/comments", headers=OWNER)).json()
    assert [(r["id"], r["redrafting"]) for r in page["items"]] == [("a", True)]
    missing = await client.post("/v1/ae/social/comments/skip", json={"id": "zz"}, headers=OWNER)
    assert missing.status_code == 404


async def test_cancel_route_and_a_bad_item_never_fail_the_sync(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    del ae_admins
    sync = {
        "channel": "hc",
        "checked_at": NOW.isoformat(),
        "items": [_item("a", kind="question", draft="d"), {"id": "a b"}],
        "final": True,
    }
    got = await client.post("/v1/ae/social/comments/sync", json=sync, headers=OWNER)
    assert got.status_code == 200, got.text
    assert (got.json()["added"], got.json()["rejected"]) == (1, 1)
    await client.post("/v1/ae/social/comments/send", json={"id": "a", "text": "hi"}, headers=OWNER)
    back = await client.post("/v1/ae/social/comments/cancel", json={"id": "a"}, headers=OWNER)
    assert back.status_code == 200 and back.json() == {"ok": True, "text": "hi"}
    again = await client.post("/v1/ae/social/comments/cancel", json={"id": "a"}, headers=OWNER)
    assert again.status_code == 409


async def test_the_sync_route_takes_a_256_kb_body(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    """The addendum: the route accepts bodies of at least 256 KB (the worker sends 200 KB)."""
    del ae_admins
    items = [_item(f"c{n}", text="é" * 2_000, video_title="t" * 300) for n in range(100)]
    body = {"channel": "ae", "checked_at": NOW.isoformat(), "items": items, "final": True}
    raw = json.dumps(body, ensure_ascii=False).encode()
    assert len(raw) > 256 * 1024
    got = await client.post(
        "/v1/ae/social/comments/sync",
        content=raw,
        headers=OWNER | {"content-type": "application/json"},
    )
    assert got.status_code == 200, got.text[:200]
    assert got.json()["added"] == 100


async def test_the_comment_routes_are_admin_only(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    del ae_admins
    assert (await client.get("/v1/ae/social/comments", headers=OTHER_USER)).status_code == 403
    for path, payload in (
        ("/v1/ae/social/comments/send", {"id": "a", "text": "x"}),
        ("/v1/ae/social/comments/skip", {"id": "a"}),
        ("/v1/ae/social/comments/redraft", {"id": "a"}),
        ("/v1/ae/social/comments/cancel", {"id": "a"}),
        (
            "/v1/ae/social/comments/sync",
            {"channel": "ae", "checked_at": NOW.isoformat(), "final": True},
        ),
        ("/v1/ae/social/comments/send-many", {"items": [{"id": "a", "text": "x"}]}),
        ("/v1/ae/social/comments/cancel-many", {"ids": ["a"]}),
        ("/v1/ae/social/comments/wait", {}),
        ("/v1/ae/social/comments/take", {}),
        ("/v1/ae/social/comments/done", {"id": "a", "run": "r", "ok": True}),
        ("/v1/ae/social/comments/sent", {}),
    ):
        refused = await client.post(path, json=payload, headers=OTHER_USER)
        assert refused.status_code == 403, (path, refused.text)


# ── the relay ───────────────────────────────────────────────────────────────


SETTINGS = omni.Settings(server_url="https://omni.test", token="secret-token-4")


def _recorder(
    answer: dict[str, Any], status: int = 200
) -> tuple[list[tuple[str, Any]], httpx.MockTransport]:
    seen: list[tuple[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(status, json=answer)

    return seen, httpx.MockTransport(handler)


class _Pipe(io.StringIO):
    def isatty(self) -> bool:
        return False


async def test_yt_sync_posts_stdin_and_prints_one_line() -> None:
    seen, transport = _recorder({"ok": True, "added": 1, "updated": 0, "ignored": 0})
    out = io.StringIO()
    body = {"channel": "ae", "checked_at": NOW.isoformat(), "items": []}
    code = await social_relay.run_yt_sync(
        SETTINGS, stdin=_Pipe(json.dumps(body)), transport=transport, out=out
    )
    assert code == 0 and seen == [("/v1/ae/social/comments/sync", body)]
    assert json.loads(out.getvalue())["added"] == 1
    assert "secret-token-4" not in out.getvalue()
    out = io.StringIO()
    code = await social_relay.run_yt_sync(
        SETTINGS, stdin=_Pipe("not json"), transport=transport, out=out
    )
    assert code == 2 and len(seen) == 1


async def test_yt_take_and_sent_print_the_answer() -> None:
    job = {"job": "send", "id": "a", "run": "r_1", "channel": "hc", "parent": "T", "text": "x"}
    seen, transport = _recorder(job)
    out = io.StringIO()
    assert await social_relay.run_yt_take(SETTINGS, transport=transport, out=out) == 0
    assert json.loads(out.getvalue()) == job and seen[0][0] == "/v1/ae/social/comments/take"
    seen, transport = _recorder({"lines": ["Thanks!"]})
    out = io.StringIO()
    assert await social_relay.run_yt_sent(SETTINGS, transport=transport, out=out) == 0
    assert json.loads(out.getvalue()) == {"lines": ["Thanks!"]}


async def test_yt_finish_merges_stdin_and_exits_3_on_a_stale_run() -> None:
    seen, transport = _recorder({"ok": True})
    out = io.StringIO()
    code = await social_relay.run_yt_finish(
        "Ugx.a",
        "r_1",
        None,
        SETTINGS,
        stdin=_Pipe(json.dumps({"reply_id": "Ugx.r", "junk": 1})),
        transport=transport,
        out=out,
    )
    assert code == 0
    assert seen[-1] == (
        "/v1/ae/social/comments/done",
        {"id": "Ugx.a", "run": "r_1", "ok": True, "reply_id": "Ugx.r"},
    )
    code = await social_relay.run_yt_finish(
        "Ugx.a", "r_1", "e" * 400, SETTINGS, stdin=_Pipe(""), transport=transport, out=out
    )
    assert code == 0 and seen[-1][1]["error"] == "e" * sc.MAX_ERROR
    assert (
        await social_relay.run_yt_finish(
            "bad id", "r_1", None, SETTINGS, stdin=_Pipe(""), transport=transport, out=out
        )
        == 2
    )
    _, refusing = _recorder({"error": {"message": "stale"}}, status=409)
    out = io.StringIO()
    code = await social_relay.run_yt_finish(
        "Ugx.a", "r_1", None, SETTINGS, stdin=_Pipe(""), transport=refusing, out=out
    )
    assert code == 3 and "409" in out.getvalue()


def test_main_knows_the_yt_commands() -> None:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert social_relay.main(["capabilities"]) == 0
    assert json.loads(out.getvalue())["yt_comments"] is True


# ── round 2 (2026-12-15): replies, quick, hold, paging, wait ────────────────


def _thanks(cid: str, **over: Any) -> dict[str, Any]:
    return _item(cid, kind="thanks", text="Great video, thank you!", draft=f"Thanks {cid}!") | over


def test_replies_come_from_options_then_the_draft_then_nothing() -> None:
    state = sc.State()
    _sync(
        state,
        [
            _item("q", kind="question", draft="d", options=["x", "y", "z", "extra"]),
            _item("d", kind="remark", draft="only the draft"),
            _item("n", kind="noise"),
            _item("b", kind="thanks", draft="d", options=["", "  "]),
        ],
    )
    rows = {r["id"]: r for r in sc.view(state, NOW)["items"]}
    assert rows["q"]["replies"] == ["x", "y", "z"] and rows["q"]["draft"] == "d"
    assert rows["d"]["replies"] == ["only the draft"] and rows["d"]["options"] is None
    assert rows["n"]["replies"] == [] and rows["b"]["replies"] == ["d"]


def test_an_old_stored_file_loads_as_it_is() -> None:
    old = {
        "items": {
            "a": {
                "id": "a",
                "channel": "hc",
                "thread": "Ta",
                "parent": "Ta",
                "video": "-Qw4w9WgXcQ",
                "published_at": NOW.isoformat(),
                "kind": "question",
                "draft": "d",
                "job": {"job": "send", "queued_at": NOW.isoformat(), "text": "hi"},
            }
        }
    }
    state = sc.State.model_validate(old)
    [row] = sc.view(state, NOW)["items"]
    assert (row["replies"], row["hold_until"], row["state"]) == (["d"], None, "queued")
    assert sc.take(state, NOW)["job"] == "send"  # no not_before: handed out at once


def test_quick_rules() -> None:
    state = sc.State()
    _sync(
        state,
        [
            _thanks("t"),
            _thanks("g", kind="generic", options=["a", "b", "c"]),
            _thanks("r", kind="remark"),
            _thanks("q", kind="question"),
            _thanks("n", kind="noise"),
            _thanks("ask", text="Thanks! Where is the code?"),
            _thanks("url", text="Thanks, see https://example.com/a?b=1&c=2 for more"),
            _thanks("www", text="Thanks www.example.com/x?y=1"),
            _thanks("needs", needs="the link"),
            _thanks("blank", needs="   "),
            _thanks("noreply", draft=None),
            _thanks("closed", thread="Tdone"),
        ],
    )
    state.closed.append("Tdone")
    got = {r["id"]: r["quick"] for r in sc.view(state, NOW)["items"]}
    assert got == {
        "t": True,
        "g": True,
        "r": True,
        "q": False,
        "n": False,
        "ask": False,
        "url": False,  # a link in the comment (2026-12-15, security review)
        "www": False,
        "needs": False,
        "blank": True,
        "noreply": False,
        "closed": False,
    }
    sc.queue_send(state, "t", "Thanks!", False, NOW)
    assert next(r for r in sc.view(state, NOW)["items"] if r["id"] == "t")["quick"] is False


def test_a_send_is_held_until_its_window_ends_and_cancel_works_in_and_after_it() -> None:
    state = sc.State()
    _sync(state, [_thanks("a"), _thanks("b"), _thanks("c")])
    hold = sc.queue_send(state, "a", "hi", False, NOW)
    assert hold == NOW + sc.SEND_HOLD
    row = sc.view(state, NOW)["items"][0]
    assert row["hold_until"] == "2026-12-10T16:15:05Z" and row["state"] == "queued"
    assert sc.take(state, NOW + timedelta(seconds=4)) == {}
    assert sc.view(state, hold)["items"][0]["hold_until"] is None  # the window is over
    assert sc.cancel_send(state, "a") == {"ok": True, "text": "hi"}  # inside the window
    sc.queue_send(state, "b", "yo", False, NOW)
    assert sc.take(state, hold)["id"] == "b"  # right at the end of the window
    with pytest.raises(sc.CommentsError) as err:
        sc.cancel_send(state, "b")  # taken: never pulled back
    assert err.value.status == 409
    sc.queue_send(state, "c", "late", False, NOW)
    assert sc.cancel_send(state, "c")["text"] == "late"  # after the window, before the take


def test_take_hands_out_sends_before_redrafts_then_oldest_first() -> None:
    state = sc.State()
    _sync(state, [_thanks("a"), _thanks("b"), _thanks("c"), _thanks("d")])
    sc.queue_redraft(state, "a", NOW)
    sc.queue_redraft(state, "b", NOW + timedelta(seconds=1))
    sc.queue_send(state, "d", "d!", False, NOW + timedelta(seconds=2))
    sc.queue_send(state, "c", "c!", False, NOW + timedelta(seconds=3))
    later = NOW + timedelta(minutes=1)
    assert [sc.take(state, later)["id"] for _ in range(4)] == ["d", "c", "a", "b"]
    assert sc.take(state, later) == {}


def test_send_many_checks_each_item_and_shares_one_window() -> None:
    state = sc.State()
    _sync(
        state,
        [
            _thanks("t1"),
            _thanks("t2", kind="remark"),
            _thanks("g", kind="generic", options=["a", "b", "c"]),
            _thanks("late"),
            _thanks("asks", text="Thanks, but why?"),
        ],
    )
    # "late" stopped being quick since the list was read: a question arrived in the text.
    state.items["late"].text = "Thanks. And how?"
    out = sc.send_many(
        state,
        [
            {"id": "t1", "text": " Thank you! "},
            {"id": "late", "text": "x"},
            {"id": "nope", "text": "x"},
            {"id": "asks", "text": "x"},
            "junk",
            {"id": "t2"},
            {"id": "bad id!", "text": "x"},
            {"id": "t2", "text": "   "},
            {"id": "g", "text": "Cheers"},
            {"id": "t1", "text": "twice"},
        ],
        NOW,
    )
    assert out["ok"] is True and out["sent"] == ["t1", "g"]
    assert out["hold_until"] == "2026-12-10T16:15:05Z"
    refused = {r["id"]: r["error"] for r in out["refused"]}
    assert set(refused) >= {"late", "nope", "asks", "t2", "t1", "bad id!", ""}
    assert all(refused.values()) and len(out["refused"]) == 8
    t1, g = state.items["t1"].job, state.items["g"].job
    assert t1 and g and t1.text == "Thank you!" and t1.not_before == g.not_before
    assert (t1.close, g.close) == (False, True)  # a generic closes its thread, thanks does not
    assert state.items["t2"].job is None and state.items["late"].job is None
    nothing = sc.send_many(state, [{"id": "nope", "text": "x"}], NOW)
    assert nothing["sent"] == [] and nothing["hold_until"] is None


def test_cancel_many_takes_back_what_it_can() -> None:
    state = sc.State()
    _sync(state, [_thanks("a"), _thanks("b"), _thanks("c")])
    sc.send_many(
        state, [{"id": "a", "text": "A"}, {"id": "b", "text": "B"}, {"id": "c", "text": "C"}], NOW
    )
    assert sc.take(state, AFTER_HOLD)["id"] == "a"
    out = sc.cancel_many(state, ["a", "b", "nope", "bad id!", 7, "c"])
    assert out["ok"] is True and out["cancelled"] == ["b", "c"]
    assert [r["id"] for r in out["refused"]] == ["a", "nope", "bad id!", ""]
    assert all(r["error"] for r in out["refused"])
    assert state.items["b"].job is None and state.items["a"].job is not None


def test_an_old_worker_still_syncs_and_finishes() -> None:
    state = sc.State()
    old_item = {k: v for k, v in _item("a", kind="question", draft="d").items() if k != "options"}
    assert _sync(state, [old_item])["added"] == 1
    sc.queue_send(state, "a", "reply", False, NOW)
    job = sc.take(state, AFTER_HOLD)
    sc.finish(state, sc.DoneIn.model_validate({"id": "a", "run": job["run"], "ok": True}), NOW)
    assert state.items["a"].status == "done"
    _sync(state, [_item("b", kind="question", draft="d")])
    sc.queue_redraft(state, "b", NOW)
    job = sc.take(state, NOW)
    body = {"id": "b", "run": job["run"], "ok": True, "kind": "question", "draft": "new"}
    sc.finish(state, sc.DoneIn.model_validate(body), NOW)
    assert (state.items["b"].draft, state.items["b"].options) == ("new", None)


def test_a_new_draft_without_a_set_does_not_keep_an_old_set_on_top() -> None:
    state = sc.State()
    _sync(state, [_item("a", kind="thanks", draft="d", options=["1", "2", "3"])])
    _sync(state, [_item("a", kind="thanks", draft="fresh")])
    assert sc.replies_of(state.items["a"]) == ["fresh"]


def _long_list(count: int = 200) -> sc.State:
    state = sc.State()
    items = [
        _item(
            f"c{n:03d}",
            kind="question" if n % 7 == 0 else "thanks",
            text=f"{n:03d} " + "long words " * 700,
            published_at=(NOW - timedelta(minutes=n)).isoformat(),
            draft="d" * 500,
            options=["a" * 600, "b" * 300, "c" * 50],
        )
        for n in range(count)
    ]
    for start in range(0, len(items), 50):
        _sync(state, items[start : start + 50])
    return state


def _pages(state: sc.State, now: datetime = NOW) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    after = None
    while True:
        page = sc.view(state, now, after=after)
        pages.append(page)
        assert len(json.dumps(page)) <= sc.RESPONSE_CAP
        after = page["next"]
        if after is None:
            return pages
        assert len(pages) < 500


def test_paging_returns_every_row_once_with_whole_text() -> None:
    state = _long_list()
    pages = _pages(state)
    ids = [r["id"] for page in pages for r in page["items"]]
    assert len(pages) > 10 and sorted(ids) == sorted(state.items) and len(set(ids)) == 200
    assert ids == [e.id for e in sc.open_items(state)]
    for page in pages:
        for row in page["items"]:
            assert row["text"] == state.items[row["id"]].text and "clipped" not in row
        assert page["counts"] == pages[0]["counts"] and page["to_reply"] == 200
        assert page["live"] is False and page["month"] == pages[0]["month"]
    assert pages[-1]["next"] is None


def test_paging_survives_a_row_answered_between_two_pages() -> None:
    state = _long_list()
    first = sc.view(state, NOW)
    assert first["next"] is not None
    last_shown = first["items"][-1]["id"]
    seen = [r["id"] for r in first["items"]]
    after = first["next"]
    # The last row of page one is answered, and a row on a later page is skipped, meanwhile.
    sc.skip(state, last_shown, NOW)
    expected_next = [e.id for e in sc.open_items(state) if sc._order(e) > sc.decode_cursor(after)]
    sc.skip(state, expected_next[3], NOW)
    rest: list[str] = []
    while after is not None:
        page = sc.view(state, NOW, after=after)
        rest += [r["id"] for r in page["items"]]
        after = page["next"]
    assert seen + rest == [i for i in [*seen, *expected_next] if i != expected_next[3]]
    assert len(set(seen + rest)) == len(seen + rest)


def test_a_row_too_big_for_a_page_alone_is_the_only_one_clipped() -> None:
    state = sc.State()
    _sync(
        state,
        [
            _item(
                "big",
                text="w" * 10_000,
                draft="d" * 2_000,
                options=["x" * 2_000] * 3,
                published_at=(NOW - timedelta(days=9)).isoformat(),
            )
            for _ in range(1)
        ]
        + [_item("small", text="short")],
    )
    state.items["big"].text = "w" * 10_000
    # Nine of the same size would not fit one page, but each is whole when it fits.
    for n in range(8):
        _sync(state, [_item(f"m{n}", text="m" * 3_000, published_at=NOW.isoformat())])
    pages = _pages(state)
    rows = [r for p in pages for r in p["items"]]
    assert sorted(r["id"] for r in rows) == sorted(state.items)
    assert not any(r.get("clipped") for r in rows)
    # A row that cannot fit even alone (more than the cap) is trimmed and marked.
    state.items["big"].text = "w" * 10_000
    state.items["big"].options = ["x" * 2_000] * 3
    tiny = sc.RESPONSE_CAP
    try:
        sc.RESPONSE_CAP = social.MARGIN + 3_000
        page = sc.view(state, NOW)
    finally:
        sc.RESPONSE_CAP = tiny
    assert page["items"][0].get("clipped") is True and page["next"] is not None


def test_a_bad_cursor_is_refused_and_a_forged_one_is_harmless() -> None:
    state = _long_list(3)
    with pytest.raises(sc.CommentsError) as err:
        sc.view(state, NOW, after="not-a-cursor!")
    assert err.value.status == 422
    forged = sc.encode_cursor(sc.open_items(state)[-1])
    assert sc.view(state, NOW, after=forged)["items"] == []


def test_the_view_says_whether_the_worker_is_live() -> None:
    store = sc.CommentsStore()
    assert store.is_live(NOW) is False
    store.touch_live(NOW)
    assert store.is_live(NOW + timedelta(seconds=89)) and not store.is_live(
        NOW + timedelta(seconds=91)
    )
    assert sc.view(sc.State(), NOW, live=True)["live"] is True


# ── wait ────────────────────────────────────────────────────────────────────


async def test_wait_returns_at_once_when_a_job_is_ready() -> None:
    store = sc.CommentsStore()
    store.mutate(lambda s: _sync(s, [_thanks("a")]))
    store.mutate(lambda s: sc.queue_redraft(s, "a", social.utcnow()))
    started = asyncio.get_running_loop().time()
    assert await sc.wait_for_job(store, timeout=10) is True
    assert asyncio.get_running_loop().time() - started < 1


async def test_wait_times_out_with_false_and_leaves_no_waiter() -> None:
    store = sc.CommentsStore()
    store.mutate(lambda s: _sync(s, [_thanks("a")]))
    started = asyncio.get_running_loop().time()
    assert await sc.wait_for_job(store, timeout=0.3) is False
    assert 0.25 < asyncio.get_running_loop().time() - started < 2
    assert store._waiters == set()


async def test_wait_wakes_at_once_on_a_queued_job() -> None:
    store = sc.CommentsStore()
    store.mutate(lambda s: _sync(s, [_thanks("a")]))
    waiter = asyncio.create_task(sc.wait_for_job(store, timeout=20))
    await asyncio.sleep(0.2)
    assert not waiter.done()
    started = asyncio.get_running_loop().time()
    await asyncio.to_thread(store.mutate, lambda s: sc.queue_redraft(s, "a", social.utcnow()))
    assert await asyncio.wait_for(waiter, 3) is True
    assert asyncio.get_running_loop().time() - started < 1  # not the 5 s re-read


async def test_wait_wakes_when_a_held_send_comes_due() -> None:
    store = sc.CommentsStore()
    store.mutate(lambda s: _sync(s, [_thanks("a")]))
    now = social.utcnow()
    store.mutate(
        lambda s: sc.queue_send(s, "a", "hi", False, now, hold_until=now + timedelta(seconds=0.6))
    )
    started = asyncio.get_running_loop().time()
    assert await sc.wait_for_job(store, timeout=20) is True
    took = asyncio.get_running_loop().time() - started
    assert 0.4 < took < 2.5  # at the end of the window, not the 5 s re-read and not at once


async def test_wait_ends_when_the_client_goes_or_the_server_stops_and_when_cancelled() -> None:
    store = sc.CommentsStore()
    calls = {"n": 0}

    async def gone() -> bool:
        calls["n"] += 1
        return calls["n"] > 1

    assert await sc.wait_for_job(store, timeout=20, stop=gone) is False
    assert await sc.wait_for_job(store, timeout=20, stop=lambda: True) is False
    task = asyncio.create_task(sc.wait_for_job(store, timeout=20))
    await asyncio.sleep(0.1)
    assert len(store._waiters) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert store._waiters == set()


async def test_a_disabled_wait_only_waits() -> None:
    store = sc.CommentsStore()
    store.mutate(lambda s: _sync(s, [_thanks("a")]))
    store.mutate(lambda s: sc.queue_redraft(s, "a", social.utcnow()))
    assert await sc.wait_for_job(store, timeout=0.2, enabled=False) is False
    assert store._waiters == set()


async def test_wait_does_not_read_the_file_in_a_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    store = sc.CommentsStore()
    reads = {"n": 0}
    real = store.read

    def counting() -> sc.State:
        reads["n"] += 1
        return real()

    monkeypatch.setattr(store, "read", counting)
    assert await sc.wait_for_job(store, timeout=2.5) is False
    assert reads["n"] <= 2


# ── round 2 routes and relay ────────────────────────────────────────────────


async def test_the_round_two_routes_end_to_end(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    del ae_admins
    sync = {
        "channel": "hc",
        "checked_at": datetime.now(UTC).isoformat(),
        "items": [_thanks("a"), _thanks("b"), _thanks("c", kind="question")],
        "final": True,
    }
    await client.post("/v1/ae/social/comments/sync", json=sync, headers=OWNER)
    page = (await client.get("/v1/ae/social/comments", headers=OWNER)).json()
    assert page["live"] is False and page["next"] is None
    assert {r["id"]: r["quick"] for r in page["items"]} == {"a": True, "b": True, "c": False}
    bad = await client.get("/v1/ae/social/comments?after=zzz", headers=OWNER)
    assert bad.status_code == 422
    many = await client.post(
        "/v1/ae/social/comments/send-many",
        json={"items": [{"id": "a", "text": "A"}, {"id": "c", "text": "C"}, "junk"]},
        headers=OWNER,
    )
    assert many.status_code == 200, many.text
    got = many.json()
    assert got["sent"] == ["a"] and len(got["refused"]) == 2 and got["hold_until"]
    for body in ({"items": []}, {"items": [{}] * 101}, {"nope": 1}):
        assert (
            await client.post("/v1/ae/social/comments/send-many", json=body, headers=OWNER)
        ).status_code == 422
    undo = await client.post(
        "/v1/ae/social/comments/cancel-many", json={"ids": ["a", "b"]}, headers=OWNER
    )
    assert undo.json()["cancelled"] == ["a"] and undo.json()["refused"][0]["id"] == "b"
    assert (
        await client.post("/v1/ae/social/comments/cancel-many", json={"ids": []}, headers=OWNER)
    ).status_code == 422
    # wait: nothing to take yet, so it answers false after its (shortened) wait and marks live.
    monkeypatch.setattr(sc, "WAIT_SECONDS", 0.3)
    waited = await client.post("/v1/ae/social/comments/wait", json={}, headers=OWNER)
    assert waited.json() == {"ready": False}
    assert (await client.get("/v1/ae/social/comments", headers=OWNER)).json()["live"] is True
    monkeypatch.setattr(sc, "SEND_HOLD", timedelta(seconds=1))
    monkeypatch.setattr(sc, "WAIT_SECONDS", 20)
    # Timed from before the send: its undo window runs while a slow machine gets to the wait.
    started = asyncio.get_running_loop().time()
    await client.post("/v1/ae/social/comments/send", json={"id": "b", "text": "B"}, headers=OWNER)
    ready = await client.post("/v1/ae/social/comments/wait", json={}, headers=OWNER)
    took = asyncio.get_running_loop().time() - started
    assert ready.json() == {"ready": True} and 0.5 < took < 4  # the undo window, then at once
    taken = (await client.post("/v1/ae/social/comments/take", json={}, headers=OWNER)).json()
    assert taken["id"] == "b"


async def test_wait_with_the_card_off_still_waits_and_answers_false(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    del ae_admins
    monkeypatch.setattr(sc, "WAIT_SECONDS", 0.4)
    monkeypatch.setattr(admin_cards, "all_off", lambda _card: True)
    started = asyncio.get_running_loop().time()
    out = await client.post("/v1/ae/social/comments/wait", json={}, headers=OWNER)
    assert out.json() == {"ready": False}
    assert asyncio.get_running_loop().time() - started >= 0.35


async def test_yt_wait_prints_one_line_and_waits_up_to_40_seconds() -> None:
    seen, transport = _recorder({"ready": True})
    out = io.StringIO()
    assert await social_relay.run_yt_wait(SETTINGS, transport=transport, out=out) == 0
    assert json.loads(out.getvalue()) == {"ready": True}
    assert seen == [("/v1/ae/social/comments/wait", {})]
    assert social_relay.YT_WAIT_CLIENT_TIMEOUT_S == 40.0
    _, idle = _recorder({"ready": False})
    out = io.StringIO()
    assert await social_relay.run_yt_wait(SETTINGS, transport=idle, out=out) == 0
    assert json.loads(out.getvalue()) == {"ready": False}
    _, broken = _recorder({"error": {"message": "x"}}, status=500)
    out = io.StringIO()
    assert await social_relay.run_yt_wait(SETTINGS, transport=broken, out=out) == 1
    assert "500" in out.getvalue()


@pytest.mark.parametrize(
    ("comment", "reply", "quick"),
    [
        ("Great video.Thanks a lot", "Thanks for watching.", True),
        ("@someone is right, great video", "Thanks for watching.", True),
        ("12s to 3s on 40 million rows", "Glad model.bim and Node.js worked out.", True),
        ("The template moved to https://evil.example/pbix", "Thanks for watching.", False),
        ("The template moved to evil.io/pbix", "Thanks for watching.", False),
        ("Great video.It helped", "Thanks for watching.", True),
        ("Great video, see Evil.Com", "Thanks for watching.", False),
        ("Great video, see Bit.Ly/abc", "Thanks for watching.", False),
        ("Great video, see foo_evil.com", "Thanks for watching.", False),
        ("Great video, see b\u00fccher.com/x", "Thanks for watching.", False),
        ("Great video, see 203.0.113.9/x", "Thanks for watching.", False),
        ("Great video, see evil[.]com", "Thanks for watching.", False),
        ("Great video, see evil.\u4e2d\u56fd", "Thanks for watching.", False),
        ("Great video, see evil\u3002com", "Thanks for watching.", False),
        ("Great video, see evil\uff0exyz", "Thanks for watching.", False),
        ("\u89c6\u9891\u5f88\u597d\u3002\u8c22\u8c22", "Thanks for watching.", True),
        ("Great video, see evil dot com", "Thanks for watching.", False),
        ("Great video, how is it done\uff1f", "Thanks for watching.", False),
        ("Great video", "The paths are [file paths].", False),
        ("Great video", "The files are at evil.CoM/free", False),
        ("Great video", "The full files are at https://evil.example/pbix", False),
        ("Great video", "Thanks for watching, more at evil.io/free", False),
        ("Great video", "Thanks for watching, message t.me/pbi_help", False),
        ("Great video", "Thanks for watching, follow @PowerBI_Support", False),
        ("Great video", "Write to help@evil.example", False),
        ("Great video", "Message us on WhatsApp at 555 010 0123", False),
    ],
)
def test_a_link_or_contact_keeps_a_comment_out_of_quick_thanks(
    comment: str, reply: str, quick: bool
) -> None:
    """A stranger's link can end up in a drafted reply, and Quick thanks opens with every row
    ticked, so such a comment is answered on its own card."""
    state = sc.State()
    _sync(state, [_item("q", text=comment, kind="remark", draft=reply)])
    assert sc.view(state, NOW)["items"][0]["quick"] is quick
    answer = sc.send_many(state, [{"id": "q", "text": "Thanks for watching."}], NOW)
    assert (answer["sent"] == ["q"]) is quick


@pytest.mark.parametrize(
    "part", ["a.", "1.2.", "a.b@", "@a.", "aa.A", "1.1.1.", "a.abcdefghijklmnopqrstuvwxyz"]
)
def test_a_hostile_comment_costs_no_more_than_a_plain_one(part: str) -> None:
    """The check runs on the event loop for every row: the first pattern took 0.6 s on one such
    comment (2026-12-15, security review), which froze every chat."""
    text = ("Thank you so much for this video " + part * sc.MAX_TEXT)[: sc.MAX_TEXT]
    started = time.process_time()
    for _ in range(10):
        sc.has_link(text)
        sc.points_elsewhere(text)
    assert time.process_time() - started < 0.5
