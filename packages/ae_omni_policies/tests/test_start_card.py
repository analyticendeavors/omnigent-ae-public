"""The swap card's facts (:mod:`ae_omni_policies.start_card`, session limit step 6)."""

from __future__ import annotations

import pytest
from omnigent.entities.conversation import Conversation

from ae_omni_policies import labels, sessions, start_card

NOW = 1_800_000_000
HOUR = 3600


@pytest.fixture(autouse=True)
def started_long_ago(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sessions, "_STARTED_AT", NOW - 10 * HOUR)
    monkeypatch.delenv(sessions.QUIET_ENV, raising=False)
    start_card.reset()


def _row(
    id: str,
    *,
    updated: int = NOW - 48 * 60,
    live: str | None = None,
    seen: int | None = None,
    parent: str | None = None,
    **extra: str,
) -> Conversation:
    tags = {labels.STATUS: "working", **({labels.ORCH: parent} if parent else {}), **extra}
    return Conversation(
        id=id,
        title=id.title(),
        created_at=NOW - 5 * HOUR,
        updated_at=updated,
        root_conversation_id=id,
        labels=tags,
        live_status=live,
        runner_last_seen=seen,
    )


def test_why_names_what_keeps_a_chat_at_work() -> None:
    assert start_card.why(_row("a", live="running", seen=NOW), [], NOW) == "answering now"
    shell = _row("b", live="idle", seen=NOW, **{labels.BG_SHELLS: "1"})
    assert start_card.why(shell, [shell], NOW) == "a job is running"
    lead, helper = _row("c"), _row("h", parent="c", updated=NOW - 30)
    assert start_card.why(lead, [lead, helper], NOW) == "a helper is at work"
    quiet = _row("d")
    assert start_card.why(quiet, [quiet], NOW) == "quiet for 48 min"


def test_chats_names_only_the_callers_and_counts_the_rest() -> None:
    rows = [_row("mine"), _row("theirs"), _row("helper", parent="mine", updated=NOW - 10)]
    count = sessions.slot_count(rows)
    shown, others = start_card.chats(rows, count, {"mine", "helper"}, NOW)
    assert [c["id"] for c in shown] == ["mine"]
    assert shown[0] == {"id": "mine", "title": "Mine", "why": "a helper is at work"}
    assert others == 1


def test_a_card_is_pressed_once() -> None:
    assert start_card.press("h1") is True
    assert start_card.press("h1") is False
    start_card.unpress("h1")
    assert start_card.press("h1") is True


def test_the_switches_read_zero_as_off() -> None:
    assert start_card.enabled({}) and start_card.moon({})
    assert not start_card.enabled({start_card.ENABLED_ENV: "0"})
    assert not start_card.moon({start_card.MOON_ENV: " 0 "})
