"""The owner's Merge for me presses held while GitHub's hourly limit is spent (2026-12-22).

A press reads the pull request before it records the yes. While the limit is spent GitHub
refuses that read, so the press used to be lost: seven in 28 minutes on 2026-12-22. Now the
press is held here, as a note only. It is not a yes: ``ae-merge`` and the Git mode gate never
read this file. When the limit is over, ``router.release_kept_presses`` runs the normal press
once, with a fresh read of GitHub, and only that can store the yes. The yes keeps the time of
the press, so a force-push, a close, a reopen or a draft since then still voids it.

One row per pull request, in a file of its own beside the Git mode store, so an older build can
still read that store. A file that cannot be read counts as empty: the button then simply shows
as not pressed. No row is held longer than :data:`KEEP_S`; one that ends without a yes keeps
its reason for the card until then.
"""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Literal

from ae_omni_policies import preset_runs

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_KEPT_PRESSES_FILE"
STATE_FILE_NAME = "ae-kept-presses.json"
#: No press is held longer: GitHub's limit resets within the hour, and one more may follow.
KEEP_S = 2 * 3600.0
#: How long a read or a note that fails for another reason is tried again before the press ends.
GIVE_UP_S = 600.0
RETRY_S = 30.0

#: Why a held press ended without a yes: the pull request changed since, or GitHub or the
#: server would not confirm it.
Ended = Literal["changed", "unconfirmed"]

_SHA = re.compile(r"[0-9a-f]{40}")
_NUMBERS = ("at", "until", "next_try")
_TEXTS = ("by_user", "session")


def _valid(row: object) -> bool:
    def number(value: object) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    return (
        isinstance(row, dict)
        and isinstance(row.get("head"), str)
        and _SHA.fullmatch(row["head"]) is not None
        and all(number(row.get(key)) for key in _NUMBERS)
        and all(isinstance(row.get(key), str) and row[key] for key in _TEXTS)
        and isinstance(row.get("covers_look"), bool)
        and (row.get("failing_since") is None or number(row["failing_since"]))
        and row.get("ended") in (None, "changed", "unconfirmed")
    )


class KeptPresses:
    """The held presses: :meth:`locked` is one read-change-save under a lock. Memory only when
    *path* is None. Only this server process writes the file."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._memory: dict[str, dict[str, Any]] = {}
        self.lock = threading.RLock()
        #: When each user last took back each pull request's press, so a press still on its way
        #: from before that is not held after it. Memory only: a restart ends those requests.
        self.taken_back: dict[tuple[str, str], float] = {}
        self._held: tuple[preset_runs.Signature, dict[str, dict[str, Any]]] | None = None

    def is_taken_back(self, url: str, by_user: str, at: float) -> bool:
        """Whether *by_user* took back their press on *url* after making it at *at*."""
        return at <= self.taken_back.get((url, by_user), 0.0)

    def _read(self) -> dict[str, dict[str, Any]]:
        if self.path is None:
            return copy.deepcopy(self._memory)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except ValueError:
            _logger.warning("kept presses: %s is damaged; none are held", self.path)
            return {}
        rows = raw if isinstance(raw, dict) else {}
        return {url: row for url, row in rows.items() if _valid(row)}

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """The rows, old ones too, for reading only, without the lock; parsed again only when
        the file's signature changed. Shared by every caller: never change it, hand out copies.

        :raises OSError: The file cannot be read.
        """
        if self.path is None:
            return self._read()
        signature = preset_runs.file_signature(self.path)
        held = self._held
        if signature is not None and held is not None and held[0] == signature:
            return held[1]
        rows = self._read()
        if signature is not None:
            self._held = (signature, rows)
        return rows

    def _write(self, rows: dict[str, dict[str, Any]]) -> None:
        self._held = None
        if self.path is None:
            self._memory = copy.deepcopy(rows)
            return
        tmp: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(rows, handle, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
            tmp = None
        finally:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)

    @contextlib.contextmanager
    def locked(self, now: float | None = None) -> Iterator[dict[str, dict[str, Any]]]:
        """Yield the rows to change in place, without those older than :data:`KEEP_S`; saved
        when the block ends cleanly and something changed. Blocking.

        :raises OSError: The file cannot be read or the change cannot be saved.
        """
        stamp = time.time() if now is None else now
        with self.lock:
            held = self._read()
            rows = {url: row for url, row in held.items() if stamp - row["at"] <= KEEP_S}
            before = json.dumps(held, sort_keys=True)
            yield rows
            if json.dumps(rows, sort_keys=True) != before:
                self._write(rows)


class TakenBack(Exception):
    """The press was made before the owner took it back, or before one already held."""


def keep(
    state: KeptPresses,
    url: str,
    *,
    head: str,
    by_user: str,
    session: str,
    covers_look: bool,
    at: float,
    until: float,
) -> dict[str, Any]:
    """Hold *by_user*'s press on *url* at *head*, made at *at*, until GitHub's limit resets at
    *until*. A new press replaces the last one.

    :raises OSError: The press cannot be saved.
    :raises TakenBack: A later act of the owner already settled it.
    """
    row = {
        "head": head,
        "at": at,
        "by_user": by_user,
        "session": session,
        "covers_look": covers_look,
        "until": until,
        "next_try": until,
        "failing_since": None,
        "ended": None,
    }
    with state.locked(at) as rows:
        last = rows.get(url)
        if state.is_taken_back(url, by_user, at) or (last and last["at"] > at):
            raise TakenBack
        rows[url] = dict(row)
    return row


def row_of(state: KeptPresses, url: str, now: float | None = None) -> dict[str, Any] | None:
    """*url*'s row, held or ended (``ended`` says which), else ``None``, also when the file
    cannot be read. For showing only. Blocking."""
    try:
        row = state.snapshot().get(url)
    except OSError:
        _logger.warning("kept presses: %s cannot be read", state.path, exc_info=True)
        return None
    stamp = time.time() if now is None else now
    return copy.deepcopy(row) if row is not None and stamp - row["at"] <= KEEP_S else None


def held_at(row: Mapping[str, Any] | None, head: object) -> bool:
    """Whether *row* is a press still held for the commit *head*. An unread head (``None``)
    counts: after a restart GitHub refuses the read until its limit resets, and a press that
    will still run must stay in sight with its Take it back."""
    if row is None or row["ended"] is not None:
        return False
    return head is None or (isinstance(head, str) and row["head"] == head.lower())


def due(state: KeptPresses, now: float | None = None) -> dict[str, dict[str, Any]]:
    """The held presses to try now (URL -> row). Blocking."""
    stamp = time.time() if now is None else now
    with state.locked(stamp) as rows:
        return {
            url: copy.deepcopy(row)
            for url, row in rows.items()
            if row["ended"] is None and row["next_try"] <= stamp
        }


def take_back(state: KeptPresses, url: str, by_user: str) -> dict[str, Any] | None:
    """Delete *by_user*'s press on *url*, and any of theirs still on its way. Answers the
    deleted row, else ``None``.

    :raises OSError: The file cannot be read or the change cannot be saved. The press is then
        still not run before a restart.
    """
    now = time.time()
    with state.lock:
        taken = {key: at for key, at in state.taken_back.items() if now - at <= KEEP_S}
        state.taken_back = taken | {(url, by_user): now}
    with state.locked(now) as rows:
        row = rows.get(url)
        return rows.pop(url) if row is not None and row["by_user"] == by_user else None


def drop(state: KeptPresses, url: str, at: float) -> None:
    """Delete the press on *url* made at *at*.

    :raises OSError: The file cannot be read or the change cannot be saved.
    """
    with state.locked() as rows:
        if url in rows and rows[url]["at"] == at:
            del rows[url]


def end(state: KeptPresses, url: str, at: float, why: Ended) -> None:
    """The press made at *at* ended without a yes; *why* stays for the card."""
    with state.locked() as rows:
        row = rows.get(url)
        if row is not None and row["at"] == at:
            row["ended"] = why


def wait(state: KeptPresses, url: str, at: float, until: float) -> None:
    """GitHub's limit is spent again: try the press made at *at* once it resets."""
    with state.locked() as rows:
        row = rows.get(url)
        if row is not None and row["at"] == at:
            row |= {"until": until, "next_try": until, "failing_since": None}


def failed(state: KeptPresses, url: str, at: float, now: float) -> bool:
    """A try of the press made at *at* failed for another reason: try again in
    :data:`RETRY_S`. ``True`` once it has failed for :data:`GIVE_UP_S`."""
    with state.locked(now) as rows:
        row = rows.get(url)
        if row is None or row["at"] != at:
            return False
        since = row["failing_since"] if row["failing_since"] is not None else now
        row |= {"failing_since": since, "next_try": now + RETRY_S}
        return now - since >= GIVE_UP_S


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """Where the held presses live: *STATE_FILE_ENV* (empty is memory only), else ``/data``."""
    env = environ if environ is not None else os.environ
    if STATE_FILE_ENV in env:
        raw = (env[STATE_FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: KeptPresses | None = None


def shared_state() -> KeptPresses:
    """The one state object per path the routes use."""
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = KeptPresses(path)
    return _shared


def reset_shared() -> None:
    """Forget the shared state object (tests)."""
    global _shared
    _shared = None
