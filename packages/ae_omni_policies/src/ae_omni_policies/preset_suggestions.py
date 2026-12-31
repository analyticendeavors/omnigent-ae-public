"""Preset suggestions: what the scheduled preset reviewer proposes, and what became of each.

Added 2026-10-24 (preset insights PR 3). The reviewer (``agents/preset-reviewer``) reads how
role presets performed (``preset_review.build_read``) and submits at most five suggestions
through ``submit_preset_suggestions``. This module holds them:

* ``own``: a change to one preset in a user's list, as ``changes`` (``path`` and ``value``)
  the server can apply. ``before`` is the preset when the review ran. Apply checks and writes
  only the fields a suggestion changes: it refuses with ``preset_changed`` when one of them no
  longer holds its value from ``before``, so applying one suggestion never blocks a sibling
  that changes another field (2026-12-21). ``after`` is the preset Apply wrote; Undo puts back
  only the suggestion's own fields, and only while they still hold what Apply wrote.
* ``starter``: a change to the shipped starters in code, or one with no field to change. An
  admin turns it into a GitHub issue; the server never edits code.
* ``no_change``: the reviewer checked the preset and found nothing that clears the bar.

Storage copies ``role_prefs``: one JSON file, written atomically under a lock, a corrupt
file moved aside. The file is :data:`STATE_FILE_ENV` when set, else
``/data/ae-preset-suggestions.json`` when ``/data`` is a directory, else memory only. Shape:
``{"version": 1, "reviews": [...], "suggestions": [...], "forced": {owner: epoch},
"due_reads": {session: epoch}}``. ``due_reads`` names the sessions whose read answered due, the
only ones allowed to submit.
``forced`` is the "Run now" flag: it makes the next ``preset_insights_read`` for that owner
due even inside the 13-day gap, and is consumed by that read.
"""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import re
import tempfile
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ae_omni_policies import newer_models, role_prefs

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_PRESET_SUGGESTIONS_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-preset-suggestions.json"
MAX_REVIEWS = 50
MAX_SUGGESTIONS = 300
MAX_PER_REVIEW = 5
MAX_CHANGES = 6
LIST_LIMIT = 100
FORCED_MAX_AGE_S = 30 * 60.0
RESERVATION_TTL_S = 2 * 60.0
MAX_DUE_READS = 200
DROPPABLE_STATUSES = frozenset({"dismissed", "issue_opened", "undone"})
# How long an applied suggestion keeps Undo, counted from ``applied_at``. After it the change
# is history: the card folds it away and the server refuses Undo (decided 2026-12-21, vote
# preset-history-r1); a later revert is an ordinary edit on the Roles page.
UNDO_WINDOW = timedelta(hours=24)

Kind = Literal["own", "starter", "no_change"]
Status = Literal[
    "open",
    "applying",
    "applied",
    "undoing",
    "dismissed",
    "issue_opening",
    "issue_opened",
    "undone",
]
MAX_VALUE_BYTES = 2000

_ROLE_NAMES = "|".join(role_prefs.ROLES)
_RULE_NAMES = (
    "raise_or_lower|lead_steps_down|auto_raises|helpers|review_merge|reviewer_unavailable"
)
# roles.<role>, roles.reviewer.reviewers.<0-2>, rules.<rule>
PATH_PATTERN = re.compile(
    rf"^(?:roles\.(?:{_ROLE_NAMES})|roles\.reviewer\.reviewers\.[0-2]|rules\.(?:{_RULE_NAMES}))$"
)


class SuggestionError(Exception):
    """A suggestion step refused; carries the HTTP status and a code for the route."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class Change(BaseModel):
    """One field change: a path from the allowlist and the value to put there."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(max_length=60)
    value: Any

    @model_validator(mode="after")
    def _allowed(self) -> Change:
        size = len(json.dumps(self.value, separators=(",", ":")).encode("utf-8"))
        if size > MAX_VALUE_BYTES:
            raise ValueError(
                f"the value for {self.path!r} is {size} bytes; the limit is {MAX_VALUE_BYTES}"
            )
        if not PATH_PATTERN.match(self.path):
            raise ValueError(
                f"path {self.path!r} is not one of roles.<role>, "
                "roles.reviewer.reviewers.<0-2> or rules.<rule>"
            )
        return self


class Item(BaseModel):
    """One suggestion as the reviewer submits it."""

    model_config = ConfigDict(extra="forbid")

    kind: Kind
    owner: str | None = Field(default=None, max_length=200)
    preset_id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    title: str = Field(min_length=1, max_length=120)
    why: str = Field(min_length=1, max_length=800)
    saving: str | None = Field(default=None, max_length=200)
    changes: list[Change] = Field(default_factory=list, max_length=MAX_CHANGES)

    @model_validator(mode="after")
    def _by_kind(self) -> Item:
        if self.kind in ("own", "no_change") and not self.preset_id:
            raise ValueError(f"a {self.kind} suggestion needs a preset_id")
        if self.kind in ("own", "starter") and not (self.saving or "").strip():
            raise ValueError(f"a {self.kind} suggestion needs a saving")
        if self.kind == "own" and not self.changes:
            raise ValueError("an own suggestion needs at least one change")
        if self.kind == "no_change" and self.changes:
            raise ValueError("a no_change item carries no changes")
        return self


class SubmitBody(BaseModel):
    """``POST /sessions/{id}/preset-suggestions``."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=800)
    suggestions: list[Item] = Field(max_length=MAX_PER_REVIEW)


class _StoredReview(BaseModel):
    """A review entry as the file holds it; an entry that does not fit is dropped at load."""

    model_config = ConfigDict(extra="allow")

    id: str
    session: str
    owner: str
    admin: bool = False
    at: str
    summary: str
    count: int


class _StoredChange(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str
    value: Any = None


class _StoredSuggestion(BaseModel):
    """A suggestion record as the file holds it; one that does not fit is dropped at load."""

    model_config = ConfigDict(extra="allow")

    id: str
    review_id: str
    review_session: str
    owner: str
    kind: Kind
    preset_id: str | None = None
    preset_title: str | None = None
    title: str
    why: str
    saving: str | None = None
    changes: list[_StoredChange] = Field(default_factory=list)
    status: Status
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    applied_revision: int | None = None
    issue_url: str | None = None
    created_at: str
    updated_at: str

    @model_validator(mode="after")
    def _own_has_before(self) -> _StoredSuggestion:
        if self.kind == "own" and self.before is None:
            raise ValueError("an own suggestion needs its before copy")
        return self


def _valid_records(
    raw: list[Any], model: type[BaseModel], what: str, path: Path | None
) -> list[dict[str, Any]]:
    """The entries of *raw* that fit *model*; each one dropped is logged."""
    kept: list[dict[str, Any]] = []
    for entry in raw:
        try:
            if not isinstance(entry, dict):
                raise ValueError("not an object")
            model.model_validate(entry)
        except (ValueError, ValidationError) as exc:
            _logger.warning(
                "preset suggestions: dropped an invalid %s from %s (%s): %s",
                what,
                path,
                _short(exc),
                str(entry.get("id") if isinstance(entry, dict) else entry)[:60],
            )
            continue
        kept.append(entry)
    return kept


def _set_path(dump: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    node: Any = dump
    for part in parts[:-1]:
        if isinstance(node, list):
            index = int(part)
            if index >= len(node):
                raise ValueError(f"{path}: there is no reviewer {index + 1} to change")
            node = node[index]
        else:
            if part not in node or not isinstance(node[part], dict | list):
                raise ValueError(f"{path}: there is nothing at {part!r} to change")
            node = node[part]
    last = parts[-1]
    if isinstance(node, list):
        index = int(last)
        if index >= len(node):
            raise ValueError(f"{path}: there is no reviewer {index + 1} to change")
        node[index] = value
    else:
        node[last] = value


def apply_changes(
    preset_dump: dict[str, Any], changes: list[Change] | list[dict[str, Any]]
) -> Any:
    """The preset with *changes* applied, validated.

    :param preset_dump: A preset as ``Preset.model_dump(mode="json")`` gives it.
    :param changes: ``Change`` objects or ``{"path", "value"}`` dicts.
    :returns: The new :class:`role_prefs.Preset`.
    :raises ValueError: When a path does not fit the preset or the result is not a valid preset
        (a ``pydantic.ValidationError`` is one).
    """
    dump = copy.deepcopy(preset_dump)
    for change in changes:
        path, value = (
            (change.path, change.value)
            if isinstance(change, Change)
            else (str(change.get("path")), change.get("value"))
        )
        if not PATH_PATTERN.match(path):
            raise ValueError(f"path {path!r} is not allowed")
        _set_path(dump, path, copy.deepcopy(value))
    return role_prefs.Preset.model_validate(dump)


def _dump(preset: Any) -> dict[str, Any]:
    return preset.model_dump(mode="json")


def _iso(now: datetime) -> str:
    return now.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _stamp(record: dict[str, Any], status: str, now: datetime) -> dict[str, Any]:
    """The ``applied_at`` this status write sets, so the Undo window starts once and never renews.

    - From ``open`` or ``undone`` straight to ``applied``: now.
    - From ``applying`` to ``applied``: when ``applying`` was written, the moment the preset
      change began, so an Apply settled by recovery days later keeps its real start.
    - Any write on an ``applied`` or ``undoing`` record that has no stamp (applied before
      ``applied_at`` existed): its ``updated_at``, frozen before this write overwrites it, so a
      failed Undo (``undoing`` then back to ``applied``) does not renew the window.
    """
    prior = record.get("status")
    if status == "applied" and prior in ("open", "undone"):
        return {"applied_at": _iso(now)}
    if status == "applied" and prior == "applying":
        began = _parse_iso(record.get("updated_at"))
        return {"applied_at": _iso(began or now)}
    if prior in ("applied", "undoing") and not record.get("applied_at"):
        began = _parse_iso(record.get("updated_at"))
        return {"applied_at": _iso(began)} if began is not None else {}
    return {}


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _describe_role(value: Any) -> str:
    if isinstance(value, dict):
        mode = value.get("mode")
        if mode == "fixed":
            if not value.get("model"):
                # A persona-only reviewer slot names no model or effort.
                return f"persona {value.get('persona')}" if value.get("persona") else "fixed"
            return f"{value.get('model')} {value.get('effort')}"
        if mode == "agent":
            return f"agent {value.get('agent_name') or value.get('agent')}"
        if mode == "multi":
            return f"{len(value.get('reviewers') or [])} reviewers"
        if mode:
            return str(mode)
    return json.dumps(value, separators=(",", ":"))


def _walk(dump: Any, path: str) -> Any:
    node = dump
    for part in path.split("."):
        try:
            node = node[int(part)] if isinstance(node, list) else node[part]
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    return node


def _change_pairs(record: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    """``(path, old, new)`` per change, read from ``before`` and ``after`` (or computed)."""
    changes = record.get("changes") or []
    before = record.get("before")
    after = record.get("after")
    if after is None and isinstance(before, dict):
        try:
            after = _dump(apply_changes(before, changes))
        except (ValueError, TypeError):
            after = None
    pairs: list[tuple[str, Any, Any]] = []
    for change in changes:
        path = str(change.get("path"))
        new = change.get("value")
        old = _value(before, path) if isinstance(before, dict) else None
        if isinstance(after, dict):
            new = _value(after, path)
        pairs.append((path, old, new))
    return pairs


def _is_role_path(path: str) -> bool:
    match = re.fullmatch(r"roles\.(\w+)", path)
    return bool(
        (match and match.group(1) in role_prefs.ROLES)
        or re.fullmatch(r"roles\.reviewer\.reviewers\.\d", path)
    )


def changes_text(record: dict[str, Any]) -> str:
    """One line per change, from the preset before and after: what Apply does or did.

    A role row reads ``Builder: claude-opus-5-5 high to claude-sonnet-5-5 medium``; anything else
    reads ``path: old to new``. Empty for a record with no changes.
    """
    lines: list[str] = []
    for path, old, new in _change_pairs(record):
        if _is_role_path(path):
            lines.append(f"{field_label(path)}: {_describe_role(old)} to {_describe_role(new)}")
        else:
            lines.append(
                f"{path}: {json.dumps(old, separators=(',', ':'))} to "
                f"{json.dumps(new, separators=(',', ':'))}"
            )
    return "\n".join(lines)


def _fixed_model(value: Any) -> tuple[str, str] | None:
    if isinstance(value, dict) and value.get("mode") == "fixed" and value.get("model"):
        return str(value["model"]), str(value.get("effort") or "")
    return None


def _short_role(old: Any, new: Any) -> str:
    """``Sonnet 5.5 to Sonnet 5.6``, ``effort medium to low``, or both when both moved."""
    a, b = _fixed_model(old), _fixed_model(new)
    if a is None or b is None:
        return f"{_describe_role(old)} to {_describe_role(new)}"
    (m1, e1), (m2, e2) = a, b
    n1, n2 = newer_models.name_of(m1), newer_models.name_of(m2)
    if m1 != m2 and e1 == e2:
        return f"{n1} to {n2}"
    if m1 == m2 and e1 != e2:
        return f"effort {e1} to {e2}"
    return f"{n1} {e1} to {n2} {e2}"


def history_text(record: dict[str, Any]) -> str:
    """The short line the History list shows: ``Reviewer 2: Sonnet 5.5 to Sonnet 5.6``.

    Several changes are joined with ``; ``. Falls back to the title when there are none.
    """
    parts: list[str] = []
    for path, old, new in _change_pairs(record):
        if _is_role_path(path):
            parts.append(f"{field_label(path)}: {_short_role(old, new)}")
        else:
            parts.append(f"{field_label(path)}: {_shown(old)} to {_shown(new)}")
    return "; ".join(parts) or str(record.get("title") or "")


def _parse_iso(text: Any) -> datetime | None:
    """An ISO time as an aware datetime; one written without an offset reads as UTC."""
    if not text:
        return None
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def undo_until(record: dict[str, Any]) -> datetime | None:
    """When Undo ends for an applied record: ``applied_at`` plus :data:`UNDO_WINDOW`.

    Records applied before ``applied_at`` existed count from ``updated_at``, the time of their
    last status change. None for a record that is not applied.
    """
    if record.get("status") not in ("applied", "undoing"):
        return None
    start = _parse_iso(record.get("applied_at")) or _parse_iso(record.get("updated_at"))
    return start + UNDO_WINDOW if start is not None else None


def undo_open(record: dict[str, Any], now: datetime) -> bool:
    """True while an applied record may still be undone.

    An ``undoing`` record always may: it is a half-finished Undo the next call settles.
    """
    if record.get("status") == "undoing":
        return True
    until = undo_until(record)
    return until is not None and now < until


_RULE_DEFAULTS = {
    name: info.default
    for name, info in role_prefs.Rules.model_fields.items()
    if not info.is_required()
}


def _value(dump: Any, path: str) -> Any:
    """The value at *path*, with a rule's default where the dump leaves the rule out.

    ``Rules`` omits ``review_merge`` and ``reviewer_unavailable`` at their defaults, so a
    plain walk reads None there, which is not a value Undo can write back.
    """
    value = _walk(dump, path)
    if value is None and path.startswith("rules."):
        return _RULE_DEFAULTS.get(path.split(".", 1)[1])
    return value


def field_changes(record: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    """``(path, from, to)`` for each change of an ``own`` record.

    ``from`` is the field when the review ran (from ``before``); ``to`` is what Apply writes
    there, read back from the validated result so it compares equal to the stored preset.

    :raises ValueError: When the changes no longer make a valid preset from ``before``.
    """
    before = record.get("before")
    if not isinstance(before, dict):
        raise ValueError("the suggestion has no copy of the preset from the review")
    after = _dump(apply_changes(before, record.get("changes") or []))
    return [
        (str(c.get("path")), _value(before, str(c.get("path"))), _value(after, str(c.get("path"))))
        for c in record.get("changes") or []
    ]


def field_label(path: str) -> str:
    """``Planner`` for ``roles.planner``, ``Reviewer 2`` for ``roles.reviewer.reviewers.1``."""
    if match := re.fullmatch(r"roles\.reviewer\.reviewers\.(\d)", path):
        return f"Reviewer {int(match.group(1)) + 1}"
    if match := re.fullmatch(r"roles\.(\w+)", path):
        return match.group(1).capitalize()
    if match := re.fullmatch(r"rules\.(\w+)", path):
        return f"The {match.group(1).replace('_', ' ')} rule"
    return path


def _shown(value: Any) -> str:
    return _describe_role(value) if isinstance(value, dict) else json.dumps(value)


def _overlaps(a: str, b: str) -> bool:
    """True when one path is the other or sits inside it (``roles.reviewer`` and its reviewers)."""
    return a == b or a.startswith(b + ".") or b.startswith(a + ".")


def bare_title(title: str, preset_title: str | None) -> str:
    """*title* without a leading ``"<preset_title>:"``; the UIs put the preset name in front.

    Returns ``""`` when the title is nothing but the preset name, which submit refuses.
    """
    if preset_title and ":" in title:
        head, rest = title.split(":", 1)
        if head.strip().casefold() == preset_title.strip().casefold():
            return rest.strip()
    return title


def public(
    record: dict[str, Any],
    viewer: str | None,
    stale: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """*record* for a client: no ``before``/``after``, plus ``can_apply``, ``can_undo``,
    ``changes_text`` (server-rendered, one line per change), ``stale``, ``stale_message``,
    ``undo_until`` (when Undo ends, applied records only), ``done_at`` (when it was applied or
    last changed) and ``history_text`` (the short line the History list shows).

    :param stale: Why the record can no longer apply (:meth:`SuggestionStore.stale_messages`),
        or None. A stale record cannot be applied.
    """
    mine = viewer is not None and record.get("owner") == viewer
    out = {k: v for k, v in record.items() if k not in ("before", "after", "prev_status")}
    out["stale"] = stale is not None
    out["stale_message"] = stale
    out["can_apply"] = bool(
        mine
        and stale is None
        and record.get("kind") == "own"
        and record.get("status") in ("open", "undone", "applying")
    )
    when = now or datetime.now(UTC)
    until = undo_until(record)
    out["can_undo"] = bool(
        mine and record.get("status") in ("applied", "undoing") and undo_open(record, when)
    )
    out["undo_until"] = _iso(until) if until is not None else None
    applied = record.get("status") in ("applied", "undoing")
    out["done_at"] = (applied and record.get("applied_at")) or record.get("updated_at")
    out["changes_text"] = changes_text(record) if record.get("kind") == "own" else ""
    out["history_text"] = history_text(record) if record.get("kind") == "own" else ""
    if isinstance(out.get("title"), str):
        out["title"] = bare_title(out["title"], out.get("preset_title")) or out["title"]
    return out


class SuggestionStore:
    """Reviews and suggestions, optionally mirrored to a JSON file (memory only without a path)."""

    def __init__(self, path: Path | None = None) -> None:
        # Lock order: this lock is held across ``roles.put`` in apply and undo, so role_prefs
        # must never call back into this module (it would take the two locks in the other order).
        self._lock = threading.RLock()
        self._path = path
        self._data: dict[str, Any] = self._empty()
        self._loaded = False
        self._memory_only = False

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"version": 1, "reviews": [], "suggestions": [], "forced": {}, "due_reads": {}}

    def _quarantine(self, reason: object) -> None:
        assert self._path is not None
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        aside = self._path.with_name(f"{self._path.name}.corrupt-{stamp}")
        try:
            os.replace(self._path, aside)
        except OSError as exc:
            self._memory_only = True
            _logger.warning(
                "preset suggestions: %s is unreadable (%s) and could not be moved aside (%s); "
                "suggestions stay in memory until restart.",
                self._path,
                reason,
                exc,
            )
            return
        _logger.warning(
            "preset suggestions: %s was unreadable (%s); moved it to %s and started empty.",
            self._path,
            reason,
            aside,
        )

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self._path is None:
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self._quarantine(exc)
            return
        if (
            not isinstance(raw, dict)
            or not isinstance(raw.get("reviews"), list)
            or not isinstance(raw.get("suggestions"), list)
        ):
            self._quarantine("not a preset suggestions file")
            return
        forced = raw.get("forced")
        due_reads = raw.get("due_reads")
        self._data = {
            "version": 1,
            "reviews": _valid_records(raw["reviews"], _StoredReview, "review", self._path),
            "suggestions": _valid_records(
                raw["suggestions"], _StoredSuggestion, "suggestion", self._path
            ),
            "forced": forced if isinstance(forced, dict) else {},
            "due_reads": due_reads if isinstance(due_reads, dict) else {},
        }

    def _save(self) -> bool:
        if self._path is None or self._memory_only:
            return True
        tmp: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                prefix=".ae-preset-suggestions-", dir=str(self._path.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, separators=(",", ":"))
            os.replace(tmp, self._path)
        except OSError as exc:
            _logger.warning("preset suggestions: could not write %s: %s", self._path, exc)
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            return False
        return True

    def _commit(self, snapshot: dict[str, Any]) -> None:
        """Save, or put *snapshot* back and raise when the file cannot be written."""
        if not self._save():
            self._data = snapshot
            raise SuggestionError(
                503,
                "suggestions_not_saved",
                f"could not write {self._path}; check that the folder is writable, then retry.",
            )

    def _trim(self) -> None:
        reviews = self._data["reviews"]
        if len(reviews) > MAX_REVIEWS:
            newest: dict[Any, int] = {}
            for index, review in enumerate(reviews):
                newest[review.get("owner")] = index
            keep_always = set(newest.values())
            excess = len(reviews) - MAX_REVIEWS
            drop: set[int] = set()
            for index in range(len(reviews)):
                if len(drop) >= excess:
                    break
                if index not in keep_always:
                    drop.add(index)
            self._data["reviews"] = [r for i, r in enumerate(reviews) if i not in drop]
        sugs = self._data["suggestions"]
        # Only finished records go, oldest first: an open own or starter suggestion, or one
        # applied, applying, undoing or issue_opening, is still something a person can act on or
        # undo. When nothing is droppable the list stays over the cap rather than lose one.
        while len(sugs) > MAX_SUGGESTIONS:
            index = next((i for i, s in enumerate(sugs) if _droppable(s)), None)
            if index is None:
                break
            del sugs[index]

    def _find(self, sid: str) -> dict[str, Any]:
        for record in self._data["suggestions"]:
            if record.get("id") == sid:
                return record
        raise SuggestionError(404, "not_found", f"no suggestion {sid}")

    # -- reads

    def reviews(self) -> list[dict[str, Any]]:
        """Every review entry, oldest first (copies)."""
        with self._lock:
            self._load()
            return copy.deepcopy(self._data["reviews"])

    def all_suggestions(self) -> list[dict[str, Any]]:
        """Every stored suggestion, any status, oldest first (copies; not capped like a list)."""
        with self._lock:
            self._load()
            return copy.deepcopy(self._data["suggestions"])

    def get(self, sid: str) -> dict[str, Any]:
        """One suggestion record (a copy).

        :raises SuggestionError: 404 when there is none.
        """
        with self._lock:
            self._load()
            return copy.deepcopy(self._find(sid))

    def list_for(self, owner: str | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """``(suggestions, reviews)``, newest first, last :data:`LIST_LIMIT`; all if None."""
        with self._lock:
            self._load()
            sugs = [
                s for s in self._data["suggestions"] if owner is None or s.get("owner") == owner
            ]
            reviews = [
                r for r in self._data["reviews"] if owner is None or r.get("owner") == owner
            ]
            return (
                copy.deepcopy(sugs[::-1][:LIST_LIMIT]),
                copy.deepcopy(reviews[::-1][:LIST_LIMIT]),
            )

    def last_review(self, owner: str) -> dict[str, Any] | None:
        """The newest review entry whose owner is *owner*, or None."""
        with self._lock:
            self._load()
            for review in reversed(self._data["reviews"]):
                if review.get("owner") == owner:
                    return copy.deepcopy(review)
            return None

    def open_count(self, owner: str) -> int:
        """How many of *owner*'s own and starter suggestions are still open."""
        with self._lock:
            self._load()
            return sum(
                1
                for s in self._data["suggestions"]
                if s.get("owner") == owner
                and s.get("status") == "open"
                and s.get("kind") != "no_change"
            )

    # -- the run-now flag

    def force(self, owner: str, now: float) -> None:
        """Mark *owner*'s next reviewer read due, whatever the last review's age."""
        with self._lock:
            self._load()
            snapshot = copy.deepcopy(self._data)
            self._data["forced"][owner] = now
            self._commit(snapshot)

    def take_forced(self, owner: str, now: float) -> bool:
        """True when a fresh (under 30 minutes) flag was set; the flag is consumed either way."""
        with self._lock:
            self._load()
            stamp = self._data["forced"].get(owner)
            if stamp is None:
                return False
            snapshot = copy.deepcopy(self._data)
            del self._data["forced"][owner]
            self._commit(snapshot)
            return isinstance(stamp, int | float) and 0 <= now - stamp < FORCED_MAX_AGE_S

    def peek_forced(self, owner: str, now: float) -> bool:
        """Whether a fresh flag is set, without consuming it."""
        with self._lock:
            self._load()
            stamp = self._data["forced"].get(owner)
            return isinstance(stamp, int | float) and 0 <= now - stamp < FORCED_MAX_AGE_S

    # -- due reads

    def note_due_read(self, session: str, now: float) -> None:
        """Remember that *session* was told its read is due: only such a session may submit."""
        with self._lock:
            self._load()
            snapshot = copy.deepcopy(self._data)
            reads = self._data.setdefault("due_reads", {})
            reads[session] = now
            while len(reads) > MAX_DUE_READS:
                del reads[min(reads, key=lambda k: float(reads[k] or 0))]
            self._commit(snapshot)

    def has_due_read(self, session: str) -> bool:
        """Whether *session* was ever told its read is due."""
        with self._lock:
            self._load()
            return session in self._data.get("due_reads", {})

    # -- submit

    def has_review_for(self, session: str) -> bool:
        """Whether *session* already submitted."""
        with self._lock:
            self._load()
            return any(r.get("session") == session for r in self._data["reviews"])

    def submit(
        self,
        *,
        session: str,
        owner: str,
        admin: bool,
        body: SubmitBody,
        roles_for: Callable[[str], Any],
        now: datetime,
    ) -> dict[str, Any]:
        """Validate and store *body*; returns the review entry.

        :param roles_for: ``user -> RolesState`` (or None) for the user a suggestion names.
        :raises SuggestionError: 409 ``already_submitted``; 422 ``invalid_suggestion`` naming the
            item index.
        """
        with self._lock:
            self._load()
            if any(r.get("session") == session for r in self._data["reviews"]):
                raise SuggestionError(
                    409, "already_submitted", "this session already submitted its suggestions"
                )
            stamp = _iso(now)
            review_id = _new_id("rv")
            records: list[dict[str, Any]] = []
            for index, item in enumerate(body.suggestions):
                target = item.owner or owner
                if target != owner and not admin:
                    raise SuggestionError(
                        422,
                        "invalid_suggestion",
                        f"suggestions[{index}]: owner must be {owner!r} unless the review "
                        "owner is an admin reading all presets",
                    )
                state = roles_for(target)
                preset = None
                if state is not None and item.preset_id:
                    preset = next((p for p in state.presets if p.id == item.preset_id), None)
                starter = next((p for p in role_prefs.STARTERS if p.id == item.preset_id), None)
                if item.kind == "own" and preset is None:
                    raise SuggestionError(
                        422,
                        "invalid_suggestion",
                        f"suggestions[{index}]: {target!r} has no preset {item.preset_id!r}",
                    )
                before = after_check = None
                if item.kind == "own" and starter is not None and _dump(preset) == _dump(starter):
                    raise SuggestionError(
                        422,
                        "invalid_suggestion",
                        f"suggestions[{index}]: preset {item.preset_id!r} is not in the read's "
                        "presets for this owner (it still matches the shipped starter); "
                        "use a starter suggestion",
                    )
                if item.kind == "own":
                    before = _dump(preset)
                    try:
                        after_check = _dump(apply_changes(before, item.changes))
                    except ValueError as exc:
                        raise SuggestionError(
                            422,
                            "invalid_suggestion",
                            f"suggestions[{index}]: the changes do not make a valid preset: "
                            f"{_short(exc)}",
                        ) from exc
                    if after_check == before:
                        raise SuggestionError(
                            422,
                            "invalid_suggestion",
                            f"suggestions[{index}]: the changes leave the preset as it is",
                        )
                shown = preset or starter
                title = bare_title(item.title, shown.title if shown is not None else None)
                if not title:
                    raise SuggestionError(
                        422,
                        "invalid_suggestion",
                        f"suggestions[{index}]: the title is only the preset name; say what "
                        "the suggestion is (the preset name is shown in front of it)",
                    )
                records.append(
                    {
                        "id": _new_id("sg"),
                        "review_id": review_id,
                        "review_session": session,
                        "owner": target,
                        "kind": item.kind,
                        "preset_id": item.preset_id,
                        "preset_title": shown.title if shown is not None else None,
                        "title": title,
                        "why": item.why,
                        "saving": (item.saving or "").strip() or None,
                        "changes": [c.model_dump() for c in item.changes],
                        "status": "open",
                        "before": before,
                        "after": None,
                        "applied_revision": None,
                        "issue_url": None,
                        "created_at": stamp,
                        "updated_at": stamp,
                    }
                )
            review = {
                "id": review_id,
                "session": session,
                "owner": owner,
                "admin": admin,
                "at": stamp,
                "summary": body.summary.strip(),
                "count": len(records),
            }
            snapshot = copy.deepcopy(self._data)
            self._data["reviews"].append(review)
            self._data["suggestions"].extend(records)
            self._trim()
            self._commit(snapshot)
            return copy.deepcopy(review)

    # -- state machine

    def _set_status(
        self, record: dict[str, Any], status: Status, now: datetime, **fields: Any
    ) -> None:
        snapshot = copy.deepcopy(self._data)
        record.update(
            {"status": status, "updated_at": _iso(now), **_stamp(record, status, now), **fields}
        )
        self._commit(snapshot)

    def _review_date(self, record: dict[str, Any]) -> str:
        for review in self._data["reviews"]:
            if review.get("id") == record.get("review_id"):
                return str(review.get("at", ""))[:10]
        return str(record.get("created_at", ""))[:10]

    def _set_many(
        self, records: list[dict[str, Any]], status: Status, now: datetime, **fields: Any
    ) -> None:
        """:meth:`_set_status` for several records in one write."""
        snapshot = copy.deepcopy(self._data)
        for record in records:
            record.update(
                {
                    "status": status,
                    "updated_at": _iso(now),
                    **_stamp(record, status, now),
                    **fields,
                }
            )
        self._commit(snapshot)

    def _moved(self, record: dict[str, Any], live: dict[str, Any] | None) -> str | None:
        """Why *record* can no longer apply to the *live* preset, or None.

        Only the fields the record changes count: each must still hold its value from the
        review. Edits to other fields, a sibling suggestion's Apply included, never count.
        """
        if live is None:
            name = record.get("preset_title") or record.get("preset_id")
            return f"The preset {name!r} no longer exists."
        try:
            fields = field_changes(record)
        except (ValueError, TypeError) as exc:
            return f"The change no longer fits: {_short(exc)}"
        for path, old, _new in fields:
            now = _value(live, path)
            if now != old:
                return (
                    f"{field_label(path)} changed since the review on {self._review_date(record)}"
                    f" (it is {_shown(now)} now). Dismiss it or edit the preset yourself."
                )
        return None

    def stale_messages(self, records: list[dict[str, Any]], roles: Any) -> dict[str, str]:
        """``{id: why}`` for the open or undone ``own`` records in *records* that are stale."""
        out: dict[str, str] = {}
        states: dict[str, Any] = {}
        with self._lock:
            self._load()
            for record in records:
                if record.get("kind") != "own" or record.get("status") not in ("open", "undone"):
                    continue
                owner = str(record.get("owner"))
                if owner not in states:
                    states[owner] = roles.get(owner)
                state = states[owner]
                current = next(
                    (p for p in getattr(state, "presets", []) if p.id == record.get("preset_id")),
                    None,
                )
                why = self._moved(record, _dump(current) if current is not None else None)
                if why is not None:
                    out[str(record.get("id"))] = why
        return out

    def _swap(
        self,
        roles: Any,
        user: str,
        preset_id: str,
        build: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> tuple[int, dict[str, Any]]:
        """Write ``build(live preset)`` in its place; ``(new revision, what was written)``.

        *build* checks the fields it changes against the live preset and raises
        :class:`SuggestionError` when one moved. It runs again on a list conflict.
        """
        for attempt in range(2):
            state = roles.get(user)
            current = next((p for p in state.presets if p.id == preset_id), None)
            if current is None:
                raise SuggestionError(
                    409, "preset_gone", f"The preset {preset_id!r} no longer exists."
                )
            new = build(_dump(current))
            swapped = [
                role_prefs.Preset.model_validate(new) if p.id == preset_id else p
                for p in state.presets
            ]
            put = role_prefs.RolesPut(
                revision=state.revision,
                default_preset=state.default_preset,
                apply_start_on=state.apply_start_on,
                presets=swapped,
                starters_seen=state.starters_seen,
                insights=state.insights,
            )
            try:
                result = roles.put(user, put)
            except role_prefs.RolesInvalid as exc:
                raise SuggestionError(422, "invalid_preset", str(exc)) from exc
            except role_prefs.RolesSaveError as exc:
                raise SuggestionError(503, role_prefs.CODE_NOT_SAVED, str(exc)) from exc
            if not result.conflict:
                return int(result.state.revision), new
            _ = attempt
        raise SuggestionError(
            409, "conflict", "The role presets changed on another device; reload and retry."
        )

    def _apply_build(
        self, records: list[dict[str, Any]]
    ) -> Callable[[dict[str, Any]], dict[str, Any]]:
        """A :meth:`_swap` builder that writes every change of *records* onto the live preset."""

        def build(live: dict[str, Any]) -> dict[str, Any]:
            changes: list[dict[str, Any]] = []
            for record in records:
                if why := self._moved(record, live):
                    raise SuggestionError(409, "preset_changed", why)
                changes.extend(record.get("changes") or [])
            try:
                return _dump(apply_changes(live, changes))
            except (ValueError, TypeError) as exc:
                raise SuggestionError(
                    422, "invalid_change", f"The change no longer fits: {_short(exc)}"
                ) from exc

        return build

    def _undo_build(self, record: dict[str, Any]) -> Callable[[dict[str, Any]], dict[str, Any]]:
        """A :meth:`_swap` builder that puts back only the fields *record* changed."""

        def build(live: dict[str, Any]) -> dict[str, Any]:
            try:
                fields = field_changes(record)
            except (ValueError, TypeError) as exc:
                raise SuggestionError(
                    422, "invalid_change", f"The change no longer fits: {_short(exc)}"
                ) from exc
            for path, _old, new in fields:
                now = _value(live, path)
                if now != new:
                    raise SuggestionError(
                        409,
                        "preset_changed",
                        f"{field_label(path)} changed after this suggestion was applied (it is "
                        f"{_shown(now)} now), so Undo would overwrite that. Edit the preset "
                        "yourself.",
                    )
            try:
                return _dump(
                    apply_changes(live, [{"path": p, "value": old} for p, old, _ in fields])
                )
            except (ValueError, TypeError) as exc:
                raise SuggestionError(
                    422, "invalid_change", f"The old value no longer fits: {_short(exc)}"
                ) from exc

        return build

    def _live(self, roles: Any, user: str, record: dict[str, Any]) -> tuple[Any, int]:
        """``(the live preset as a dump or None, the list revision)``."""
        state = roles.get(user)
        current = next((p for p in state.presets if p.id == record["preset_id"]), None)
        return (_dump(current) if current is not None else None), int(state.revision)

    def _recover(self, roles: Any, user: str, record: dict[str, Any], when: datetime) -> bool:
        """Settle a record left in ``applying`` or ``undoing`` by a failed write.

        The live preset decides: when every field the record changes holds the step's target
        value, the swap landed, so the final status is recorded and True returns; otherwise the
        status goes back to what it was.
        """
        status = record.get("status")
        if status not in ("applying", "undoing"):
            return False
        live, revision = self._live(roles, user, record)
        try:
            fields = field_changes(record)
        except (ValueError, TypeError):
            fields = []
        target = 2 if status == "applying" else 1
        if live is not None and fields and all(_value(live, f[0]) == f[target] for f in fields):
            # Apply records ``after`` only with its final write, so a recovered Apply takes the
            # live preset as ``after``; Undo needs it.
            extra = {"after": live} if status == "applying" else {}
            self._set_status(
                record,
                "applied" if status == "applying" else "undone",
                when,
                applied_revision=revision,
                **extra,
            )
            return True
        self._set_status(record, record.get("prev_status") or "open", when)
        return False

    def _two_step(
        self,
        roles: Any,
        user: str,
        record: dict[str, Any],
        when: datetime,
        *,
        working: Status,
        done: Status,
        build: Callable[[dict[str, Any]], dict[str, Any]],
        keep_after: bool,
    ) -> int:
        """Record *working* first, swap the preset, then record *done*.

        A failed swap puts the status back; a failed final write leaves *working*, which the
        next Apply or Undo settles through :meth:`_recover`.
        """
        prior = record.get("status")
        self._set_status(record, working, when, prev_status=prior)
        try:
            revision, new = self._swap(roles, user, record["preset_id"], build)
        except SuggestionError:
            with contextlib.suppress(SuggestionError):
                self._set_status(record, prior, when)
            raise
        extra = {"after": new} if keep_after else {}
        self._set_status(record, done, when, applied_revision=revision, **extra)
        return revision

    def apply(
        self, user: str, sid: str, *, roles: Any | None = None, now: datetime | None = None
    ) -> tuple[dict[str, Any], int]:
        """Apply an ``own`` suggestion to *user*'s preset; ``(record, new revision)``.

        Only the fields the suggestion changes are checked and written: each must still hold
        its value from the review, and the rest of the live preset is kept as it is. The record
        is written as ``applying`` before the preset changes and as ``applied`` (with ``after``)
        after, so a failure between the two is found and settled on the next try.

        :raises SuggestionError: 404, 403 ``not_owner``, 409 ``not_applicable``,
            409 ``preset_changed``, 409 ``preset_gone``, 409 ``conflict``, 422 ``invalid_change``.
        """
        roles = roles or role_prefs.store()
        when = now or datetime.now(UTC)
        with self._lock:
            self._load()
            record = self._find(sid)
            if record.get("owner") != user:
                raise SuggestionError(403, "not_owner", "only the preset's owner can apply this")
            if record.get("kind") != "own" or record.get("status") not in (
                "open",
                "undone",
                "applying",
            ):
                raise SuggestionError(
                    409, "not_applicable", "this suggestion cannot be applied in its state"
                )
            if self._recover(roles, user, record, when):
                return copy.deepcopy(record), int(record.get("applied_revision") or 0)
            revision = self._two_step(
                roles,
                user,
                record,
                when,
                working="applying",
                done="applied",
                build=self._apply_build([record]),
                keep_after=True,
            )
            return copy.deepcopy(record), revision

    def apply_all(
        self,
        user: str,
        review_id: str,
        *,
        roles: Any | None = None,
        now: datetime | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Apply every open ``own`` suggestion of *user* from review *review_id*.

        Skipped, each with a ``reason`` and a ``message``: ``stale`` (a field it changes moved
        since the review), ``conflict`` (another suggestion here changes the same field; neither
        is applied) and ``failed`` (its preset's write failed). Each preset is written once, all
        or nothing; a failed preset leaves its suggestions open and the other presets still
        apply. Every applied record keeps its own Undo.

        :returns: ``(applied records, skipped entries)``.
        :raises SuggestionError: 404 ``not_found`` when *user* has no suggestion in that review.
        """
        roles = roles or role_prefs.store()
        when = now or datetime.now(UTC)
        with self._lock:
            self._load()
            mine = [
                r
                for r in self._data["suggestions"]
                if r.get("review_id") == review_id and r.get("owner") == user
            ]
            if not mine:
                raise SuggestionError(
                    404, "not_found", f"you have no suggestions from review {review_id}"
                )
            skipped: list[dict[str, Any]] = []

            def skip(record: dict[str, Any], reason: str, message: str) -> None:
                skipped.append({"id": record["id"], "reason": reason, "message": message})

            ready: list[tuple[dict[str, Any], list[str]]] = []
            lives: dict[str, Any] = {}
            for record in mine:
                if record.get("kind") != "own" or record.get("status") != "open":
                    continue
                try:
                    paths = [f[0] for f in field_changes(record)]
                except (ValueError, TypeError) as exc:
                    skip(record, "stale", f"The change no longer fits: {_short(exc)}")
                    continue
                preset_id = str(record.get("preset_id"))
                if preset_id not in lives:
                    lives[preset_id] = self._live(roles, user, record)[0]
                # Stale first, so a stale suggestion never blocks a sibling as a conflict.
                if why := self._moved(record, lives[preset_id]):
                    skip(record, "stale", why)
                    continue
                ready.append((record, paths))
            by_preset: dict[str, list[dict[str, Any]]] = {}
            for record, paths in ready:
                rivals = [
                    other
                    for other, other_paths in ready
                    if other is not record
                    and other.get("preset_id") == record.get("preset_id")
                    and any(_overlaps(a, b) for a in paths for b in other_paths)
                ]
                if rivals:
                    names = ", ".join(field_label(p) for p in paths)
                    skip(
                        record,
                        "conflict",
                        f"{names}: another suggestion in this review changes the same field, "
                        "so neither was applied. Apply one of them by hand.",
                    )
                else:
                    by_preset.setdefault(str(record["preset_id"]), []).append(record)
            applied: list[dict[str, Any]] = []
            # A failed write of the suggestions file puts the store back to its last saved
            # copy, so the records in hand no longer belong to it: stop there and report the
            # rest as failed rather than change presets the store cannot record.
            stopped: str | None = None
            for preset_id, todo in by_preset.items():
                if stopped is not None:
                    for record in todo:
                        skip(record, "failed", stopped)
                    continue
                try:
                    self._set_many(todo, "applying", when, prev_status="open")
                except SuggestionError as exc:
                    stopped = exc.message
                    for record in todo:
                        skip(record, "failed", exc.message)
                    continue
                try:
                    revision, new = self._swap(roles, user, preset_id, self._apply_build(todo))
                except SuggestionError as exc:
                    try:
                        self._set_many(todo, "open", when)
                    except SuggestionError as back:
                        stopped = back.message
                    for record in todo:
                        skip(record, "failed", exc.message)
                    continue
                try:
                    self._set_many(todo, "applied", when, applied_revision=revision, after=new)
                except SuggestionError as exc:
                    stopped = exc.message
                    for record in todo:
                        skip(
                            record,
                            "failed",
                            "The preset changed, but the suggestion could not be marked applied "
                            f"({exc.message}). Press Apply on it to finish.",
                        )
                    continue
                applied.extend(todo)
            return copy.deepcopy(applied), skipped

    def undo(
        self, user: str, sid: str, *, roles: Any | None = None, now: datetime | None = None
    ) -> tuple[dict[str, Any], int]:
        """Put back the fields this suggestion changed; ``(record, revision)``.

        Each field must still hold what Apply wrote; other fields, including ones a sibling
        suggestion changed after this one, are kept. Written as ``undoing`` before the swap and
        ``undone`` after, like :meth:`apply`. Undo is open for :data:`UNDO_WINDOW` after Apply.

        :raises SuggestionError: 404, 403 ``not_owner``, 409 ``not_applicable``,
            409 ``undo_expired``, 409 ``preset_changed``, 409 ``preset_gone``.
        """
        roles = roles or role_prefs.store()
        when = now or datetime.now(UTC)
        with self._lock:
            self._load()
            record = self._find(sid)
            if record.get("owner") != user:
                raise SuggestionError(403, "not_owner", "only the preset's owner can undo this")
            if record.get("status") not in ("applied", "undoing") or not record.get("after"):
                raise SuggestionError(
                    409, "not_applicable", "only an applied suggestion can be undone"
                )
            if self._recover(roles, user, record, when):
                return copy.deepcopy(record), int(record.get("applied_revision") or 0)
            if not undo_open(record, when):
                raise SuggestionError(
                    409,
                    "undo_expired",
                    "Undo ends 24 hours after Apply. Change the preset on the Roles page instead.",
                )
            revision = self._two_step(
                roles,
                user,
                record,
                when,
                working="undoing",
                done="undone",
                build=self._undo_build(record),
                keep_after=False,
            )
            return copy.deepcopy(record), revision

    def dismiss(
        self, user: str, sid: str, admin: bool, *, now: datetime | None = None
    ) -> dict[str, Any]:
        """Close an open or undone suggestion; its owner, or an admin for any."""
        when = now or datetime.now(UTC)
        with self._lock:
            self._load()
            record = self._find(sid)
            if record.get("owner") != user and not admin:
                raise SuggestionError(
                    403, "not_owner", "only the owner or an admin can dismiss this"
                )
            if record.get("status") not in ("open", "undone"):
                raise SuggestionError(
                    409, "not_applicable", "only an open or undone suggestion can be dismissed"
                )
            self._set_status(record, "dismissed", when)
            return copy.deepcopy(record)

    def reserve_issue(self, sid: str, *, now: datetime | None = None) -> dict[str, Any]:
        """Mark an open ``starter`` suggestion ``issue_opening`` before the GitHub call.

        :raises SuggestionError: 409 ``issue_in_progress`` when another request holds it;
            409 ``not_applicable`` when it is not an open starter suggestion.
        """
        when = now or datetime.now(UTC)
        with self._lock:
            self._load()
            record = self._find(sid)
            if record.get("status") == "issue_opening" and not self._reservation_stale(
                record, when
            ):
                raise SuggestionError(
                    409, "issue_in_progress", "an issue is already being opened for this"
                )
            if record.get("kind") != "starter" or record.get("status") not in (
                "open",
                "issue_opening",
            ):
                raise SuggestionError(
                    409, "not_applicable", "only an open starter suggestion becomes an issue"
                )
            self._set_status(record, "issue_opening", when, reserved_at=_iso(when))
            return copy.deepcopy(record)

    @staticmethod
    def _reservation_stale(record: dict[str, Any], now: datetime) -> bool:
        """Whether an ``issue_opening`` hold is older than :data:`RESERVATION_TTL_S` (or has no
        usable stamp), so a request that died mid-call never blocks the suggestion for good."""
        try:
            held = datetime.fromisoformat(str(record.get("reserved_at")).replace("Z", "+00:00"))
        except ValueError:
            return True
        return (now - held).total_seconds() >= RESERVATION_TTL_S

    def release_issue(self, sid: str, *, now: datetime | None = None) -> None:
        """Put an ``issue_opening`` suggestion back to ``open`` after the GitHub call failed."""
        when = now or datetime.now(UTC)
        with self._lock:
            self._load()
            record = self._find(sid)
            if record.get("status") == "issue_opening":
                self._set_status(record, "open", when)

    def mark_issue(self, sid: str, url: str, *, now: datetime | None = None) -> dict[str, Any]:
        """Record the GitHub issue opened for a ``starter`` suggestion (open or reserved)."""
        when = now or datetime.now(UTC)
        with self._lock:
            self._load()
            record = self._find(sid)
            if record.get("kind") != "starter" or record.get("status") not in (
                "open",
                "issue_opening",
            ):
                raise SuggestionError(
                    409, "not_applicable", "only an open starter suggestion becomes an issue"
                )
            self._set_status(record, "issue_opened", when, issue_url=url)
            return copy.deepcopy(record)


def _droppable(record: dict[str, Any]) -> bool:
    """Whether :meth:`SuggestionStore._trim` may drop *record*: finished, nothing left to do."""
    return record.get("kind") == "no_change" or record.get("status") in DROPPABLE_STATUSES


def _short(exc: BaseException) -> str:
    if isinstance(exc, ValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(p) for p in first.get("loc", ()))
        return f"{where}: {first.get('msg', 'invalid')}" if where else str(first.get("msg", exc))
    return " ".join(str(exc).split())[:300]


def _default_path() -> Path | None:
    raw = (os.environ.get(STATE_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    if DATA_DIR.is_dir():
        return DATA_DIR / DATA_FILE_NAME
    return None


_store: SuggestionStore | None = None
_store_lock = threading.Lock()


def store() -> SuggestionStore:
    """The process-wide store, built on first use from :data:`STATE_FILE_ENV` or ``/data``."""
    global _store
    with _store_lock:
        if _store is None:
            _store = SuggestionStore(_default_path())
        return _store


def reset_store(replacement: SuggestionStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


__all__ = [
    "FORCED_MAX_AGE_S",
    "PATH_PATTERN",
    "RESERVATION_TTL_S",
    "STATE_FILE_ENV",
    "Change",
    "Item",
    "SubmitBody",
    "SuggestionError",
    "SuggestionStore",
    "apply_changes",
    "changes_text",
    "public",
    "reset_store",
    "store",
]
