"""Quiet chats rest (2026-12-17): which ``working`` rows still hold a slot."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
from omnigent.entities.conversation import Conversation
from omnigent.server.routes._sessions import common
from omnigent.stores.conversation_store.sqlalchemy_store import SqlAlchemyConversationStore

from ae_omni_policies import labels, sessions

NOW = 1_800_000_000
HOUR = 3600


class _Children:
    """The child query only; counts its calls."""

    def __init__(self, children: dict[str, list[str]] | None = None, fail: bool = False) -> None:
        self.children = children or {}
        self.fail = fail
        self.calls: list[list[str]] = []

    def list_child_conversation_ids_by_parent(
        self, ids: list[str], *, include_archived: bool = True
    ) -> dict[str, list[str]]:
        assert include_archived is False
        self.calls.append(list(ids))
        if self.fail:
            raise RuntimeError("store is away")
        return {cid: self.children.get(cid, []) for cid in ids}


@pytest.fixture(autouse=True)
def started_long_ago(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessions, "_STARTED_AT", NOW - 10 * HOUR)
    monkeypatch.delenv(sessions.QUIET_ENV, raising=False)
    monkeypatch.setattr(common, "_session_status_cache", common._session_status_cache.__class__())
    from omnigent.server.routes._sessions import ae_session_activity

    monkeypatch.setattr(ae_session_activity, "_session_status_cache", common._session_status_cache)


def _row(
    id: str,
    *,
    updated: int = NOW - 2 * HOUR,
    status: str = "working",
    live: str | None = None,
    seen: int | None = None,
    parent: str | None = None,
    **extra: str,
) -> Conversation:
    tags = {labels.STATUS: status, **({labels.ORCH: parent} if parent else {}), **extra}
    return Conversation(
        id=id,
        created_at=NOW - 5 * HOUR,
        updated_at=updated,
        root_conversation_id=id,
        labels=tags,
        live_status=live,
        runner_last_seen=seen,
    )


def _split(rows: list[Conversation], store: Any | None = None) -> tuple[list[str], list[str]]:
    at_work, resting = sessions.split_working(rows, NOW, store=store or _Children())
    return [row.id for row in at_work], [row.id for row in resting]


def test_a_chat_quiet_for_an_hour_holds_no_slot() -> None:
    rows = [
        _row("quiet", updated=NOW - HOUR),
        _row("fresh", updated=NOW - HOUR + 1),
        _row("claimed", **{labels.STARTED: str(NOW - 60)}),
    ]
    assert _split(rows) == (["fresh", "claimed"], ["quiet"])


def test_a_label_write_does_not_wake_a_resting_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sessions, "_STARTED_AT", 0.0)  # this store stamps the real clock
    store = SqlAlchemyConversationStore(f"sqlite:///{tmp_path}/rest.db")
    conv = store.create_conversation(runner_id="runner_1")
    store.set_labels(conv.id, {labels.STATUS: "working", labels.BG_SHELLS: "1"})
    store.set_session_live_status(conv.id, "running")
    store.touch_runner_liveness(["runner_1"], conv.updated_at)
    [before] = sessions.list_top_level(store)
    # The listed row carries what the rule reads.
    assert (before.live_status, before.runner_last_seen) == ("running", conv.updated_at)
    store.set_labels(conv.id, {labels.NEXT: "later"}, updated_at=conv.updated_at + 5 * HOUR)
    [after] = sessions.list_top_level(store)
    assert after.updated_at == conv.updated_at
    # A runner that goes leaves the shell label behind, with no stamp.
    store.clear_runner_liveness("runner_1")
    [gone] = sessions.list_top_level(store)
    assert (gone.runner_last_seen, gone.labels[labels.BG_SHELLS]) == (None, "1")
    later = conv.updated_at + 2 * HOUR
    assert sessions.split_working([gone], later, store=store)[1] == [gone]


def test_a_long_turn_with_no_new_item_still_counts() -> None:
    rows = [
        _row("running", live="running", seen=NOW - 30),
        _row("waiting", live="waiting", seen=NOW - 30),
        _row("idle", live="idle", seen=NOW - 30),
    ]
    assert _split(rows) == (["running", "waiting"], ["idle"])


def test_running_on_a_runner_that_is_gone_rests() -> None:
    rows = [_row("stale", live="running", seen=NOW - 91), _row("never", live="running")]
    assert _split(rows) == ([], ["stale", "never"])


def test_a_background_shell_keeps_the_slot_while_its_runner_lives() -> None:
    rows = [_row("shell", live="idle", seen=NOW, **{labels.BG_SHELLS: "2"})]
    assert _split(rows) == (["shell"], [])


def test_a_shell_label_on_a_dead_runner_rests() -> None:
    rows = [_row("shell", live="idle", seen=NOW - 600, **{labels.BG_SHELLS: "2"})]
    assert _split(rows) == ([], ["shell"])


def test_a_working_helper_keeps_its_lead_counted() -> None:
    rows = [
        _row("lead"),
        _row("helper", updated=NOW - 60, parent="lead", status="review"),
        _row("other-helper", parent="lead"),
    ]
    # The helper that moved is not working; its quiet sibling rests on its own.
    assert _split(rows) == (["lead"], ["other-helper"])


def test_a_busy_sub_agent_keeps_its_lead_counted() -> None:
    common._session_status_cache["sub"] = "running"
    store = _Children({"lead": ["sub"]})
    assert _split([_row("lead"), _row("alone")], store) == (["lead"], ["alone"])


def test_the_sub_agent_query_runs_once_and_only_for_quiet_chats() -> None:
    store = _Children()
    _split([_row("a"), _row("b"), _row("fresh", updated=NOW)], store)
    assert store.calls == [["a", "b"]]
    store = _Children()
    _split([_row("fresh", updated=NOW)], store)
    assert store.calls == []


def test_a_failed_sub_agent_query_counts_the_chat() -> None:
    assert _split([_row("a")], _Children(fail=True)) == (["a"], [])


def test_a_failing_sub_agent_query_is_not_logged_on_every_count(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(sessions.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(sessions, "_sub_agents_warned_at", None, raising=False)
    with caplog.at_level(logging.WARNING, logger=sessions.__name__):
        for at in (1000.0, 1001.0, 1599.0, 1600.0, 1601.0):
            clock[0] = at
            _split([_row("a")], _Children(fail=True))
    assert [bool(record.exc_info) for record in caplog.records] == [True, False]


def test_nothing_rests_in_the_first_ten_minutes_after_a_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert sessions.GRACE_S == 600
    monkeypatch.setattr(sessions, "_STARTED_AT", NOW - 599)
    assert _split([_row("a")]) == (["a"], [])
    # Over an hour quiet: it rests as soon as the ten minutes are over.
    monkeypatch.setattr(sessions, "_STARTED_AT", NOW - 600)
    assert _split([_row("a")]) == ([], ["a"])


def test_zero_minutes_turns_resting_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(sessions.QUIET_ENV, "0")
    assert _split([_row("a")]) == (["a"], [])


@pytest.mark.parametrize("raw", ["", "soon", "-5", "nan"])
def test_a_bad_setting_falls_back_to_sixty(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, raw: str
) -> None:
    monkeypatch.setenv(sessions.QUIET_ENV, raw)
    monkeypatch.setattr(sessions, "_warned_quiet", False)
    with caplog.at_level(logging.WARNING, logger=sessions.__name__):
        assert (sessions.quiet_s(), sessions.quiet_s()) == (HOUR, HOUR)
    assert len(caplog.records) == 1


def test_helpers_counted_rest_one_by_one() -> None:
    rows = [
        _row("lead"),
        _row("busy", updated=NOW - 60, parent="lead"),
        _row("quiet", parent="lead"),
    ]
    at_work, resting = sessions.split_working(rows, NOW, store=_Children())
    assert [row.id for row in resting] == ["quiet"]
    assert sessions.slots_held(at_work, helpers_count=True) == 2
