"""Videos and blog post approval: the server's store (2026-12-31).

Why: a blog post drafted from a video or livestream waited for an approval that could only be
given in GitHub. Reid now answers it in the Admin Center's Videos place and Steve on the Streams
site. The box pushes what exists (rows and page pictures), a person answers once, the box takes
the answer, starts website_content's ``youtube-approve.yml`` and reports back.
:mod:`.videos_relay` is the box's side and :mod:`.router` and :mod:`.streams_site` the HTTP side.

State is one JSON file (``AE_VIDEOS_FILE``, default ``/data/ae-videos.json``, an empty value keeps
it in memory), changed only under one lock and saved atomically; pictures sit under
``AE_VIDEOS_DIR`` (default ``/data/ae-videos``), one folder per post. The lock, the save, the
errors and the joining of uploaded parts are :mod:`.shorts_review`'s.

Everything the box sends is data: text is stored and returned as text, and a folder or file name
is built only from a slug and a picture kind that matched their patterns.
The card is private: ``AE_PRIVATE_CARDS`` must list :data:`CARD_ID`.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    ValidationError,
    field_validator,
)

from ae_omni_policies import admin_cards
from ae_omni_policies import shorts_review as shorts

_logger = logging.getLogger(__name__)

# A refusal with its HTTP status (and the current row on a 409), and a failed save.
VideosError = shorts.ShortsError
VideosSaveError = shorts.ShortsSaveError

CARD_ID = "videos"
FILE_ENV = "AE_VIDEOS_FILE"
DIR_ENV = "AE_VIDEOS_DIR"
DATA_FILE_NAME = "ae-videos.json"
DATA_DIR_NAME = "ae-videos"

SLUG = r"^[a-z0-9][a-z0-9-]{0,119}$"
ANSWER_ID = r"^a_[0-9a-f]{8,32}$"
# leak-scan: allow=private-repo-link reason="the one repository whose runs may be linked"
RUN_URL = r"^https://github\.com/analyticendeavors/website_content/actions/runs/[0-9]{1,20}$"
_ISO_Z = r"^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d{1,9})?)?Z$"
_DATE = r"^\d{4}-\d\d-\d\d$"
_SLUG_RE = re.compile(SLUG)
# GET /videos/checks is the video checks. /videos/drafts/{packet,take,finish} has no slug route
# beside it, so "drafts" stays a slug.
RESERVED_SLUGS = ("checks",)
# Routes added later (the stream details and the channel report). A post with such a slug is left
# out of the list, so that it cannot refuse the whole packet or be read as that route.
LEFT_OUT_SLUGS = ("streams", "report")
VIDEO_ID = r"^[A-Za-z0-9_-]{11}$"  # a YouTube id in the checks and drafts

PAGE_HOSTS = ("analyticendeavors.github.io", "analyticendeavors.com")
# Who may be credited: comma-separated full names. The names are private, so they are a setting and
# not in this file; unset, any name of the plain shape below is taken.
CREDITS_ENV = "AE_VIDEOS_CREDITS"
KINDS = ("thumb", "wide", "phone")
LIMITS = {"thumb": 120 * 1024, "wide": 900 * 1024, "phone": 900 * 1024}

MAX_PACKET_BYTES = 256 * 1024
MAX_ROWS = 80
MAX_NOTE = 300
LIST_ROWS = 40
LIST_CHARS = 28_000  # the extension bridge caps an answer at 32,768
STALE_AFTER = timedelta(minutes=30)
ANSWERED_SHOWN = timedelta(days=7)
WHEN_AHEAD = timedelta(days=400)
LEASE = timedelta(hours=2)
CLOCK_AHEAD = timedelta(minutes=5)  # how far ahead a packet's read_at may run
SEEN_KINDS = ("wide", "phone")  # the page pictures a person answers from
MAX_TAKES = 2
_OPEN = ("queued", "sent")
KEPT_REVS = 200  # last rev of dropped slugs, so a returning slug never repeats one
DRAFT_CHANGED = "The draft changed, please answer again"
POST_CHANGED = "The post changed, please answer again"
NOT_APPROVABLE = "This draft can no longer be approved here"
NOT_LISTED = "This post is no longer on the list"
NO_PICTURE = "The page picture is missing. Look at the post, then answer again."
PICTURE_WAIT = timedelta(hours=24)  # how long a queued answer waits for its page picture
NO_WORD = "No word from the website job. Look at the post, then answer again."


def enabled(environ: dict[str, str] | None = None) -> bool:
    """The card is listed in ``AE_PRIVATE_CARDS``; a server that does not has no Videos."""
    return CARD_ID in admin_cards.private_enabled(environ)


# ── the packet (box to server) ────────────────────────────────────────────────────────────────

Moment = Annotated[str, StringConstraints(max_length=40, pattern=_ISO_Z)]


def check_moment(value: str | None) -> str | None:
    """A validator for a :data:`Moment` that must also be a real time."""
    if value is not None and shorts._parse(value) is None:
        raise ValueError("not an ISO time")
    return value


Credit = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z .'-]{0,59}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Picture(_Strict):
    sha256: Annotated[str, StringConstraints(pattern=shorts.SHA256)]
    bytes: int = Field(ge=0, le=100_000_000)
    w: int = Field(ge=0, le=100_000)
    h: int = Field(ge=0, le=100_000)
    type: Literal["image/webp"] = "image/webp"


class Pictures(_Strict):
    thumb: Picture | None = None
    wide: Picture | None = None
    phone: Picture | None = None


class Row(_Strict):
    slug: Annotated[str, StringConstraints(pattern=SLUG)]
    video: Annotated[str, StringConstraints(pattern=shorts.YOUTUBE_ID)]
    channel: Literal["ae", "hc"]
    title: Annotated[str, StringConstraints(max_length=200)]
    excerpt: Annotated[str, StringConstraints(max_length=600)] = ""
    kind: Literal["video", "livestream"]
    read_time: Annotated[str, StringConstraints(max_length=40)] = ""
    status: Literal["draft", "live", "skipped"]
    date: Annotated[str, StringConstraints(pattern=_DATE)]
    publish_at: Moment | None = None
    credits: list[Credit] = Field(default_factory=list, max_length=2)
    ai_voice: StrictBool = False
    approvable: StrictBool
    hold: Literal["no_picture"] | None = None
    page_url: Annotated[str, StringConstraints(max_length=300)]
    pictures: Pictures = Field(default_factory=Pictures)

    @field_validator("slug")
    @classmethod
    def _slug(cls, value: str) -> str:
        if value in RESERVED_SLUGS:
            raise ValueError("that slug is a page of the Videos place; rename the post")
        return value

    @field_validator("date")
    @classmethod
    def _date(cls, value: str) -> str:
        date.fromisoformat(value)
        return value

    @field_validator("publish_at")
    @classmethod
    def _publish_at(cls, value: str | None) -> str | None:
        if value is not None and shorts._parse(value) is None:
            raise ValueError("publish_at is not an ISO time")
        return value

    @field_validator("page_url")
    @classmethod
    def _page_url(cls, value: str) -> str:
        parts = urlsplit(value)
        plain = value.isascii() and value.isprintable() and " " not in value and "\\" not in value
        if not plain or parts.scheme != "https" or parts.netloc not in PAGE_HOSTS:
            raise ValueError("page_url is an https address on the website")
        return value


class Packet(_Strict):
    version: Literal[1]
    read_at: Moment
    videos: list[Row] = Field(max_length=MAX_ROWS)

    @field_validator("read_at")
    @classmethod
    def _read_at(cls, value: str) -> str:
        if shorts._parse(value) is None:
            raise ValueError("read_at is not an ISO time")
        return value


def load_packet[M: BaseModel](raw: bytes, model: type[M], limit: int) -> M:
    """*raw* as *model*, or a 400 saying which rule it broke (never a title)."""
    if len(raw) > limit:
        raise VideosError(400, f"the packet is over {limit // 1024} KB; send less")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise VideosError(400, "the packet is not JSON") from exc
    if not isinstance(data, dict):
        raise VideosError(400, "the packet is not a JSON object")
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "packet"
        raise VideosError(400, f"the packet is refused at {where}: {first['msg']}") from exc


def parse_packet(raw: bytes) -> Packet:
    """The packet in *raw*, or a 400 saying which rule it broke (never a title).

    :raises VideosError: 400 for too large, not JSON, a broken bound or a slug named twice.
    """
    packet = load_packet(raw, Packet, MAX_PACKET_BYTES)
    for row in packet.videos:
        if row.slug in LEFT_OUT_SLUGS:
            _logger.warning("videos: post left out, its slug is a page: %r", row.slug)
    packet.videos = [row for row in packet.videos if row.slug not in LEFT_OUT_SLUGS]
    slugs = [row.slug for row in packet.videos]
    twice = next((s for s in slugs if slugs.count(s) > 1), None)
    if twice is not None:
        raise VideosError(400, f"the packet names {twice} twice")
    odd = next((r.slug for r in packet.videos if r.approvable and r.status != "draft"), None)
    if odd is not None:
        raise VideosError(400, f"the packet says {odd} is approvable but it is not a draft")
    return packet


# ── the store ─────────────────────────────────────────────────────────────────────────────────


class VideosStore(shorts.ReviewStore):
    """Records by slug: ``{row, rev, answer, held}``; ``held`` is the sha256 of each picture
    on disk. A change queues the folders (``slug``) and single pictures (``slug/kind``) to delete
    in ``gone``; they go once the state is saved."""

    KEY = "rows"
    WHAT = "Videos"

    def _sweep(self, state: dict[str, Any], now: datetime) -> list[str]:  # noqa: ARG002
        return state.pop("gone", [])

    def folder(self, slug: str) -> Path:
        if self._root is None:
            raise VideosError(
                503, f"no picture folder is set; set {DIR_ENV} (or mount /data) and retry"
            )
        if not _SLUG_RE.match(slug):
            raise VideosError(404, "no such post")
        return self._root / slug

    def drop_media(self, gone: str) -> None:
        slug, _, kind = gone.partition("/")
        if self._root is None or not _SLUG_RE.match(slug):
            return
        if not kind:
            shutil.rmtree(self._root / slug, ignore_errors=True)
        elif kind in KINDS:
            with contextlib.suppress(OSError):
                (self._root / slug / f"{kind}.webp").unlink()

    def held(self, slug: str, record: dict[str, Any], kind: str) -> str | None:
        """The stored picture's sha256, when its file is still there."""
        sha = record["held"].get(kind)
        if sha is None or self._root is None or not (self.folder(slug) / f"{kind}.webp").is_file():
            return None
        return sha


_store: VideosStore | None = None
_store_lock = threading.Lock()


def store() -> VideosStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = VideosStore(
                shorts.env_path(FILE_ENV, DATA_FILE_NAME),
                shorts.env_path(DIR_ENV, DATA_DIR_NAME),
            )
        return _store


def reset_store(replacement: VideosStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


def _seeable(record: dict[str, Any]) -> bool:
    """Whether a person can see the page: the row names a page picture, and every one it names
    is on the server."""
    row = record["row"]
    named = [kind for kind in SEEN_KINDS if kind in row["pictures"]]
    return bool(named) and all(
        store().held(row["slug"], record, kind) == _sha(row, kind) for kind in named
    )


def _answered(record: dict[str, Any]) -> bool:
    return record["answer"] is not None and record["answer"]["state"] != "failed"


def _hold(record: dict[str, Any]) -> str | None:
    """Why a draft cannot be answered yet: the box's own hold, or no picture of its page here."""
    row = record["row"]
    if row["hold"] is None and row["approvable"] and not _answered(record):
        return None if _seeable(record) else "no_picture"
    return row["hold"]


def _waiting(record: dict[str, Any]) -> bool:
    return record["row"]["approvable"] and _hold(record) is None and not _answered(record)


_ANSWER_FIELDS = (
    "id",
    "answer",
    "credits",
    "ai_voice",
    "when",
    "by",
    "by_name",
    "at",
    "state",
    "note",
    "run_url",
)


def view(record: dict[str, Any]) -> dict[str, Any]:
    """The full row as a page reads it: never the run token."""
    answer = record["answer"]
    return {
        **record["row"],
        "hold": _hold(record),
        "rev": record["rev"],
        "answer": None if answer is None else {k: answer[k] for k in _ANSWER_FIELDS},
        "waiting": _waiting(record),
    }


# ── operations: the box ───────────────────────────────────────────────────────────────────────


def _sha(row: dict[str, Any], kind: str) -> str | None:
    picture = row["pictures"].get(kind)
    return picture["sha256"] if picture else None


def _as_seen(answer: dict[str, Any], row: dict[str, Any]) -> bool:
    """Whether the row's page pictures are the ones the person answered from."""
    return all(_sha(row, kind) == sha for kind, sha in answer["saw"].items())


def _overtaken(answer: dict[str, Any] | None, old: dict[str, Any], row: dict[str, Any]) -> bool:
    """End a queued answer the new row has overtaken; whether it did.

    A sent answer is left alone: only the box's finish ends it, because live on dev is not yet
    live for readers.
    """
    if answer is None or answer["state"] != "queued":
        return False

    # one the box only left out for a while does not count; take waits for it
    another_picture = any(
        _sha(row, kind) not in (None, sha) for kind, sha in answer["saw"].items()
    )

    note = ""
    if row["video"] != answer["video"]:
        note = DRAFT_CHANGED
    elif row["status"] != "draft":
        if row["status"] != ("live" if answer["answer"] == "publish" else "skipped"):
            word = "published" if row["status"] == "live" else "skipped"
            note = f"Already {word} in GitHub"
    elif not row["approvable"]:
        note = NOT_APPROVABLE
    elif another_picture or (old["title"], old["publish_at"]) != (
        row["title"],
        row["publish_at"],
    ):
        note = POST_CHANGED
    else:
        return False
    answer["state"], answer["note"] = ("failed", note) if note else ("done", answer["note"])
    return True


def _stale_answer(answer: dict[str, Any] | None, row: dict[str, Any]) -> bool:
    """A finished answer given for another video does not stick to the new draft. The one that
    says the draft changed stays, so the person still reads why."""
    return (
        answer is not None
        and answer["state"] not in _OPEN
        and answer["video"] != row["video"]
        and answer["note"] != DRAFT_CHANGED
    )


def _unnamed(state: dict[str, Any], slug: str, now: datetime) -> None:
    """A row the packet no longer names. A sent answer keeps it whole; an answered one stays
    readable for :data:`ANSWERED_SHOWN`; the rest goes, leaving its rev behind."""
    record = state["rows"][slug]
    answer = record["answer"]
    if answer is not None:
        if answer["state"] == "sent":
            return
        changed = False
        if answer["state"] == "queued":
            answer["state"], answer["note"] = "failed", NOT_LISTED
            changed = True
        at = shorts._parse(answer["at"])
        if at is not None and now - at <= ANSWERED_SHOWN:
            if record["row"]["approvable"]:
                record["row"]["approvable"] = False
                changed = True
            record["rev"] += changed
            return
    del state["rows"][slug]
    state.setdefault("gone", []).append(slug)
    revs = state.setdefault("revs", {})
    revs.pop(slug, None)
    revs[slug] = record["rev"]
    for old in list(revs)[:-KEPT_REVS]:
        del revs[old]


def not_ahead(read_at: str, now: datetime) -> datetime:
    """A packet's ``read_at``; 400 when it is over :data:`CLOCK_AHEAD` in the future."""
    read = shorts._parse(read_at)
    if read > now + CLOCK_AHEAD:
        raise VideosError(400, "read_at is in the future; check the clock of the sending machine")
    return read


def not_older(stored: str | None, read: datetime, now: datetime) -> None:
    """409 for a packet read before the stored one."""
    last = shorts._parse(stored)
    # a stored time from the future would refuse every honest packet after it
    if last is not None and read < last <= now + CLOCK_AHEAD:
        raise VideosError(
            409, "this packet is older than the one stored; nothing changed, send a new one"
        )


def put_packet(raw: bytes, now: datetime | None = None) -> dict[str, Any]:
    """Store the box's rows. A row no longer named goes with its pictures, at once or (when
    answered) later. The answer lists the pictures needed.

    :raises VideosError: 400 for a broken packet or a ``read_at`` over :data:`CLOCK_AHEAD` in the
        future, 409 for one older than the stored one.
    """
    packet = parse_packet(raw)
    rows = [row.model_dump(mode="json") for row in packet.videos]
    now = now or shorts.utcnow()
    st = store()
    read = not_ahead(packet.read_at, now)

    def change(state: dict[str, Any]) -> dict[str, Any]:
        not_older(state.get("read_at"), read, now)
        records = state["rows"]
        need: list[dict[str, str]] = []
        for row in rows:
            row["pictures"] = {k: v for k, v in row["pictures"].items() if v is not None}
            slug = row["slug"]
            record = records.get(slug)
            if record is None:
                rev = state.get("revs", {}).pop(slug, 0) + 1
                record = records[slug] = {"row": row, "rev": rev, "answer": None, "held": {}}
            else:
                changed = _overtaken(record["answer"], record["row"], row)
                if _stale_answer(record["answer"], row):
                    record["answer"], changed = None, True
                if changed or record["row"] != row:
                    record["rev"] += 1
                record["row"] = row
            for kind in list(record["held"]):
                if kind not in row["pictures"]:
                    del record["held"][kind]
                    state.setdefault("gone", []).append(f"{slug}/{kind}")
            for kind, picture in row["pictures"].items():
                if st.held(slug, record, kind) != picture["sha256"]:
                    need.append({"slug": slug, "kind": kind, "sha256": picture["sha256"]})
        for slug in set(records) - {row["slug"] for row in rows}:
            _unnamed(state, slug, now)
        state["read_at"] = packet.read_at
        return {"ok": True, "need": need}

    return st.mutate(change, now=now)


class PictureIn(BaseModel):
    """``POST /videos/picture``: one base64 part of a row's picture."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(pattern=SLUG)
    kind: Literal["thumb", "wide", "phone"]
    sha256: str = Field(pattern=shorts.SHA256)
    part: int = Field(ge=0, le=10)
    parts: int = Field(ge=1, le=10)
    data: str = Field(
        min_length=4, max_length=shorts.PART_B64_MAX, pattern=r"^[A-Za-z0-9+/]+={0,2}$"
    )


def _is_webp(path: Path) -> bool:
    with path.open("rb") as handle:
        head = handle.read(12)
    return head[:4] == b"RIFF" and head[8:] == b"WEBP"


def decode_part(data: str, part: int, parts: int, limit: int, too_big: str) -> bytes:
    """The bytes of one uploaded part of a picture of at most *limit* bytes."""
    if part >= parts:
        raise VideosError(400, "part must be below parts")
    if parts > -(-limit // shorts.PART_BYTES) + 1:
        raise VideosError(400, too_big)
    try:
        chunk = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise VideosError(400, "data is not base64") from exc
    if not chunk or len(chunk) > shorts.PART_BYTES:
        raise VideosError(400, f"a part is 1 to {shorts.PART_BYTES // 1024} KB")
    return chunk


def put_picture(body: PictureIn) -> dict[str, Any]:
    """Keep one part; the last one checks size, sha256 and the webp magic and moves it in."""
    st = store()
    limit = LIMITS[body.kind]
    too_big = f"a {body.kind} picture is at most {limit // 1024} KB"
    chunk = decode_part(body.data, body.part, body.parts, limit, too_big)

    def change(state: dict[str, Any]) -> dict[str, Any]:
        record = state["rows"].get(body.slug)
        if record is None:
            raise VideosError(404, "send the packet for this post first")
        declared = record["row"]["pictures"].get(body.kind)
        if declared is None or declared["sha256"] != body.sha256:
            raise VideosError(409, "the packet does not name that picture or sha256; send it")
        folder = st.folder(body.slug)
        folder.mkdir(parents=True, exist_ok=True)
        size = shorts.join_part(
            folder,
            body.kind,
            body.part,
            body.parts,
            chunk,
            final=folder / f"{body.kind}.webp",
            limit=limit,
            sha256=body.sha256,
            too_big=too_big,
            looks=_is_webp,
            wrong="that file is not a webp picture",
        )
        if size is not None:
            before = _waiting(record)
            record["held"][body.kind] = body.sha256
            record["rev"] += _waiting(record) != before  # what a page shows by now is old
        return {"ok": True, "done": size is not None}

    return st.mutate(change)


def take(now: datetime | None = None) -> dict[str, Any]:
    """The oldest queued answer, or a sent one whose lease ran out (once); else ``{}``. Only a
    row that is still an approvable draft, without a hold and with the very page pictures the
    person saw, is handed out. One that waits for its picture ends as failed after
    :data:`PICTURE_WAIT`. So does a sent answer with no take left and another lease gone by, or
    one that cannot be handed out again (the box asks only when it follows no job of its own)."""
    now = now or shorts.utcnow()

    def lapsed(answer: dict[str, Any]) -> bool:
        taken = shorts._parse(answer.get("taken_at"))
        return answer["state"] == "sent" and (taken is None or now - taken > LEASE)

    def due(answer: dict[str, Any]) -> bool:
        return answer["state"] == "queued" or lapsed(answer)

    def draft(row: dict[str, Any]) -> bool:
        return row["status"] == "draft" and row["approvable"]

    def why_ended(answer: dict[str, Any], row: dict[str, Any]) -> str:
        blocked = row["hold"] is not None or not _as_seen(answer, row)
        if lapsed(answer) and (blocked or not draft(row) or answer.get("takes", 0) >= MAX_TAKES):
            return NO_WORD
        if answer["state"] != "queued" or not blocked:
            answer.pop("blocked_at", None)
            return ""
        since = shorts._parse(answer.setdefault("blocked_at", shorts._iso(now)))
        return NO_PICTURE if since is None or now - since >= PICTURE_WAIT else ""

    def change(state: dict[str, Any]) -> dict[str, Any]:
        for record in state["rows"].values():
            answer = record["answer"]
            note = why_ended(answer, record["row"]) if answer else ""
            if note:
                answer["state"], answer["note"] = "failed", note
                record["rev"] += 1
                _logger.info("videos: answer ended slug=%r", record["row"]["slug"])
        found = [
            r
            for r in state["rows"].values()
            if r["answer"] is not None
            and draft(r["row"])
            and r["row"]["hold"] is None
            and _as_seen(r["answer"], r["row"])
            and due(r["answer"])
        ]
        if not found:
            return {}
        record = min(found, key=lambda r: r["answer"]["at"])
        answer = record["answer"]
        if answer["state"] != "sent":
            answer["state"] = "sent"
            record["rev"] += 1
        answer["run"] = "r_" + secrets.token_hex(8)
        answer["taken_at"] = shorts._iso(now)
        answer["takes"] = answer.get("takes", 0) + 1
        return {
            "id": answer["id"],
            "run": answer["run"],
            "slug": record["row"]["slug"],
            "video": answer["video"],  # the one the person saw, whatever the row says now
            **{k: answer[k] for k in ("answer", "credits", "ai_voice", "when")},
        }

    return store().mutate(change, now=now)


class FinishIn(BaseModel):
    """``POST /videos/finish``: how a taken answer ended, or (``progress``) where it runs.

    The note is clipped, not refused: a 422 here would leave a real publish unreported.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=ANSWER_ID)
    run: str = Field(pattern=shorts.RUN_TOKEN)
    ok: StrictBool = False
    note: str | None = None
    run_url: str | None = Field(default=None, pattern=RUN_URL)
    progress: StrictBool = False

    @field_validator("note")
    @classmethod
    def _note(cls, value: str | None) -> str | None:
        return None if value is None else value.strip()[:MAX_NOTE]


def end_run(answer: dict[str, Any], body: FinishIn, failed: str) -> bool:
    """Apply a finish or progress report to *answer*; whether it changed."""
    before = dict(answer)
    answer["run_url"] = body.run_url or answer["run_url"]
    if body.progress:
        answer["note"] = body.note if body.note is not None else answer["note"]
    else:
        answer["state"] = "done" if body.ok else "failed"
        answer["note"] = body.note or ("" if body.ok else failed)
    return answer != before


def finish(body: FinishIn, now: datetime | None = None) -> dict[str, Any]:
    """Record a taken answer's end or progress.

    :raises VideosError: 409 when the answer is unknown, ended (but for :data:`NO_WORD`) or the
        run is stale.
    """

    def change(state: dict[str, Any]) -> dict[str, Any]:
        for record in state["rows"].values():
            answer = record["answer"]
            if answer is None or answer["id"] != body.id:
                continue
            # the end of a job given up for lost still counts, until someone answers again
            late = answer["note"] == NO_WORD and not body.progress
            if not (answer["state"] == "sent" or late) or answer.get("run") != body.run:
                break
            changed = end_run(answer, body, "the publish failed")
            if not body.progress:
                _logger.info(
                    "videos: finished slug=%r state=%r", record["row"]["slug"], answer["state"]
                )
            if changed:
                record["rev"] += 1
            return {"ok": True}
        raise VideosError(409, "that answer is not current any more; nothing was recorded")

    return store().mutate(change, now=now)


# ── operations: the pages ─────────────────────────────────────────────────────────────────────


class AnswerIn(BaseModel):
    """The body of an answer, the same on the Admin Center and the Streams site."""

    model_config = ConfigDict(extra="forbid")

    rev: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]  # true is not a rev
    answer: Literal["publish", "skip"]
    credits: list[Credit] = Field(max_length=2)
    ai_voice: StrictBool
    when: str = Field(max_length=40)
    confirm: StrictBool = False


def _when(value: str, now: datetime) -> str:
    if value in ("video", "now"):
        return value
    moment = shorts._parse(value) if re.match(_ISO_Z, value) else None
    if moment is None or not now < moment <= now + WHEN_AHEAD:
        raise VideosError(400, "when is video, now or a future ISO time (Z) within 400 days")
    return shorts._iso(moment)


def people() -> list[str]:
    """The names in :data:`CREDITS_ENV`, in the page's button order; ``[]`` when unset."""
    names = (n.strip() for n in (os.environ.get(CREDITS_ENV) or "").split(","))
    return list(dict.fromkeys(n for n in names if n))


def answer(
    slug: str,
    body: AnswerIn,
    by: str,
    by_name: str,
    channel: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Queue one person's answer; the first one wins.

    :raises VideosError: 400 for a skip without ``confirm``, a bad ``when`` or a credit that is
        neither in :data:`CREDITS_ENV` nor already on the post; 404 for no such
        row; 409 with the current row for a stale ``rev`` or a row that is not waiting.
    """
    now = now or shorts.utcnow()
    if body.answer == "skip" and not body.confirm:
        raise VideosError(400, "skipping deletes the draft page; send confirm true")
    when = _when(body.when, now)
    chosen = [] if body.ai_voice else list(dict.fromkeys(body.credits))

    def change(state: dict[str, Any]) -> dict[str, Any]:
        record = _get(state, slug, channel)
        if body.rev != record["rev"]:
            raise VideosError(
                409, "this post changed since you opened it; look again", state=view(record)
            )
        if not _waiting(record):
            raise VideosError(409, "this post is not waiting for an answer", state=view(record))
        if not set(chosen) <= {*people(), *record["row"]["credits"]}:
            raise VideosError(400, f"credits are names on the post or listed in {CREDITS_ENV}")
        record["answer"] = {
            "id": "a_" + secrets.token_hex(8),
            "answer": body.answer,
            "video": record["row"]["video"],
            "credits": chosen,
            "ai_voice": body.ai_voice,
            "when": when,
            "by": by,
            "by_name": by_name,
            "at": shorts._iso(now),
            "state": "queued",
            "note": "",
            "run_url": None,
            # the page pictures this person could see; a post that waits has them all here
            "saw": {k: v for k, v in record["held"].items() if k in SEEN_KINDS},
        }
        record["rev"] += 1
        return view(record)

    result = store().mutate(change, now=now)
    _logger.info("videos: answer slug=%r answer=%r by=%r", slug, body.answer, by)
    return result


def _get(state: dict[str, Any], slug: str, channel: str | None = None) -> dict[str, Any]:
    record = state["rows"].get(slug)
    if record is None or (channel is not None and record["row"]["channel"] != channel):
        raise VideosError(404, "no such post; reload the list")
    return record


def _order(records: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """Waiting by publish time, then upcoming (soonest first), then past (newest first)."""

    def moment(record: dict[str, Any]) -> float:
        row = record["row"]
        parsed = shorts._parse(row["publish_at"] or row["date"])
        return parsed.timestamp() if parsed else 0.0

    def key(record: dict[str, Any]) -> tuple[int, float]:
        at = moment(record)
        if _waiting(record):
            return 0, at if record["row"]["publish_at"] else float("inf")
        if record["row"]["publish_at"] and at > now.timestamp():
            return 1, at
        return 2, -at

    return sorted(records, key=key)


def _size(value: Any) -> int:
    """The answer's length as the bridge counts it: UTF-16 units of the compact JSON."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return len(text.encode("utf-16-le", "replace")) // 2


def list_videos(now: datetime | None = None) -> dict[str, Any]:
    """The Admin Center's list: at most 40 rows without excerpt, under the bridge's cap."""
    now = now or shorts.utcnow()
    state = store().read()
    records = _order(list(state["rows"].values()), now)
    read_at = state.get("read_at")
    read = shorts._parse(read_at)
    out: dict[str, Any] = {
        "read_at": read_at,
        "stale": read is None or now - read > STALE_AFTER,
        "waiting": sum(_waiting(r) for r in records),
        "people": people(),
        "videos": [],
    }
    size = _size(out)
    for record in records[:LIST_ROWS]:
        row = view(record)
        del row["excerpt"]
        size += _size(row) + 1
        if size >= LIST_CHARS:
            break
        out["videos"].append(row)
    return out


def waiting_posts(now: datetime | None = None) -> tuple[list[dict[str, Any]], bool]:
    """The rows that wait for an answer, next one first, and whether the box's list is fresh:
    with an old one, no row does not mean that nothing waits."""
    posts, sure = unfinished_posts(now)
    return [post for post in posts if post["waiting"]], sure


def unfinished_posts(now: datetime | None = None) -> tuple[list[dict[str, Any]], bool]:
    """Like :func:`waiting_posts`, with the drafts that cannot be answered now (held, no picture
    here) and those whose answer is queued or sent: that one may still fail and come back."""
    now = now or shorts.utcnow()
    state = store().read()
    read = shorts._parse(state.get("read_at"))

    def unfinished(record: dict[str, Any]) -> bool:
        on_its_way = _answered(record) and record["answer"]["state"] in _OPEN
        draft = record["row"]["status"] == "draft"
        return _waiting(record) or (draft and (on_its_way or not _answered(record)))

    found = [r for r in state["rows"].values() if unfinished(r)]
    sure = read is not None and now - read <= STALE_AFTER
    return [view(r) for r in _order(found, now)], sure


def member_list(now: datetime | None = None) -> dict[str, Any]:
    """Steve's list: AE rows that wait, plus rows answered in the last 7 days."""
    now = now or shorts.utcnow()
    records = _order(list(store().read()["rows"].values()), now)
    return {"videos": [view(r) for r in records if _listed(r, now)], "people": people()}


def _listed(record: dict[str, Any], now: datetime) -> bool:
    if record["row"]["channel"] != "ae":
        return False
    if _waiting(record):
        return True
    at = shorts._parse(record["answer"]["at"]) if record["answer"] else None
    return at is not None and now - at <= ANSWERED_SHOWN


def detail(slug: str) -> dict[str, Any]:
    return {"video": view(_get(store().read(), slug))}


def member_detail(slug: str, now: datetime | None = None) -> dict[str, Any]:
    """One row, only while :func:`member_list` shows it; else 404."""
    record = _get(store().read(), slug, "ae")
    if not _listed(record, now or shorts.utcnow()):
        raise VideosError(404, "no such post; reload the list")
    return {"video": view(record)}


def picture(slug: str, kind: str) -> tuple[bytes, str]:
    """A stored picture and its sha256, read under the lock a replacement also holds."""
    if kind not in KINDS:
        raise VideosError(404, "no such picture")
    st = store()
    with st.lock:
        record = _get(st.read(), slug)
        sha = st.held(slug, record, kind)
        if sha is None:
            raise VideosError(404, "that picture is not on the server (yet)")
        data = (st.folder(slug) / f"{kind}.webp").read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise VideosError(404, "that picture is not on the server (any more)")
    return data, sha


def picture_part(slug: str, kind: str, part: int) -> dict[str, Any]:
    """One base64 part (at most 24,000 characters) of a stored picture, the bridge's cap."""
    return as_part(*picture(slug, kind), part)


def as_part(data: bytes, sha: str, part: int) -> dict[str, Any]:
    """Part *part* of a stored webp as the pages read it."""
    size = shorts.SERVE_BYTES
    parts = max(1, -(-len(data) // size))
    if part < 0 or part >= parts:
        raise VideosError(404, "no such part")
    return {
        "part": part,
        "parts": parts,
        "sha256": sha,
        "type": "image/webp",
        "data": base64.b64encode(data[part * size : (part + 1) * size]).decode("ascii"),
    }
