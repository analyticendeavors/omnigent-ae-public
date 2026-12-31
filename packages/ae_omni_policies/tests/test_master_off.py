"""The master chat's Off mode and Away's return to the mode held before it (2026-12-03)."""

from __future__ import annotations

import json

import pytest

from ae_omni_policies import master_chat, master_mode


def _store(path=None) -> master_chat.MasterChatStore:  # type: ignore[no-untyped-def]
    return master_chat.MasterChatStore(path)


def test_off_is_a_mode_and_the_default_stays_ask() -> None:
    assert master_chat.MODES == ("off", "ask", "steer", "away")
    store = _store()
    assert store.mode("u")["mode"] == "ask"
    held = store.set_mode("u", "off", now=100.0)
    assert held["mode"] == "off" and held["until"] is None


def test_off_survives_a_store_reload_from_the_file(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "ae-master-chat.json"
    _store(path).set_mode("u", "off", now=100.0)
    assert _store(path).mode("u", now=10**12)["mode"] == "off"
    assert json.loads(path.read_text())["modes"]["u"]["mode"] == "off"


def test_off_has_no_end_and_writing_does_not_end_it() -> None:
    store = _store()
    store.set_mode("u", "off", now=100.0)
    assert store.end_away("u", now=200.0) is None  # the owner's message ends only Away
    assert store.mode("u", now=10**12)["mode"] == "off"


def _summary_due_unless_off(store: master_chat.MasterChatStore, mode: str) -> None:
    """Ending into Off marks the summary skipped in the store; any other mode leaves it due."""
    if mode == "off":
        assert store.due_summary("u") is None
        assert store.mode("u", now=10**12)["summary"]["skipped"] == "off"
    else:
        assert store.due_summary("u") is not None


@pytest.mark.parametrize("before", ["off", "ask", "steer"])
def test_away_records_the_mode_before_it(before: str) -> None:
    store = _store()
    store.set_mode("u", before, now=50.0)
    assert store.set_mode("u", "away", 1000.0, now=100.0)["previous"] == before


def test_a_new_away_window_keeps_what_the_old_one_returns_to() -> None:
    store = _store()
    store.set_mode("u", "off", now=50.0)
    store.set_mode("u", "away", 1000.0, now=100.0)
    assert store.set_mode("u", "away", 2000.0, now=200.0)["previous"] == "off"


def test_away_with_no_stored_mode_returns_to_ask() -> None:
    assert _store().set_mode("u", "away", 1000.0, now=100.0)["previous"] == "ask"


@pytest.mark.parametrize("before", ["off", "ask", "steer"])
def test_away_returns_to_the_previous_mode_at_its_end_time(before: str) -> None:
    store = _store()
    store.set_mode("u", before, now=50.0)
    store.set_mode("u", "away", 200.0, now=100.0)
    assert store.mode("u", now=300.0)["mode"] == before
    _summary_due_unless_off(store, before)


@pytest.mark.parametrize("before", ["off", "ask", "steer"])
def test_away_returns_to_the_previous_mode_on_the_owners_message(before: str) -> None:
    store = _store()
    store.set_mode("u", before, now=50.0)
    store.set_mode("u", "away", 10**12, now=100.0)
    assert store.end_away("u", now=150.0) is not None
    assert store.mode("u", now=151.0)["mode"] == before
    _summary_due_unless_off(store, before)


@pytest.mark.parametrize("clicked", ["off", "ask", "steer"])
def test_a_click_ends_away_in_the_clicked_mode(clicked: str) -> None:
    store = _store()
    store.set_mode("u", "steer" if clicked != "steer" else "off", now=50.0)
    store.set_mode("u", "away", 10**12, now=100.0)
    assert store.set_mode("u", clicked, now=150.0)["mode"] == clicked
    _summary_due_unless_off(store, clicked)


@pytest.mark.parametrize("end", ["time", "message"])
def test_a_legacy_away_entry_falls_back_to_ask(tmp_path, end: str) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "ae-master-chat.json"
    legacy = {"mode": "away", "until": 200.0, "since": 100.0, "merges": 0}
    path.write_text(json.dumps({"version": 1, "users": {}, "modes": {"u": legacy}}))
    store = _store(path)
    if end == "time":
        assert store.mode("u", now=300.0)["mode"] == "ask"
    else:
        assert store.end_away("u", now=150.0) is not None
        assert store.mode("u", now=151.0)["mode"] == "ask"


def test_a_stored_previous_that_is_not_a_return_mode_reads_as_ask(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "ae-master-chat.json"
    held = {"mode": "away", "until": 200.0, "since": 100.0, "merges": 0, "previous": "away"}
    path.write_text(json.dumps({"version": 1, "users": {}, "modes": {"u": held}}))
    assert _store(path).mode("u", now=300.0)["mode"] == "ask"


@pytest.mark.parametrize("mode", ["off", "ask"])
def test_steer_refuses_in_off_as_in_ask(mode: str) -> None:
    store = _store()
    master_chat.reset_store(store)
    try:
        store.set_mode("u", mode, now=100.0)
        store.add_started("u", "child")
        ok, why = master_mode.check_steer("u", "resume", "child", None, None)
        assert not ok and "Steer is off" in why
        store.set_mode("u", "steer")
        assert master_mode.check_steer("u", "resume", "child", None, None)[0]
    finally:
        master_chat.reset_store()


def test_off_helper_reads_the_registry_key() -> None:
    store = _store()
    master_chat.reset_store(store)
    try:
        assert not master_mode.off("u")
        store.set_mode("u", "off")
        assert master_mode.off("u")
        assert not master_mode.off("other")
    finally:
        master_chat.reset_store()
