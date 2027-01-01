"""Reminders: waiting Social tab items become at most two real tasks a day (2026-12-31).

An item that only sits in Needs you is cleared days late, so after its own clock it becomes a
task in the task app, sends one notification, and later one more from the same task. The rules
are in ``docs/features/admin-center.md``, "Reminders".

``AE_REMINDERS`` is ``off`` (the default), ``log`` (writes what it would make, close, notify and
hold to the state file and the server log, and never calls the task app) or ``on``. It also needs
``AE_REMINDERS_OWNER`` (whose snoozes and dismissals count) and ``AE_TASK_STORE_TZ``.

State is ``AE_REMINDERS_FILE`` (default ``/data/ae-reminders.json``). A file that cannot be read
pauses reminders: reading it as empty could file every task again.

Nothing a guest or viewer wrote goes into a task. Titles and notes are built from dates, counts,
our own video titles and our own task names.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import hashlib
import logging
import os
import re
import tempfile
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, FastAPI
from pydantic import BaseModel, Field

from ae_omni_policies import (
    admin_cards,
    attention,
    attention_dismissals,
    attention_log,
    livestreams,
    master_alerts,
    shorts_related,
    shorts_review,
    social,
    social_comments,
    taskstore,
    videos,
    watch,
)

_logger = logging.getLogger(__name__)

MODE_ENV = "AE_REMINDERS"
OWNER_ENV = "AE_REMINDERS_OWNER"
FILE_ENV = "AE_REMINDERS_FILE"
LIST_ENV = "AE_REMINDERS_LIST"
LOOP_ENV = "AE_REMINDERS_LOOP"
"""``0`` keeps the loop from starting (tests)."""
TZ_ENV = "AE_TASK_STORE_TZ"
DEFAULT_LIST = "AE Work"
DATA_DIR = Path("/data")
FILE_NAME = "ae-reminders.json"

OPENS = time(9, 0)
CLOSES = time(18, 0)
LEAD = timedelta(minutes=10)
DAILY_LIMIT = 2
CLEAN_PASSES = 2
SOCIAL_AFTER = timedelta(days=3)
SHORTS_AFTER = timedelta(days=2)
STEP3_AFTER_DAYS = 4
GUEST_DAYS = attention.GUEST_DAYS
GUEST_AGAIN_DAYS = 21
TASK_DAYS = attention.TASK_DAYS
TASK_AGAIN_DAYS = 2
BLOG_AFTER = timedelta(days=3)
BLOG_AHEAD = timedelta(days=2)
BLOG_AGAIN_DAYS = 1
BLOG_GROUP = "blog:posts"
NOTE_LINES = 40
LOG_KEPT = 200
LOG_SHOWN = 40
STARTUP_DELAY_S = 60.0
POLL_S = 300.0
STALE_AFTER = timedelta(minutes=30)
"""Without a pass for this long the job list shows reminders as failed."""
UNFINISHED = ("open", "active", "blocked")
FINISHED = ("done", "dropped", "gone")
"""``gone`` is :func:`_read_task`'s word for a task the app no longer has."""
SIMULATED = "log"
"""The task id of a task that log mode only says it would make."""

#: The sources of each area: every one that is on must be read and clean before its task may
#: close. One that is off has nothing in it.
AREA_SOURCES: dict[str, tuple[str, ...]] = {
    "social": ("social", "comments", "studio"),
    "guest": ("streams",),
    "tasks": ("streams",),
    "shorts": ("shorts",),
    "blog": ("videos",),
}
#: Who gets the last place of the day first: streams, Shorts, blog posts, Social.
RANK = {"guest": 0, "tasks": 0, "shorts": 1, "blog": 2, "social": 3}
_ID_SOURCE = {
    "social": "social",
    "comment": "comments",
    "studio": "studio",
    "guest": "streams",
    "task": "streams",
    "shorts": "shorts",
    "blog": "videos",
}
#: The sources in the job list's words.
_SOURCE_WORDS = {
    **attention.SOURCE_NAMES,
    "comments": "Comments",
    "dismissals": "Snoozed items",
}
#: The line that says whose task it is, wherever it stands in the note and whatever follows it.
_KEY = re.compile(r"^Reminder key: (social|blog:posts|(?:guest|tasks|shorts):\S+) ", re.MULTILINE)
_DATED = r"(?:AE|HC|YouTube) [A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2}"
_TITLES = {
    "social": re.compile(r"Social: \d+ waiting"),
    "guest": re.compile(_DATED + r" guest: \d+ open"),
    "tasks": re.compile(_DATED + r" stream: \d+ open"),
    "shorts": re.compile(r"Shorts review: \d+ open"),
    "blog": re.compile(r"Blog posts: \d+ to approve"),
}


# ── config ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Config:
    mode: str = "off"
    owner: str = ""
    zone: ZoneInfo | None = None
    list_name: str = DEFAULT_LIST
    off_reason: str | None = None


def config() -> Config:
    env = os.environ
    mode = (env.get(MODE_ENV) or "").strip().lower() or "off"
    list_name = (env.get(LIST_ENV) or "").strip() or DEFAULT_LIST
    if mode == "off":
        return Config(off_reason=f"Reminders are off. Set {MODE_ENV} to log or on.")
    if mode not in ("log", "on"):
        return Config(off_reason=f"{MODE_ENV} must be off, log or on. Reminders are off.")
    owner = (env.get(OWNER_ENV) or "").strip()
    if not owner:
        return Config(off_reason=f"Reminders are off. Set {OWNER_ENV} to the owner's login.")
    name = (env.get(TZ_ENV) or "").strip()
    try:
        zone = ZoneInfo(name) if name else None
    except (ValueError, KeyError, OSError):
        zone = None
    if zone is None:
        return Config(off_reason=f"Reminders are off. Set {TZ_ENV} to an IANA time zone.")
    return Config(mode=mode, owner=owner, zone=zone, list_name=list_name)


# ── state ───────────────────────────────────────────────────────────────────


class Clock(BaseModel):
    """What the server itself remembers about one item: when it first saw it, and whether it
    was hidden, so an item that comes back starts its clock again."""

    first: datetime
    hidden: bool = False
    since: datetime | None = None


class Task(BaseModel):
    key: str
    group: str
    task_id: str | None = None
    """Ours from before the create, so sending it again never makes a second task. Only a record
    of older code has none."""
    sent: dict[str, Any] | None = None
    """The create while it is not known to have landed. Every try sends exactly this, and the
    rest of this record describes the first one: its day, its items and its date."""
    day: date
    title: str
    deadline: date
    ids: list[str] = Field(default_factory=list)
    set_at: str | None = None
    """The reminder time this server last put on the task; another value means it was moved."""
    late: str | None = None
    """The first notification is still owed, because the task was made after its time: empty, or
    the new time that is being set."""
    again_on: date
    again_at: str | None = None
    again_done: bool = False
    again_ids: list[str] = Field(default_factory=list)
    """What waited when ``again_at`` was chosen."""
    told: list[str] = Field(default_factory=list)
    """Items a second notification went out for; empty when the owner set the date himself."""
    expired: bool = False
    """A Tracker item of this task aged out: the closing line says so."""
    adopted: bool = False
    """Found in the task app, and its area not read since: what is in it is not known yet."""
    clean: int = 0
    closing: str | None = None


class Held(BaseModel):
    group: str
    title: str
    reason: str


class Book(BaseModel):
    """One mode's records: what log mode pretends must never look real to on mode."""

    tasks: dict[str, Task] = Field(default_factory=dict)
    ignored: dict[str, list[str]] = Field(default_factory=dict)
    """By group: the ids open when the owner ticked its task. They never count until gone."""
    ended: dict[str, int] = Field(default_factory=dict)
    made: dict[str, list[str]] = Field(default_factory=dict)
    """Home date to the keys of the new tasks started that day (the daily limit)."""
    held: list[Held] = Field(default_factory=list)
    said: list[str] = Field(default_factory=list)
    read: list[str] = Field(default_factory=list)
    """Sources read with their file there. Until then a missing file means unread, not empty."""


class Entry(BaseModel):
    at: datetime
    mode: str
    what: str
    group: str
    title: str
    reason: str


class Unread(BaseModel):
    since: datetime
    passes: int = 0


class State(BaseModel):
    version: int = 1
    books: dict[str, Book] = Field(default_factory=dict)
    clocks: dict[str, Clock] = Field(default_factory=dict)
    unread: dict[str, Unread] = Field(default_factory=dict)
    log: list[Entry] = Field(default_factory=list)
    last_run: datetime | None = None
    last_ok: datetime | None = None
    """The last pass that did all it had to."""
    error: str | None = None
    seen: list[str] = Field(default_factory=list)
    """Sources that have listed an item: from then on their missing file means unread."""
    recover: bool = False
    """``on`` started without a state file and has not yet read the tasks already filed."""
    quiet_day: date | None = None
    """No new task on this day: the one ``on`` started without a state file."""


class StateError(Exception):
    """The state file cannot be read; reminders pause until it is fixed."""


class Store:
    """The state in a JSON file (memory only without a path)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._memory = State()
        self._written = False
        self.busy_said = False

    def exists(self) -> bool:
        return self._written if self.path is None else self.path.exists()

    @contextlib.contextmanager
    def locked(self) -> Iterator[bool]:
        """Whether this pass has the state to itself (a lock file beside it, never waited for)."""
        if self.path is None:
            yield True
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(f"{self.path}.lock", "a", encoding="utf-8") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            yield True

    def read(self) -> State:
        if self.path is None:
            return self._memory.model_copy(deep=True)
        try:
            return State.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return State()
        except (OSError, ValueError) as exc:
            raise StateError(
                f"The reminders file named by {FILE_ENV} cannot be read "
                f"({type(exc).__name__}). Fix or remove it; reminders are paused until then."
            ) from None

    def write(self, state: State) -> None:
        """:raises OSError: When the file cannot be written."""
        if self.path is None:
            self._memory = state.model_copy(deep=True)
            self._written = True
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".ae-reminders-", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(state.model_dump_json())
            os.replace(tmp, self.path)
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise


_store: Store | None = None


def store() -> Store:
    global _store
    if _store is None:
        raw = os.environ.get(FILE_ENV)
        if raw is not None:
            path = Path(raw.strip()) if raw.strip() else None
        else:
            path = DATA_DIR / FILE_NAME if DATA_DIR.is_dir() else None
        _store = Store(path)
    return _store


def reset_store(replacement: Store | None = None) -> None:
    global _store
    _store = replacement


# ── what is waiting ─────────────────────────────────────────────────────────


@dataclass
class Item:
    id: str
    group: str
    label: str
    deadline: date | None = None
    start: datetime | None = None
    """When its clock started; ``None`` means when this server first saw it."""
    delay: timedelta = timedelta(0)
    again_on: date | None = None
    hidden: bool = False
    by: datetime | None = None
    """A task is due here even when ``delay`` has not run out (a post about to go out)."""

    @property
    def due(self) -> datetime:
        """When it becomes a task; read only after :func:`_clocks` has filled ``start``."""
        assert self.start is not None
        at = self.start + self.delay
        return at if self.by is None else min(at, max(self.by, self.start))


@dataclass
class Waiting:
    items: list[Item] = field(default_factory=list)
    sure: set[str] = field(default_factory=set)
    """Sources that are on and were read."""
    unread: set[str] = field(default_factory=set)
    """Sources that are on and could not be read."""
    holding: set[str] = field(default_factory=set)
    """Groups with work in flight (queued, sending, publishing): their task stays open."""
    expired: set[str] = field(default_factory=set)
    """Tracker items that aged out without being sent."""
    stuck: set[str] = field(default_factory=set)
    """Ids still open but not ready for an answer: they keep the task they are in and their
    clock, and count for nothing else."""
    answered: set[str] = field(default_factory=set)
    """Ids whose answer is on its way: they keep only their clock, because it may fail."""
    missing: set[str] = field(default_factory=set)
    """Sources whose file is not there; a reader takes that as empty."""
    gone: set[str] = field(default_factory=set)
    """Sources that are on but skipped, because their file is not there."""


def source_of(item_id: str) -> str:
    return _ID_SOURCE.get(item_id.split(":", 1)[0], "")


def kind_of(group: str) -> str:
    return group.split(":", 1)[0]


def group_of(item_id: str) -> str:
    head, _, rest = item_id.partition(":")
    if head == "guest":
        return f"guest:{rest}"
    if head in ("task", "shorts"):
        return f"{'tasks' if head == 'task' else head}:{rest.rsplit(':', 1)[0]}"
    return BLOG_GROUP if head == "blog" else "social"


def _aired(group: str, deadline: date, today: date) -> bool:
    """A stream that is over: nothing new starts for it; its Needs you row stays."""
    return kind_of(group) in ("guest", "tasks") and deadline < today


def _day(value: date) -> str:
    return f"{value:%a %b} {value.day}"


def _channel(value: str) -> str:
    return value.upper() if value in social.CHANNELS else "YouTube"


class _Hidden:
    """Whether the owner snoozed, dismissed or gave away a Needs you row."""

    def __init__(self, dismissed: Any, log: Any, owner: str, now: datetime) -> None:
        self.dismissed, self.log, self.owner, self.now = dismissed, log, owner, now

    def __call__(self, row: dict[str, Any]) -> bool:
        held = self.log.assigned(attention_log.key_for(row["id"], self.owner))
        if held is not None and held.get("to") != self.owner:
            return True
        open_, _dismissed, _snoozed = attention._split_dismissed(
            self.dismissed, self.owner, [row], self.now
        )
        return not open_


async def gather(cfg: Config, now: datetime) -> Waiting | None:
    """Everything waiting; ``None`` when the dismissals or assignments cannot be read, so that
    nothing at all is done on a guess about what the owner hid."""
    dismissed = await attention_dismissals.store().snapshot()
    log = await attention_log.store().snapshot()
    if not dismissed.ok or not log.ok:
        return None
    hidden = _Hidden(dismissed, log, cfg.owner, now)
    off = admin_cards.off_sources()
    found = Waiting()
    readers = {
        "social": _social,
        "comments": _comments,
        "studio": _studio,
        "streams": _streams,
        "shorts": _shorts,
        "videos": _blog,
    }
    for source, reader in readers.items():
        if ("social" if source == "comments" else source) in off:
            continue
        part = Waiting()
        try:
            state = await reader(part, hidden, cfg, now)
        except Exception as exc:  # noqa: BLE001  one broken source must not stop the others
            _logger.warning("reminders: %s could not be read (%s)", source, type(exc).__name__)
            state = False
        if state is None:  # not set up here
            if source == "studio" and _studio_file_gone():
                found.gone.add(source)
            continue
        found.holding |= part.holding
        if _file_missing(source):
            found.missing.add(source)
        if state:
            found.sure.add(source)
            found.items += part.items
            found.expired |= part.expired
            found.stuck |= part.stuck
            found.answered |= part.answered
        else:
            found.unread.add(source)
    return found


def _file_missing(source: str) -> bool:
    """Whether the source keeps a file and it is not there (the others say so themselves)."""
    stores = {"social": social, "comments": social_comments, "shorts": shorts_review}
    if source not in stores:
        return False
    path = getattr(stores[source].store(), "_path", None)
    return path is not None and not path.exists()


def _studio_file_gone() -> bool:
    """Whether the Studio card is on and only its job's file is not there."""
    card_on = admin_cards.is_on(shorts_related.CARD_ID)
    return card_on and shorts_related.source_path() is not None and not shorts_related.enabled()


async def _social(part: Waiting, hidden: _Hidden, cfg: Config, now: datetime) -> bool:
    state = await asyncio.to_thread(social.store().read)
    reading = await attention.read_social(now)
    if reading.unknown:
        return False
    for row in attention.social_items(state, now, sure=True):
        if row["kind"] == "post-overdue":
            slot = state.slots[row["slot"]]
            due = slot.due.astimezone(cfg.zone).date()
            title = attention.clean_text(attention._post_title(state, slot))
            label = f"Late {slot.platform} post, due {_day(due)}: {title}"
            start = slot.due
        elif row["kind"] == "dbx-live":
            video = row["id"].rsplit(":", 1)[1]
            slot = state.slots[row["dbx_slot"]]
            media = social._anchor_item(state, slot)
            if media is None or media.video_id != video or media.public_at is None:
                continue
            start = media.public_at
            label = f"Not in the DBX Tracker: {attention.clean_text(media.title)}"
        else:
            continue
        part.items.append(
            Item(row["id"], "social", label, start=start, delay=SOCIAL_AFTER, hidden=hidden(row))
        )
    if any(social.dbx_state(e, now) in ("queued", "claimed") for e in state.dbx.values()):
        part.holding.add("social")
    oldest = now - timedelta(days=social.DBX_ATTENTION_DAYS)
    for slot in state.slots.values():
        media = social._anchor_item(state, slot)
        if media is None or media.public_at is None or media.public_at >= oldest:
            continue
        entry = state.dbx.get(media.video_id)
        if social.dbx_match(state, slot, media) and (
            entry is None or social.dbx_state(entry, now) != "done"
        ):
            part.expired.add(f"social:dbx:{media.video_id}")
    return True


async def _comments(part: Waiting, hidden: _Hidden, cfg: Config, now: datetime) -> bool:
    inbox = await asyncio.to_thread(social_comments.store().read)
    # Before the row: with every open comment sending there is no row, but work is in flight.
    if any(e.status == "open" and social_comments._has_send(e, now) for e in inbox.items.values()):
        part.holding.add("social")
    rows = attention.comments_items(inbox, now)
    if not rows:
        return True
    row_hidden = hidden(rows[0])
    for comment_id, entry in inbox.items.items():
        if entry.status != "open":
            continue
        if social_comments._has_send(entry, now):
            continue
        arrived = entry.first_seen or entry.published_at
        label = f"YouTube comment waiting since {_day(arrived.astimezone(cfg.zone).date())}"
        part.items.append(
            Item(
                f"comment:{comment_id}",
                "social",
                label,
                start=arrived,
                delay=SOCIAL_AFTER,
                hidden=row_hidden,
            )
        )
    return True


async def _studio(
    part: Waiting,
    hidden: _Hidden,
    cfg: Config,  # noqa: ARG001  every reader has the same signature
    now: datetime,
) -> bool | None:
    if not shorts_related.enabled():
        return None
    groups, sure = await asyncio.to_thread(shorts_related.ready_groups, now)
    if not sure:
        return False
    for group in groups:
        row_hidden = hidden(attention.studio_item(group, sure=True))
        title = attention.clean_text(group.our_title or "") or "one of our episodes"
        for short, status in group.shorts:
            if status == "ready":
                part.items.append(
                    Item(
                        f"studio:{short.id}",
                        "social",
                        f"Short ready to link: {title}",
                        delay=SOCIAL_AFTER,
                        hidden=row_hidden,
                    )
                )
    return True


async def _streams(part: Waiting, hidden: _Hidden, cfg: Config, now: datetime) -> bool | None:
    if not livestreams.enabled():
        return None
    rows, sure = await livestreams.upcoming(GUEST_DAYS, now)
    if not sure:
        return False
    for row in attention.stream_rows(rows):
        day: date = row["date"]
        row_hidden = hidden(attention.stream_item(row, sure=True))
        when = f"{_channel(row['channel'])} {_day(day)}"
        if row["empty"]:
            kind, ahead, again = "guest", GUEST_DAYS, GUEST_AGAIN_DAYS
            entries = [(f"guest:{row['key']}", f"No guest yet: {when}")]
        else:
            kind, ahead, again = "tasks", TASK_DAYS, TASK_AGAIN_DAYS
            entries = [
                (f"task:{row['key']}:{task}", f"{when}: {name}")
                for task, name in zip(
                    row["open"], livestreams.task_names(row["open"]), strict=True
                )
            ]
        begins = datetime.combine(day - timedelta(days=ahead), time(0), cfg.zone)
        for item_id, label in entries:
            part.items.append(
                Item(
                    item_id,
                    f"{kind}:{row['key']}",
                    label,
                    deadline=day,
                    start=begins.astimezone(UTC),
                    again_on=day - timedelta(days=again),
                    hidden=row_hidden,
                )
            )
    return True


async def _shorts(
    part: Waiting,
    hidden: _Hidden,
    cfg: Config,
    now: datetime,  # noqa: ARG001  every reader has the same signature
) -> bool | None:
    if not shorts_review.enabled():
        return None
    state = await asyncio.to_thread(shorts_review.store().read)
    for stream in state["streams"].values():
        if stream.get("done_at") is not None:
            continue
        info = shorts_review.summary(stream)
        video, shown = info["video"], info["state"]
        group = f"shorts:{video}"
        if shown not in attention._SHORTS_OPEN:
            part.holding.add(group)
            continue
        received = datetime.fromisoformat(str(stream["created_at"]).replace("Z", "+00:00"))
        day = received.astimezone(cfg.zone).date()
        row_hidden = hidden(attention.shorts_item(stream))
        label = f"{_channel(info['channel'])} Shorts review, received {_day(day)}"
        need = attention._shorts_needing(stream) or [shown]
        for cid in need:
            part.items.append(
                Item(
                    f"shorts:{video}:{cid}",
                    group,
                    label,
                    start=received,
                    delay=SHORTS_AFTER,
                    hidden=row_hidden,
                )
            )
    return True


async def _blog(part: Waiting, hidden: _Hidden, cfg: Config, now: datetime) -> bool | None:
    """Posts that wait for an answer. The box sends no drafted time, so the clock is the
    server's own. A missing or old list is not sure, which reads as unread."""
    if not videos.enabled():
        return None
    unfinished, sure = await asyncio.to_thread(videos.unfinished_posts, now)
    if not sure:
        return False
    posts = [row for row in unfinished if row["waiting"]]
    for row in unfinished:
        if not row["waiting"]:
            sent = row["answer"] is not None and row["answer"]["state"] != "failed"
            (part.answered if sent else part.stuck).add(f"blog:{row['slug']}")
    row_hidden = bool(posts) and hidden(attention.blog_item(posts, now, sure=True))
    for row in posts:
        goes_out = _parse(row["publish_at"])
        day = goes_out.astimezone(cfg.zone).date() if goes_out else None
        when = f", goes out {_day(day)}" if day else ""
        part.items.append(
            Item(
                f"blog:{row['slug']}",
                BLOG_GROUP,
                f"Blog post{when}: {attention.clean_text(row['title'])}",
                deadline=day,
                delay=BLOG_AFTER,
                by=goes_out - BLOG_AHEAD if goes_out else None,
                again_on=day - timedelta(days=BLOG_AGAIN_DAYS) if day else None,
                hidden=row_hidden,
            )
        )
    return True


# ── task text ───────────────────────────────────────────────────────────────


def item_link(group: str) -> str:
    """The Admin Center with ``open`` naming the group's Needs you row (``social`` has many)."""
    base = master_alerts._public_url()
    if not base:
        return ""
    kind, _, rest = group.partition(":")
    row = {"guest": f"streams:{rest}", "tasks": f"streams:{rest}", "blog": "videos:blog"}
    return f"{base}{watch.ADMIN_PATH}?open={quote(row.get(kind, group), safe='')}"


def title_of(group: str, items: list[Item], deadline: date) -> str:
    kind = kind_of(group)
    if kind == "social":
        return f"Social: {len(items)} waiting"
    if kind == "blog":
        return f"Blog posts: {len(items)} to approve"
    channel = group.split(":", 1)[1][:2]
    if kind == "guest":
        return f"{_channel(channel)} {_day(deadline)} guest: {len(items)} open"
    if kind == "tasks":
        return f"{_channel(channel)} {_day(deadline)} stream: {len(items)} open"
    return f"Shorts review: {len(items)} open"


def note_of(group: str, items: list[Item], key: str) -> str:
    lines = [f"- {item.label}" for item in items[:NOTE_LINES]]
    if len(items) > NOTE_LINES:
        lines.append(f"- and {len(items) - NOTE_LINES} more")
    lines += ["", f"Reminder key: {key}"]
    if link := item_link(group):
        lines.append(f"Open: {link}")
    return "\n".join(lines)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _same_time(left: object, right: object) -> bool:
    return _parse(left) == _parse(right)


def in_hours(now: datetime, zone: ZoneInfo) -> bool:
    """Whether a notification sent :data:`LEAD` from now is inside the notification hours."""
    local, later = now.astimezone(zone), (now + LEAD).astimezone(zone)
    return local.time() >= OPENS and later.date() == local.date() and later.time() <= CLOSES


# ── one pass ────────────────────────────────────────────────────────────────


@dataclass
class _Pass:
    cfg: Config
    now: datetime
    store: Store
    state: State
    book: Book
    waiting: Waiting
    api: taskstore.TaskStoreClient | None
    clock: Callable[[], datetime]
    blind: bool = False
    """The task app gave half an answer: nothing more is written to it in this pass."""

    def window(self) -> datetime | None:
        """The time now, if a notification may still be written: the pass may have run long."""
        assert self.cfg.zone is not None
        moment = self.clock()
        same_day = moment.astimezone(self.cfg.zone).date() == self.today
        return moment if same_day and in_hours(moment, self.cfg.zone) else None

    @property
    def today(self) -> date:
        assert self.cfg.zone is not None
        return self.now.astimezone(self.cfg.zone).date()

    async def save(self) -> None:
        await asyncio.to_thread(self.store.write, self.state)

    def note(self, what: str, group: str, title: str, reason: str) -> None:
        self.state.log.append(
            Entry(
                at=self.now,
                mode=self.cfg.mode,
                what=what,
                group=group,
                title=title,
                reason=reason,
            )
        )
        del self.state.log[:-LOG_KEPT]
        _logger.info("reminders (%s): %s %s: %s (%s)", self.cfg.mode, what, group, title, reason)

    def items(self, group: str) -> list[Item]:
        return [i for i in self.waiting.items if i.group == group]

    def visible(self, group: str) -> list[Item]:
        ignored = set(self.book.ignored.get(group, ()))
        return [i for i in self.items(group) if not i.hidden and i.id not in ignored]

    def clean(self, group: str) -> bool:
        """Every source of the area that is on was read, and nothing of the group in flight."""
        return (
            self.waiting.unread.isdisjoint(AREA_SOURCES[kind_of(group)])
            and group not in self.waiting.holding
        )

    async def end(self, group: str) -> None:
        self.book.tasks.pop(group, None)
        self.book.ended[group] = self.book.ended.get(group, 0) + 1
        await self.save()


def _clocks(run: _Pass) -> None:
    """Keep each item's clock, and forget what a source that was read no longer lists."""
    clocks = run.state.clocks
    seen = set()
    for item in run.waiting.items:
        seen.add(item.id)
        clock = clocks.setdefault(item.id, Clock(first=run.now))
        if item.hidden:
            clock.hidden = True
        elif clock.hidden:
            clock.hidden, clock.since = False, run.now
        item.start = item.start or clock.first
        if clock.since is not None:
            item.start = max(item.start, clock.since)

    def in_flight(item_id: str) -> bool:
        group = group_of(item_id)
        if group not in run.waiting.holding:
            return False
        # Social is one group: only a comment or a Tracker send can be what is in flight there.
        return group != "social" or item_id.startswith(("comment:", "social:dbx:"))

    def gone(item_id: str) -> bool:
        return (
            source_of(item_id) in run.waiting.sure
            and item_id not in seen
            and item_id not in run.waiting.stuck
            and not in_flight(item_id)
        )

    for item_id in [i for i in clocks if gone(i) and i not in run.waiting.answered]:
        del clocks[item_id]
    for book in run.state.books.values():
        for group, ids in list(book.ignored.items()):
            book.ignored[group] = [i for i in ids if not gone(i)]
            if not book.ignored[group]:
                del book.ignored[group]


def _whole(found: object) -> bool:
    """A task entry with every field this loop reads."""
    return (
        isinstance(found, dict)
        and isinstance(found.get("id"), str)
        and bool(found["id"])
        and isinstance(found.get("status"), str)
        and isinstance(found.get("title"), str)
        and "notes" in found
        and isinstance(found["notes"], str | None)
        and isinstance(found.get("updated_at"), str)
    )


async def _read_task(run: _Pass, task: Task) -> dict[str, Any] | None:
    """The task; ``{"status": "gone"}`` when the app has none; ``None`` when unreadable."""
    assert run.api is not None
    read = await run.api.get_task(str(task.task_id))
    if read.status == 404:
        return {"status": "gone"}
    if read.status == 200 and read.ok and _whole(read.data):
        return read.data
    run.blind |= read.ok
    run.state.error = f"Could not read a filed task (HTTP {read.status}); trying again."
    return None


async def _write(run: _Pass, task: Task, seen: dict[str, Any], body: dict[str, Any]) -> str:
    """Change a filed task, only if it is still as *seen*: the app refuses (409) any other."""
    assert run.api is not None
    guarded = {**body, "expect_updated_at": seen["updated_at"]}
    _result, landed = await run.api._write_once(str(task.task_id), guarded)
    return landed


async def _ticked(run: _Pass, task: Task, done_at: datetime | None) -> None:
    """A tick covers what was in the task and what this server knew to be open then, not what
    began or was first seen later."""
    group = task.group
    ids = set(run.book.ignored.get(group, ())) | set(task.ids)
    if done_at is not None:
        clocks = run.state.clocks
        known = [i for i in run.items(group) if i.id in clocks and clocks[i.id].first <= done_at]
        ids |= {i.id for i in known if i.start is None or i.start <= done_at}
    run.book.ignored[group] = sorted(ids)
    run.note("ticked", group, task.title, "ticked by hand; what was open then no longer counts")
    await run.end(group)


def _take_in(run: _Pass, task: Task) -> None:
    """The first time an adopted task's area is read: whatever is open may be in it."""
    if not run.clean(task.group):
        return
    items = run.items(task.group)
    unready = run.waiting.stuck | run.waiting.answered
    task.ids = sorted({i.id for i in items} | {i for i in unready if group_of(i) == task.group})
    task.deadline = min((i.deadline for i in items if i.deadline), default=task.deadline)
    task.adopted = False


async def _follow(run: _Pass, task: Task) -> None:
    """One filed task: notice a tick, close it, retitle it or send the second notification."""
    group = task.group
    held: dict[str, Any] = {"status": "open"}
    if run.waiting.expired & set(task.ids):
        task.expired = True
    if task.task_id != SIMULATED:
        read = await _read_task(run, task)
        if read is None:
            task.clean = 0
            return
        held = read
        if held["status"] in FINISHED:
            if task.closing:
                run.note("close", group, task.title, task.closing)
                await run.end(group)
            else:
                done_at = _parse(held.get("completed_at")) or _parse(held.get("updated_at"))
                await _ticked(run, task, done_at or run.now)
            return
    if run.blind:
        task.clean = 0
        return
    if task.adopted:
        _take_in(run, task)
    visible = run.visible(group)
    stuck = run.waiting.stuck & set(task.ids)
    if run.clean(group) and not visible and not stuck:
        task.clean += 1
        if task.clean >= CLEAN_PASSES:
            await _close(run, task)
        return
    task.clean, task.closing = 0, None
    if not visible:
        return
    if task.late is not None:
        await _late(run, task, held)
        return
    ignored = set(run.book.ignored.get(group, ()))
    # An answer on its way may still fail: the item leaves the task when it is final.
    known = stuck | run.waiting.answered & set(task.ids)
    known |= {i.id for i in run.items(group) if i.id not in ignored}
    if run.clean(group):
        task.ids = sorted(known)
        if kind_of(group) == "blog":  # posts with other publish days join and leave this task
            _blog_again(run, task, visible)
        title = title_of(group, visible, task.deadline)
        if title != task.title and task.task_id != SIMULATED:
            if held["title"] == title:
                task.title = title
            elif held["title"] == task.title:  # a title edited by hand is left alone
                if await _write(run, task, held, {"title": title}) == "saved":
                    task.title = title
        elif title != task.title:
            task.title = title
    else:
        task.ids = sorted(set(task.ids) | known)
    await _again(run, task, held)


async def _late(run: _Pass, task: Task, held: dict[str, Any]) -> None:
    """The first notification of a task that was made after the time it was sent with."""
    ours = bool(task.late) and _same_time(held.get("reminder_at"), task.late)
    if not ours and _moved(task, held):
        task.late = None  # he set a date first
        return
    if not ours:
        moment = run.window()
        if moment is None:
            return
        task.late = _iso(moment + LEAD)
        await run.save()
        body = {"due_at": task.late, "reminder_at": task.late, "due_is_all_day": 0}
        if await _write(run, task, held, body) != "saved":
            return
    task.set_at, task.late = task.late, None
    task.day = run.today
    task.again_on = _again_on(run.visible(task.group), run.today)
    run.note("late", task.group, task.title, "made late; its first notification was set again")
    await run.save()


def _blog_again(run: _Pass, task: Task, visible: list[Item]) -> None:
    """The day of the next notification. A post that joined after the second one went out earns
    one more, on the day it would have had alone and never on the day of the last one."""
    if not task.told:
        task.again_on = _again_on(visible, task.day)
        return
    late = [i for i in visible if i.id not in task.told]
    last = _parse(task.set_at)
    if not late or last is None:
        task.again_on = date.max
        return
    zone = run.cfg.zone
    alone = min(_again_on([i], i.due.astimezone(zone).date()) for i in late)
    task.again_on = max(alone, last.astimezone(zone).date() + timedelta(days=1))
    if task.again_done:
        task.again_done, task.again_at = False, None


async def _close(run: _Pass, task: Task) -> None:
    hidden = [i for i in run.items(task.group) if i.hidden]
    if hidden:
        status, reason = "dropped", "snoozed"
    elif task.expired:
        status, reason = "dropped", "expired, not sent"
    else:
        status, reason = "done", "nothing left open"
    if task.task_id != SIMULATED:
        fresh = await _read_task(run, task)
        if fresh is None or fresh["status"] in FINISHED:
            return  # the next pass reads what he did
        task.closing = reason
        await run.save()
        line = f"Closed {run.today.isoformat()}: reminders: {reason}"
        notes = f"{fresh['notes'] or ''}\n\n{line}".strip()
        landed = await _write(run, task, fresh, {"status": status, "notes": notes})
        if landed != "saved":
            run.state.error = "Could not close a task; trying again."
            if landed == "rejected":
                task.closing = None
            return
    run.note("close", task.group, task.title, reason)
    await run.end(task.group)


def _moved(task: Task, held: dict[str, Any]) -> bool:
    return not (
        _same_time(held.get("reminder_at"), task.set_at)
        and _same_time(held.get("due_at"), task.set_at)
    )


def _their_time_ahead(run: _Pass, held: dict[str, Any]) -> bool:
    """Whether either date on a task moved by hand is still to come."""
    at, due = _parse(held.get("reminder_at")), _parse(held.get("due_at"))
    if at is not None and at > run.now:
        return True
    if due is None:
        return False
    return due.date() >= run.today if held.get("due_is_all_day") else due > run.now


async def _hand_dated(run: _Pass, task: Task, held: dict[str, Any]) -> bool:
    """A date set or cleared by hand is his. Wait for it, then stop; never write over it."""
    if not _moved(task, held):
        return False
    if not _their_time_ahead(run, held):
        task.again_done, task.told = True, []
        run.note("keep", task.group, task.title, "its date was changed by hand; left alone")
        await run.save()
    return True


async def _notified(run: _Pass, task: Task) -> None:
    task.again_done, task.set_at = True, task.again_at
    task.told = sorted({*task.told, *task.again_ids})
    run.note("notify", task.group, task.title, "second notification set")
    await run.save()


async def _again(run: _Pass, task: Task, held: dict[str, Any]) -> None:
    """The second notification: the same task moves to today. Never a second task."""
    assert run.cfg.zone is not None
    if task.again_done or run.today < task.again_on or run.today <= task.day:
        return
    if _aired(task.group, task.deadline, run.today):
        return
    simulated = task.task_id == SIMULATED
    if not simulated and task.again_at and _same_time(held.get("reminder_at"), task.again_at):
        await _notified(run, task)
        return
    if not in_hours(run.now, run.cfg.zone):
        return
    if not simulated and await _hand_dated(run, task, held):
        return
    chosen = _parse(task.again_at)
    if chosen is None or chosen <= run.now:
        task.again_at = _iso(run.now + LEAD)
        task.again_ids = [i.id for i in run.visible(task.group)]
        await run.save()
    if not simulated:
        fresh = await _read_task(run, task)
        if fresh is None or fresh["status"] in FINISHED:
            return
        if await _hand_dated(run, task, fresh):
            return
        moment, at = run.window(), _parse(task.again_at)
        if moment is None or at is None or at <= moment:
            return
        body = {"due_at": task.again_at, "reminder_at": task.again_at, "due_is_all_day": 0}
        if await _write(run, task, fresh, body) != "saved":
            return
    await _notified(run, task)


async def _ours(run: _Pass) -> list[tuple[str, dict[str, Any]]] | None:
    """(group, task) for every unfinished task with our key line; ``None`` when a list was not
    read whole. Only a complete answer (200; a 304 on a kept 200 reads as one) may decide that
    a task does not exist."""
    assert run.api is not None
    found = []
    for status in UNFINISHED:
        listed = await run.api.list_tasks(status)
        rows = listed.data.get("tasks") if isinstance(listed.data, dict) else None
        if (
            not (listed.ok and listed.status == 200)
            or not isinstance(rows, list)
            or not all(_whole(t) and "origin_surface" in t for t in rows)
        ):
            run.blind = True
            run.state.error = "Could not read the task app, so no task was filed; trying again."
            return None
        for row in rows:
            key = _KEY.search(row["notes"] or "")
            if key and row["origin_surface"] == taskstore.ORIGIN_SURFACE:
                found.append((key[1], row))
    return found


def _adopt(run: _Pass, group: str, found: dict[str, Any], how: str) -> None:
    """Take *found* as the group's task, as notified twice: which date was ours is unknown. A
    title of our own form has an old count, so the next pass updates it; any other is his."""
    title = found["title"]
    if not _TITLES[kind_of(group)].fullmatch(title):
        title = title_of(group, run.visible(group), run.today)
    task = run.book.tasks[group] = Task(
        key=group,
        group=group,
        task_id=found["id"],
        day=run.today,
        title=title,
        deadline=run.today,
        set_at=found.get("reminder_at"),
        again_on=run.today,
        again_done=True,
        adopted=True,
    )
    _take_in(run, task)
    run.note("adopt", group, title, how)


async def _recover(run: _Pass) -> None:
    """``on`` without a state file: take back every unfinished task of ours."""
    found = await _ours(run)
    if found is None:
        return
    for group, row in found:
        if group not in run.book.tasks:
            _adopt(run, group, row, "found after starting without a state file")
    run.state.recover = False
    await run.save()


async def _place(run: _Pass) -> tuple[str | None, list[str]]:
    """The list's id and the tags for a new task; a missing one never stops the task."""
    assert run.api is not None
    listed = await run.api.list_buckets()
    rows = (listed.data or {}).get("buckets") if listed.ok else None
    hits = [
        row
        for row in rows or []
        if isinstance(row, dict)
        and not row.get("hidden")
        and str(row.get("name") or "").strip().lower() == run.cfg.list_name.lower()
    ]
    tags = await run.api.list_tags()
    names = (tags.data or {}).get("tags") if tags.ok else None
    known = {row.get("name") if isinstance(row, dict) else row for row in names or []}
    return (hits[0].get("id") if len(hits) == 1 else None), (["ae"] if "ae" in known else [])


async def _file(run: _Pass, group: str, items: list[Item], made: list[str]) -> None:
    """A new task for *group*, unless an unfinished one is there (opened again by hand)."""
    found = await _ours(run)
    if found is None:
        return
    for theirs, row in found:
        if theirs == group:
            _adopt(run, group, row, "already in the task app")
            await run.save()
            return
    bucket, tags = await _place(run)
    moment = run.window()
    if moment is None:
        return
    task = _new_task(run, group, items)
    task.task_id, task.set_at = taskstore.new_task_id(moment), _iso(moment + LEAD)
    task.sent = {
        "title": task.title,
        "notes": note_of(group, items, task.key),
        "kind": "task",
        "status": "open",
        "tags": tags,
        "origin_surface": taskstore.ORIGIN_SURFACE,
        "bucket_id": bucket,
        "due_at": task.set_at,
        "due_is_all_day": 0,
        "reminder_at": task.set_at,
        "floating": 1,
    }
    run.book.tasks[group] = task
    if task.key not in made:
        made.append(task.key)
    await run.save()
    await _send(run, task, first=True)


async def _send(run: _Pass, task: Task, *, first: bool = False) -> bool:
    """Send a saved create, again and again with the same id, until the app says what became of
    it. Returns whether the task is there."""
    assert run.api is not None
    if run.blind:
        return False
    wanted = first or (
        any(i.id in task.ids for i in run.visible(task.group))
        and not _aired(task.group, task.deadline, run.today)
    )
    made = run.book.made.setdefault(run.today.isoformat(), [])
    new_day = task.key not in made
    if not wanted or run.window() is None or (new_day and len(made) >= DAILY_LIMIT):
        # No new notification for this now, but an earlier try may have landed.
        found = await _read_task(run, task)
        if found is not None and found["status"] != "gone":
            return await _filed(run, task)
        # A day later nothing of that try is still on its way.
        if found is not None and not wanted and run.clean(task.group) and run.today > task.day:
            await _forget(run, task)
        return False
    if new_day:  # he would see it as a new task of today
        made.append(task.key)
        await run.save()
    created = await run.api.create_task(task.sent or {}, task_id=task.task_id)
    if created.status in (200, 409) and new_day:  # it was there before today's first try
        made.remove(task.key)
    if created.ok and _whole(created.data):
        task.task_id = created.data["id"]
        sent_for = _parse(task.set_at)
        if created.status == 201 and sent_for is not None and sent_for <= run.clock():
            task.late = ""
        return await _filed(run, task)
    if created.status == 409:  # it landed, and he deleted it
        await _ticked(run, task, None)
        return False
    # A refusal wrote nothing. After an earlier try it says so only when it is about the create
    # itself (400); a sign-in that fails says nothing about that try.
    if created.status == 400 or (first and created.kind in ("client", "auth")):
        await _forget(run, task)
    # The category and status only: the app's own words may hold anything.
    run.state.error = (
        f"Could not file a task ({created.kind or 'no task'}, HTTP {created.status}); "
        "trying again."
    )
    return False


async def _filed(run: _Pass, task: Task) -> bool:
    task.sent = None
    run.note("make", task.group, task.title, "filed")
    await run.save()
    return True


async def _forget(run: _Pass, task: Task) -> None:
    """A create that never landed: its place of the day is free again."""
    for keys in run.book.made.values():
        if task.key in keys:
            keys.remove(task.key)
    del run.book.tasks[task.group]
    await run.save()


def _again_on(items: list[Item], made: date) -> date:
    """The day of the second notification: the earliest any item asks for, after *made*."""
    usual = made + timedelta(days=STEP3_AFTER_DAYS)
    return max(min(i.again_on or usual for i in items), made + timedelta(days=1))


def _new_task(run: _Pass, group: str, items: list[Item]) -> Task:
    first = min(items, key=lambda i: (i.due, i.id))
    seed = f"{run.book.ended.get(group, 0)}|{first.id}|{_iso(first.start)}"  # type: ignore[arg-type]
    deadline = first.deadline or first.due.astimezone(run.cfg.zone).date()
    return Task(
        key=f"{group} {hashlib.sha256(seed.encode()).hexdigest()[:12]}",
        group=group,
        day=run.today,
        title=title_of(group, items, deadline),
        deadline=deadline,
        ids=sorted(i.id for i in items),
        again_on=_again_on(items, run.today),
    )


async def _start(run: _Pass) -> None:
    """New tasks: nearest deadline first, inside the hours, at most two a day."""
    assert run.cfg.zone is not None
    ready: list[tuple[tuple[int, date, str], str, list[Item]]] = []
    for group in sorted({i.group for i in run.waiting.items}):
        if group in run.book.tasks:
            continue
        items = run.visible(group)
        if not any(i.due <= run.now for i in items):
            continue
        deadline = min(i.deadline or i.due.astimezone(run.cfg.zone).date() for i in items)
        if not _aired(group, deadline, run.today):
            ready.append(((RANK[kind_of(group)], deadline, group), group, items))

    today = run.today.isoformat()
    run.book.made = {d: k for d, k in run.book.made.items() if d == today}
    run.book.said = [s for s in run.book.said if s.startswith(today)]
    run.book.held = []
    for _rank, group, items in sorted(ready):
        task = _new_task(run, group, items)
        made = run.book.made.setdefault(today, [])
        reason = None
        if run.cfg.mode == "on" and (run.state.recover or run.state.quiet_day == run.today):
            reason = "started without a state file; new tasks from tomorrow"
        elif not in_hours(run.now, run.cfg.zone):
            reason = "outside the notification hours; made at 09:00"
        elif task.key not in made and len(made) >= DAILY_LIMIT:
            reason = f"already {DAILY_LIMIT} new tasks today"
        if reason is not None:
            run.book.held.append(Held(group=group, title=task.title, reason=reason))
            said = f"{today}|{group}|{reason}"
            if said not in run.book.said:
                run.book.said.append(said)
                run.note("hold", group, task.title, reason)
            continue
        if run.cfg.mode == "log":
            run.book.tasks[group] = task
            made.append(task.key)
            task.task_id, task.set_at = SIMULATED, _iso(run.now + LEAD)
            run.note("make", group, task.title, "would file")
        elif not run.blind:
            await _file(run, group, items, made)


async def run_once(
    cfg: Config,
    now: datetime,
    *,
    waiting: Waiting | None = None,
    client: taskstore.TaskStoreClient | None = None,
    held_store: Store | None = None,
    clock: Callable[[], datetime] | None = None,
) -> None:
    """One pass, skipped while another holds the state.

    :raises StateError: An unreadable state file. :raises OSError: A state file that cannot be
        written, before anything it should have recorded is done.
    """
    if cfg.mode == "off" or cfg.zone is None:
        return
    keeper = held_store or store()
    with keeper.locked() as ours:
        if not ours:
            if not keeper.busy_said:
                _logger.warning("reminders: another server is running a pass; skipping")
                keeper.busy_said = True
            return
        keeper.busy_said = False
        await _locked_pass(cfg, now, keeper, waiting, client, clock or (lambda: now))


async def _locked_pass(
    cfg: Config,
    now: datetime,
    keeper: Store,
    waiting: Waiting | None,
    client: taskstore.TaskStoreClient | None,
    clock: Callable[[], datetime],
) -> None:
    assert cfg.zone is not None
    existed = await asyncio.to_thread(keeper.exists)
    state = await asyncio.to_thread(keeper.read)
    waiting = waiting if waiting is not None else await gather(cfg, now)
    book = state.books.setdefault(cfg.mode, Book())
    if waiting is not None:
        # A file that was there and is gone says nothing about what is waiting, and neither
        # does one that this book never saw (a lost state file).
        lost = {s for s in waiting.missing if s in state.seen or s not in book.read}
        lost |= waiting.gone & set(state.seen)
        waiting.sure -= lost
        waiting.unread |= lost
        waiting.items = [i for i in waiting.items if source_of(i.id) not in lost]
        book.read = sorted(set(book.read) | (waiting.sure - waiting.missing))
        state.seen = sorted(set(state.seen) | {source_of(i.id) for i in waiting.items})
    unread = {"dismissals"} if waiting is None else waiting.unread
    state.unread = {
        source: Unread(
            since=state.unread[source].since if source in state.unread else now,
            passes=(state.unread[source].passes if source in state.unread else 0) + 1,
        )
        for source in unread
    }
    state.last_run, state.error = now, None
    if cfg.mode == "on" and not existed:
        state.recover, state.quiet_day = True, now.astimezone(cfg.zone).date()
        _logger.warning(
            "reminders: started without a state file; adopting open tasks, none new today"
        )
    if waiting is None:
        for task in book.tasks.values():  # clean passes must be in a row
            task.clean = 0
        await asyncio.to_thread(keeper.write, state)
        return
    own = client is None and cfg.mode == "on"
    api = None
    if cfg.mode == "on":
        api = client or taskstore.TaskStoreClient(taskstore.Settings.from_env())
    run = _Pass(cfg, now, keeper, state, book, waiting, api, clock)
    try:
        _clocks(run)
        if cfg.mode == "on" and state.recover:
            await _recover(run)
        for group, task in list(run.book.tasks.items()):
            if task.task_id is None:  # older code saved it, and never sent it with an id
                del run.book.tasks[group]
            elif task.sent is None or await _send(run, task):
                await _follow(run, task)
        await _start(run)
        if state.error is None:
            state.last_ok = now
        await run.save()
    finally:
        if own and api is not None:
            await api.aclose()


# ── what the page reads ─────────────────────────────────────────────────────


def view(cfg: Config | None = None, held_store: Store | None = None) -> dict[str, Any]:
    """``GET /reminders``: the mode, the tasks, what is held, what pauses, and the log."""
    cfg = cfg or config()
    answer: dict[str, Any] = {
        "mode": cfg.mode,
        "offReason": cfg.off_reason,
        "tasks": [],
        "held": [],
        "pausedSince": None,
        "unread": [],
        "lastRun": None,
        "lastOk": None,
        "error": None,
        "log": [],
    }
    try:
        state = (held_store or store()).read()
    except StateError as exc:
        answer["error"] = str(exc)
        return answer
    book = state.books.get(cfg.mode, Book())
    answer["tasks"] = [
        {
            "group": t.group,
            "title": t.title,
            "made": t.day.isoformat(),
            "again": t.again_done or bool(t.told),
        }
        for t in book.tasks.values()
        if t.sent is None
    ][:50]
    answer["held"] = [h.model_dump() for h in book.held][:50]
    paused = {s: u for s, u in state.unread.items() if u.passes >= CLEAN_PASSES}
    answer["unread"] = sorted(paused)
    answer["pausedSince"] = _iso(min(u.since for u in paused.values())) if paused else None
    answer["lastRun"] = _iso(state.last_run) if state.last_run else None
    answer["lastOk"] = _iso(state.last_ok) if state.last_ok else None
    answer["error"] = state.error
    answer["log"] = [e.model_dump(mode="json") for e in state.log[-LOG_SHOWN:]][::-1]
    return answer


def job_rows(now: datetime | None = None) -> list[dict[str, Any]]:
    """Reminders as a row of the Videos place's job list (``video_checks.Job``'s shape); none
    while they are off. The page shows ``effect`` only for late and failed, so paused is late."""
    cfg = config()
    if cfg.mode == "off" or cfg.zone is None:
        return []
    seen = view(cfg)
    last, paused = _parse(seen["lastRun"]), _parse(seen["pausedSince"])
    state, effect = "ok" if last else "unknown", ""
    if seen["error"]:
        state, effect = "failed", seen["error"]
    elif last and (now or datetime.now(UTC)) - last > STALE_AFTER:
        state, effect = "failed", "No waiting item becomes a task while this stands still"
    elif paused:
        since = paused.astimezone(cfg.zone)
        names = ", ".join(_SOURCE_WORDS.get(s, s) for s in seen["unread"])
        state, effect = "late", f"Paused since {_day(since)}, {since:%H:%M}. Not read: {names}"
    return [
        {
            "id": "reminders",
            "label": "Reminders",
            "effect": effect[:160],
            "state": state,
            "last_ok": seen["lastOk"],
            "url": None,
        }
    ]


# ── the loop ────────────────────────────────────────────────────────────────


async def _loop() -> None:
    await asyncio.sleep(STARTUP_DELAY_S)
    while True:
        try:
            await run_once(config(), datetime.now(UTC), clock=lambda: datetime.now(UTC))
        except asyncio.CancelledError:
            raise
        except StateError as exc:
            _logger.warning("reminders: %s", exc)
        except Exception as exc:  # noqa: BLE001  the loop must outlive any one bad pass
            _logger.warning("reminders: pass failed (%s)", type(exc).__name__)
        await asyncio.sleep(POLL_S)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    task: asyncio.Task[None] | None = None
    cfg = config()
    if os.environ.get(LOOP_ENV, "").strip() != "0" and (os.environ.get(MODE_ENV) or "").strip():
        if cfg.mode == "off":
            _logger.warning("reminders: %s", cfg.off_reason)
        else:
            task = asyncio.get_running_loop().create_task(_loop())
    try:
        yield
    finally:
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


#: No routes; included for its lifespan (the route is ``GET /reminders`` in router.py).
lifespan_router = APIRouter(lifespan=lifespan)
