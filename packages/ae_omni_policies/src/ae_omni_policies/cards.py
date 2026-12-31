"""Question cards: what a chat asks the owner without stopping (2026-12-09).

Why: the owner runs long chats where agents ask questions. A question asked in plain chat text
shows on no list, and a pop-up stops the whole chat, so agents avoided pop-ups and the questions
got buried. An agent now files a card with ``ask_later`` and keeps working;
``GET /v1/ae/cards/waiting`` lists every open card with the merges and stopped chats that
also wait on the owner, and
``POST /v1/ae/cards/{id}/answer`` posts the answer into the asking chat.

One record per card, in a JSON file beside the progress state (``/data/ae-cards.json``,
:data:`STATE_FILE_ENV` overrides it), locked and written like the progress state. A card that is
answered or closed is kept :data:`SETTLED_KEEP_S` seconds, then dropped; the progress step that
names it by ``card_id`` is frozen done when it settles, so the drop loses nothing.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from ae_omni_policies import preset_runs

STATE_FILE_ENV = "AE_CARDS_STATE_FILE"
STATE_FILE_NAME = "ae-cards.json"
#: The one folder on the host a picture may live under. The server runs in a container, so its
#: own home says nothing about the host's files: unset, cards take no pictures.
PICTURE_ROOT_ENV = "AE_CARDS_PICTURE_ROOT"

KINDS = ("decide", "look", "task", "vote", "run")
Kind = Literal["decide", "look", "task", "vote", "run"]
#: Why the owner cleared a waiting item, in the words the chat reads.
DISMISS_REASONS = {
    "already_done": "already done",
    "not_needed": "not needed",
    "wrong_ask": "the ask was wrong",
}
CLOSED_BY = ("user", "agent")

MAX_OPEN_PER_SESSION = 20
#: Settled records kept at most; open cards never count and are never evicted.
MAX_CARDS = 500
SETTLED_KEEP_S = 48 * 3600
#: How long the owner can restore a card the agent replaced.
REPLACED_UNDO_S = 600
MAX_SUPERSEDES = 5
#: Hops followed down a chain of replaced cards.
MAX_CHAIN = 50
TEXT_MAX = 300
CHOICE_MAX = 40
DETAIL_MAX = 90
MORE_MAX = 1500
MAX_CHOICES = 4
MAX_PICTURES = 4
PICTURE_PATH_MAX = 500
ANSWER_MAX = 2000
MESSAGE_ID_MAX = 120
PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
PAGE_SUFFIXES = (".html", ".htm")
_TAG = re.compile(r"[a-z0-9-]{3,40}")
#: ``..`` anywhere, a query, a fragment, a percent escape or a scheme colon: the characters the
#: chat's inline image rule refuses, so a card picture loads only where a chat image would.
_REFUSED_IN_PATH = re.compile(r"\.\.|[?#%:\\\x00-\x1f]")


#: A choice label that reads like the server's own "Merge for me" button (2026-12-11): an agent's
#: card must never look like the owner's one-time yes to merge, so filing one is refused.
_MERGE_FOR_ME = re.compile(r"merge\W+for\W+me", re.IGNORECASE)


class CardInvalid(ValueError):
    """The card cannot be stored; the message says what to change."""


class CardsFull(CardInvalid):
    """A cap is reached; the message says which and what to do."""


class CardsState(preset_runs.StateFile):
    """``{"cards": {card_id: record}, "nudges": {session_id: record}}``, locked and saved like
    the preset run state. ``nudges`` is :mod:`waiting_nudge`'s, kept here so a restart cannot
    send a chat a second note the same day. ``queue`` and ``queue_notes`` are
    :mod:`answer_queue`'s (round 4, 2026-12-11); ``stop_dismissals`` is
    :mod:`stop_dismissals`'s; ``held`` and ``delivered`` are
    :mod:`held_messages`'s (2026-12-17), as is ``answered``, the swap card's answers (PR 964
    fix round 1); ``start_requests`` is :mod:`start_requests`'s (2026-12-18);
    ``question_notes`` is :mod:`question_guard`'s (2026-12-21). A key missing here is dropped
    on every read."""

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {
            "cards": {},
            "nudges": {},
            "queue": {},
            "queue_notes": {},
            "stop_dismissals": {},
            "held": {},
            "delivered": {},
            "answered": {},
            "start_requests": {},
            "question_notes": {},
        }


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """:data:`STATE_FILE_ENV` (empty: memory only), else the ``/data`` file if ``/data`` exists."""
    env = environ if environ is not None else os.environ
    if STATE_FILE_ENV in env:
        raw = (env[STATE_FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: CardsState | None = None


def shared_state() -> CardsState:
    """The one state object per path the routes use."""
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = CardsState(path)
    return _shared


def reset_shared() -> None:
    """Forget the shared state object (tests)."""
    global _shared
    _shared = None


# ---------------------------------------------------------------------------
# Shape checks


def picture_root(environ: Mapping[str, str] | None = None) -> str:
    """The host folder pictures may live under (:data:`PICTURE_ROOT_ENV`), ``""`` when unset."""
    env = environ if environ is not None else os.environ
    return (env.get(PICTURE_ROOT_ENV) or "").strip().rstrip("/")


PICTURES_OFF = (
    f"pictures are off on this server ({PICTURE_ROOT_ENV} is not set), so the card was filed "
    "without them; describe the picture in words or ask the user to open the file"
)


def usable_pictures(pictures: Any) -> tuple[Any, str | None]:
    """``(pictures, None)`` when pictures are on or none were given, else ``(None, why)``."""
    if pictures and not picture_root():
        return None, PICTURES_OFF
    return pictures, None


PAGES_OFF = (
    f"vote pages are off on this server ({PICTURE_ROOT_ENV} is not set), so the card was filed "
    "without the page; give the user the file path in more"
)


def usable_page(page: Any) -> tuple[Any, str | None]:
    """:func:`usable_pictures` for a vote card's page."""
    if page and not picture_root():
        return None, PAGES_OFF
    return page, None


def clean_picture(
    path: Any,
    *,
    root: str | None = None,
    what: str = "picture",
    suffixes: tuple[str, ...] = PICTURE_SUFFIXES,
) -> str:
    """The absolute path to store for *path*, or :class:`CardInvalid` saying why not.

    Mirrors the chat's inline image rule (an absolute or ``~/`` path, a raster extension, no
    ``..``, query, fragment, percent escape or scheme) and adds the host's own limit: under
    :func:`picture_root` only. The path names a file on the host, which the server cannot see
    from its container, so the host file read is the gate for whether it exists. A vote card's
    ``page`` passes the same rule with *what* ``page`` and the HTML *suffixes*.
    """
    base = root if root is not None else picture_root()
    if not base:
        raise CardInvalid(PICTURES_OFF)
    if not isinstance(path, str) or not path.strip():
        raise CardInvalid(f"each {what} must be a file path")
    text = path.strip()
    if text.startswith("~/"):
        text = f"{base}/{text[2:]}"
    if len(text) > PICTURE_PATH_MAX:
        raise CardInvalid(f"a {what} path is over {PICTURE_PATH_MAX} characters: {text[:40]}...")
    if not text.startswith("/"):
        raise CardInvalid(f"{what} {text!r} must be an absolute path or start with ~/")
    if _REFUSED_IN_PATH.search(text):
        raise CardInvalid(
            f"{what} {text!r} has a character a chat image refuses (.., ?, #, %, :, a "
            "backslash or a control character); use the plain file path"
        )
    if not text.lower().endswith(suffixes):
        kinds = ", ".join(s.lstrip(".") for s in suffixes)
        raise CardInvalid(f"{what} {text!r} must be one of: {kinds}")
    if not text.startswith(f"{base}/"):
        raise CardInvalid(f"{what} {text!r} is outside {base}; copy it under {base} first")
    return text


def _shown(value: Any) -> Any:
    """*value* without Unicode format characters (category Cf) when it is text. They draw as
    nothing, and a run card's ``more`` is a prompt the user pastes elsewhere: words they cannot
    see must not ride along."""
    if not isinstance(value, str):
        return value
    return "".join(ch for ch in value if unicodedata.category(ch) != "Cf")


def _clean_card(
    *,
    kind: Any,
    text: Any,
    choices: Any,
    pictures: Any,
    message_id: Any,
    choice_details: Any = None,
    more: Any = None,
    page: Any = None,
    tag: Any = None,
    recommended: Any = None,
    choice_pictures: Any = None,
    multi_select: Any = None,
) -> dict[str, Any]:
    if kind not in KINDS:
        raise CardInvalid(f"kind must be one of {', '.join(KINDS)}")
    words = " ".join(_shown(str(text or "")).split())
    if not 1 <= len(words) <= TEXT_MAX:
        raise CardInvalid(f"the question must be 1 to {TEXT_MAX} characters")
    picks = [] if choices is None else choices
    if not isinstance(picks, list) or len(picks) > MAX_CHOICES:
        raise CardInvalid(f"choices must be a list of at most {MAX_CHOICES} short labels")
    labels_ = []
    for pick in picks:
        label = " ".join(_shown(pick).split()) if isinstance(pick, str) else ""
        if not 1 <= len(label) <= CHOICE_MAX:
            raise CardInvalid(f"each choice must be 1 to {CHOICE_MAX} characters")
        if _MERGE_FOR_ME.search(label):
            raise CardInvalid(
                "a choice cannot read 'Merge for me': only the server's own button on a pull "
                "request's step gives the owner's yes to merge. Ask in other words."
            )
        labels_.append(label)
    details: list[str] = []
    if choice_details:
        if not isinstance(choice_details, list) or len(choice_details) != len(labels_):
            raise CardInvalid(
                'choice_details must have one entry per choice ("" for a choice with none)'
            )
        for detail in choice_details:
            line = " ".join(_shown(detail).split()) if isinstance(detail, str) else None
            if line is None or len(line) > DETAIL_MAX:
                raise CardInvalid(f"each choice detail must be at most {DETAIL_MAX} characters")
            details.append(line)
    if recommended is not None:
        if not labels_:
            raise CardInvalid("recommended needs choices; leave it out for a free-text answer")
        if type(recommended) is not int or not 0 <= recommended < len(labels_):
            raise CardInvalid(
                "recommended must be the index of one choice, counting from 0 "
                f"(0 to {len(labels_) - 1} here)"
            )
    if multi_select is not None and type(multi_select) is not bool:
        raise CardInvalid("multi_select must be true or false")
    if multi_select and len(labels_) < 2:
        raise CardInvalid(
            "multi_select needs at least two choices; leave it out for a single pick or a "
            "free-text answer"
        )
    extra = _shown(more).strip() if isinstance(more, str) else more
    if extra is not None and extra != "" and not isinstance(extra, str):
        raise CardInvalid("more must be text")
    if extra and len(extra) > MORE_MAX:
        raise CardInvalid(f"more must be at most {MORE_MAX} characters")
    if tag is not None and not (isinstance(tag, str) and _TAG.fullmatch(tag)):
        raise CardInvalid("tag must be 3 to 40 of a-z, 0-9 and -")
    shots = [] if pictures is None else pictures
    if not isinstance(shots, list) or len(shots) > MAX_PICTURES:
        raise CardInvalid(f"pictures must be a list of at most {MAX_PICTURES} file paths")
    per_choice = [] if choice_pictures is None else choice_pictures
    if not isinstance(per_choice, list) or (per_choice and len(per_choice) != len(labels_)):
        raise CardInvalid("choice_pictures must be a list with exactly one file path per choice")
    if per_choice and shots:
        raise CardInvalid("give pictures or choice_pictures, not both")
    if multi_select and per_choice:
        # The card ticks plain tiles only; a picture tile still sends on one click (2026-12-18).
        raise CardInvalid(
            "multi_select cannot go with choice_pictures; put the pictures in pictures instead"
        )
    if message_id is not None and not (
        isinstance(message_id, str) and 1 <= len(message_id) <= MESSAGE_ID_MAX
    ):
        message_id = None
    return {
        "kind": kind,
        "text": words,
        "choices": labels_,
        "choice_details": details,
        "more": extra or None,
        "page": None if page is None else clean_picture(page, what="page", suffixes=PAGE_SUFFIXES),
        "tag": tag,
        "pictures": [clean_picture(p) for p in shots],
        "message_id": message_id,
        "recommended": recommended,
        "multi_select": bool(multi_select),
        "choice_pictures": [clean_picture(p) for p in per_choice],
    }


_SHA = re.compile(r"[0-9a-f]{40}")
_REPO = re.compile(r"[a-z0-9_.-]+/[a-z0-9_.-]+")


def clean_merge_pr(merge_pr: Any, kind: Any) -> dict[str, Any] | None:
    """A look card's bound pull request as stored: ``{"repo", "number", "sha"}`` with the repo
    lowercased and the full 40-character head SHA, plus ``title`` when the server read one
    from GitHub (the route adds it; an agent's ``pr`` cannot carry it), or ``None``."""
    if merge_pr is None:
        return None
    if kind != "look":
        raise CardInvalid("pr goes only on a look card")
    if not isinstance(merge_pr, Mapping):
        raise CardInvalid("pr must be {repo, number, sha}")
    repo = str(merge_pr.get("repo") or "").strip().lower()
    number = merge_pr.get("number")
    sha = str(merge_pr.get("sha") or "").strip().lower()
    if not _REPO.fullmatch(repo) or any(not part.strip(".") for part in repo.split("/")):
        raise CardInvalid("pr.repo must be owner/name")
    if type(number) is not int or number < 1:
        raise CardInvalid("pr.number must be the pull request number")
    if not _SHA.fullmatch(sha):
        raise CardInvalid("pr.sha must be the full 40-character head SHA")
    bound: dict[str, Any] = {"repo": repo, "number": number, "sha": sha}
    title = merge_pr.get("title")
    if title is not None:
        if not isinstance(title, str):
            raise CardInvalid("pr.title must be text")
        bound["title"] = title.strip()[:300]
    return bound


# ---------------------------------------------------------------------------
# Store


def _settled(card: Mapping[str, Any]) -> bool:
    return card.get("answered_at") is not None or card.get("closed_by") is not None


def is_open(card: Mapping[str, Any]) -> bool:
    """Whether *card* still waits for an answer."""
    return not _settled(card)


def _settled_at(card: Mapping[str, Any]) -> float:
    return float(card.get("answered_at") or card.get("closed_at") or 0.0)


def _replaced(card: Mapping[str, Any]) -> bool:
    """A card a newer one replaced and nobody answered: its question lives on in the newer."""
    return card.get("closed_reason") == "replaced" and card.get("answered_at") is None


def _final(cards: Mapping[str, Any], card: Mapping[str, Any]) -> Mapping[str, Any]:
    """The card that now carries *card*'s question, following ``replaced_by``."""
    seen: set[str] = set()
    while _replaced(card) and card.get("id") not in seen:
        seen.add(card["id"])
        newer = cards.get(card.get("replaced_by"))
        if not isinstance(newer, dict):
            break
        card = newer
    return card


def purge(cards: dict[str, Any], now: float) -> None:
    """Drop settled cards older than :data:`SETTLED_KEEP_S` and anything that is not a record.
    A replaced card stays as long as the card that replaced it, so its steps can follow."""
    for cid in [cid for cid, card in cards.items() if not isinstance(card, dict)]:
        cards.pop(cid, None)
    for cid in [
        cid
        for cid, card in cards.items()
        if _settled(final := _final(cards, card)) and now - _settled_at(final) > SETTLED_KEEP_S
    ]:
        cards.pop(cid, None)


def file_card(
    state: CardsState,
    session_id: str,
    *,
    kind: Any,
    text: Any,
    choices: Any = None,
    pictures: Any = None,
    message_id: Any = None,
    choice_details: Any = None,
    more: Any = None,
    page: Any = None,
    tag: Any = None,
    recommended: Any = None,
    choice_pictures: Any = None,
    multi_select: Any = None,
    supersedes: Any = None,
    merge_pr: Any = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Store one open card for *session_id* and answer its record.

    *merge_pr* (``{"repo", "number", "sha"}``, a ``look`` card only, 2026-12-11) binds the
    card's Merge button to that pull request at that head; the route checks the head first.

    Raises :class:`CardInvalid` for a bad shape and :class:`CardsFull` at 20 open cards per
    session. Only settled records are capped (the oldest of more than :data:`MAX_CARDS` go
    first); an open card never counts toward that and is never evicted.

    The open cards of this chat named in *supersedes* are closed as replaced in the same
    locked write, and count as freed for the cap. The answer then carries ``superseded`` and
    ``not_superseded``. A tag an open card of this chat holds is refused unless that card is
    in *supersedes*; the settled and replaced cards that held it are marked ``tag_moved``.
    """
    named = list(dict.fromkeys(supersedes or []))
    if len(named) > MAX_SUPERSEDES:
        raise CardInvalid(f"supersedes takes at most {MAX_SUPERSEDES} card ids")
    stamp = time.time() if now is None else now
    fields = _clean_card(
        kind=kind,
        text=text,
        choices=choices,
        pictures=pictures,
        message_id=message_id,
        choice_details=choice_details,
        more=more,
        page=page,
        tag=tag,
        recommended=recommended,
        choice_pictures=choice_pictures,
        multi_select=multi_select,
    )
    bound = clean_merge_pr(merge_pr, fields["kind"])
    with state.locked() as data:
        cards = data["cards"]
        purge(cards, stamp)
        replacing: list[dict[str, Any]] = []
        not_replaced: list[dict[str, str]] = []
        for old_id in named:
            old = cards.get(old_id)
            why = (
                "missing"
                if old is None
                else "other_session"
                if old["session_id"] != session_id
                else "settled"
                if _settled(old)
                else None
            )
            if why:
                not_replaced.append({"card_id": str(old_id), "why": why})
            else:
                replacing.append(old)
        if fields["tag"]:
            for held in cards.values():
                if held["session_id"] != session_id or held.get("tag") != fields["tag"]:
                    continue
                if _settled(held) or held["id"] in named:
                    continue
                raise CardInvalid(
                    f"the tag {fields['tag']} belongs to card {held['id']} of this chat; use "
                    "a new tag, or pass that card in supersedes"
                )
        open_here = sum(
            1 for c in cards.values() if c["session_id"] == session_id and not _settled(c)
        )
        if open_here - len(replacing) >= MAX_OPEN_PER_SESSION:
            raise CardsFull(
                f"this chat already has {MAX_OPEN_PER_SESSION} open cards; close the ones the "
                "user answered in chat (close_card) or ask with ask_user"
            )
        # A replaced card whose question is still open is not a spare record.
        settled = sorted(
            (c for c in cards.values() if _settled(_final(cards, c))), key=_settled_at
        )
        for old in settled[: max(0, len(settled) - MAX_CARDS)]:
            cards.pop(old["id"], None)
        card = {
            "id": uuid.uuid4().hex,
            "session_id": session_id,
            **fields,
            "merge_pr": bound,
            "asked_at": stamp,
            "answered_at": None,
            "answer": None,
            "closed_by": None,
            "closed_at": None,
        }
        if card.get("tag"):
            # The tag now names this card; an older holder keeps only its id.
            for held in cards.values():
                if held["session_id"] == session_id and held.get("tag") == card["tag"]:
                    held["tag_moved"] = True
        cards[card["id"]] = card
        for old in replacing:
            old["closed_by"] = "agent"
            old["closed_at"] = old["replaced_at"] = stamp
            old["closed_reason"] = "replaced"
            old["replaced_by"] = card["id"]
        filed = dict(card)
        if named:
            filed["superseded"] = [old["id"] for old in replacing]
            filed["not_superseded"] = not_replaced
        return filed


def kept_cards(state: CardsState, now: float) -> dict[str, Any]:
    """The cards of a snapshot without the expired ones (a read saves no purge; the next
    write does). The records are shared: copy what is handed out."""
    listed = dict(state.snapshot()[0]["cards"])
    purge(listed, now)
    return listed


def can_answer(card: Mapping[str, Any]) -> bool:
    """Open, or replaced and not answered: the owner's words are never refused for that."""
    return not _settled(card) or _replaced(card)


def _restorable(cards: Mapping[str, Any], card: Mapping[str, Any], now: float) -> bool:
    """Replaced less than :data:`REPLACED_UNDO_S` ago, and the question is still open."""
    return (
        _replaced(card)
        and now < card["replaced_at"] + REPLACED_UNDO_S
        and not _settled(_final(cards, card))
    )


def restore(state: CardsState, card_id: str, now: float | None = None) -> str:
    """Reopen a replaced card within :data:`REPLACED_UNDO_S`: ``ok``, ``restored`` (it already
    was) or ``refused``."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        purge(data["cards"], stamp)
        card = data["cards"].get(card_id)
        if card is None:
            return "refused"
        if card.get("restored_at") and not _settled(card):
            return "restored"
        if not _restorable(data["cards"], card, stamp):
            return "refused"
        card["closed_by"] = card["closed_at"] = None
        for key in ("closed_reason", "replaced_by", "replaced_at"):
            card.pop(key, None)
        card["restored_at"] = stamp
        return "ok"


def recently_replaced(state: CardsState, now: float | None = None) -> list[dict[str, Any]]:
    """The replaced cards the owner can still restore, newest first."""
    stamp = time.time() if now is None else now
    cards = kept_cards(state, stamp)
    found = [preset_runs.copied(c) for c in cards.values() if _restorable(cards, c, stamp)]
    return sorted(found, key=lambda c: c["replaced_at"], reverse=True)


def covered_ids(state: CardsState, session_id: str, now: float | None = None) -> set[str]:
    """The card ids of *session_id* whose question is still open: its open cards and the cards
    they replaced."""
    stamp = time.time() if now is None else now
    cards = kept_cards(state, stamp)
    return {
        cid
        for cid, c in cards.items()
        if c["session_id"] == session_id and not _settled(_final(cards, c))
    }


def leading_to(state: CardsState, card_id: str) -> list[str]:
    """*card_id* and the replaced cards whose question it carries."""
    cards = state.snapshot()[0]["cards"]
    return [card_id] + [
        cid for cid, c in cards.items() if cid != card_id and _final(cards, c).get("id") == card_id
    ]


def get_card(state: CardsState, card_id: str, now: float | None = None) -> dict[str, Any] | None:
    stamp = time.time() if now is None else now
    card = kept_cards(state, stamp).get(card_id)
    return preset_runs.copied(card) if card else None


def session_cards(
    state: CardsState,
    session_id: str,
    now: float,
    *,
    wait_s: float | None = None,  # noqa: ARG001 (a read never waits)
) -> list[dict[str, Any]]:
    """Every kept card of *session_id*, settled ones too. Raises ``OSError`` when the stored
    file cannot be read. Never waits: *wait_s* is accepted, not used."""
    data, failed = state.snapshot()
    if failed:
        raise OSError(f"the question cards at {state.path} cannot be read")
    cards = dict(data["cards"])
    purge(cards, now)
    return [preset_runs.copied(c) for c in cards.values() if c["session_id"] == session_id]


def open_cards(
    state: CardsState, now: float | None = None, *, strict: bool = False
) -> list[dict[str, Any]]:
    """Every open card, newest ask first. A stored file that cannot be read answers from
    memory, which may hold none of them; with *strict* it raises ``OSError`` instead."""
    stamp = time.time() if now is None else now
    data, failed = state.snapshot()
    if strict and failed:
        raise OSError(f"the question cards at {state.path} cannot be read")
    cards = dict(data["cards"])
    purge(cards, stamp)
    found = [preset_runs.copied(c) for c in cards.values() if not _settled(c)]
    return sorted(found, key=lambda c: c["asked_at"], reverse=True)


def answerable_cards(state: CardsState, now: float | None = None) -> list[dict[str, Any]]:
    """The cards the owner may still answer: the open ones, and replaced ones with no answer."""
    stamp = time.time() if now is None else now
    return [preset_runs.copied(c) for c in kept_cards(state, stamp).values() if can_answer(c)]


def settle(
    state: CardsState,
    card_id: str,
    *,
    answer: str | None = None,
    closed_by: str | None = None,
    session_id: str | None = None,
    reason: str | None = None,
    delivery: str | None = None,
    now: float | None = None,
) -> str:
    """Mark a card answered (with *answer*) or closed (*closed_by*): ``ok``, ``missing``,
    ``settled`` (already answered or closed) or ``other_session`` (*session_id* is given and is
    not the card's). Nothing changes unless it answers ``ok``."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        purge(data["cards"], stamp)
        card = data["cards"].get(card_id)
        if card is None:
            return "missing"
        if session_id is not None and card["session_id"] != session_id:
            return "other_session"
        if _settled(card) and not (answer is not None and _replaced(card)):
            return "settled"
        if answer is not None:
            # A replaced card's answer also answers the open card now carrying its question.
            carrier = _final(data["cards"], card)
            for held in [card] if _settled(carrier) else [card, data["cards"][carrier["id"]]]:
                held["answer"] = answer
                held["answered_at"] = stamp
                if delivery:
                    held["delivery"] = delivery
        else:
            card["closed_by"] = closed_by if closed_by in CLOSED_BY else "user"
            card["closed_at"] = stamp
            if reason:
                card["dismiss_reason"] = reason
        return "ok"


def settle_look_cards_for(
    state: CardsState,
    repo: str,
    number: int,
    answer: str,
    now: float | None = None,
) -> list[str]:
    """Answer every open look card bound to pull request *repo*#*number* (any head SHA; the
    repo compared lowercased, as :func:`clean_merge_pr` stores it) with *answer*, the way
    :func:`settle` does, and return the settled card ids. Settled cards are left alone."""
    stamp = time.time() if now is None else now
    wanted = repo.strip().lower()
    with state.locked() as data:
        purge(data["cards"], stamp)
        found: list[str] = []
        # Pick and answer in one lock hold, each card itself and never a carrier: a card
        # replaced meanwhile is already settled and is skipped, so a newer card bound to
        # another pull request is never answered by this one.
        for card_id, card in data["cards"].items():
            if (
                card.get("kind") == "look"
                and not _settled(card)
                and isinstance(card.get("merge_pr"), Mapping)
                and card["merge_pr"].get("repo") == wanted
                and card["merge_pr"].get("number") == number
            ):
                card["answer"] = answer
                card["answered_at"] = stamp
                found.append(card_id)
    return found


def rebind_look_cards_for(
    state: CardsState,
    repo: str,
    number: int,
    sha: str,
    now: float | None = None,
) -> list[str]:
    """Bind every open look card of *repo*#*number* to its new head *sha*, the way
    :func:`settle_look_cards_for` finds them, and return the changed card ids. The head the
    card was filed at stays as ``merge_pr.filed_sha`` (the first one only), so the card can say
    commits arrived since its pictures and a press acts on the live head, not a refused one
    (2026-12-17). Settled cards and a malformed *sha* are left alone."""
    stamp = time.time() if now is None else now
    wanted, head = repo.strip().lower(), str(sha or "").strip().lower()
    if not _SHA.fullmatch(head):
        return []
    with state.locked() as data:
        purge(data["cards"], stamp)
        found: list[str] = []
        for card_id, card in data["cards"].items():
            bound = card.get("merge_pr")
            if (
                card.get("kind") == "look"
                and not _settled(card)
                and isinstance(bound, dict)
                and bound.get("repo") == wanted
                and bound.get("number") == number
                and bound.get("sha") != head
            ):
                bound.setdefault("filed_sha", bound.get("sha"))
                bound["sha"] = head
                found.append(card_id)
    return found


def stamp_explain(state: CardsState, card_id: str, now: float | None = None) -> None:
    """Note on an open card that the owner asked for more words (the first ask's time stays)."""
    stamp = time.time() if now is None else now
    with state.locked() as data:
        card = data["cards"].get(card_id)
        if card is not None and not _settled(card):
            card["explain_asked_at"] = card.get("explain_asked_at") or stamp


def settled_cards(
    state: CardsState, now: float | None = None, session_id: str | None = None
) -> dict[str, float]:
    """``{card id: when it was answered or closed}`` for the cards still kept, only those of
    *session_id* when given: a progress step ticks on a card of its own chat only."""
    stamp = time.time() if now is None else now
    cards = kept_cards(state, stamp)
    # A replaced card settles when the card carrying its question does.
    return {
        cid: _settled_at(final)
        for cid, c in cards.items()
        if _settled(final := _final(cards, c))
        and not _replaced(final)
        and (session_id is None or c["session_id"] == session_id)
    }


def quoted(text: Any) -> str:
    """*text* in double quotes, with a backslash or a quote inside escaped, so it cannot close
    its quote early and pass words of its own off as the user's."""
    # Line breaks collapse: a second line would be a line the owner never wrote, and could end in
    # a [card id] marker (round 1 review, 2026-12-11).
    one_line = " ".join(str(text).split())
    escaped = one_line.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


#: How :func:`answer_text` starts.
ANSWER_LEAD = "Answer to your question "

#: How the lines that are not an answer start: they carry a marker but must not tick the item.
EXPLAIN_LEAD = "Explain more about your question "
CLEARED_LEAD = "The user cleared "
NOTE_LEAD = "Still needed? "  # waiting_nudge's note
KEPT_LEAD = "The user restored your question "  # Restore on a replaced card


def explain_text(card: Mapping[str, Any]) -> str:
    return (
        f"{EXPLAIN_LEAD}{quoted(card['text'])}: the user asked from the card. File it again "
        f"with ask_later with more words, then close this one with close_card. [card {card['id']}]"
    )


def dismiss_text(card: Mapping[str, Any], reason: str) -> str:
    return (
        f"{CLEARED_LEAD}your question {quoted(card['text'])}: {DISMISS_REASONS[reason]}. "
        f"[card {card['id']}]"
    )


def step_dismiss_text(name: str, step_id: str, reason: str) -> str:
    return (
        f"{CLEARED_LEAD}the step {quoted(name)}: {DISMISS_REASONS[reason]}. "
        f"Mark it done or dropped in set_progress. [step {step_id}]"
    )


def restored_text(card: Mapping[str, Any]) -> str:
    return (
        f"{KEPT_LEAD}{quoted(card['text'])}: it still stands, wait for the answer. "
        f"[card {card['id']}]"
    )


def answer_text(card: Mapping[str, Any], answer: str) -> str:
    """The user message that carries *answer* back into the asking chat, the question quoted
    by :func:`quoted`."""
    return f"{ANSWER_LEAD}{quoted(card['text'])}: {answer}"
