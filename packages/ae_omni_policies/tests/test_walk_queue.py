"""What the master chat's run reads from the server (2026-11-30, patch 0478).

The lead's gap: after a stop the turn is cancelled but the tool call and its own pop-up stay
alive. The status then reads ``idle``, never ``waiting``, and a stop followed by a restart reads
``running`` again with the interrupt count moved. Neither state may count as live.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from ae_omni_policies import walk_queue

SID = "b" * 32


class _Store:
    def __init__(self, status: str | None) -> None:
        self.status = status

    def get_conversation(self, session_id: str) -> Any:
        return None if self.status is None else SimpleNamespace(live_status=self.status)


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Any:
    walk_queue._interrupts.clear()
    monkeypatch.setattr(walk_queue, "register", lambda: None)
    yield
    walk_queue._interrupts.clear()


def _live(monkeypatch: pytest.MonkeyPatch, status: str | None, seen: int | None = None) -> Any:
    monkeypatch.setattr(walk_queue, "get_conversation_store", lambda: _Store(status))
    return walk_queue.live(SID, seen)


def test_a_running_turn_is_live(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _live(monkeypatch, "running")["live"] is True


@pytest.mark.parametrize("status", ["idle", "waiting", "failed", None])
def test_a_stopped_turn_with_its_tool_call_and_pop_up_alive_is_not_live(
    monkeypatch: pytest.MonkeyPatch, status: str | None
) -> None:
    """After a stop the tool call keeps its pop-up; the status is idle, or at most waiting."""
    out = _live(monkeypatch, status)
    assert out["live"] is False and out["status"] == status


def test_a_stop_then_a_new_turn_reads_running_but_the_interrupt_count_ends_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = walk_queue.live(SID)["interrupts"]
    walk_queue.on_edge(SimpleNamespace(session_id=SID, status="interrupted"))
    out = _live(monkeypatch, "running", seen=before)
    assert out["status"] == "running" and out["live"] is False and out["interrupts"] == before + 1


def test_a_failed_edge_counts_and_other_edges_and_sessions_do_not() -> None:
    walk_queue.on_edge(SimpleNamespace(session_id=SID, status="failed"))
    walk_queue.on_edge(SimpleNamespace(session_id=SID, status="completed"))
    walk_queue.on_edge(SimpleNamespace(session_id="c" * 32, status="interrupted"))
    assert walk_queue.interrupts(SID) == 1


def test_an_unreadable_store_is_not_live(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(walk_queue, "get_conversation_store", boom)
    assert walk_queue.live(SID)["live"] is False
