"""Which session is each user's master chat, kept on the server (2026-11-27).

The sidebar's Master chat row opens the owner's master chat. The server remembers its
session id here, one per user, and nothing else decides it: a label cannot, because any
client with edit access can write one and a fork copies it. Only ``POST /v1/ae/master-chat``
writes (:func:`set`); ``GET`` and ``POST`` drop an entry whose session is gone, archived,
not top level or no longer the user's (:func:`clear`). Every server decision about the master
chat asks :func:`is_master` by session id: the slot count (``sessions.working_sessions``,
which the slot cap and ``/v1/ae/capacity`` share), the slot cap's own prompt gate, the
your-move list, and ``create_session`` (a create whose ``orchestrator`` is the master chat
starts a chat of its own, since the master chat leads no family).

The same file also keeps two small per-user records the master chat's own tools depend on
(2026-12-03): ``started`` (the sessions this user's master chat started, written only by
``_start_session`` when the caller IS that user's master chat; a label cannot say it, because
any session can set ``ae.*`` labels on itself) and ``items`` (the open promises written by the
``track_item`` tool). The file shape is ``{"version": 1, "users": {"<user>": "<session id>"},
"started": {"<user>": ["<session id>"]}, "items": {"<user>": [{"id", "text", "due", "at"}]}}``;
an older file without the last two keys reads as empty ones. Where it lives:
:data:`STATE_FILE_ENV` when set; else ``/data/ae-master-chat.json`` when ``/data`` is a
directory; else nowhere, and the ids live in memory only (a dev server or a test never writes
to ``/``). It follows :mod:`ae_omni_policies.sidebar_prefs` (one lock, atomic replace, an
unreadable file is moved aside) with three differences: the file is loaded before the first
answer of any kind (a restart must not leave the master chat holding a slot until someone
asks), a failed write keeps the entry in memory and logs one warning (raising would create a
new master chat on every click), and the single-user key is dropped by the first signed-in
``GET`` or ``POST /v1/ae/master-chat`` (:meth:`MasterChatStore.get` called with
``multi_user=True``); :func:`is_master` reads never drop it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_MASTER_CHAT_STATE_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-master-chat.json"
# The one key a single-user runtime (no accounts) uses.
SINGLE_USER_KEY = "_single_user"
#: Most sessions remembered as started by one user's master chat (the oldest fall off).
STARTED_CAP = 300
#: Most open items one user may hold, and the longest one's text.
ITEMS_CAP = 30
ITEM_TEXT_CAP = 300
#: Most re-briefs remembered per user, and how long one counts (a problem the chat re-briefed a
#: day ago and that is still there wakes the chat again).
REBRIEFS_CAP = 60
REBRIEF_TTL_S = 24 * 3600
#: The four modes (2026-12-03; Off added the same day) and the longest Away window the server
#: grants. A user with no stored mode is in Ask first.
MODES = ("off", "ask", "steer", "away")
#: The modes an Away window can return to when it ends (the one held before it).
RETURN_MODES = ("off", "ask", "steer")
AWAY_MAX_S = 24 * 3600
#: How the last Away window ended, kept on the mode that followed it (``away_ended``) until the
#: next click, so a refused merge can say why (2026-12-11).
ENDED_BY_OWNER = "owner_wrote"
ENDED_BY_TIME = "end_time"
#: Most merges one Away window may make.
AWAY_MERGE_CAP = 5
#: Most counted reviews remembered per user.
REVIEWS_CAP = 100
#: Tries to post an Away summary before it counts as done (it never posts twice).
SUMMARY_TRIES = 3
#: How long a checked merge head is kept for merge-result to compare against.
CHECKED_KEEP_S = 24 * 3600


class MasterChatStore:
    """User id to master chat session id, optionally mirrored to a JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._path = path
        self._users: dict[str, str] = {}
        self._started: dict[str, list[str]] = {}
        self._items: dict[str, list[dict[str, object]]] = {}
        self._rebriefs: dict[str, list[dict[str, object]]] = {}
        self._modes: dict[str, dict[str, object]] = {}
        self._reviews: dict[str, list[dict[str, object]]] = {}
        # Heads checked for an Away merge, per user and URL; outside the mode so leaving Away
        # mid-merge keeps the head merge-result compares against.
        self._checked: dict[str, dict[str, dict[str, object]]] = {}
        self._loaded = False
        self._memory_only = False
        self._warned = False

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
        users = raw.get("users") if isinstance(raw, dict) else None
        if not isinstance(users, dict):
            self._quarantine("not a master chat state file")
            return
        self._users = {str(k): v for k, v in users.items() if isinstance(v, str) and v}
        started = raw.get("started")
        if isinstance(started, dict):
            self._started = {
                str(k): [i for i in v if isinstance(i, str) and i][-STARTED_CAP:]
                for k, v in started.items()
                if isinstance(v, list)
            }
        items = raw.get("items")
        if isinstance(items, dict):
            self._items = {
                str(k): [
                    i
                    for i in v
                    if isinstance(i, dict) and isinstance(i.get("id"), str) and i.get("text")
                ][-ITEMS_CAP:]
                for k, v in items.items()
                if isinstance(v, list)
            }

        rebriefs = raw.get("rebriefs")
        if isinstance(rebriefs, dict):
            self._rebriefs = {
                str(k): [
                    r
                    for r in v
                    if isinstance(r, dict) and isinstance(r.get("pr"), str) and r.get("kind")
                ][-REBRIEFS_CAP:]
                for k, v in rebriefs.items()
                if isinstance(v, list)
            }

        modes = raw.get("modes")
        if isinstance(modes, dict):
            self._modes = {str(k): dict(v) for k, v in modes.items() if isinstance(v, dict)}
        reviews = raw.get("reviews")
        if isinstance(reviews, dict):
            self._reviews = {
                str(k): [r for r in v if isinstance(r, dict) and r.get("sha")][-REVIEWS_CAP:]
                for k, v in reviews.items()
                if isinstance(v, list)
            }
        checked = raw.get("checked")
        if isinstance(checked, dict):
            self._checked = {
                str(k): {
                    str(u): dict(c)
                    for u, c in v.items()
                    if isinstance(c, dict) and isinstance(c.get("sha"), str)
                }
                for k, v in checked.items()
                if isinstance(v, dict)
            }

    def _quarantine(self, reason: object) -> None:
        assert self._path is not None
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        aside = self._path.with_name(f"{self._path.name}.corrupt-{stamp}")
        try:
            os.replace(self._path, aside)
        except OSError as exc:
            self._memory_only = True
            _logger.error(
                "ae master chat: %s is unreadable (%s) and could not be moved aside (%s); "
                "ids stay in memory until restart, and every master chat mode reads as Ask "
                "first (a stored Off or Steer is lost). Fix or remove the file, then pick the "
                "mode again in the master chat's side panel.",
                self._path,
                reason,
                exc,
            )
            return
        _logger.error(
            "ae master chat: %s was unreadable (%s); moved it to %s and started empty, so every "
            "master chat mode was reset to Ask first (a stored Off or Steer is lost). Pick the "
            "mode again in the master chat's side panel, or restore it from %s.",
            self._path,
            reason,
            aside,
            aside,
        )

    def _save(self) -> None:
        if self._path is None or self._memory_only:
            return
        tmp: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ae-master-chat-", dir=str(self._path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "version": 1,
                        "users": self._users,
                        "started": self._started,
                        "items": self._items,
                        "rebriefs": self._rebriefs,
                        "modes": self._modes,
                        "reviews": self._reviews,
                        "checked": self._checked,
                    },
                    handle,
                    separators=(",", ":"),
                )
            os.replace(tmp, self._path)
        except OSError as exc:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            if not self._warned:
                self._warned = True
                _logger.warning(
                    "ae master chat: could not write %s (%s); the id is kept in memory only. "
                    "Check that the folder is writable.",
                    self._path,
                    exc,
                )

    def get(self, user: str, *, multi_user: bool = False) -> str | None:
        """The registered session id for *user*, or ``None``.

        :param multi_user: The caller is a real account: the single-user key is dropped first
            (an install that moved to accounts keeps no exempt session from before).
        """
        with self._lock:
            self._load()
            if multi_user and SINGLE_USER_KEY in self._users:
                del self._users[SINGLE_USER_KEY]
                self._save()
            return self._users.get(user)

    def set(self, user: str, session_id: str) -> None:
        """Register *session_id* as *user*'s master chat (only the POST route calls this)."""
        with self._lock:
            self._load()
            self._users[user] = session_id
            self._save()

    def clear(self, user: str) -> None:
        """Forget *user*'s entry."""
        with self._lock:
            self._load()
            if self._users.pop(user, None) is not None:
                self._save()

    def add_started(self, user: str, session_id: str) -> None:
        """Remember that *user*'s own master chat started *session_id*.

        Only ``_start_session`` calls this, and only when its caller is the master chat this
        store holds for *user*: the one place that fact is known to be true.
        """
        with self._lock:
            self._load()
            held = self._started.setdefault(user, [])
            if session_id not in held:
                held.append(session_id)
                del held[:-STARTED_CAP]
                self._save()

    def is_started(self, user: str, session_id: str) -> bool:
        """Whether *user*'s master chat started *session_id*."""
        with self._lock:
            self._load()
            return session_id in self._started.get(user, ())

    def add_item(self, user: str, text: str, due: str | None = None) -> dict[str, object] | None:
        """Add an open item for *user*; ``None`` when the list is full of open items."""
        with self._lock:
            self._load()
            held = self._items.setdefault(user, [])
            if len(held) >= ITEMS_CAP:
                return None
            item: dict[str, object] = {
                "id": f"i{int(datetime.now(UTC).timestamp() * 1000):x}{len(held)}",
                "text": text.strip()[:ITEM_TEXT_CAP],
                "due": due,
                "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            held.append(item)
            self._save()
            return dict(item)

    def done_item(self, user: str, item_id: str) -> bool:
        """Mark *user*'s item done (it leaves the list); whether it was there."""
        with self._lock:
            self._load()
            held = self._items.get(user, [])
            kept = [i for i in held if i.get("id") != item_id]
            if len(kept) == len(held):
                return False
            self._items[user] = kept
            self._save()
            return True

    def open_items(self, user: str) -> list[dict[str, object]]:
        """A copy of *user*'s open items, oldest first."""
        with self._lock:
            self._load()
            return [dict(i) for i in self._items.get(user, [])]

    def add_rebrief(self, user: str, pr: str, kind: str, session_id: str) -> None:
        """Record that *user*'s master chat re-briefed *session_id* about *kind* on *pr*.

        Only the route behind ``post_message``'s ``rebrief`` argument calls this, and only for
        the registered master chat. One record per (pr, kind): a repeat refreshes its time.
        """
        with self._lock:
            self._load()
            held = [
                r
                for r in self._rebriefs.get(user, [])
                if (r.get("pr"), r.get("kind")) != (pr, kind)
            ]
            held.append({"pr": pr, "kind": kind, "session": session_id, "at": time.time()})
            self._rebriefs[user] = held[-REBRIEFS_CAP:]
            self._save()

    def rebriefs(self, user: str, now: float | None = None) -> set[tuple[str, str]]:
        """The (pr, kind) pairs *user*'s master chat re-briefed within :data:`REBRIEF_TTL_S`."""
        now = time.time() if now is None else now
        with self._lock:
            self._load()
            return {
                (str(r["pr"]), str(r["kind"]))
                for r in self._rebriefs.get(user, [])
                if now - float(r.get("at") or 0) < REBRIEF_TTL_S  # type: ignore[arg-type]
            }

    def prune_rebriefs(self, user: str, active: set[tuple[str, str]]) -> None:
        """Forget re-briefs for problems no longer present (so a returning one wakes again)."""
        with self._lock:
            self._load()
            held = self._rebriefs.get(user, [])
            kept = [r for r in held if (r.get("pr"), r.get("kind")) in active]
            if len(kept) != len(held):
                self._rebriefs[user] = kept
                self._save()

    @staticmethod
    def _previous(held: dict[str, object] | None) -> str:
        """The mode an Away window *held* returns to: the one recorded when it began, or Ask
        first for an entry written before the previous mode was recorded."""
        prev = (held or {}).get("previous")
        return prev if isinstance(prev, str) and prev in RETURN_MODES else "ask"

    def _ended(self, held: dict[str, object] | None, now: float, into: str) -> dict[str, object]:
        """The Away window *held* ended at *now*: its summary waits for the ticker to post it.
        Called with the lock held; *held* that is not Away carries the earlier summary over.
        When the new mode *into* is Off, a summary not yet posted is marked skipped here, under
        the lock, so a click to another mode before the next tick cannot post it."""
        if held and held.get("mode") == "away":
            summary: dict[str, object] = {
                "since": float(held.get("since") or 0),  # type: ignore[arg-type]
                "until": held.get("until"),
                "ended_at": now,
                "posted": False,
                "tries": 0,
            }
        else:
            carried = (held or {}).get("summary")
            summary = dict(carried) if isinstance(carried, dict) else {}
        if into == "off" and summary and not summary.get("posted"):
            summary["posted"] = True
            summary["skipped"] = "off"
        return summary

    def set_mode(
        self, user: str, mode: str, away_until: float | None = None, now: float | None = None
    ) -> dict[str, object]:
        """Set *user*'s mode. Only the browser-click route calls this.

        Away needs an end time; the server caps it at :data:`AWAY_MAX_S` from now, and records
        the mode held before it (``previous``, never Away) to return to when it ends. Any other
        mode drops the end time. A new Away window resets the merge count. Leaving Away by a
        click ends the window like its end time does (its summary is due); the click's own
        mode wins over the recorded one.
        """
        now = time.time() if now is None else now
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        with self._lock:
            self._load()
            old = self._modes.get(user)
            summary = self._ended(old, now, mode)
            if mode == "away":
                if away_until is None or not math.isfinite(away_until) or away_until <= now:
                    raise ValueError("Away needs a finite end time in the future")
                until = min(float(away_until), now + AWAY_MAX_S)
                held_mode = (old or {}).get("mode")
                if held_mode == "away":
                    previous = self._previous(old)  # a new window keeps what the old returns to
                elif isinstance(held_mode, str) and held_mode in RETURN_MODES:
                    previous = held_mode
                else:
                    previous = "ask"
                self._modes[user] = {
                    "mode": "away",
                    "until": until,
                    "since": now,
                    "merges": 0,
                    "previous": previous,
                }
            else:
                self._modes[user] = {"mode": mode, "until": None, "since": now, "merges": 0}
            if summary:
                self._modes[user]["summary"] = summary
            self._save()
            return dict(self._modes[user])

    def mode(self, user: str, now: float | None = None) -> dict[str, object]:
        """*user*'s mode now: ``{"mode", "until", "since", "merges"}`` (plus ``previous`` in
        Away). Away past its end time reads as, and is stored as, the mode held before it, with
        the window's summary due."""
        now = time.time() if now is None else now
        with self._lock:
            self._load()
            held = self._modes.get(user)
            if held is None:
                return {"mode": "ask", "until": None, "since": 0.0, "merges": 0}
            if held.get("mode") == "away" and float(held.get("until") or 0) <= now:  # type: ignore[arg-type]
                back = self._previous(held)
                ended_at = float(held["until"])  # type: ignore[arg-type]
                self._modes[user] = {
                    "mode": back,
                    "until": None,
                    "since": now,
                    "merges": 0,
                    "summary": self._ended(held, now, back),
                    "away_ended": {"by": ENDED_BY_TIME, "at": ended_at},
                }
                self._save()
            return dict(self._modes[user])

    def end_away(self, user: str, now: float | None = None) -> dict[str, object] | None:
        """End *user*'s Away window now (the owner wrote in the master chat), back to the mode
        held before it. The window that ended, or ``None`` when the user was not in Away."""
        now = time.time() if now is None else now
        with self._lock:
            self._load()
            held = self._modes.get(user)
            if not held or held.get("mode") != "away":
                return None
            back = self._previous(held)
            self._modes[user] = {
                "mode": back,
                "until": None,
                "since": now,
                "merges": 0,
                "summary": self._ended(held, now, back),
                "away_ended": {"by": ENDED_BY_OWNER, "at": now},
            }
            self._save()
            return dict(held)

    def due_summary(self, user: str) -> dict[str, object] | None:
        """The ended Away window whose summary is not posted yet, or ``None``."""
        with self._lock:
            self._load()
            summary = (self._modes.get(user) or {}).get("summary")
            if isinstance(summary, dict) and summary and not summary.get("posted"):
                return dict(summary)
            return None

    def mark_summary(
        self, user: str, since: float, *, posted: bool, skipped: str | None = None
    ) -> None:
        """Mark the summary of the window that began at *since* posted (before the post, so a
        restart never sends it twice), or count a refused try: after :data:`SUMMARY_TRIES`
        refusals it stays marked and is dropped. *skipped* records why a summary was marked
        done without a post (``"off"``: Away returned to Off)."""
        with self._lock:
            self._load()
            summary = (self._modes.get(user) or {}).get("summary")
            if not isinstance(summary, dict) or summary.get("since") != since:
                return
            if posted:
                summary["posted"] = True
                if skipped:
                    summary["skipped"] = skipped
            else:
                summary["tries"] = int(summary.get("tries") or 0) + 1  # type: ignore[call-overload]
                summary["posted"] = summary["tries"] >= SUMMARY_TRIES
            self._save()

    def take_merge(
        self, user: str, now: float | None = None, *, url: str = "", sha: str = ""
    ) -> bool:
        """Count one Away merge for *user*, remembering the head *sha* checked for *url*;
        ``False`` outside a live Away window or at :data:`AWAY_MERGE_CAP`."""
        now = time.time() if now is None else now
        with self._lock:
            self._load()
            held = self._modes.get(user)
            if not held or held.get("mode") != "away":
                return False
            if float(held.get("until") or 0) <= now:  # type: ignore[arg-type]
                return False
            if int(held.get("merges") or 0) >= AWAY_MERGE_CAP:  # type: ignore[call-overload]
                return False
            held["merges"] = int(held.get("merges") or 0) + 1  # type: ignore[call-overload]
            if url:
                mine = self._prune_checked(user, now)
                mine[url] = {"sha": sha, "at": now, "window": held.get("since")}
            self._save()
            return True

    def _prune_checked(self, user: str, now: float) -> dict[str, dict[str, object]]:
        """*user*'s checked heads, without those older than :data:`CHECKED_KEEP_S`."""
        mine = {
            u: c
            for u, c in self._checked.get(user, {}).items()
            if now - float(c.get("at") or 0) < CHECKED_KEEP_S  # type: ignore[arg-type]
        }
        self._checked[user] = mine
        return mine

    def checked_head(self, user: str, url: str, now: float | None = None) -> str | None:
        """The head SHA the server checked for an Away merge of *url* (kept 24 hours, whatever
        the mode does meanwhile)."""
        now = time.time() if now is None else now
        with self._lock:
            self._load()
            value = self._prune_checked(user, now).get(url, {}).get("sha")
            return value if isinstance(value, str) else None

    def checked_in_window(self, user: str, url: str, now: float | None = None) -> str | None:
        """The head SHA ``master-chat/merge-check`` passed for *url* in *user*'s current Away
        window, or ``None`` (no live Away, no check, or a check from an earlier window). The
        Git mode read (2026-12-11) answers ``ready`` only for this head."""
        now = time.time() if now is None else now
        with self._lock:
            self._load()
            held = self._modes.get(user) or {}
            if held.get("mode") != "away" or float(held.get("until") or 0) <= now:  # type: ignore[arg-type]
                return None
            entry = self._prune_checked(user, now).get(url) or {}
            sha = entry.get("sha")
            if not isinstance(sha, str) or entry.get("window") != held.get("since"):
                return None
            return sha

    def finish_merge(self, user: str, url: str, *, refund: bool) -> None:
        """Forget the checked head of *url*; with *refund* (ae-merge did not merge it) give the
        window's merge slot back."""
        with self._lock:
            self._load()
            entry = self._checked.get(user, {}).pop(url, None)
            if entry is None:
                return
            held = self._modes.get(user) or {}
            same_window = held.get("mode") == "away" and held.get("since") == entry.get("window")
            if refund and same_window:
                held["merges"] = max(0, int(held.get("merges") or 0) - 1)  # type: ignore[call-overload]
            self._save()

    def add_item_once(self, user: str, text: str) -> dict[str, object] | None:
        """:meth:`add_item` unless an open item with the same text is there already."""
        with self._lock:
            self._load()
            for item in self._items.get(user, []):
                if item.get("text") == text.strip()[:ITEM_TEXT_CAP]:
                    return dict(item)
        return self.add_item(user, text)

    def add_review(
        self, user: str, pr: str, sha: str, reviewers: list[dict[str, object]], lead: str
    ) -> int:
        """Remember a review of canonical *pr* at full head *sha* by *reviewers*, sessions the
        server checked (``{"id", "created_at"}`` each). A reviewer session counts for one
        (pull request, head) only: one already recorded for another is dropped. Answers how
        many were kept."""
        with self._lock:
            self._load()
            held = self._reviews.setdefault(user, [])
            used = {
                one["id"]
                for record in held
                if (record.get("pr"), record.get("sha")) != (pr, sha)
                for one in record.get("sessions") or []  # type: ignore[union-attr]
                if isinstance(one, dict) and isinstance(one.get("id"), str)
            }
            kept = [r for r in reviewers if r.get("id") not in used]
            held.append({"pr": pr, "sha": sha, "sessions": kept, "lead": lead, "at": time.time()})
            del held[:-REVIEWS_CAP]
            self._save()
            return len(kept)

    def counted_review(self, user: str, pr: str, sha: str, after: float) -> int:
        """Distinct server-checked reviewer sessions recorded on *pr* at exactly head *sha* that
        were created after *after* (the head commit's time, or the pull request's opening when
        later)."""
        with self._lock:
            self._load()
            ids: set[str] = set()
            for record in self._reviews.get(user, []):
                if record.get("pr") != pr or record.get("sha") != sha:
                    continue
                for one in record.get("sessions") or []:  # type: ignore[union-attr]
                    if (
                        isinstance(one, dict)
                        and isinstance(one.get("id"), str)
                        and float(one.get("created_at") or 0) > after  # type: ignore[arg-type]
                    ):
                        ids.add(one["id"])
            return len(ids)

    def entries(self, *, multi_user: bool = False) -> dict[str, str]:
        """A copy of user key to master chat session id.

        :param multi_user: Accounts are on: the single-user key is dropped first, as in
            :meth:`get`.
        """
        with self._lock:
            self._load()
            if multi_user and SINGLE_USER_KEY in self._users:
                del self._users[SINGLE_USER_KEY]
                self._save()
            return dict(self._users)

    def ids(self) -> frozenset[str]:
        """Every registered session id."""
        with self._lock:
            self._load()
            return frozenset(self._users.values())


def _default_path() -> Path | None:
    raw = (os.environ.get(STATE_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    if DATA_DIR.is_dir():
        return DATA_DIR / DATA_FILE_NAME
    return None


_store: MasterChatStore | None = None
_store_lock = threading.Lock()


def store() -> MasterChatStore:
    """The process-wide store, built on first use."""
    global _store
    with _store_lock:
        if _store is None:
            _store = MasterChatStore(_default_path())
        return _store


def reset_store(replacement: MasterChatStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


def is_master(session_id: str | None) -> bool:
    """Whether *session_id* is a registered master chat: the one question every rule asks."""
    return bool(session_id) and session_id in store().ids()


__all__ = [
    "SINGLE_USER_KEY",
    "STATE_FILE_ENV",
    "MasterChatStore",
    "is_master",
    "reset_store",
    "store",
]
