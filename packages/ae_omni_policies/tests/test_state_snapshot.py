"""Lock-free reads of the JSON state files: ``snapshot()`` and what moved onto it."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from ae_omni_policies import (
    cards,
    git_mode,
    kept_press,
    master_mode,
    preset_runs,
    progress,
    wakeups,
)


@pytest.fixture
def parses(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """One entry per parse of a state file."""
    seen: list[int] = []
    real = preset_runs.StateFile._parse

    def counted(self: preset_runs.StateFile) -> Any:
        seen.append(1)
        return real(self)

    monkeypatch.setattr(preset_runs.StateFile, "_parse", counted)
    return seen


def _put(state: preset_runs.StateFile, key: str, value: Any) -> None:
    with state.locked() as data:
        data["live"][key] = value


def test_an_unchanged_file_is_parsed_once(tmp_path: Path, parses: list[int]) -> None:
    state = preset_runs.StateFile(tmp_path / "s.json")
    _put(state, "a", {"n": 1})
    parses.clear()
    for _ in range(50):
        assert state.snapshot() == ({**state._empty(), "live": {"a": {"n": 1}}}, False)
    assert len(parses) == 1


def test_a_write_by_this_or_another_object_is_seen(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    state, other = preset_runs.StateFile(path), preset_runs.StateFile(path)
    _put(state, "a", 1)
    assert state.snapshot()[0]["live"] == {"a": 1}
    _put(state, "a", 2)
    assert state.snapshot()[0]["live"] == {"a": 2}
    size = path.stat().st_size
    _put(other, "a", 3)
    assert path.stat().st_size == size
    assert state.snapshot()[0]["live"] == {"a": 3}
    # locked()'s held dump is not stale either: a change back is saved.
    _put(state, "a", 2)
    assert other.snapshot()[0]["live"] == {"a": 2}


def test_missing_broken_unreadable_and_memory_only(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    state = preset_runs.StateFile(path)
    assert state.snapshot() == (state._empty(), False)
    _put(state, "a", 1)
    path.write_text("{broken", encoding="utf-8")
    data, failed = state.snapshot()
    assert failed and data["live"] == {"a": 1}  # memory
    path.unlink()
    path.mkdir()  # reading a directory is an OSError
    assert state.snapshot()[1] is True
    memory = preset_runs.StateFile(None)
    _put(memory, "a", {"n": 1})
    held = memory.snapshot()[0]
    with memory.locked() as data:
        data["live"]["a"]["n"] = 2
    assert held["live"]["a"] == {"n": 1}
    assert memory.snapshot()[0]["live"]["a"] == {"n": 2}


def test_a_changed_copy_does_not_change_the_next_read(tmp_path: Path) -> None:
    state = cards.CardsState(tmp_path / "cards.json")
    card = {"id": "c1", "session_id": "s", "asked_at": 1.0, "choices": ["a"]}
    with state.locked() as data:
        data["cards"]["c1"] = card
    for read in (
        lambda: cards.get_card(state, "c1"),
        lambda: cards.open_cards(state)[0],
        lambda: cards.answerable_cards(state)[0],
        lambda: cards.session_cards(state, "s", 2.0)[0],
    ):
        read()["choices"].append("x")
        assert read()["choices"] == ["a"]
    record_state = progress.ProgressState(tmp_path / "progress.json")
    with record_state.locked() as data:
        data["sessions"]["s"] = {"checkpoints": [{"id": "a"}]}
    progress.read_record(record_state, "s")["checkpoints"][0]["id"] = "x"
    assert progress.read_record(record_state, "s") == {"checkpoints": [{"id": "a"}]}


def test_an_expired_card_is_not_listed_and_a_read_saves_nothing(tmp_path: Path) -> None:
    state = cards.CardsState(tmp_path / "cards.json")
    with state.locked() as data:
        data["cards"]["old"] = {"id": "old", "session_id": "s", "answered_at": 1.0}
    before = state.path.read_text(encoding="utf-8")
    later = 2.0 + cards.SETTLED_KEEP_S
    assert cards.get_card(state, "old", later) is None
    assert cards.settled_cards(state, later) == {}
    assert state.path.read_text(encoding="utf-8") == before
    assert "old" in state.snapshot()[0]["cards"]


def test_an_expired_card_answers_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A read no longer saves the purge, so every reader of the cards leaves old ones out."""
    path = tmp_path / "cards.json"
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(path))
    state = cards.shared_state()
    fresh = cards.file_card(state, "s1", kind="decide", text="Now?", choices=["Yes"])
    old = cards.file_card(state, "s1", kind="decide", text="Then?", choices=["Yes"])
    for card in (fresh, old):
        cards.settle(state, card["id"], answer="Yes")
    raw = json.loads(path.read_text())
    for key in ("asked_at", "answered_at"):
        raw["cards"][old["id"]][key] -= 365 * 86400
    path.write_text(json.dumps(raw))
    assert old["id"] in state.snapshot()[0]["cards"]
    marks = progress.item_markers("s1", None)
    assert f"[card {fresh['id']}]" in marks and f"[card {old['id']}]" not in marks
    lines = master_mode._ButtonAnswers("s1")._read()
    assert any(fresh["id"] in line for line in lines)
    assert not any(old["id"] in line for line in lines)


def test_a_restore_that_keeps_times_and_a_new_file_mode_are_seen(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    state = preset_runs.StateFile(path)
    _put(state, "a", 8)
    kept, times = path.read_bytes(), path.stat()
    _put(state, "a", 9)
    state.snapshot()
    now = path.stat()
    time.sleep(0.02)  # past the clock tick of the change time
    path.write_bytes(kept)
    os.utime(path, ns=(times.st_atime_ns, now.st_mtime_ns))
    assert path.stat().st_ino == now.st_ino
    assert path.stat().st_mtime_ns == now.st_mtime_ns
    assert state.snapshot()[0]["live"] == {"a": 8}
    _put(state, "a", 9)
    assert json.loads(path.read_text())["live"] == {"a": 9}
    if os.geteuid():
        state.snapshot()
        time.sleep(0.02)
        path.chmod(0)
        assert state.snapshot()[1] is True
        path.chmod(0o600)


def test_locked_saves_only_on_change_and_also_when_the_block_raises(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    state = preset_runs.StateFile(path)
    _put(state, "a", 1)
    first = preset_runs.file_signature(path)
    for _ in range(2):  # the second run uses the held dump
        with state.locked():
            pass
    assert preset_runs.file_signature(path) == first
    with pytest.raises(RuntimeError), state.locked() as data:
        data["live"]["a"] = 2
        raise RuntimeError
    assert json.loads(path.read_text(encoding="utf-8"))["live"] == {"a": 2}


def test_a_reader_does_not_wait_for_a_long_locked_block(tmp_path: Path) -> None:
    state = preset_runs.StateFile(tmp_path / "s.json")
    _put(state, "a", 1)
    seen: list[Any] = []
    with state.locked() as data:
        data["live"]["a"] = 2
        reader = threading.Thread(target=lambda: seen.append(state.snapshot()[0]["live"]))
        reader.start()
        reader.join(5)
        assert seen == [{"a": 1}]


@pytest.mark.parametrize("on_disk", [True, False])
def test_readers_never_see_a_mix(tmp_path: Path, on_disk: bool) -> None:
    state = preset_runs.StateFile(tmp_path / "s.json" if on_disk else None)
    _put(state, "a", {"x": 0, "y": 0})
    done = threading.Event()
    bad: list[Any] = []

    def read() -> None:
        while not done.is_set():
            data, failed = state.snapshot()
            row = data["live"]["a"]
            if failed or row["x"] != row["y"]:
                bad.append((failed, dict(row)))

    readers = [threading.Thread(target=read) for _ in range(4)]
    for thread in readers:
        thread.start()
    try:
        for n in range(200):
            with state.locked() as data:
                data["live"]["a"]["x"] = n
                data["live"]["a"]["y"] = n
    finally:
        done.set()
        for thread in readers:
            thread.join(10)
    assert bad == []


def test_a_large_progress_file_is_parsed_once_for_many_reads(
    tmp_path: Path, parses: list[int]
) -> None:
    path = tmp_path / "progress.json"
    record = {"checkpoints": [{"id": str(n), "name": "n" * 200} for n in range(100)]}
    path.write_text(json.dumps({"sessions": {f"s{n}": record for n in range(70)}}), "utf-8")
    assert path.stat().st_size > 1_500_000
    state = progress.ProgressState(path)
    for n in range(200):
        assert progress.read_record(state, f"s{n % 70}") == record
    assert len(parses) == 1


def test_a_subclass_repair_applies_to_a_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "w.json"
    path.write_text(json.dumps({"wakeups": {"bad": {}}, "creates": {"s": "no"}}), "utf-8")
    assert wakeups.WakeupsState(path).snapshot()[0] == {"wakeups": {}, "creates": {"s": []}}


def test_git_mode_and_kept_press_snapshots(tmp_path: Path) -> None:
    pr = "https://github.com/o/r/pull/1"
    path = tmp_path / "git.json"
    state, other = git_mode.GitModeState(path), git_mode.GitModeState(path)
    assert git_mode.yes_of(state, pr) is None
    git_mode.say_yes(other, pr, "a" * 40, "me", "s", now=100.0)
    yes = git_mode.yes_of(state, pr, now=101.0)
    assert yes is not None and yes["head"] == "a" * 40
    yes["head"] = "x"
    assert git_mode.yes_of(state, pr, now=101.0)["head"] == "a" * 40
    assert state.snapshot() is state.snapshot()
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(git_mode.StoreUnreadable):
        git_mode.yes_of(state, pr)

    presses = kept_press.KeptPresses(tmp_path / "kept.json")
    kept_press.keep(
        presses,
        pr,
        head="a" * 40,
        by_user="me",
        session="s",
        covers_look=False,
        at=100.0,
        until=200.0,
    )
    row = kept_press.row_of(presses, pr, now=101.0)
    assert row is not None
    row["head"] = "x"
    assert kept_press.row_of(presses, pr, now=101.0)["head"] == "a" * 40
    assert kept_press.row_of(presses, pr, now=101.0 + kept_press.KEEP_S) is None
