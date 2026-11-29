"""Which session is each user's master chat, kept on the server (2026-11-27).

The sidebar's Master chat row opens the owner's master chat. The server remembers its
session id here, one per user, and nothing else decides it: a label cannot, because any
client with edit access can write one and a fork copies it. Only ``POST /v1/ae/master-chat``
writes (:func:`set`); ``GET`` and ``POST`` drop an entry whose session is gone, archived,
not top level or no longer the user's (:func:`clear`). Every server decision about the master
chat asks :func:`is_master` by session id: the slot count (``sessions.working_sessions``,
which the slot cap and ``/v1/ae/capacity`` share), the slot cap's own prompt gate, the
your-move list, and ``create_session`` (a create whose ``orchestrator`` is the master chat
starts a chat of its own, since the master chat leads no family).

The file shape is ``{"version": 1, "users": {"<user>": "<session id>"}}``. Where it lives:
:data:`STATE_FILE_ENV` when set; else ``/data/ae-master-chat.json`` when ``/data`` is a
directory; else nowhere, and the ids live in memory only (a dev server or a test never writes
to ``/``). It follows :mod:`ae_omni_policies.sidebar_prefs` (one lock, atomic replace, an
unreadable file is moved aside) with three differences: the file is loaded before the first
answer of any kind (a restart must not leave the master chat holding a slot until someone
asks), a failed write keeps the entry in memory and logs one warning (raising would create a
new master chat on every click), and the single-user key is dropped by the first signed-in
``GET`` or ``POST /v1/ae/master-chat`` (:meth:`MasterChatStore.get` called with
``multi_user=True``); :func:`is_master` reads never drop it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_MASTER_CHAT_STATE_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-master-chat.json"
# The one key a single-user runtime (no accounts) uses.
SINGLE_USER_KEY = "_single_user"


class MasterChatStore:
    """User id to master chat session id, optionally mirrored to a JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._path = path
        self._users: dict[str, str] = {}
        self._loaded = False
        self._memory_only = False
        self._warned = False

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self._path is None:
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self._quarantine(exc)
            return
        users = raw.get("users") if isinstance(raw, dict) else None
        if not isinstance(users, dict):
            self._quarantine("not a master chat state file")
            return
        self._users = {str(k): v for k, v in users.items() if isinstance(v, str) and v}

    def _quarantine(self, reason: object) -> None:
        assert self._path is not None
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        aside = self._path.with_name(f"{self._path.name}.corrupt-{stamp}")
        try:
            os.replace(self._path, aside)
        except OSError as exc:
            self._memory_only = True
            _logger.warning(
                "ae master chat: %s is unreadable (%s) and could not be moved aside (%s); "
                "ids stay in memory until restart. Fix or remove the file.",
                self._path,
                reason,
                exc,
            )
            return
        _logger.warning(
            "ae master chat: %s was unreadable (%s); moved it to %s and started empty.",
            self._path,
            reason,
            aside,
        )

    def _save(self) -> None:
        if self._path is None or self._memory_only:
            return
        tmp: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ae-master-chat-", dir=str(self._path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "users": self._users}, handle, separators=(",", ":"))
            os.replace(tmp, self._path)
        except OSError as exc:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            if not self._warned:
                self._warned = True
                _logger.warning(
                    "ae master chat: could not write %s (%s); the id is kept in memory only. "
                    "Check that the folder is writable.",
                    self._path,
                    exc,
                )

    def get(self, user: str, *, multi_user: bool = False) -> str | None:
        """The registered session id for *user*, or ``None``.

        :param multi_user: The caller is a real account: the single-user key is dropped first
            (an install that moved to accounts keeps no exempt session from before).
        """
        with self._lock:
            self._load()
            if multi_user and SINGLE_USER_KEY in self._users:
                del self._users[SINGLE_USER_KEY]
                self._save()
            return self._users.get(user)

    def set(self, user: str, session_id: str) -> None:
        """Register *session_id* as *user*'s master chat (only the POST route calls this)."""
        with self._lock:
            self._load()
            self._users[user] = session_id
            self._save()

    def clear(self, user: str) -> None:
        """Forget *user*'s entry."""
        with self._lock:
            self._load()
            if self._users.pop(user, None) is not None:
                self._save()

    def entries(self, *, multi_user: bool = False) -> dict[str, str]:
        """A copy of user key to master chat session id.

        :param multi_user: Accounts are on: the single-user key is dropped first, as in
            :meth:`get`.
        """
        with self._lock:
            self._load()
            if multi_user and SINGLE_USER_KEY in self._users:
                del self._users[SINGLE_USER_KEY]
                self._save()
            return dict(self._users)

    def ids(self) -> frozenset[str]:
        """Every registered session id."""
        with self._lock:
            self._load()
            return frozenset(self._users.values())


def _default_path() -> Path | None:
    raw = (os.environ.get(STATE_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    if DATA_DIR.is_dir():
        return DATA_DIR / DATA_FILE_NAME
    return None


_store: MasterChatStore | None = None
_store_lock = threading.Lock()


def store() -> MasterChatStore:
    """The process-wide store, built on first use."""
    global _store
    with _store_lock:
        if _store is None:
            _store = MasterChatStore(_default_path())
        return _store


def reset_store(replacement: MasterChatStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


def is_master(session_id: str | None) -> bool:
    """Whether *session_id* is a registered master chat: the one question every rule asks."""
    return bool(session_id) and session_id in store().ids()


__all__ = [
    "SINGLE_USER_KEY",
    "STATE_FILE_ENV",
    "MasterChatStore",
    "is_master",
    "reset_store",
    "store",
]
