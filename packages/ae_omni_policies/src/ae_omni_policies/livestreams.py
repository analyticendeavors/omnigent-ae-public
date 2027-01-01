"""The livestream schedule behind the Social tab (2026-12-10).

A daily pipeline (agents-and-automation, ``youtube-guests/``) tracks the livestream guest slots
in a secret gist. This module reads that state, builds the views the page shows, and keeps the
ticks people make as overrides:

* The state file is only ever read. Views are built field by field from an allow-list, so no
  gist metadata reaches a response.
* The overrides live in one local file, which is authoritative, and are copied to a second gist
  file the pipeline reads. The copy always sends the whole current file (never a queue of
  changes) and retries until GitHub takes it.
* A missing or damaged local file is seeded from the gist copy before anything is written, so a
  lost volume never wipes the ticks.

The gist id is treated like a password. This module logs fixed labels only, and talks to GitHub
with :mod:`http.client`, which writes no request log and is not traced the way ``httpx`` is.

Guest names, mail subjects and previews are written by outside people. Every string is stripped
of control and format characters and capped, and a link is passed on only when it is https to a
host on :data:`LINK_HOSTS`.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import http.client
import json
import logging
import os
import re
import tempfile
import threading
import time
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from ae_omni_policies import admin_cards

_logger = logging.getLogger(__name__)

CARD_ID = "livestreams"
TOKEN_ENV = "AE_GUEST_GIST_TOKEN"
GIST_ENV = "AE_GUEST_GIST_ID"
FILE_ENV = "AE_LIVESTREAMS_FILE"
SITE_ENV = "AE_STREAMS_SITE_URL"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-livestreams.json"

#: The two files of the gist, as the pipeline's ``state.js`` names them.
STATE_NAME = "guest-pipeline-state.json"
OVERRIDES_NAME = "guest-overrides.json"

API_HOST = "api.github.com"
TIMEOUT_S = 15.0
BODY_CAP = 2 * 1024 * 1024
CACHE_S = 60.0
#: The waits between tries of one push; after the last, the next read or tick starts again.
PUSH_DELAYS: tuple[float, ...] = (0.0, 2.0, 10.0, 30.0, 120.0, 300.0)

SLOT_KEY = re.compile(r"(ae|hc)-[0-9]{4}-[0-9]{2}-[0-9]{2}")
_GIST_ID = re.compile(r"[0-9A-Za-z]{1,64}")
PACIFIC = ZoneInfo("America/Los_Angeles")
HOSTS = ("reid", "steve", "joint")
#: The override fields, and the state property each one replaces (``state.js``).
FIELDS: dict[str, str] = {
    "host": "host",
    "skip": "isVacation",
    "contentRequestSent": "contentRequestSent",
    "contentReceived": "contentReceived",
    "equipmentTest": "equipmentTestFound",
    "linkedinReidPosted": "linkedinReidPosted",
    "linkedinStevePosted": "linkedinStevePosted",
    "adRun": "adRun",
    "blogPublished": "blogPublished",
}
LINK_HOSTS = frozenset(
    {
        "outlook.office.com",
        "outlook.office365.com",
        "outlook.live.com",
        "youtube.com",
        "www.youtube.com",
        "youtu.be",
        "app.hubspot.com",
        "studio.youtube.com",
    }
)
SUMMARY_MAX = 4000
SUBJECT_MAX = 200
PREVIEW_MAX = 150
TEXT_MAX = 4000
NAME_MAX = 120
TITLE_MAX = 200
LINK_MAX = 2000
#: Under the extension bridge's cap of 32,768 UTF-16 code units (not bytes), as it counts them.
RESPONSE_CAP = 32_000
#: ``CONTENT_LEAD_DAYS`` of the pipeline's ``build-digest.js``.
CONTENT_LEAD_DAYS = 10
#: The pipeline's own tiers: urgent is 7 days out or nearer, upcoming 21.
URGENT_DAYS = 7
UPCOMING_DAYS = 21
#: Past this a step is not due yet.
PLAN_DAYS = 42
#: LinkedIn: post about two weeks out, and again within three days.
PROMO_DAYS = 14
PROMO_LATE_DAYS = 3

STEP_LABELS: tuple[tuple[str, str], ...] = (
    ("guest", "Guest"),
    ("content", "Content"),
    ("test", "Equipment test"),
    ("event", "YouTube and StreamYard"),
    ("host", "Host"),
    ("promo", "LinkedIn promo"),
    ("wrapup", "Wrap-up"),
)

#: What a person does, by task id (:func:`open_tasks`): its words, and the step it belongs to.
TASKS: dict[str, tuple[str, str]] = {
    "content-request": ("Content request", "content"),
    "content": ("Content in", "content"),
    "test": ("Equipment test", "test"),
    "event": ("YouTube event", "event"),
    "host": ("Pick host", "host"),
    "promo-reid": ("Reid's post", "promo"),
    "promo-steve": ("Steve's post", "promo"),
    "paid-promotion": ("YouTube paid promotion", "wrapup"),
}


class GistError(RuntimeError):
    """A gist call that failed; the message is a fixed label, never a URL or an id."""


class LivestreamsError(RuntimeError):
    """A request that cannot be served: *status* and a message safe to show."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


# ── settings ────────────────────────────────────────────────────────────────


def _setting(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def enabled() -> bool:
    """The card is on here and both gist settings are set."""
    return bool(_setting(TOKEN_ENV) and _setting(GIST_ENV)) and admin_cards.is_on(CARD_ID)


def site_url() -> str | None:
    """:data:`SITE_ENV` when it is a plain https address, else ``None``."""
    raw = _setting(SITE_ENV)
    return raw if _https_parts(raw) is not None else None


def utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── cleaning ────────────────────────────────────────────────────────────────


def clean(value: Any, cap: int, *, lines: bool = False) -> str | None:
    """*value* without control, format or surrogate characters, at most *cap* long.

    With *lines*, line breaks stay (templates, drafts and the summary are copied as written);
    otherwise the answer is one line. Anything that is not text, or is empty, is ``None``.
    """
    if not isinstance(value, str):
        return None
    text = value[: cap * 4]
    if lines:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = text.replace(" ", "\n").replace(" ", "\n")
    out: list[str] = []
    for char in text:
        if lines and char == "\n":
            out.append(char)
            continue
        kind = unicodedata.category(char)
        if kind in ("Cf", "Cs"):
            continue
        out.append(" " if kind in ("Cc", "Zl", "Zp") else char)
    text = "".join(out)
    text = text.strip() if lines else " ".join(text.split())
    return text[:cap] or None


def _https_parts(value: str) -> str | None:
    """The host of a plain https address (no sign-in part, port or backslash), else ``None``."""
    if not value or len(value) > LINK_MAX or "\\" in value:
        return None
    if any(c.isspace() or unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in value):
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or "@" in parts.netloc or port not in (None, 443):
        return None
    return parts.hostname or None


def link(value: Any) -> str | None:
    """*value* when it is an https link to a host on :data:`LINK_HOSTS`, else ``None``."""
    if not isinstance(value, str):
        return None
    return value if _https_parts(value) in LINK_HOSTS else None


# ── GitHub ──────────────────────────────────────────────────────────────────


def _gist_call(method: str, body: bytes | None = None) -> bytes:
    """One call on the gist. Every failure is a :class:`GistError` with a fixed label."""
    token, gist = _setting(TOKEN_ENV), _setting(GIST_ENV)
    if not _GIST_ID.fullmatch(gist):
        raise GistError(f"{GIST_ENV} is not a gist id; set it to the id alone")
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "omnigent-ae",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    deadline = time.monotonic() + TIMEOUT_S
    conn = http.client.HTTPSConnection(API_HOST, timeout=TIMEOUT_S)
    try:
        conn.request(method, f"/gists/{gist}", body=body, headers=headers)
        reply = conn.getresponse()
        status = reply.status
        data = bytearray()
        if status == 200:
            while chunk := reply.read1(65536):
                data += chunk
                if len(data) > BODY_CAP and method == "GET":
                    raise GistError("the gist is over 2 MB; prune old slots from the state file")
                if len(data) > 4 * BODY_CAP or time.monotonic() > deadline:
                    raise GistError("GitHub did not answer in time")
    except TimeoutError:
        raise GistError("GitHub did not answer in time") from None
    except (OSError, http.client.HTTPException, ValueError):
        raise GistError("GitHub could not be reached") from None
    finally:
        conn.close()
    if status in (401, 403):
        raise GistError(f"GitHub refused the token (HTTP {status}); check {TOKEN_ENV}")
    if status == 404:
        raise GistError(f"the gist was not found; check {GIST_ENV} and the token's account")
    if status != 200:
        raise GistError(f"GitHub answered HTTP {status}")
    return bytes(data)


@dataclass(frozen=True)
class Snapshot:
    """One good read of the gist: the slots by key, and the overrides file as text."""

    slots: dict[str, dict[str, Any]]
    overrides: str | None
    read_at: datetime


def _file_text(files: Mapping[str, Any], name: str) -> str | None:
    entry = files.get(name)
    if entry is None:
        return None
    if not isinstance(entry, dict) or entry.get("truncated"):
        raise GistError(f"{name} is too large for GitHub to send whole")
    content = entry.get("content")
    return content if isinstance(content, str) else None


def parse_gist(body: bytes, now: datetime) -> Snapshot:
    try:
        files = json.loads(body)["files"]
        text = _file_text(files, STATE_NAME)
        if text is None:
            raise GistError(f"the gist has no {STATE_NAME}")
        raw = json.loads(text)["slots"]
        slots = {
            slot["slotKey"]: slot
            for slot in raw
            if isinstance(slot, dict)
            and isinstance(slot.get("slotKey"), str)
            and SLOT_KEY.fullmatch(slot["slotKey"])
        }
        return Snapshot(slots, _file_text(files, OVERRIDES_NAME), now)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise GistError(f"{STATE_NAME} could not be parsed") from None


# ── overrides ───────────────────────────────────────────────────────────────


def valid_value(field: str, value: Any) -> bool:
    """Whether *value* is one the pipeline's ``sanitizeOverrides`` accepts for *field*."""
    if field == "host":
        return isinstance(value, str) and value in HOSTS
    return field in FIELDS and isinstance(value, bool)


def sanitize(raw: Any) -> dict[str, dict[str, dict[str, Any]]]:
    """Only well-formed slot keys, the nine fields and correctly typed values."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    if not isinstance(raw, dict):
        return out
    for key, fields in raw.items():
        if not SLOT_KEY.fullmatch(str(key)) or not isinstance(fields, dict):
            continue
        for name, entry in fields.items():
            if isinstance(entry, dict) and valid_value(name, entry.get("value")):
                out.setdefault(key, {})[name] = {
                    "value": entry["value"],
                    "by": clean(entry.get("by"), NAME_MAX) or "",
                    "at": clean(entry.get("at"), 40) or "",
                }
    return out


def known_only(
    data: Mapping[str, Any], known: Mapping[str, Any]
) -> dict[str, dict[str, dict[str, Any]]]:
    """Only the slots the state holds, as the pipeline's ``sanitizeOverrides`` keeps them."""
    return {key: value for key, value in data.items() if key in known}


def parse_overrides(
    text: str | None, known: Mapping[str, Any]
) -> dict[str, dict[str, dict[str, Any]]]:
    """The gist's overrides file for the *known* slots; missing or empty is ``{}``. Damaged
    raises, so that a file nobody could read is never replaced."""
    if text is None or not text.strip():
        return {}
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        raw = None
    if not isinstance(raw, dict):
        raise GistError(f"{OVERRIDES_NAME} in the gist is not valid; fix or delete that file")
    return known_only(sanitize(raw), known)


class OverrideStore:
    """The local overrides file: one lock, atomic 0600 writes, and what still has to be pushed.

    ``pending`` says the gist copy is behind. ``cleared`` says a person took the last tick back,
    which is the only way an empty file may replace one with entries.
    """

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._loaded = False
        self._data: dict[str, dict[str, dict[str, Any]]] = {}
        self.pending = False
        self.cleared = False
        self.seq = 0

    def _load_locked(self) -> bool:
        if self._loaded:
            return True
        if self.path is None:
            return False
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if raw["version"] != 1 or not isinstance(raw["overrides"], dict):
                return False
        except FileNotFoundError:
            return False
        except (ValueError, KeyError, TypeError, RecursionError):
            return False
        self._data = sanitize(raw["overrides"])
        self.pending = bool(raw.get("pending"))
        self.cleared = bool(raw.get("cleared"))
        self._loaded = True
        return True

    def load(self) -> bool:
        """Whether the local file is usable. An ``OSError`` other than "missing" raises."""
        with self._lock:
            return self._load_locked()

    def _save(self, data: Mapping[str, Any], pending: bool, cleared: bool) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=self.path.parent, prefix=".ae-livestreams-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                os.fchmod(out.fileno(), 0o600)
                json.dump(
                    {"version": 1, "pending": pending, "cleared": cleared, "overrides": data}, out
                )
                out.flush()
                os.fsync(out.fileno())
            os.replace(name, self.path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name)

    def seed(self, data: dict[str, dict[str, dict[str, Any]]]) -> None:
        """Take the gist copy when the file is missing or damaged (kept as .damaged-<time>)."""
        with self._lock:
            if self._load_locked():
                return
            if self.path is None:
                _logger.warning("livestreams: no overrides file; ticks are kept in memory only")
            elif self.path.exists():
                aside = f"{self.path.name}.damaged-{time.time_ns()}"
                os.replace(self.path, self.path.with_name(aside))
                _logger.warning("livestreams: the overrides file was damaged and was set aside")
            self._save(data, False, False)
            self._data, self._loaded = data, True

    def _unexplained_empty_locked(self) -> bool:
        """Empty, and no person emptied it: the gist copy may hold ticks this file lost."""
        return not self._data and not self.cleared

    def unexplained_empty(self) -> bool:
        with self._lock:
            return self._loaded and self._unexplained_empty_locked()

    def reconcile(self, held: dict[str, dict[str, dict[str, Any]]]) -> bool:
        """Take the gist copy *held* in place of an unexplained empty store; ``True`` if taken."""
        with self._lock:
            if not (held and self._load_locked() and self._unexplained_empty_locked()):
                return False
            self._save(held, False, False)
            self._data, self.pending = held, False
            return True

    def data(self) -> dict[str, dict[str, dict[str, Any]]]:
        with self._lock:
            return copy.deepcopy(self._data)

    def outbox(self) -> tuple[dict[str, dict[str, dict[str, Any]]], int, bool, bool]:
        with self._lock:
            return copy.deepcopy(self._data), self.seq, self.pending, self.cleared

    def write(
        self,
        key: str,
        field: str,
        value: Any,
        by: str,
        at: str,
        held: dict[str, dict[str, dict[str, Any]]] | None,
    ) -> None:
        """Set one override, or remove it when *value* is ``None``. Saved before it counts.

        *held* is the gist copy (``None`` when it could not be parsed). An unexplained empty
        store starts from it, under this lock, so a write never drops ticks the gist still has.
        """
        with self._lock:
            if not self._load_locked():
                raise LivestreamsError(503, "The ticks are not loaded yet; retry in a minute.")
            if self._unexplained_empty_locked():
                if held is None:
                    raise LivestreamsError(
                        503, f"The tick was not saved; fix or delete {OVERRIDES_NAME} in the gist."
                    )
                data = copy.deepcopy(held)
            else:
                data = copy.deepcopy(self._data)
            if value is None:
                if data.get(key, {}).pop(field, None) is None:
                    return
                if not data[key]:
                    del data[key]
            else:
                data.setdefault(key, {})[field] = {"value": value, "by": by, "at": at}
            self._save(data, True, not data)
            self._data, self.pending, self.cleared = data, True, not data
            self.seq += 1

    def pushed(self, seq: int) -> None:
        """The content of write number *seq* reached the gist; a later write stays pending."""
        with self._lock:
            if seq != self.seq:
                return
            self.pending = False
            try:
                self._save(self._data, False, self.cleared)
            except OSError:
                _logger.warning("livestreams: could not record that the ticks were copied")


def _default_path() -> Path | None:
    raw = _setting(FILE_ENV)
    if raw:
        return Path(raw)
    if FILE_ENV in os.environ:
        return None
    if DATA_DIR.is_dir():
        return DATA_DIR / DATA_FILE_NAME
    return None


# ── the service ─────────────────────────────────────────────────────────────


class Service:
    """The 60 s gist cache (one read at a time), the overrides and the push to the gist."""

    def __init__(self, path: Path | None) -> None:
        self.overrides = OverrideStore(path)
        self._read_lock = asyncio.Lock()
        self._push_lock = asyncio.Lock()
        self._snapshot: Snapshot | None = None
        self._error: str | None = None
        self._tried: float | None = None
        self.push_task: asyncio.Task[None] | None = None

    async def read(self) -> tuple[Snapshot | None, str | None]:
        """The newest good read, and why the last try failed (``None`` when it did not)."""
        async with self._read_lock:
            if self._tried is None or time.monotonic() - self._tried >= CACHE_S:
                try:
                    body = await asyncio.to_thread(_gist_call, "GET")
                    self._snapshot = parse_gist(body, utcnow())
                    self._error = None
                except GistError as exc:
                    self._error = str(exc)
                    _logger.warning("livestreams: gist read failed: %s", exc)
                self._tried = time.monotonic()
        return self._snapshot, self._error

    async def current(
        self,
    ) -> tuple[Snapshot | None, dict[str, dict[str, dict[str, Any]]], str | None]:
        """(state, overrides, error). Seeds the local file when it needs it and starts a push."""
        snapshot, error = await self.read()
        try:
            loaded = await asyncio.to_thread(self.overrides.load)
            if snapshot is None:
                if not loaded:
                    return None, {}, error or "the gist has not been read yet"
            elif not loaded or self.overrides.unexplained_empty():
                held = parse_overrides(snapshot.overrides, snapshot.slots)
                take = self.overrides.reconcile if loaded else self.overrides.seed
                await asyncio.to_thread(take, held)
        except GistError as exc:
            return snapshot, {}, str(exc)
        except OSError:
            _logger.warning("livestreams: the overrides file could not be read or written")
            return snapshot, {}, f"the overrides file could not be used; check {FILE_ENV}"
        self.kick()
        return snapshot, self.overrides.data(), error

    def kick(self) -> None:
        """Start the push when something is waiting and none is running."""
        if self.overrides.pending and (self.push_task is None or self.push_task.done()):
            self.push_task = asyncio.get_running_loop().create_task(self._drain())

    async def _drain(self) -> None:
        tries = 0
        while self.overrides.pending and tries < len(PUSH_DELAYS):
            await asyncio.sleep(PUSH_DELAYS[tries])
            if await self.push():
                tries = 0
            else:
                tries += 1

    async def push(self) -> bool:
        """Send the whole current overrides file once; ``False`` when it has to be retried."""
        async with self._push_lock:
            data, seq, pending, cleared = self.overrides.outbox()
            if not pending:
                return True
            if self._snapshot is None or not self._snapshot.slots:
                return False  # which slots exist is not known, so nothing can be published
            send = known_only(data, self._snapshot.slots)
            try:
                if not send and not cleared:
                    body = await asyncio.to_thread(_gist_call, "GET")
                    fresh = parse_gist(body, utcnow())
                    held = parse_overrides(fresh.overrides, fresh.slots)
                    if held:  # never publish an empty file over one with ticks
                        if not await asyncio.to_thread(self.overrides.reconcile, held):
                            await asyncio.to_thread(self.overrides.pushed, seq)
                        return True
                content = json.dumps(send, indent=2, sort_keys=True)
                patch = {"files": {OVERRIDES_NAME: {"content": content}}}
                await asyncio.to_thread(_gist_call, "PATCH", json.dumps(patch).encode())
            except GistError as exc:
                _logger.warning("livestreams: copying the ticks to the gist failed: %s", exc)
                return False
            except OSError:
                _logger.warning("livestreams: the overrides file could not be written")
                return False
            await asyncio.to_thread(self.overrides.pushed, seq)
            return True

    def close(self) -> None:
        if self.push_task is not None and not self.push_task.done():
            with contextlib.suppress(RuntimeError):  # its loop may be gone already
                self.push_task.cancel()


_service: Service | None = None
_service_lock = threading.Lock()


def service() -> Service:
    global _service
    with _service_lock:
        if _service is None:
            _service = Service(_default_path())
        return _service


def reset_service() -> None:
    """Drop the process-wide cache and store (tests)."""
    global _service
    with _service_lock:
        if _service is not None:
            _service.close()
        _service = None


# ── views ───────────────────────────────────────────────────────────────────


def effective(
    slot: Mapping[str, Any], overrides: Mapping[str, Mapping[str, Any]]
) -> dict[str, Any]:
    """A copy of the state slot with the human ticks laid over it."""
    out = dict(slot)
    for name, entry in overrides.get(str(slot.get("slotKey")), {}).items():
        out[FIELDS[name]] = entry["value"]
    return out


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def slot_date(slot: Mapping[str, Any]) -> date | None:
    return _date(slot.get("date")) or _date(str(slot.get("slotKey"))[3:])


def content_deadline(slot: Mapping[str, Any], day: date) -> date:
    """The pipeline's stored deadline, else its rule: the Monday of the week ten days before."""
    stored = _date(slot.get("contentDeadline"))
    if stored is not None:
        return stored
    target = day - timedelta(days=CONTENT_LEAD_DAYS)
    return target - timedelta(days=target.weekday())


def start_moment(slot: Mapping[str, Any]) -> datetime | None:
    """When the stream starts: the YouTube listing, else the calendar event."""
    raw = slot.get("youtubeScheduledStartTime")
    zone: Any = None
    if not raw:
        raw = slot.get("calendarStartTime")
        name = str(slot.get("calendarStartTimeZone") or "")
        if name == "Pacific Standard Time":
            zone = PACIFIC
        elif name == "UTC":
            zone = UTC
        else:
            try:
                zone = ZoneInfo(name)
            except (KeyError, ValueError, OSError):
                return None
    try:
        moment = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        if zone is None:
            return None
        moment = moment.replace(tzinfo=zone)
    return moment


def start_time(slot: Mapping[str, Any]) -> str | None:
    """:func:`start_moment` as "9:30 AM PT"."""
    moment = start_moment(slot)
    if moment is None:
        return None
    local = moment.astimezone(PACIFIC)
    return f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'} PT"


def _channel(slot: Mapping[str, Any]) -> str:
    """ "ae" or "hc", from the slot key."""
    return str(slot.get("slotKey"))[:2]


def _wrapped(slot: Mapping[str, Any]) -> bool:
    return bool(slot.get("adRun") and slot.get("blogPublished"))


def slot_state(slot: Mapping[str, Any], days: int) -> str:
    if slot.get("isVacation"):
        return "skipped"
    if days < 0:
        return "wrapup" if slot.get("isFilled") and not _wrapped(slot) else "done"
    if slot.get("isFilled"):
        return "booked"
    return "placeholder" if slot.get("calendarEventFound") else "no_guest"


def _pending(done: Any, *, late: bool, due: bool) -> str:
    if done:
        return "done"
    return "late" if late else ("due" if due else "todo")


def _step_statuses(slot: Mapping[str, Any], day: date, today: date, state: str) -> dict[str, str]:
    days = (day - today).days
    out = dict.fromkeys((step for step, _label in STEP_LABELS), "na")
    if state == "skipped":
        return out
    done = {
        "guest": slot.get("isFilled"),
        "content": slot.get("contentRequestSent") and slot.get("contentReceived"),
        "test": slot.get("equipmentTestFound"),
        "event": slot.get("youtubeBroadcastCreated") and slot.get("hasStreamYardLink"),
        # Steve never hosts HC streams, so HC has no choice to make.
        "host": _channel(slot) == "hc" or slot.get("host") in HOSTS,
        "promo": slot.get("linkedinReidPosted") and slot.get("linkedinStevePosted"),
    }
    if days < 0:
        for step, ok in done.items():
            out[step] = "done" if ok else "na"
        if slot.get("isFilled"):
            # The paid promotion is owed from the day after; a blog post often lags by weeks.
            out["wrapup"] = _pending(_wrapped(slot), late=not slot.get("adRun"), due=True)
        return out
    soon = days <= URGENT_DAYS
    if state in ("no_guest", "placeholder"):
        out["guest"] = _pending(False, late=days <= UPCOMING_DAYS, due=days <= PLAN_DAYS)
        if out["guest"] == "todo":
            for step in done:
                out[step] = "todo"
        return out
    overdue = not slot.get("contentRequestSent") and today > content_deadline(slot, day)
    out["guest"] = "done"
    out["content"] = _pending(done["content"], late=soon or overdue, due=True)
    out["test"] = _pending(done["test"], late=soon, due=days <= PLAN_DAYS)
    out["event"] = _pending(done["event"], late=soon, due=days <= PLAN_DAYS)
    out["host"] = _pending(done["host"], late=soon, due=days <= UPCOMING_DAYS)
    out["promo"] = _pending(done["promo"], late=days <= PROMO_LATE_DAYS, due=days <= PROMO_DAYS)
    # Nothing to wrap up until the stream has aired: to do, never due.
    out["wrapup"] = _pending(_wrapped(slot), late=False, due=False)
    return out


def open_tasks(slot: Mapping[str, Any]) -> list[str]:
    """The ids of what is still open before a booked stream."""
    checks = (
        ("content-request", slot.get("contentRequestSent")),
        ("content", slot.get("contentReceived")),
        ("test", slot.get("equipmentTestFound")),
        ("event", slot.get("youtubeBroadcastCreated") and slot.get("hasStreamYardLink")),
        ("host", _channel(slot) == "hc" or slot.get("host") in HOSTS),
        # Both posts on both channels, as the pipeline's ``isSlotComplete`` counts them.
        ("promo-reid", slot.get("linkedinReidPosted")),
        ("promo-steve", slot.get("linkedinStevePosted")),
    )
    return [name for name, done in checks if not done]


def open_now(slot: Mapping[str, Any], state: str, statuses: Mapping[str, str]) -> list[str]:
    """The task ids that are due or late: what the schedule row counts and the detail lists."""
    if state == "wrapup":
        return [] if slot.get("adRun") else ["paid-promotion"]
    if state != "booked":
        return []
    return [t for t in open_tasks(slot) if statuses[TASKS[t][1]] in ("due", "late")]


def task_names(ids: Sequence[str]) -> list[str]:
    return [TASKS[task][0] for task in ids]


def _next(slot: Mapping[str, Any], days: int, state: str, todo: Sequence[str]) -> str:
    if state == "skipped":
        return "Skipped"
    if state == "done":
        return "Done"
    if state == "wrapup":
        if not todo:
            return "Blog post pending"
        return "Paid promotion" + ("" if slot.get("blogPublished") else " (blog post pending)")
    if state in ("no_guest", "placeholder"):
        return "Book guest or skip" if days <= UPCOMING_DAYS else "Book guest"
    return ", ".join(task_names(todo)) or "On track"


def slot_view(slot: Mapping[str, Any], today: date) -> dict[str, Any]:
    """The list row of an effective slot (``slot_date`` must not be ``None``)."""
    day = slot_date(slot)
    assert day is not None
    days = (day - today).days
    state = slot_state(slot, days)
    statuses = _step_statuses(slot, day, today, state)
    todo = open_now(slot, state, statuses)
    key = str(slot["slotKey"])
    return {
        "key": key,
        "channel": _channel(slot),
        "date": day.isoformat(),
        "weekday": f"{day:%a}",
        "start": start_time(slot),
        "days": days,
        "guest": clean(slot.get("guestName"), NAME_MAX) if slot.get("isFilled") else None,
        "title": clean(slot.get("youtubeBroadcastTitle") or slot.get("eventTitle"), TITLE_MAX),
        "state": state,
        "dim": state in ("skipped", "done"),
        "steps": [
            {"id": step, "label": label, "status": statuses[step]} for step, label in STEP_LABELS
        ],
        "open": todo,
        "next": _next(slot, days, state, todo),
    }


def _today(now: datetime) -> date:
    # Days count from the Pacific date on purpose; the pipeline counts from UTC midnight.
    return now.astimezone(PACIFIC).date()


def _listed(
    snapshot: Snapshot, overrides: Mapping[str, Mapping[str, Any]], today: date
) -> list[dict[str, Any]]:
    """Every stream still to come, and past ones that owe their wrap-up. A past stream whose
    wrap-up a person ticked stays listed (dim), so the tick can be taken back."""
    rows = []
    for key, raw in snapshot.slots.items():
        slot = effective(raw, overrides)
        day = slot_date(slot)
        if day is None:
            continue
        if day < today:
            ticked = {"adRun", "blogPublished"} & set(overrides.get(key, {}))
            if slot_state(slot, -1) != "wrapup" and not ticked:
                continue
        rows.append(slot_view(slot, today))
    rows.sort(key=lambda r: (r["date"], r["key"]))
    return rows


def _units(value: Any) -> int:
    """The size of *value* as JSON in UTF-16 code units, which the extension bridge counts."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return len(text.encode("utf-16-le")) // 2


async def overview(now: datetime | None = None) -> dict[str, Any]:
    snapshot, overrides, error = await service().current()
    today = _today(now or utcnow())
    answer: dict[str, Any] = {
        "read_at": _iso(snapshot.read_at) if snapshot else None,
        "stale": error is not None,
        "error": error,
        "site_url": site_url(),
        "slots": _listed(snapshot, overrides, today) if snapshot else [],
    }
    while answer["slots"] and _units(answer) > RESPONSE_CAP:
        answer["slots"].pop()  # the farthest stream goes first
    return answer


def _draft(raw: Any) -> str | None:
    """The stored LinkedIn draft ``{hook, body, hashtags}`` as one pasteable text."""
    if not isinstance(raw, dict):
        return None
    tags = raw.get("hashtags")
    if isinstance(tags, list):
        tags = " ".join(t for t in tags if isinstance(t, str))
    parts = [clean(p, TEXT_MAX, lines=True) for p in (raw.get("hook"), raw.get("body"), tags)]
    return "\n\n".join(p for p in parts if p)[:TEXT_MAX] or None


def _email(slot: Mapping[str, Any]) -> dict[str, Any]:
    messages = []
    raw = slot.get("emailMessages")
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        messages.append(
            {
                "at": clean(item.get("at"), 40),
                "direction": "in" if item.get("direction") == "in" else "out",
                "subject": clean(item.get("subject"), SUBJECT_MAX) or "",
                "preview": clean(item.get("preview"), PREVIEW_MAX) or "",
                "web_link": link(item.get("webLink")),
            }
        )
    messages.sort(key=lambda m: m["at"] or "", reverse=True)  # newest first
    replied = next((m["at"] for m in messages if m["direction"] == "in" and m["at"]), None)
    return {
        "summary": clean(slot.get("emailSummary"), SUMMARY_MAX, lines=True),
        "last_reply_at": replied or clean(slot.get("lastGuestReplyDate"), 40),
        "messages": messages,
        "clipped": 0,
    }


def _fit_detail(answer: dict[str, Any]) -> None:
    """Under the bridge cap: the oldest messages go first, then the long texts are halved."""
    email = answer["email"]
    size = _units(answer)
    while email["messages"] and size > RESPONSE_CAP:
        size -= _units(email["messages"].pop()) + 1
        email["clipped"] += 1
    texts = [
        (email, "summary"),
        (answer, "content_request_template"),
        (answer, "equipment_test_template"),
        (answer["drafts"], "reid"),
        (answer["drafts"], "steve"),
    ]
    for _round in range(40):
        if _units(answer) <= RESPONSE_CAP:
            return
        holder, name = max(texts, key=lambda t: len(t[0][t[1]] or ""))
        holder[name] = (holder[name] or "")[: len(holder[name] or "") // 2] or None


def detail_view(
    raw: Mapping[str, Any], overrides: Mapping[str, Mapping[str, Any]], today: date
) -> dict[str, Any]:
    slot = effective(raw, overrides)
    day = slot_date(slot)
    assert day is not None
    row = slot_view(slot, today)
    fields: dict[str, dict[str, Any]] = {}
    held = overrides.get(row["key"], {})
    for name, prop in FIELDS.items():
        if name in held:
            fields[name] = {
                "value": held[name]["value"],
                "source": "override",
                "by": held[name]["by"],
                "at": held[name]["at"],
            }
            continue
        value: Any = raw.get(prop)
        if name == "host":
            value = value if value in HOSTS else None
        else:
            value = bool(value)
        fields[name] = {"value": value, "source": "pipeline"}
    host = slot.get("host") if slot.get("host") in HOSTS else None
    if host is None and row["channel"] == "hc":
        host = "reid"
    answer = {
        **row,
        "guest_email": clean(slot.get("guestEmail"), 254) if slot.get("isFilled") else None,
        "youtube_url": link(slot.get("youtubeBroadcastUrl")),
        "host": host,
        "fields": fields,
        "equipment_test_date": clean(slot.get("equipmentTestDate"), 40),
        "event_found": bool(slot.get("youtubeBroadcastCreated")),
        "streamyard_found": bool(slot.get("hasStreamYardLink")),
        "drafts": {
            "reid": _draft(slot.get("linkedinDraftReid")),
            "steve": _draft(slot.get("linkedinDraftSteve")),
        },
        "content_request_template": clean(
            slot.get("contentRequestTemplate"), TEXT_MAX, lines=True
        ),
        "equipment_test_template": clean(slot.get("equipmentTestTemplate"), TEXT_MAX, lines=True),
        "content_deadline": content_deadline(slot, day).isoformat(),
        "email": _email(slot),
    }
    _fit_detail(answer)
    return answer


def _no_slot() -> LivestreamsError:
    return LivestreamsError(404, "No such livestream slot; reload the schedule.")


async def _slot(key: str) -> tuple[Snapshot, dict[str, Any]]:
    """The read that holds slot *key*, and the slot; 404 or 503 otherwise."""
    if not SLOT_KEY.fullmatch(key):
        raise _no_slot()
    snapshot, _overrides, error = await service().current()
    if snapshot is None:
        raise LivestreamsError(503, f"The schedule could not be read: {error}.")
    slot = snapshot.slots.get(key)
    if slot is None or slot_date(slot) is None:
        raise _no_slot()
    return snapshot, slot


async def detail(key: str, now: datetime | None = None) -> dict[str, Any]:
    _snapshot, slot = await _slot(key)
    return detail_view(slot, service().overrides.data(), _today(now or utcnow()))


async def set_field(key: str, field: str, value: Any, by: str) -> dict[str, Any]:
    """Tick, change or take back (``None``) one field; answers the new detail."""
    if field not in FIELDS:
        raise LivestreamsError(400, f"Unknown field; use one of {', '.join(FIELDS)}.")
    if value is not None and not valid_value(field, value):
        wants = "reid, steve or joint" if field == "host" else "true or false"
        raise LivestreamsError(400, f"{field} takes {wants}, or null to take the tick back.")
    snapshot, slot = await _slot(key)
    service_ = service()
    now = utcnow()
    try:
        gist_copy = parse_overrides(snapshot.overrides, snapshot.slots)
    except GistError:
        gist_copy = None
    try:
        await asyncio.to_thread(
            service_.overrides.write, key, field, value, by, _iso(now), gist_copy
        )
    except OSError:
        _logger.warning("livestreams: the overrides file could not be written")
        raise LivestreamsError(500, f"The tick was not saved; check {FILE_ENV}.") from None
    _logger.info("livestreams: %s set %s on %s to %s", by, field, key, value)
    service_.kick()
    return detail_view(slot, service_.overrides.data(), _today(now))


async def upcoming(within_days: int, now: datetime) -> tuple[list[dict[str, Any]], bool]:
    """For Needs you: (booked or empty streams within *within_days*, and aired ones that still
    owe their paid promotion however old, whether the read is sure).

    Each row holds only ids, dates and counts, never anything a guest wrote.
    """
    snapshot, overrides, error = await service().current()
    if snapshot is None:
        return [], False
    today = _today(now)
    rows = []
    for key, raw in snapshot.slots.items():
        slot = effective(raw, overrides)
        day = slot_date(slot)
        if day is None or (day - today).days > within_days:
            continue
        state = slot_state(slot, (day - today).days)
        if state in ("skipped", "done"):
            continue
        empty = state not in ("booked", "wrapup")
        todo = open_now(slot, state, _step_statuses(slot, day, today, state))
        if empty or todo:
            rows.append(
                {
                    "key": key,
                    "channel": key[:2],
                    "date": day,
                    "days": (day - today).days,
                    "empty": empty,
                    "open": todo,
                }
            )
    rows.sort(key=lambda r: (r["date"], r["key"]))
    return rows, error is None
