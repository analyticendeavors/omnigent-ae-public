"""Master chat modes, the Away merge counter, counted reviews and the action log (2026-12-03)."""

from __future__ import annotations

import pytest

from ae_omni_policies import master_actions, master_chat


def _store() -> master_chat.MasterChatStore:
    return master_chat.MasterChatStore(None)


def test_default_mode_is_ask() -> None:
    assert _store().mode("u")["mode"] == "ask"


def test_away_needs_a_future_end_time_and_is_capped_at_24_hours() -> None:
    store = _store()
    with pytest.raises(ValueError):
        store.set_mode("u", "away", None, now=100.0)
    with pytest.raises(ValueError):
        store.set_mode("u", "away", 50.0, now=100.0)
    held = store.set_mode("u", "away", 100.0 + 90 * 3600, now=100.0)
    assert held["until"] == 100.0 + master_chat.AWAY_MAX_S


def test_away_expiry_makes_one_summary_due_until_marked() -> None:
    store = _store()
    store.set_mode("u", "away", 200.0, now=100.0)
    assert store.mode("u", now=150.0)["mode"] == "away"
    assert store.due_summary("u") is None
    assert store.mode("u", now=300.0)["mode"] == "ask"
    due = store.due_summary("u")
    assert due is not None and due["since"] == 100.0
    store.mark_summary("u", 100.0, posted=True)
    assert store.due_summary("u") is None
    store.mode("u", now=400.0)  # reading again never makes it due again
    assert store.due_summary("u") is None


def test_a_refused_summary_is_retried_at_most_three_times() -> None:
    store = _store()
    store.set_mode("u", "away", 200.0, now=100.0)
    store.mode("u", now=300.0)
    for _ in range(master_chat.SUMMARY_TRIES - 1):
        store.mark_summary("u", 100.0, posted=False)
        assert store.due_summary("u") is not None
    store.mark_summary("u", 100.0, posted=False)
    assert store.due_summary("u") is None


def test_end_away_on_owner_message() -> None:
    store = _store()
    assert store.end_away("u") is None
    store.set_mode("u", "away", 10**12, now=100.0)
    assert store.end_away("u", now=120.0) is not None
    assert store.mode("u", now=121.0)["mode"] == "ask"


def test_modes_are_per_user() -> None:
    store = _store()
    store.set_mode("a", "away", 10**12, now=100.0)
    assert store.mode("b", now=101.0)["mode"] == "ask"


def test_merge_cap_counts_only_in_away_and_stops_at_five() -> None:
    store = _store()
    assert not store.take_merge("u")
    store.set_mode("u", "away", 10**12, now=100.0)
    assert [store.take_merge("u", now=150.0) for _ in range(6)] == [True] * 5 + [False]
    store.set_mode("u", "away", 10**12, now=100.0)  # a new window resets the count
    assert store.take_merge("u", now=150.0)


def test_counted_review_counts_distinct_sessions_at_exact_head_after_the_commit() -> None:
    store = _store()
    pr = "https://github.com/o/r/pull/1"
    abc, abd = "c" * 40, "d" * 40
    store.add_review("u", pr, abc, [{"id": "r1", "created_at": 50.0}], "lead")
    store.add_review(
        "u", pr, abc, [{"id": "r1", "created_at": 50.0}, {"id": "r2", "created_at": 60.0}], "l"
    )
    assert store.counted_review("u", pr, abc, 40.0) == 2
    assert store.counted_review("u", pr, abc, 55.0) == 1  # r1 predates the head commit
    assert store.counted_review("u", pr, abd, 40.0) == 0
    assert store.counted_review("v", pr, abc, 40.0) == 0


def test_a_reviewer_session_counts_for_one_pull_request_and_head_only() -> None:
    store = _store()
    one, two = "https://github.com/o/r/pull/1", "https://github.com/o/r/pull/2"
    rows = [{"id": "r1", "created_at": 50.0}, {"id": "r2", "created_at": 50.0}]
    assert store.add_review("u", one, "c" * 40, rows, "lead") == 2
    assert store.add_review("u", two, "c" * 40, rows, "lead") == 0  # already used on pull 1
    assert store.add_review("u", one, "d" * 40, rows, "lead") == 0  # already used on a head
    assert store.counted_review("u", two, "c" * 40, 0.0) == 0


def test_a_refused_merge_gives_its_slot_back() -> None:
    store = _store()
    store.set_mode("u", "away", 10**12, now=100.0)
    for _ in range(5):
        assert store.take_merge("u", now=150.0, url="pr", sha="s")
    assert not store.take_merge("u", now=150.0)
    assert store.checked_head("u", "pr", now=150.0) == "s"
    store.finish_merge("u", "pr", refund=True)
    assert store.checked_head("u", "pr", now=150.0) is None
    assert store.take_merge("u", now=150.0, url="pr", sha="s")
    store.finish_merge("u", "pr", refund=False)
    assert not store.take_merge("u", now=150.0)


def test_a_checked_head_outlives_leaving_away_but_not_a_day() -> None:
    store = _store()
    store.set_mode("u", "away", 10**12, now=100.0)
    assert store.take_merge("u", now=150.0, url="pr", sha="s")
    store.set_mode("u", "ask", now=160.0)  # the owner leaves Away mid-merge
    assert store.checked_head("u", "pr", now=170.0) == "s"
    store.set_mode("u", "away", 10**12, now=180.0)  # a new window: no slot to give back
    store.finish_merge("u", "pr", refund=True)
    assert store.mode("u", now=190.0)["merges"] == 0
    assert store.take_merge("u", now=200.0, url="pr2", sha="t")
    assert store.checked_head("u", "pr2", now=200.0 + master_chat.CHECKED_KEEP_S) is None


def test_a_checked_head_survives_a_restart(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "m.json"
    store = master_chat.MasterChatStore(path)
    store.set_mode("u", "away", 10**12, now=100.0)
    assert store.take_merge("u", now=150.0, url="pr", sha="s")
    assert master_chat.MasterChatStore(path).checked_head("u", "pr", now=160.0) == "s"


def test_morning_items_are_not_added_twice() -> None:
    store = _store()
    first = store.add_item_once("u", "Merge waiting for your look: x")
    again = store.add_item_once("u", "Merge waiting for your look: x")
    assert first and again and first["id"] == again["id"]
    assert len(store.open_items("u")) == 1


def test_modes_survive_a_restart(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "m.json"
    master_chat.MasterChatStore(path).set_mode("u", "steer")
    assert master_chat.MasterChatStore(path).mode("u")["mode"] == "steer"


def test_action_log_is_scoped_per_user(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv(master_actions.LOG_FILE_ENV, str(tmp_path / "log.jsonl"))
    master_actions.append("a", "merge", "pr1", "merged", now=10.0)
    master_actions.append("b", "resume", "s2", "ok", now=11.0)
    rows, total, refused = master_actions.read("a")
    assert [r["target"] for r in rows] == ["pr1"] and (total, refused) == (1, 0)
    assert master_actions.read("a", since=11.0) == ([], 0, 0)


def test_action_log_counts_every_row_in_the_window(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv(master_actions.LOG_FILE_ENV, str(tmp_path / "log.jsonl"))
    for i in range(master_actions.READ_CAP + 5):
        master_actions.append("a", "merge refused" if i % 2 else "merge", "x", "r", now=10.0 + i)
    master_actions.append("a", "merge", "x", "late", now=10_000.0)  # after the window
    rows, total, refused = master_actions.read("a", 10.0, 10.0 + master_actions.READ_CAP + 4)
    assert len(rows) == master_actions.READ_CAP
    assert total == master_actions.READ_CAP + 5 and refused == (master_actions.READ_CAP + 5) // 2
    assert all(r["result"] != "late" for r in rows)


def test_an_unreadable_log_is_not_an_empty_one(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    folder = tmp_path / "log.jsonl"
    folder.mkdir()  # a directory: reading it fails
    monkeypatch.setenv(master_actions.LOG_FILE_ENV, str(folder))
    with pytest.raises(master_actions.LogUnreadable):
        master_actions.read("a")


def test_take_merge_needs_a_live_window() -> None:
    store = _store()
    store.set_mode("u", "away", 200.0, now=100.0)
    assert store.take_merge("u", now=150.0)
    assert not store.take_merge("u", now=250.0)
