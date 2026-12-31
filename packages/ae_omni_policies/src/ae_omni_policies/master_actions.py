"""The master chat's action log (2026-12-03): one JSON line per Away or Steer action.

Every action the master chat takes under Steer or Away (a merge, a resume, a re-brief, a close)
appends ``{"user", "at", "action", "target", "result"}`` to :data:`LOG_FILE` (default
``/data/ae-master-actions.jsonl``; :data:`LOG_FILE_ENV` overrides it; with neither the log lives
in memory only, so a test or dev server never writes to ``/``). The end-of-Away card reads only
the owner's own lines (:func:`read` filters by user), so one account never sees another's.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

_logger = logging.getLogger(__name__)

LOG_FILE_ENV = "AE_MASTER_ACTIONS_FILE"
DATA_DIR = Path("/data")
LOG_FILE_NAME = "ae-master-actions.jsonl"
#: Longest text kept for a target or a result, and most lines one read returns.
FIELD_CAP = 300
READ_CAP = 200

_lock = threading.Lock()
_memory: list[dict[str, object]] = []
_warned = False


def _path() -> Path | None:
    raw = (os.environ.get(LOG_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    if DATA_DIR.is_dir():
        return DATA_DIR / LOG_FILE_NAME
    return None


def reset_memory() -> None:
    """Forget the in-memory lines (tests)."""
    with _lock:
        _memory.clear()


def append(user: str, action: str, target: str, result: str, *, now: float | None = None) -> None:
    """Add one line for *user*. A failed write is logged once and kept in memory."""
    global _warned
    line: dict[str, object] = {
        "user": user,
        "at": time.time() if now is None else now,
        "action": action[:FIELD_CAP],
        "target": target[:FIELD_CAP],
        "result": result[:FIELD_CAP],
    }
    path = _path()
    with _lock:
        if path is None:
            _memory.append(line)
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(line, separators=(",", ":")) + "\n")
        except OSError as exc:
            _memory.append(line)
            if not _warned:
                _warned = True
                _logger.warning(
                    "ae master actions: could not write %s (%s); lines are kept in memory only. "
                    "Check that the folder is writable.",
                    path,
                    exc,
                )


class LogUnreadable(Exception):
    """The log file exists but could not be read: unknown, never "no actions"."""


def is_refusal(row: dict[str, object]) -> bool:
    return str(row.get("action") or "").endswith(" refused")


def read(
    user: str, since: float = 0.0, until: float | None = None
) -> tuple[list[dict[str, object]], int, int]:
    """*user*'s own lines with ``since <= at <= until``, oldest first: the last
    :data:`READ_CAP` of them, how many matched in all, and how many of those were refusals.

    :raises LogUnreadable: When the file is there but cannot be read.
    """
    mine = _matching(user, since, until)
    return mine[-READ_CAP:], len(mine), sum(1 for r in mine if is_refusal(r))


#: The line written when a merge passes its check, before ae-merge runs.
MERGE_STARTED = "merge started"
#: Actions whose line is a merge's result (a later one settles its "merge started").
MERGE_RESULT_ACTIONS = ("merge", "merged-unchecked-head")


def is_done(row: dict[str, object]) -> bool:
    """A finished action: a merge that merged, or a Steer action that ran."""
    action, result = str(row.get("action") or ""), str(row.get("result") or "")
    if action == "merge":
        return result == "merged"  # "merged (not confirmed: ...)" is not known to be done
    if action in MERGE_RESULT_ACTIONS:
        return result.startswith("merged head")
    return action.startswith("steer ") and not is_refusal(row) and result == "done"


def summarize(
    user: str, since: float, until: float | None
) -> tuple[list[dict[str, object]], int, int, int]:
    """The Away window's lines for the owner's card: the last :data:`READ_CAP` lines to show,
    how many there are, how many were refused and how many finished (:func:`is_done`).

    A "merge started" line is shown only when no result line followed it for the same pull
    request, as "started, no result"; it never counts as done.

    :raises LogUnreadable: When the file is there but cannot be read.
    """
    mine = _matching(user, since, until)
    shown: list[dict[str, object]] = []
    for i, row in enumerate(mine):
        if row.get("action") == MERGE_STARTED:
            target = row.get("target")
            if any(
                r.get("action") in MERGE_RESULT_ACTIONS and r.get("target") == target
                for r in mine[i + 1 :]
            ):
                continue
            row = {**row, "result": "started, no result"}
        shown.append(row)
    refused = sum(1 for r in shown if is_refusal(r))
    done = sum(1 for r in shown if is_done(r))
    return shown[-READ_CAP:], len(shown), refused, done


def _matching(user: str, since: float, until: float | None) -> list[dict[str, object]]:
    """Every one of *user*'s lines in the window, oldest first."""
    path = _path()
    rows: list[dict[str, object]] = []
    with _lock:
        if path is not None:
            try:
                text = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                text = ""
            except OSError as exc:
                _logger.warning("ae master actions: could not read %s (%s).", path, exc)
                raise LogUnreadable(str(exc)) from exc
            for raw in text.splitlines():
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
        rows.extend(_memory)
    end = float("inf") if until is None else until

    def at(r: dict[str, object]) -> float:
        try:
            return float(r.get("at") or 0)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return -1.0

    mine = [r for r in rows if r.get("user") == user and since <= at(r) <= end]
    mine.sort(key=at)
    return mine
