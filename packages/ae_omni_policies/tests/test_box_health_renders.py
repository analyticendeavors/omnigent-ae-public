"""The render lane reader: real-shaped, missing, stale, truncated and huge files (2026-12-17)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ae_omni_policies import box_health_renders as renders

NOW = datetime(2026, 12, 17, 12, 0).astimezone().timestamp()
MIB = 1024 * 1024


def stamp(ago_s: float) -> str:
    return datetime.fromtimestamp(NOW - ago_s).astimezone().isoformat(timespec="seconds")


def put(state: Path, lines: list[dict[str, Any] | str]) -> None:
    """Append lines to the daily file each belongs to, as the lane's writer does."""
    for line in lines:
        text = line if isinstance(line, str) else json.dumps(line)
        try:
            day = datetime.fromisoformat(line["time"]).astimezone().date()  # type: ignore[index]
        except (TypeError, ValueError):
            day = datetime.fromtimestamp(NOW).astimezone().date()
        path = state / "history" / f"{day}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            handle.write(text + "\n")


def minute(ago_s: float, avail_mb: int = 30000, **extra: Any) -> dict[str, Any]:
    return {
        "kind": "minute",
        "available_mb": avail_mb,
        "gpu_mb": 21469,
        "swap_used_mb": 8192,
        "renders_mb": 60196,
        "renders": 19,
        "frozen_renders": 0,
        "time": stamp(ago_s),
        **extra,
    }


def kill(ago_s: float) -> dict[str, Any]:
    return {
        "kind": "kill",
        "victim": "blender-secret-name",
        "pid": 123,
        "command": "/x/secret-folder/render.py",
        "size_mb": 16000,
        "unit": "secret-unit.service",
        "time": stamp(ago_s),
    }


def read(tmp_path: Path, **kw: Any):
    return renders.read_renders(tmp_path / "state", tmp_path / "queue", NOW, **kw)


def test_real_shaped_history_gives_bounds_lines_gpu_and_kills(tmp_path: Path) -> None:
    state = tmp_path / "state"
    put(
        state,
        [
            minute(400, 5000),  # outside the 5 minute window
            minute(240, 26000),
            minute(180, 22000),
            minute(120, 25000),
            minute(60, 20000, frozen_renders=1),
            minute(10, 21000, frozen_renders=2),
            kill(2 * 3600),
            kill(30 * 3600),
        ],
    )
    block = read(tmp_path)
    assert block is not None
    assert block.lines == 5 and block.span_s == 240
    assert block.avail_b == 21000 * MIB
    assert (block.avail_min_b, block.avail_max_b) == (20000 * MIB, 26000 * MIB)
    assert block.gpu_b == 21469 * MIB
    assert block.frozen == 2
    assert block.kills_24h == 1 and block.last_kill_age_s == 2 * 3600
    assert (block.running, block.waiting, block.longest_wait_s) == (0, 0, 0)  # no queue folder
    assert block.restart_services == 0


def test_kill_at_23_and_25_hours_and_beyond_a_week(tmp_path: Path) -> None:
    put(tmp_path / "state", [minute(10), kill(23 * 3600), kill(25 * 3600)])
    block = read(tmp_path)
    assert block is not None and block.kills_24h == 1 and block.last_kill_age_s == 23 * 3600
    other = tmp_path / "other"
    put(other, [minute(10), kill(25 * 3600), kill(9 * 86400)])
    block = renders.read_renders(other, tmp_path / "queue", NOW)
    assert block is not None and block.kills_24h == 0 and block.last_kill_age_s == 25 * 3600


def test_missing_and_stale_history_give_none(tmp_path: Path) -> None:
    assert read(tmp_path) is None
    put(tmp_path / "state", [minute(4 * 60)])
    assert read(tmp_path) is None


def test_a_kill_outlives_the_lane(tmp_path: Path) -> None:
    put(tmp_path / "state", [minute(4 * 60), kill(300)])
    block = read(tmp_path)
    assert block is not None and block.avail_b is None and block.lines == 0
    assert (block.kills_24h, block.last_kill_age_s) == (1, 300)


def test_the_queue_folder_is_not_read_past_its_cap(tmp_path: Path, monkeypatch) -> None:
    put(tmp_path / "state", [minute(10)])
    queue = tmp_path / "queue"
    queue.mkdir()
    for i in range(20):
        (queue / f"{i}.json").write_text(json.dumps({"state": "running", "pid": 1}))
    monkeypatch.setattr(renders, "MAX_QUEUE", 5)
    block = read(tmp_path, alive=lambda pid: True)
    assert block is not None and block.running == 5


def test_truncated_and_odd_lines_are_skipped(tmp_path: Path) -> None:
    state = tmp_path / "state"
    put(
        state,
        [
            "not json",
            '{"kind": "minute", "available_mb": 9',  # half written
            '["a list"]',
            minute(30, avail_mb=-5),
            {**minute(20), "available_mb": "lots"},
            {**minute(10), "time": "yesterday", "available_mb": 1},
            minute(60, 28000),
        ],
    )
    block = read(tmp_path)
    assert block is not None and block.lines == 1 and block.avail_b == 28000 * MIB


def test_a_huge_file_reads_only_its_tail(tmp_path: Path) -> None:
    state = tmp_path / "state"
    put(state, [minute(10, 31000)])
    path = next((state / "history").glob("*.jsonl"))
    junk = ("x" * 1000 + "\n") * (6 * 1024)  # about 6 MB ahead of the real line
    path.write_text(junk + path.read_text())
    assert path.stat().st_size > renders.TAIL_CAP
    block = read(tmp_path)
    assert block is not None and block.avail_b == 31000 * MIB


def test_queue_counts_live_jobs_only_and_no_names(tmp_path: Path) -> None:
    put(tmp_path / "state", [minute(10)])
    queue = tmp_path / "queue"
    queue.mkdir()
    jobs = {
        "a": {"state": "running", "pid": 10, "run_start": NOW - 5, "name": "secret-job"},
        "b": {"state": "waiting", "pid": 11, "wait_start": NOW - 7300, "name": "x"},
        "c": {"state": "waiting", "pid": 11, "wait_start": NOW - 60},
        "d": {"state": "waiting", "pid": 99, "wait_start": NOW - 99999},  # pid gone
    }
    for name, job in jobs.items():
        (queue / f"{name}.json").write_text(json.dumps(job))
    (queue / "queue.lock").write_text("")
    (queue / "e.json").write_text('{"state": "wait')  # half written
    block = read(tmp_path, alive=lambda pid: pid != 99)
    assert block is not None
    assert (block.running, block.waiting, block.longest_wait_s) == (1, 2, 7300)
    dumped = json.dumps(block.model_dump())
    for secret in ("secret", "blender", "render.py", "unit"):
        assert secret not in dumped


def test_needs_restart_counts_entries_and_a_bad_file_is_none(tmp_path: Path) -> None:
    state = tmp_path / "state"
    put(state, [minute(10)])
    (state / "needs-restart.json").write_text(json.dumps([{"unit": "a"}, {"unit": "b"}]))
    block = read(tmp_path)
    assert block is not None and block.restart_services == 2
    (state / "needs-restart.json").write_text("{oops")
    block = read(tmp_path)
    assert block is not None and block.restart_services is None
