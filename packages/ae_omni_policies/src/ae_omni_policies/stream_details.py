"""A livestream's YouTube details and the channel report: the server (2026-12-31).

Why: the draft of a stream's title, description, tags, playlists and settings was made on GitHub
from a guest's mail, which then sat in an issue. The box now makes the draft. This keeps it, takes
Reid's "Draft" and "Put it on YouTube" presses, hands each job to the box once and records how it
ended. It also keeps the last channel reports the box pushes. Nothing here writes to YouTube, and
the guest's mail never comes here. :mod:`.stream_details_relay` is the box's side and
:mod:`.router` the HTTP side.

State is one JSON file (``AE_STREAM_DETAILS_FILE``, default ``/data/ae-stream-details.json``, an
empty value keeps it in memory). The card, lock, save and errors are :mod:`.videos`'. The stream
list is read (:func:`streams`) before the store's lock is taken, never under it. Guest mail,
titles and drafts are data: plain text, never logged.
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import pairwise
from typing import Annotated, Any, Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
)

from ae_omni_policies import livestreams, videos
from ae_omni_policies import shorts_review as shorts

_logger = logging.getLogger(__name__)

FILE_ENV = "AE_STREAM_DETAILS_FILE"
DATA_FILE_NAME = "ae-stream-details.json"

JOB_ID = r"^s_[0-9a-f]{8,32}$"
_VIDEO = re.compile(videos.VIDEO_ID)

SILENCE = {"draft": timedelta(hours=1), "publish": timedelta(hours=2)}
DISMISSED_KEPT = timedelta(days=30)
KEPT = timedelta(days=200)
MAX_IDS = 20

MAX_TITLE = 100  # UTF-16 units, as JavaScript counts
MAX_DESCRIPTION_BYTES = 5000  # UTF-8 bytes, as YouTube counts
MAX_TAGS = 500  # as YouTube counts them
MAX_PLAYLISTS = 10
MAX_IDEA = 140
_SPACE = re.compile(r"[\s\ufeff]")  # what JavaScript's \s matches, as the box counts a tag

MAX_REPORT_BYTES = 256 * 1024
MAX_REPORT_TEXT = 60 * 1024
REPORTS_KEPT = 6
TEXT_UNITS = 27_000  # one part of a report's text, as JSON; the rest of the answer fits beside it

NO_WORD = "No word from the job. Look at the stream on YouTube, then press again."
NOT_LISTED = "This stream is no longer on the list."
AIRED = "This stream has already aired."
NO_MAIL = "The guest has no mail address yet."
NO_HOST = "Pick the host first."
NO_SCHEDULE = "The schedule could not be read. Try again in a minute."
NO_STREAM = "No YouTube event on the schedule for this video."
BUSY = "This has already been answered"
OTHER_CHANNEL = "This draft was made for the other channel. Draft it again."
DATE_PASSED = "The blog date has passed. Pick a new one."
DATE_LATE = "The blog date is after the day of the stream. Pick a new one."
_OPEN = ("asked", "drafting", "queued", "sent")
_HELD = {"drafting": "draft", "sent": "publish"}  # state to the kind of job the box holds
_HOSTS = {"reid": "reid", "steve": "steve", "joint": "both"}


def units(text: str) -> int:
    """The length JavaScript gives *text* (UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


# ── the stream list ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Stream:
    video: str
    channel: str
    day: date
    start: datetime | None
    host: str | None  # "reid", "steve" or "both"
    guest_email: str | None

    def aired(self, now: datetime) -> bool:
        if self.start is not None:
            return now >= self.start
        return self.day < now.astimezone(livestreams.PACIFIC).date()


def video_id(url: str | None) -> str | None:
    """The video id in a stored YouTube address."""
    if not url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    path = [p for p in parts.path.split("/") if p]
    if parts.hostname == "youtu.be":
        found = path[:1]
    elif (parts.hostname or "").endswith("youtube.com"):
        found = parse_qs(parts.query).get("v") or [
            p for before, p in pairwise(path) if before in ("live", "video")
        ]
    else:
        return None
    return found[0] if found and _VIDEO.match(found[0]) else None


async def streams(*, stale: bool = False) -> dict[str, Stream] | None:
    """Every stream of the livestream list that has a YouTube event, by video id; ``None`` when
    the list could not be read. A failed refresh counts as that, unless *stale* (the plain views)
    accepts the last good list. Takes no lock of this store."""
    snapshot, overrides, error = await livestreams.service().current()
    if snapshot is None or (error is not None and not stale):
        return None
    out: dict[str, Stream] = {}
    for key, raw in sorted(snapshot.slots.items()):
        slot = livestreams.effective(raw, overrides)
        day = livestreams.slot_date(slot)
        video = video_id(livestreams.link(slot.get("youtubeBroadcastUrl")))
        if day is None or video is None or slot.get("isVacation"):
            continue
        channel = key[:2]
        host = _HOSTS.get(str(slot.get("host")))
        if host is None and channel == "hc":
            host = "reid"  # as the stream's page shows it
        out[video] = Stream(
            video=video,
            channel=channel,
            day=day,
            start=livestreams.start_moment(slot),
            host=host,
            guest_email=livestreams.clean(slot.get("guestEmail"), 254)
            if slot.get("isFilled")
            else None,
        )
    return out


# ── what the box sends ────────────────────────────────────────────────────────


def _text(limit: int, *, lines: bool = False) -> Any:
    """A string of at most *limit* UTF-16 units without control characters."""

    def check(value: str) -> str:
        if lines:
            value = value.replace("\r\n", "\n")
        value.encode("utf-8")  # a lone surrogate is refused (UnicodeError is a ValueError)
        rest = value.replace("\n", "").replace("\t", "") if lines else value
        if shorts._CONTROL.search(rest) or (not lines and ("\n" in value or "\r" in value)):
            raise ValueError("has a control character")
        if units(value) > limit:
            raise ValueError(f"is over {limit} characters")
        return value

    return Annotated[str, AfterValidator(check)]


def _total(limit: int) -> Any:
    def check(values: list[str]) -> list[str]:
        if sum(units(v) for v in values) > limit:
            raise ValueError(f"is over {limit} characters together")
        return values

    return AfterValidator(check)


def _day(value: str | None) -> str | None:
    if value is not None:
        date.fromisoformat(value)
    return value


Day = Annotated[str, Field(pattern=videos._DATE), AfterValidator(_day)]


class Mail(videos._Strict):
    sender: _text(254) = Field(alias="from")
    at: videos.Moment

    _at = field_validator("at")(videos.check_moment)


class Setting(videos._Strict):
    label: _text(40)
    now: _text(40)
    then: _text(40)


class Blog(videos._Strict):
    date: Day | None = None
    host: Literal["reid", "steve", "both"]


class Note(videos._Strict):
    field: Literal["title", "description", "tags", "playlists", "settings", "blog"]
    text: _text(200)


class Draft(videos._Strict):
    made_at: videos.Moment
    mail: Mail
    title: _text(200)
    description: _text(MAX_DESCRIPTION_BYTES, lines=True)
    tags: Annotated[list[_text(100)], Field(max_length=60), _total(600)]
    playlists: list[_text(150)] = Field(max_length=MAX_PLAYLISTS)
    playlist_choices: Annotated[list[_text(150)], Field(max_length=40), _total(2200)]
    settings: list[Setting] = Field(default_factory=list, max_length=12)
    blog: Blog | None = None
    notes: list[Note] = Field(default_factory=list, max_length=12)
    sha256: str = Field(pattern=shorts.SHA256)

    _made_at = field_validator("made_at")(videos.check_moment)

    @field_validator("description")
    @classmethod
    def _bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
            raise ValueError(f"is over {MAX_DESCRIPTION_BYTES} bytes")
        return value


class Done(videos._Strict):
    settings: list[_text(40)] = Field(default_factory=list, max_length=12)
    playlists: list[_text(150)] = Field(default_factory=list, max_length=MAX_PLAYLISTS)
    blog: StrictBool = False
    warnings: list[_text(200)] = Field(default_factory=list, max_length=8)


class FinishIn(BaseModel):
    """``POST /videos/streams/finish``. The note is clipped, not refused."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=JOB_ID)
    run: str = Field(pattern=shorts.RUN_TOKEN)
    ok: StrictBool
    note: str | None = None
    draft: Draft | None = None
    done: Done | None = None


Number = Annotated[float, Field(ge=-1e12, le=1e12, allow_inf_nan=False)] | None


class Usual(videos._Strict):
    views: Number = None
    hours: Number = None
    subs: Number = None


def _one_line(value: Any) -> Any:
    """An idea as one line of at most :data:`MAX_IDEA` units: cut, so the report is not lost."""
    if not isinstance(value, str):
        return value
    line = " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", value).split())
    cut = line.encode("utf-16-le", "surrogatepass")[: 2 * MAX_IDEA]
    return cut.decode("utf-16-le", "ignore")  # "ignore" drops half a pair at the cut


class Channel(Usual):
    gained: Number = None
    lost: Number = None
    usual: Usual | None = None
    ideas: list[Annotated[_text(MAX_IDEA), BeforeValidator(_one_line)]] = Field(
        default_factory=list, max_length=3
    )


class Report(videos._Strict):
    version: Literal[1]
    date: Day
    next: Day | None = None
    channels: dict[Literal["ae", "hc"], Channel] = Field(default_factory=dict)
    text: _text(MAX_REPORT_TEXT, lines=True)
    url: Annotated[str, Field(max_length=300, pattern=r"^https://github\.com/[!-~]*$")]

    @field_validator("text")
    @classmethod
    def _bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > MAX_REPORT_TEXT:
            raise ValueError(f"is over {MAX_REPORT_TEXT // 1024} KB")
        return value


# ── the store ─────────────────────────────────────────────────────────────────


class DetailsStore(shorts.ReviewStore):
    """``rows``: video to a record (:func:`_blank`); ``reports``: newest first; ``seq``: the
    number of the last press, which orders the queue."""

    KEY = "rows"
    WHAT = "stream details"

    def _sweep(self, state: dict[str, Any], now: datetime) -> list[str]:
        for video, record in list(state["rows"].items()):
            gone = record["dismissed_at"]
            if gone and now - shorts._parse(gone) > DISMISSED_KEPT:
                record["draft"], record["dismissed_at"] = None, None
                record["rev"] += 1
            if record["state"] not in _OPEN and now - shorts._parse(record["changed_at"]) > KEPT:
                del state["rows"][video]
        return []


_store: DetailsStore | None = None
_store_lock = threading.Lock()


def store() -> DetailsStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = DetailsStore(shorts.env_path(FILE_ENV, DATA_FILE_NAME))
        return _store


def reset_store(replacement: DetailsStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


def _blank() -> dict[str, Any]:
    return {
        "state": "none",
        "rev": 0,
        "draft": None,
        "channel": None,  # of the draft
        "job": None,  # {id, run, kind, seq, channel, host, guest_email, content, taken_at}
        "lost": None,  # the job given up for silence: its end still counts
        "note": "",
        "done": None,
        "done_at": None,
        "dismissed_at": None,
        "changed_at": None,
    }


def _touch(record: dict[str, Any], now: datetime) -> None:
    record["rev"] += 1
    record["changed_at"] = shorts._iso(now)


def _lapse(record: dict[str, Any], now: datetime) -> None:
    """End a job the box took and then said nothing about. It is never handed out again."""
    kind = _HELD.get(record["state"])
    if kind and now - shorts._parse(record["job"]["taken_at"]) > SILENCE[kind]:
        record["lost"], record["job"] = record["job"], None
        record["state"], record["note"] = "failed", NO_WORD
        _touch(record, now)
        record["lost"]["lapsed_rev"] = record["rev"]


# ── views ─────────────────────────────────────────────────────────────────────


def can_draft(stream: Stream, now: datetime) -> dict[str, Any]:
    why = AIRED if stream.aired(now) else NO_MAIL if not stream.guest_email else ""
    why = why or ("" if stream.host else NO_HOST)
    return {"ok": not why, "why": why}


def _view(record: dict[str, Any], stream: Stream, now: datetime) -> dict[str, Any]:
    """One record as the page gets it: never a job or its run token."""
    state = record["state"]
    done = state == "done"
    return {
        "video": stream.video,
        "channel": stream.channel,
        "state": state,
        "rev": record["rev"],
        "draft": None if state == "none" or done else record["draft"],
        "kept": state == "none" and record["dismissed_at"] is not None,  # "Open the draft"
        "note": record["note"],
        "done": record["done"] if done else None,
        "done_at": record["done_at"] if done else None,
        "can_draft": can_draft(stream, now),
    }


def _known(known: Mapping[str, Stream] | None, video: str) -> Stream:
    if known is None:
        raise videos.VideosError(503, NO_SCHEDULE)
    if video not in known:
        raise videos.VideosError(404, NO_STREAM)
    return known[video]


def view(
    video: str, known: Mapping[str, Stream] | None, now: datetime | None = None
) -> dict[str, Any]:
    now = now or shorts.utcnow()
    stream = _known(known, video)
    record = store().read()["rows"].get(video) or _blank()
    _lapse(record, now)  # as the next click will find it
    return _view(record, stream, now)


def summary(
    ids: str, known: Mapping[str, Stream] | None, now: datetime | None = None
) -> dict[str, Any]:
    """``{video: {state, needs}}`` for the stream list's rows. ``needs``: the parts of a ready
    draft that carry a note, 1 for a failed job, else 0 (0 for an aired stream)."""
    now = now or shorts.utcnow()
    asked = [i for i in ids.split(",") if i]
    if len(asked) > MAX_IDS or not all(_VIDEO.match(i) for i in asked):
        raise videos.VideosError(400, f"ids is at most {MAX_IDS} video ids, comma separated")
    rows = store().read()["rows"]
    out: dict[str, Any] = {}
    for video in asked:
        record = rows.get(video) or _blank()
        _lapse(record, now)
        state, needs = record["state"], 0
        stream = (known or {}).get(video)
        if stream is None or not stream.aired(now):
            if state == "ready" and record["draft"]:
                needs = len({n["field"] for n in record["draft"]["notes"]})
            elif state == "failed":
                needs = 1
        out[video] = {"state": state, "needs": needs}
    return out


# ── operations: the clicks ────────────────────────────────────────────────────


class RevIn(BaseModel):
    """``POST /videos/streams/{video}/draft``, ``/dismiss`` and ``/reopen``."""

    model_config = ConfigDict(extra="forbid")

    rev: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]


class PublishIn(RevIn):
    """``POST /videos/streams/{video}/publish``. The limits here only bound the body; the rules
    with a sentence are :func:`content`'s."""

    sha256: str = Field(pattern=shorts.SHA256)
    title: str = Field(max_length=1000)
    description: str = Field(max_length=20_000)
    tags: list[Annotated[str, Field(max_length=600)]] = Field(max_length=200)
    playlists: list[Annotated[str, Field(max_length=150)]] = Field(max_length=60)
    blog: Blog | None


def _bad(why: str) -> videos.VideosError:
    return videos.VideosError(400, why)


def _plain(value: str, what: str, *, lines: bool = False) -> str:
    rest = value.replace("\n", "").replace("\t", "") if lines else value
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise _bad(f"{what} has a broken character.") from None
    if shorts._CONTROL.search(rest) or (not lines and ("\n" in value or "\r" in value)):
        raise _bad(f"{what} has a line break or a control character.")
    if "<" in value or ">" in value:
        raise _bad(f"{what} has < or >.")
    return value


def content(body: PublishIn, draft: dict[str, Any], stream: Stream, today: date) -> dict[str, Any]:
    """What goes to YouTube, exactly as sent, or a 400 whose sentence names the field."""
    title = _plain(body.title.strip(), "The title")
    if not 1 <= units(title) <= MAX_TITLE:
        raise _bad(f"The title must be 1 to {MAX_TITLE} characters.")
    description = _plain(body.description.replace("\r\n", "\n"), "The description", lines=True)
    if len(description.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
        raise _bad(
            f"The description is over {MAX_DESCRIPTION_BYTES} bytes as YouTube counts them."
        )
    tags = [_plain(t.strip(), "A tag in tags") for t in body.tags]
    if not all(tags) or any("," in t for t in tags):
        raise _bad("A tag in tags is empty or has a comma.")
    # YouTube quotes a tag with a space and counts the commas between tags
    size = sum(units(t) + (2 if _SPACE.search(t) else 0) for t in tags) + max(len(tags) - 1, 0)
    if size > MAX_TAGS or len(tags) > 60:
        raise _bad(f"The tags are over {MAX_TAGS} characters as YouTube counts them.")
    chosen = list(dict.fromkeys(body.playlists))
    if not set(chosen) <= set(draft["playlist_choices"]) | set(draft["playlists"][:1]):
        raise _bad("The playlists name one this channel does not offer.")
    if draft["playlists"]:
        always = draft["playlists"][0]  # the box puts the channel's own first
        if always not in chosen:
            raise _bad(f"The playlists must keep {always}.")
        chosen.sort(key=lambda name: name != always)
    if len(chosen) > MAX_PLAYLISTS:
        raise _bad(f"The playlists are more than {MAX_PLAYLISTS}.")
    blog = body.blog.model_dump(mode="json") if body.blog else None
    if blog is not None:
        if stream.channel != "ae":
            raise _bad("The blog announcement is for AE streams only.")
        if blog["date"] and not today <= date.fromisoformat(blog["date"]) <= stream.day:
            raise _bad("The blog date must be from today to the day of the stream.")
    return {
        "title": title,
        "description": description,
        "tags": tags,
        "playlists": chosen,
        "blog": blog,
        "settings": draft["settings"],  # the rows he approved; the box writes only these
    }


def _click(
    video: str, known: Mapping[str, Stream] | None, rev: int, change: Any, now: datetime
) -> dict[str, Any]:
    """Run *change* on the stream's record and answer with its view; a 409 carries it too."""
    stream = _known(known, video)

    def run(state: dict[str, Any]) -> dict[str, Any]:
        record = state["rows"].setdefault(video, _blank())
        _lapse(record, now)
        why = AIRED if stream.aired(now) else videos.DRAFT_CHANGED if record["rev"] != rev else ""
        if why:
            raise videos.VideosError(409, why)
        change(state, record, stream)
        _touch(record, now)
        return _view(record, stream, now)

    try:
        return store().mutate(run, now=now)
    except videos.VideosError as exc:
        if exc.status != 409:
            raise
        raise videos.VideosError(409, exc.message, state=view(video, known, now)) from None


def _queue(
    state: dict[str, Any],
    record: dict[str, Any],
    kind: str,
    stream: Stream,
    job_content: dict[str, Any] | None,
) -> None:
    """A new job, bound to the channel, host and guest the person saw."""
    state["seq"] = state.get("seq", 0) + 1
    record["job"] = {
        "id": "s_" + secrets.token_hex(8),
        "run": None,
        "kind": kind,
        "seq": state["seq"],
        "channel": stream.channel,
        "host": stream.host,
        "guest_email": stream.guest_email,
        "content": job_content,
        "taken_at": None,
    }
    record["state"] = "asked" if kind == "draft" else "queued"
    record["note"], record["done"], record["done_at"], record["dismissed_at"] = (
        "",
        None,
        None,
        None,
    )


def ask_draft(
    video: str, known: Mapping[str, Stream] | None, body: RevIn, now: datetime | None = None
) -> dict[str, Any]:
    now = now or shorts.utcnow()

    def change(state: dict[str, Any], record: dict[str, Any], stream: Stream) -> None:
        if record["state"] in _OPEN:
            raise videos.VideosError(409, BUSY)
        if not (ready := can_draft(stream, now))["ok"]:
            raise videos.VideosError(409, ready["why"])
        _queue(state, record, "draft", stream, None)

    result = _click(video, known, body.rev, change, now)
    _logger.info("stream details: draft asked video=%r", video)
    return result


def publish(
    video: str, known: Mapping[str, Stream] | None, body: PublishIn, now: datetime | None = None
) -> dict[str, Any]:
    now = now or shorts.utcnow()

    def change(state: dict[str, Any], record: dict[str, Any], stream: Stream) -> None:
        draft = record["draft"]
        if record["state"] not in ("ready", "failed") or draft is None:
            raise videos.VideosError(409, BUSY)
        if draft["sha256"] != body.sha256:
            raise videos.VideosError(409, videos.DRAFT_CHANGED)
        if record["channel"] != stream.channel:
            raise videos.VideosError(409, OTHER_CHANNEL)
        today = now.astimezone(livestreams.PACIFIC).date()
        sent = content(body, draft, stream, today)
        record["draft"] = {**draft, **sent}  # what he typed stays if the job fails
        _queue(state, record, "publish", stream, sent)

    result = _click(video, known, body.rev, change, now)
    _logger.info("stream details: publish queued video=%r", video)
    return result


def dismiss(
    video: str, known: Mapping[str, Stream] | None, body: RevIn, now: datetime | None = None
) -> dict[str, Any]:
    """ "Not now": back to none, the draft kept for 30 days."""
    now = now or shorts.utcnow()

    def change(_state: dict[str, Any], record: dict[str, Any], _stream: Stream) -> None:
        if record["state"] not in ("ready", "failed"):
            raise videos.VideosError(409, BUSY)
        record["state"], record["note"] = "none", ""
        record["dismissed_at"] = shorts._iso(now) if record["draft"] else None

    return _click(video, known, body.rev, change, now)


def reopen(
    video: str, known: Mapping[str, Stream] | None, body: RevIn, now: datetime | None = None
) -> dict[str, Any]:
    now = now or shorts.utcnow()

    def change(_state: dict[str, Any], record: dict[str, Any], _stream: Stream) -> None:
        gone = record["dismissed_at"]
        if record["state"] != "none" or not gone or now - shorts._parse(gone) > DISMISSED_KEPT:
            raise videos.VideosError(409, "There is no draft to open.")
        record["state"], record["dismissed_at"] = "ready", None

    return _click(video, known, body.rev, change, now)


# ── operations: the box ───────────────────────────────────────────────────────


def take(known: Mapping[str, Stream] | None, now: datetime | None = None) -> dict[str, Any]:
    """The oldest waiting job, ``{}`` when none or when the schedule could not be read (nothing
    is ended then). A job whose stream left the list or aired ends as failed, as do a publish whose
    channel or blog date no longer fits and a draft whose stream lost the guest address or host.
    A draft job otherwise takes channel, host and guest address as they are now."""
    now = now or shorts.utcnow()

    def why_ended(video: str, job: dict[str, Any]) -> str:
        stream = known.get(video) if known is not None else None
        if stream is None:
            return NOT_LISTED
        if stream.aired(now):
            return AIRED
        if job["kind"] == "draft":
            return can_draft(stream, now)["why"]
        if stream.channel != job["channel"]:
            return OTHER_CHANNEL
        blog = (job["content"] or {}).get("blog") or {}
        if not blog.get("date"):
            return ""
        day = date.fromisoformat(blog["date"])
        if day < now.astimezone(livestreams.PACIFIC).date():
            return DATE_PASSED
        return DATE_LATE if day > stream.day else ""

    def change(state: dict[str, Any]) -> dict[str, Any]:
        found: list[tuple[int, str, dict[str, Any]]] = []
        for video, record in state["rows"].items():
            _lapse(record, now)
            if known is None or record["state"] not in ("asked", "queued"):
                continue
            if why := why_ended(video, record["job"]):
                record["state"], record["note"], record["job"] = "failed", why, None
                _touch(record, now)
                _logger.info("stream details: job ended video=%r", video)
            else:
                found.append((record["job"]["seq"], video, record))
        if not found:
            return {}
        _seq, video, record = min(found, key=lambda f: f[:2])
        job = record["job"]
        if job["kind"] == "draft":
            now_is = known[video]
            job["channel"], job["host"] = now_is.channel, now_is.host
            job["guest_email"] = now_is.guest_email
        job["run"] = "r_" + secrets.token_hex(8)
        job["taken_at"] = shorts._iso(now)
        record["state"] = "drafting" if job["kind"] == "draft" else "sent"
        _touch(record, now)
        out = {k: job[k] for k in ("id", "run", "kind", "channel", "guest_email", "host")}
        out["video"] = video
        if job["kind"] == "publish":
            out["content"] = job["content"]
        return out

    return store().mutate(change, now=now)


def finish(body: FinishIn, now: datetime | None = None) -> dict[str, Any]:
    """Record how a taken job ended. The end of a job given up for silence counts until Reid
    presses again; after that a late draft is taken and thrown away, any other late end refused.

    :raises videos.VideosError: 409 when the job is unknown or ended, or the run is stale; 400
        for a good draft job without its draft.
    """
    now = now or shorts.utcnow()
    note = (body.note or "").strip()[: videos.MAX_NOTE]
    stale = videos.VideosError(409, "that job is not current any more; nothing was recorded")

    def change(state: dict[str, Any]) -> dict[str, Any]:
        for video, record in state["rows"].items():
            _lapse(record, now)
            job, late = record["job"], False
            if job is None or job["id"] != body.id:
                job, late = record["lost"], True
            if job is None or job["id"] != body.id:
                continue
            if job["run"] is None or job["run"] != body.run:
                break
            draft_job = job["kind"] == "draft"
            if body.ok and draft_job and body.draft is None:
                raise _bad("the finish of a good draft job needs the draft")
            # a late end moves the state only while the record still shows that silence
            current = not late or record["rev"] == job["lapsed_rev"]
            if late and not current:
                if not (draft_job and body.ok):
                    break
                record["lost"] = None  # what he has now is newer than this draft
                return {"ok": True}
            if draft_job and body.ok:
                record["draft"] = body.draft.model_dump(mode="json", by_alias=True)
                record["channel"] = job["channel"]
                record["dismissed_at"] = None
            if not body.ok:
                record["state"], record["note"] = "failed", note or "The job failed."
            elif draft_job:
                record["state"], record["note"] = "ready", note
            else:
                record["state"], record["note"] = "done", note
                record["done"] = (body.done or Done()).model_dump(mode="json")
                record["done_at"] = shorts._iso(now)
            record["lost" if late else "job"] = None
            _touch(record, now)
            _logger.info("stream details: finished video=%r state=%r", video, record["state"])
            return {"ok": True}
        raise stale

    return store().mutate(change, now=now)


# ── the channel report ────────────────────────────────────────────────────────


def put_report(raw: bytes, now: datetime | None = None) -> dict[str, Any]:
    """Keep the report among the newest :data:`REPORTS_KEPT` by date; the same date replaces."""
    report = videos.load_packet(raw, Report, MAX_REPORT_BYTES)
    now = now or shorts.utcnow()
    if date.fromisoformat(report.date) > (now + timedelta(days=1)).date():
        raise _bad("the report's date is in the future; check the clock of the sending machine")

    def change(state: dict[str, Any]) -> dict[str, Any]:
        kept = [r for r in state.get("reports", []) if r["date"] != report.date]
        kept.append(report.model_dump(mode="json", exclude={"version"}))
        kept.sort(key=lambda r: r["date"], reverse=True)
        state["reports"] = kept[:REPORTS_KEPT]
        return {"ok": True}

    return store().mutate(change, now=now)


def chunks(text: str, limit: int = TEXT_UNITS) -> list[str]:
    """*text* in parts whose JSON form is at most *limit* UTF-16 units, cut at line ends where
    one fits."""
    out: list[str] = []
    part, size = "", 0
    for line in text.splitlines(keepends=True):
        cost = sum(2 if c in '"\\\n\t' else units(c) for c in line)
        if size + cost <= limit:
            part, size = part + line, size + cost
            continue
        if part:
            out.append(part)
        part, size = "", 0
        for char in line:
            step = 2 if char in '"\\\n\t' else units(char)
            if size + step > limit:
                out.append(part)
                part, size = "", 0
            part, size = part + char, size + step
    out.append(part)
    return out


def report(day: str | None = None, part: int = 1) -> dict[str, Any]:
    """One report (the newest without *day*) with one part of its text, and the dates there are."""
    reports = store().read().get("reports", [])
    dates = [r["date"] for r in reports]
    if not reports and day is None:
        return {"date": None, "dates": []}
    found = next((r for r in reports if day is None or r["date"] == day), None)
    if found is None:
        raise videos.VideosError(404, "No report of that date.")
    texts = chunks(found["text"])
    if part > len(texts):
        raise videos.VideosError(404, "The report has no such part.")
    return {**found, "text": texts[part - 1], "part": part, "parts": len(texts), "dates": dates}
