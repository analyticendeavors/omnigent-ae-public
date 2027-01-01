"""Video checks, AE and HC: the server's store (2026-12-31).

Why: after a video is out there are small things to do on YouTube (chapters, captions, a first
comment, an end screen) and nothing showed which were still open. The box reads YouTube and its
own jobs and pushes one packet; this keeps it, joins Reid's own ticks and the blog post's state,
and serves the Social tab. Nothing here writes to YouTube.
:mod:`.video_checks_relay` is the box's side and :mod:`.router` the HTTP side.

State is one JSON file (``AE_VIDEO_CHECKS_FILE``, default ``/data/ae-video-checks.json``, an empty
value keeps it in memory); thumbnails sit under ``AE_VIDEO_CHECKS_DIR``, one folder per video.
What the box says (``rows``, ``channels``, ``jobs``) and what Reid said (``mine``: ticks and the
HC blog request) are kept apart, so no packet clears a tick. Both change under the one lock of
the store, so a tick and a packet arriving together keep both.

The card is :mod:`.videos`' card, and the lock, save, errors, packet rules, picture parts and
run reports are its too. Text from YouTube is other people's data: stored and returned as plain
text, never logged.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import shutil
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator

from ae_omni_policies import shorts_review as shorts
from ae_omni_policies import video_drafts, videos

_logger = logging.getLogger(__name__)

FILE_ENV = "AE_VIDEO_CHECKS_FILE"
DIR_ENV = "AE_VIDEO_CHECKS_DIR"
DATA_FILE_NAME = "ae-video-checks.json"
DATA_DIR_NAME = "ae-video-checks"

VIDEO_ID = videos.VIDEO_ID
BLOG_ID = r"^b_[0-9a-f]{8,32}$"
JOB_URL = r"^https://github\.com/[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}/actions/[A-Za-z0-9_./-]{1,150}$"

MAX_PACKET_BYTES = 256 * 1024
MAX_VIDEOS = 160
MAX_JOBS = 40
THUMB_LIMIT = videos.LIMITS["thumb"]

CHANNELS = ("ae", "hc")
CHECKS = ("lead", "chapters", "captions", "comment", "links", "playlist")
TICKS = ("pinned", "endscreen", "thumbnail")

STALE_AFTER = timedelta(hours=14)
RECENT = timedelta(days=30)
TICKS_KEPT = timedelta(days=200)
ROWS_KEPT = timedelta(days=185)
OLDER_PAGE = 40
TEXT_CAPS = (100, 60, 40)  # tried in turn before a row is left out of a large answer
NOT_LISTED = "This video is no longer on the list"
NOT_PUBLIC = "this video is not public yet"
HAS_POST = "there is already a blog post for this video"
NO_WORD = "No word from the website job. Look for the draft, then ask again."


# ── the packet (box to server) ────────────────────────────────────────────────────────────────


class _Strict(BaseModel):
    model_config = ConfigDict(extra="ignore")


Moment = videos.Moment  # by name: the packet has a field called "videos"
_moment = videos.check_moment
Note = Annotated[str, StringConstraints(max_length=200)]
Count = Annotated[int, Field(strict=True, ge=0, le=100_000)]


class Channel(_Strict):
    read_at: Moment
    held: Annotated[int, Field(strict=True, ge=0, le=999)] | None = None
    complete: StrictBool
    note: Note = ""

    _read_at = field_validator("read_at")(_moment)


class Check(_Strict):
    state: Literal["ok", "open", "unknown", "later"]
    note: Note = ""
    n: Count | None = None


class Checks(_Strict):
    lead: Check
    chapters: Check
    captions: Check
    comment: Check
    links: Check
    playlist: Check


class Row(_Strict):
    video: Annotated[str, StringConstraints(pattern=VIDEO_ID)]
    channel: Literal["ae", "hc"]
    kind: Literal["long", "live"]
    title: Annotated[str, StringConstraints(max_length=200)]
    public_at: Moment
    thumb: videos.Picture | None = None
    checks: Checks
    # the live blog post's slug; "" for none; left out when the register could not be read
    post: Annotated[str, StringConstraints(pattern=f"^$|{videos.SLUG}")] | None = None

    _public_at = field_validator("public_at")(_moment)


class Job(_Strict):
    id: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    label: Annotated[str, StringConstraints(max_length=60)]
    effect: Annotated[str, StringConstraints(max_length=160)] = ""
    state: Literal["ok", "late", "failed", "unknown"]
    last_ok: Moment | None = None
    url: Annotated[str, StringConstraints(max_length=300, pattern=JOB_URL)] | None = None

    _last_ok = field_validator("last_ok")(_moment)


class Packet(_Strict):
    version: Literal[1]
    read_at: Moment
    channels: dict[Literal["ae", "hc"], Channel]
    videos: list[Row] = Field(max_length=MAX_VIDEOS)
    jobs: list[Job] = Field(max_length=MAX_JOBS)

    _read_at = field_validator("read_at")(_moment)


def parse_packet(raw: bytes) -> Packet:
    """The packet in *raw*, or a 400 saying which rule it broke (never a title).

    :raises videos.VideosError: 400 for too large, not JSON, a broken bound, a video named
        twice or one of a channel the packet says it did not read.
    """
    packet = videos.load_packet(raw, Packet, MAX_PACKET_BYTES)
    seen: set[str] = set()
    for row in packet.videos:
        if row.video in seen:
            raise videos.VideosError(400, f"the packet names {row.video} twice")
        if row.channel not in packet.channels:
            raise videos.VideosError(
                400, f"the packet names a {row.channel} video but no {row.channel} channel"
            )
        seen.add(row.video)
    return packet


# ── the store ─────────────────────────────────────────────────────────────────────────────────


class ChecksStore(shorts.ReviewStore):
    """``rows``: video to ``{row, held, read_at}`` (the thumbnail's sha256 on disk, and the
    channel's date when a packet last named the video); ``mine``: video to
    ``{ticks, blog, left}``, ``left`` being when the video left the list."""

    KEY = "rows"
    WHAT = "video checks"

    def _sweep(self, state: dict[str, Any], now: datetime) -> list[str]:
        mine = state.get("mine", {})
        for video, said in list(mine.items()):
            left = shorts._parse(said.get("left"))
            if left is None or now - left <= TICKS_KEPT:
                continue
            blog = said.get("blog")
            if blog is None or blog["state"] not in videos._OPEN:
                del mine[video]
        return state.pop("gone", [])

    def folder(self, video: str) -> Path:
        if self._root is None:
            raise videos.VideosError(
                503, f"no picture folder is set; set {DIR_ENV} (or mount /data) and retry"
            )
        return self._root / video  # every caller's id matched VIDEO_ID: no dot, no slash

    def drop_media(self, gone: str) -> None:
        if self._root is not None:
            shutil.rmtree(self._root / gone, ignore_errors=True)

    def held(self, video: str, record: dict[str, Any]) -> str | None:
        """The stored thumbnail's sha256, when its file is still there."""
        sha = record["held"]
        if sha is None or self._root is None or not (self._root / video / "thumb.webp").is_file():
            return None
        return sha


_store: ChecksStore | None = None
_store_lock = threading.Lock()


def store() -> ChecksStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = ChecksStore(
                shorts.env_path(FILE_ENV, DATA_FILE_NAME),
                shorts.env_path(DIR_ENV, DATA_DIR_NAME),
            )
        return _store


def reset_store(replacement: ChecksStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


# ── operations: the box ───────────────────────────────────────────────────────────────────────


def put_packet(raw: bytes, now: datetime | None = None) -> dict[str, Any]:
    """Store the box's read. A video leaves when its channel was read in full without it, or
    when it is unnamed and public for over :data:`ROWS_KEPT`; a channel left out, or read in
    part, keeps its other rows. A channel older than the stored one changes nothing of that
    channel. Lists the thumbnails needed.

    :raises videos.VideosError: 400 for a broken packet or a date in the future, 409 for a packet
        older than the stored one.
    """
    packet = parse_packet(raw)
    now = now or shorts.utcnow()
    read = videos.not_ahead(packet.read_at, now)
    reads = {name: videos.not_ahead(c.read_at, now) for name, c in packet.channels.items()}
    st = store()

    def change(state: dict[str, Any]) -> dict[str, Any]:
        videos.not_older(state.get("read_at"), read, now)
        records, mine = state["rows"], state.setdefault("mine", {})
        need: list[dict[str, str]] = []
        channels = state.setdefault("channels", {})
        stale: set[str] = set()
        for name, at in reads.items():
            try:
                videos.not_older(channels.get(name, {}).get("read_at"), at, now)
            except videos.VideosError:
                stale.add(name)
        for row in (r.model_dump(mode="json") for r in packet.videos):
            video = row["video"]
            if row["channel"] in stale:
                continue
            record = records.setdefault(video, {"held": None})
            record["row"] = row
            record["read_at"] = packet.channels[row["channel"]].read_at
            thumb = row["thumb"]
            if thumb is None:
                if record["held"] is not None:
                    record["held"] = None
                    state.setdefault("gone", []).append(video)
            elif st.held(video, record) != thumb["sha256"]:
                need.append({"video": video, "sha256": thumb["sha256"]})
            if video in mine:
                mine[video].pop("left", None)
        named = {r.video for r in packet.videos}
        for video in set(records) - named:
            row = records[video]["row"]
            name = row["channel"]
            channel = None if name in stale else packet.channels.get(name)
            aged = now - shorts._parse(row["public_at"]) > ROWS_KEPT
            if not aged and (channel is None or not channel.complete):
                continue
            del records[video]
            state.setdefault("gone", []).append(video)
            said = mine.get(video)
            if said is not None:
                said["left"] = shorts._iso(now)
                blog = said.get("blog")
                if blog is not None and blog["state"] == "queued":
                    blog["state"], blog["note"] = "failed", NOT_LISTED
        for name in CHANNELS:
            if name in stale:
                continue
            if name in packet.channels:
                channels[name] = {**packet.channels[name].model_dump(mode="json"), "kept": False}
            elif name in channels:
                channels[name]["kept"] = True
        state["jobs"] = [job.model_dump(mode="json") for job in packet.jobs]
        state["read_at"] = packet.read_at
        return {"ok": True, "need": need}

    return st.mutate(change, now=now)


class PictureIn(BaseModel):
    """``POST /videos/checks/picture``: one base64 part of a video's thumbnail."""

    model_config = ConfigDict(extra="forbid")

    video: str = Field(pattern=VIDEO_ID)
    sha256: str = Field(pattern=shorts.SHA256)
    part: int = Field(ge=0, le=10)
    parts: int = Field(ge=1, le=10)
    data: str = Field(
        min_length=4, max_length=shorts.PART_B64_MAX, pattern=r"^[A-Za-z0-9+/]+={0,2}$"
    )


def put_picture(body: PictureIn) -> dict[str, Any]:
    """Keep one part; the last one checks size, sha256 and the webp magic and moves it in."""
    st = store()
    too_big = f"a thumbnail is at most {THUMB_LIMIT // 1024} KB"
    chunk = videos.decode_part(body.data, body.part, body.parts, THUMB_LIMIT, too_big)

    def change(state: dict[str, Any]) -> dict[str, Any]:
        record = state["rows"].get(body.video)
        if record is None:
            raise videos.VideosError(404, "send the packet for this video first")
        declared = record["row"]["thumb"]
        if declared is None or declared["sha256"] != body.sha256:
            raise videos.VideosError(
                409, "the packet does not name that picture or sha256; send it"
            )
        folder = st.folder(body.video)
        folder.mkdir(parents=True, exist_ok=True)
        size = shorts.join_part(
            folder,
            "thumb",
            body.part,
            body.parts,
            chunk,
            final=folder / "thumb.webp",
            limit=THUMB_LIMIT,
            sha256=body.sha256,
            too_big=too_big,
            looks=videos._is_webp,
            wrong="that file is not a webp picture",
        )
        if size is not None:
            record["held"] = body.sha256
        return {"ok": True, "done": size is not None}

    return st.mutate(change)


def _posts() -> dict[str, dict[str, Any]]:
    """The Videos store's posts by YouTube id, read now; a waiting one wins over another."""
    posts: dict[str, dict[str, Any]] = {}
    for record in videos.store().read()["rows"].values():
        video = record["row"]["video"]
        if video not in posts or videos.view(record)["waiting"]:
            posts[video] = record
    return posts


# The lease below follows videos.take; share the two once that function is free to change.
def take(now: datetime | None = None) -> dict[str, Any]:
    """The oldest HC blog request to start, ``{}`` when none. One whose post already exists ends
    as done; a sent one with no take left and another lease gone by ends as failed."""
    now = now or shorts.utcnow()

    def lapsed(blog: dict[str, Any]) -> bool:
        taken = shorts._parse(blog.get("taken_at"))
        return blog["state"] == "sent" and (taken is None or now - taken > videos.LEASE)

    def change(state: dict[str, Any]) -> dict[str, Any]:
        posts = _posts()
        found: list[tuple[str, str, dict[str, Any]]] = []
        for video, said in state.get("mine", {}).items():
            blog = said.get("blog")
            if blog is None or not (blog["state"] == "queued" or lapsed(blog)):
                continue
            record = state["rows"].get(video)
            row = None if record is None else record["row"]
            if video in posts or (row is not None and row.get("post")):
                blog["state"], blog["note"] = "done", ""
            elif blog["state"] == "sent" and blog.get("takes", 0) >= videos.MAX_TAKES:
                blog["state"], blog["note"] = "failed", NO_WORD
                _logger.info("video checks: no word video=%r", video)
            elif row is None or row["channel"] != "hc":
                blog["state"], blog["note"] = "failed", NOT_LISTED
            elif not _out(row, now):
                blog["state"], blog["note"] = "failed", NOT_PUBLIC
            else:
                found.append((blog["at"], video, blog))
        if not found:
            return {}
        _at, video, blog = min(found, key=lambda f: f[:2])
        blog["state"] = "sent"
        blog["run"] = "r_" + secrets.token_hex(8)
        blog["taken_at"] = shorts._iso(now)
        blog["takes"] = blog.get("takes", 0) + 1
        # at and takes let the box find a run it already started
        return {
            "id": blog["id"],
            "run": blog["run"],
            "video": video,
            "at": blog["at"],
            "takes": blog["takes"],
        }

    return store().mutate(change, now=now)


class FinishIn(videos.FinishIn):
    """``POST /videos/checks/blog/finish``."""

    id: str = Field(pattern=BLOG_ID)


def finish(body: FinishIn, now: datetime | None = None) -> dict[str, Any]:
    """Record a taken request's end or progress.

    :raises videos.VideosError: 409 when the request is unknown, ended (but for
        :data:`NO_WORD`) or the run is stale.
    """

    def change(state: dict[str, Any]) -> dict[str, Any]:
        for video, said in state.get("mine", {}).items():
            blog = said.get("blog")
            if blog is None or blog["id"] != body.id:
                continue
            # as a blog answer: a job given up for lost still counts, until asked again
            late = blog["note"] == NO_WORD and not body.progress
            if not (blog["state"] == "sent" or late) or blog.get("run") != body.run:
                break
            videos.end_run(blog, body, "the draft failed")
            if not body.progress:
                _logger.info("video checks: finished video=%r state=%r", video, blog["state"])
            return {"ok": True}
        raise videos.VideosError(409, "that request is not current any more; nothing was recorded")

    return store().mutate(change, now=now)


# ── operations: the pages ─────────────────────────────────────────────────────────────────────


DRAFT_TOO_LONG = "This draft is too long to show here. Do this one in YouTube Studio."


def _out(row: dict[str, Any], now: datetime) -> bool:
    return shorts._parse(row["public_at"]) <= now


def _blog_square(row: dict[str, Any], post: dict[str, Any] | None, now: datetime) -> str:
    if post is None:
        slug = row.get("post")
        if slug is not None:
            return "ok" if slug else "none"
        if row["channel"] == "hc":
            return "none"
        return "unknown" if _out(row, now) else "later"
    if post["row"]["status"] != "draft":
        return "ok"
    if videos.view(post)["waiting"]:
        return "open"
    answer = post["answer"]
    return "ok" if answer is not None and answer["state"] != "failed" else "later"


def _list_row(
    row: dict[str, Any], said: dict[str, Any], post: dict[str, Any] | None, now: datetime
) -> dict[str, Any]:
    out = _out(row, now)
    ticks = said.get("ticks", {})
    checks = row["checks"]
    waits = post is not None and videos.view(post)["waiting"]
    # a skipped comment can never be pinned, so it is not missed
    wanted = [t for t in TICKS if not (t == "pinned" and row.get("no_pin"))]
    missing = sum(t not in ticks for t in wanted) if out else 0
    if not out:
        studio = "later"
    else:
        studio = "open" if missing else "ok"
    # said only when true, so a row never reads as done over something not read
    unread = any(checks[c]["state"] == "unknown" for c in CHECKS)
    return {
        "video": row["video"],
        "channel": row["channel"],
        "title": row["title"],
        "public_at": row["public_at"],
        "squares": {
            "blog": _blog_square(row, post, now),
            "chapters": checks["chapters"]["state"],
            "captions": checks["captions"]["state"],
            "comment": checks["comment"]["state"],
            "studio": studio,
        },
        "open": sum(checks[c]["state"] == "open" for c in CHECKS) + missing + waits,
        "blog_slug": (row.get("post") or None) if post is None else post["row"]["slug"],
        "blog_waits": waits,
        **({"unknown": True} if unread else {}),
    }


def _rows(state: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """Every video as a list row, the latest ``public_at`` first."""
    posts, mine = _posts(), state.get("mine", {})
    drafts = video_drafts.snapshot()
    records = sorted(
        state["rows"].values(),
        key=lambda r: (shorts._parse(r["row"]["public_at"]), r["row"]["video"]),
        reverse=True,
    )
    out = []
    for record in records:
        row = video_drafts.overlaid(record, drafts)
        video = row["video"]
        shown = _list_row(row, mine.get(video, {}), posts.get(video), now)
        if waits := video_drafts.waiting(row, record.get("read_at"), drafts):
            shown["drafts"] = waits
        out.append(shown)
    return out


def _fit(
    out: dict[str, Any],
    texts: list[tuple[list[dict[str, Any]], str]],
    drops: list[tuple[list[dict[str, Any]], int]],
) -> dict[str, Any]:
    """Keep *out* under the bridge's cap: shorten *texts* (list, key) first, then leave rows out
    of *drops* (list, which end) in turn, rows with a waiting post after all others. ``cut``
    says what happened, and is absent otherwise."""
    titles, rows = False, 0

    def large() -> bool:
        return videos._size(out) + 60 >= videos.LIST_CHARS  # 60: room for "cut"

    for cap in TEXT_CAPS:
        if not large():
            break
        for items, key in texts:
            for item in items:
                if len(item[key]) > cap:
                    item[key], titles = item[key][: cap - 1] + "…", True
    for spare_waiting in (True, False):
        for items, end in drops:
            while large():
                can = [
                    i
                    for i, item in enumerate(items)
                    if not (spare_waiting and item.get("blog_waits"))
                ]
                if not can:
                    break
                items.pop(can[end])
                rows += 1
    if titles or rows:
        out["cut"] = {"titles": titles, "rows": rows}
    return out


def _older(rows: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    return [r for r in rows if now - shorts._parse(r["public_at"]) > RECENT]


def _unmet(state: dict[str, Any]) -> set[str]:
    """The videos with an open machine check: all that counts once a video is over 30 days old."""
    drafts = video_drafts.snapshot()
    return {
        video
        for video, record in state["rows"].items()
        if any(
            video_drafts.overlaid(record, drafts)["checks"][c]["state"] == "open" for c in CHECKS
        )
    }


def _kept_from(state: dict[str, Any], record: dict[str, Any]) -> str | None:
    """The date of a row its channel's last read did not renew, else ``None``."""
    channel = state.get("channels", {}).get(record["row"]["channel"])
    if channel is None:
        return None
    read = record.get("read_at")
    if read is not None and shorts._parse(read) < shorts._parse(channel["read_at"]):
        return read
    return channel["read_at"] if channel["kept"] else None


def list_checks(now: datetime | None = None) -> dict[str, Any]:
    """The Social tab's two groups: coming (soonest last) and the last 30 days (newest first)."""
    now = now or shorts.utcnow()
    state = store().read()
    rows = _rows(state, now)
    old = _older(rows, now)
    old_ids = {r["video"] for r in old}
    fresh = [r for r in rows if r["video"] not in old_ids]
    coming = [r for r in fresh if shorts._parse(r["public_at"]) > now]
    recent = [r for r in fresh if shorts._parse(r["public_at"]) <= now]
    channels = state.get("channels", {})
    read = shorts._parse(state.get("read_at"))
    need_by = {c: sum(r["open"] > 0 for r in fresh if r["channel"] == c) for c in CHANNELS}
    unmet = _unmet(state)
    old_by = {c: sum(r["video"] in unmet for r in old if r["channel"] == c) for c in CHANNELS}
    kept: dict[str, str] = {}
    for row in fresh:  # only what the list shows; an older row says its own when opened
        name, since = row["channel"], _kept_from(state, state["rows"][row["video"]])
        if since is not None:
            kept[name] = min(kept.get(name, since), since, key=shorts._parse)
    jobs = [j for j in state.get("jobs", []) if j["state"] in ("late", "failed")]
    out = {
        "read_at": state.get("read_at"),
        "stale": read is None or now - read > STALE_AFTER,
        "need": sum(need_by.values()),
        "need_by": need_by,
        "held": {c: channels.get(c, {}).get("held") for c in CHANNELS},
        "kept_from": kept,
        "jobs": jobs,
        "coming": coming,
        "recent": recent,
        "older": {"count": len(old), "missing": sum(old_by.values()), "by": old_by},
    }
    # the oldest of the last 30 days goes first, then the video furthest ahead
    return _fit(
        out,
        [(coming, "title"), (recent, "title"), (jobs, "effect"), (jobs, "label")],
        [(recent, -1), (coming, 0)],
    )


def list_older(
    page: int, channel: str | None = None, now: datetime | None = None
) -> dict[str, Any]:
    """Every video over 30 days old, 40 a page from page 1, newest first: the HC blog button and
    the Studio ticks of one with nothing open are reached from here."""
    now = now or shorts.utcnow()
    found = [r for r in _older(_rows(store().read(), now), now) if channel in (None, r["channel"])]
    pages = max(1, -(-len(found) // OLDER_PAGE))
    shown = found[(page - 1) * OLDER_PAGE : page * OLDER_PAGE]
    return _fit({"videos": shown, "page": page, "pages": pages}, [(shown, "title")], [(shown, -1)])


def list_jobs(ours: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The server's own job rows (*ours*, in the :class:`Job` shape), then the box's."""
    jobs = [*(ours or []), *store().read().get("jobs", [])]
    return _fit({"jobs": jobs}, [(jobs, "effect"), (jobs, "label")], [(jobs, -1)])


def _record(state: dict[str, Any], video: str) -> dict[str, Any]:
    record = state["rows"].get(video)
    if record is None:
        raise videos.VideosError(404, "no such video; reload the list")
    return record


def _view(
    state: dict[str, Any], video: str, now: datetime, drafts: dict[str, Any]
) -> dict[str, Any]:
    """One video in full: never the run token. *drafts* is :func:`.video_drafts.snapshot`."""
    record = _record(state, video)
    row = video_drafts.overlaid(record, drafts)
    said = state.get("mine", {}).get(video, {})
    ticks, blog = said.get("ticks", {}), said.get("blog")
    out = {
        **_list_row(row, said, _posts().get(video), now),
        "kind": row["kind"],
        "thumb": row["thumb"],
        "checks": row["checks"],
        "ticks": {t: ticks.get(t) for t in TICKS},
        "blog": None
        if blog is None
        else {k: blog[k] for k in ("id", "state", "at", "note", "run_url")},
        "kept_from": _kept_from(state, record),
        "drafts": video_drafts.view(video, record.get("read_at"), drafts),
    }
    captions = out["drafts"]["captions"]["draft"]
    if captions is not None:  # the one part that can outgrow the bridge's cap
        while captions["words"] and videos._size({"video": out}) >= videos.LIST_CHARS:
            captions["words"].pop()
            captions["more"] += 1
    # characters of two units and JSON escapes can outgrow it in any part: leave drafts out,
    # the largest first, so the video always loads
    for part in sorted(out["drafts"].values(), key=videos._size, reverse=True):
        if videos._size({"video": out}) < videos.LIST_CHARS:
            break
        if part["draft"] is not None:
            part["draft"], part["left_out"] = None, DRAFT_TOO_LONG
            if part["answer"] is not None:
                part["answer"]["content"] = None
    return out


def detail(video: str, now: datetime | None = None) -> dict[str, Any]:
    state = store().read()
    return {"video": _view(state, video, now or shorts.utcnow(), video_drafts.snapshot())}


def _said(state: dict[str, Any], video: str) -> dict[str, Any]:
    return state.setdefault("mine", {}).setdefault(video, {"ticks": {}, "blog": None})


class TickIn(BaseModel):
    """``POST /videos/checks/{video}/tick``: Reid's own word about YouTube Studio."""

    model_config = ConfigDict(extra="forbid")

    tick: Literal["pinned", "endscreen", "thumbnail"]
    on: StrictBool


def tick(video: str, body: TickIn, now: datetime | None = None) -> dict[str, Any]:
    """Set or clear one tick.

    :raises videos.VideosError: 404 for no such video; 409 for pinning a comment the check has
        not found.
    """
    now = now or shorts.utcnow()
    drafts = video_drafts.snapshot()  # before the lock below, never under it

    def change(state: dict[str, Any]) -> dict[str, Any]:
        row = video_drafts.overlaid(_record(state, video), drafts)
        if body.on and body.tick == "pinned" and row["checks"]["comment"]["state"] != "ok":
            raise videos.VideosError(
                409,
                "the first comment is skipped, so there is nothing to pin"
                if row.get("no_pin")
                else "the first comment is not there yet, so it cannot be pinned",
                state=_view(state, video, now, drafts),
            )
        ticks = _said(state, video)["ticks"]
        if body.on:
            ticks.setdefault(body.tick, {"at": shorts._iso(now)})
        else:
            ticks.pop(body.tick, None)
        return {"video": _view(state, video, now, drafts)}

    return store().mutate(change, now=now)


def ask_blog(video: str, now: datetime | None = None) -> dict[str, Any]:
    """Queue an HC video's blog draft.

    :raises videos.VideosError: 404 for no such video; 409 for an AE or not yet public one, one
        already asked (unless it failed), or one that has a post.
    """
    now = now or shorts.utcnow()
    drafts = video_drafts.snapshot()

    def change(state: dict[str, Any]) -> dict[str, Any]:
        row = _record(state, video)["row"]
        blog = state.get("mine", {}).get(video, {}).get("blog")
        why = None
        if row["channel"] != "hc":
            why = "only an HC video is put on the AE blog from here"
        elif not _out(row, now):
            why = NOT_PUBLIC
        elif blog is not None and blog["state"] != "failed":
            why = "this video has already been asked for"
        elif video in _posts() or row.get("post"):
            why = HAS_POST
        if why is not None:
            raise videos.VideosError(409, why, state=_view(state, video, now, drafts))
        _said(state, video)["blog"] = {
            "id": "b_" + secrets.token_hex(8),
            "state": "queued",
            "at": shorts._iso(now),
            "note": "",
            "run_url": None,
        }
        return {"video": _view(state, video, now, drafts)}

    result = store().mutate(change, now=now)
    _logger.info("video checks: blog asked video=%r", video)
    return result


def picture_part(video: str, part: int) -> dict[str, Any]:
    """One base64 part of a stored thumbnail, read under the lock a replacement also holds."""
    st = store()
    with st.lock:
        record = _record(st.read(), video)
        sha, thumb = st.held(video, record), record["row"]["thumb"]
        if sha is None or thumb is None or sha != thumb["sha256"]:
            raise videos.VideosError(404, "that picture is not on the server (yet)")
        data = (st.folder(video) / "thumb.webp").read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise videos.VideosError(404, "that picture is not on the server (any more)")
    return videos.as_part(data, sha, part)
