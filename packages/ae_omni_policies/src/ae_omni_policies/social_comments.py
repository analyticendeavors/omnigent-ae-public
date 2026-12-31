"""YouTube comments inbox for the Admin Center's Social card (2026-12-09).

Why: viewer comments on both channels went unanswered for months (36 on 2026-12-09, 11 of them
questions) because YouTube Studio never pings. The box worker (ae-claude-skills
``skills/yt-comments``) reads both channels every 15 minutes, drafts one reply per comment (three
short options for a comment that reads AI-written) and syncs them here; Reid edits and clicks
Send in the Social full view's Comments tab, and the worker posts the reply. Nothing posts
without that click, and each comment gets one reply, ever.

The store is its own file, ``ae-yt-comments.json`` beside ``ae-social.json`` (memory only when
the social state is), not a field of :class:`social.State`: the social state re-plans on every
change and is already large, and the inbox churns every 15 minutes on its own lock.

Everything here is a pure function of ``(state, now)``; the routes and the relay
(``social_relay.py yt-sync``, ``yt-take``, ``yt-wait``, ``yt-finish``, ``yt-sent``) are thin
shells.

Round 2 (2026-12-15): ready replies in one box (``replies``), Quick thanks (``quick``,
send-many, cancel-many), a 5 second undo window on every send (``not_before``, ``hold_until``),
a page cursor in place of clipping long comments, and ``wait``, a long poll the worker holds
open so a send or a new suggestion is picked up at once instead of at the next 15 minute run.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import re
import secrets
import tempfile
import threading
from collections.abc import Awaitable, Callable, Collection
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol, TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ae_omni_policies import social, social_wait

DATA_FILE_NAME = "ae-yt-comments.json"

Channel = Literal["ae", "hc"]
Kind = Literal["question", "remark", "thanks", "generic", "noise"]
KINDS: tuple[Kind, ...] = ("question", "remark", "thanks", "generic", "noise")
Status = Literal["open", "done", "skipped"]
View = Literal["open", "queued", "sending", "error"]

COMMENT_ID = r"^[A-Za-z0-9_.-]{1,120}$"
"""A YouTube comment or thread id (a reply's id carries a ``.``)."""
VIDEO = r"^[A-Za-z0-9_-]{11}$"
RUN = r"^\S{1,64}$"

MAX_TEXT = 10_000
MAX_DRAFT = 2_000
MAX_NEEDS = 200
MAX_LABEL = 300
MAX_ERROR = 300
MAX_SYNC_ITEMS = 100
MAX_ANSWERED = 1_000
MAX_POSTED = 100
"""One ``yt-sync`` chunk carries at most this many items, answered ids and posted replies (the
worker splits a channel's read into chunks under 200 KB; review round 1, 2026-12-09)."""
MAX_AVOID = 6
SENT_KEPT = 30
"""``yt-sent`` returns the last this many generic lines Reid sent (the worker's rotation input)."""
LEASE = timedelta(minutes=10)
"""A taken job with no finish after this: a redraft is handed out again; a send is not (the
worker may have posted), it reads as an error that tells Reid to look in Studio."""
DONE_KEPT = timedelta(days=200)
"""Done and skipped items are kept this long so a re-sync of an old comment stays ignored (the
first run backfills 183 days)."""
SEND_HOLD = timedelta(seconds=5)
"""The undo window: a queued send is not handed to the worker before ``not_before``."""
LIVE_FOR = social_wait.LIVE_FOR
"""The worker counts as live when it asked for work (take or wait) within this long."""
WAIT_SECONDS = 25.0
"""How long ``wait`` holds a request open before it answers ``ready: false``."""
WAIT_SLICE = 1.0
"""The longest ``wait`` sleeps between checks of the client and the server (no file read)."""
WAIT_RECHECK = 5.0
"""``wait`` re-reads the inbox at least this often, a safety net for a change made by another
process (the wake-up itself is in-process; see :mod:`.social_wait`)."""
MAX_BATCH = 100
REPLIES_MAX = 3
QUICK_KINDS: tuple[Kind, ...] = ("thanks", "generic", "remark")
MAX_CLOSED = 20_000
RESPONSE_CAP = social.RESPONSE_CAP
"""The bridge's answer cap; long comment text is clipped to fit (``clipped: true``)."""
THREAD_CLOSED = "thread closed"
"""The reason on an item retired because another reply closed its thread."""
BAD_ITEM = "that entry is not a comment id with a reply text; nothing was sent"
BAD_ID = "that entry is not a comment id; nothing was cancelled"
NOT_IN_INBOX = "that comment is not in the inbox; refresh the list"
NOT_QUICK = (
    "that comment can not be sent as a quick thanks any more (it was answered, has a question, "
    "or needs you); nothing was sent"
)
SEND_LOST = (
    "the send did not report back; check the comment in YouTube Studio before sending again"
)


class CommentsError(Exception):
    """A request the inbox cannot honor; *status* is the HTTP answer the route gives."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class CommentsSaveError(OSError):
    """The inbox file could not be read or written."""


def _clip(limit: int) -> Callable[[object], object]:
    def clip(value: object) -> object:
        return value[:limit] if isinstance(value, str) else value

    return clip


# ── models ────────────────────────────────────────────────────────────────────────────────────


class CommentIn(BaseModel):
    """One item as the worker syncs it (the contract's item shape). Over-long text is cut, not
    refused: a 422 would drop the whole sync."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(pattern=COMMENT_ID)
    channel: Channel
    thread: str = Field(pattern=COMMENT_ID)
    parent: str = Field(pattern=COMMENT_ID)
    video: str = Field(pattern=VIDEO)
    video_title: str = ""
    author: str = ""
    text: str = ""
    published_at: datetime
    likes: int = Field(default=0, ge=0)
    follow_up: bool = False
    kind: Kind | None = None
    draft: str | None = None
    options: list[str] | None = None
    needs: str | None = None

    @field_validator("text", mode="before")
    @classmethod
    def _text(cls, value: object) -> object:
        return _clip(MAX_TEXT)(value)

    @field_validator("video_title", "author", mode="before")
    @classmethod
    def _label(cls, value: object) -> object:
        return _clip(MAX_LABEL)(value)

    @field_validator("draft", mode="before")
    @classmethod
    def _draft(cls, value: object) -> object:
        return _clip(MAX_DRAFT)(value)

    @field_validator("needs", mode="before")
    @classmethod
    def _needs(cls, value: object) -> object:
        return _clip(MAX_NEEDS)(value)

    @field_validator("options", mode="before")
    @classmethod
    def _options(cls, value: object) -> object:
        if isinstance(value, list):
            return [_clip(MAX_DRAFT)(v) for v in value[:3]]
        return value


class Job(BaseModel):
    """A send or a redraft waiting for the worker, or taken by it (``run`` set)."""

    job: Literal["send", "redraft"]
    queued_at: datetime
    text: str | None = None
    close: bool = False
    avoid: list[str] = Field(default_factory=list)
    run: str | None = None
    claimed_at: datetime | None = None
    not_before: datetime | None = None
    """A send is not handed out before this (the undo window); an old file has none."""


class Entry(CommentIn):
    """One item in the store: the worker's fields plus Reid's state."""

    model_config = ConfigDict(extra="ignore")

    status: Status = "open"
    first_seen: datetime | None = None
    job: Job | None = None
    error: str | None = None
    reason: str | None = None
    done_at: datetime | None = None
    reply_id: str | None = None
    sent_at: datetime | None = None
    sent_text: str | None = None


class State(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: dict[str, Entry] = Field(default_factory=dict)
    closed: list[str] = Field(default_factory=list)
    """Thread ids closed for good (a generic Send): a later comment there never pings."""
    sent: list[str] = Field(default_factory=list)
    """The generic lines Reid sent, newest first (:data:`SENT_KEPT`)."""
    checked_at: dict[str, datetime] = Field(default_factory=dict)


# ── derived views ─────────────────────────────────────────────────────────────────────────────


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


iso = _iso
"""The one time format every answer uses (UTC, ``Z``)."""


def _lease_over(job: Job, now: datetime) -> bool:
    return job.claimed_at is not None and now - job.claimed_at >= LEASE


def view_state(entry: Entry, now: datetime) -> View:
    """What the Comments tab shows for an open item."""
    job = entry.job
    if job is not None and job.job == "send":
        if job.claimed_at is None:
            return "queued"
        return "error" if _lease_over(job, now) else "sending"
    return "error" if entry.error else "open"


def _error_text(entry: Entry, now: datetime) -> str | None:
    job = entry.job
    if job is not None and job.job == "send" and job.claimed_at is not None:
        return SEND_LOST if _lease_over(job, now) else None
    return entry.error


def _sendable(entry: Entry, now: datetime) -> bool:
    return entry.status == "open" and view_state(entry, now) in ("open", "error")


_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_FILE_ENDINGS = frozenset(
    [
        "js",
        "bim",
        "csv",
        "dax",
        "ipynb",
        "json",
        "parquet",
        "pbip",
        "pbix",
        "sql",
        "tmdl",
        "txt",
        "xlsx",
        "yaml",
        "yml",
    ]
)
_WEB_ENDINGS = frozenset(
    [
        "com",
        "net",
        "org",
        "edu",
        "gov",
        "io",
        "ai",
        "co",
        "dev",
        "app",
        "info",
        "biz",
        "xyz",
        "link",
        "site",
        "online",
        "shop",
        "store",
        "top",
        "club",
        "live",
        "pro",
        "cc",
        "gg",
        "ly",
        "tv",
        "uk",
        "eu",
        "de",
        "ru",
        "cn",
    ]
)
"""Endings that make an address in any case ("Evil.Com"); any other ending counts only when it is
all small or all capital letters, so "video.Thanks" (no space after the full stop) is no link."""
_LINK = re.compile(
    r"://|\bwww\.|\[\.\]|\bdot (?:com|net|org|io)\b"
    # A dot in another script, which a browser reads as a plain one.
    r"|[\u3002\uff0e\uff61](?:com|net|org|edu|gov|io|ai|co|me|dev|app|info|biz|xyz|link|site"
    r"|online|shop|store|top|club|cc|gg|ly|tv|uk|eu|de|ru|cn)\b"
    r"|(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])",
    re.IGNORECASE,
)
_AT_NAME = re.compile(r"(?<![\w.])@[\w.-]+")
_ENDING = re.compile(r"(?<=[^\W_])\.([^\W\d_]{2,24})(?![^\W_])(/?)")
_CONTACT = re.compile(r"(?<!\w)@\w|\w@\w|(?:\d[\s().-]{0,2}){7,}")
"""A handle, an e-mail address or a phone number."""
_BLANK = re.compile(r"\[[^\]\n]{2,60}\]")
"""A fact the worker did not have, such as ``[file paths]``."""


def has_link(text: str) -> bool:
    """Whether *text* carries a web address, in an odd spelling too.

    Strangers write this text and it is checked on the event loop for every row of every read, so
    each ending is looked at once: the time grows with the length, whatever the text is. The
    worker keeps the same check (ae-claude-skills, yt-comments ``humanizer.py``).
    """
    if _LINK.search(text):
        return True
    for match in _ENDING.finditer(_AT_NAME.sub(" ", text)):
        ending = match.group(1)
        low = ending.lower()
        if match.group(2) or low in _WEB_ENDINGS:
            return True
        if low not in _FILE_ENDINGS and ending in (low, ending.upper()):
            return True
    return False


def points_elsewhere(reply: str) -> bool:
    """Whether a ready reply sends people somewhere: a link, a handle, an address or a number."""
    return has_link(reply) or bool(_CONTACT.search(reply))


def asks_a_question(text: str) -> bool:
    """A "?" in the comment's own words; one inside a link (a query string) does not count."""
    return any(mark in _URL.sub(" ", text) for mark in "?\uff1f\u00bf\u061f")


def replies_of(entry: Entry) -> list[str]:
    """The ready replies in order: the stored set, else the draft, else none."""
    sets = [entry.options or [], [entry.draft] if entry.draft else []]
    for pool in sets:
        ready = [r for r in pool if isinstance(r, str) and r.strip()]
        if ready:
            return ready[:REPLIES_MAX]
    return []


def is_quick(entry: Entry, closed: Collection[str], now: datetime) -> bool:
    """Can this comment join Quick thanks: sendable now, a thanks, generic or remark with no
    question or link in it, nothing the worker said it needs, a reply ready that points nowhere
    else and has no blank to fill in, and its thread open."""
    return (
        _sendable(entry, now)
        and entry.kind in QUICK_KINDS
        and not asks_a_question(entry.text)
        and not (entry.needs or "").strip()
        and bool(replies_of(entry))
        # A stranger's link must never ride out in a list that opens with every row ticked.
        and not has_link(entry.text)
        and not any(points_elsewhere(r) or _BLANK.search(r) for r in replies_of(entry))
        and entry.thread not in closed
    )


def _hold_until(entry: Entry, now: datetime) -> str | None:
    job = entry.job
    if job is None or job.job != "send" or job.claimed_at is not None or job.not_before is None:
        return None
    return _iso(job.not_before) if job.not_before > now else None


def _row(entry: Entry, now: datetime, closed: Collection[str] = frozenset()) -> dict[str, Any]:
    job = entry.job
    replies = replies_of(entry)
    return {
        "id": entry.id,
        "channel": entry.channel,
        "thread": entry.thread,
        "parent": entry.parent,
        "video": entry.video,
        "video_title": entry.video_title,
        "author": entry.author,
        "text": entry.text,
        "published_at": _iso(entry.published_at),
        "likes": entry.likes,
        "follow_up": entry.follow_up,
        "kind": entry.kind,
        "draft": entry.draft,
        "options": entry.options,
        "needs": entry.needs,
        "replies": replies,
        "quick": is_quick(entry, closed, now),
        "hold_until": _hold_until(entry, now),
        "state": view_state(entry, now),
        "error": _error_text(entry, now),
        "redrafting": job is not None and job.job == "redraft",
        "reply": job.text if job is not None and job.job == "send" else None,
    }


def _order(entry: Entry) -> tuple[int, datetime, str]:
    return (0 if entry.kind == "question" else 1, entry.published_at, entry.id)


def open_items(state: State) -> list[Entry]:
    """Open items, questions first, then oldest first (the contract's order)."""
    return sorted((e for e in state.items.values() if e.status == "open"), key=_order)


def counts(state: State) -> dict[str, int]:
    tally: dict[str, int] = dict.fromkeys((*KINDS, "unclassified"), 0)
    for entry in state.items.values():
        if entry.status == "open":
            tally[entry.kind or "unclassified"] += 1
    return tally


def encode_cursor(entry: Entry) -> str:
    """The order key of *entry*, opaque: the next page starts after it."""
    rank, published, item_id = _order(entry)
    raw = f"{rank}|{_iso(published)}|{item_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[int, datetime, str]:
    """:raises CommentsError: 422 for a cursor this server did not give."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        rank, published, item_id = base64.urlsafe_b64decode(padded.encode()).decode().split("|", 2)
        return int(rank), datetime.fromisoformat(published), item_id
    except (ValueError, UnicodeError) as exc:
        raise CommentsError(
            422, "that page cursor is not one this inbox gave; reload the list from the start"
        ) from exc


def view(
    state: State,
    now: datetime,
    zone: ZoneInfo | None = None,
    *,
    after: str | None = None,
    live: bool = False,
) -> dict[str, Any]:
    """``GET /social/comments``: open and queued items with counts, check times and this
    month's tally (the month on *zone*'s calendar, the Social card's time zone).

    Text is never trimmed to fit: when the rows are over the bridge cap the answer carries as
    many whole rows as fit and ``next``, a cursor for ``?after=``. The counts, ``live`` and the
    month cover the whole list on every page. *live*: the worker asked for work lately.
    """
    local = now.astimezone(zone or UTC)
    month_start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month = {"replied": 0, "skipped": 0}
    for entry in state.items.values():
        if entry.done_at is None or entry.done_at < month_start:
            continue
        if entry.status == "skipped":
            month["skipped"] += 1
        elif entry.reason == "replied":
            month["replied"] += 1
    start = decode_cursor(after) if after else None
    ordered = open_items(state)
    if start is not None:
        ordered = [e for e in ordered if _order(e) > start]
    closed = set(state.closed)
    to_reply, _, sending, _ = attention_counts(state, now)
    payload: dict[str, Any] = {
        "items": [],
        "counts": counts(state),
        "to_reply": to_reply,
        "sending": sending,
        "checked_at": {ch: _iso(state.checked_at.get(ch)) for ch in social.CHANNELS},
        "month": month,
        "live": live,
        "next": None,
    }
    return _page(payload, ordered, now, closed)


def _page(
    payload: dict[str, Any], ordered: list[Entry], now: datetime, closed: set[str]
) -> dict[str, Any]:
    """Fill ``payload["items"]`` with whole rows while the answer stays under the bridge cap."""
    budget = RESPONSE_CAP - social.MARGIN
    used = len(json.dumps({**payload, "next": "x" * 120}))
    rows: list[dict[str, Any]] = payload["items"]
    for index, entry in enumerate(ordered):
        row = _row(entry, now, closed)
        size = len(json.dumps(row)) + 2
        if used + size > budget:
            if rows:
                payload["next"] = encode_cursor(ordered[index - 1])
                return payload
            row = _clipped(row, budget - used - 2)  # alone and still too big: the one clip
            size = len(json.dumps(row)) + 2
        rows.append(row)
        used += size
        if index + 1 < len(ordered) and used + 2 >= budget:
            payload["next"] = encode_cursor(entry)
            return payload
    return payload


def _clipped(row: dict[str, Any], room: int) -> dict[str, Any]:
    """A single row too big for a page on its own: the one case that is trimmed. The extra
    replies go first, then the draft, then the text is cut down (never below 200 characters
    unless nothing else is left)."""
    row["clipped"] = True
    row["options"] = None
    row["replies"] = row["replies"][:1]
    if len(json.dumps(row)) > room:
        row["draft"], row["replies"] = None, []
    text = row["text"]
    while len(json.dumps(row)) > room and len(text) > 20:
        text = text[: max(20, len(text) * 2 // 3)]
        row["text"] = text.rstrip() + "..."
    return row


def _has_send(entry: Entry, now: datetime) -> bool:
    return view_state(entry, now) in ("queued", "sending")


def attention_counts(state: State, now: datetime) -> tuple[int, int, int, str | None]:
    """(to reply, questions among them, sending, newest first_seen of any open item).

    An item with a queued or running send is not "to reply" (review round 1, 2026-12-09): it is
    counted as sending. A send past its lease reads as an error, so it is to reply again. The
    newest ``first_seen`` is the Needs you fingerprint: a dismissed row comes back only when a
    comment arrives that is newer than any open one, never when one is answered.
    """
    items = [e for e in state.items.values() if e.status == "open"]
    if not items:
        return 0, 0, 0, None
    waiting = [e for e in items if not _has_send(e, now)]
    newest = max(e.first_seen or e.published_at for e in items)
    return (
        len(waiting),
        sum(1 for e in waiting if e.kind == "question"),
        len(items) - len(waiting),
        _iso(newest),
    )


# ── the worker's side ─────────────────────────────────────────────────────────────────────────


class SyncIn(BaseModel):
    """``POST /social/comments/sync`` (``yt-sync``): one chunk of one channel's read.

    Review round 1 (2026-12-09): the worker splits a channel's read into chunks within the limits
    below; ``answered``, ``posted`` and ``seen_ok`` ride the last chunk, which carries ``final``.
    Each item, answered id and posted reply is checked on its own: a bad one is skipped and
    counted in ``rejected``, never failing the request (one odd comment must not stall a channel).
    """

    model_config = ConfigDict(extra="forbid")

    channel: Channel
    checked_at: datetime
    items: list[Any] = Field(default_factory=list, max_length=MAX_SYNC_ITEMS)
    answered: list[Any] = Field(default_factory=list, max_length=MAX_ANSWERED)
    posted: list[Any] = Field(default_factory=list, max_length=MAX_POSTED)
    """``{"id", "reply_id"}``: a reply the worker found posted whose finish never landed."""
    seen_ok: bool = True
    """False when the worker's read was partial: the items still land, the check time does not
    move (so "Checked" never claims a read that failed)."""
    final: bool
    """The channel's last chunk: only it (with ``seen_ok``) moves the check time."""


class PostedIn(BaseModel):
    """A reply the worker found posted. ``close`` and ``text`` come from the worker's ledger
    marker (contract addendum 2, 2026-12-09) and are used when the server has no send job left
    for the item; both are optional for older workers. Long text is cut, not refused."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(pattern=COMMENT_ID)
    reply_id: str = Field(pattern=COMMENT_ID)
    close: bool = False
    text: str | None = None

    @field_validator("text", mode="before")
    @classmethod
    def _text(cls, value: object) -> object:
        return _clip(MAX_DRAFT)(value)


_ID = re.compile(COMMENT_ID)
_REFRESHED = ("thread", "parent", "video", "video_title", "author", "text", "published_at")


def _settled(entry: Entry | None, closed: set[str]) -> bool:
    """Nothing left to do for this id: unknown (pruned), done, skipped, or in a closed thread."""
    return entry is None or entry.status != "open" or entry.thread in closed


def sync(state: State, body: SyncIn, now: datetime) -> dict[str, Any]:
    """Upsert the worker's items, close the ones answered in Studio, record replies the worker
    found posted, and store the check time from the channel's final chunk.

    An existing item keeps Reid's state (job, error) and gets fresh text and likes; a null
    ``kind`` or ``draft`` never overwrites a stored one. Items in a closed thread, and items done
    or skipped, are ignored. ``ignored_ids`` names every id of this chunk that was already
    settled before it (done, skipped, in a closed thread, or an answered or posted id the inbox
    no longer has), so the worker can stop sending it.
    """
    closed = set(state.closed)
    added = updated = ignored = rejected = 0
    ignored_ids: list[str] = []
    for raw in body.items:
        try:
            item = CommentIn.model_validate(raw)
        except ValidationError:
            rejected += 1
            continue
        old = state.items.get(item.id)
        if item.thread in closed or (old is not None and old.status != "open"):
            ignored += 1
            ignored_ids.append(item.id)
            continue
        if old is None:
            state.items[item.id] = Entry(**item.model_dump(), first_seen=now)
            added += 1
            continue
        for name in _REFRESHED:
            setattr(old, name, getattr(item, name))
        old.likes, old.follow_up = item.likes, item.follow_up
        if item.kind is not None:
            kind_changed = old.kind != item.kind
            old.kind, old.needs = item.kind, item.needs
            if item.options is not None:
                old.options = item.options
            elif kind_changed:
                old.options = None
        if item.draft is not None:
            old.draft = item.draft
            if item.options is None:
                old.options = None  # a new draft with no set: the old set would outrank it
        updated += 1
    answered: list[str] = []
    for raw in body.answered:
        if isinstance(raw, str) and _ID.match(raw):
            answered.append(raw)
        else:
            rejected += 1
    for item_id in dict.fromkeys(answered):
        entry = state.items.get(item_id)
        if _settled(entry, closed):
            ignored_ids.append(item_id)
        elif entry is not None:
            _close_item(entry, "done", "answered elsewhere", now)
    for raw in body.posted:
        try:
            posted = PostedIn.model_validate(raw)
        except ValidationError:
            rejected += 1
            continue
        entry = state.items.get(posted.id)
        if _settled(entry, closed):
            ignored_ids.append(posted.id)
        if entry is not None and entry.status == "open":
            text = (posted.text or "").strip() or None
            _mark_posted(state, entry, posted.reply_id, now, close=posted.close, text=text)
    if body.final and body.seen_ok:
        state.checked_at[body.channel] = now if body.checked_at > now else body.checked_at
    _prune(state, now)
    return {
        "ok": True,
        "added": added,
        "updated": updated,
        "ignored": ignored,
        "rejected": rejected,
        "ignored_ids": list(dict.fromkeys(ignored_ids)),
    }


def _mark_posted(
    state: State,
    entry: Entry,
    reply_id: str | None,
    now: datetime,
    *,
    close: bool = False,
    text: str | None = None,
) -> None:
    """The reply is on YouTube: done (replied), the thread closed when the send asked for it or
    the comment is generic, and a generic line kept for the worker's rotation.

    The item's send job, when one is left, says what was sent and whether to close; with none
    left (a send that failed or was lost before the worker found it posted), *close* and *text*
    from the worker's ledger stand in for it."""
    job = entry.job if entry.job is not None and entry.job.job == "send" else None
    if job is not None:
        text, close = job.text, job.close
    close = close or entry.kind == "generic"
    _close_item(entry, "done", "replied", now)
    entry.reply_id, entry.sent_at, entry.sent_text = reply_id, now, text
    if close:
        _close_thread(state, entry.thread, now)
    if entry.kind == "generic" and text:
        state.sent = [text, *[line for line in state.sent if line != text]][:SENT_KEPT]


def _close_thread(state: State, thread: str, now: datetime) -> None:
    """Close *thread* for good and retire its other open items (review round 1, 2026-12-09):
    done with reason :data:`THREAD_CLOSED`, their unclaimed jobs dropped. An item whose send the
    worker has already taken stays open, so that send's finish still lands (Reid can Skip it)."""
    if thread not in state.closed:
        state.closed.append(thread)
    for entry in state.items.values():
        if entry.thread != thread or entry.status != "open":
            continue
        job = entry.job
        if job is not None and job.job == "send" and job.claimed_at is not None:
            continue
        _close_item(entry, "done", THREAD_CLOSED, now)


def _close_item(entry: Entry, status: Status, reason: str, now: datetime) -> None:
    entry.status, entry.reason, entry.done_at = status, reason, now
    entry.job, entry.error = None, None


def _prune(state: State, now: datetime) -> None:
    gone = [
        k
        for k, e in state.items.items()
        if e.status != "open" and e.done_at is not None and now - e.done_at > DONE_KEPT
    ]
    for key in gone:
        del state.items[key]
    if len(state.closed) > MAX_CLOSED:
        state.closed = state.closed[-MAX_CLOSED:]


def takeable(state: State, now: datetime) -> tuple[list[Entry], datetime | None]:
    """The jobs the worker may take now, and when the next held send comes due (or None).

    A send inside its undo window (``not_before`` in the future) is not takeable; a redraft whose
    lease ran out is takeable again, a send never is (see :data:`LEASE`).
    """
    closed = set(state.closed)
    waiting: list[Entry] = []
    due: datetime | None = None
    for entry in state.items.values():
        job = entry.job
        if entry.status != "open" or job is None or entry.thread in closed:
            continue
        if job.claimed_at is None:
            if job.job == "send" and job.not_before is not None and job.not_before > now:
                due = job.not_before if due is None else min(due, job.not_before)
                continue
            waiting.append(entry)
        elif job.job == "redraft" and _lease_over(job, now):
            waiting.append(entry)
    return waiting, due


def take(state: State, now: datetime) -> dict[str, Any]:
    """Hand the next waiting job to the worker with a fresh run token; ``{}`` when none.

    Sends come before redrafts (a reply Reid pressed Send on never waits behind a suggestion),
    then oldest first. A send is not handed out before its undo window ends.
    """
    waiting, _ = takeable(state, now)
    if not waiting:
        return {}
    entry = min(
        waiting,
        key=lambda e: (
            0 if e.job is not None and e.job.job == "send" else 1,
            e.job.queued_at if e.job else now,
            e.id,
        ),
    )
    job = entry.job
    assert job is not None
    job.run, job.claimed_at = "r_" + secrets.token_hex(6), now
    if job.job == "send":
        return {
            "job": "send",
            "id": entry.id,
            "run": job.run,
            "channel": entry.channel,
            "parent": entry.parent,
            "text": job.text or "",
            "close": job.close,
        }
    item = CommentIn.model_validate(entry.model_dump()).model_dump(mode="json")
    item["published_at"] = _iso(entry.published_at)
    return {
        "job": "redraft",
        "id": entry.id,
        "run": job.run,
        "channel": entry.channel,
        "item": item,
        "avoid": job.avoid,
    }


class DoneIn(BaseModel):
    """``POST /social/comments/done`` (``yt-finish``): how a taken job ended."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=COMMENT_ID)
    run: str = Field(pattern=RUN)
    ok: bool
    error: str | None = None
    reply_id: str | None = Field(default=None, pattern=COMMENT_ID)
    kind: Kind | None = None
    draft: str | None = None
    options: list[str] | None = None
    needs: str | None = None

    @field_validator("error", mode="before")
    @classmethod
    def _error(cls, value: object) -> object:
        # Clipped, not refused: a 422 here would leave a real send unfinished.
        return _clip(MAX_ERROR)(value)

    @field_validator("draft", mode="before")
    @classmethod
    def _draft(cls, value: object) -> object:
        return _clip(MAX_DRAFT)(value)

    @field_validator("needs", mode="before")
    @classmethod
    def _needs(cls, value: object) -> object:
        return _clip(MAX_NEEDS)(value)

    @field_validator("options", mode="before")
    @classmethod
    def _options(cls, value: object) -> object:
        if isinstance(value, list):
            return [_clip(MAX_DRAFT)(v) for v in value[:3]]
        return value


def finish(state: State, body: DoneIn, now: datetime) -> None:
    """Record how a taken job ended. A send past its lease still finishes with its own run.

    :raises CommentsError: 409 when *run* is not the item's current job.
    """
    entry = state.items.get(body.id)
    job = entry.job if entry is not None else None
    if entry is None or job is None or job.run is None or job.run != body.run:
        raise CommentsError(409, "that comment job is not current any more; nothing was recorded")
    error = (body.error or "").strip() or "the worker gave no reason"
    if job.job == "send":
        if not body.ok:
            entry.job, entry.error = None, error
            return
        _mark_posted(state, entry, body.reply_id, now)
        return
    entry.job = None
    if not body.ok:
        entry.error = error
        return
    entry.error = None
    if body.kind is not None:
        entry.kind = body.kind
    entry.draft = body.draft
    entry.options = body.options
    entry.needs = body.needs


def sent_lines(state: State) -> dict[str, Any]:
    return {"lines": state.sent[:SENT_KEPT]}


# ── Reid's side ───────────────────────────────────────────────────────────────────────────────


def _open_entry(state: State, item_id: str, now: datetime, what: str, *, closed_ok: bool) -> Entry:
    entry = state.items.get(item_id)
    if entry is None:
        raise CommentsError(404, "that comment is not in the inbox; refresh the list")
    if not _sendable(entry, now):
        raise CommentsError(409, f"that comment is not open any more; nothing was {what}")
    if not closed_ok and entry.thread in state.closed:
        raise CommentsError(
            409, f"that thread was closed by an earlier reply; nothing was {what} (Skip clears it)"
        )
    return entry


def queue_send(
    state: State,
    item_id: str,
    text: str,
    close: bool,
    now: datetime,
    *,
    hold_until: datetime | None = None,
) -> datetime:
    """Queue Reid's reply; a generic comment always closes its thread. The worker is not handed
    it before the undo window ends (*hold_until*, default now plus :data:`SEND_HOLD`); that time
    is returned.

    :raises CommentsError: 404 unknown; 409 not open (queued, sending, done or skipped) or in a
        closed thread; 422 a reply that is empty or over :data:`MAX_DRAFT` after trimming.
    """
    entry = _open_entry(state, item_id, now, "sent", closed_ok=False)
    reply = text.strip()
    if not reply or len(reply) > MAX_DRAFT:
        raise CommentsError(422, f"a reply is 1 to {MAX_DRAFT:,} characters; nothing was sent")
    not_before = hold_until or now + SEND_HOLD
    entry.job = Job(
        job="send",
        queued_at=now,
        text=reply,
        close=close or entry.kind == "generic",
        not_before=not_before,
    )
    entry.error = None
    return not_before


def _batch_error(exc: Exception) -> str:
    return exc.message if isinstance(exc, CommentsError) else str(exc)


def send_many(state: State, items: list[Any], now: datetime) -> dict[str, Any]:
    """Quick thanks: queue each ticked reply, every item checked on its own.

    An item must be ``quick`` at this moment (a comment that gained a "?", was answered, or had
    its thread closed since the list was read is refused); a bad item never stops the others.
    The accepted ones share one undo window. A generic comment closes its thread, a thanks or
    remark does not (a later question there still shows up).
    """
    not_before = now + SEND_HOLD
    sent: list[str] = []
    refused: list[dict[str, str]] = []
    closed = set(state.closed)
    for raw in items:
        item_id = raw.get("id") if isinstance(raw, dict) else None
        text = raw.get("text") if isinstance(raw, dict) else None
        if not isinstance(item_id, str) or not _ID.match(item_id) or not isinstance(text, str):
            refused.append({"id": item_id if isinstance(item_id, str) else "", "error": BAD_ITEM})
            continue
        entry = state.items.get(item_id)
        if entry is None:
            refused.append({"id": item_id, "error": NOT_IN_INBOX})
            continue
        if not is_quick(entry, closed, now):
            refused.append({"id": item_id, "error": NOT_QUICK})
            continue
        try:
            queue_send(state, item_id, text, False, now, hold_until=not_before)
        except CommentsError as exc:
            refused.append({"id": item_id, "error": _batch_error(exc)})
            continue
        sent.append(item_id)
    return {
        "ok": True,
        "sent": sent,
        "refused": refused,
        "hold_until": _iso(not_before) if sent else None,
    }


def cancel_many(state: State, ids: list[Any]) -> dict[str, Any]:
    """Undo for Quick thanks: take back each queued reply the worker has not taken yet."""
    cancelled: list[str] = []
    refused: list[dict[str, str]] = []
    for item_id in ids:
        if not isinstance(item_id, str) or not _ID.match(item_id):
            refused.append({"id": item_id if isinstance(item_id, str) else "", "error": BAD_ID})
            continue
        try:
            cancel_send(state, item_id)
        except CommentsError as exc:
            refused.append({"id": item_id, "error": _batch_error(exc)})
            continue
        cancelled.append(item_id)
    return {"ok": True, "cancelled": cancelled, "refused": refused}


def cancel_send(state: State, item_id: str) -> dict[str, Any]:
    """Take back a queued send the worker has not taken yet (review round 1, 2026-12-09): the
    item is open again and the answer carries the text, for the reply box.

    :raises CommentsError: 404 unknown; 409 no queued send, or the worker already took it (it
        may be posting now, so it is never pulled back).
    """
    entry = state.items.get(item_id)
    if entry is None:
        raise CommentsError(404, "that comment is not in the inbox; refresh the list")
    job = entry.job
    if entry.status != "open" or job is None or job.job != "send":
        raise CommentsError(409, "that comment has no queued reply; nothing was cancelled")
    if job.claimed_at is not None:
        raise CommentsError(
            409, "the box already took that reply and may be posting it; it cannot be cancelled"
        )
    entry.job = None
    return {"ok": True, "text": job.text or ""}


def skip(state: State, item_id: str, now: datetime) -> None:
    entry = _open_entry(state, item_id, now, "skipped", closed_ok=True)
    _close_item(entry, "skipped", "skipped", now)


def queue_redraft(state: State, item_id: str, now: datetime) -> None:
    """Queue a new suggestion; the worker is told to avoid what is shown now."""
    entry = _open_entry(state, item_id, now, "redrafted", closed_ok=False)
    avoid = [*(entry.options or []), *([entry.draft] if entry.draft else [])]
    if entry.job is not None and entry.job.job == "redraft":
        avoid = [*entry.job.avoid, *avoid]
    entry.job = Job(job="redraft", queued_at=now, avoid=list(dict.fromkeys(avoid))[-MAX_AVOID:])
    entry.error = None


# ── the store ─────────────────────────────────────────────────────────────────────────────────

T = TypeVar("T")


class CommentsStore(social_wait.Wakeable):
    """The inbox in a JSON file (memory only without a path); every change under one lock."""

    def __init__(self, path: Path | None = None) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._path = path
        self._memory = State()

    def _load(self) -> State:
        if self._path is None:
            return self._memory.model_copy(deep=True)
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return State()
        except OSError as exc:
            raise CommentsSaveError(f"could not read {self._path}: {exc}") from exc
        try:
            return State.model_validate_json(text)
        except ValueError as exc:
            raise CommentsSaveError(
                f"{self._path} is not a valid comments file; fix or remove it"
            ) from exc

    def read(self) -> State:
        with self._lock:
            return self._load()

    def mutate(self, change: Callable[[State], T]) -> T:
        """Run *change*, save atomically, return what it returned; a refusal saves nothing."""
        with self._lock:
            state = self._load()
            result = change(state)
            if self._path is None:
                self._memory = state
                self._wake()
                return result
            tmp: str | None = None
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=".ae-yt-comments-", dir=str(self._path.parent))
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(state.model_dump_json())
                os.replace(tmp, self._path)
            except OSError as exc:
                if tmp is not None:
                    with contextlib.suppress(OSError):
                        os.unlink(tmp)
                raise CommentsSaveError(str(exc)) from exc
            self._wake()
            return result


class _Waited(Protocol):
    """A store a worker can wait on: :class:`CommentsStore`, or ``social.SocialStore``."""

    def add_waiter(self, loop: asyncio.AbstractEventLoop, event: asyncio.Event) -> None: ...
    def remove_waiter(self, loop: asyncio.AbstractEventLoop, event: asyncio.Event) -> None: ...
    def read(self) -> Any: ...


async def wait_for_job(
    inbox: _Waited,
    *,
    takeable: Callable[[Any, datetime], tuple[Any, datetime | None]] = takeable,
    timeout: float = WAIT_SECONDS,
    clock: Callable[[], datetime] = social.utcnow,
    stop: Callable[[], Awaitable[bool] | bool] | None = None,
    enabled: bool = True,
) -> bool:
    """Hold until the worker can take a job (True) or *timeout* seconds pass (False).

    It holds no lock and no thread while it waits: it sleeps on an event that every change to the
    store sets, and on the time the next held send comes due. The inbox is re-read only when the
    event fired, a held send is due, or :data:`WAIT_RECHECK` seconds went by, never in a tight
    loop. *stop* (a closed client, a server shutting down) ends the wait with False; a cancelled
    request unregisters its event. *enabled* False (the Social card is off) only waits.
    *takeable* says what can be taken now, and when the next held job comes due.
    """
    loop = asyncio.get_running_loop()
    event = asyncio.Event()
    if enabled:
        inbox.add_waiter(loop, event)
    started = loop.time()
    last_read = float("-inf")
    due_in: float | None = None
    try:
        while True:
            elapsed = loop.time() - started
            if elapsed >= timeout:
                return False
            if stop is not None:
                halted = stop()
                if (await halted if isinstance(halted, Awaitable) else halted) is True:
                    return False
            if enabled and (
                event.is_set()
                or (due_in is not None and loop.time() >= due_in)
                or loop.time() - last_read >= WAIT_RECHECK
            ):
                event.clear()  # before the read: a change during it sets it again
                last_read = loop.time()
                state = await asyncio.to_thread(inbox.read)
                now = clock()
                waiting, due = takeable(state, now)
                if waiting:
                    return True
                due_in = None if due is None else last_read + (due - now).total_seconds()
            ahead = [timeout - elapsed, WAIT_SLICE]
            if enabled:
                ahead.append(WAIT_RECHECK - (loop.time() - last_read))
                if due_in is not None:
                    ahead.append(due_in - loop.time())
            pause = max(0.0, min(ahead))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(event.wait(), pause)
    finally:
        inbox.remove_waiter(loop, event)


def _default_path() -> Path | None:
    social_file = social.state_file()
    return None if social_file is None else social_file.parent / DATA_FILE_NAME


_store: CommentsStore | None = None
_store_lock = threading.Lock()


def store() -> CommentsStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = CommentsStore(_default_path())
        return _store


def reset_store(replacement: CommentsStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement
