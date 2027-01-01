"""The deploy hold: a pause on the box's automatic deploys for one, two or three hours.

Added 2026-10-19. A deploy restarts the server and the host, which cuts every
turn in flight short, and ``deploy/auto-update.sh`` only waits for quiet up to
two hours before it goes ahead anyway. Holding a release back for a demo or a
long run meant ``systemctl --user stop ae-omnigent-auto-update.timer`` on the
box by hand: the Admin Center page could not show it, and nobody remembered to
start the timer again, so releases piled up unseen. The hold replaces that: a
tap on the page sets it, it ends on its own, and the page shows who set it and
until when.

This module is the server's half (the store, the routes' body and answer, and
a CLI); ``deploy/auto-update.sh`` is the other half. It reads the hold through
``deploy/compose.sh exec -T omnigent python -m ae_omni_policies.deploy_hold``,
because the file sits on the server's ``/data`` volume, which only root can
read from the box itself. The CLI prints exactly one line on stdout: ``none``,
or ``held <until epoch> <set_by>``; a file it cannot read is a reason on stderr
and exit 2, and the script then deploys as if there were no hold, so a broken
hold never blocks a release.

The file shape is ``{"version": 1, "until": <epoch s>, "set_at": <epoch s>,
"set_by": "<user>"}``; no file means no hold, and clearing removes it. Where it
lives: :data:`STATE_FILE_ENV` when set; else ``/data/ae-deploy-hold.json`` when
``/data`` is a directory (the box bind-mounts it); else nowhere, and the hold
lives in memory only, so a dev server or a test never writes to ``/``. It holds
only times and a user name, never a secret.

2026-11-27: the record gains two optional fields, ``via`` (``"master_chat"`` when the master
chat's tool set it) and ``covers`` (``{"until", "by"}``: the one hold that was still running
when this one replaced it). A record without them reads as before.
:meth:`DeployHoldStore.set_via_master` never shortens a hold that is running, and
:meth:`DeployHoldStore.end_via_master` ends only a hold the same user set through the master
chat, putting the covered hold back when it still runs.

2026-12-11: a hold is an owner hold (``kind`` ``"owner"``, also what a record with no ``kind``
reads as) or a chat hold (``kind`` ``"chat"``, with ``session_id`` and ``title``). Measured from
journald, 12 holds blocked 1056 passes from 2026-12-06 to 12-11, because nothing ended a hold
when the chat that wanted it went idle. A chat hold is set by a chat for itself (or by the master
chat for one chat, ``for_session``); the server ends it when that chat goes idle, closes or
fails (:func:`ae_omni_policies.deploy_hold_release.check`), and ``deploy/auto-update.sh``
lets a server-only release through it. An owner hold (Admin Center, a direct call with no chat,
the master chat with no ``for_session``) runs to its time limit as before. A chat never shortens
or replaces an owner hold in force (:meth:`DeployHoldStore.set_for_chat`). A chat idle on
purpose, waiting on the owner, loses its hold: intended. Known gap, not fixed: an agent that
calls the route directly with no chat gets an owner hold. When a chat hold ends, a small
``released`` note (who, why, when) stays for an hour in a sibling file, for ``deploy_status``.

The CLI prints a ``chat <session_id>`` line BEFORE the last line for a chat hold; the last line
stays exactly ``held <until epoch> <set_by>``, so a script that reads only the last line treats
every hold as an owner hold (today's behaviour, safe).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt

STATE_FILE_ENV = "AE_DEPLOY_HOLD_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-deploy-hold.json"
CHOICES = (1, 2, 3)
MAX_HOURS = 3
# A stored hold longer than this was not written by set(): the file is corrupt.
# The minute of slack covers a clock that stepped between two reads of it.
_MAX_SPAN_S = MAX_HOURS * 3600 + 60
CODE_NOT_SAVED = "deploy_hold_not_saved"
VIA_MASTER = "master_chat"
KIND_OWNER = "owner"
KIND_CHAT = "chat"
RELEASE_REASONS = ("idle", "closed", "failed")
#: How long a released note stays for ``deploy_status``.
RELEASED_KEEP_S = 3600
_TITLE_CAP = 80
_SPACE = re.compile(r"\s+")


class HoldRequest(BaseModel):
    """``POST /v1/ae/deploy/hold``: how many hours, whole, 1 to 3.

    Strict like Fabric's keep awake: ``"2"`` or ``2.5`` is a 422.
    """

    model_config = ConfigDict(extra="forbid")

    hours: StrictInt = Field(ge=CHOICES[0], le=MAX_HOURS)
    via: Literal["master_chat", "chat"] | None = None
    #: With ``via`` ``"chat"``: the chat the hold is for (the caller's own, or the one the master
    #: chat names).
    session_id: str | None = Field(default=None, min_length=1, max_length=200)


class HoldView(BaseModel):
    """What all three routes answer: the hold as the page shows it."""

    held: bool
    until: str | None
    set_at: str | None
    set_by: str | None
    remaining_s: int
    choices: list[int]
    error: str | None
    kind: str | None = None
    session_id: str | None = None
    title: str | None = None
    released: dict[str, object] | None = None


@dataclass(frozen=True)
class Covered:
    """The hold a master chat hold replaced while it still ran: its end and its setter."""

    until: int
    by: str
    kind: str = KIND_OWNER
    session_id: str | None = None
    title: str | None = None
    first_set_at: int | None = None


@dataclass(frozen=True)
class Hold:
    """A hold as stored: epoch seconds and who set it, and how (see the module docstring)."""

    until: int
    set_at: int
    set_by: str
    via: str | None = None
    covers: Covered | None = None
    kind: str = KIND_OWNER
    session_id: str | None = None
    title: str | None = None
    #: A chat hold: when its chat first held (renewals keep it); the 3 hour cap counts from it.
    first_set_at: int | None = None


@dataclass(frozen=True)
class Reading:
    """What a read found: the hold in force (``None`` when there is none or it
    has expired), and why the file could not be read, when it could not."""

    hold: Hold | None
    error: str | None = None


class DeployHoldSaveError(OSError):
    """The hold could not be written or removed; what was there is unchanged.

    Its text holds the file path and the system error: it goes to the server log, and a
    user is told :data:`NOT_SAVED_MESSAGE` instead.
    """


#: What a user is told for a :class:`DeployHoldSaveError`.
NOT_SAVED_MESSAGE = "The deploy hold could not be saved; the server log has the details."


# Epoch seconds past this (year 5138) cannot be formatted, so a file holding one is corrupt.
_MAX_EPOCH_S = 10**11


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def clock(epoch: int) -> str:
    """``04:46Z``: the short UTC time the log lines and the script use."""
    return datetime.fromtimestamp(epoch, UTC).strftime("%H:%MZ")


def _now(now: int | None) -> int:
    return int(time.time()) if now is None else now


def _plain_epoch(value: object) -> int | None:
    """*value* when it is a plausible whole epoch time, else ``None``."""
    if isinstance(value, int) and not isinstance(value, bool) and 0 < value < _MAX_EPOCH_S:
        return value
    return None


def _parse(raw: object) -> Hold:
    """A stored hold, checked; raises ValueError with the reason when it is not one."""
    if not isinstance(raw, dict):
        raise ValueError("not a deploy hold file (expected a JSON object)")
    if raw.get("version") != 1:
        raise ValueError(f"unknown version {raw.get('version')!r} (expected 1)")
    until, set_at, set_by = raw.get("until"), raw.get("set_at"), raw.get("set_by")
    for name, value in (("until", until), ("set_at", set_at)):
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"{name} is {value!r}, not whole epoch seconds")
    assert isinstance(until, int) and isinstance(set_at, int)
    for name, value in (("until", until), ("set_at", set_at)):
        if not 0 < value < _MAX_EPOCH_S:
            raise ValueError(f"{name} is {value!r}, not a plausible epoch time")
    if not isinstance(set_by, str) or not set_by.strip():
        raise ValueError(f"set_by is {set_by!r}, not a user name")
    if until - set_at > _MAX_SPAN_S:
        raise ValueError(f"the hold runs {until - set_at} seconds, longer than {MAX_HOURS} hours")
    via = raw.get("via") if raw.get("via") == VIA_MASTER else None
    covers = None
    raw_covers = raw.get("covers")
    if isinstance(raw_covers, dict):
        c_until, c_by = raw_covers.get("until"), raw_covers.get("by")
        if (
            isinstance(c_until, int)
            and not isinstance(c_until, bool)
            and 0 < c_until < _MAX_EPOCH_S
            and isinstance(c_by, str)
            and c_by.strip()
        ):
            c_sid = raw_covers.get("session_id")
            c_chat = (
                raw_covers.get("kind") == KIND_CHAT
                and isinstance(c_sid, str)
                and bool(c_sid.strip())
                and not _SPACE.search(c_sid.strip())
            )
            c_title = raw_covers.get("title")
            c_first = raw_covers.get("first_set_at")
            covers = Covered(
                until=c_until,
                by=c_by,
                kind=KIND_CHAT if c_chat else KIND_OWNER,
                session_id=c_sid.strip() if c_chat and isinstance(c_sid, str) else None,
                title=(
                    _clip(c_title)
                    if c_chat and isinstance(c_title, str) and c_title.strip()
                    else None
                ),
                first_set_at=_plain_epoch(c_first) if c_chat else None,
            )
    # 2026-12-11: no ``kind`` (an old file), or a chat hold with no chat id, reads as owner.
    session_id = raw.get("session_id")
    chat = (
        raw.get("kind") == KIND_CHAT
        and isinstance(session_id, str)
        and bool(session_id.strip())
        and not _SPACE.search(session_id.strip())
    )
    title = raw.get("title")
    return Hold(
        first_set_at=_plain_epoch(raw.get("first_set_at")) if chat else None,
        until=until,
        set_at=set_at,
        set_by=set_by,
        via=via,
        covers=covers,
        kind=KIND_CHAT if chat else KIND_OWNER,
        session_id=session_id.strip() if chat and isinstance(session_id, str) else None,
        title=_clip(title) if chat and isinstance(title, str) and title.strip() else None,
    )


def _clip(title: str) -> str:
    one = _SPACE.sub(" ", title).strip()
    return one if len(one) <= _TITLE_CAP else one[: _TITLE_CAP - 1].rstrip() + "…"


@dataclass(frozen=True)
class EndResult:
    """What :meth:`DeployHoldStore.end_via_master` found and did.

    ``kind`` is ``none`` (no hold in force), ``foreign`` (the hold was not set by this user
    through the master chat; left alone), ``ended`` or ``restored`` (the covered hold is back
    in force, in ``now``). ``before`` is the hold that was in force.
    """

    kind: str
    before: Hold | None
    now: Hold | None = None


class DeployHoldStore:
    """The one hold, kept in a JSON file (memory only without a path).

    With a file, every read goes to the file: the script's CLI reads it from
    another process, so the file is the only truth and nothing is cached here.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._path = path
        self._memory: Hold | None = None
        self._memory_released: dict[str, object] | None = None

    @property
    def path(self) -> Path | None:
        """The file the hold is kept in, ``None`` when it is kept in memory."""
        return self._path

    def _stored(self) -> Hold | None:
        """The stored hold, expired or not; raises ValueError for a corrupt file."""
        if self._path is None:
            return self._memory
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise ValueError(f"could not read {self._path}: {exc}") from exc
        try:
            raw = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"{self._path} is not valid JSON ({exc})") from exc
        try:
            return _parse(raw)
        except ValueError as exc:
            raise ValueError(f"{self._path}: {exc}") from exc

    def read(self, *, now: int | None = None) -> Reading:
        """The hold in force at *now*; an expired one reads as none, a corrupt one as none
        with the reason in ``error``."""
        with self._lock:
            try:
                hold = self._stored()
            except ValueError as exc:
                return Reading(None, error=str(exc))
        if hold is None:
            return Reading(None)
        at = _now(now)
        if hold.until <= at:
            return Reading(None)
        # 2026-10-19: _parse bounds only until - set_at. A clock that jumped back
        # after the set, or a hand-edited file, leaves an until far ahead of now,
        # so the cap is checked against now as well and reads like a corrupt file.
        if hold.until - at > _MAX_SPAN_S:
            where = self._path or "the deploy hold"
            return Reading(
                None,
                error=(
                    f"{where}: the hold ends {hold.until - at} seconds from now, "
                    f"more than {MAX_HOURS} hours away"
                ),
            )
        return Reading(hold)

    def _write(self, hold: Hold) -> None:
        assert self._path is not None
        body: dict[str, object] = {
            "version": 1,
            "until": hold.until,
            "set_at": hold.set_at,
            "set_by": hold.set_by,
        }
        if hold.via is not None:
            body["via"] = hold.via
        if hold.covers is not None:
            cov: dict[str, object] = {"until": hold.covers.until, "by": hold.covers.by}
            if hold.covers.kind == KIND_CHAT:
                cov.update(
                    kind=KIND_CHAT,
                    session_id=hold.covers.session_id,
                    title=hold.covers.title,
                    first_set_at=hold.covers.first_set_at,
                )
            body["covers"] = cov
        if hold.kind == KIND_CHAT:
            body["kind"] = KIND_CHAT
            body["session_id"] = hold.session_id
            body["title"] = hold.title
            if hold.first_set_at is not None:
                body["first_set_at"] = hold.first_set_at
        self._write_json(self._path, body, "hold")

    @staticmethod
    def _write_json(path: Path, body: dict[str, object], what: str) -> None:
        tmp: str | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ae-deploy-hold-", dir=str(path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(body, handle, separators=(",", ":"))
            os.replace(tmp, path)
        except OSError as exc:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            raise DeployHoldSaveError(
                f"could not write the {what} file {path} ({exc}); check that the folder is "
                "writable and has space, then retry."
            ) from exc

    def set(self, hours: int, user: str, *, now: int | None = None) -> Hold:
        """Hold deploys for *hours* from *now*, replacing any hold (a corrupt file included).

        :raises ValueError: When *hours* is not one of :data:`CHOICES`.
        :raises DeployHoldSaveError: When the file could not be written.
        """
        if hours not in CHOICES:
            raise ValueError(f"hours must be one of {CHOICES}, not {hours!r}")
        start = _now(now)
        hold = Hold(until=start + hours * 3600, set_at=start, set_by=user.strip() or "local")
        with self._lock:
            self._put(hold)
        return hold

    def set_no_shorter(
        self, hours: int, user: str, *, now: int | None = None
    ) -> tuple[Hold | None, Hold | None]:
        """:meth:`set`, unless the hold in force ends later: ``(new hold, None)`` or
        ``(None, running)`` with nothing changed.

        :raises ValueError: *hours* is not one of :data:`CHOICES`.
        :raises DeployHoldSaveError: The file could not be written.
        """
        start = _now(now)
        with self._lock:
            current = self.read(now=start).hold
            if current is not None and current.until > start + hours * 3600:
                return None, current
            return self.set(hours, user, now=start), None

    def _put(self, hold: Hold) -> None:
        """Store *hold* (caller holds the lock)."""
        if self._path is None:
            self._memory = hold
        else:
            self._write(hold)

    def set_via_master(
        self, hours: int, user: str, *, now: int | None = None
    ) -> tuple[Hold | None, Hold | None]:
        """Set a hold for the master chat's tool: ``(new hold, None)`` or ``(None, running)``.

        A hold that is in force and already runs to or past the asked time is left as it is
        and returned. Otherwise the new hold replaces it, remembering a replaced hold that is
        still running in ``covers`` (when that hold is this user's own earlier master chat
        hold, its own ``covers`` carries over instead, so ending the newest does not bring
        back the older one of the same user).

        :raises ValueError: *hours* is not one of :data:`CHOICES`.
        :raises DeployHoldSaveError: The file could not be written.
        """
        if hours not in CHOICES:
            raise ValueError(f"hours must be one of {CHOICES}, not {hours!r}")
        start = _now(now)
        who = user.strip() or "local"
        until = start + hours * 3600
        with self._lock:
            current = self.read(now=start).hold
            # Only an owner hold covers an owner ask; a chat hold is replaced (2026-12-11).
            if current is not None and current.kind == KIND_OWNER and current.until >= until:
                return None, current
            covers = None
            if current is not None:
                if current.via == VIA_MASTER and current.set_by == who:
                    covers = current.covers
                else:
                    covers = Covered(
                        until=current.until,
                        by=current.set_by,
                        kind=current.kind,
                        session_id=current.session_id,
                        title=current.title,
                        first_set_at=current.first_set_at,
                    )
                if current.kind == KIND_CHAT:
                    until = max(until, current.until)
            hold = Hold(until=until, set_at=start, set_by=who, via=VIA_MASTER, covers=covers)
            self._put(hold)
        return hold, None

    def set_for_chat(
        self,
        session_id: str,
        title: str,
        hours: int,
        set_by: str,
        *,
        now: int | None = None,
    ) -> tuple[Hold | None, Hold | None]:
        """Hold deploys for one chat: ``(new hold, None)`` or ``(None, running)`` with nothing
        changed (2026-12-11).

        An owner hold in force always wins and is returned, however short. A chat hold in force
        is never replaced by another chat's, and the same chat asking again extends its own (never
        shortened, and never past :data:`MAX_HOURS` from when it first held).

        :raises ValueError: *hours* is not one of :data:`CHOICES`, or *session_id* is empty.
        :raises DeployHoldSaveError: The file could not be written.
        """
        if hours not in CHOICES:
            raise ValueError(f"hours must be one of {CHOICES}, not {hours!r}")
        sid = session_id.strip()
        if not sid or _SPACE.search(sid):
            raise ValueError("session_id must be one chat id with no spaces")
        start = _now(now)
        until = start + hours * 3600
        with self._lock:
            current = self.read(now=start).hold
            first = start
            if current is not None:
                # An owner hold, or another chat's, stays; this chat is not protected by it.
                if current.kind == KIND_OWNER or current.session_id != sid:
                    return None, current
                first = current.first_set_at or current.set_at
                until = min(until, first + MAX_HOURS * 3600)
                if current.until >= until:
                    return None, current
            hold = Hold(
                first_set_at=first,
                until=until,
                set_at=start,
                set_by=set_by.strip() or "local",
                kind=KIND_CHAT,
                session_id=sid,
                title=_clip(title) if title.strip() else None,
            )
            self._put(hold)
        return hold, None

    def _released_path(self) -> Path | None:
        return (
            None
            if self._path is None
            else self._path.with_name(self._path.stem + "-released.json")
        )

    def released(self, *, now: int | None = None) -> dict[str, object] | None:
        """The note a chat hold's release left, while under :data:`RELEASED_KEEP_S` old; else
        ``None`` (an unreadable note too)."""
        at = _now(now)
        with self._lock:
            if self._path is None:
                note = self._memory_released
            else:
                try:
                    raw = json.loads(self._released_path().read_text(encoding="utf-8"))  # type: ignore[union-attr]
                except (OSError, ValueError):
                    return None
                note = raw if isinstance(raw, dict) else None
        if note is None:
            return None
        released_at = note.get("at")
        if not isinstance(released_at, int) or at - released_at > RELEASED_KEEP_S:
            return None
        return {
            "session_id": note.get("session_id"),
            "title": note.get("title"),
            "reason": note.get("reason"),
            "at": _iso(released_at),
        }

    def release_chat(
        self, session_id: str, reason: str, *, set_at: int | None = None, now: int | None = None
    ) -> Hold | None:
        """End the hold only when it is a chat hold for *session_id*; returns it, else ``None``.

        With *set_at*, only when the hold still has that ``set_at`` (a renewed hold stays).
        Leaves a ``released`` note (:meth:`released`). An owner hold, or another chat's, stays.

        :raises ValueError: *reason* is not one of :data:`RELEASE_REASONS`.
        :raises DeployHoldSaveError: The file or the note could not be written or removed.
        """
        if reason not in RELEASE_REASONS:
            raise ValueError(f"reason must be one of {RELEASE_REASONS}, not {reason!r}")
        at = _now(now)
        with self._lock:
            current = self.read(now=at).hold
            if current is None or current.kind != KIND_CHAT or current.session_id != session_id:
                return None
            if set_at is not None and current.set_at != set_at:
                return None
            self.clear(now=at)
            note: dict[str, object] = {
                "session_id": session_id,
                "title": current.title,
                "reason": reason,
                "at": at,
            }
            if self._path is None:
                self._memory_released = note
            else:
                self._write_json(self._released_path(), note, "released note")  # type: ignore[arg-type]
        return current

    def clear_if_until(self, until: int, *, now: int | None = None) -> bool:
        """End the hold only when it is the one that ends at *until*; ``True`` when it did.

        :raises DeployHoldSaveError: The file exists and could not be removed.
        """
        with self._lock:
            current = self.read(now=now).hold
            if current is None or current.until != until:
                return False
            self.clear(now=now)
            return True

    def end_via_master(
        self, user: str, *, until: int | None = None, now: int | None = None
    ) -> EndResult:
        """End the hold the master chat's tool set for *user*; leave any other hold alone.

        With *until*, only the hold that ends at that time is ended, checked under the lock (a
        newer hold, even one set the same way by the same user, is ``foreign`` and kept).

        When the hold covers one that still runs, that hold is put back (its end and setter)
        instead of the hold being cleared.

        :raises DeployHoldSaveError: The file could not be written or removed.
        """
        at = _now(now)
        who = user.strip() or "local"
        with self._lock:
            current = self.read(now=at).hold
            if current is None:
                return EndResult("none", None)
            if current.via != VIA_MASTER or current.set_by != who:
                return EndResult("foreign", current)
            if until is not None and current.until != until:
                return EndResult("foreign", current)
            covers = current.covers
            if covers is not None and covers.until > at:
                restored = Hold(
                    until=covers.until,
                    set_at=at,
                    set_by=covers.by,
                    kind=covers.kind,
                    session_id=covers.session_id,
                    title=covers.title,
                    first_set_at=covers.first_set_at,
                )
                self._put(restored)
                return EndResult("restored", current, restored)
            self.clear(now=at)
            return EndResult("ended", current)

    def clear(self, *, now: int | None = None) -> Reading:
        """End the hold now (removing nothing is fine); returns what was in force before.

        :raises DeployHoldSaveError: When the file exists and could not be removed.
        """
        # One lock for the read and the unlink (2026-10-19, hence the RLock): a set
        # landing between them would be deleted without being reported.
        with self._lock:
            before = self.read(now=now)
            if self._path is None:
                self._memory = None
                return before
            try:
                self._path.unlink(missing_ok=True)
            except OSError as exc:
                raise DeployHoldSaveError(
                    f"could not remove {self._path} ({exc}); deploys stay held until it "
                    "expires. Check the folder's permissions, then retry."
                ) from exc
        return before


def view(
    reading: Reading,
    *,
    now: int | None = None,
    released: dict[str, object] | None = None,
) -> HoldView:
    """The routes' answer for *reading*; *released* is :meth:`DeployHoldStore.released`."""
    hold = reading.hold
    if hold is None:
        return HoldView(
            held=False,
            until=None,
            set_at=None,
            set_by=None,
            remaining_s=0,
            choices=list(CHOICES),
            error=reading.error,
            released=released,
        )
    return HoldView(
        held=True,
        until=_iso(hold.until),
        set_at=_iso(hold.set_at),
        set_by=hold.set_by,
        remaining_s=max(0, hold.until - _now(now)),
        choices=list(CHOICES),
        error=reading.error,
        kind=hold.kind,
        session_id=hold.session_id,
        title=hold.title,
    )


def _default_path() -> Path | None:
    raw = (os.environ.get(STATE_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    if DATA_DIR.is_dir():
        return DATA_DIR / DATA_FILE_NAME
    return None


_store: DeployHoldStore | None = None
_store_lock = threading.Lock()


def store() -> DeployHoldStore:
    """The process-wide store, built on first use from :data:`STATE_FILE_ENV` or ``/data``."""
    global _store
    with _store_lock:
        if _store is None:
            _store = DeployHoldStore(_default_path())
        return _store


def reset_store(replacement: DeployHoldStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


def main(*, now: int | None = None) -> int:
    """The CLI ``deploy/auto-update.sh`` reads: the last stdout line, exit 0; or exit 2.

    ``none`` when no hold is in force; ``held <until epoch> <set_by>`` while one
    is, with any whitespace in the user name replaced by ``_`` so the line splits
    into exactly three words. A chat hold (2026-12-11) prints ``chat <session_id>`` on a line
    before that last line. A corrupt or unreadable file prints the reason on
    stderr, nothing on stdout, and exits 2.
    """
    reading = store().read(now=now)
    if reading.error is not None:
        print(f"ae deploy hold: {reading.error}", file=sys.stderr)
        return 2
    hold = reading.hold
    if hold is None:
        print("none")
    else:
        if hold.kind == KIND_CHAT:
            print(f"chat {hold.session_id}")
        print(f"held {hold.until} {_SPACE.sub('_', hold.set_by.strip())}")
    return 0


__all__ = [
    "CHOICES",
    "CODE_NOT_SAVED",
    "DATA_DIR",
    "KIND_CHAT",
    "KIND_OWNER",
    "MAX_HOURS",
    "NOT_SAVED_MESSAGE",
    "RELEASED_KEEP_S",
    "RELEASE_REASONS",
    "STATE_FILE_ENV",
    "VIA_MASTER",
    "Covered",
    "DeployHoldSaveError",
    "DeployHoldStore",
    "EndResult",
    "Hold",
    "HoldRequest",
    "HoldView",
    "Reading",
    "clock",
    "main",
    "reset_store",
    "store",
    "view",
]


if __name__ == "__main__":
    sys.exit(main())
