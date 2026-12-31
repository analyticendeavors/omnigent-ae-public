"""The Admin Center's Social card: what to post on LinkedIn and YouTube, and when (2026-11-06).

Why: Reid publishes videos, Shorts and livestreams on two YouTube channels and must promote each
on LinkedIn, promote three of his tools and write a weekly expert post. This module keeps the
YouTube readings the box relay posts, plans the posts due (:func:`plan`), scores how consistent
he is (:func:`score`) and names the gaps (:func:`gaps`). Posting itself stays manual: the card
copies the draft and opens the site, then Reid marks it posted.

Everything here is a pure function of ``(state, now)``; the store, the routes and the relay are
thin shells around it. The state lives in ``/data/ae-social.json`` (``AE_SOCIAL_FILE`` moves it,
an empty value keeps it in memory), written atomically like :mod:`.secret_owners`.

Limits, said once: nothing reads LinkedIn, and YouTube has no Community-post API, so "posted" is
always what Reid says, and the score is only as honest as the mark.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import secrets
import tempfile
import threading
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, Self, TypeVar
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from ae_omni_policies import (
    shorts_related,
    social_made,
    social_refs,
    social_sources,
    social_visual,
    social_wait,
)

STATE_FILE_ENV = "AE_SOCIAL_FILE"
# The channels' names as a post says them (the editor's starter text). They come from this JSON
# object, {"ae": "...", "hc": "..."}, because a company name does not belong in a public repo;
# an unset or bad value falls back to DEFAULT_CHANNEL_NAMES (2026-11-06).
CHANNEL_NAMES_ENV = "AE_SOCIAL_CHANNEL_NAMES"
DEFAULT_CHANNEL_NAMES = {"ae": "Channel 1", "hc": "Channel 2"}
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-social.json"

CHANNELS = ("ae", "hc")
# The YouTube channel ids and the promoted tools come from the server's environment, not from
# this file, so the public install carries none of the owner's (2026-11-07, card setup).
# AE_SOCIAL_TOOLS seeds only a fresh state: tools already saved in the Social state stay,
# because they are the owner's editable data, not code.
CHANNEL_IDS_ENV = "AE_SOCIAL_CHANNEL_IDS"
TOOLS_ENV = "AE_SOCIAL_TOOLS"
HORIZON_DAYS = 35
HISTORY_DAYS = 63
STALE_HOURS = 6
MAX_ITEMS = 300
MAX_HIDDEN = 200
RECENT_DAYS = 30
MAX_RECENT = 40
RECENT_TEXT = 600
SCORECARD_ROWS = 6
"""Rows of the Scorecard's "went public without a post" list that ride in GET /social."""
MAX_DRAFT = 3000
MAX_TOPIC = 120
PREVIEW = 160
RESPONSE_CAP = 32_768
"""The extension bridge's limit on one response body, in characters."""
MARGIN = 1_500
"""Characters kept free under :data:`RESPONSE_CAP` when a response fills slots."""
WEEKS_KEPT = 104
FIXED_MONDAY = date(2024, 1, 1)
FILL_WEEKDAYS = (1, 3, 0, 4)
"""Tue, Thu, Mon, Fri: the order the planner tries a free day when a week is short of posts."""
# How far past its publish day the daily limit may move a Short's LinkedIn post (2026-12-24).
SPREAD_DAYS = 7
SPREAD_ORDER = {"short": 0, "expert": 1, "tool": 2}
"""The kinds the daily limit may move, the first to go first."""

SlotKind = Literal["video", "short", "live", "community", "tool", "expert", "own"]
"""``own`` is a plain post Reid adds himself (2026-12-04, ``POST /social/new``)."""
Platform = Literal["linkedin", "yt_community"]
SlotState = Literal["planned", "posted", "skipped"]
ChannelId = Literal["ae", "hc"]

SLOT_ID = r"^[A-Za-z0-9_.-]{3,80}$"
VIDEO_ID = r"^[A-Za-z0-9_-]{11}$"
HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"
TOOL_ID = r"^[a-z0-9-]{1,32}$"
MAX_COLLAB_PAGE = 100
MAX_COLLAB_WORDS = 20
MAX_COLLAB_INPUT = 100
"""Entries a save may send; the 20-word cap counts after empties and duplicates are dropped."""
MAX_COLLAB_WORD = 40
SHAREPOINT_URL = r"^https://[a-z0-9-]+\.sharepoint\.com/\S{1,1500}$"
MAX_MEDIA_ITEMS = 60
NEEDS_MEDIA_DAYS = 14
VIEW_DAYS = 28
"""How far ahead ``GET /social`` lists posts."""
NEW_POST_DAYS = VIEW_DAYS
"""How far ahead ``POST /social/new`` may plan a post: no further than the view shows, so a
new post never vanishes from the list once saved (review 2026-12-04)."""
UPLOAD_LABEL = "Your picture"
"""The label of a picture Reid uploads for a post (``POST /social/upload-picture``)."""


class SocialError(Exception):
    """A request the state cannot honor; *status* is the HTTP answer the route gives."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class SocialSaveError(OSError):
    """The state file could not be read or written."""


# ── models ────────────────────────────────────────────────────────────────────────────────────


class Item(BaseModel):
    """One YouTube upload as the lister reports it."""

    video_id: str = Field(pattern=VIDEO_ID)
    title: str = Field(max_length=200)
    kind: Literal["long", "short", "live"]
    privacy: Literal["public", "private", "unlisted"]
    public_at: datetime | None = None
    live_state: Literal["upcoming", "live", "none"] = "none"
    duration_s: int | None = Field(default=None, ge=0, le=10_000_000)
    url: str = ""

    @field_validator("public_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        return None if value is None else _as_utc(value)

    def with_url(self) -> Item:
        """The link rebuilt from the id and kind; a posted ``url`` is never trusted."""
        path = f"shorts/{self.video_id}" if self.kind == "short" else self.video_id
        host = "https://www.youtube.com" if self.kind == "short" else "https://youtu.be"
        return self.model_copy(update={"url": f"{host}/{path}"})


VideoId = Annotated[str, Field(pattern=VIDEO_ID)]


class ChannelReading(BaseModel):
    read_at: datetime | None = None
    ok: bool = False
    error: str | None = None
    items: list[Item] = Field(default_factory=list)
    hidden: list[VideoId] = Field(default_factory=list)
    """Uploads that are private with no publish time: the only proof a video was taken back."""


class Tool(BaseModel):
    id: str = Field(pattern=TOOL_ID)
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(pattern=r"^https://\S{1,290}$")
    note: str | None = Field(default=None, max_length=200)
    active: bool = True
    image: str | None = Field(default=None, pattern=r"^https://\S{1,290}$", max_length=300)
    """The picture that goes in the share sheet with the text; ``None`` shares text only."""

    @field_validator("image")
    @classmethod
    def _fetchable(cls, value: str | None) -> str | None:
        if value is not None and not social_visual.tool_image_ok(value):
            raise ValueError(
                "image must be an https link on a host this server allows "
                "(opengraph.githubassets.com, or those in AE_SOCIAL_IMAGE_HOSTS)"
            )
        return value

    @model_validator(mode="before")
    @classmethod
    def _default_image(cls, data: Any) -> Any:
        # A tool saved before the field existed (no ``image`` key) takes the picture of the
        # AE_SOCIAL_TOOLS entry with the same id, so state already on a server benefits without a
        # re-save; an explicit null is the owner clearing it and stays null. An env picture on a
        # host the server does not allow is ignored (2026-11-07, card setup).
        if isinstance(data, dict) and "image" not in data:
            image = _env_tool_images().get(data.get("id"))
            if image is not None:
                return {**data, "image": image}
        return data


def _env_tool_images() -> dict[str, str]:
    """Tool id to the ``image`` its AE_SOCIAL_TOOLS entry names, when the server may fetch it."""
    try:
        given = json.loads(os.environ.get(TOOLS_ENV) or "[]")
    except ValueError:
        return {}
    if not isinstance(given, list):
        return {}
    return {
        entry["id"]: entry["image"]
        for entry in given
        if isinstance(entry, dict)
        and isinstance(entry.get("id"), str)
        and isinstance(entry.get("image"), str)
        and social_visual.tool_image_ok(entry["image"])
    }


def default_tools() -> list[Tool]:
    """The tools to promote, from :data:`TOOLS_ENV` (a JSON list); none when unset or bad."""
    try:
        given = json.loads(os.environ.get(TOOLS_ENV) or "[]")
    except ValueError:
        return []
    if not isinstance(given, list):
        return []
    tools: list[Tool] = []
    for entry in given:
        if not isinstance(entry, dict):
            continue
        try:
            tools.append(Tool(**entry))
        except (ValueError, TypeError):
            continue
    return tools


class Rules(BaseModel):
    video_li: bool = True
    video_community: bool = True
    short_li: bool = True
    short_li_days: int = Field(default=3, ge=0, le=30)
    live_li: bool = True
    tool_every_days: int = Field(default=7, ge=1, le=365)
    expert_per_week: int = Field(default=1, ge=0, le=7)
    expert_weekday: int = Field(default=2, ge=0, le=6)
    li_weekly_target: int = Field(default=3, ge=0, le=14)
    max_per_day: int = Field(default=2, ge=0, le=10)
    """Most posts planned on one day (:func:`_spread`); 0 means no limit."""
    gap_days: int = Field(default=7, ge=1, le=60)
    alarm_hhmm: str = Field(default="09:00", pattern=HHMM)
    tz: str = Field(default="America/Los_Angeles", max_length=64)
    collab_page: str = Field(default="", max_length=MAX_COLLAB_PAGE)
    """The LinkedIn page to add as a collaborator on matching posts; empty means off."""
    collab_words: list[str] = Field(default_factory=list, max_length=MAX_COLLAB_INPUT)
    """A LinkedIn video post whose title holds one of these words gets the reminder."""

    @field_validator("collab_page")
    @classmethod
    def _trim_page(cls, value: str) -> str:
        return value.strip()

    @field_validator("collab_words")
    @classmethod
    def _clean_words(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        words: list[str] = []
        for raw in value:
            word = " ".join(raw.split())
            key = word.casefold()
            if not word or key in seen:
                continue
            if len(word) > MAX_COLLAB_WORD:
                raise ValueError(f"a title word is at most {MAX_COLLAB_WORD} characters")
            seen.add(key)
            words.append(word)
        if len(words) > MAX_COLLAB_WORDS:
            raise ValueError(f"at most {MAX_COLLAB_WORDS} title words")
        return words

    @field_validator("tz")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, OSError, KeyError) as exc:
            raise ValueError(f"{value!r} is not a time zone name") from exc
        return value


class Slot(BaseModel):
    id: str = Field(pattern=SLOT_ID)
    kind: SlotKind
    platform: Platform
    channel: ChannelId | None = None
    anchor: str | None = None
    due: datetime
    manual: bool = False
    skippable: bool = False
    state: SlotState = "planned"
    rescheduled: bool = False
    spread_from: datetime | None = None
    """The due time the daily limit moved the post from (:func:`_spread`); None when it did not.
    ``rescheduled`` stays for Reid's own moves."""
    orphan: bool = False
    auto_skipped: bool = False
    """:func:`plan` skipped the post because its video went private; it returns with the video."""
    keep_open: bool = False
    """The owner reopened an auto-skipped post: the planner never skips it again."""
    draft_error: str | None = None
    alarm_task_id: str | None = None

    @field_validator("due", "spread_from")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        return None if value is None else _as_utc(value)


class Draft(social_sources.Sourced):
    text: str = Field(max_length=MAX_DRAFT)
    topic: str | None = Field(default=None, max_length=MAX_TOPIC)
    by: Literal["auto", "reid"] = "auto"
    at: datetime
    audit_ok: bool | None = None
    edited: bool = False
    written_hash: str | None = None
    """The words as the box wrote them (:func:`.social_sources.text_hash`), kept through every
    edit: what ``sources`` and ``facts`` speak of. None for a text Reid started."""


# Draft it for me (2026-12-04, Social phase 3): Reid names a topic for an own post and the box's
# request timer drafts it within minutes. Each press costs a model run, so few may be active.
MAX_REQUEST_TOPIC = 200
MAX_REQUEST_NOTE = 2000
MAX_REQUEST_ERROR = 300
CANCELLED = "You cancelled this draft"
"""The ``error`` of a request Reid took back; the screen knows a cancel from a failure by it."""
MAX_ACTIVE_REQUESTS = 3
REQUEST_EXPIRES = timedelta(hours=24)
"""A request nobody claimed in a day is expired: the box's timer is off or failing."""
REQUEST_LOST = timedelta(minutes=30)
"""A claimed request with no done after this is lost: the drafter died mid-run."""
REQUEST_KEPT = timedelta(hours=24)
"""A finished request (done, failed, expired or lost) is dropped this long after it ended."""
RETIRED_KEPT = timedelta(hours=24)
"""How long a deleted ``li-expert-*`` id is not handed out again: a late run may still write to
it."""
ACTIVE_REQUEST_STATES = ("queued", "claimed")
RequestState = Literal["queued", "expired", "claimed", "lost", "done", "failed"]


def clean_request_topic(value: str) -> str:
    """The topic trimmed; one line of 1 to :data:`MAX_REQUEST_TOPIC` characters, no controls.

    :raises ValueError: With what is wrong, for a 422.
    """
    topic = value.strip()
    if not topic:
        raise ValueError("the topic is empty; say in a line what the post is about")
    if len(topic) > MAX_REQUEST_TOPIC:
        raise ValueError(f"keep the topic to {MAX_REQUEST_TOPIC} characters")
    if "\n" in topic or "\r" in topic:
        raise ValueError("keep the topic to one line")
    if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in topic):
        raise ValueError("the topic has a control character; retype it")
    return topic


def clean_optional_topic(value: str) -> str:
    """As :func:`clean_request_topic`, but empty stays empty: only an own post needs a topic."""
    return clean_request_topic(value) if value.strip() else ""


def clean_request_note(value: str) -> str:
    """The idea trimmed, with plain line breaks; line breaks are its only control characters.

    :raises ValueError: With what is wrong, for a 422.
    """
    note = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(note) > MAX_REQUEST_NOTE:
        raise ValueError(f"keep the idea to {MAX_REQUEST_NOTE:,} characters")
    if any(unicodedata.category(ch) == "Cc" and ch != "\n" for ch in note):
        raise ValueError("the idea has a control character, such as a tab; retype it")
    return note


def topic_from_note(note: str) -> str:
    """The topic of an idea sent without one: its first line with words, cut at a word under
    :data:`MAX_REQUEST_TOPIC` characters; empty when it has none."""
    for raw in note.split("\n"):
        # A topic takes no format characters (a zero-width space, a joined emoji's glue).
        kept = "".join(ch for ch in raw if unicodedata.category(ch) not in ("Cc", "Cf"))
        line = " ".join(kept.split())
        if not line:
            continue
        if len(line) <= MAX_REQUEST_TOPIC:
            return line
        head = line[: MAX_REQUEST_TOPIC - 1]
        return head if line[len(head)] == " " or " " not in head else head.rsplit(" ", 1)[0]
    return ""


RequestTopic = Annotated[str, AfterValidator(clean_request_topic)]
RequestNote = Annotated[str, AfterValidator(clean_request_note)]
OptionalTopic = Annotated[str, AfterValidator(clean_optional_topic)]
NO_TOPIC = "(no topic)"
"""How a request without a topic is written in the stored file, and only there: a server from
before 2026-12-21 refuses the whole file over an empty topic, so a rollback would lose the tab.
:func:`queue_request` refuses it as a typed topic, so it never means two things."""


PictureStyle = Literal["mix", "diagram", "animated", "sketch", "isometric", "illustration"]
PICTURE_STYLES = ("mix", "diagram", "animated", "sketch", "isometric", "illustration")
MAX_REFS = 3
"""Pasted pictures one request may carry."""
MAX_REFS_HELD = 12
REF_KEPT = timedelta(hours=24)
"""An unclaimed pasted picture goes after this; a claimed one goes with its request."""
FEW_PICTURES = {"animated": 2, "isometric": 4, "illustration": 2}
"""The most pictures one request may ask for, where it is under :data:`MAX_VISUALS`: an animated
or illustrated one costs the box the most, and each isometric one is another layout or object."""


def _known_style(value: object) -> object:
    """A stored style this server does not know (written by a newer one) reads as the default:
    refusing it would lose the whole file after a rollback."""
    return value if value in PICTURE_STYLES else "mix"


class Claim(BaseModel):
    """A piece of work the box takes once and reports on: a draft request or a check."""

    requested_at: datetime
    run: str | None = None
    """The token issued when the box claims it; what the box sends back must carry it."""
    claimed_at: datetime | None = None
    finished_at: datetime | None = None
    ok: bool | None = None
    error: str | None = Field(default=None, max_length=MAX_REQUEST_ERROR)


class DraftRequest(Claim):
    """One queued "Draft it for me" request; the slot id is its key in the state.

    The fields after ``pictures`` (2026-12-22) carry no limits here: the body checks them, and a
    limit that changes later must not make a stored file unreadable.
    """

    topic: OptionalTopic = ""
    """Reid's line: always there on an own post, sometimes on an expert post, else empty."""
    pictures: bool = False
    note: str = ""
    """Reid's whole idea; ``topic`` is then its first line."""
    refs: list[str] = Field(default_factory=list)
    """The pasted pictures that go with it: keys of :attr:`State.refs`."""
    picture_style: Annotated[PictureStyle, BeforeValidator(_known_style)] = "mix"
    picture_count: int = 5

    @field_validator("topic")
    @classmethod
    def _read_no_topic(cls, value: str) -> str:
        return "" if value == NO_TOPIC else value

    @field_serializer("topic")
    def _write_no_topic(self, value: str) -> str:
        return value or NO_TOPIC


class Asked(BaseModel):
    """What Reid last asked the box to write for a post (2026-12-22): the name "Your posts" lists
    it by. It lives as long as its post, the :class:`DraftRequest` only a day after it ended.

    No limits here, as in :class:`DraftRequest`.
    """

    at: datetime
    topic: str = ""
    """Cut to :data:`MAX_TOPIC`; empty for a post about its own tool or video."""
    anchor: str | None = None
    """The post's anchor when it was asked: a tool post that is for another tool by now was
    never asked for."""
    before: Asked | None = None
    """The ask this one replaced, put back when "Draft again" is cancelled; one step only."""


class RequestOptions(BaseModel):
    """What a "Draft it for me" body may add to its topic (2026-12-22)."""

    model_config = ConfigDict(extra="forbid")

    note: RequestNote = ""
    """The whole idea, line breaks and all; own and expert posts only."""
    refs: list[Annotated[str, Field(pattern=social_refs.REF_ID)]] = Field(
        default_factory=list, max_length=MAX_REFS
    )
    """Pasted pictures (``POST /social/ref-picture``), each used once."""
    picture_style: PictureStyle = "mix"
    picture_count: int | None = Field(default=None, ge=1, le=5)
    """None (an older screen) is the most the style allows."""

    @model_validator(mode="after")
    def _pictures_fit(self) -> Self:
        most = FEW_PICTURES.get(self.picture_style, MAX_VISUALS)
        if self.picture_count is not None and self.picture_count > most:
            raise ValueError(f"at most {most} pictures in the {self.picture_style} style")
        if len(set(self.refs)) != len(self.refs):
            raise ValueError("a pasted picture is named twice")
        return self

    def count(self) -> int:
        most = FEW_PICTURES.get(self.picture_style, MAX_VISUALS)
        return self.picture_count or most


class RefPicture(BaseModel):
    """One pasted picture; its id is its key in the state and its file's name."""

    at: datetime
    slot: str | None = None
    """The post whose request uses it; None until a request does."""


class CheckRequest(Claim):
    """One queued check of a post's saved text (2026-12-22); the slot id is its key."""

    text_hash: str = ""
    """The text the box was handed, set when it claims the check."""


class CheckResult(social_sources.Sourced):
    """What the last finished check of a post found; kept when a later check fails."""

    at: datetime
    text_hash: str
    hashtags: list[str] = Field(default_factory=list)


def request_state(req: Claim, now: datetime) -> RequestState:
    """Derived from the times, so a box that never answers still ends in expired or lost."""
    if req.finished_at is not None:
        return "done" if req.ok else "failed"
    if req.claimed_at is None:
        return "expired" if now - req.requested_at >= REQUEST_EXPIRES else "queued"
    return "lost" if now - req.claimed_at >= REQUEST_LOST else "claimed"


def _active(req: Claim | None, now: datetime) -> bool:
    return req is not None and request_state(req, now) in ACTIVE_REQUEST_STATES


def _request_active(state: State, slot_id: str, now: datetime) -> bool:
    """A "Draft it for me" request for the post is queued or being drafted."""
    return _active(state.draft_requests.get(slot_id), now)


def _asked(state: State, slot_id: str) -> DraftRequest | None:
    """The post's draft request, None when there is none or Reid took it back.

    What the daily run may draft from: a cancelled idea is kept for Try again only.
    """
    req = state.draft_requests.get(slot_id)
    return None if req is None or (not req.ok and req.error == CANCELLED) else req


def _ask(slot: Slot, req: DraftRequest, before: Asked | None = None) -> Asked:
    return Asked(
        at=req.requested_at, topic=req.topic[:MAX_TOPIC], anchor=slot.anchor, before=before
    )


def _request_ended(req: Claim) -> datetime:
    """When a request stops being active: past for a finished one, future for an active one."""
    if req.finished_at is not None:
        return req.finished_at
    if req.claimed_at is None:
        return req.requested_at + REQUEST_EXPIRES
    return req.claimed_at + REQUEST_LOST


# DBX Tracker (2026-12-05): a Databricks-topic upload that has aired gets a one-tap button that
# queues a submit to the Databricks MVP Content Tracker; the box's worker drains the queue
# (``social_relay.py dbx-take`` / ``dbx-finish``). No model run is involved.
DBX_CLAIM_EXPIRES = timedelta(minutes=15)
"""A claim with no finish after this goes back to queued, so a dead worker's item is retried."""
DBX_ATTENTION_DAYS = 14
"""Needs you asks about an aired video only this many days after it went public."""
MAX_DBX_TEXT = 300
MAX_DBX_LINK = 500
MAX_DBX_KNOWN = 200
DbxState = Literal["queued", "claimed", "done", "failed"]


class DbxEntry(BaseModel):
    """One video's tracker submit; the YouTube video id is its key in the state."""

    state: DbxState
    link: str = Field(default="", max_length=MAX_DBX_LINK)
    at: datetime
    error: str | None = Field(default=None, max_length=MAX_DBX_TEXT)
    confirm: str | None = Field(default=None, max_length=MAX_DBX_TEXT)
    run: str | None = None
    claimed_at: datetime | None = None


def dbx_state(entry: DbxEntry, now: datetime) -> DbxState:
    """The entry's state with an old claim read as queued again (:data:`DBX_CLAIM_EXPIRES`)."""
    if (
        entry.state == "claimed"
        and entry.claimed_at is not None
        and now - entry.claimed_at >= DBX_CLAIM_EXPIRES
    ):
        return "queued"
    return entry.state


VisualKind = Literal["diagram", "picture", "screenshot"]
VisualStyle = Literal["sketch"]


def _known_visual_style(value: object) -> object:
    """As :func:`_known_style`: a newer server's style never makes the file unreadable."""
    return value if value == "sketch" else None


VISUAL_KINDS_FOR = ("tool", "expert")
"""The post kinds that get made pictures; an upload post keeps its video's thumbnail."""
REQUEST_KINDS = ("own", "video", "short", "live", "tool", "expert")
"""The post kinds a "Draft it for me" request may be for: those the weekly run drafts, and own."""
TOPIC_KINDS = ("own", "expert")
"""The post kinds whose request may say what to write about: a topic or an idea."""
REQUEST_PICTURES_FOR = ("own", *VISUAL_KINDS_FOR)
"""The LinkedIn post kinds a "Draft it for me" request may make pictures for (2026-12-21)."""
MAX_VISUAL_LABEL = 60
MAX_VISUALS = 5
MAX_MOTION = 2
"""Animated GIFs one post may hold."""
CANDIDATE_ID = r"^c[1-5]$"
OWN_PICTURE = "c0"
"""The post's own picture (its video's thumbnail, its tool's image) among the choices, once Reid's
upload took its place (2026-12-23)."""
SHOWN_ID = r"^c[0-5]$"
DIAGRAM_URL = r"https://analyticendeavors\.com/diagram-tool\?d=[0-9a-f]{8,64}"


def _diagram_url(value: str | None) -> str | None:
    # fullmatch: a `$` anchor with re.match would let a trailing newline through.
    if value is not None and re.fullmatch(DIAGRAM_URL, value) is None:
        raise ValueError(
            "diagram_url must be https://analyticendeavors.com/diagram-tool?d=<8 to 64 hex>"
        )
    return value


DiagramUrl = Annotated[str | None, AfterValidator(_diagram_url)]
"""A picture's public Diagram Tool link. It is shown and copied for a post: nothing else fits."""


class MadeVisual(BaseModel):
    """One made picture: its rank is its place in :attr:`VisualSet.candidates`."""

    id: str = Field(pattern=CANDIDATE_ID)
    kind: VisualKind
    label: str = Field(min_length=1, max_length=MAX_VISUAL_LABEL)
    sha: str = Field(pattern=r"^[0-9a-f]{16}$")
    diagram_url: DiagramUrl = None
    motion: bool = False
    """An animated GIF is stored beside the still (2026-12-01)."""
    style: Annotated[VisualStyle | None, BeforeValidator(_known_visual_style)] = None
    """How it was drawn, when that is not the usual way of its kind (2026-12-22)."""


class VisualSet(BaseModel):
    """The made pictures of one post (2026-11-15), best first, and which one it shares."""

    candidates: list[MadeVisual] = Field(min_length=1, max_length=MAX_VISUALS)
    chosen: str = Field(pattern=r"^(c[1-5]|none)$")
    """A candidate id, or ``none`` for no picture at all (not even a tool's site card)."""
    own: bool = False
    """The pick is :data:`OWN_PICTURE`. ``chosen`` is ``none`` then, so a server from before this
    field still reads the file (2026-12-23)."""
    by: Literal["auto", "reid"] = "auto"
    at: datetime


class ShortMedia(BaseModel):
    """What the box knows about one Short's LinkedIn post (2026-11-29), keyed by its video id."""

    full_video_id: str | None = Field(default=None, pattern=VIDEO_ID)
    """The full episode's YouTube id, for the first comment's link."""
    li_file_name: str | None = Field(default=None, max_length=200, pattern=r"^[^/\\]+$")
    li_file_url: str | None = Field(default=None, pattern=SHAREPOINT_URL)
    full_file_name: str | None = Field(default=None, max_length=200, pattern=r"^[^/\\]+$")
    """The full episode's archived file (2026-12-04), for the post's Files list."""
    full_file_url: str | None = Field(default=None, pattern=SHAREPOINT_URL)
    at: datetime


class Posted(BaseModel):
    at: datetime
    url: str | None = Field(default=None, pattern=r"^https://\S{1,490}$")
    linkedin_urn: str | None = None
    via: Literal["manual", "api"] = "manual"


class State(BaseModel):
    version: int = 1
    uploads: dict[str, ChannelReading] = Field(
        default_factory=lambda: {ch: ChannelReading() for ch in CHANNELS}
    )
    tools: list[Tool] = Field(default_factory=default_tools)
    rules: Rules = Field(default_factory=Rules)
    slots: dict[str, Slot] = Field(default_factory=dict)
    drafts: dict[str, Draft] = Field(default_factory=dict)
    posted: dict[str, Posted] = Field(default_factory=dict)
    visuals: dict[str, VisualSet] = Field(default_factory=dict)
    """Made pictures per post (2026-11-15); the files live in :mod:`.social_made`."""
    best_streak: int = 0
    week_posted: dict[str, int] = Field(default_factory=dict)
    """LinkedIn posts marked posted per local ISO week, keyed by that week's Monday (kept 104
    weeks), so a streak outlives the 63 days the posted marks are kept."""
    start_at: datetime | None = None
    """When uploads were first posted: nothing earlier is planned or scored."""
    media: dict[str, ShortMedia] = Field(default_factory=dict)
    """Per Short (2026-11-29): the full episode's id and the archived LinkedIn file."""
    draft_requests: dict[str, DraftRequest] = Field(default_factory=dict)
    """Per own post (2026-12-04): its "Draft it for me" request, one at a time."""
    asked: dict[str, Asked] = Field(default_factory=dict)
    """Per post (2026-12-22): what Reid last asked for, kept as long as the post."""
    refs: dict[str, RefPicture] = Field(default_factory=dict)
    """Pasted pictures held (2026-12-22); the files live in :mod:`.social_refs`."""
    checks: dict[str, CheckRequest] = Field(default_factory=dict)
    """Per post (2026-12-22): the check of its text, one at a time, apart from the drafts."""
    check_results: dict[str, CheckResult] = Field(default_factory=dict)
    """Per post: what its last finished check found."""
    dbx: dict[str, DbxEntry] = Field(default_factory=dict)
    """Per YouTube video id (2026-12-05): its DBX Tracker submit. Never pruned with the slots:
    ``dbx-known`` seeds ids that are not listed, so a later read never asks about them."""
    week_deleted: dict[str, int] = Field(default_factory=dict)
    """Deleted LinkedIn posts that left a gap (:func:`delete`), per local ISO week of their due
    time, keyed by that week's Monday (2026-12-22): the weekly fill counts them."""
    retired: dict[str, datetime] = Field(default_factory=dict)
    """Deleted ``li-expert-*`` ids and when, kept :data:`RETIRED_KEPT`."""

    @model_validator(mode="after")
    def _first_asked(self) -> Self:
        """A file from before ``asked`` names its asks from the requests it still holds. Only
        then: later, a missing entry means there is no ask."""
        if "asked" not in self.model_fields_set:
            for sid in self.draft_requests:
                if sid in self.slots and (req := _asked(self, sid)) is not None:
                    self.asked[sid] = _ask(self.slots[sid], req)
        return self


# ── time helpers ──────────────────────────────────────────────────────────────────────────────


def utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _zone(rules: Rules) -> ZoneInfo:
    return ZoneInfo(rules.tz)


def _local_at(day: date, rules: Rules) -> datetime:
    """*day* at ``alarm_hhmm`` on the wall clock of ``rules.tz``, as UTC."""
    hour, minute = (int(part) for part in rules.alarm_hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=_zone(rules)).astimezone(
        UTC
    )


def _local_date(moment: datetime, rules: Rules) -> date:
    return moment.astimezone(_zone(rules)).date()


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _week_key(monday: date) -> str:
    iso = monday.isocalendar()
    return f"{iso.year}w{iso.week:02d}"


def _week_start(monday: date, rules: Rules) -> datetime:
    return datetime(monday.year, monday.month, monday.day, tzinfo=_zone(rules)).astimezone(UTC)


def _week_of(moment: datetime, rules: Rules) -> date:
    """The Monday (local date) of the ISO week *moment* falls in."""
    return _monday(_local_date(moment, rules))


# ── planning ──────────────────────────────────────────────────────────────────────────────────


def _anchor_item(state: State, slot: Slot) -> Item | None:
    if slot.channel is None or slot.anchor is None:
        return None
    for item in state.uploads.get(slot.channel, ChannelReading()).items:
        if item.video_id == slot.anchor:
            return item
    return None


def _upload_slots(state: State, now: datetime) -> dict[str, Slot]:
    """The slots the stored uploads and the rules call for, by id."""
    if state.start_at is None:
        return {}
    rules = state.rules
    # A moved Short's post is due after its upload: it stays wanted until it leaves the history.
    # One day more, because a week with the autumn clock change is an hour longer.
    lo = now - timedelta(days=HISTORY_DAYS + SPREAD_DAYS + 1)
    hi = now + timedelta(days=HORIZON_DAYS)
    if state.start_at is not None:
        lo = max(lo, state.start_at)
    wanted: dict[str, Slot] = {}
    for channel in CHANNELS:
        for item in state.uploads.get(channel, ChannelReading()).items:
            when = item.public_at
            if when is None:
                continue
            if item.kind == "long":
                if rules.video_li:
                    sid = f"li-video-{channel}-{item.video_id}"
                    wanted[sid] = Slot(
                        id=sid, kind="video", platform="linkedin", channel=channel,
                        anchor=item.video_id, due=when,
                    )  # fmt: skip
                if rules.video_community:
                    sid = f"yc-video-{channel}-{item.video_id}"
                    wanted[sid] = Slot(
                        id=sid, kind="video", platform="yt_community", channel=channel,
                        anchor=item.video_id, due=when,
                    )  # fmt: skip
            elif item.kind == "short":
                if rules.short_li:
                    sid = f"li-short-{channel}-{item.video_id}"
                    wanted[sid] = Slot(
                        id=sid, kind="short", platform="linkedin", channel=channel,
                        anchor=item.video_id, due=when, skippable=True,
                    )  # fmt: skip
            elif rules.live_li:
                before = _local_date(when, rules) - timedelta(days=1)
                sid = f"li-live-{channel}-{item.video_id}"
                wanted[sid] = Slot(
                    id=sid, kind="live", platform="linkedin", channel=channel,
                    anchor=item.video_id, due=_local_at(before, rules),
                )  # fmt: skip
    return {sid: slot for sid, slot in wanted.items() if lo <= slot.due <= hi}


def _is_upload_slot(slot: Slot) -> bool:
    """A slot the uploads plan. A post Reid added that promotes a video (``manual``) is not:
    the planner never moves or drops it, and the score counts only the planned ones."""
    return slot.kind in ("video", "short", "live") and not slot.manual


def _frozen(state: State, slot: Slot, now: datetime) -> bool:
    """The planner leaves the slot as it is. One with a draft request on its way counts: moved or
    given another tool meanwhile, it would get the text the box wrote for the old one."""
    return (
        slot.state != "planned"
        or slot.id in state.drafts
        or slot.rescheduled
        or _request_active(state, slot.id, now)
    )


def _settled(slot: Slot, planned: datetime, rules: Rules, now: datetime) -> bool:
    """The daily limit moved the slot, and its *planned* time or its new one has passed: it
    keeps its day. Reset, it would turn late, or a late post would move."""
    return (
        slot.spread_from is not None
        and _local_date(slot.spread_from, rules) == _local_date(planned, rules)
        and min(planned, slot.due) <= now
    )


def _last_use(state: State, tool_id: str, before: datetime) -> datetime | None:
    """When the tool last had a tool post: a posted one by its mark, a planned one by its date
    when that date is earlier than the slot being filled (so one planning pass rotates)."""
    latest: datetime | None = None
    for slot in state.slots.values():
        if slot.kind != "tool" or slot.anchor != tool_id or slot.state == "skipped":
            continue
        record = state.posted.get(slot.id)
        if record is not None:
            when = record.at
        elif slot.due < before:
            when = slot.due
        else:
            continue
        if latest is None or when > latest:
            latest = when
    return latest


def _pick_tool(state: State, due: datetime) -> str | None:
    active = [tool for tool in state.tools if tool.active]
    if not active:
        return None
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    ranked = sorted(
        enumerate(active), key=lambda pair: (_last_use(state, pair[1].id, due) or epoch, pair[0])
    )
    return ranked[0][1].id


def _weeks_ahead(now: datetime, rules: Rules) -> list[date]:
    """Mondays from this week through the horizon."""
    first = _week_of(now, rules)
    last = _week_of(now + timedelta(days=HORIZON_DAYS), rules)
    out, cur = [], first
    while cur <= last:
        out.append(cur)
        cur += timedelta(days=7)
    return out


def _since_start(state: State, due: datetime) -> bool:
    """Nothing is planned due before the first YouTube read, to the minute."""
    return state.start_at is None or due >= state.start_at


def _expert_n(slot_id: str) -> int | None:
    """The trailing number of ``li-expert-<week>-<n>``."""
    tail = slot_id.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _free_expert_n(state: State, key: str, start: int) -> int:
    n = start
    while (sid := f"li-expert-{key}-{n}") in state.slots or sid in state.retired:
        n += 1
    return n


def _week_li(state: State, monday: date) -> list[Slot]:
    """Every LinkedIn slot in the week, skipped ones too: a skip ends that obligation. Not one
    :func:`plan` skipped by itself, so the week still gets its filler."""
    rules = state.rules
    return [
        slot
        for slot in state.slots.values()
        if slot.platform == "linkedin"
        and not slot.auto_skipped
        and _week_of(slot.due, rules) == monday
    ]


def _hidden(state: State, slot: Slot) -> bool:
    """The stored list of the slot's channel names its video as private and unscheduled."""
    reading = state.uploads.get(slot.channel) if slot.channel else None
    return reading is not None and slot.anchor in reading.hidden


def _went_private(state: State, slot: Slot, now: datetime) -> bool:
    """:func:`_hidden`, by a good reading no older than :data:`STALE_HOURS`: an old list can
    come up again when a check ends or the other channel is read."""
    reading = state.uploads.get(slot.channel) if slot.channel else None
    return (
        reading is not None
        and reading.ok
        and reading.read_at is not None
        and now - reading.read_at <= timedelta(hours=STALE_HOURS)
        and _hidden(state, slot)
    )


def plan(state: State, now: datetime) -> State:
    """The state with its slots planned from the uploads and rules; idempotent.

    Never changes or deletes a slot that is posted or skipped, has a draft or a draft request on
    its way, or was rescheduled; only the daily limit moves a drafted Short (:func:`_spread`),
    and a postponed video or Short takes its planned post along.
    A planned slot with no draft whose source upload is gone is deleted; with a draft it stays
    and is marked ``orphan``. Slots due more than 63 days ago go, with their drafts and marks.
    One of those kept posts whose video went private is skipped with its text
    (``auto_skipped``), the one skip this takes back: when the video is wanted again.
    ``best_streak`` is raised here too, so every save keeps it.
    """
    state = state.model_copy(deep=True)
    rules = state.rules
    today = _local_date(now, rules)
    state.retired = {k: at for k, at in state.retired.items() if now - at < RETIRED_KEPT}

    fresh: set[str] = set()
    """The slots on their planned day in this run: the next run puts them there again."""

    # A post skipped because its video went private is planned again once the video is back,
    # and never due before its planned day.
    wanted = _upload_slots(state, now)
    for sid, slot in state.slots.items():
        if not slot.auto_skipped or sid not in wanted:
            continue
        slot.state, slot.auto_skipped, slot.orphan = "planned", False, False
        if slot.due < wanted[sid].due:
            slot.due, slot.spread_from = wanted[sid].due, None

    # A video or Short postponed past its post's due time takes the post with it, drafted,
    # rescheduled or moved by the daily limit: the post never comes before the video is public.
    # A livestream's post announces it, so it is due before by design.
    for slot in state.slots.values():
        if slot.kind == "live" or not _is_upload_slot(slot) or slot.state != "planned":
            continue
        item = _anchor_item(state, slot)
        if item is not None and item.public_at is not None and slot.due < item.public_at:
            slot.due, slot.spread_from = item.public_at, None

    # 1. Upload-based slots.
    for sid, slot in list(state.slots.items()):
        if not _is_upload_slot(slot) or slot.state != "planned":
            continue
        if sid in wanted:
            if not _frozen(state, slot, now):
                slot.skippable, slot.orphan = wanted[sid].skippable, False
                if not _settled(slot, wanted[sid].due, rules, now):
                    slot.due, slot.spread_from = wanted[sid].due, None
                    fresh.add(sid)
            elif not slot.rescheduled:
                slot.orphan = False
        elif _frozen(state, slot, now):
            if (
                _went_private(state, slot, now)
                and not slot.keep_open
                and not _request_active(state, sid, now)
                and not _active(state.checks.get(sid), now)
            ):
                slot.state, slot.auto_skipped = "skipped", True
            elif sid in state.drafts and not slot.rescheduled:
                slot.orphan = True
        else:
            del state.slots[sid]
    for sid, slot in wanted.items():
        if sid not in state.slots:
            state.slots[sid] = slot
            fresh.add(sid)

    # 2. Weekly tool and expert slots, oldest week first so the rotation sees earlier picks.
    floor = today
    if state.start_at is not None:
        floor = max(floor, _local_date(state.start_at, rules))
    cadence = max(1, round(rules.tool_every_days / 7))
    # Until a channel has read ok (start_at is None) nothing is planned at all.
    weeks = _weeks_ahead(now, rules) if state.start_at is not None else []
    for monday in weeks:
        key = _week_key(monday)
        # Unfrozen future slots follow the current rules (frozen ones never change).
        for sid, slot in list(state.slots.items()):
            if slot.kind not in ("tool", "expert") or slot.manual or _frozen(state, slot, now):
                continue
            if _week_of(slot.due, rules) != monday or _local_date(slot.due, rules) < today:
                continue
            if slot.kind == "tool":
                if sid != f"li-tool-{key}" or ((monday - FIXED_MONDAY).days // 7) % cadence:
                    del state.slots[sid]
                continue
            n = _expert_n(sid)
            if n is None or n > rules.expert_per_week:
                if not is_late(slot, now):  # a late fill post stays, and counts toward the week
                    del state.slots[sid]
                continue
            moved = monday + timedelta(days=rules.expert_weekday)
            planned = _local_at(moved, rules)
            if moved >= today and not _settled(slot, planned, rules, now):
                slot.due, slot.spread_from = planned, None
                fresh.add(sid)
        if ((monday - FIXED_MONDAY).days // 7) % cadence == 0:
            sid = f"li-tool-{key}"
            friday = monday + timedelta(days=4)
            due = _local_at(friday, rules)
            existing = state.slots.get(sid)
            if existing is not None and not _frozen(state, existing, now) and friday >= today:
                if not _settled(existing, due, rules, now):
                    existing.due, existing.spread_from = due, None
                    fresh.add(sid)
                active = {tool.id for tool in state.tools if tool.active}
                if existing.anchor not in active:
                    del state.slots[sid]
            if (
                sid not in state.slots
                and friday >= floor
                and _since_start(state, due)
                and (tool_id := _pick_tool(state, due))
            ):
                state.slots[sid] = Slot(
                    id=sid, kind="tool", platform="linkedin", anchor=tool_id, due=due
                )
                fresh.add(sid)
        expert_day = monday + timedelta(days=rules.expert_weekday)
        for n in range(1, rules.expert_per_week + 1):
            sid = f"li-expert-{key}-{n}"
            if (
                sid not in state.slots
                and sid not in state.retired
                and expert_day >= floor
                and _since_start(state, _local_at(expert_day, rules))
            ):
                state.slots[sid] = Slot(
                    id=sid, kind="expert", platform="linkedin", due=_local_at(expert_day, rules)
                )  # fmt: skip
                fresh.add(sid)

    # 3. The daily limit, then the weekly fill on the days with room.
    _spread(state, now, fresh)
    for monday in weeks:
        _fill_week(state, monday, floor)

    # 4. History.
    cutoff = now - timedelta(days=HISTORY_DAYS)
    for sid, slot in list(state.slots.items()):
        if slot.due < cutoff:
            del state.slots[sid]
    for table in (
        state.drafts,
        state.posted,
        state.visuals,
        state.draft_requests,
        state.asked,
        state.checks,
        state.check_results,
    ):
        for sid in [sid for sid in table if sid not in state.slots]:
            del table[sid]
    for sid in [k for k, ask in state.asked.items() if ask.anchor != state.slots[k].anchor]:
        del state.asked[sid]
    for claims in (state.draft_requests, state.checks):
        for sid in [k for k, c in claims.items() if now - _request_ended(c) >= REQUEST_KEPT]:
            del claims[sid]
    for ref, held in list(state.refs.items()):
        if held.slot is None:
            stays = now - held.at < REF_KEPT
        else:
            owner = state.draft_requests.get(held.slot)
            stays = owner is not None and ref in owner.refs
        if not stays:
            del state.refs[ref]

    # A record goes only when its Short is gone from the uploads AND it is older than the
    # history window: an upload can drop out of one reading, and its file link must outlive that.
    live_ids = {item.video_id for reading in state.uploads.values() for item in reading.items}
    for vid, media in list(state.media.items()):
        if vid not in live_ids and media.at < cutoff:
            del state.media[vid]

    oldest = (_week_of(now, rules) - timedelta(weeks=WEEKS_KEPT)).isoformat()
    state.week_posted = {k: v for k, v in state.week_posted.items() if k >= oldest and v > 0}
    history = _week_of(cutoff, rules).isoformat()
    state.week_deleted = {k: v for k, v in state.week_deleted.items() if k >= history}
    state.best_streak = max(state.best_streak, score(state, now)["streak"])
    return state


def _per_day(state: State) -> Counter[date]:
    """The posts Reid makes by hand on each local day, both platforms, posted ones too."""
    return Counter(
        _local_date(slot.due, state.rules)
        for slot in state.slots.values()
        if slot.state != "skipped"
    )


def _spreadable(state: State, slot: Slot, now: datetime) -> bool:
    """The daily limit may move the slot. A drafted Short's text holds on any day; a drafted
    expert or tool post stays where it is."""
    return (
        slot.kind in SPREAD_ORDER
        and slot.state == "planned"
        and slot.due > now
        and not slot.manual
        and not slot.rescheduled
        and not _request_active(state, slot.id, now)
        and (slot.kind == "short" or slot.id not in state.drafts)
    )


def _spread_times(state: State, slot: Slot, now: datetime) -> list[datetime]:
    """When the slot may be due instead, soonest first: its own time of day on a weekday still
    ahead. A Short's within :data:`SPREAD_DAYS` after it goes public; another's in its own week,
    which its id names."""
    rules = state.rules
    if slot.kind == "short":
        item = _anchor_item(state, slot)
        public = item.public_at if item is not None else None
        first = _local_date(public or slot.spread_from or slot.due, rules) + timedelta(days=1)
    else:
        first = _week_of(slot.due, rules)
    clock = slot.due.astimezone(_zone(rules)).time().replace(fold=0)
    days = (first + timedelta(days=n) for n in range(SPREAD_DAYS))
    times = [
        datetime.combine(day, clock, tzinfo=_zone(rules)).astimezone(UTC)
        for day in days
        if day.weekday() < 5
    ]
    return [when for when in times if when > now]


def _give_away(
    state: State, now: datetime, slots: list[Slot], waiting: Sequence[Slot] = ()
) -> bool:
    """Move *slots* off the days over the limit, each to its day with the fewest posts that has
    room, the soonest on a tie; whether one moved. *waiting* leave their day later, so they do
    not count against it here."""
    rules = state.rules
    limit = rules.max_per_day
    count = _per_day(state)
    leaving = Counter(_local_date(slot.due, rules) for slot in waiting)
    # Stable sorts: by kind, and within a kind the last post of the day goes first.
    order = sorted(slots, key=lambda s: (s.due, s.id), reverse=True)
    order.sort(key=lambda s: SPREAD_ORDER[s.kind])
    moved = False
    for day in sorted(count):
        for slot in [s for s in order if _local_date(s.due, rules) == day]:
            if count[day] - leaving[day] <= limit:
                break
            room = [
                when
                for when in _spread_times(state, slot, now)
                if count[_local_date(when, rules)] < limit
            ]
            if not room:
                continue
            due = min(room, key=lambda when: count[_local_date(when, rules)])
            slot.spread_from, slot.due = slot.spread_from or slot.due, due
            count[day] -= 1
            count[_local_date(due, rules)] += 1
            moved = True
    return moved


def _spread(state: State, now: datetime, fresh: set[str]) -> None:
    """Move posts off the days that hold more than ``max_per_day`` (2026-12-24).

    Shorts go first, then expert, then tool posts. What nothing here may move stays, also over
    the limit (:func:`_spreadable`).

    Running it again changes nothing, though the *fresh* slots start from their planned day
    each time and the others (a drafted Short, a settled slot) from where the last run left
    them. The others move only for what the fresh ones cannot solve, and each time one does the
    fresh ones are placed again around it. That ends: a day is left only while it is over the
    limit, so it never has room for a post to come back.
    """
    if state.rules.max_per_day == 0:
        return
    movable = [slot for slot in state.slots.values() if _spreadable(state, slot, now)]
    ours = [slot for slot in movable if slot.id in fresh]
    kept = [slot for slot in movable if slot.id not in fresh]
    planned = [slot.due for slot in ours]
    while True:
        for slot, due in zip(ours, planned, strict=True):
            slot.due, slot.spread_from = due, None
        # A drafted Short still goes before an expert or tool post, but after a fresh Short.
        _give_away(
            state,
            now,
            [slot for slot in kept if slot.kind == "short"],
            waiting=[slot for slot in ours if slot.kind == "short"],
        )
        _give_away(state, now, ours)
        if not _give_away(state, now, kept):
            return


def _fill_week(state: State, monday: date, today: date) -> None:
    """Add expert slots until the week's LinkedIn posts, the deleted ones counted, reach the
    target. A day at the daily limit takes none."""
    rules = state.rules
    key = _week_key(monday)
    gone = state.week_deleted.get(monday.isoformat(), 0)
    for weekday in FILL_WEEKDAYS:
        if len(_week_li(state, monday)) + gone >= rules.li_weekly_target:
            return
        day = monday + timedelta(days=weekday)
        if day < today:
            continue
        busy = {_local_date(slot.due, rules) for slot in _week_li(state, monday)}
        if day in busy or not _since_start(state, _local_at(day, rules)):
            continue
        if 0 < rules.max_per_day <= _per_day(state)[day]:
            continue
        n = _free_expert_n(state, key, rules.expert_per_week + 1)
        sid = f"li-expert-{key}-{n}"
        state.slots[sid] = Slot(
            id=sid, kind="expert", platform="linkedin", due=_local_at(day, rules)
        )  # fmt: skip


# ── score ─────────────────────────────────────────────────────────────────────────────────────


def _li_posted_in_week(state: State, monday: date) -> int:
    """LinkedIn posts marked posted in the week: the larger of the kept marks and the stored
    count, which outlives the marks (they go after 63 days)."""
    rules = state.rules
    start = _week_start(monday, rules)
    end = _week_start(monday + timedelta(days=7), rules)
    marked = sum(
        1
        for slot in state.slots.values()
        if slot.platform == "linkedin"
        and slot.state == "posted"
        and (record := state.posted.get(slot.id)) is not None
        and start <= record.at < end
    )
    return max(marked, state.week_posted.get(monday.isoformat(), 0))


def _slot_done_window(slot: Slot, rules: Rules) -> datetime:
    return slot.due + timedelta(days=rules.short_li_days) if slot.kind == "short" else slot.due


def score(state: State, now: datetime) -> dict[str, Any]:
    """The numbers the card shows; the meanings are in ``docs/features/admin-center.md``."""
    rules = state.rules
    target = rules.li_weekly_target
    monday = _week_of(now, rules)
    day_number = now.astimezone(_zone(rules)).isoweekday()
    week_posted = _li_posted_in_week(state, monday)
    on_pace = week_posted >= math.floor(target * day_number / 7)

    promoted = missed = 0
    lo = now - timedelta(days=30)
    for channel in CHANNELS:
        for item in state.uploads.get(channel, ChannelReading()).items:
            if item.public_at is None or not lo <= item.public_at <= now:
                continue
            mine = [
                slot
                for slot in state.slots.values()
                if slot.channel == channel
                and slot.anchor == item.video_id
                and _is_upload_slot(slot)
            ]
            if not mine:
                continue
            finished = all(slot.state != "planned" for slot in mine)
            if not finished and not all(_slot_done_window(s, rules) <= now for s in mine):
                continue
            if finished:
                promoted += 1
            else:
                missed += 1
    denominator = promoted + missed

    first_monday = _week_of(state.start_at, rules) if state.start_at is not None else None
    streak, cursor = 0, monday - timedelta(days=7)
    for _ in range(WEEKS_KEPT):
        if (
            state.start_at is not None
            and _week_start(cursor + timedelta(days=7), rules) <= state.start_at
        ):
            break  # a week wholly before the start neither counts nor breaks
        if cursor == first_monday:
            break  # the first week is a partial one: it neither counts nor breaks
        if _li_posted_in_week(state, cursor) < target or target == 0:
            break
        streak += 1
        cursor -= timedelta(days=7)
    first_week = first_monday == monday
    if target > 0 and week_posted >= target and not first_week:
        streak += 1

    recent = [
        (state.slots[sid], record)
        for sid, record in state.posted.items()
        if sid in state.slots and record.at >= now - timedelta(days=30)
    ]
    on_time = sum(1 for slot, record in recent if record.at - slot.due <= timedelta(hours=24))
    community = [
        slot
        for slot in state.slots.values()
        if slot.platform == "yt_community" and lo <= slot.due <= now
    ]
    weeks = []
    for back in range(7, -1, -1):
        week = monday - timedelta(days=7 * back)
        row: dict[str, Any] = {
            "week": _week_key(week),
            "start": week.isoformat(),
            "posted": _li_posted_in_week(state, week),
        }
        if state.start_at is not None:
            if _week_start(week + timedelta(days=7), rules) <= state.start_at:
                row["state"] = "before_start"
            elif week == first_monday:
                row["state"] = "first"
        weeks.append(row)
    return {
        "week_posted": week_posted,
        "week_target": target,
        "on_pace": on_pace,
        "promoted": promoted,
        "promoted_of": denominator,
        "missed": missed,
        "streak": streak,
        "best_streak": max(state.best_streak, streak),
        "on_time_pct": round(100 * on_time / len(recent)) if recent else None,
        "on_time_of": len(recent),
        "community_30d": {
            "posted": sum(1 for slot in community if slot.state == "posted"),
            "total": len(community),
        },
        "weeks": weeks,
        "first_week": first_week,
        **_scorecard(state, now),
    }


def _scorecard(state: State, now: datetime) -> dict[str, Any]:
    """The Scorecard tab's lists: went public without a post, tool rotation, upload pace."""
    rules = state.rules
    lo = now - timedelta(days=30)
    missed_rows: list[tuple[datetime, Slot]] = []
    for slot in state.slots.values():
        if not _is_upload_slot(slot) or slot.state != "planned":
            continue
        item = _anchor_item(state, slot)
        # A livestream's slot is its announcement the day before; the upload's own
        # public_at says when it went public, so nothing is missed before that.
        public = item.public_at if item is not None and item.public_at is not None else slot.due
        window = public + timedelta(days=rules.short_li_days) if slot.kind == "short" else public
        if slot.spread_from is not None:  # moved: not missed before its new day
            window = max(window, _slot_done_window(slot, rules))
        if lo <= public <= now and window <= now:
            missed_rows.append((public, slot))
    missed_rows.sort(key=lambda row: row[0], reverse=True)
    unposted = []
    for public, slot in missed_rows[:SCORECARD_ROWS]:
        item = _anchor_item(state, slot)
        unposted.append(
            {
                "id": slot.id,
                "kind": slot.kind,
                "platform": slot.platform,
                "channel": slot.channel,
                "title": (item.title[:80] if item is not None else None),
                "due": _iso(public),
            }
        )
    rotation = []
    for tool in state.tools:
        if not tool.active:
            continue
        last: datetime | None = None
        nxt: Slot | None = None
        for slot in state.slots.values():
            if slot.kind != "tool" or slot.anchor != tool.id:
                continue
            record = state.posted.get(slot.id)
            if record is not None and (last is None or record.at > last):
                last = record.at
            if slot.state == "planned" and (nxt is None or slot.due < nxt.due):
                nxt = slot
        rotation.append(
            {
                "id": tool.id,
                "name": tool.name,
                "last": _iso(last) if last is not None else None,
                "next": _iso(nxt.due) if nxt is not None else None,
            }
        )
    horizon = now + timedelta(days=14)
    pace: dict[str, dict[str, int]] = {}
    for channel in CHANNELS:
        counts = {"long": 0, "short": 0, "live": 0}
        for item in state.uploads.get(channel, ChannelReading()).items:
            if item.public_at is not None and now <= item.public_at <= horizon:
                counts[item.kind] += 1
        pace[channel] = counts
    return {
        "unposted": unposted,
        "unposted_total": len(missed_rows),
        "rotation": rotation,
        "pace": pace,
    }


# ── gaps ──────────────────────────────────────────────────────────────────────────────────────


def gaps(state: State, now: datetime) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    horizon = now + timedelta(days=state.rules.gap_days)
    for channel in CHANNELS:
        reading = state.uploads.get(channel, ChannelReading())
        if reading.read_at is None:
            out[channel] = {
                "read_failed": False,
                "error": None,
                "stale": False,
                "upload_gap": False,
            }
            continue
        coming = any(
            item.public_at is not None and now < item.public_at <= horizon
            for item in reading.items
        )
        out[channel] = {
            "read_failed": not reading.ok,
            "error": reading.error if not reading.ok else None,
            "stale": now - reading.read_at > timedelta(hours=STALE_HOURS),
            "upload_gap": reading.ok and not coming,
        }
    return out


# ── the page ──────────────────────────────────────────────────────────────────────────────────


def channel_ids() -> dict[str, str]:
    """The channels' YouTube ids from :data:`CHANNEL_IDS_ENV` (a JSON object); ``{}`` when unset
    or bad. A channel with no id is left out, and every reader copes with that."""
    try:
        given = json.loads(os.environ.get(CHANNEL_IDS_ENV) or "{}")
    except ValueError:
        return {}
    if not isinstance(given, dict):
        return {}
    return {
        channel: value.strip()
        for channel in CHANNELS
        if isinstance(value := given.get(channel), str) and value.strip()
    }


def channel_names() -> dict[str, str]:
    """The channel names for starter text: the env override over the defaults, per channel."""
    names = dict(DEFAULT_CHANNEL_NAMES)
    try:
        given = json.loads(os.environ.get(CHANNEL_NAMES_ENV) or "{}")
    except ValueError:
        return names
    if isinstance(given, dict):
        for channel in CHANNELS:
            value = given.get(channel)
            if isinstance(value, str) and 0 < len(value.strip()) <= 60:
                names[channel] = value.strip()
    return names


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _public_now(item: Item, now: datetime) -> bool:
    """Whether viewers can see *item* now: public, or scheduled to go public already."""
    return item.privacy == "public" or (item.public_at is not None and item.public_at <= now)


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def collab_match(rules: Rules, slot: Slot, item: Item | None) -> str | None:
    """The reminder word (as stored) a LinkedIn video post's live title holds, else ``None``;
    off while no collaborator page is set (see :func:`title_word`)."""
    return title_word(rules, slot, item) if rules.collab_page else None


def title_word(rules: Rules, slot: Slot, item: Item | None) -> str | None:
    """The title word (as stored) a LinkedIn video post's live title holds, else ``None``.

    Only LinkedIn video, Short and livestream posts match. Both sides are NFKC-folded and a
    word matches on word boundaries, so "widget's" holds "widget" and "widgets" does not. A
    settings word is data: each part goes through :func:`re.escape`.
    """
    if (
        not rules.collab_words
        or slot.platform != "linkedin"
        or slot.kind not in ("video", "short", "live")
        or item is None
    ):
        return None
    title = _norm(item.title)
    for word in rules.collab_words:
        parts = [re.escape(part) for part in _norm(word).split()]
        if not parts:
            continue
        pattern = r"(?<![0-9a-z])" + r"\s+".join(parts) + r"(?![0-9a-z])"
        if re.search(pattern, title):
            return word
    return None


def dbx_live(item: Item, now: datetime) -> bool:
    """Whether *item* has aired: public with a real length, not a livestream still to come or
    running, and its public time passed. A scheduled placeholder (duration 0) never is."""
    return (
        item.privacy == "public"
        and (item.duration_s or 0) > 0
        and item.live_state == "none"
        and item.public_at is not None
        and item.public_at <= now
    )


def dbx_match(state: State, slot: Slot, item: Item | None) -> bool:
    """A LinkedIn video, Short or livestream post of a channel whose title holds a title word
    (the collaborator rule's words, with no page needed). No words means the feature is off."""
    return slot.channel in CHANNELS and title_word(state.rules, slot, item) is not None


def dbx_link(state: State, item: Item) -> str:
    """What the tracker gets: the video's LinkedIn post when one is marked posted with its
    LinkedIn link, else the YouTube link."""
    for slot in sorted(state.slots.values(), key=lambda s: s.id):
        if slot.platform != "linkedin" or slot.anchor != item.video_id:
            continue
        record = state.posted.get(slot.id)
        if record is not None and (record.url or "").startswith("https://www.linkedin.com/"):
            return record.url or ""
    if item.kind == "short":
        return f"https://youtube.com/shorts/{item.video_id}"
    return f"https://youtu.be/{item.video_id}"


def _dbx_row(state: State, slot: Slot, item: Item | None, now: datetime) -> dict[str, Any] | None:
    if item is None or not dbx_match(state, slot, item):
        return None
    entry = state.dbx.get(item.video_id)
    shown = "none" if entry is None else dbx_state(entry, now)
    if shown == "claimed":
        shown = "queued"
    # Once queued the stored link is what goes (or went); before that, what the rule sends now.
    stored = entry.link if entry is not None and shown in ("queued", "done") else ""
    row: dict[str, Any] = {
        "live": dbx_live(item, now),
        "state": shown,
        "link": stored or dbx_link(state, item),
    }
    if entry is not None and shown == "failed" and entry.error:
        row["error"] = entry.error
    return row


def _collab_row(state: State, slot: Slot, item: Item | None) -> dict[str, Any] | None:
    word = collab_match(state.rules, slot, item)
    if word is None:
        return None
    return {"page": state.rules.collab_page, "short": slot.kind == "short", "word": word}


def _deletable(slot: Slot) -> bool:
    """A post Reid added himself that is not marked posted; the plan's own are only skipped."""
    return slot.manual and slot.state != "posted"


def _li_short(slot: Slot) -> bool:
    return slot.kind == "short" and slot.platform == "linkedin"


def _slot_row(state: State, slot: Slot, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    item = _anchor_item(state, slot)
    tool = (
        next((t for t in state.tools if t.id == slot.anchor), None)
        if slot.kind == "tool"
        else None
    )
    draft = state.drafts.get(slot.id)
    record = state.posted.get(slot.id)
    row: dict[str, Any] = {
        "id": slot.id,
        "kind": slot.kind,
        "platform": slot.platform,
        "channel": slot.channel,
        "anchor": slot.anchor,
        "due": _iso(slot.due),
        "skippable": slot.skippable,
        "state": slot.state,
        "rescheduled": slot.rescheduled,
        "orphan": slot.orphan,
        "deletable": _deletable(slot),
        "draft_error": slot.draft_error,
        "title": item.title if item is not None else None,
        "tool": tool.name if tool is not None else None,
        # The link the starter text carries: the upload's, rebuilt from its id, or the tool's.
        "url": (
            item.with_url().url if item is not None else tool.url if tool is not None else None
        ),
        "has_draft": draft is not None,
        "draft_preview": draft.text[:PREVIEW] if draft is not None else None,
        "topic": draft.topic if draft is not None else None,
        "draft_by": draft.by if draft is not None else None,
        "posted": (
            {"at": _iso(record.at), "url": record.url, "via": record.via}
            if record is not None
            else None
        ),
    }
    own = _own_picture(state, slot, now)
    if own is not None:
        row["visual"] = own
    elif item is not None:
        row["visual_note"] = "The thumbnail shows once the video is public."
    made = state.visuals.get(slot.id)
    if made is not None:
        # Made pictures (2026-11-15) replace a tool's site card; the card lists them best
        # first for the picker, and `visual` follows the choice.
        row["visuals"] = [
            {"id": c.id, "kind": c.kind, "label": c.label, "key": c.sha}
            | ({"diagram_url": c.diagram_url} if c.diagram_url else {})
            | ({"motion": True} if c.motion else {})
            | ({"style": c.style} if c.style else {})
            for c in made.candidates
        ]
        if own is not None and _only_upload(made):
            label = "The video's own picture" if item is not None else "The tool's picture"
            row["visuals"].append(
                {"id": OWN_PICTURE, "kind": "picture", "label": label, "key": own["key"]}
            )
        row["visual_choice"] = OWN_PICTURE if made.own else made.chosen
        row["visual_choice_by"] = made.by
        chosen = next((v for v in row["visuals"] if v["id"] == row["visual_choice"]), None)
        row.pop("visual", None)
        if chosen is not None:
            row["visual"] = {"kind": "made", "key": f"{chosen['id']}:{chosen['key']}"}
        elif not made.own:
            row["visual_note"] = "No picture: you picked none."
    collab = _collab_row(state, slot, item)
    if collab is not None:
        row["collab"] = collab
        if collab["short"]:
            # The LinkedIn post carries the video file, not the thumbnail (2026-11-29).
            row["visual_label"] = "video_file"
    dbx = _dbx_row(state, slot, item, now)
    if dbx is not None:
        row["dbx"] = dbx
    req = state.draft_requests.get(slot.id)
    row["draft_request"] = (
        {
            "state": request_state(req, now),
            "topic": req.topic,
            "pictures": req.pictures,
            "requested_at": _iso(req.requested_at),
            "claimed_at": _iso(req.claimed_at) if req.claimed_at else None,
            "error": req.error,
            "note": req.note,
            "picture_style": req.picture_style,
            "picture_count": req.picture_count,
            # How many are still here: those Try again would send once more.
            "refs": len(_refs_left(state, slot.id, now)),
        }
        if req is not None
        else None
    )
    ask = state.asked.get(slot.id)
    row["asked"] = {"at": _iso(ask.at), "topic": ask.topic} if ask is not None else None
    if draft is not None:
        # A fingerprint of the whole text: the preview stops at PREVIEW characters, so the
        # compact card's cached full draft is keyed on this and an edit past that is seen.
        row["draft_rev"] = draft_rev(draft)
    return row


def draft_rev(draft: Draft | None) -> str:
    """The fingerprint of a stored draft, its text and when it was saved; empty for none.

    The time makes every save a new revision, also one that puts an older text back: a write
    that arrives late never matches again, so it cannot undo the undo (2026-12-21).
    """
    if draft is None:
        return ""
    saved = f"{draft.at.timestamp()}\n{draft.text}"
    return hashlib.sha256(saved.encode("utf-8")).hexdigest()[:8]


def is_late(slot: Slot, now: datetime) -> bool:
    """An open post past its due time: the one rule for "late"."""
    return slot.state == "planned" and slot.due < now


def _late_counts(state: State, now: datetime) -> dict[str, int]:
    """Late posts over the whole state; one with no channel counts in ``total`` only."""
    late = [slot for slot in state.slots.values() if is_late(slot, now)]
    by_channel = {ch: sum(slot.channel == ch for slot in late) for ch in CHANNELS}
    return {"total": len(late), **by_channel}


def view(state: State, now: datetime, *, drafter_live: bool = False) -> dict[str, Any]:
    """``GET /social``: under :data:`RESPONSE_CAP` characters; ``truncated`` flags a cut.

    *drafter_live*: the box's drafter is waiting for requests (:meth:`SocialStore.is_live`). The
    screen reads the key itself as the sign of a server from 2026-12-22 on, so it is always there.
    """
    rules = state.rules
    first = _week_start(_week_of(now, rules) - timedelta(days=7), rules)
    last = now + timedelta(days=VIEW_DAYS)
    # Every open post still on the books (HISTORY_DAYS back) rides along, so an overdue one
    # older than last Monday is never dropped; posted and skipped ones keep the short window.
    oldest = now - timedelta(days=HISTORY_DAYS)
    window = sorted(
        (
            slot
            for slot in state.slots.values()
            if first <= slot.due <= last
            or ((slot.state == "planned" or slot.auto_skipped) and oldest <= slot.due < first)
        ),
        key=lambda s: s.due,
    )
    # Open posts first (soonest first), then the closed ones, newest first.
    ranked = [s for s in window if s.state == "planned"] + [
        s for s in reversed(window) if s.state != "planned"
    ]
    # What "Your posts" lists comes before all of them: the answer is cut on most days, and a
    # post that was asked for must not be what is left out (2026-12-22). The sort is stable.
    ranked.sort(
        key=lambda s: s.state == "skipped" or (s.kind != "own" and s.id not in state.asked)
    )
    payload: dict[str, Any] = {
        "rules": rules.model_dump(mode="json"),
        "tools": [tool.model_dump(mode="json") for tool in state.tools],
        "uploads_meta": {
            ch: {
                "read_at": _iso(reading.read_at) if reading.read_at else None,
                "ok": reading.ok,
                "error": reading.error,
                "count": len(reading.items),
            }
            for ch, reading in state.uploads.items()
        },
        "gaps": gaps(state, now),
        "score": score(state, now),
        "slots": [],
        "slot_count": len(window),
        "late": _late_counts(state, now),
        "truncated": True,
        "channel_ids": channel_ids(),
        "channel_names": channel_names(),
        "drafter_live": drafter_live,
    }
    rows = [_slot_row(state, slot, now) for slot in ranked]
    kept = _fill_slots(payload, rows)
    if len(kept) < len(rows):
        # A long idea never costs a post its place: the notes go first, and the open post
        # (:func:`slot_detail`) still has them.
        for row in rows:
            if row["draft_request"] is not None:
                row["draft_request"]["note"] = None
        kept = _fill_slots(payload, rows)
    kept.sort(key=lambda row: row["due"])
    payload["slots"] = kept
    payload["truncated"] = len(kept) < len(window)
    return payload


def _fill_slots(payload: dict[str, Any], rows: Any) -> list[dict[str, Any]]:
    """Rows from *rows*, in order, while the whole response stays under the cap less a margin."""
    used = len(json.dumps(payload, ensure_ascii=False))
    kept: list[dict[str, Any]] = []
    for row in rows:
        size = len(json.dumps(row, ensure_ascii=False)) + 2
        if used + size > RESPONSE_CAP - MARGIN:
            break
        kept.append(row)
        used += size
    return kept


def slot_detail(state: State, slot_id: str) -> dict[str, Any]:
    slot = state.slots.get(slot_id)
    if slot is None:
        raise SocialError(404, f"no social slot {slot_id!r}; reload the card and try again")
    row = _slot_row(state, slot, utcnow())
    draft = state.drafts.get(slot_id)
    row["draft"] = (
        draft.model_dump(mode="json", exclude={"sources", "facts", "written_hash"})
        if draft is not None
        else None
    )
    collab = row.get("collab")
    if collab is not None or _li_short(slot):
        row["collab_steps"] = _collab_steps(state, slot, collab, draft)
    # The chosen picture's Diagram Tool link, on its own: a post needs no collaborator match.
    url = next(
        (v.get("diagram_url") for v in row.get("visuals", []) if v["id"] == row["visual_choice"]),
        None,
    )
    if url:
        row["diagram_steps"] = {"url": url}
    # A finished check read the text as it stands, so it speaks before the draft's own lists.
    result = state.check_results.get(slot_id)
    found: social_sources.Sourced = result or draft or social_sources.Sourced()
    row |= found.model_dump(mode="json", include={"sources", "facts"})
    row["check"] = _check_row(state, slot_id, utcnow())
    # The screen links an own page by the same list the server took it with.
    row["own_sources"] = social_sources.own_places()
    if thumbnails := _thumbnails(state, slot, utcnow()):
        row["thumbnails"] = thumbnails
    # Pages found for other words are not for a public comment. The private list keeps them, and
    # ``check.stale`` says so.
    stale = row["check"] is not None and row["check"]["stale"]
    links = (row.get("collab_steps") or {}).get("first_comment")
    row["first_comment_text"] = social_sources.first_comment(
        ([links["text"]] if links else [])
        + ([f"Open this diagram and build your own: {url}"] if url else []),
        # On a YouTube Community post the sources stay in the private list.
        social_sources.comment_sources(found) if slot.platform == "linkedin" and not stale else [],
    )
    return row


def _check_row(state: State, slot_id: str, now: datetime) -> dict[str, Any] | None:
    """The post's check as the screen shows it, None when it never had one.

    ``at`` is when that state began. ``stale`` and ``hashtags`` speak of the last finished check,
    also while a new one is on its way or after it failed. Before the first finished one the
    lists shown are the box draft's, so ``stale`` says whether its words changed since.
    """
    check = state.checks.get(slot_id)
    result = state.check_results.get(slot_id)
    if check is None and result is None:
        return None
    draft = state.drafts.get(slot_id)
    text = draft.text if draft is not None else ""
    if result is not None:
        read = result.text_hash
    else:
        read = draft.written_hash if draft is not None else None
    if check is None:
        assert result is not None
        phase, at, error = "done", result.at, None
    else:
        phase, error = request_state(check, now), check.error
        at = check.finished_at or check.claimed_at or check.requested_at
    return {
        "state": phase,
        "error": error,
        "at": _iso(at),
        "stale": read is not None and read != social_sources.text_hash(text),
        "hashtags": social_sources.new_hashtags(result.hashtags, text) if result else [],
    }


def _collab_steps(
    state: State, slot: Slot, collab: dict[str, Any] | None, draft: Draft | None
) -> dict[str, Any]:
    """The "Before you post" strip's data.

    Every LinkedIn Short gets the video and comment rows (2026-11-30); ``page`` and ``word``
    (the Collaborators row) are set only on a collaborator match.
    """
    steps: dict[str, Any] = {
        "page": collab["page"] if collab else None,
        "word": collab["word"] if collab else None,
        "video": None,
        "first_comment": None,
        "draft_has_link": False,
    }
    if slot.kind != "short":
        return steps
    media = state.media.get(slot.anchor or "")
    item = _anchor_item(state, slot)
    steps["video"] = {
        "name": media.li_file_name if media else None,
        "url": media.li_file_url if media else None,
    }
    if media is not None and media.full_file_url:
        # The full episode's file (2026-12-04): absent until the box sends its link.
        steps["full_file"] = {"name": media.full_file_name, "url": media.full_file_url}
    if media is not None and media.full_video_id:
        # Both links in one paste (2026-12-21). The anchor is the Short's id, so its link is
        # there even when the Short has left the uploads list.
        steps["first_comment"] = {
            "text": f"Short: https://www.youtube.com/shorts/{slot.anchor}\n"
            f"Full video: https://youtu.be/{media.full_video_id}",
            "full": True,
        }
    elif item is not None:
        steps["first_comment"] = {
            "text": f"Watch on YouTube: {item.with_url().url}",
            "full": False,
        }
    steps["draft_has_link"] = draft is not None and bool(
        re.search(r"https?://", draft.text, re.IGNORECASE)
    )
    return steps


def _own_picture(state: State, slot: Slot, now: datetime) -> dict[str, Any] | None:
    """The picture a post has by itself: its video's thumbnail or its tool's image."""
    item = _anchor_item(state, slot)
    if item is not None:
        # The thumbnail only exists for viewers once the video is public (2026-11-07).
        # `key` is the picture's identity: the card re-fetches when it changes.
        return {"kind": "thumbnail", "key": item.video_id} if _public_now(item, now) else None
    if slot.kind != "tool":
        return None
    tool = next((t for t in state.tools if t.id == slot.anchor), None)
    if tool is None or not social_visual.tool_image_ok(tool.image):
        return None
    return {"kind": "tool", "key": tool.image}


def _thumbnails(state: State, slot: Slot, now: datetime) -> list[dict[str, str]]:
    """The thumbnails a post about a video, a Short or a livestream offers as files (2026-12-29).

    ``key`` is the video id. A video the uploads list says is not public yet has none for
    viewers, as in :func:`_own_picture`. One that left the list may still have one: the picture
    route answers 404 when it does not.
    """
    if slot.kind not in ("video", "short", "live") or slot.anchor is None:
        return []
    item = _anchor_item(state, slot)
    # A post added by hand is a "video" post whatever upload it promotes.
    kind = slot.kind
    if slot.kind == "video" and item is not None:
        kind = item.kind
    elif slot.kind == "video" and slot.anchor in state.media:
        kind = "short"  # it left the uploads list; media is kept for Shorts only (apply_media)
    if kind == "short":
        found = [{"id": "short", "name": "Short thumbnail", "key": slot.anchor}]
        media = state.media.get(slot.anchor)
        # Not every Short's file names its full video; the Shorts tracker knows more of them.
        full = media.full_video_id if media else None
        if not full or full == slot.anchor:  # a Short is not its own full video
            full = shorts_related.known_episode(slot.anchor)
        if full and full != slot.anchor:
            found.append({"id": "video", "name": "Video thumbnail", "key": full})
    else:
        name = "Livestream thumbnail" if kind == "live" else "Video thumbnail"
        found = [{"id": "video", "name": name, "key": slot.anchor}]
    hidden = {
        upload.video_id
        for reading in state.uploads.values()
        for upload in reading.items
        if not _public_now(upload, now)
    }
    return [thumb for thumb in found if thumb["key"] not in hidden]


def thumbnail_target(state: State, slot_id: str, thumb: str, now: datetime) -> str:
    """The video whose thumbnail *thumb* ("short" or "video") names on the post.

    :raises SocialError: 404 when the slot is unknown or offers no such thumbnail.
    """
    slot = state.slots.get(slot_id)
    if slot is None:
        raise SocialError(404, f"no social slot {slot_id!r}; reload the card and try again")
    for found in _thumbnails(state, slot, now):
        if found["id"] == thumb:
            return found["key"]
    raise SocialError(404, f"this post has no {thumb} thumbnail; reload the post")


def _only_upload(made: VisualSet) -> bool:
    """The set is Reid's upload alone: the post's own picture stays a choice beside it. Pictures
    the box made replace a tool's image (2026-11-15)."""
    return len(made.candidates) == 1 and own_upload(made) is not None


def serves_own(state: State, slot_id: str, candidate: str | None) -> bool:
    """Whether the visual route serves the post's own picture: it was asked for, or it is the one
    the post shares (no set yet, or picked over the upload)."""
    made = state.visuals.get(slot_id)
    return candidate == OWN_PICTURE or (candidate is None and (made is None or made.own))


def visual_source(
    state: State, slot_id: str, now: datetime
) -> tuple[str, list[str], tuple[str, ...]]:
    """What the visual route fetches for a slot: a cache key, the links to try, the hosts allowed.

    :raises SocialError: 404 when the slot is unknown or has no image (an expert post, a video
        that is not public yet, a tool with no usable image link).
    """
    slot = state.slots.get(slot_id)
    if slot is None:
        raise SocialError(404, f"no social slot {slot_id!r}; reload the card and try again")
    visual = _own_picture(state, slot, now)
    if visual is None:
        note = _slot_row(state, slot, now).get("visual_note")
        raise SocialError(404, note or "this post has no image")
    if visual["kind"] == "thumbnail":
        return (
            f"yt:{slot.anchor}",
            social_visual.thumbnail_urls(slot.anchor or ""),
            (social_visual.YOUTUBE_HOST,),
        )
    return f"tool:{visual['key']}", [visual["key"]], social_visual.tool_image_hosts()


def made_target(state: State, slot_id: str, candidate: str | None) -> str:
    """The sha of the made picture the visual route serves: *candidate*, else the chosen one.

    :raises SocialError: 404 when the slot is unknown, has no made pictures, or no such
        candidate (or none is chosen and none was asked for).
    """
    slot = state.slots.get(slot_id)
    if slot is None:
        raise SocialError(404, f"no social slot {slot_id!r}; reload the card and try again")
    made = state.visuals.get(slot_id)
    if made is None:
        raise SocialError(404, "this post has no made pictures yet")
    wanted = candidate or made.chosen
    if wanted == "none":
        raise SocialError(404, "No picture: you picked none.")
    found = next((c for c in made.candidates if c.id == wanted), None)
    if found is None:
        raise SocialError(404, f"this post has no picture {wanted!r}; reload the card")
    return found.sha


def motion_target(state: State, slot_id: str, candidate: str, sha: str) -> str:
    """The still's sha, when candidate *candidate* is still that picture and has a GIF.

    The card names the sha on every part, so one download can never mix two files.

    :raises SocialError: 404 as :func:`made_target`, when the picture changed, or no GIF.
    """
    if made_target(state, slot_id, candidate) != sha:
        raise SocialError(404, "that picture changed; reload the card")
    if not any(c.id == candidate and c.motion for c in state.visuals[slot_id].candidates):
        raise SocialError(404, f"picture {candidate!r} has no motion; reload the card")
    return sha


def _week_row(state: State, slot: Slot) -> dict[str, Any]:
    """One post as the drafter reads it: a row of ``GET /social/week``, and the ``slot`` of a
    taken "Draft it for me" request (2026-12-21)."""
    item = _anchor_item(state, slot)
    tool = next((t for t in state.tools if t.id == slot.anchor), None)
    context: dict[str, Any] = {}
    if item is not None:
        context = {
            "title": item.title,
            "kind": item.kind,
            "privacy": item.privacy,
            "public_at": _iso(item.public_at) if item.public_at else None,
            "url": item.url,
            "channel": slot.channel,
        }
    elif slot.kind == "tool" and tool is not None:
        context = {"name": tool.name, "url": tool.url, "note": tool.note}
    elif slot.kind == "own" and (req := _asked(state, slot.id)) is not None:
        # An own post whose request failed or expired: the daily run drafts it from
        # Reid's topic instead.
        context = {"topic": req.topic}
    if slot.kind == "short" and collab_match(state.rules, slot, item) is not None:
        context["collab"] = True
    row: dict[str, Any] = {
        "id": slot.id,
        "kind": slot.kind,
        "platform": slot.platform,
        "due": _iso(slot.due),
        "draft_error": slot.draft_error,
        "context": context,
    }
    if slot.kind in TOPIC_KINDS:
        # The whole idea of the post's last request, for the daily run that takes it over.
        req = _asked(state, slot.id)
        row["note"] = req.note if req is not None else ""
    if slot.id in state.drafts:
        row["redraft"] = True
    return row


def week_context(state: State, now: datetime, *, redraft: bool = False) -> dict[str, Any]:
    """``GET /social/week``: open slots due within a week (overdue too) that lack a draft.

    Oldest due first, so overdue comes before soonest. Each row carries only what the drafter
    needs, and rows stop once the response would pass the cap (``truncated`` says so). Unlike
    :func:`view` it never leaves out an idea to fit more rows: the drafter has no other place to
    read it, and would write the post from its first line. A post that waits is drafted next run.

    With *redraft* (``GET /social/week-redraft``, 2026-11-07) an open slot whose draft is the
    drafter's own and unedited joins the list, flagged ``redraft: true``, so the drafter can
    write it again once the starter rules change; :func:`apply_drafts` still never touches a
    draft by Reid or an edited one.
    """
    end = now + timedelta(days=7)

    def requested(slot: Slot) -> bool:
        # A queued or claimed "Draft it for me" request is the request timer's to draft: the
        # daily run leaves it out so the two never write the same post (2026-12-04).
        return _request_active(state, slot.id, now)

    def being_drafted(sid: str) -> bool:
        # The request timer reads this list too, so the post it is drafting must not find its
        # own old topic among those to avoid (2026-12-21).
        req = state.draft_requests.get(sid)
        return req is not None and request_state(req, now) == "claimed"

    def stale_auto(slot: Slot) -> bool:
        # An own post's auto draft is the box's answer to Reid's topic, not a starter: a
        # rewrite after a rules change would draft it again without that topic once its
        # request is dropped, so a redraft leaves own posts alone (review round 1).
        draft = state.drafts.get(slot.id)
        return draft is not None and draft.by == "auto" and not draft.edited and slot.kind != "own"

    due = sorted(
        (
            slot
            for slot in state.slots.values()
            if slot.state == "planned"
            and slot.due <= end
            and (slot.id not in state.drafts or (redraft and stale_auto(slot)))
            and not requested(slot)
        ),
        key=lambda s: s.due,
    )

    redrafting = {slot.id for slot in due if slot.id in state.drafts}
    topics = [
        draft.topic
        for sid, draft in state.drafts.items()
        if draft.topic
        and sid in state.slots
        and state.slots[sid].kind == "expert"
        # A slot being redrafted does not list its own old topic as one to avoid.
        and not (redraft and sid in redrafting)
        and not being_drafted(sid)
    ]
    payload: dict[str, Any] = {
        "slots": [],
        "slot_count": len(due),
        "truncated": True,
        "recent_topics": topics[-12:],
        "needs_visuals": [],
        "needs_media": [],
    }
    kept = _fill_slots(payload, (_week_row(state, slot) for slot in due))
    payload["slots"] = kept
    payload["truncated"] = len(kept) < len(due)
    # Posts that should get made pictures and have none (2026-11-15): open tool and expert
    # posts due within the week. The text rides along when there is a draft; a post being
    # drafted in the same run gets its new text from the drafter itself.
    wanting = sorted(
        (
            slot
            for slot in state.slots.values()
            if slot.state == "planned"
            and slot.kind in VISUAL_KINDS_FOR
            and slot.platform == "linkedin"
            and slot.due <= end
            and slot.id not in state.visuals
            and not requested(slot)
        ),
        key=lambda s: s.due,
    )

    def needing(slot: Slot) -> dict[str, Any]:
        row = _week_row(state, slot)
        row.pop("redraft", None)
        # A post still to be drafted has its idea in ``slots``; twice, it would cost a place.
        row.pop("note", None)
        draft = state.drafts.get(slot.id)
        row["text"] = draft.text if draft is not None else None
        return row

    payload["needs_visuals"] = _fill_slots(payload, (needing(slot) for slot in wanting))
    # The drafter makes the rest on a later daily run; this says the list was cut.
    payload["needs_visuals_truncated"] = len(payload["needs_visuals"]) < len(wanting)
    # LinkedIn Shorts due within two weeks whose archived file or full episode id the box has
    # not sent yet: every one, with or without a collaborator match (2026-11-30).
    media_end = now + timedelta(days=NEEDS_MEDIA_DAYS)
    media_rows: list[dict[str, Any]] = []
    for slot in sorted(state.slots.values(), key=lambda s: s.due):
        if slot.state != "planned" or not _li_short(slot) or slot.due > media_end:
            continue
        item = _anchor_item(state, slot)
        if item is None:
            continue
        have = state.media.get(item.video_id)
        missing = [
            name
            for name, value in (
                ("full_video_id", have.full_video_id if have else None),
                ("li_file", have.li_file_url if have else None),
            )
            if not value
        ]
        if missing:
            media_rows.append(
                {
                    "id": slot.id,
                    "video_id": item.video_id,
                    "title": item.title,
                    "due": _iso(slot.due),
                    "missing": missing,
                }
            )
    payload["needs_media"] = _fill_slots(payload, media_rows)
    payload["needs_media_truncated"] = len(payload["needs_media"]) < len(media_rows)
    return payload


def recent_posts(state: State, now: datetime) -> dict[str, Any]:
    """``GET /social/recent-posts``: LinkedIn posts already out or planned, for the drafter to
    make a different point from. Posted in the last :data:`RECENT_DAYS` days, or planned with a
    draft; then the planned video, Short and livestream posts with no draft, which have a subject
    before they have text: their title, with an empty ``text`` (2026-12-30). Nearest in time first
    in each part, so the cap cuts the furthest ones, and never a text for a title."""
    since = now - timedelta(days=RECENT_DAYS)
    found: list[tuple[bool, timedelta, str, Slot]] = []

    def titled(slot: Slot) -> bool:
        # One left open longer than RECENT_DAYS most likely never goes out. A tool's id can equal
        # a video's, so the kind is asked too.
        if slot.kind not in ("video", "short", "live") or slot.due < since:
            return False
        item = _anchor_item(state, slot)
        return item is not None and bool(item.title.strip())

    for sid, slot in state.slots.items():
        if slot.platform != "linkedin":
            continue
        record = state.posted.get(sid)
        if slot.state == "posted" and record is not None and record.at >= since:
            when = record.at
        elif slot.state == "planned" and (sid in state.drafts or titled(slot)):
            when = slot.due
        else:
            continue
        title_only = slot.state == "planned" and sid not in state.drafts
        found.append((title_only, abs(when - now), sid, slot))

    def row(slot: Slot) -> dict[str, Any]:
        item = _anchor_item(state, slot)
        draft = state.drafts.get(slot.id)
        tool = next(
            (t.name for t in state.tools if slot.kind == "tool" and t.id == slot.anchor), None
        )
        topic = draft.topic if draft is not None else None
        return {
            "id": slot.id,
            "kind": slot.kind,
            "state": slot.state,
            "due": _iso(slot.due),
            "title": item.title if item is not None else tool or topic or "",
            "text": draft.text[:RECENT_TEXT] if draft is not None else "",
        }

    nearest = sorted(found, key=lambda f: f[:3])[:MAX_RECENT]
    return {"posts": _fill_slots({"posts": []}, (row(slot) for *_, slot in nearest))}


# ── mutations (each runs inside the store's lock on a copy of the state) ─────────────────────


class ChannelPost(BaseModel):
    ok: bool
    error: str | None = None
    items: list[Item] = Field(default_factory=list, max_length=MAX_ITEMS)
    hidden: list[VideoId] = Field(default_factory=list, max_length=MAX_HIDDEN)

    @field_validator("error")
    @classmethod
    def _short(cls, value: str | None) -> str | None:
        return None if value is None else value[:200]


class UploadsPost(BaseModel):
    """``POST /v1/ae/social/uploads``: the lister's JSON; fields outside the contract drop."""

    model_config = ConfigDict(extra="ignore")

    read_at: datetime
    channels: dict[str, ChannelPost]

    @field_validator("channels")
    @classmethod
    def _known(cls, value: dict[str, ChannelPost]) -> dict[str, ChannelPost]:
        known = {ch: post for ch, post in value.items() if ch in CHANNELS}
        if not known:
            raise ValueError("the post names no channel; expected ae or hc")
        return known


def apply_uploads(state: State, body: UploadsPost, now: datetime | None = None) -> None:
    """Keep the reading; the first call also sets ``start_at`` (*now*, else the reading's time).
    A channel's good reading older than the stored one arrived late and changes nothing for it.

    A ``read_at`` in the future is clamped to *now*, so a skewed clock cannot hide staleness.
    """
    read_at = _as_utc(body.read_at)
    if now is not None:
        read_at = min(read_at, now)
    if state.start_at is None and any(post.ok for post in body.channels.values()):
        state.start_at = now or read_at
    for channel, post in body.channels.items():
        reading = state.uploads.setdefault(channel, ChannelReading())
        if reading.read_at is not None and read_at < reading.read_at:
            continue
        reading.read_at = read_at
        reading.ok = post.ok
        reading.error = None if post.ok else (post.error or "read failed")
        if post.ok:
            reading.hidden = list(post.hidden)
            reading.items = sorted(
                (item.with_url() for item in post.items),
                key=lambda i: (
                    i.public_at is None,
                    i.public_at or datetime.min.replace(tzinfo=UTC),
                ),
            )


def _slot(state: State, slot_id: str) -> Slot:
    slot = state.slots.get(slot_id)
    if slot is None:
        raise SocialError(404, f"no social slot {slot_id!r}; reload the card and try again")
    return slot


def _end_request(state: State, slot_id: str, now: datetime) -> None:
    """The post is closing: its queued or claimed request and check end with it, and its pasted
    pictures go. Left active, they would come back over :data:`MAX_ACTIVE_REQUESTS` once the post
    is reopened (2026-12-22)."""
    for claim, why in (
        (state.draft_requests.get(slot_id), "the post was closed before its draft"),
        (state.checks.get(slot_id), "the post was closed before its check"),
    ):
        if claim is not None and _active(claim, now):
            claim.finished_at, claim.ok, claim.error = now, False, why
    _drop_refs(state, slot_id)


def _drop_refs(state: State, slot_id: str) -> None:
    """Let go of the pasted pictures of the post's request; the store deletes their files."""
    for ref in [ref for ref, held in state.refs.items() if held.slot == slot_id]:
        del state.refs[ref]


def mark_posted(
    state: State, slot_id: str, url: str | None, now: datetime, *, edit_link: bool = False
) -> None:
    """Mark a post posted. One that already is stays exactly as it is, with a *url* or without,
    so a repeated press or a late retry never puts an old link back.

    *edit_link* (2026-12-23) changes only the link of a post that is posted: *url* is stored, and
    no *url* removes it. The time and the week's count stay.

    :raises SocialError: 404 unknown; 409 *edit_link* on a post that is not posted, so a post
        reopened elsewhere is not marked posted again, or on one whose record is gone.
    """
    slot = _slot(state, slot_id)
    if edit_link:
        if slot.state != "posted":
            raise SocialError(409, "that post is not marked posted any more, so it takes no link")
        old = state.posted.get(slot_id)
        if old is None:
            raise SocialError(409, "the record of that post is gone; reopen it and mark it posted")
        state.posted[slot_id] = Posted(**{**old.model_dump(), "url": url})
        return
    if slot.state == "posted":
        return
    record = Posted(at=now, url=url)  # raises on a bad url
    slot.state, slot.auto_skipped = "posted", False
    state.posted[slot_id] = record
    _end_request(state, slot_id, now)
    if slot.platform == "linkedin":
        key = _week_of(now, state.rules).isoformat()
        state.week_posted[key] = state.week_posted.get(key, 0) + 1


def reopen(state: State, slot_id: str) -> None:
    slot = _slot(state, slot_id)
    record = state.posted.pop(slot_id, None)
    if slot.state == "posted" and record is not None and slot.platform == "linkedin":
        key = _week_of(record.at, state.rules).isoformat()
        state.week_posted[key] = max(0, state.week_posted.get(key, 0) - 1)
    if slot.auto_skipped or _hidden(state, slot):
        slot.auto_skipped, slot.keep_open = False, True
    slot.state = "planned"


def skip(state: State, slot_id: str, now: datetime) -> None:
    slot = _slot(state, slot_id)
    if slot.state == "posted":
        raise SocialError(409, "that post is marked posted; reopen it before skipping")
    slot.state, slot.auto_skipped = "skipped", False
    _end_request(state, slot_id, now)


def delete(state: State, slot_id: str, now: datetime) -> None:
    """Remove a post Reid added, for good (2026-12-22). :func:`plan` prunes its records in the
    same save; its picture files are the route's to drop, after that save. ``media`` and ``dbx``
    are about the video and stay.

    :raises SocialError: 404 unknown; 409 posted, or a post from the plan.
    """
    slot = _slot(state, slot_id)
    if slot.state == "posted":
        raise SocialError(409, "that post is marked posted; reopen it before deleting")
    if not _deletable(slot):
        raise SocialError(409, "that post is from the plan; skip it instead")
    if slot.platform == "linkedin" and state.start_at is not None:
        # Counted only when a filler would take its place: a week the plan fills now, with no
        # more posts (this one and those counted before) than the target.
        monday = _week_of(slot.due, state.rules)
        gone = state.week_deleted.get(monday.isoformat(), 0)
        if (
            monday in _weeks_ahead(now, state.rules)
            and len(_week_li(state, monday)) + gone <= state.rules.li_weekly_target
        ):
            state.week_deleted[monday.isoformat()] = gone + 1
    if slot_id.startswith("li-expert-"):
        state.retired[slot_id] = now
    del state.slots[slot_id]


def reschedule(state: State, slot_id: str, due: datetime, now: datetime) -> None:
    slot = _slot(state, slot_id)
    if slot.state != "planned":
        raise SocialError(409, "only a planned post can move; reopen it first")
    moved = _as_utc(due)
    if not now - timedelta(days=1) <= moved <= now + timedelta(days=120):
        raise SocialError(422, "pick a time from a day ago to 120 days ahead")
    item = _anchor_item(state, slot) if slot.kind != "live" and _is_upload_slot(slot) else None
    if item is not None and item.public_at is not None and moved < min(item.public_at, slot.due):
        raise SocialError(422, "its video is not public by then; pick a later time")
    slot.due, slot.spread_from = moved, None
    slot.rescheduled = True


def edit_draft(
    state: State,
    slot_id: str,
    text: str,
    topic: str | None,
    now: datetime,
    rev: str | None = None,
) -> str:
    """Store Reid's text; the answer is its new :func:`draft_rev`.

    *rev* is the draft the screen started from (empty: there was none). When the stored one is
    another by now, nothing is written: two screens never overwrite each other unseen (2026-12-21).
    Without *rev* the write always goes through, as older clients expect.
    """
    slot = _slot(state, slot_id)
    if rev is not None and rev != draft_rev(state.drafts.get(slot_id)):
        raise SocialError(409, "this post's text was changed elsewhere; read the post again")
    # Its sources and facts stay: they say what the text came from, whoever edits it.
    before = state.drafts.get(slot_id)
    draft = Draft(
        text=text,
        topic=topic,
        by="reid",
        at=now,
        edited=True,
        sources=before.sources if before else [],
        facts=before.facts if before else [],
        written_hash=before.written_hash if before else None,
    )
    state.drafts[slot_id] = draft
    slot.draft_error = None
    return draft_rev(draft)


def add_expert(state: State, day: date, now: datetime) -> str:
    rules = state.rules
    today = _local_date(now, rules)
    if day < today or day > today + timedelta(days=120):
        raise SocialError(422, "pick a date from today to 120 days ahead")
    due = _local_at(day, rules)
    sid = _new_slot_id(state, "expert", due)  # random: a deleted id is never taken again
    state.slots[sid] = Slot(id=sid, kind="expert", platform="linkedin", due=due, manual=True)
    return sid


NewKind = Literal["own", "expert", "tool", "video"]
"""What ``POST /social/new`` adds: a plain post, an expert post, a tool post, or a post that
promotes one of the stored uploads (``video``, which shares its thumbnail)."""


class NewPostIn(RequestOptions):
    """``POST /social/new`` (2026-12-04): a post Reid plans himself, with or without text."""

    kind: NewKind
    platform: Platform
    channel: ChannelId
    """The page it goes on: the channel's LinkedIn page, or its YouTube Community tab."""
    due: datetime
    text: str = Field(default="", max_length=MAX_DRAFT)
    """Empty leaves an expert, tool or video post for the weekly drafter. An own post needs
    its text, or a ``topic`` or ``note`` for the box to draft from (2026-12-04)."""
    tool: str | None = Field(default=None, pattern=TOOL_ID)
    video_id: str | None = Field(default=None, pattern=VIDEO_ID)
    topic: RequestTopic | None = None
    """Draft it for me: an own post with no text, drafted by the box from this one line."""
    pictures: bool = False
    """With ``topic`` or ``note``: the box makes pictures too (LinkedIn only)."""

    @field_validator("due")
    @classmethod
    def _zoned(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("due needs a time zone, such as Z or -08:00")
        return value

    @model_validator(mode="after")
    def _fits_kind(self) -> NewPostIn:
        if self.note and (self.kind not in TOPIC_KINDS or self.text.strip()):
            raise ValueError("an idea is for an own or expert post with no text; send one of them")
        if self.topic is not None and (
            (self.kind != "own" and not self.note) or self.text.strip()
        ):
            raise ValueError("a topic is for an own post with no text; send one or the other")
        if self.kind == "own" and not self.text.strip() and not self.drafted:
            raise ValueError("an own post needs its text, or a topic for the box to draft from")
        if self.refs and not self.drafted:
            raise ValueError("pasted pictures go with an idea; say in a line what they are for")
        if (self.kind == "tool") != (self.tool is not None):
            raise ValueError("a tool post names its tool, and only a tool post does")
        if (self.kind == "video") != (self.video_id is not None):
            raise ValueError("a video promotion names its video_id, and only it does")
        if self.kind in ("expert", "tool") and self.platform != "linkedin":
            raise ValueError("expert and tool posts go on LinkedIn")
        return self

    @property
    def drafted(self) -> bool:
        """The box is asked for the text."""
        return self.topic is not None or bool(self.note)


def _new_slot_id(state: State, kind: str, due: datetime) -> str:
    """``new-<kind>-<local date>-<6 hex>``: no dot, so the picture store takes it too."""
    day = _local_date(due, state.rules).strftime("%Y%m%d")
    while True:
        sid = f"new-{kind}-{day}-{secrets.token_hex(3)}"
        if sid not in state.slots:
            return sid


def add_post(state: State, body: NewPostIn, now: datetime) -> str:
    """Add Reid's own post as a planned, ``manual`` slot; its id.

    The planner leaves manual slots alone, so the week's rebuild never moves, drops or
    duplicates it. Text becomes Reid's draft; with none, the weekly drafter writes one.

    :raises SocialError: 422 for a time in the past or more than :data:`NEW_POST_DAYS` out,
        an unknown tool, or a video that is not in the channel's stored uploads.
    """
    due = _as_utc(body.due)
    if not now < due <= now + timedelta(days=NEW_POST_DAYS):
        raise SocialError(
            422,
            f"pick a time after now and at most {NEW_POST_DAYS} days ahead, "
            "the span the Social view lists",
        )
    anchor: str | None = None
    if body.kind == "tool":
        if not any(tool.id == body.tool for tool in state.tools):
            raise SocialError(422, f"there is no tool {body.tool!r}; reload the card")
        anchor = body.tool
    elif body.kind == "video":
        reading = state.uploads.get(body.channel, ChannelReading())
        if not any(item.video_id == body.video_id for item in reading.items):
            raise SocialError(
                422, f"video {body.video_id!r} is not in that channel's uploads; reload the card"
            )
        anchor = body.video_id
    sid = _new_slot_id(state, body.kind, due)
    state.slots[sid] = Slot(
        id=sid,
        kind=body.kind,
        platform=body.platform,
        channel=body.channel,
        anchor=anchor,
        due=due,
        manual=True,
    )
    if body.text.strip():
        state.drafts[sid] = Draft(text=body.text, by="reid", at=now, edited=True)
    if body.drafted:
        queue_request(state, sid, body.topic or "", body.pictures, now, body)
    return sid


def _pictures_wanted(state: State, slot: Slot) -> bool:
    """A draft request may make pictures for the post: the kind takes them and it has none."""
    return (
        slot.kind in REQUEST_PICTURES_FOR
        and slot.platform == "linkedin"
        and slot.id not in state.visuals
    )


def _active_claims(state: State, claims: Mapping[str, Claim], now: datetime) -> int:
    """Those that count toward the cap: active ones on a post that is still planned (skipping
    or posting a post ends its request, so only one whose post is gone is left out here)."""
    return sum(
        _active(claim, now)
        and (slot := state.slots.get(sid)) is not None
        and slot.state == "planned"
        for sid, claim in claims.items()
    )


def queue_request(
    state: State,
    slot_id: str,
    topic: str,
    pictures: bool,
    now: datetime,
    options: RequestOptions | None = None,
    *,
    own_refs: bool = False,
) -> None:
    """Queue a "Draft it for me" request for a planned post (Draft it, Draft again, Try again).

    *own_refs*: the pasted pictures of the request this one replaces may be used once more
    (:func:`queue_again`).

    Every kind the weekly run drafts may ask (2026-12-21; own posts only before). An own post
    needs its *topic*, an expert post may name one, and the others are about their video or tool.
    An idea (``options.note``) stands in for the topic. Pictures are asked only for LinkedIn posts
    of :data:`REQUEST_PICTURES_FOR` that have none.

    :raises SocialError: 404 unknown; 422 a missing or unwanted topic or idea, or a pasted
        picture that is gone or used; 409 closed, already holding Reid's text, with a request
        queued or drafting, or :data:`MAX_ACTIVE_REQUESTS` active.
    """
    slot = _slot(state, slot_id)
    options = options or RequestOptions()
    if slot.kind not in REQUEST_KINDS:
        raise SocialError(422, f"the box does not draft {slot.kind} posts")
    if (topic or options.note) and slot.kind not in TOPIC_KINDS:
        raise SocialError(
            422, f"a {slot.kind} post is drafted from its own subject; leave the topic out"
        )
    if options.note and not topic and not (topic := topic_from_note(options.note)):
        raise SocialError(422, "the idea has no words in it; say what the post is about")
    if topic == NO_TOPIC:
        raise SocialError(422, f'"{NO_TOPIC}" is not a topic; leave the line empty or say more')
    if slot.kind == "own" and not topic:
        raise SocialError(422, "say in a line what the post is about; the box drafts from that")
    if slot.state != "planned":
        raise SocialError(409, "that post is closed; reopen it before asking for a draft")
    draft = state.drafts.get(slot_id)
    if draft is not None and (draft.by == "reid" or draft.edited):
        raise SocialError(409, "that post has your text, which the box never replaces")
    if _request_active(state, slot_id, now):
        raise SocialError(409, "a draft is already on its way for that post")
    if _active_claims(state, state.draft_requests, now) >= MAX_ACTIVE_REQUESTS:
        raise SocialError(409, "Three drafts are already in progress; try again when one lands.")
    for ref in options.refs:
        free = (None, slot_id) if own_refs else (None,)
        if (
            (held := state.refs.get(ref)) is None
            or held.slot not in free
            # Past its day but not deleted yet: nothing was saved since.
            or (held.slot is None and now - held.at >= REF_KEPT)
        ):
            raise SocialError(422, "a pasted picture is gone or was used already; paste it again")
    for ref in options.refs:
        state.refs[ref].slot = None
    _drop_refs(state, slot_id)  # the rest of those of the request this one replaces
    for ref in options.refs:
        state.refs[ref].slot = slot_id
    req = state.draft_requests[slot_id] = DraftRequest(
        topic=topic,
        pictures=pictures and _pictures_wanted(state, slot),
        note=options.note,
        refs=list(options.refs),
        picture_style=options.picture_style,
        picture_count=options.count(),
        requested_at=now,
    )
    earlier = state.asked.get(slot_id)
    state.asked[slot_id] = _ask(slot, req, earlier and earlier.model_copy(update={"before": None}))
    slot.draft_error = None


def _refs_left(state: State, slot_id: str, now: datetime) -> list[str]:
    """The pasted pictures of the post's request that Try again would send once more.

    The clock decides, not :func:`plan`: that deletes them only when something is saved.
    """
    req = state.draft_requests.get(slot_id)
    if req is None or now - _request_ended(req) >= REQUEST_KEPT:
        return []
    return [ref for ref in req.refs if (r := state.refs.get(ref)) and r.slot == slot_id]


def queue_again(state: State, slot_id: str, now: datetime) -> None:
    """Queue the post's last ended request once more, with all it asked for (Try again).

    Its pasted pictures that are gone by now are left out. What it stored was checked when it was
    first asked, so it is not checked again; only the picture count is held to today's limits.

    :raises SocialError: 409 when there is none or it is active, else as :func:`queue_request`.
    """
    _slot(state, slot_id)
    req = state.draft_requests.get(slot_id)
    if req is None:
        raise SocialError(409, "there is no earlier request to try again; ask for a new draft")
    most = FEW_PICTURES.get(req.picture_style, MAX_VISUALS)
    options = RequestOptions.model_construct(
        note=req.note,
        refs=_refs_left(state, slot_id, now),
        picture_style=req.picture_style,
        picture_count=max(1, min(req.picture_count, most)),
    )
    queue_request(state, slot_id, req.topic, req.pictures, now, options, own_refs=True)


def hold_ref(state: State, ref: str, now: datetime) -> None:
    """Record one more pasted picture, making room for it.

    Full, the oldest picture of an ended request goes first, then the oldest unclaimed one. Those
    of an active request never go: with three active requests of three pictures there is room.
    """

    def order(entry: tuple[str, RefPicture]) -> tuple[int, datetime]:
        held = entry[1]
        if held.slot is None:
            return 1, held.at
        return (2 if _request_active(state, held.slot, now) else 0), held.at

    while len(state.refs) >= MAX_REFS_HELD:
        del state.refs[min(state.refs.items(), key=order)[0]]
    state.refs[ref] = RefPicture(at=now)


def ref_allowed(state: State, slot_id: str, run: str, ref: str, now: datetime) -> None:
    """The box may read the pasted picture *ref*: *run* is a live claim of the request it is for.

    :raises SocialError: 409 a stale or foreign run; 404 a picture that is not this request's.
    """
    req = _live_request(state, slot_id, run, now)
    if req is None:
        raise SocialError(409, "that draft request is not current any more; no picture for it")
    held = state.refs.get(ref)
    if ref not in req.refs or held is None or held.slot != slot_id:
        raise SocialError(404, "that draft request has no such pasted picture")


def cancel_request(state: State, slot_id: str, now: datetime) -> None:
    """Take back a request the box has not picked up yet.

    It ends like a failed one, with :data:`CANCELLED` as its error, and stays as long, idea and
    pasted pictures included: Try again works (2026-12-22; it was deleted before).

    As an ask it is undone: a post with a text is back at the ask before, or at none. One without
    a text is not asked for any more; only an own post keeps it then, for its name.

    :raises SocialError: 404 no request or no post; 409 already drafting, finished or cancelled.
    """
    req = state.draft_requests.get(slot_id)
    if req is None:
        raise SocialError(404, "that post has no draft request; reload the card")
    if _asked(state, slot_id) is None:
        raise SocialError(409, "that draft request was cancelled already")
    if request_state(req, now) != "queued":
        raise SocialError(409, "the box already started that draft; it can no longer be cancelled")
    slot = _slot(state, slot_id)
    req.finished_at, req.ok, req.error = now, False, CANCELLED
    if slot_id not in state.drafts and slot.kind == "own":
        return
    ask = state.asked.pop(slot_id, None)
    if slot_id in state.drafts and ask is not None and ask.before is not None:
        state.asked[slot_id] = ask.before


def _request_unwanted(state: State, slot_id: str) -> str | None:
    """Why a queued request should not be drafted any more, or None when it still should."""
    slot = state.slots.get(slot_id)
    if slot is None or slot.state != "planned":
        return "the post was closed before the box picked it up"
    draft = state.drafts.get(slot_id)
    if draft is not None and (draft.by == "reid" or draft.edited):
        return "you wrote the post before the box picked it up"
    return None


def take_request(state: State, now: datetime) -> dict[str, Any]:
    """Hand the oldest queued request to the box, once; ``{}`` when none is queued.

    A request whose post was closed or written by Reid meanwhile ends as failed instead. An own
    post keeps the flat answer it always had; every other kind carries its week row as ``slot``,
    so the drafter reads the same facts as on its weekly run (2026-12-21).
    """
    for sid, req in sorted(state.draft_requests.items(), key=lambda kv: kv[1].requested_at):
        if request_state(req, now) != "queued":
            continue
        if (why := _request_unwanted(state, sid)) is not None:
            req.finished_at, req.ok, req.error = now, False, why
            continue
        slot = state.slots[sid]
        req.run = secrets.token_hex(8)
        req.claimed_at = now
        # A picture added since the request was queued is the one that stays.
        req.pictures = req.pictures and _pictures_wanted(state, slot)
        asked = {
            "topic": req.topic,
            "note": req.note,
            "refs": [ref for ref in req.refs if ref in state.refs],
            "pictures": req.pictures,
            "picture_style": req.picture_style,
            "picture_count": req.picture_count,
        }
        if slot.kind != "own":
            return {
                "id": sid,
                "run": req.run,
                "kind": slot.kind,
                **asked,
                "slot": _week_row(state, slot),
            }
        return {
            "id": sid,
            "run": req.run,
            "kind": "own",
            "platform": slot.platform,
            "channel": slot.channel,
            "due": _iso(slot.due),
            **asked,
        }
    return {}


def queue_check(state: State, slot_id: str, now: datetime) -> None:
    """Queue a check of the post's saved text, of any kind (2026-12-22).

    :raises SocialError: 404 unknown; 409 closed, without a text, with a check queued or running,
        or :data:`MAX_ACTIVE_REQUESTS` checks active.
    """
    slot = _slot(state, slot_id)
    if slot.state != "planned":
        raise SocialError(409, "that post is closed; reopen it before asking for a check")
    if not _saved_text(state, slot_id):
        raise SocialError(409, "that post has no saved text to check yet")
    if _active(state.checks.get(slot_id), now):
        raise SocialError(409, "a check of that post is already on its way")
    if _active_claims(state, state.checks, now) >= MAX_ACTIVE_REQUESTS:
        raise SocialError(409, "Three checks are already in progress; try again when one is done.")
    state.checks[slot_id] = CheckRequest(requested_at=now)


def _saved_text(state: State, slot_id: str) -> str:
    draft = state.drafts.get(slot_id)
    return draft.text if draft is not None and draft.text.strip() else ""


def take_check(state: State, now: datetime) -> dict[str, Any]:
    """Hand the oldest queued check to the box, once; ``{}`` when none is queued.

    Only for a box that asks for checks: an older drafter would read one as a draft request.
    """
    for sid, check in sorted(state.checks.items(), key=lambda kv: kv[1].requested_at):
        if request_state(check, now) != "queued":
            continue
        slot = state.slots.get(sid)
        text = _saved_text(state, sid)
        if slot is None or slot.state != "planned" or not text:
            check.finished_at, check.ok = now, False
            check.error = "the post was closed or emptied before the box picked it up"
            continue
        check.run, check.claimed_at = secrets.token_hex(8), now
        check.text_hash = social_sources.text_hash(text)
        return {
            "id": sid,
            "run": check.run,
            "kind": "check",
            "platform": slot.platform,
            "post_kind": slot.kind,
            "text": text,
            # Hashtags are a LinkedIn habit, and a text that has some was given them on purpose.
            "hashtags_wanted": slot.platform == "linkedin"
            and re.search(r"(?<![\w/])#[A-Za-z]\w", text) is None,
        }
    return {}


def takeable(state: State, now: datetime, *, checks: bool = False) -> tuple[bool, datetime | None]:
    """Something is queued for the box to take, a check only with *checks*; for the long poll
    (nothing here comes due later, hence the None)."""
    tables: list[Mapping[str, Claim]] = [state.draft_requests]
    if checks:
        tables.append(state.checks)
    return any(request_state(c, now) == "queued" for t in tables for c in t.values()), None


class CheckDoneIn(social_sources.SourcedIn):
    """``POST /social/requests/check-done``: what a claimed check found."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SLOT_ID)
    run: str = Field(min_length=1, max_length=64)
    hashtags: list[social_sources.Hashtag] = Field(
        default_factory=list, max_length=social_sources.MAX_HASHTAGS
    )


def finish_check(state: State, body: CheckDoneIn, now: datetime) -> None:
    """Keep what a check found. The post's text is never touched.

    :raises SocialError: 409 when the run is unknown or stale.
    """
    check = state.checks.get(body.id)
    if check is None or not _is_live(check, body.run, now):
        raise SocialError(409, "that check is not current any more; nothing was recorded")
    check.finished_at, check.ok, check.error = now, True, None
    found = body.stored()
    state.check_results[body.id] = CheckResult(
        at=now,
        text_hash=check.text_hash,
        hashtags=body.hashtags,
        sources=found.sources,
        facts=found.facts,
    )


class RequestDoneIn(BaseModel):
    """``POST /social/requests/done``: the box's word that a claimed request ended."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SLOT_ID)
    run: str = Field(min_length=1, max_length=64)
    ok: bool
    error: str | None = Field(default=None, max_length=MAX_REQUEST_ERROR)


def _live_request(
    state: State, slot_id: str, run: str | None, now: datetime
) -> DraftRequest | None:
    """The slot's request when *run* is its current claim and still ``claimed``; else None.

    A claim past :data:`REQUEST_LOST` is lost: the daily run may have drafted the post since,
    so a slow drafter's draft, pictures or finish for it are stale too (review round 1).
    """
    req = state.draft_requests.get(slot_id)
    return req if req is not None and _is_live(req, run, now) else None


def _is_live(claim: Claim, run: str | None, now: datetime) -> bool:
    return run is not None and claim.run == run and request_state(claim, now) == "claimed"


def finish_request(state: State, body: RequestDoneIn, now: datetime) -> None:
    """Record how a claimed request ended, or that a claimed check failed.

    :raises SocialError: 409 when the run is unknown or stale (Reid asked again, or it ended);
        422 for a check that says it went well, which must send what it found instead.
    """
    req: Claim | None = _live_request(state, body.id, body.run, now)
    if req is None:
        check = state.checks.get(body.id)
        if check is not None and _is_live(check, body.run, now):
            if body.ok:
                raise SocialError(422, "a check that went well sends what it found (put-check)")
            req = check
    if req is None:
        raise SocialError(409, "that draft request is not current any more; nothing was recorded")
    error = (body.error or "").strip()[:MAX_REQUEST_ERROR] or None
    req.finished_at, req.ok, req.error = now, body.ok, error


def queue_dbx(state: State, slot_id: str, now: datetime) -> None:
    """Queue the tracker submit for a matching post's video, with the link the rule sends now.

    :raises SocialError: 404 unknown; 422 not a matching post; 409 not aired yet, or already
        queued, sending or done. A failed one may be sent again.
    """
    slot = _slot(state, slot_id)
    item = _anchor_item(state, slot)
    if item is None or not dbx_match(state, slot, item):
        raise SocialError(422, "that post is not a Databricks upload; nothing was queued")
    if not dbx_live(item, now):
        raise SocialError(409, "that video has not aired yet; send it once it is public")
    entry = state.dbx.get(item.video_id)
    if entry is not None and dbx_state(entry, now) != "failed":
        raise SocialError(409, "that video is already queued for or in the DBX Tracker")
    state.dbx[item.video_id] = DbxEntry(state="queued", link=dbx_link(state, item), at=now)


def _dbx_title(state: State, video_id: str) -> str:
    for reading in state.uploads.values():
        for item in reading.items:
            if item.video_id == video_id:
                return item.title
    return ""


def take_dbx(state: State, now: datetime) -> dict[str, Any]:
    """Hand the oldest queued submit (an expired claim counts) to the box once; ``{}`` if none."""
    for vid, entry in sorted(state.dbx.items(), key=lambda kv: kv[1].at):
        if dbx_state(entry, now) != "queued":
            continue
        entry.state, entry.run, entry.claimed_at = "claimed", secrets.token_hex(8), now
        return {"id": vid, "run": entry.run, "link": entry.link, "title": _dbx_title(state, vid)}
    return {}


class DbxDoneIn(BaseModel):
    """``POST /social/dbx/done``: the box's word that a claimed submit ended."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=VIDEO_ID)
    run: str = Field(min_length=1, max_length=64)
    ok: bool
    confirm: str | None = Field(default=None, max_length=MAX_DBX_TEXT)
    error: str | None = Field(default=None, max_length=MAX_DBX_TEXT)

    @field_validator("confirm", "error", mode="before")
    @classmethod
    def _clip(cls, value: object) -> object:
        # Clipped, not refused: a 422 here would leave a real submit unfinished.
        return value[:MAX_DBX_TEXT] if isinstance(value, str) else value


def finish_dbx(state: State, body: DbxDoneIn, now: datetime) -> None:
    """Record how a claimed submit ended. A claim past :data:`DBX_CLAIM_EXPIRES` that nobody
    took again still finishes, so a slow worker's submit is not sent twice.

    :raises SocialError: 409 when the run is not the entry's current claim.
    """
    entry = state.dbx.get(body.id)
    if entry is None or entry.state != "claimed" or entry.run != body.run:
        raise SocialError(409, "that tracker submit is not current any more; nothing was recorded")
    entry.state = "done" if body.ok else "failed"
    entry.at = now
    if body.ok:
        entry.confirm, entry.error = (body.confirm or "").strip() or None, None
    else:
        entry.confirm, entry.error = None, (body.error or "").strip() or "the submit failed"


class DbxKnownIn(BaseModel):
    """``POST /social/dbx/known``: video ids already in the tracker, from the worker's ledger."""

    model_config = ConfigDict(extra="forbid")

    ids: list[Annotated[str, Field(pattern=VIDEO_ID)]] = Field(
        min_length=1, max_length=MAX_DBX_KNOWN
    )


def mark_dbx_known(state: State, ids: list[str], now: datetime) -> int:
    """Mark each id done (any id, listed or not); a done one is left as it is. How many changed."""
    changed = 0
    for vid in ids:
        entry = state.dbx.get(vid)
        if entry is not None and entry.state == "done":
            continue
        state.dbx[vid] = DbxEntry(state="done", link=entry.link if entry else "", at=now)
        changed += 1
    return changed


def picture_allowed(state: State, slot_id: str) -> Slot:
    """The slot, when Reid may upload a picture for it: it exists, is open and has room.

    Checked on every part, so a full post is refused at part 0, not after the whole upload.

    :raises SocialError: 404 unknown, 409 posted or skipped, or holding :data:`MAX_VISUALS`
        pictures with none of Reid's to replace.
    """
    slot = _slot(state, slot_id)
    if slot.state != "planned":
        raise SocialError(409, "that post is closed; reopen it before adding a picture")
    made = state.visuals.get(slot_id)
    if made is not None and len(made.candidates) >= MAX_VISUALS and own_upload(made) is None:
        raise SocialError(409, f"that post holds {MAX_VISUALS} pictures, the most it may")
    return slot


def own_upload(made: VisualSet | None) -> MadeVisual | None:
    """Reid's uploaded picture among the post's pictures, if there is one."""
    if made is None:
        return None
    return next(
        (c for c in made.candidates if c.kind == "picture" and c.label == UPLOAD_LABEL), None
    )


def apply_upload(state: State, slot_id: str, sha: str, now: datetime) -> str:
    """Record Reid's uploaded picture as the post's chosen one; its candidate id.

    It replaces an earlier upload of his, else joins the made pictures, else starts the set.

    :raises SocialError: as :func:`picture_allowed`; 409 when the post holds
        :data:`MAX_VISUALS` pictures already.
    """
    picture_allowed(state, slot_id)
    made = state.visuals.get(slot_id)
    if made is None:
        own = MadeVisual(id="c1", kind="picture", label=UPLOAD_LABEL, sha=sha)
        state.visuals[slot_id] = VisualSet(candidates=[own], chosen="c1", by="reid", at=now)
        return "c1"
    found = own_upload(made)
    if found is not None:
        found.sha, found.motion, found.diagram_url = sha, False, None
    else:
        if len(made.candidates) >= MAX_VISUALS:
            raise SocialError(409, f"that post holds {MAX_VISUALS} pictures, the most it may")
        used = {c.id for c in made.candidates}
        cid = next(f"c{n}" for n in range(1, MAX_VISUALS + 1) if f"c{n}" not in used)
        found = MadeVisual(id=cid, kind="picture", label=UPLOAD_LABEL, sha=sha)
        made.candidates.append(found)
    made.chosen, made.own, made.by, made.at = found.id, False, "reid", now
    return found.id


class DraftIn(social_sources.SourcedIn):
    id: str = Field(pattern=SLOT_ID)
    text: str = Field(min_length=1, max_length=MAX_DRAFT)
    topic: str | None = Field(default=None, max_length=MAX_TOPIC)
    audit_ok: bool | None = None
    request: str | None = Field(default=None, max_length=64)
    """The run token of the "Draft it for me" request this answers (2026-12-04)."""


class DraftErrorIn(BaseModel):
    id: str = Field(pattern=SLOT_ID)
    error: str = Field(min_length=1, max_length=300)


def apply_drafts(
    state: State, drafts: list[DraftIn], errors: list[DraftErrorIn], now: datetime
) -> dict[str, list[str]]:
    """Write the weekly drafter's drafts; one by Reid, or edited, is never overwritten."""
    written: list[str] = []
    kept: list[str] = []
    for item in drafts:
        slot = state.slots.get(item.id)
        if slot is None or slot.state != "planned":
            kept.append(item.id)
            continue
        existing = state.drafts.get(item.id)
        if existing is not None and (existing.by == "reid" or existing.edited):
            kept.append(item.id)
            continue
        # A draft for a request must name its current claim: a stale run (Reid asked again,
        # or it ended) is ignored, and while a request is active so is a draft with no run,
        # such as the daily run's (2026-12-04).
        active = _request_active(state, item.id, now)
        if (item.request is not None or active) and (
            _live_request(state, item.id, item.request, now) is None
        ):
            kept.append(item.id)
            continue
        found = item.stored()
        state.drafts[item.id] = Draft(
            text=item.text,
            topic=item.topic,
            by="auto",
            at=now,
            audit_ok=item.audit_ok,
            sources=found.sources,
            facts=found.facts,
            written_hash=social_sources.text_hash(item.text),
        )
        # A check of the text this replaces says nothing about the new one.
        state.checks.pop(item.id, None)
        state.check_results.pop(item.id, None)
        slot.draft_error = None
        written.append(item.id)
    flagged: list[str] = []
    for err in errors:
        slot = state.slots.get(err.id)
        if slot is not None and slot.id not in state.drafts:
            slot.draft_error = err.error
            flagged.append(err.id)
    return {"written": written, "kept": kept, "errors_set": flagged}


class MediaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_id: str = Field(pattern=VIDEO_ID)
    full_video_id: str | None = Field(default=None, pattern=VIDEO_ID)
    li_file_name: str | None = Field(default=None, max_length=200, pattern=r"^[^/\\]+$")
    li_file_url: str | None = Field(default=None, pattern=SHAREPOINT_URL)
    full_file_name: str | None = Field(default=None, max_length=200, pattern=r"^[^/\\]+$")
    full_file_url: str | None = Field(default=None, pattern=SHAREPOINT_URL)


class MediaPost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[MediaIn] = Field(max_length=MAX_MEDIA_ITEMS)


def apply_media(state: State, body: MediaPost, now: datetime) -> dict[str, list[str]]:
    """Keep the box's per-Short media. A non-null field replaces; a null keeps what is stored."""
    shorts = {
        item.video_id
        for reading in state.uploads.values()
        for item in reading.items
        if item.kind == "short"
    }
    saved: list[str] = []
    ignored: list[str] = []
    for entry in body.items:
        if entry.video_id not in shorts:
            ignored.append(entry.video_id)
            continue
        have = state.media.get(entry.video_id)
        state.media[entry.video_id] = ShortMedia(
            full_video_id=entry.full_video_id or (have.full_video_id if have else None),
            li_file_name=entry.li_file_name or (have.li_file_name if have else None),
            li_file_url=entry.li_file_url or (have.li_file_url if have else None),
            # The full file's name and link go as a pair: a new link with no name clears the
            # old name, which named another file.
            # The same link sent again with no name keeps the name.
            full_file_name=entry.full_file_name
            or (
                have.full_file_name
                if have and (not entry.full_file_url or entry.full_file_url == have.full_file_url)
                else None
            ),
            full_file_url=entry.full_file_url or (have.full_file_url if have else None),
            at=now,
        )
        saved.append(entry.video_id)
    return {"saved": saved, "ignored": ignored}


class VisualIn(BaseModel):
    """One candidate from the drafter: the full JPEG and its picker preview, in base64."""

    model_config = ConfigDict(extra="forbid")

    kind: VisualKind
    label: str = Field(min_length=1, max_length=MAX_VISUAL_LABEL)
    full: str = Field(min_length=8, max_length=820_000)
    preview: str = Field(min_length=8, max_length=82_000)
    diagram_url: DiagramUrl = None
    style: VisualStyle | None = None

    @field_validator("label")
    @classmethod
    def _not_the_uploads(cls, value: str) -> str:
        if value == UPLOAD_LABEL:  # :func:`own_upload` knows Reid's upload by it
            raise ValueError(f"the label {UPLOAD_LABEL!r} is kept for the owner's own upload")
        return value


class VisualsIn(BaseModel):
    """``POST /social/visuals``: one post's candidates, best first (the first is preselected)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SLOT_ID)
    candidates: list[VisualIn] = Field(min_length=1, max_length=MAX_VISUALS)
    request: str | None = Field(default=None, max_length=64)
    """Pictures made for a draft request carry its run token (2026-12-04)."""
    replace: bool = False
    """Take the set in place of the one the post has (2026-12-24, :func:`_replaced`)."""


class VisualChoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SLOT_ID)
    choice: str = Field(pattern=r"^(c[0-5]|none)$")
    sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    """The made picture that was tapped: a replaced set uses the same ids (2026-12-24)."""


def visuals_allowed(
    state: State,
    slot_id: str,
    request: str | None = None,
    now: datetime | None = None,
    *,
    replace: bool = False,
) -> Slot:
    """The slot, when it may take made pictures: open, a tool or expert post, none yet. An own
    LinkedIn post takes them only from its current, still claimed draft request, named by
    *request*, and never once Reid has written or edited its text. Pictures any kind of post gets
    from a request answer to the same two checks (2026-12-21).

    With *replace* (2026-12-24) a post that has a set takes a new one, and an own post needs no
    request: its text is not touched, so whose it is does not matter.

    :raises SocialError: 404 unknown, 409 closed, already has a set, a stale request or Reid's
        text, 422 the wrong kind.
    """
    slot = _slot(state, slot_id)
    asked = (slot.kind == "own" and not replace) or (
        request is not None and slot.kind in REQUEST_PICTURES_FOR
    )
    if asked and slot.platform == "linkedin":
        req = _live_request(state, slot_id, request, now or utcnow())
        if req is None or not req.pictures:
            raise SocialError(409, "that draft request is not current any more; no pictures kept")
        draft = state.drafts.get(slot_id)
        if draft is not None and (draft.by == "reid" or draft.edited):
            raise SocialError(409, "that post has your text now; the box's pictures were not kept")
    elif replace and (slot.kind not in REQUEST_PICTURES_FOR or slot.platform != "linkedin"):
        raise SocialError(422, "only LinkedIn tool, expert and own posts take new pictures")
    elif not replace and (slot.kind not in VISUAL_KINDS_FOR or slot.platform != "linkedin"):
        raise SocialError(422, "only LinkedIn tool and expert posts take made pictures")
    if slot.state != "planned":
        raise SocialError(409, "that post is closed; reopen it first")
    if slot_id in state.visuals and not replace:
        raise SocialError(409, "that post already has its pictures")
    return slot


def _replaced(old: VisualSet, new: VisualSet) -> VisualSet:
    """*new* in the place of *old*. Reid's upload stays, last in the set, and the last new
    picture goes when there is no room for both. His upload, or no picture at all, stays his
    pick; a pick of an old made picture (or the tool's own) becomes the new first one."""
    upload = own_upload(old)
    if upload is not None:
        made = new.candidates[: MAX_VISUALS - 1]
        kept = upload.model_copy(update={"id": f"c{len(made) + 1}"})
        new.candidates = [*made, kept]
        if old.chosen == upload.id:
            new.chosen, new.by = kept.id, old.by
    if old.chosen == "none" and not old.own:
        new.chosen, new.by = "none", old.by
    return new


def apply_visuals(
    state: State,
    slot_id: str,
    made: list[tuple[str, str, str, str | None]],
    now: datetime,
    request: str | None = None,
    styles: Sequence[VisualStyle | None] = (),
    *,
    replace: bool = False,
) -> VisualSet:
    """Record a post's made pictures, ``(kind, label, sha, diagram_url)`` best first; the first
    is chosen. *styles* names their styles in the same order. *replace*: :func:`_replaced`."""
    visuals_allowed(state, slot_id, request, now, replace=replace)
    candidates = [
        MadeVisual(id=f"c{n}", kind=kind, label=label, sha=sha, diagram_url=url)  # type: ignore[arg-type]
        for n, (kind, label, sha, url) in enumerate(made, 1)
    ]
    for candidate, style in zip(candidates, styles, strict=False):
        candidate.style = style
    chosen = VisualSet(candidates=candidates, chosen="c1", at=now)
    if (old := state.visuals.get(slot_id)) is not None:
        chosen = _replaced(old, chosen)
    state.visuals[slot_id] = chosen
    return chosen


class VisualMotionIn(BaseModel):
    """``POST /social/visual-motion``: the animated GIF of one stored candidate, in base64."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=SLOT_ID)
    c: str = Field(pattern=CANDIDATE_ID)
    sha: str = Field(pattern=r"^[0-9a-f]{16}$")
    gif: str = Field(min_length=8, max_length=social_made.MAX_GIF_B64)


def motion_allowed(state: State, slot_id: str, candidate: str, sha: str) -> MadeVisual:
    """The candidate, when it may take a GIF.

    :raises SocialError: 404 unknown slot, no set or no such candidate; 409 another still,
        a GIF already there, or the post holds :data:`MAX_MOTION` already.
    """
    _slot(state, slot_id)
    made = state.visuals.get(slot_id)
    if made is None:
        raise SocialError(404, "this post has no made pictures yet; upload the set first")
    found = next((c for c in made.candidates if c.id == candidate), None)
    if found is None:
        raise SocialError(404, f"this post has no picture {candidate!r}")
    if found.sha != sha:
        raise SocialError(409, f"picture {candidate!r} is another still; the GIF was not stored")
    if found.motion:
        raise SocialError(409, f"picture {candidate!r} already has its motion")
    # Two candidates with the same still share one file name, so one GIF.
    if any(c.motion and c.sha == sha for c in made.candidates):
        raise SocialError(409, "another candidate with the same picture already has this GIF")
    if sum(c.motion for c in made.candidates) >= MAX_MOTION:
        raise SocialError(409, f"that post already has {MAX_MOTION} GIFs, the most it may hold")
    return found


def choose_visual(
    state: State, slot_id: str, choice: str, now: datetime, sha: str | None = None
) -> None:
    """Reid's pick of a post's picture, or ``none``. With *sha* the picture must still be that one.

    :raises SocialError: 404 unknown post or picture, 409 another picture has the id now.
    """
    slot = _slot(state, slot_id)
    made = state.visuals.get(slot_id)
    if made is None:
        raise SocialError(404, "this post has no made pictures yet; reload the card")
    own = choice == OWN_PICTURE and _only_upload(made) and bool(_own_picture(state, slot, now))
    if sha is not None and all((c.id, c.sha) != (choice, sha) for c in made.candidates):
        raise SocialError(409, "the pictures changed; reload the card")
    if not own and choice != "none" and all(c.id != choice for c in made.candidates):
        raise SocialError(404, f"this post has no picture {choice!r}; reload the card")
    made.chosen = "none" if own else choice
    made.own = own
    made.by = "reid"
    made.at = now


def kept_shas(state: State) -> dict[str, set[str]]:
    """Every stored picture still referenced, per slot (the store deletes the rest)."""
    return {sid: {c.sha for c in made.candidates} for sid, made in state.visuals.items()}


class RulesPatch(BaseModel):
    """``POST /v1/ae/social/rules``: any subset of the rules, validated as a whole."""

    model_config = ConfigDict(extra="forbid")

    video_li: bool | None = None
    video_community: bool | None = None
    short_li: bool | None = None
    short_li_days: int | None = None
    live_li: bool | None = None
    tool_every_days: int | None = None
    expert_per_week: int | None = None
    expert_weekday: int | None = None
    li_weekly_target: int | None = None
    max_per_day: int | None = None
    gap_days: int | None = None
    alarm_hhmm: str | None = None
    tz: str | None = None
    collab_page: str | None = None
    collab_words: list[str] | None = None


def apply_rules(state: State, patch: RulesPatch) -> None:
    merged = {**state.rules.model_dump(), **patch.model_dump(exclude_none=True)}
    state.rules = Rules.model_validate(merged)


class ToolsPost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tools: list[Tool] = Field(max_length=12)

    @field_validator("tools")
    @classmethod
    def _unique(cls, value: list[Tool]) -> list[Tool]:
        ids = [tool.id for tool in value]
        if len(set(ids)) != len(ids):
            raise ValueError("tool ids must be unique")
        return value


# ── the store ─────────────────────────────────────────────────────────────────────────────────

T = TypeVar("T")


class SocialStore(social_wait.Wakeable):
    """The state in a JSON file (memory only without a path); every change under one lock."""

    def __init__(self, path: Path | None = None) -> None:
        super().__init__()
        self._lock = threading.RLock()
        self._path = path
        self._memory = State()
        self._refs = social_refs.RefStore(
            None if path is None else path.parent / social_refs.DIR_NAME
        )
        self._sweep = True  # once after a start: a crash may have left a file without its row

    def _load(self) -> State:
        if self._path is None:
            return self._memory.model_copy(deep=True)
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return State()
        except OSError as exc:
            raise SocialSaveError(f"could not read {self._path}: {exc}") from exc
        try:
            return State.model_validate_json(text)
        except ValueError as exc:
            raise SocialSaveError(
                f"{self._path} is not a valid social file; fix or remove it"
            ) from exc

    def read(self) -> State:
        """The state; a file that cannot be read is an error, never a silent empty state."""
        with self._lock:
            return self._load()

    def mutate(self, change: Callable[[State], T], *, now: datetime | None = None) -> T:
        """Run *change* on the state, re-plan, save atomically; what *change* returned.

        :raises SocialError: When *change* refuses; nothing is saved.
        :raises SocialSaveError: When the file cannot be read or written.
        """
        with self._lock:
            state = self._load()
            held = set(state.refs)
            result = change(state)
            state = plan(state, now or utcnow())
            if self._path is None:
                self._memory = state
                self._saved(state, held)
                return result
            tmp: str | None = None
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=".ae-social-", dir=str(self._path.parent))
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(state.model_dump_json())
                os.replace(tmp, self._path)
            except OSError as exc:
                if tmp is not None:
                    with contextlib.suppress(OSError):
                        os.unlink(tmp)
                raise SocialSaveError(str(exc)) from exc
            self._saved(state, held)
            return result

    def _saved(self, state: State, held: set[str]) -> None:
        """After a save, under the lock: pasted pictures without a row go, and waiters wake."""
        if self._sweep or set(state.refs) != held:
            self._sweep = not self._refs.keep_only(set(state.refs))
        self._wake()

    def add_ref(self, data: bytes, *, now: datetime) -> str:
        """Keep one pasted picture; its id. File and row are written under the one lock.

        :raises MadeError: When the file cannot be written.
        :raises SocialSaveError: As :meth:`mutate`.
        """

        def change(state: State) -> str:
            ref = secrets.token_hex(8)
            self._sweep = True  # should the save fail, the next change deletes the file
            self._refs.put(ref, data)
            hold_ref(state, ref, now)
            return ref

        return self.mutate(change, now=now)

    def read_ref(self, slot_id: str, run: str, ref: str, *, now: datetime) -> bytes:
        """One pasted picture for the box that holds its request.

        :raises SocialError: As :func:`ref_allowed`.
        :raises MadeError: When the file is gone or unreadable.
        """
        with self._lock:
            ref_allowed(self._load(), slot_id, run, ref, now)
            return self._refs.read(ref)


def _default_path() -> Path | None:
    raw = (os.environ.get(STATE_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    if STATE_FILE_ENV in os.environ:
        return None
    if DATA_DIR.is_dir():
        return DATA_DIR / DATA_FILE_NAME
    return None


def state_file() -> Path | None:
    """Where the state is saved (None: memory only); the made pictures sit beside it."""
    return _default_path()


_store: SocialStore | None = None
_store_lock = threading.Lock()


def store() -> SocialStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = SocialStore(_default_path())
        return _store


def reset_store(replacement: SocialStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


__all__ = [
    "CHANNELS",
    "CHANNEL_IDS_ENV",
    "RESPONSE_CAP",
    "STATE_FILE_ENV",
    "TOOLS_ENV",
    "Asked",
    "ChannelPost",
    "CheckDoneIn",
    "CheckRequest",
    "CheckResult",
    "DbxDoneIn",
    "DbxEntry",
    "DbxKnownIn",
    "Draft",
    "DraftErrorIn",
    "DraftIn",
    "DraftRequest",
    "Item",
    "MadeVisual",
    "NewPostIn",
    "Posted",
    "RefPicture",
    "RequestDoneIn",
    "RequestOptions",
    "Rules",
    "RulesPatch",
    "Slot",
    "SocialError",
    "SocialSaveError",
    "SocialStore",
    "State",
    "Tool",
    "ToolsPost",
    "UploadsPost",
    "VisualChoiceIn",
    "VisualIn",
    "VisualMotionIn",
    "VisualSet",
    "VisualsIn",
    "add_expert",
    "add_post",
    "apply_drafts",
    "apply_rules",
    "apply_upload",
    "apply_uploads",
    "apply_visuals",
    "cancel_request",
    "channel_ids",
    "choose_visual",
    "clean_request_note",
    "clean_request_topic",
    "dbx_link",
    "dbx_live",
    "dbx_match",
    "dbx_state",
    "edit_draft",
    "finish_check",
    "finish_dbx",
    "finish_request",
    "gaps",
    "hold_ref",
    "kept_shas",
    "made_target",
    "mark_dbx_known",
    "mark_posted",
    "motion_allowed",
    "motion_target",
    "own_upload",
    "picture_allowed",
    "plan",
    "queue_again",
    "queue_check",
    "queue_dbx",
    "queue_request",
    "ref_allowed",
    "reopen",
    "request_state",
    "reschedule",
    "reset_store",
    "score",
    "skip",
    "slot_detail",
    "state_file",
    "store",
    "take_check",
    "take_dbx",
    "take_request",
    "takeable",
    "title_word",
    "topic_from_note",
    "utcnow",
    "view",
    "visuals_allowed",
    "week_context",
]
