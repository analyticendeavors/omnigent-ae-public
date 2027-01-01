"""Shorts review: the server's store for the livestream Shorts review packets (2026-12-19).

Why: livestream Shorts were reviewed in one GitHub issue per stream. The review moves to the
Admin Center (Reid) and the Streams site (Steve); this module is everything under both pages:
the packet the box pushes, its media, the decisions, the publish and fix jobs the box takes
and the reply it gives back. ``.scratch/CONTRACT.md`` of the pull request fixes the shapes;
:mod:`.shorts_relay` is the box's side and :mod:`.router` and :mod:`.streams_site` the HTTP side.

State is one JSON file (``AE_SHORTS_REVIEW_FILE``, default ``/data/ae-shorts-review.json``, an
empty value keeps it in memory), changed only under one lock and saved atomically. Media sits
under ``AE_SHORTS_REVIEW_DIR`` (default ``/data/ae-shorts-review``), one folder per video; a
stream whose last job finished ``done`` loses its media after :data:`MEDIA_KEEP_DAYS` days and its
record after :data:`RECORD_KEEP_DAYS`.

Everything the box sends is data: text is stored and returned as text, ids come only from the
patterns below, and a media file is kept only when its sha256 is the one the packet declared.
The card is private like Social: ``AE_PRIVATE_CARDS`` must list :data:`CARD_ID`.

``title_case_problems`` and the link check are copied from the box's ``shorts_lib.py`` (checked
against a copy of it on 2026-12-19), so the server refuses what the box refuses and no more; the
box stays the final check.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, BinaryIO, Literal, TypeVar
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)

from ae_omni_policies import admin_cards

T = TypeVar("T")

CARD_ID = "shorts_review"
FILE_ENV = "AE_SHORTS_REVIEW_FILE"
DIR_ENV = "AE_SHORTS_REVIEW_DIR"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-shorts-review.json"
DATA_DIR_NAME = "ae-shorts-review"

VIDEO_ID = r"^[A-Za-z0-9_-]{6,20}$"
CLIP_ID = r"^c[0-9]{2,3}$"
JOB_ID = r"^j_[0-9a-f]{8,32}$"
RUN_TOKEN = r"^r_[0-9a-f]{8,32}$"
SHA256 = r"^[0-9a-f]{64}$"
YOUTUBE_ID = r"^[A-Za-z0-9_-]{6,20}$"
_VIDEO_RE = re.compile(VIDEO_ID)
_CLIP_RE = re.compile(CLIP_ID)

MAX_PACKET_BYTES = 512 * 1024
MAX_CLIPS = 10
MAX_TEXT = 5000
MAX_TITLE = 100
MAX_ROWS = 25
MAX_STREAMS = 200
MAX_HISTORY = 200
MAX_JOBS = 40
MAX_APPROVED = 6
MAX_PUBLISH_TITLE = 69
MAX_REPLY = 8000
MAX_STATUS = 2000
MAX_FIXES_PER_CLIP = 3

PART_BYTES = 512 * 1024
PART_B64_MAX = 4 * ((PART_BYTES + 2) // 3)
MEDIA_LIMITS = {"preview": 20 * 1024 * 1024, "stills": 8 * 1024 * 1024}
MEDIA_NAMES = {"preview": "mp4", "stills": "png"}
MEDIA_TYPES = {"preview": "video/mp4", "stills": "image/png"}
MAX_STREAM_MEDIA = 300 * 1024 * 1024  # contract maximum is 10 clips x 28 MB
#: Raw bytes behind one served part: a multiple of 3, so 24,000 base64 characters (the bridge cap).
SERVE_BYTES = 18_000
SERVE_CHARS = SERVE_BYTES // 3 * 4

LEASE = timedelta(hours=2)
MEDIA_KEEP_DAYS = 14
IDLE_MEDIA_DAYS = 30  # a stream never finished: media goes after this many idle days
RECORD_KEEP_DAYS = 90
LIST_CLOSED_DAYS = 14
ZONE = ZoneInfo("America/Los_Angeles")

Moment = Annotated[str, StringConstraints(max_length=40)]


class ShortsError(Exception):
    """A refusal with its HTTP status; *state* is the current stream when a ``rev`` is stale."""

    def __init__(self, status: int, message: str, state: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.state = state


class ShortsSaveError(OSError):
    """The state or a media file could not be written; nothing was changed."""


def utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def enabled(environ: dict[str, str] | None = None) -> bool:
    """The card is listed in ``AE_PRIVATE_CARDS``; a server that does not has no Shorts review."""
    return CARD_ID in admin_cards.private_enabled(environ)


# ── the packet (box to server) ────────────────────────────────────────────────────────────────

Text = Annotated[str, StringConstraints(max_length=MAX_TEXT)]
Short = Annotated[str, StringConstraints(max_length=200)]
Num = Annotated[float, Field(allow_inf_nan=False, ge=-1e9, le=1e9)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="ignore")


class FileRef(_Strict):
    file: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,80}$")]
    sha256: Annotated[str, StringConstraints(pattern=SHA256)]


class Banner(_Strict):
    a: Short = ""
    b: Short = ""


class CastMember(_Strict):
    key: Annotated[str, StringConstraints(max_length=40)]
    name: Short
    confidence: Annotated[str, StringConstraints(max_length=20)] = ""


class Row(_Strict):
    row: int = Field(ge=0, le=100_000)
    t: Annotated[str, StringConstraints(max_length=20)] = ""
    line: Text = ""
    speaker: Annotated[str, StringConstraints(max_length=40)] | None = None
    confidence: Annotated[str, StringConstraints(max_length=20)] = ""
    low: bool = False


class Clip(_Strict):
    cid: Annotated[str, StringConstraints(pattern=CLIP_ID)]
    rank: int = Field(ge=0, le=1000)
    score: Num = 0.0
    start_s: Num = 0.0
    length_s: Num = 0.0
    hook: Text = ""
    description: Text = ""
    tags: list[Annotated[str, StringConstraints(max_length=100)]] = Field(
        default_factory=list, max_length=40
    )
    hashtags: list[Annotated[str, StringConstraints(max_length=100)]] = Field(
        default_factory=list, max_length=40
    )
    titles: list[Annotated[str, StringConstraints(max_length=MAX_TITLE)]] = Field(
        default_factory=list, max_length=6
    )
    qa_line: Text = ""
    qa_pass: bool = False
    banner: Banner | None = None
    cast: list[CastMember] = Field(default_factory=list, max_length=20)
    rows: list[Row] = Field(default_factory=list, max_length=MAX_ROWS)
    rows_total: int = Field(default=0, ge=0, le=100_000)
    preview: FileRef | None = None
    stills: FileRef | None = None
    youtube_id: Annotated[str, StringConstraints(pattern=YOUTUBE_ID)] | None = None
    fixes_used: int = Field(default=0, ge=0, le=100)
    not_drawn: Text | None = None


class NotShown(_Strict):
    cid: Annotated[str, StringConstraints(pattern=CLIP_ID)]
    reason: Text = ""


class Chapters(_Strict):
    status: Annotated[str, StringConstraints(max_length=20)] = "ok"
    reason: Text | None = None
    text: Text | None = None


class Change(_Strict):
    start: Annotated[str, StringConstraints(max_length=20)] = ""
    before: Short = ""
    after: Short = ""


class Corrections(_Strict):
    status: Annotated[str, StringConstraints(max_length=20)] = "ok"
    count: int = Field(default=0, ge=0, le=1_000_000)
    changes: list[Change] = Field(default_factory=list, max_length=100)
    too_many: bool = False


class Takeaways(_Strict):
    status: Annotated[str, StringConstraints(max_length=20)] = "ok"
    reason: Text | None = None
    text: Text | None = None


class Packet(_Strict):
    version: Literal[1]
    video: Annotated[str, StringConstraints(pattern=VIDEO_ID)]
    channel: Literal["ae", "hc"]
    title: Annotated[str, StringConstraints(max_length=MAX_TITLE * 2)]
    stream_url: Annotated[str, StringConstraints(pattern=r"^https://\S{1,200}$")] | None = None
    made_at: Moment
    usage_line: Text = ""
    host_default: Literal["reid", "steve"] | None = None
    clips: list[Clip] = Field(max_length=MAX_CLIPS)
    not_shown: list[NotShown] = Field(default_factory=list, max_length=50)
    chapters: Chapters = Field(default_factory=Chapters)
    corrections: Corrections = Field(default_factory=Corrections)
    takeaways: Takeaways = Field(default_factory=Takeaways)

    @field_validator("made_at")
    @classmethod
    def _made_at(cls, value: str) -> str:
        if _parse(value) is None:
            raise ValueError("made_at is not an ISO time")
        return value


def parse_packet(raw: bytes) -> Packet:
    """The packet in *raw*, or a 400 saying which rule it broke.

    :raises ShortsError: 400 for too large, not JSON, or any bound of contract section 1.
    """
    if len(raw) > MAX_PACKET_BYTES:
        raise ShortsError(
            400, f"the packet is over {MAX_PACKET_BYTES // 1024} KB; send fewer or shorter clips"
        )
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ShortsError(400, "the packet is not JSON") from exc
    if not isinstance(data, dict):
        raise ShortsError(400, "the packet is not a JSON object")
    try:
        packet = Packet.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "packet"
        raise ShortsError(400, f"the packet is refused at {where}: {first['msg']}") from exc
    seen: set[str] = set()
    for clip in packet.clips:
        if clip.cid in seen:
            raise ShortsError(400, f"the packet names clip {clip.cid} twice")
        seen.add(clip.cid)
    return packet


# ── decisions and title rules ─────────────────────────────────────────────────────────────────

# Copied from the box's shorts_lib.py (SMALL_WORDS, LINK_RE, title_case_problems) on 2026-12-19, so
# the server refuses exactly what the box refuses and nothing more. Change both together.
_SMALL = frozenset(
    {"a", "an", "the", "and", "but", "or", "nor", "for", "so", "yet", "as", "at", "by", "in"}
    | {"of", "off", "on", "per", "to", "up", "via", "vs", "vs.", "v", "from", "into", "onto"}
    | {"over", "with", "than"}
)
_BAD_TITLE_CHARS = re.compile(r"[<>\[\]`]")
_LINK = re.compile(
    r"https?://\S+|www\.\S+|\b[\w-]+\.(?:com|net|org|io|ai|co|ly|me|app|dev|link|xyz|gg|tv|info"
    r"|biz|site|online|us|uk|ca|de)\b(?:/\S*)?",
    re.IGNORECASE,
)
_NOT_LOWER_WORD = re.compile(r"[0-9A-Z]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def title_case_problems(title: str) -> list[str]:
    """Words that break Title Case, by the box's rule (empty for a title that passes).

    A word fails when it starts with a lowercase letter, is not a small word in the middle of the
    title, and carries no digit or capital (so ``19x``, ``iPhone`` and ``x86`` pass). The first
    word, the last word and the word after a colon are always capitalised. Each part of a
    hyphenated word is checked.
    """
    words = title.split()
    bad: list[str] = []
    for i, word in enumerate(words):
        core = word.strip("\"'()[]?!.,;:")
        force = i == 0 or i == len(words) - 1 or words[i - 1].endswith(":")
        for j, part in enumerate(core.split("-")):
            if (
                not part
                or not part[0].isalpha()
                or not part[0].islower()
                or _NOT_LOWER_WORD.search(part)
            ):
                continue
            if part.lower() in _SMALL and not (force and j == 0):
                continue
            bad.append(part)
    return bad


def title_problems(title: str | None) -> list[str]:
    """Everything the publish pre-check says about one title (contract section 3)."""
    if not title or not title.strip():
        return ["has no title"]
    found: list[str] = []
    if len(title) > MAX_PUBLISH_TITLE:
        found.append(f"is {len(title)} characters; at most {MAX_PUBLISH_TITLE}")
    if _BAD_TITLE_CHARS.search(title):
        found.append("has one of < > [ ] or a backtick")
    if _LINK.search(title):
        found.append("has a link")
    words = title_case_problems(title)
    if words:
        found.append("is not Title Case (" + ", ".join(words[:3]) + ")")
    return found


# ── the stored state ──────────────────────────────────────────────────────────────────────────


def _new_stream(packet: dict[str, Any], now: datetime) -> dict[str, Any]:
    return {
        "rev": 1,
        "packet": packet,
        "media": {},
        "decisions": {
            "host": packet.get("host_default"),
            "clips": {},
            "chapters": {"approved": False, "text": (packet["chapters"].get("text") or "")},
            "captions": {"approved": False},
            "comment": {"approved": False, "text": ""},
        },
        "fixes": {},
        "jobs": [],
        "history": [],
        "note": None,
        "created_at": _iso(now),
        "updated_at": _iso(now),
        "done_at": None,
        "media_deleted": False,
    }


def _clip_decision() -> dict[str, Any]:
    return {"approved": False, "title": None, "speakers_ok": False}


def _record(stream: dict[str, Any], by: str, what: str, now: datetime) -> None:
    stream["history"].append({"by": by, "at": _iso(now), "what": what})
    del stream["history"][:-MAX_HISTORY]
    stream["updated_at"] = _iso(now)


def _open_job(stream: dict[str, Any]) -> dict[str, Any] | None:
    for job in stream["jobs"]:
        if job["state"] in ("queued", "claimed"):
            return job
    return None


def stream_state(stream: dict[str, Any]) -> str:
    """``reviewing``, ``queued``, ``publishing``, ``published``, ``refused`` or ``failed``."""
    job = _open_job(stream)
    if job is not None:
        return "queued" if job["state"] == "queued" else "publishing"
    last = stream["jobs"][-1] if stream["jobs"] else None
    if last is None:
        return "reviewing"
    if last["state"] == "failed":
        return "failed"
    if last["state"] == "cancelled":
        return "reviewing"
    if last["kind"] == "publish":
        return "published" if last.get("done") else "refused"
    return "reviewing"


def _closed(stream: dict[str, Any]) -> bool:
    return stream.get("done_at") is not None


def _clip_by_id(stream: dict[str, Any], cid: str) -> dict[str, Any]:
    for clip in stream["packet"]["clips"]:
        if clip["cid"] == cid:
            return clip
    raise ShortsError(404, f"there is no clip {cid} in this stream; reload the page")


def _job_view(job: dict[str, Any]) -> dict[str, Any]:
    """A job as the page shows it: never the run token."""
    return {
        k: job.get(k)
        for k in (
            "id",
            "kind",
            "by",
            "at",
            "state",
            "date",
            "retry",
            "fix",
            "reply",
            "error",
            "done",
            "clips",
            "finished_at",
        )
    }


def _uploaded(stream: dict[str, Any]) -> set[str]:
    """Clips that already have a YouTube id: done, whatever the decisions still say."""
    return {c["cid"] for c in stream["packet"]["clips"] if c.get("youtube_id")}


def _approved_ids(stream: dict[str, Any]) -> list[str]:
    """Approved clips still to publish: in the packet and not yet uploaded."""
    clips = {c["cid"]: c for c in stream["packet"]["clips"]}
    return sorted(
        cid
        for cid, d in stream["decisions"]["clips"].items()
        if d["approved"] and cid in clips and not clips[cid].get("youtube_id")
    )


def _approved_count(stream: dict[str, Any]) -> int:
    return len(_approved_ids(stream))


def summary(stream: dict[str, Any]) -> dict[str, Any]:
    packet = stream["packet"]
    replies = [j for j in stream["jobs"] if j.get("reply") or j.get("error")]
    last = replies[-1] if replies else None
    return {
        "video": packet["video"],
        "channel": packet["channel"],
        "title": packet["title"],
        "made_at": packet["made_at"],
        "clips": len(packet["clips"]),
        "approved": _approved_count(stream),
        "state": stream_state(stream),
        "last_reply": (last.get("reply") or last.get("error")) if last else None,
        "note": stream["note"]["text"] if stream["note"] else None,
    }


def view(stream: dict[str, Any]) -> dict[str, Any]:
    """One stream in full: packet, decisions, jobs, history and the ``rev`` a save must quote."""
    media: dict[str, dict[str, Any]] = {}
    for cid, kinds in stream["media"].items():
        media[cid] = {
            kind: {"sha256": m["sha256"], "size": m["size"]} for kind, m in kinds.items()
        }
    return {
        **summary(stream),
        "rev": stream["rev"],
        "packet": stream["packet"],
        "decisions": stream["decisions"],
        "uploaded": sorted(_uploaded(stream)),
        "media": media,
        "media_deleted": stream["media_deleted"],
        "fixes": stream["fixes"],
        "jobs": [_job_view(j) for j in stream["jobs"]],
        "history": stream["history"][-50:],
        "note": stream["note"],
    }


# ── the store ─────────────────────────────────────────────────────────────────────────────────


def env_path(env: str, name: str) -> Path | None:
    """*env* when set (empty means none), else *name* under ``/data`` when that is mounted."""
    raw = (os.environ.get(env) or "").strip()
    if raw:
        return Path(raw)
    if env in os.environ:
        return None
    return DATA_DIR / name if DATA_DIR.is_dir() else None


def _file_path() -> Path | None:
    return env_path(FILE_ENV, DATA_FILE_NAME)


def media_root() -> Path | None:
    return env_path(DIR_ENV, DATA_DIR_NAME)


class ReviewStore:
    """The state in a JSON file (memory only without a path); every change under one lock."""

    #: The object that holds the records, and the file's name in error messages (another store
    #: subclasses this one and sets both).
    KEY = "streams"
    WHAT = "Shorts review"

    def __init__(self, path: Path | None = None, root: Path | None = None) -> None:
        self.lock = threading.RLock()
        self._path = path
        self._root = root
        self._memory: dict[str, Any] = {"version": 1, self.KEY: {}}

    def _load(self) -> dict[str, Any]:
        if self._path is None:
            return json.loads(json.dumps(self._memory))
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"version": 1, self.KEY: {}}
        except OSError as exc:
            raise ShortsSaveError(f"could not read {self._path}: {exc}") from exc
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ShortsSaveError(f"{self._path} is not valid JSON; fix or remove it") from exc
        if not isinstance(data, dict) or not isinstance(data.get(self.KEY), dict):
            raise ShortsSaveError(f"{self._path} is not a {self.WHAT} file; fix or remove it")
        return data

    def read(self) -> dict[str, Any]:
        with self.lock:
            return self._load()

    def mutate(self, change: Callable[[dict[str, Any]], T], *, now: datetime | None = None) -> T:
        """Run *change* on the state, sweep old streams, save atomically; what *change* returned.

        :raises ShortsError: When *change* refuses; nothing is saved.
        :raises ShortsSaveError: When the file cannot be read or written.
        """
        with self.lock:
            state = self._load()
            result = change(state)
            gone = self._sweep(state, now or utcnow())
            self._save(state)
            for (
                video
            ) in gone:  # after the save, so a failed save never leaves records without files
                self.drop_media(video)
            return result

    def _save(self, state: dict[str, Any]) -> None:
        if self._path is None:
            self._memory = state
            return
        tmp: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ae-shorts-", dir=str(self._path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle)
            os.replace(tmp, self._path)
        except OSError as exc:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            raise ShortsSaveError(str(exc)) from exc

    def _sweep(self, state: dict[str, Any], now: datetime) -> list[str]:
        """Drop old media and records in *state*; the folders to delete once it is saved.

        A finished stream loses its media 14 days after ``done_at`` and its record after 90. One
        never finished loses its media after 30 idle days and its record after 90.
        """
        gone: list[str] = []
        for video, stream in list(state["streams"].items()):
            done = _parse(stream.get("done_at"))
            if done is not None:
                since, media_days = done, MEDIA_KEEP_DAYS
            else:
                since, media_days = _parse(stream.get("updated_at")), IDLE_MEDIA_DAYS
            if since is None:
                continue
            if now - since > timedelta(days=RECORD_KEEP_DAYS):
                gone.append(video)
                del state["streams"][video]
            elif now - since > timedelta(days=media_days) and not stream["media_deleted"]:
                gone.append(video)
                stream["media_deleted"] = True
                stream["media"] = {}
        return gone

    # media files: one folder per video, ids only from the patterns, so no path is built from text

    def _dir(self, video: str) -> Path:
        if self._root is None:
            raise ShortsError(
                503, f"no media folder is set; set {DIR_ENV} (or mount /data) and retry"
            )
        if not _VIDEO_RE.match(video):
            raise ShortsError(400, "that is not a video id")
        return self._root / video

    def drop_media(self, video: str) -> None:
        if self._root is None or not _VIDEO_RE.match(video):
            return
        shutil.rmtree(self._root / video, ignore_errors=True)

    def media_path(self, video: str, cid: str, kind: str) -> Path:
        if not _CLIP_RE.match(cid) or kind not in MEDIA_NAMES:
            raise ShortsError(404, "no such media")
        return self._dir(video) / f"{cid}-{kind}.{MEDIA_NAMES[kind]}"

    def media_size(self, video: str, cid: str, kind: str) -> int:
        """The file's size, else a 404 (never written, or deleted after the retention)."""
        path = self.media_path(video, cid, kind)
        try:
            return path.stat().st_size
        except OSError as exc:
            raise ShortsError(404, "that media is not on the server (any more)") from exc

    def open_media(
        self, video: str, cid: str, kind: str, channel: str | None = None
    ) -> tuple[BinaryIO, dict[str, Any]]:
        """The stored file, open, with the metadata it was recorded under.

        Both are read under the store's lock, which a replacement also holds while it swaps the
        file in, so the bytes read from the handle are always the bytes the sha256 and size
        describe (an open handle keeps the old file whole even if a new one lands after).
        The caller closes the handle.
        """
        with self.lock:
            stream = _get(self._load(), video, channel)
            meta = stream["media"].get(cid, {}).get(kind)
            if meta is None:
                raise ShortsError(404, "that media is not on the server (yet)")
            path = self.media_path(video, cid, kind)
            try:
                handle = path.open("rb")
            except OSError as exc:
                raise ShortsError(404, "that media is not on the server (any more)") from exc
            if os.fstat(handle.fileno()).st_size != meta["size"]:
                handle.close()
                raise ShortsError(404, "that media is not on the server (any more)")
            return handle, dict(meta)


_store: ReviewStore | None = None
_store_lock = threading.Lock()


def store() -> ReviewStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = ReviewStore(_file_path(), media_root())
        return _store


def reset_store(replacement: ReviewStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


# ── operations: the box ───────────────────────────────────────────────────────────────────────


def _need(stream: dict[str, Any], held: dict[tuple[str, str], str]) -> list[dict[str, str]]:
    """Files the packet names that the server does not hold (or holds under another sha256)."""
    out: list[dict[str, str]] = []
    for clip in stream["packet"]["clips"]:
        for kind in ("preview", "stills"):
            ref = clip.get(kind)
            if ref is not None and held.get((clip["cid"], kind)) != ref["sha256"]:
                out.append({"cid": clip["cid"], "kind": kind, "sha256": ref["sha256"]})
    return out


def put_packet(raw: bytes, now: datetime | None = None) -> dict[str, Any]:
    """Store the packet for its video, keeping every decision already made.

    A clip whose preview sha256 changed gets ``speakers_ok`` reset (the issue's /fix rewrite).
    The answer lists the media the server still needs.
    """
    packet = parse_packet(raw)
    now = now or utcnow()
    body = packet.model_dump(mode="json")
    st = store()

    def change(state: dict[str, Any]) -> dict[str, Any]:
        stream = state["streams"].get(packet.video)
        if stream is None:
            if len(state["streams"]) >= MAX_STREAMS:
                raise ShortsError(
                    400, f"the server holds {MAX_STREAMS} streams; wait for the sweep"
                )
            stream = _new_stream(body, now)
            state["streams"][packet.video] = stream
            _record(stream, "box", "packet received", now)
        else:
            if stream["packet"]["channel"] != packet.channel:
                raise ShortsError(409, "that video is already held under the other channel")
            old = {c["cid"]: c for c in stream["packet"]["clips"]}
            changed = stream["packet"] != body
            redrawn: list[str] = []
            for clip in body["clips"]:
                decision = stream["decisions"]["clips"].get(clip["cid"])
                before = old.get(clip["cid"])
                if before is not None:
                    old_sha = (before.get("preview") or {}).get("sha256")
                    new_sha = (clip.get("preview") or {}).get("sha256")
                    if old_sha != new_sha:
                        redrawn.append(clip["cid"])
                if decision is not None and before is not None:
                    if clip["cid"] in redrawn and decision["speakers_ok"]:
                        decision["speakers_ok"] = False
                    if clip.get("youtube_id") or clip.get("not_drawn"):
                        decision["approved"] = False
            if redrawn:
                _cancel_queued_publish(stream, redrawn, now)
            names = {c["cid"] for c in body["clips"]}
            for cid in list(stream["decisions"]["clips"]):
                if cid not in names:
                    del stream["decisions"]["clips"][cid]
            stream["packet"] = body
            if stream["media"]:
                for cid in list(stream["media"]):
                    if cid not in names:
                        del stream["media"][cid]
            if changed:
                stream["rev"] += 1
                stream["done_at"] = None  # a new packet reopens a finished stream
                _record(stream, "box", "packet updated", now)
        held = _held(st, stream, packet.video)
        _forget_stale(stream, held)
        need = _need(stream, held)
        was_deleted = stream["media_deleted"]
        if need and was_deleted:
            stream["media_deleted"] = False  # the packet came back for it: take the files again
        if need:
            if stream["done_at"] is not None or was_deleted:
                # Files asked for again: the old finish must not sweep them, and the idle clock
                # restarts so an unchanged re-put is not swept again in the same mutate.
                _record(stream, "box", "media requested again", now)
            stream["done_at"] = None
        return {"ok": True, "rev": stream["rev"], "need": need}

    return st.mutate(change, now=now)


def _cancel_queued_publish(stream: dict[str, Any], cids: list[str], now: datetime) -> None:
    """A redrawn preview voids a publish that was queued but not taken (the box owns a taken one).

    The decisions frozen into the job approved the old preview's speakers; the page shows why.
    """
    for job in stream["jobs"]:
        if job["kind"] == "publish" and job["state"] == "queued":
            names = ", ".join(cids)
            what = f"Short {names} was" if len(cids) == 1 else f"Shorts {names} were"
            job["state"] = "cancelled"
            job["error"] = f"{what} redrawn; confirm Who speaks and publish again"
            job["finished_at"] = _iso(now)
            _record(stream, "box", f"publish cancelled: {names} redrawn", now)


def _held(st: ReviewStore, stream: dict[str, Any], video: str) -> dict[tuple[str, str], str]:
    """What the media folder holds, by ``(cid, kind)`` to the sha256 recorded when it landed."""
    held: dict[tuple[str, str], str] = {}
    for cid, kinds in stream["media"].items():
        for kind, meta in kinds.items():
            try:
                present = st.media_size(video, cid, kind) == meta["size"]
            except ShortsError:
                present = False
            if present:
                held[(cid, kind)] = meta["sha256"]
    return held


def _forget_stale(stream: dict[str, Any], held: dict[tuple[str, str], str]) -> None:
    """Drop the record of a file whose packet sha256 moved on or whose file is gone."""
    for cid, kinds in list(stream["media"].items()):
        clip = next((c for c in stream["packet"]["clips"] if c["cid"] == cid), None)
        for kind in list(kinds):
            ref = (clip or {}).get(kind)
            if ref is None or ref["sha256"] != kinds[kind]["sha256"] or (cid, kind) not in held:
                del kinds[kind]
        if not kinds:
            del stream["media"][cid]


class MediaIn(BaseModel):
    """``POST /shorts-review/media``: one base64 part of a clip's preview or stills."""

    model_config = ConfigDict(extra="forbid")

    video: str = Field(pattern=VIDEO_ID)
    cid: str = Field(pattern=CLIP_ID)
    kind: Literal["preview", "stills"]
    sha256: str = Field(pattern=SHA256)
    part: int = Field(ge=0, le=200)
    parts: int = Field(ge=1, le=200)
    data: str = Field(min_length=4, max_length=PART_B64_MAX, pattern=r"^[A-Za-z0-9+/]+={0,2}$")


def put_media(body: MediaIn, now: datetime | None = None) -> dict[str, Any]:
    """Keep one part; when the last part lands, check the size and sha256 and move the file in.

    Parts are written beside the final file and joined only when every part is there, so a
    half-sent file is never served and a restart of the upload simply starts over.
    """
    now = now or utcnow()
    st = store()
    if body.part >= body.parts:
        raise ShortsError(400, "part must be below parts")
    limit = MEDIA_LIMITS[body.kind]
    if body.parts > -(-limit // PART_BYTES) + 1:
        raise ShortsError(400, f"a {body.kind} is at most {limit // (1024 * 1024)} MB")
    try:
        chunk = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ShortsError(400, "data is not base64") from exc
    if not chunk or len(chunk) > PART_BYTES:
        raise ShortsError(400, f"a part is 1 to {PART_BYTES // 1024} KB")

    def change(state: dict[str, Any]) -> dict[str, Any]:
        stream = state["streams"].get(body.video)
        if stream is None:
            raise ShortsError(404, "send the packet for this video first")
        if stream["media_deleted"]:
            raise ShortsError(409, "this stream's media was deleted after its retention")
        clip = _clip_by_id(stream, body.cid)
        ref = clip.get(body.kind)
        if ref is None or ref["sha256"] != body.sha256:
            raise ShortsError(409, "the packet does not name that file or sha256; send the packet")
        folder = st._dir(body.video)
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{body.cid}-{body.kind}"
        # What stays after this upload: every other file, plus this file's parts so far and this
        # part. The file being replaced does not count (it goes when the new one lands).
        final_name = st.media_path(body.video, body.cid, body.kind).name
        own = f".{stem}."
        total = 0
        for f in folder.iterdir():
            if not f.is_file() or f.name == final_name:
                continue
            if f.name.startswith(own) and body.part == 0:
                continue  # part 0 starts the file over
            total += f.stat().st_size
        if total + len(chunk) > MAX_STREAM_MEDIA:
            raise ShortsError(400, "this stream's media is over its size limit")
        size = join_part(
            folder,
            stem,
            body.part,
            body.parts,
            chunk,
            final=st.media_path(body.video, body.cid, body.kind),
            limit=limit,
            sha256=body.sha256,
            too_big=f"a {body.kind} is at most {limit // (1024 * 1024)} MB",
            looks=lambda path: _looks_right(path, body.kind),
            wrong=f"that file is not a {MEDIA_NAMES[body.kind]}",
        )
        if size is None:
            return {"ok": True, "complete": False}
        stream["media"].setdefault(body.cid, {})[body.kind] = {
            "sha256": body.sha256,
            "size": size,
        }
        _record(stream, "box", f"{body.cid} {body.kind} stored", now)
        return {"ok": True, "complete": True}

    return st.mutate(change, now=now)


def join_part(
    folder: Path,
    stem: str,
    part: int,
    parts: int,
    chunk: bytes,
    *,
    final: Path,
    limit: int,
    sha256: str,
    too_big: str,
    looks: Callable[[Path], bool],
    wrong: str,
) -> int | None:
    """Keep one part beside *final*; once all are there, check them and move the file in.

    Returns the file's size when it landed and ``None`` while parts are missing. Part 0 starts the
    file over.

    :raises ShortsError: 409 for a part count that changed; 400 for a file over *limit*, with
        another sha256 or refused by *looks*. Nothing of the refused file stays.
    """
    part_file = folder / f".{stem}.{part}.part"
    count_file = folder / f".{stem}.parts"
    if part == 0 or not count_file.exists():
        for old in folder.glob(f".{stem}.*"):
            old.unlink(missing_ok=True)
        count_file.write_text(str(parts), encoding="ascii")
    elif count_file.read_text(encoding="ascii") != str(parts):
        raise ShortsError(409, "the part count changed mid upload; start again at part 0")
    part_file.write_bytes(chunk)
    have = [folder / f".{stem}.{i}.part" for i in range(parts)]
    if not all(p.exists() for p in have):
        return None
    digest = hashlib.sha256()
    size = 0
    tmp = folder / f".{stem}.joined"
    with tmp.open("wb") as out:
        for p in have:
            data = p.read_bytes()
            size += len(data)
            if size > limit:
                break
            digest.update(data)
            out.write(data)
    for p in have:
        p.unlink(missing_ok=True)
    count_file.unlink(missing_ok=True)
    refused = None
    if size > limit:
        refused = too_big
    elif digest.hexdigest() != sha256:
        refused = "the parts do not add up to the sha256 the packet names"
    elif not looks(tmp):
        refused = wrong
    if refused is not None:
        tmp.unlink(missing_ok=True)
        raise ShortsError(400, refused)
    os.replace(tmp, final)
    return size


def _looks_right(path: Path, kind: str) -> bool:
    with path.open("rb") as handle:
        head = handle.read(12)
    if kind == "stills":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    return head[4:8] == b"ftyp"


# ── operations: jobs (take, finish, status) ───────────────────────────────────────────────────


def take(now: datetime | None = None) -> dict[str, Any]:
    """The oldest queued job (or one whose lease ended) with a new run token; else ``{}``."""
    now = now or utcnow()

    def change(state: dict[str, Any]) -> dict[str, Any]:
        best: tuple[str, dict[str, Any], dict[str, Any]] | None = None
        for stream in state["streams"].values():
            for job in stream["jobs"]:
                late = job["state"] == "claimed" and (
                    (claimed := _parse(job.get("claimed_at"))) is None or now - claimed > LEASE
                )
                if (job["state"] == "queued" or late) and (best is None or job["at"] < best[0]):
                    best = (job["at"], stream, job)
        if best is None:
            return {}
        _at, stream, job = best
        job["state"], job["run"], job["claimed_at"] = (
            "claimed",
            "r_" + secrets.token_hex(8),
            _iso(now),
        )
        return {
            "id": job["id"],
            "run": job["run"],
            "kind": job["kind"],
            "video": stream["packet"]["video"],
            "channel": stream["packet"]["channel"],
            "by": job["by"],
            "at": job["at"],
            "date": job.get("date"),
            "retry": job.get("retry", []),
            "decisions": job.get("decisions"),
            "fix": job.get("fix"),
        }

    return store().mutate(change, now=now)


class FinishIn(BaseModel):
    """``POST /shorts-review/finish``: the box's word that a taken job ended.

    Text is clipped, not refused: a 422 here would leave a real publish unreported.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=JOB_ID)
    run: str = Field(pattern=RUN_TOKEN)
    ok: bool
    error: str | None = None
    reply: str | None = None
    done: bool = False
    clips: dict[str, Any] = Field(default_factory=dict)

    @field_validator("error")
    @classmethod
    def _error(cls, value: str | None) -> str | None:
        return value[:MAX_STATUS] if isinstance(value, str) else value

    @field_validator("reply")
    @classmethod
    def _reply(cls, value: str | None) -> str | None:
        return value[:MAX_REPLY] if isinstance(value, str) else value

    @field_validator("clips")
    @classmethod
    def _clips(cls, value: dict[str, Any]) -> dict[str, Any]:
        kept: dict[str, Any] = {}
        for cid, item in list(value.items())[:MAX_CLIPS]:
            if not _CLIP_RE.match(cid) or not isinstance(item, dict):
                continue
            entry: dict[str, str] = {}
            yid = item.get("youtube_id")
            if isinstance(yid, str) and re.match(YOUTUBE_ID, yid):
                entry["youtube_id"] = yid
            at = item.get("publish_at")
            if isinstance(at, str) and _parse(at) is not None and len(at) <= 40:
                entry["publish_at"] = at
            title = item.get("title")
            if isinstance(title, str):
                entry["title"] = title[:MAX_TITLE]
            kept[cid] = entry
        return kept


def finish(body: FinishIn, now: datetime | None = None) -> dict[str, Any]:
    """Record how a taken job ended. A job past its lease that nobody took again still finishes.

    :raises ShortsError: 409 when the id is unknown, not claimed, or the run token is not current.
    """
    now = now or utcnow()

    def change(state: dict[str, Any]) -> dict[str, Any]:
        for stream in state["streams"].values():
            for job in stream["jobs"]:
                if job["id"] != body.id:
                    continue
                if job["state"] != "claimed" or job.get("run") != body.run:
                    raise ShortsError(
                        409, "that job is not current any more; nothing was recorded"
                    )
                job["finished_at"] = _iso(now)
                job["state"] = "done" if body.ok else "failed"
                job["reply"] = (body.reply or "").strip() or None
                job["error"] = (
                    None if body.ok else ((body.error or "").strip() or "the job failed")
                )
                job["done"] = bool(body.ok and body.done and job["kind"] == "publish")
                job["clips"] = body.clips if body.ok else {}
                for cid, result in body.clips.items():
                    clip = next((c for c in stream["packet"]["clips"] if c["cid"] == cid), None)
                    if clip is not None and result.get("youtube_id"):
                        clip["youtube_id"] = result["youtube_id"]
                stream["done_at"] = _iso(now) if job["done"] else None
                _record(stream, "box", f"{job['kind']} job {job['state']}", now)
                return {"ok": True}
        raise ShortsError(409, "that job is not current any more; nothing was recorded")

    return store().mutate(change, now=now)


def set_note(video: str, text: str, now: datetime | None = None) -> dict[str, Any]:
    """A later note on the stream (archive result, failure note); at most 2,000 characters."""
    now = now or utcnow()
    if not text.strip() or len(text) > MAX_STATUS:
        raise ShortsError(400, f"the note is 1 to {MAX_STATUS} characters")

    def change(state: dict[str, Any]) -> dict[str, Any]:
        stream = _get(state, video)
        stream["note"] = {"text": text.strip(), "at": _iso(now)}
        _record(stream, "box", "note", now)
        return {"ok": True}

    return store().mutate(change, now=now)


# ── operations: the pages ─────────────────────────────────────────────────────────────────────


def _get(state: dict[str, Any], video: str, channel: str | None = None) -> dict[str, Any]:
    stream = state["streams"].get(video) if _VIDEO_RE.match(video) else None
    if stream is None or (channel is not None and stream["packet"]["channel"] != channel):
        raise ShortsError(404, "no such stream under review; reload the list")
    return stream


def list_streams(channel: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Streams with an open review, and closed ones from the last 14 days, newest first."""
    now = now or utcnow()
    state = store().read()
    rows = []
    for stream in state["streams"].values():
        if channel is not None and stream["packet"]["channel"] != channel:
            continue
        done = _parse(stream.get("done_at"))
        if done is not None and now - done > timedelta(days=LIST_CLOSED_DAYS):
            continue
        rows.append(summary(stream))
    rows.sort(key=lambda r: r["made_at"], reverse=True)
    return {"streams": rows}


def detail(video: str, channel: str | None = None) -> dict[str, Any]:
    return view(_get(store().read(), video, channel))


# A full ten-clip stream measured 45,499 characters on 2026-12-19, over the extension bridge's
# 32,768 UTF-16 units, so the Admin Center reads one stream in base64 parts of this size.
DETAIL_PART_CHARS = 24_000


def detail_part(video: str, part: int, channel: str | None = None) -> dict[str, Any]:
    """One base64 part of the UTF-8 JSON of :func:`detail`; every part carries the whole
    answer's ``rev`` and sha256, so a reader that sees either change restarts."""
    whole = view(_get(store().read(), video, channel))
    body = json.dumps(whole, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    text = base64.b64encode(body).decode("ascii")
    parts = max(1, -(-len(text) // DETAIL_PART_CHARS))
    if part < 0 or part >= parts:
        raise ShortsError(404, "no such part")
    return {
        "part": part,
        "parts": parts,
        "rev": whole["rev"],
        "sha256": hashlib.sha256(body).hexdigest(),
        "data": text[part * DETAIL_PART_CHARS : (part + 1) * DETAIL_PART_CHARS],
    }


def media_part(
    video: str, cid: str, kind: str, part: int, channel: str | None = None
) -> dict[str, Any]:
    """One base64 part (at most 24,000 characters) of a stored file, the bridge's cap."""
    handle, meta = store().open_media(video, cid, kind, channel)
    with handle:
        parts = max(1, -(-meta["size"] // SERVE_BYTES))
        if part < 0 or part >= parts:
            raise ShortsError(404, "no such part")
        handle.seek(part * SERVE_BYTES)
        raw = handle.read(SERVE_BYTES)
    return {
        "part": part,
        "parts": parts,
        "sha256": meta["sha256"],
        "type": MEDIA_TYPES[kind],
        "data": base64.b64encode(raw).decode("ascii"),
    }


def read_media_range(handle: BinaryIO, size: int, first: int, last: int) -> bytes:
    """Bytes ``first`` to ``last`` (inclusive) of an open stored file of *size* bytes."""
    handle.seek(first)
    return handle.read(min(last, size - 1) - first + 1)


def _check_rev(stream: dict[str, Any], rev: int) -> None:
    if isinstance(rev, bool) or not isinstance(rev, int):
        raise ShortsError(400, "rev is the number the page last read")
    if rev != stream["rev"]:
        raise ShortsError(
            409,
            "this review changed since you opened it; the current state is attached",
            state=view(stream),
        )


def _text(value: Any, what: str, *, limit: int = MAX_TEXT, required: bool = False) -> str:
    if not isinstance(value, str):
        raise ShortsError(400, f"{what} must be text")
    if len(value) > limit:
        raise ShortsError(400, f"{what} is at most {limit} characters")
    if _CONTROL.search(value.replace("\n", "").replace("\t", "")):
        raise ShortsError(400, f"{what} has a control character")
    if required and not value.strip():
        raise ShortsError(400, f"{what} is empty")
    return value


def _bool(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise ShortsError(400, f"{what} must be true or false")
    return value


def _apply(stream: dict[str, Any], choice: dict[str, Any]) -> str:
    """Apply one ``set`` of contract section 3 to the decisions; what changed, in words."""
    decisions = stream["decisions"]
    keys = set(choice)
    if keys == {"host"}:
        host = choice["host"]
        if host not in ("reid", "steve", None):
            raise ShortsError(400, "host is reid or steve")
        decisions["host"] = host
        return f"host {host}"
    if "clip" in keys:
        cid = choice["clip"]
        if not isinstance(cid, str) or not _CLIP_RE.match(cid):
            raise ShortsError(400, "clip is a clip id such as c08")
        clip = _clip_by_id(stream, cid)
        if len(keys) != 2 or not keys & {"approved", "title", "speakers_ok"}:
            raise ShortsError(400, "set one of approved, title or speakers_ok for a clip")
        mine = decisions["clips"].setdefault(cid, _clip_decision())
        if "approved" in keys:
            want = _bool(choice["approved"], "approved")
            if want and clip.get("youtube_id"):
                raise ShortsError(409, f"{cid} is already on YouTube")
            if want and clip.get("not_drawn"):
                raise ShortsError(409, f"{cid} was not drawn, so it cannot be approved")
            mine["approved"] = want
            return f"{cid} approved {want}".lower()
        if "title" in keys:
            mine["title"] = _text(choice["title"], "title", limit=MAX_TITLE, required=True).strip()
            return f"{cid} title"
        mine["speakers_ok"] = _bool(choice["speakers_ok"], "speakers_ok")
        return f"{cid} speakers {mine['speakers_ok']}".lower()
    if len(keys) == 1 and (part := next(iter(keys))) in ("chapters", "captions", "comment"):
        value = choice[part]
        if not isinstance(value, dict) or not value or not set(value) <= {"approved", "text"}:
            raise ShortsError(400, f"{part} is {{approved, text}}")
        if part == "captions" and "text" in value:
            raise ShortsError(400, "captions has no text")
        mine = decisions[part]
        if "text" in value:
            mine["text"] = _text(value["text"], f"{part} text")
        if "approved" in value:
            mine["approved"] = _bool(value["approved"], "approved")
        return f"{part} {'approved' if mine['approved'] else 'not approved'}"
    raise ShortsError(
        400, "set one of host, clip, chapters, captions or comment (see the contract)"
    )


def decide(
    video: str,
    rev: int,
    choice: dict[str, Any],
    by: str,
    channel: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """One save of the decisions; the new ``rev``, or 409 with the current state when stale."""
    now = now or utcnow()

    def change(state: dict[str, Any]) -> dict[str, Any]:
        stream = _get(state, video, channel)
        _check_rev(stream, rev)
        what = _apply(stream, choice)
        stream["done_at"] = None
        stream["rev"] += 1
        _record(stream, by, what, now)
        return {"ok": True, "rev": stream["rev"]}

    return store().mutate(change, now=now)


def publish_problems(
    stream: dict[str, Any], date_: date | None, retry: list[str], now: datetime
) -> list[str]:
    """The watcher's rules, checked first so a refusal comes at the click (contract section 3)."""
    problems: list[str] = []
    decisions = stream["decisions"]
    clips = {c["cid"]: c for c in stream["packet"]["clips"]}
    approved = _approved_ids(stream)  # a clip already on YouTube is done, not approved
    if len(approved) > MAX_APPROVED:
        problems.append(f"{len(approved)} clips are approved; at most {MAX_APPROVED}")
    if approved and not decisions["host"]:
        problems.append("set the host before approving a clip")
    for cid in sorted(approved):
        mine, clip = decisions["clips"][cid], clips[cid]
        if clip.get("not_drawn"):
            problems.append(f"{cid} was not drawn, so it cannot be approved")
        for problem in title_problems(mine["title"]):
            problems.append(f"{cid} title {problem}")
        if not mine["speakers_ok"]:
            problems.append(f"{cid}: tick Who speaks")
    if decisions["chapters"]["approved"] and not decisions["chapters"]["text"].strip():
        problems.append("chapters are approved but empty")
    if decisions["comment"]["approved"] and not decisions["comment"]["text"].strip():
        problems.append("the comment is approved but empty")
    if not (
        approved
        or decisions["chapters"]["approved"]
        or decisions["captions"]["approved"]
        or decisions["comment"]["approved"]
    ):
        problems.append("nothing is approved, so there is nothing to publish")
    if date_ is not None and date_ < now.astimezone(ZONE).date() + timedelta(days=1):
        problems.append("the date must be tomorrow or later, Pacific time")
    for cid in retry:
        if cid not in approved:
            problems.append(f"retry {cid} is not an approved clip")
    return problems


def _queue(
    stream: dict[str, Any],
    kind: str,
    by: str,
    now: datetime,
    **fields: Any,
) -> dict[str, Any]:
    if _open_job(stream) is not None:
        raise ShortsError(409, "this stream already has a job waiting or running; wait for it")
    job = {
        "id": "j_" + secrets.token_hex(8),
        "run": None,
        "kind": kind,
        "by": by,
        "at": _iso(now),
        "state": "queued",
        "date": None,
        "retry": [],
        "decisions": None,
        "fix": None,
        "reply": None,
        "error": None,
        "done": False,
        "clips": {},
        **fields,
    }
    stream["jobs"].append(job)
    del stream["jobs"][:-MAX_JOBS]
    stream["done_at"] = None
    return job


def publish(
    video: str,
    rev: int,
    date_: date | None,
    retry: list[str],
    by: str,
    channel: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Check the watcher's rules, then queue one publish job with the decisions frozen.

    :raises ShortsError: 400 with the whole list of problems; 409 stale ``rev`` or a job open.
    """
    now = now or utcnow()

    def change(state: dict[str, Any]) -> dict[str, Any]:
        stream = _get(state, video, channel)
        _check_rev(stream, rev)
        if _open_job(stream) is not None:
            raise ShortsError(409, "this stream already has a job waiting or running; wait for it")
        problems = publish_problems(stream, date_, retry, now)
        if problems:
            raise ShortsError(400, "not ready to publish: " + "; ".join(problems))
        d = stream["decisions"]
        approved_now = set(_approved_ids(stream))
        frozen = {
            "host": d["host"],
            "clips": {
                cid: {"approved": True, "title": mine["title"], "speakers_ok": mine["speakers_ok"]}
                for cid, mine in sorted(d["clips"].items())
                if mine["approved"] and cid in approved_now
            },
            "chapters": dict(d["chapters"]),
            "captions": dict(d["captions"]),
            "comment": dict(d["comment"]),
        }
        job = _queue(
            stream,
            "publish",
            by,
            now,
            date=date_.isoformat() if date_ else None,
            retry=list(retry),
            decisions=frozen,
        )
        stream["rev"] += 1
        _record(stream, by, "publish queued", now)
        return {"ok": True, "rev": stream["rev"], "job": job["id"]}

    return store().mutate(change, now=now)


_NAME = r"^[A-Za-z][A-Za-z0-9_ '.-]{0,40}$"


class FixRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cid: str = Field(pattern=CLIP_ID)
    op: Literal["row"]
    row: int = Field(ge=1, le=100_000)
    name: str = Field(pattern=_NAME)


class FixSwap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cid: str = Field(pattern=CLIP_ID)
    op: Literal["swap"]
    a: str = Field(pattern=_NAME)
    b: str = Field(pattern=_NAME)


class FixBanner(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cid: str = Field(pattern=CLIP_ID)
    op: Literal["banner"]
    a: str = Field(min_length=1, max_length=60)
    b: str = Field(min_length=1, max_length=60)

    @field_validator("a", "b")
    @classmethod
    def _plain(cls, value: str) -> str:
        if _CONTROL.search(value) or not value.strip():
            raise ValueError("banner text is plain text on one line")
        return value.strip()


FixSpec = Annotated[FixRow | FixSwap | FixBanner, Field(discriminator="op")]


def fix(
    video: str,
    rev: int,
    spec: FixRow | FixSwap | FixBanner,
    by: str,
    channel: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Queue a fix job (row, swap or banner); at most three per clip per stream."""
    now = now or utcnow()

    def change(state: dict[str, Any]) -> dict[str, Any]:
        stream = _get(state, video, channel)
        _check_rev(stream, rev)
        clip = _clip_by_id(stream, spec.cid)
        if clip.get("youtube_id"):
            raise ShortsError(409, f"{spec.cid} is already on YouTube; it cannot be fixed")
        used = max(stream["fixes"].get(spec.cid, 0), clip.get("fixes_used", 0))
        if used >= MAX_FIXES_PER_CLIP:
            raise ShortsError(
                409, f"{spec.cid} has had its {MAX_FIXES_PER_CLIP} fixes for this stream"
            )
        if isinstance(spec, FixRow) and clip["rows_total"] and spec.row > clip["rows_total"]:
            raise ShortsError(
                400, f"{spec.cid} has {clip['rows_total']} rows; row {spec.row} is not one"
            )
        job = _queue(stream, "fix", by, now, fix=spec.model_dump(mode="json"))
        stream["fixes"][spec.cid] = used + 1
        stream["rev"] += 1
        _record(stream, by, f"fix {spec.op} on {spec.cid}", now)
        return {"ok": True, "rev": stream["rev"], "job": job["id"]}

    return store().mutate(change, now=now)
