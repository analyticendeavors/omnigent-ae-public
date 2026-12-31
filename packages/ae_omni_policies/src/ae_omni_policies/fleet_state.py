"""One snapshot behind every master chat answer, and the gate that keeps it quiet (2026-12-03).

``GET /v1/ae/fleet-state`` answers from the caller's OWN sessions only (the same
``_own_session_ids(_acl_user(user))`` scoping ``_start_session`` uses), in about 900 tokens
for 17 open sessions: open sessions (family folded), whose move it is, pull requests with
CI, the deploy line, slots, the questions waiting, counts and the open items the master
chat promised to keep. No PR titles or bodies and no transcript text. Session titles are
cut and made link safe; the MCP tool adds each row's ``url`` (it knows the server address).
Slots are the caller's own working sessions against the box limit, so another account's work
never moves this account's version token.

This module is pure except for :class:`SeenStore`:

* :func:`build` makes the digest from already-read parts (the route reads them in process).
* :func:`version` is the per-user version token: a hash of the digest without its volatile
  fields (``as_of``, ages), so it moves only when something actionable moved.
* :func:`diff` is what changed since a caller last looked.
* :func:`wake` decides the hourly check-in gate (``GET /v1/ae/fleet-state/gate``): no change
  means no post and no model turn. The patch on ``checkin_relay`` fails open, the route gates
  only the master chat, and it wakes anyway after :data:`BACKSTOP_S` of quiet.
* :class:`SeenStore` keeps, per (user, caller session), the digest that caller was last
  shown, in memory and in ``/data/ae-fleet-state.json`` (``AE_FLEET_STATE_FILE`` overrides).
  Only the fleet-state routes write it. The gate never marks anything seen: only
  ``fleet_state`` does, so a check-in that wakes the chat keeps waking it until it looks.

The text a check-in posts stays a constant: nothing a session wrote enters as a user message.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ae_omni_policies.question_shape import link_safe_title

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_FLEET_STATE_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-fleet-state.json"
#: Chats per user whose last view is kept, and rows in all.
PER_USER = 3
TOTAL_CAP = 30
#: Longest quiet stretch before the gate wakes the chat anyway: 6 hours.
BACKSTOP_S = 6 * 3600
TITLE_CAP = 40
NEXT_CAP = 100
QUESTION_CAP = 160
ITEM_CAP = 300
#: Fields that move every minute and never decide anything.
VOLATILE = ("as_of", "age", "v")
#: Kinds of waiting that are the user's move.
USER_KINDS = frozenset({"gate", "awaiting", "blocked", "review"})
#: A pull request's ``att`` values that need the master chat to act.
REBRIEF = ("rebrief_conflict", "rebrief_ci", "rebrief_review")
_CI = {"passing": "pass", "failing": "fail", "pending": "pending"}
_DIFF_FIELDS = (
    "slots",
    "deploy",
    "counts",
    "ask",
    "ask_now",
    "stopped",
    "needs_look",
    "items",
    "sources",
    "orphan_prs",
    "lot_due",
)


def _cut(text: object, cap: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= cap else flat[: cap - 1].rstrip() + "…"


def _age(seconds: object) -> str:
    try:
        total = max(0, int(seconds))  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return ""
    if total < 3600:
        return f"{total // 60}m"
    if total < 86400:
        return f"{total // 3600}h"
    return f"{total // 86400}d"


def attention_of(pull: Mapping[str, Any]) -> str | None:
    """What the master chat owes a pull request: a re-brief, a close-out, or nothing."""
    if pull.get("state") == "merged":
        return "close_out"
    if pull.get("state") != "open":
        return None
    if (pull.get("mergeable") or {}).get("state") in ("conflicted", "behind"):
        return "rebrief_conflict"
    if (pull.get("ci") or {}).get("state") == "failing":
        return "rebrief_ci"
    if (pull.get("review") or {}).get("state") == "changes_requested":
        return "rebrief_review"
    return None


def _pr_row(pull: Mapping[str, Any], rebriefed: set[tuple[str, str]]) -> dict[str, Any]:
    ci = _CI.get(str((pull.get("ci") or {}).get("state") or ""), "unknown")
    row: dict[str, Any] = {"url": pull.get("url"), "ci": ci}
    att = attention_of(pull)
    if att:
        row["att"] = att
        if att in REBRIEF and (str(pull.get("url")), att.removeprefix("rebrief_")) in rebriefed:
            row["rebriefed"] = True
    return row


def _overdue(due: object, now: float) -> bool:
    if not isinstance(due, str) or not due:
        return False
    with contextlib.suppress(ValueError):
        stamp = datetime.fromisoformat(due.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        return stamp.timestamp() <= now
    return False


def build(parts: Mapping[str, Any]) -> dict[str, Any]:
    """The digest from *parts* (the route's ``_fleet_parts`` says where each comes from).

    ``rows`` are the caller's top-level sessions as dicts (``id``, ``title``, ``status``,
    ``blocked``, ``failed``, ``elapsed_s``, ``next``, ``helper``, ``family``); ``waiting`` the
    folded waiting rows (``id``, ``kind``, ``next``); ``stopped`` the folded stopped rows;
    ``pulls`` the pull request cards each carrying ``sessions`` (``[{"id"}]``); ``rebriefed``
    the recorded re-briefs as ``"<url>\\0<problem>"``; ``lot_due`` up to 3 due Parking Lot items;
    ``merged_unreleased`` URLs; ``deploy`` the deploy block; ``items`` the open items.
    """
    now = float(parts.get("now") or time.time())
    rows = [r for r in parts.get("rows") or [] if isinstance(r, Mapping)]
    leads = [r for r in rows if not r.get("helper")]
    open_rows = [r for r in leads if r.get("status") not in ("parked", "reference")]
    helpers: dict[str, int] = {}
    for r in rows:
        if r.get("helper") and r.get("status") not in ("parked", "reference"):
            key = str(r.get("family"))
            helpers[key] = helpers.get(key, 0) + 1
    # A question in a helper is its lead's move: rows are looked up by the lead's id (the route
    # adds ``lead``); a user-kind row wins over another kind for the same lead.
    waiting: dict[str, Mapping[str, Any]] = {}
    for w in parts.get("waiting") or []:
        if isinstance(w, Mapping):
            key = str(w.get("lead") or w.get("id"))
            if key not in waiting or w.get("kind") in USER_KINDS:
                waiting[key] = w
    # ``rebriefed`` entries are "<url>\0<problem>" (conflict, ci, review): re-briefs the server
    # recorded when the master chat sent them, never inferred from message text.
    rebriefed = {
        (u, k) for u, _, k in (str(e).partition("\u0000") for e in parts.get("rebriefed") or [])
    }
    by_session: dict[str, list[dict[str, Any]]] = {}
    for pull in parts.get("pulls") or []:
        for ref in pull.get("sessions") or []:
            if isinstance(ref, Mapping) and ref.get("id"):
                by_session.setdefault(str(ref["id"]), []).append(_pr_row(pull, rebriefed))
    sessions_out: list[dict[str, Any]] = []
    for r in sorted(open_rows, key=lambda x: str(x.get("id"))):
        sid = str(r["id"])
        status = r.get("status")
        if r.get("blocked") or r.get("failed"):
            label = "blocked"
        elif status in ("working", "review"):
            label = str(status)
        else:
            label = "unlabelled"
        prs_ = sorted(by_session.get(sid, []), key=lambda p: str(p.get("url")))
        wait = waiting.get(sid)
        atts = [p.get("att") for p in prs_]
        if (wait and wait.get("kind") in USER_KINDS) or label in ("blocked", "review"):
            move = "user"
        elif label == "working" or any(a in REBRIEF or a == "close_out" for a in atts):
            move = "agent"
        else:
            move = "none"
        row: dict[str, Any] = {
            "id": sid,
            "t": _cut(link_safe_title(str(r.get("title") or "")), TITLE_CAP),
            "s": label,
            "age": _age(r.get("elapsed_s")),
            "move": move,
        }
        if r.get("failed"):
            row["failed"] = True
        if "close_out" in atts:
            # Housekeeping for the master chat (apply the finished child), not user input.
            row["closeout"] = True
        if r.get("next"):
            row["next"] = _cut(r["next"], NEXT_CAP)
        if prs_:
            row["pr"] = prs_
        if helpers.get(sid):
            row["helpers"] = helpers[sid]
        sessions_out.append(row)
    ask = []
    for w in parts.get("waiting") or []:
        if isinstance(w, Mapping) and w.get("kind") in ("gate", "awaiting"):
            entry = {
                "id": str(w["id"]),
                "kind": w.get("kind"),
                "q": _cut(w.get("next"), QUESTION_CAP),
            }
            if w.get("lead") and str(w["lead"]) != entry["id"]:
                entry["lead"] = str(w["lead"])  # a helper's question: the lead's row owns it
            ask.append(entry)
    orphans = [
        str(p.get("url"))
        for p in parts.get("pulls") or []
        if p.get("state") == "open" and not p.get("sessions") and p.get("url")
    ]
    lot_due = [
        {"t": _cut(link_safe_title(str(i.get("t") or "")), TITLE_CAP), "url": i.get("url")}
        for i in (parts.get("lot_due") or [])[:3]
        if isinstance(i, Mapping)
    ]
    limit = int(parts.get("limit") or 0)
    used = parts.get("used")
    if used is None:
        used = sum(1 for r in open_rows if r.get("status") == "working" and not r.get("blocked"))
    stopped = [
        {"id": str(s.get("id")), "t": _cut(link_safe_title(str(s.get("title") or "")), TITLE_CAP)}
        for s in parts.get("stopped") or []
        if isinstance(s, Mapping)
    ]
    needs_look = [str(line) for line in parts.get("needs_look") or []]
    deploy = dict(parts.get("deploy") or {})
    deploy["merged_unreleased"] = [str(u) for u in parts.get("merged_unreleased") or []]
    counts = {
        "waiting": sum(1 for s in sessions_out if s["move"] == "user"),
        "stopped": len(stopped),
        "needs_look": len(needs_look),
        "reference": sum(1 for r in leads if r.get("status") == "reference"),
        "parked": sum(1 for r in leads if r.get("status") == "parked"),
        **{k: v for k, v in (parts.get("counts") or {}).items() if v is not None},
    }
    items = []
    for i in parts.get("items") or []:
        item = {"id": i["id"], "text": _cut(i.get("text"), ITEM_CAP), "due": i.get("due")}
        if _overdue(i.get("due"), now):
            item["overdue"] = True
        items.append(item)
    digest: dict[str, Any] = {
        "as_of": datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "slots": {"used": used, "limit": limit, "over": bool(limit) and used > limit},
        "deploy": deploy,
        "sessions": sessions_out,
        "ask": ask,
        "ask_now": ask[0]["id"] if ask else None,
        "stopped": stopped,
        "counts": counts,
        "needs_look": needs_look,
        "items": items,
        "sources": [str(s) for s in parts.get("sources") or []],
    }
    if orphans:
        digest["orphan_prs"] = {"n": len(orphans), "urls": sorted(orphans)[:3]}
    if lot_due:
        digest["lot_due"] = lot_due
    digest["v"] = version(digest)
    return digest


def _strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


def version(digest: Mapping[str, Any]) -> str:
    """The per-user version token: 12 hex of the digest without ``as_of`` and ages."""
    raw = json.dumps(_strip(dict(digest)), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _fingerprint(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:10]


def wake_key(digest: Mapping[str, Any]) -> str:
    """A hash of the actionable fields only: CI colour, ages and plain text are left out.

    A pending question counts by a fingerprint of its words (a new question in the same session
    wakes), the deploy by its hold end, and ``needs_look`` and the failed sources by their lines.
    """
    deploy = digest.get("deploy") or {}
    key = {
        "sessions": [
            [
                r["id"],
                r["s"],
                r["move"],
                bool(r.get("failed")),
                bool(r.get("closeout")),
                sorted([p.get("url"), p.get("att"), p.get("rebriefed")] for p in r.get("pr", [])),
            ]
            for r in digest.get("sessions", [])
        ],
        "ask": [[a["id"], a["kind"], _fingerprint(a.get("q"))] for a in digest.get("ask", [])],
        "stopped": [s["id"] for s in digest.get("stopped", [])],
        "deploy": [
            deploy.get(k) for k in ("state", "held", "hold_until", "pending", "running", "request")
        ],
        "over": (digest.get("slots") or {}).get("over"),
        "items": [[i["id"], i.get("overdue", False)] for i in digest.get("items", [])],
        "needs_look": _fingerprint(digest.get("needs_look", [])),
        "sources": digest.get("sources", []),
    }
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:12]


def diff(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    """What differs between two digests, ignoring ages; ``{}`` when nothing does.

    ``added`` are whole rows, ``removed`` ids, ``changed`` rows as ``{"id", <field>: new}``.
    """
    changes: dict[str, Any] = {}
    before = {r["id"]: _strip(r) for r in old.get("sessions", [])}
    after = {r["id"]: _strip(r) for r in new.get("sessions", [])}
    added = [r for r in new.get("sessions", []) if r["id"] not in before]
    removed = [i for i in before if i not in after]
    changed = []
    for sid, row in after.items():
        if sid in before and before[sid] != row:
            names = set(row) | set(before[sid])
            fields = {k: row.get(k) for k in names if row.get(k) != before[sid].get(k)}
            changed.append({"id": sid, **fields})
    if added:
        changes["added"] = added
    if removed:
        changes["removed"] = removed
    if changed:
        changes["changed"] = changed
    for field in _DIFF_FIELDS:
        if _strip(old.get(field)) != _strip(new.get(field)):
            changes[field] = new.get(field)
    return changes


def needs_rebrief(digest: Mapping[str, Any]) -> bool:
    """A pull request owes a re-brief and the master chat has not sent it."""
    return any(
        p.get("att") in REBRIEF and not p.get("rebriefed")
        for r in digest.get("sessions", [])
        for p in r.get("pr", [])
    )


def wake(
    seen: Mapping[str, Any] | None,
    digest: Mapping[str, Any],
    now: float,
) -> tuple[bool, str]:
    """Whether a check-in should reach the chat, and why (for the log and the quiet count).

    Wakes when: nothing was ever seen; an actionable field moved since the chat last looked
    (a session's state or move, a question, a stopped session, the deploy, the slots, an item
    due, a question's words, the deploy hold, a failed source's words, a new re-brief problem:
    each wakes until the chat looks, then stays quiet); or :data:`BACKSTOP_S` passed since the
    last wake. A pull request that still owes a re-brief wakes nothing once the chat has looked.
    """
    if not seen or not isinstance(seen.get("digest"), Mapping):
        return True, "first look"
    if wake_key(seen["digest"]) != wake_key(digest):
        return True, "something changed"
    if now - float(seen.get("last_wake_at") or seen.get("at") or 0) >= BACKSTOP_S:
        return True, "backstop"
    return False, "no change"


class SeenStore:
    """Per (user, chat): the last digest shown, wake bookkeeping and skip counts."""

    def __init__(self, path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._path = path
        self._rows: dict[str, dict[str, Any]] = {}
        self._loaded = False

    @staticmethod
    def key(user: str, session_id: str) -> str:
        return f"{user}\u0000{session_id}"

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self._path is None:
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # absent or broken reads as empty
        rows = raw.get("rows") if isinstance(raw, dict) else None
        if isinstance(rows, dict):
            self._rows = {str(k): v for k, v in rows.items() if isinstance(v, dict)}

    def _save(self) -> None:
        if self._path is None:
            return
        tmp: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ae-fleet-state-", dir=str(self._path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"version": 1, "rows": self._rows}, handle, separators=(",", ":"))
            os.replace(tmp, self._path)
        except OSError as exc:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            _logger.warning("ae fleet state: could not write %s (%s)", self._path, exc)

    def get(self, user: str, session_id: str) -> dict[str, Any] | None:
        """A copy of the row, or ``None``."""
        with self._lock:
            self._load()
            row = self._rows.get(self.key(user, session_id))
            return json.loads(json.dumps(row)) if row else None

    def update(
        self, user: str, session_id: str, *, protect: str | None = None, **fields: Any
    ) -> None:
        """Merge *fields* into the row, then keep at most :data:`PER_USER` rows per user.

        The *protect* row (the registered master chat's) is never evicted, so another of the
        user's sessions calling ``fleet_state`` cannot cost the master chat its diff baseline.
        """
        with self._lock:
            self._load()
            row = self._rows.setdefault(self.key(user, session_id), {})
            row.update(fields)
            row["touched"] = time.time()
            prefix = f"{user}\u0000"
            kept = self.key(user, protect) if protect else None
            mine = [k for k in self._rows if k.startswith(prefix) and k != kept]
            room = PER_USER - (1 if kept in self._rows else 0)
            for old in sorted(mine, key=lambda k: self._rows[k].get("touched", 0))[
                : max(0, len(mine) - room)
            ]:
                del self._rows[old]
            while len(self._rows) > TOTAL_CAP:
                spare = [k for k in self._rows if k != kept]
                if not spare:
                    break
                del self._rows[min(spare, key=lambda k: self._rows[k].get("touched", 0))]
            self._save()


def _default_path() -> Path | None:
    raw = (os.environ.get(STATE_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / DATA_FILE_NAME if DATA_DIR.is_dir() else None


_store: SeenStore | None = None
_store_lock = threading.Lock()


def store() -> SeenStore:
    """The process-wide store, built on first use."""
    global _store
    with _store_lock:
        if _store is None:
            _store = SeenStore(_default_path())
        return _store


def reset_store(replacement: SeenStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


__all__ = [
    "BACKSTOP_S",
    "SeenStore",
    "attention_of",
    "build",
    "diff",
    "needs_rebrief",
    "reset_store",
    "store",
    "version",
    "wake",
    "wake_key",
]
