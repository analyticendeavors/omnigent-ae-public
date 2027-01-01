"""Recorded videos, drafts of chapters, captions and the first comment: the server (2026-12-31).

Why: the video checks say what is still open on a video; the box can draft the chapters, the
corrected captions and the first comment, but each must be read and answered by Reid before it
goes to YouTube. This keeps the drafts the box pushes, takes Reid's answer, hands it back to the
box once and records how it ended. Nothing here writes to YouTube. :mod:`.video_drafts_relay` is
the box's side, :mod:`.router` the HTTP side, and :mod:`.video_checks` joins the parts into the
video's checks.

State is one JSON file (``AE_VIDEO_DRAFTS_FILE``, default ``/data/ae-video-drafts.json``, an empty
value keeps it in memory). The card, lock, save and errors are :mod:`.videos`'. An operation here
reads the video checks before or after it holds its own lock, never while, and the checks do the
same with this store. Draft text is data: stored and returned as plain text, never logged.
"""

# video_checks imports this module, so it is imported only inside the functions that read it

from __future__ import annotations

import logging
import re
import secrets
import threading
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from ae_omni_policies import shorts_review as shorts
from ae_omni_policies import videos

_logger = logging.getLogger(__name__)

FILE_ENV = "AE_VIDEO_DRAFTS_FILE"
DATA_FILE_NAME = "ae-video-drafts.json"

ANSWER_ID = r"^d_[0-9a-f]{8,32}$"
PARTS = ("chapters", "captions", "comment")

MAX_PACKET_BYTES = 256 * 1024
MAX_VIDEOS = 40
MAX_WORDS = 100
MAX_WORD = 80
KEPT = timedelta(days=200)

MIN_CHAPTERS, MAX_CHAPTERS = 3, 30
MIN_CHAPTER_SECONDS = 10
MAX_CHAPTER_TITLE = 100

NO_WORD = "No word from the job. Look at the video, then answer again."
NOT_LISTED = "This video is no longer on the list."
NOT_PUBLIC = "This video is not public yet."
ANSWERED = "This has already been answered"
OTHER_VIDEO = (
    "The video changed its channel or became a livestream. Look at the video, then answer again."
)
# what the checks say when a part needs no draft any more; the click refuses it
ALREADY = {
    "chapters": "The video already has chapters.",
    "captions": "The video already has corrected captions.",
    "comment": "The video already has a first comment.",
}
_OPEN = ("queued", "sent")

# ── the packet (box to server) ────────────────────────────────────────────────────────────────

# by name: the packet has a field called "videos"
Moment = videos.Moment
_moment = videos.check_moment
Int = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]
Word = Annotated[str, StringConstraints(max_length=MAX_WORD)]


class _Draft(videos._Strict):
    sha256: str = Field(pattern=shorts.SHA256)
    made_at: Moment

    _made_at = field_validator("made_at")(_moment)


class ChapterRow(videos._Strict):
    start: Int
    title: Annotated[str, StringConstraints(max_length=200)]


class ChaptersDraft(_Draft):
    rows: list[ChapterRow] = Field(max_length=60)
    duration_s: Int


class Change(videos._Strict):
    before: Word
    after: Word
    n: Int


class CaptionsDraft(_Draft):
    words: list[Change] = Field(max_length=MAX_WORDS)
    lines: Int
    total: Int
    more: Int


class CommentDraft(_Draft):
    text: Annotated[str, StringConstraints(max_length=2000)]


class Video(videos._Strict):
    video: str = Field(pattern=videos.VIDEO_ID)
    channel: Literal["ae", "hc"]
    chapters: ChaptersDraft | None = None
    captions: CaptionsDraft | None = None
    comment: CommentDraft | None = None


class Packet(videos._Strict):
    version: Literal[1]
    read_at: Moment
    videos: list[Video] = Field(max_length=MAX_VIDEOS)

    _read_at = field_validator("read_at")(_moment)


# ── the store ─────────────────────────────────────────────────────────────────────────────────


def _promote(part: dict[str, Any]) -> None:
    """The draft that waited behind an answer on its way becomes the draft once it ended."""
    if part["answer"]["state"] in ("done", "failed") and part.get("next"):
        part["draft"] = part.pop("next")
        part["rev"] += 1


class DraftsStore(shorts.ReviewStore):
    """``rows``: video to ``{parts}``; a part is ``{rev, draft, answer}``, with ``next`` while
    a newer draft waits behind an answer on its way. ``seq`` numbers the answers."""

    KEY = "rows"
    WHAT = "video drafts"

    def mutate(self, change: Any, *, now: datetime | None = None) -> Any:
        """As the base, but a file of another version is never written over."""

        def guarded(state: dict[str, Any]) -> Any:
            if state.get("version") != 1:
                raise shorts.ShortsSaveError(
                    f"{self.WHAT} file has an unknown version; fix or remove it"
                )
            return change(state)

        return super().mutate(guarded, now=now)

    def _sweep(self, state: dict[str, Any], now: datetime) -> list[str]:
        for video, record in list(state["rows"].items()):
            if "parts" not in record:
                continue
            for name, part in list(record["parts"].items()):
                answer = part["answer"] or {}
                if answer.get("state") in _OPEN:
                    continue
                stamps = (part["draft"]["made_at"], answer.get("at"), answer.get("done_at"))
                if now - max(shorts._parse(s) for s in stamps if s) > KEPT:
                    del record["parts"][name]
            if not record["parts"]:
                del state["rows"][video]
        return []


_store: DraftsStore | None = None
_store_lock = threading.Lock()


def store() -> DraftsStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = DraftsStore(shorts.env_path(FILE_ENV, DATA_FILE_NAME))
        return _store


def reset_store(replacement: DraftsStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


# ── joined into the checks ────────────────────────────────────────────────────────────────────


def snapshot() -> dict[str, dict[str, Any]]:
    """Every video's parts, read now. Take it before holding the checks' lock."""
    state = store().read()
    if state.get("version") != 1:  # not ours to read; the checks list still works
        _logger.warning("video drafts: the state file has an unknown version")
        return {}
    return state["rows"]


def _counts(answer: dict[str, Any], read_at: str | None) -> bool:
    """Whether a done answer still outweighs the checks: no packet was read after it."""
    done = answer.get("done_at") or answer["at"]
    return read_at is None or shorts._parse(read_at) <= shorts._parse(done)


def _answer(part: dict[str, Any], read_at: str | None) -> dict[str, Any] | None:
    """The answer that holds for *part*'s draft: a done one to an older draft is over once the
    checks have been read again."""
    answer = part["answer"]
    if (
        answer is not None
        and answer["state"] == "done"
        and answer["sha256"] != part["draft"]["sha256"]
        and not _counts(answer, read_at)
    ):
        return None
    return answer


def overlaid(record: dict[str, Any], drafts: dict[str, Any]) -> dict[str, Any]:
    """A checks record's row with what was done or skipped here: a done part reads ``ok`` until
    a packet read after it, a skipped one ``none`` unless the packet says ``ok``. A skipped
    comment also sets ``no_pin``: there is nothing to pin."""
    row = record["row"]
    parts = drafts.get(row["video"], {}).get("parts", {})
    changed: dict[str, Any] = {}
    for name, part in parts.items():
        answer = part["answer"]
        if answer is None:
            continue
        if answer["state"] == "skipped":
            if row["checks"][name]["state"] != "ok":
                changed[name] = {"state": "none", "note": "", "n": None}
        elif answer["state"] == "done" and _counts(answer, record.get("read_at")):
            changed[name] = {"state": "ok", "note": "", "n": None}
    if not changed:
        return row
    skipped = changed.get("comment", {}).get("state") == "none"
    return {**row, "checks": {**row["checks"], **changed}, **({"no_pin": True} if skipped else {})}


def waiting(row: dict[str, Any], read_at: str | None, drafts: dict[str, Any]) -> int:
    """How many drafts wait for an answer on an open part of the (overlaid) *row*."""
    parts = drafts.get(row["video"], {}).get("parts", {})
    return sum(
        row["checks"][name]["state"] == "open"
        and ((answer := _answer(part, read_at)) is None or answer["state"] == "failed")
        for name, part in parts.items()
    )


def view(video: str, read_at: str | None, drafts: dict[str, Any]) -> dict[str, Any]:
    """``drafts`` of the open video: never the run token."""
    parts = drafts.get(video, {}).get("parts", {})
    out: dict[str, Any] = {}
    for name in PARTS:
        part = parts.get(name)
        if part is None:
            out[name] = {"rev": 0, "draft": None, "answer": None}
            continue
        answer = _answer(part, read_at)
        failed = ""
        if answer is not None and answer["sha256"] != part["draft"]["sha256"]:
            # It ended for another draft: only why it failed is still said. The overlay stays.
            failed = answer["note"] if answer["state"] == "failed" else ""
            answer = None
        if answer is not None:
            keys = ("id", "answer", "content", "sha256", "at", "state", "note")
            answer = {k: answer[k] for k in keys}
        out[name] = {"rev": part["rev"], "draft": part["draft"], "answer": answer}
        if failed:
            out[name]["failed_note"] = failed
    return out


# ── operations: the box ───────────────────────────────────────────────────────────────────────


def put_packet(raw: bytes, now: datetime | None = None) -> dict[str, Any]:
    """Store the box's drafts. A part or video left out keeps what is stored; a new draft replaces
    the old one, or waits beside it (the newest only) while an answer to it is on its way.

    :raises videos.VideosError: 400 for a broken packet or a date in the future, 409 for a packet
        older than the stored one.
    """
    packet = videos.load_packet(raw, Packet, MAX_PACKET_BYTES)
    if len({v.video for v in packet.videos}) != len(packet.videos):
        raise videos.VideosError(400, "the packet names a video twice")
    now = now or shorts.utcnow()
    read = videos.not_ahead(packet.read_at, now)

    def change(state: dict[str, Any]) -> dict[str, Any]:
        videos.not_older(state.get("read_at"), read, now)
        for item in packet.videos:
            record = state["rows"].setdefault(item.video, {"parts": {}})
            parts = record.setdefault("parts", {})
            for name in PARTS:
                draft = getattr(item, name)
                if draft is None:
                    continue
                part = parts.get(name)
                if part is None:
                    part = parts[name] = {"rev": 0, "draft": None, "answer": None}
                answer = part["answer"]
                same = part["draft"] is not None and part["draft"]["sha256"] == draft.sha256
                if answer is not None and answer["state"] in _OPEN:
                    if same:
                        part.pop("next", None)
                    else:
                        part["next"] = draft.model_dump(mode="json")
                    continue
                if same:
                    continue
                if answer is not None and answer["state"] in ("failed", "skipped"):
                    part["answer"] = None
                part["draft"] = draft.model_dump(mode="json")
                part["rev"] += 1
        state["read_at"] = packet.read_at
        return {"ok": True}

    return store().mutate(change, now=now)


def take(now: datetime | None = None) -> dict[str, Any]:
    """The oldest queued answer, ``{}`` when none. A sent one is never handed out again: after
    :data:`.videos.LEASE` without a word it ends as failed."""
    from ae_omni_policies import video_checks

    now = now or shorts.utcnow()
    listed = video_checks.store().read()["rows"]

    def change(state: dict[str, Any]) -> dict[str, Any]:
        found: list[tuple[str, str, str, dict[str, Any], dict[str, Any]]] = []
        for video, record in state["rows"].items():
            for name, part in record.get("parts", {}).items():
                answer = part["answer"]
                if answer is None or answer["state"] not in _OPEN:
                    continue
                why = ""
                row = listed.get(video, {}).get("row")
                if answer["state"] == "sent":
                    if now - shorts._parse(answer["taken_at"]) > videos.LEASE:
                        why, answer["no_word"] = NO_WORD, True
                elif row is None:
                    why = NOT_LISTED
                elif row["channel"] != answer.get("channel") or row["kind"] != "long":
                    why = OTHER_VIDEO
                elif name == "comment" and not video_checks._out(row, now):
                    why = NOT_PUBLIC
                elif name == "comment" and row["checks"][name]["state"] == "ok":
                    why = ALREADY[name]
                else:
                    found.append((answer.get("seq", 0), video, name, part))
                if why:
                    answer["state"], answer["note"] = "failed", why
                    part["rev"] += 1
                    _promote(part)
                    _logger.info("video drafts: answer ended video=%r part=%r", video, name)
        if not found:
            return {}
        _seq, video, name, part = min(found, key=lambda f: f[:3])
        answer = part["answer"]
        answer["state"] = "sent"
        answer["run"] = "r_" + secrets.token_hex(8)
        answer["taken_at"] = shorts._iso(now)
        part["rev"] += 1
        return {
            "id": answer["id"],
            "run": answer["run"],
            "video": video,
            "channel": answer["channel"],
            "part": name,
            "content": answer["content"],
            "sha256": answer["sha256"],
        }

    return store().mutate(change, now=now)


class FinishIn(videos.FinishIn):
    """``POST /videos/drafts/finish``."""

    id: str = Field(pattern=ANSWER_ID)


def finish(body: FinishIn, now: datetime | None = None) -> dict[str, Any]:
    """Record how a taken answer ended.

    :raises videos.VideosError: 409 when the answer is unknown, ended (but for
        :data:`NO_WORD`) or the run is stale.
    """
    now = now or shorts.utcnow()

    def change(state: dict[str, Any]) -> dict[str, Any]:
        for video, record in state["rows"].items():
            for name, part in record.get("parts", {}).items():
                answer = part["answer"]
                if answer is None or answer["id"] != body.id:
                    continue
                # the end of a job given up for lost still counts, until answered again
                late = answer.get("no_word", False) and not body.progress
                if not (answer["state"] == "sent" or late) or answer.get("run") != body.run:
                    break
                if videos.end_run(answer, body, "the job failed"):
                    part["rev"] += 1
                if not body.progress:
                    answer.pop("no_word", None)
                if answer["state"] == "done":
                    answer["done_at"] = shorts._iso(now)
                _logger.info(
                    "video drafts: finished video=%r part=%r state=%r",
                    video,
                    name,
                    answer["state"],
                )
                _promote(part)
                return {"ok": True}
        raise videos.VideosError(409, "that answer is not current any more; nothing was recorded")

    return store().mutate(change, now=now)


# ── the rules for what Reid sends ─────────────────────────────────────────────────────────────

_REFUSED_IN_TITLE = re.compile(r"[<>@#]")


def _bad(why: str) -> videos.VideosError:
    return videos.VideosError(400, why)


def chapter_rows(content: Any, duration_s: int) -> list[dict[str, Any]]:
    """The rows as YouTube will take them (the box's ``set-chapters.js`` checks them again).

    :raises videos.VideosError: 400 with one sentence naming the row.
    """
    if not isinstance(content, list) or not MIN_CHAPTERS <= len(content) <= MAX_CHAPTERS:
        raise _bad(f"Give at least {MIN_CHAPTERS} and at most {MAX_CHAPTERS} chapters.")
    rows: list[dict[str, Any]] = []
    for number, item in enumerate(content, 1):
        start = item.get("start") if isinstance(item, dict) else None
        title = item.get("title") if isinstance(item, dict) else None
        if type(start) is not int or not isinstance(title, str):  # a bool is not a time
            raise _bad(f"Row {number} needs a time in whole seconds and a title.")
        if any(c in title for c in "\r\n\u2028\u2029"):
            raise _bad(f"Row {number} has a line break in its title.")
        if shorts._CONTROL.search(title):
            raise _bad(f"Row {number} has a control character in its title.")
        title = title.strip()
        if not title:
            raise _bad(f"Row {number} has no title.")
        if len(title) > MAX_CHAPTER_TITLE:
            raise _bad(f"Row {number} has a title over {MAX_CHAPTER_TITLE} characters.")
        if _REFUSED_IN_TITLE.search(title):
            raise _bad(f"Row {number} has <, >, @ or # in its title.")
        if not rows and start != 0:
            raise _bad("Row 1 must start at 0:00.")
        if rows and start - rows[-1]["start"] < MIN_CHAPTER_SECONDS:
            raise _bad(
                f"Row {number} must start at least {MIN_CHAPTER_SECONDS} seconds after "
                f"row {number - 1}."
            )
        if start > duration_s - MIN_CHAPTER_SECONDS:
            raise _bad(
                f"Row {number} must start at least {MIN_CHAPTER_SECONDS} seconds before "
                "the video ends."
            )
        rows.append({"start": start, "title": title})
    return rows


# Copied from the box's post-comment.js (commentProblems) on 2026-12-31, so a comment is refused at
# the click and not by the job. Change both together.
MAX_COMMENT = 2000
TAKEAWAY_COUNT = 3
TAKEAWAY_MAX = 200
ALLOWED_HOSTS = (
    "analyticendeavors.com",
    "go-ae.org",
    "docs.databricks.com",
    "learn.microsoft.com",
)
_LEARN_BLOCKED = ("answers", "users", "collections", "profile", "training", "shows")
_DOTTED_NAMES = frozenset(
    {"ASP.NET", "Node.js", "Vue.js", "Next.js", "Nuxt.js", "React.js", "Three.js", "D3.js"}
    | {"Express.js", "Chart.js", "e.g", "i.e"}
)


def _units(text: str) -> int:
    """The length as the box's JavaScript counts it: UTF-16 units."""
    return len(text.encode("utf-16-le", "replace")) // 2


_URL_LINE = re.compile(r"(Article|Docs): (\S+)")
_SCHEME = re.compile(r"https?://|www\.", re.IGNORECASE)
_DOTTED = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+")


def _url_allowed(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname or ""
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return False
    if not re.fullmatch(r"[a-z0-9.-]+", host) or "\\" in url:
        return False
    if not any(host == h or host.endswith(f".{h}") for h in ALLOWED_HOSTS):
        return False
    if host == "learn.microsoft.com":
        path = [s for s in parts.path.split("/") if s]
        if any(s.lower() in (".", "..", "%2e", "%2e%2e") for s in path):
            return False
        if path and re.fullmatch(r"[A-Za-z]{2}(-[A-Za-z]{2})?", path[0]):
            path = path[1:]
        if path and path[0].lower() in _LEARN_BLOCKED:
            return False
    return True


def comment_text(content: Any) -> str:
    """Three takeaway lines, one ``Article:`` line, at most one ``Docs:`` line.

    :raises videos.VideosError: 400 with one sentence, naming the row when one is at fault.
    """
    if not isinstance(content, str):
        raise _bad("The comment must be text.")
    text = content.replace("\r\n", "\n")
    try:
        shorts._text(text, "The comment", limit=MAX_COMMENT, required=True)
    except shorts.ShortsError as exc:
        raise _bad(f"{exc.message}.") from exc
    if _units(text) > MAX_COMMENT:
        raise _bad(f"The comment is at most {MAX_COMMENT} characters.")
    takeaways, links = 0, []
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if re.search(r"[<>`#@]", line):
            raise _bad(f"Row {number} has <, >, a backtick, # or @.")
        if not line:
            continue
        if found := _URL_LINE.fullmatch(line):
            links.append(found[1])
            if not _url_allowed(found[2]):
                raise _bad(
                    f"Row {number} must link with https to an AE domain, go-ae.org or the "
                    "Databricks or Microsoft documentation."
                )
            continue
        if links:
            raise _bad(f"Row {number} is a takeaway after the Article or Docs line.")
        if _SCHEME.search(line) or any(
            m not in _DOTTED_NAMES and any(p[:1].isalpha() for p in m.split(".")[1:])
            for m in _DOTTED.findall(line)
        ):
            raise _bad(f"Row {number} has a link, domain or dotted name; write it in words.")
        if _units(line) > TAKEAWAY_MAX:
            raise _bad(f"Row {number} is over {TAKEAWAY_MAX} characters.")
        takeaways += 1
    if takeaways != TAKEAWAY_COUNT:
        raise _bad(f"The comment needs exactly {TAKEAWAY_COUNT} takeaway lines, not {takeaways}.")
    if links not in (["Article"], ["Article", "Docs"]):
        raise _bad("The comment needs one Article line, then at most one Docs line.")
    return text.strip()


# ── operations: the clicks ────────────────────────────────────────────────────────────────────


class AnswerIn(BaseModel):
    """``POST /videos/checks/{video}/drafts/{part}``."""

    model_config = ConfigDict(extra="forbid")

    rev: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]
    answer: Literal["publish", "skip"]
    sha256: str = Field(pattern=shorts.SHA256)
    content: Any = None


class UndoIn(BaseModel):
    """``POST /videos/checks/{video}/drafts/{part}/undo``."""

    model_config = ConfigDict(extra="forbid")

    rev: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]


def _click(video: str, change: Any, now: datetime) -> dict[str, Any]:
    """Run *change*, then answer with the open video; a 409 carries it too. The checks are read
    only once this store's lock is free."""
    from ae_omni_policies import video_checks

    try:
        store().mutate(change, now=now)
    except videos.VideosError as exc:
        if exc.status != 409:
            raise
        state = video_checks.detail(video, now)["video"]
        raise videos.VideosError(409, exc.message, state=state) from None
    return video_checks.detail(video, now)


def answer(video: str, name: str, body: AnswerIn, now: datetime | None = None) -> dict[str, Any]:
    """Queue Reid's publish, or keep his skip.

    :raises videos.VideosError: 404 for no such video; 409 for an old rev or draft, or a part
        already on its way or done; 400 for content YouTube or the box would refuse.
    """
    from ae_omni_policies import video_checks

    now = now or shorts.utcnow()
    record = video_checks._record(video_checks.store().read(), video)
    row = record["row"]

    def change(state: dict[str, Any]) -> None:
        part = state["rows"].get(video, {}).get("parts", {}).get(name)
        if part is None or part["rev"] != body.rev or part["draft"]["sha256"] != body.sha256:
            raise videos.VideosError(409, videos.DRAFT_CHANGED)
        held = _answer(part, record.get("read_at"))
        if held is not None and held["state"] in (*_OPEN, "done"):
            raise videos.VideosError(409, ANSWERED)
        content: Any = None
        if body.answer == "publish":
            if row["checks"][name]["state"] == "ok":
                raise videos.VideosError(409, ALREADY[name])
            if row["kind"] != "long":
                raise _bad("A livestream is answered in its own review.")
            if name == "comment" and not video_checks._out(row, now):
                raise _bad(NOT_PUBLIC)
        if body.answer == "skip" or name == "captions":
            if body.content is not None:
                raise _bad("This answer takes no text.")
        elif name == "chapters":
            content = chapter_rows(body.content, part["draft"]["duration_s"])
        else:
            content = comment_text(body.content)
        state["seq"] = state.get("seq", 0) + 1
        part["answer"] = {
            "seq": state["seq"],
            "channel": row["channel"],
            "id": "d_" + secrets.token_hex(8),
            "answer": body.answer,
            "content": content,
            "sha256": body.sha256,
            "at": shorts._iso(now),
            "state": "queued" if body.answer == "publish" else "skipped",
            "note": "",
            "run_url": None,
        }
        part["rev"] += 1

    result = _click(video, change, now)
    _logger.info("video drafts: answered video=%r part=%r answer=%r", video, name, body.answer)
    return result


def undo(video: str, name: str, body: UndoIn, now: datetime | None = None) -> dict[str, Any]:
    """Take a skip back.

    :raises videos.VideosError: 404 for no such video; 409 for an old rev or anything but a skip.
    """
    from ae_omni_policies import video_checks

    now = now or shorts.utcnow()
    video_checks._record(video_checks.store().read(), video)

    def change(state: dict[str, Any]) -> None:
        part = state["rows"].get(video, {}).get("parts", {}).get(name)
        if part is None or part["rev"] != body.rev:
            raise videos.VideosError(409, videos.DRAFT_CHANGED)
        if part["answer"] is None or part["answer"]["state"] != "skipped":
            raise videos.VideosError(409, "Only a skip can be taken back")
        part["answer"] = None
        part["rev"] += 1

    return _click(video, change, now)
