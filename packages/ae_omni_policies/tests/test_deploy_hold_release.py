"""Ending a chat's deploy hold when its chat goes idle, closes or fails (2026-12-11)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ae_omni_policies import deploy_hold, deploy_hold_release, deploy_wrapup
from ae_omni_policies.deploy_hold import DeployHoldStore

NOW = 1_792_464_000


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv(deploy_hold.STATE_FILE_ENV, raising=False)
    monkeypatch.setattr(deploy_hold, "DATA_DIR", Path("/nonexistent-ae-data"))
    deploy_hold.reset_store(DeployHoldStore())
    deploy_hold_release.reset_state()
    yield
    deploy_hold.reset_store()
    deploy_hold_release.reset_state()


def _chat(session: str = "conv_1") -> deploy_hold.Hold:
    hold, _ = deploy_hold.store().set_for_chat(session, "Fix the wall", 2, "owner", now=NOW)
    assert hold is not None
    return hold


def _chat_is(monkeypatch: pytest.MonkeyPatch, conv: Any, state: str) -> None:
    class Store:
        def get_conversation(self, sid: str) -> Any:
            return conv

    monkeypatch.setattr(deploy_wrapup, "_store", lambda: Store())
    monkeypatch.setattr(deploy_wrapup, "session_state", lambda c: state)


def test_a_busy_chat_keeps_its_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    _chat()
    _chat_is(monkeypatch, SimpleNamespace(archived=False), "busy")
    assert deploy_hold_release.check(now=NOW + 600) is None
    assert deploy_hold.store().read(now=NOW + 600).hold is not None


def test_an_idle_chat_keeps_the_hold_through_the_grace_then_loses_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _chat()
    _chat_is(monkeypatch, SimpleNamespace(archived=False), "idle")
    assert deploy_hold_release.check(now=NOW + 10) is None
    assert deploy_hold_release.check(now=NOW + deploy_hold_release.GRACE_S + 20) == "idle"
    note = deploy_hold.store().released(now=NOW + 200)
    assert note is not None and note["reason"] == "idle"


def test_a_turn_that_ended_after_the_hold_releases_an_idle_chat_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _chat()
    _chat_is(monkeypatch, SimpleNamespace(archived=False), "idle")
    deploy_hold_release._turn_ended["conv_1"] = NOW + 30
    assert deploy_hold_release.check(now=NOW + 40) == "idle"


@pytest.mark.parametrize(
    ("conv", "reason"),
    [
        (SimpleNamespace(archived=True), "closed"),
        (SimpleNamespace(archived=False), "failed"),
        (None, "closed"),
    ],
)
def test_a_closed_failed_or_gone_chat_releases(
    monkeypatch: pytest.MonkeyPatch, conv: Any, reason: str
) -> None:
    _chat()
    _chat_is(monkeypatch, conv, "skip")
    assert deploy_hold_release.check(now=NOW + 5) == reason
    assert deploy_hold.store().read(now=NOW + 5).hold is None


def test_an_owner_hold_is_never_released_here(monkeypatch: pytest.MonkeyPatch) -> None:
    deploy_hold.store().set(2, "owner", now=NOW)
    _chat_is(monkeypatch, None, "skip")
    assert deploy_hold_release.check(now=NOW + 5) is None
    assert deploy_hold.store().read(now=NOW + 5).hold is not None
