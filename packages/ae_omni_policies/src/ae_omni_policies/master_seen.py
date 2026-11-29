"""When each user last opened their master chat (2026-11-28): the red dot's other half.

``GET /v1/ae/master-chat`` says ``unseen`` when a note (the brief loop's ``note_at``) is newer
than the time kept here. The only writer is ``POST /v1/ae/master-chat/seen``; the loop that
writes ``ae-master-notes.json`` never touches this file, so each file has one writer.

The file is ``{"version": 1, "users": {"<user key>": <epoch s>}}``. Where it lives:
:data:`STATE_FILE_ENV` when set; else ``/data/ae-master-seen.json`` when ``/data`` is a
directory; else memory only (a dev server or a test never writes to ``/``). One lock, every
write a temp file plus an atomic rename. A missing, oversized or broken file reads as empty,
which shows the dot until the next open; a failed write keeps the time in memory and logs one
warning.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_MASTER_SEEN_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-master-seen.json"
MAX_FILE_BYTES = 1_000_000


class SeenStore:
    """User key to the epoch seconds of the last open, optionally mirrored to a file."""

    def __init__(self, path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._path = path
        self._users: dict[str, float] = {}
        self._loaded = False

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self._path is None:
            return
        try:
            if self._path.stat().st_size > MAX_FILE_BYTES:
                _logger.warning(
                    "master seen: %s is over the size cap; reading it as empty", self._path
                )
                return
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            _logger.warning("master seen: %s is unreadable; reading it as empty", self._path)
            return
        users = raw.get("users") if isinstance(raw, dict) else None
        if isinstance(users, dict):
            self._users = {
                str(k): float(v)
                for k, v in users.items()
                if isinstance(v, int | float) and not isinstance(v, bool)
            }

    def get(self, key: str) -> float:
        """The time *key* last opened the master chat; 0 when never."""
        with self._lock:
            self._load()
            return self._users.get(key, 0.0)

    def mark(self, key: str, at: float | None = None) -> None:
        """Record that *key* opened the master chat now."""
        with self._lock:
            self._load()
            self._users[key] = time.time() if at is None else at
            self._save()

    def _save(self) -> None:
        if self._path is None:
            return
        tmp: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ae-master-seen-", dir=str(self._path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "users": self._users}, handle, separators=(",", ":"))
            os.replace(tmp, self._path)
        except OSError as exc:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            _logger.warning(
                "master seen: could not write %s (%s); the dot may return after a restart",
                self._path,
                exc,
            )


def _default_path() -> Path | None:
    raw = (os.environ.get(STATE_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / DATA_FILE_NAME if DATA_DIR.is_dir() else None


_store: SeenStore | None = None
_store_lock = threading.Lock()


def store() -> SeenStore:
    """The process's store, built on first use."""
    global _store
    with _store_lock:
        if _store is None:
            _store = SeenStore(_default_path())
        return _store


def reset_store(replacement: SeenStore | None = None) -> None:
    """Replace the process's store (tests)."""
    global _store
    with _store_lock:
        _store = replacement


__all__ = ["SeenStore", "reset_store", "store"]
