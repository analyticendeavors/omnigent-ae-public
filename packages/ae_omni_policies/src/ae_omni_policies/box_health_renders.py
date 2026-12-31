"""The render lane's numbers for the Box health card (2026-12-17).

``box-render-lane`` (a user service) writes one history line a minute and one line per killed
render under ``~/.local/state/ae-render-lane/history/YYYY-MM-DD.jsonl``, plus
``needs-restart.json``; ``ae_render`` keeps one ``<id>.json`` per queue job in
``$XDG_RUNTIME_DIR/ae-render``. :func:`read_renders` turns them into the post's ``renders``
block, counts, sizes and ages only: a victim, command, unit, folder or job name is read to count
and dropped (the privacy rule of ``box_health_relay``).

Read-only and bounded: each history file is read from its tail (``TAIL_CAP`` bytes), at most
``MAX_FILES`` files, the queue folder at most ``MAX_QUEUE`` entries of ``QUEUE_FILE_CAP`` bytes.
A missing, stale, half-written or odd file never raises: with no fresh minute line the memory
fields are ``None`` (a kill is still told, also when the lane stopped right after it), and a
queue or restart file that cannot be read leaves only its own fields ``None``.
"""

from __future__ import annotations

import itertools
import json
import math
import os
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ae_omni_policies import box_health

MIB = 1024 * 1024
WINDOW_S = 300
"""The look-back for the lowest and highest available memory."""
STALE_S = 180
"""The newest minute line older than this means the lane is not writing."""
KILL_LOOKBACK_DAYS = 7
DAY_S = 86400
MAX_FILES = KILL_LOOKBACK_DAYS + 1
TAIL_CAP = 2 * MIB
"""How much of the end of one history file is read (a day is about 0.5 MB)."""
RESTART_CAP = MIB
MAX_QUEUE = 200
QUEUE_FILE_CAP = 64 * 1024
FUTURE_S = 120
"""A line dated further ahead than this is a clock fault and is skipped."""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _number(value: Any) -> float | None:
    """A finite, non-negative number (a bool is not one), else ``None``."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _when(line: dict[str, Any]) -> float | None:
    raw = line.get("time")
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment.timestamp() if moment.tzinfo is not None else None


def _tail(path: Path, cap: int) -> list[str]:
    """The last whole lines of *path*, reading at most *cap* bytes; ``[]`` if unreadable."""
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            start = max(0, size - cap)
            handle.seek(start)
            data = handle.read(cap)
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").split("\n")
    return lines[1:] if start > 0 else lines


def _parse(raw: str, kind: str) -> dict[str, Any] | None:
    if kind not in raw:  # cheap filter before parsing a line
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("kind") == kind else None


def _history(directory: Path, now: float) -> tuple[list[tuple[float, dict]], list[float]]:
    """(minute lines, kill times) newest files first: minutes from the last two files, kills
    from every file of the last 7 days."""
    today = datetime.fromtimestamp(now).astimezone().date()
    minutes: list[tuple[float, dict]] = []
    kills: list[float] = []
    for back in range(MAX_FILES):
        path = directory / f"{today - timedelta(days=back)}.jsonl"
        for raw in _tail(path, TAIL_CAP):
            if back < 2 and (line := _parse(raw, "minute")) is not None:
                at = _when(line)
                if at is not None and now - WINDOW_S * 2 <= at <= now + FUTURE_S:
                    minutes.append((at, line))
            elif (line := _parse(raw, "kill")) is not None:
                at = _when(line)
                if at is not None and -FUTURE_S <= now - at <= KILL_LOOKBACK_DAYS * DAY_S:
                    kills.append(at)
    return minutes, kills


def _restart_count(path: Path) -> int | None:
    try:
        if path.stat().st_size > RESTART_CAP:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return 0
    except (OSError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    return min(len(data), 1000)


def _queue(
    directory: Path, now: float, alive: Callable[[int], bool]
) -> tuple[int | None, int | None, int | None]:
    """(running, waiting, longest wait in seconds) from the live job files; a missing folder is
    an empty queue, an unreadable one is ``None`` for all three."""
    try:
        with os.scandir(directory) as entries:
            names = [
                e.name for e in itertools.islice(entries, MAX_QUEUE) if e.name.endswith(".json")
            ]
    except FileNotFoundError:
        return 0, 0, 0
    except OSError:
        return None, None, None
    running = waiting = 0
    longest = 0.0
    for name in names:
        path = directory / name
        try:
            if path.stat().st_size > QUEUE_FILE_CAP:
                continue
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # half written, or gone since the listing
        if not isinstance(job, dict):
            continue
        pid = job.get("pid")
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or not alive(pid):
            continue
        if job.get("state") == "running":
            running += 1
        elif job.get("state") == "waiting":
            waiting += 1
            began = _number(job.get("wait_start"))
            if began is not None:
                longest = max(longest, now - began)
    return running, waiting, int(max(longest, 0))


def _bytes(mb: float) -> int:
    return int(mb * MIB)


def read_renders(
    state_dir: str | Path,
    queue_dir: str | Path,
    now: float,
    alive: Callable[[int], bool] = _alive,
) -> box_health.Renders | None:
    """The ``renders`` block, or ``None`` when the lane wrote no minute line in the last three
    minutes and stopped no render in the last 7 days (not installed, or nothing to read)."""
    try:
        state = Path(state_dir)
        minutes, kills = _history(state / "history", now)
        fresh = sorted(
            (m for m in minutes if _number(m[1].get("available_mb")) is not None),
            key=lambda m: m[0],
        )
        if fresh and now - fresh[-1][0] > STALE_S:
            fresh = []
        if not fresh and not kills:
            return None
        window = [m for m in fresh if now - m[0] <= WINDOW_S]
        newest = fresh[-1][1] if fresh else {}
        avail = [_bytes(_number(m[1]["available_mb"]) or 0) for m in window]
        gpu = _number(newest.get("gpu_mb"))
        frozen = _number(newest.get("frozen_renders"))
        ages = [max(0, int(now - k)) for k in kills]
        running, waiting, longest = _queue(Path(queue_dir), now, alive)
        return box_health.Renders(
            avail_b=avail[-1] if avail else None,
            avail_min_b=min(avail, default=None),
            avail_max_b=max(avail, default=None),
            lines=len(window),
            span_s=max(0, int(now - window[0][0])) if window else 0,
            gpu_b=None if gpu is None else _bytes(gpu),
            frozen=int(frozen or 0),
            running=running,
            waiting=waiting,
            longest_wait_s=longest,
            last_kill_age_s=min(ages) if ages else None,
            kills_24h=sum(1 for a in ages if a <= DAY_S),
            restart_services=_restart_count(state / "needs-restart.json"),
        )
    except Exception:  # noqa: BLE001 (the card must never cost the rest of the post)
        return None
