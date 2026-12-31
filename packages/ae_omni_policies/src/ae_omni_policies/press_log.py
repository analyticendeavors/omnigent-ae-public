"""A lasting log of every press of the server's owner write routes (2026-12-12).

On 2026-12-12 three pull requests were marked ready or merged under the owner's GitHub
account with no agent on the box doing it, and the container log that held the only trace
is wiped by every restart. Each press of the ready, merge, yes, take-back and look-approve
routes now appends one JSON line to ``/data/ae-press-log.jsonl`` (``AE_PRESS_LOG_FILE``
overrides it; an empty value means no file), so the next unexplained merge names its user
and client. Merges made outside the server (GitHub's site or app, ``gh``, ``ae-merge``) are
not here. The file stays under about 2 MB: past that, the newest half of the lines is kept.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ae_omni_policies import preset_runs

FILE_ENV = "AE_PRESS_LOG_FILE"
FILE_NAME = "ae-press-log.jsonl"
MAX_BYTES = 2 * 1024 * 1024

_logger = logging.getLogger(__name__)
_lock = threading.Lock()


def log_path() -> Path | None:
    """:data:`FILE_ENV` (empty: no file), else the ``/data`` file if ``/data`` exists."""
    if FILE_ENV in os.environ:
        raw = (os.environ[FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / FILE_NAME
    return None


def _trim(path: Path) -> None:
    """Keep the newest half of the lines, through a temp file and ``os.replace``."""
    lines = path.read_bytes().splitlines(keepends=True)
    kept = lines[len(lines) // 2 :]
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(b"".join(kept))
    os.replace(tmp, path)


def _locked(path: Path) -> Any:
    """Open ``path`` for append and take the lock, retrying (at most 3 tries) when a trim in
    another process replaced the file after we opened it, so a line is never written to an
    unlinked file."""
    for _ in range(3):
        handle = path.open("ab+")
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            same = os.fstat(handle.fileno()).st_ino == os.stat(path).st_ino
        except OSError:
            same = False
        if same:
            return handle
        handle.close()
    raise OSError(f"{path} kept being replaced; entry not written")


def record(entry: Mapping[str, Any]) -> None:
    """Append one JSON line. Never raises: an OSError is logged as a warning."""
    path = log_path()
    if path is None:
        return
    try:
        line = json.dumps(dict(entry), sort_keys=True, default=str) + "\n"
        with _lock:
            handle = _locked(path)
            try:
                size = os.fstat(handle.fileno()).st_size
                if size:
                    handle.seek(size - 1)
                    if handle.read(1) != b"\n":  # a line cut short by a crash
                        handle.write(b"\n")
                handle.seek(0, os.SEEK_END)
                handle.write(line.encode("utf-8"))
                handle.flush()
                if path.stat().st_size > MAX_BYTES:
                    _trim(path)
            finally:
                handle.close()  # also drops the lock
    except (OSError, TypeError, ValueError) as exc:
        _logger.warning("press log %s not written: %s", path, exc)


def read(limit: int = 200) -> list[dict[str, Any]]:
    """The newest ``limit`` entries, newest first; lines that do not parse are skipped."""
    path = log_path()
    if path is None or limit < 1:
        return []
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for line in reversed(raw):
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict):
                out.append(row)
                if len(out) >= limit:
                    break
    return out
