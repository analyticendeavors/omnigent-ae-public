"""Per-chat Git mode: how a chat's pull requests merge (2026-12-11).

Three modes, set by the owner per lead chat:

- ``ask`` (Ask me to merge): every merge waits for the owner.
- ``ready`` (Merge when ready): the lead merges through ``ae-merge`` once its gates pass.
- ``main`` (Through to main): ``ready`` plus the follow-through to production the merge rules
  describe (a check-in before the merge, a live check after).

Why an AE-owned store and not a session label: upstream's generic ``PATCH /v1/sessions/{id}``
accepts any ``ae.*`` label from any token holder, and the ``omnigent login`` token sits in the
agent's home folder, so a label is agent-writable. Only ``PUT /v1/ae/sessions/{id}/git-mode``
writes a mode, and it depends on ``require_browser_caller`` plus the session's owner grant.

Where it lives: one JSON file beside the other AE state (``/data/ae-git-mode.json``,
:data:`STATE_FILE_ENV` overrides it; empty means memory only). :class:`GitModeState` is a
strict transaction: the whole file is validated on every read (:func:`validate`), a file that
cannot be read or does not validate raises :class:`StoreUnreadable`, and a write or lock that
fails raises :class:`StoreUnwritable` and keeps nothing in memory. Callers fail closed: the
gate's read answers ``ask`` and the owner's write answers 503.

Defaults (owner decision, 2026-12-11): the chats that exist when this first deploys keep
Merge when ready (:func:`migrate_defaults` stores a ``ready`` row for each top-level one, once);
after that a chat with no stored mode reads :data:`DEFAULT_MODE`, ``ask``.

Families: a child session never has a mode of its own; it uses its lead's. The server records
a family child its own ``create_session`` starts (:func:`record_child`). The MCP tool sends the
calling session the runner put in its environment as ``caller`` and names it as the lead; when
the two match, and the owner may write that lead, the child is recorded verified under that
lead's own resolved lead and reads its mode, the stricter of every row on its chain (owner's
choice, 2026-12-11: helpers inherit their lead's mode). Any other child is recorded unverified:
it reads ``ask``, its chip and nudges point at the lead it named, and its own mode cannot be
set. A direct ``POST`` can still forge ``caller`` (it carries the same owner token); that is a
deliberate trick, listed as a known gap. The
server's own lead handoff records ``old lead -> new lead`` (:func:`link_handoff`), only for a
new lead that handoff created (a pending record written when it made it), so the old lead's row
no longer counts and the new lead's row is the stricter of the two; undoing it never lowers
either. The agent-writable ``ae.orch``, ``ae.orch_key`` and ``ae.handoff_to`` labels never
link: ``ae.orch`` is read through upstream's ``valid_lead_id`` but can only make a mode
stricter, and a session with no stored parent and no row is a top-level chat on the default,
whatever its labels say.

The tracking record: which chats track a pull request is not protected (upstream's
``POST /v1/sessions/{id}/resources/github/prs`` checks only edit access), and reading every chat
at merge time cannot finish on a box with a thousand chats. So the store is the authority. Each
pull request keeps, keyed by its URL, its ``trackers`` (the sessions last seen tracking it, with
the runner registry's relationship) and its floor ``leads`` (every lead the server saw tracking
it, at the strictest mode that lead resolved to). Both are recorded from what the server sees:
the background scan (:mod:`.git_mode_scan`, :func:`record_scan`; a chat that cannot be read
keeps its records), every other scan of the tracked pull requests, every attach or remove
through that route (:mod:`.git_mode_guard`), filing a look card, and the merge watcher. The
gate's read (:func:`gate_read`) answers from the store alone.

The first tracker does not decide: a new floor starts at its leads' modes only when one of them
has a tracker whose registry relationship is ``created`` and whose claim GitHub confirmed (the
caller passes that evidence as ``confirmed``; :mod:`.git_mode_created`, which compares the
pull request with the chat's server-recorded branch or, for newer chats, its ``ae.branch``
label); otherwise (an unchecked
``created``, an attach, a look card, a branch inference) every lead it holds starts at a seed of
``ask``. Once recorded, nothing an
agent does lowers an entry. Only the owner's write (:func:`set_mode` sets that lead's entry to
the new mode, seeds included), the owner clearing a deleted lead (:func:`clear_lead`, which also
stays cleared) or the pull request merging drops it. A closed one keeps its floor (it can
reopen) until it has been closed for :data:`FLOOR_KEEP_S`; one never confirmed open or closed
is dropped :data:`UNKNOWN_KEEP_S` after it was made. A merged, missing or long-closed pull
request is remembered (``tombstones``), so a scan of an old chat's list does not make its floor
again, and the sweep (:func:`sweep_due`) reads a few dozen floors' pull requests on GitHub per
pass. The store keeps at most :data:`MAX_FLOORS` floors; normal use stays far below it.

Seeds and branch claims (2026-12-14): a lead chat that attached its own pull request before the
scan confirmed it as the creator got the ``ask`` seed, and only the owner's write lowered it. A
floor now marks the leads whose entry came from that seed (its optional ``seeds`` list). A lead
whose ``created`` claim is later confirmed (:mod:`.git_mode_created`, with the full evidence
rule) lifts only its own marked entry, to the strictest mode across every stored tracker of that
lead; another lead's entry is never lowered. A real Ask (that lead resolving to ``ask``), the
owner's write and the owner clearing the lead all remove the mark. Old floors carry no marks and
none are inferred. The evidence for a chat that made its worktree by shell is a branch claim
(``branch_claims``, :func:`put_claim`): the server stamps who claimed ``owner/repo:branch``
first, while GitHub still had no such branch. A second claimant marks it ``contested``, and a
contested claim counts for nobody. A claim binds to the first pull request confirmed from it
(:func:`bind_claim`) and counts for no other; it retires when that pull request closes or
merges, or :data:`CLAIM_KEEP_S` after it was made while no pull request is bound. Older code
rejects both new keys, so a rollback first strips ``seeds`` from every floor and drops
``branch_claims`` (docs/features/pull-requests.md).

Carried looks (2026-12-31): a push voids a look approval, except one proven to add commits on
top of the head the owner saw without touching a screen (:mod:`.look_carry`). Then the approval
moves to the new head (:func:`_void_stale`) and keeps the head the owner saw as ``seen``. A
carried approval ends, also at the same head, with a ``needs-look`` label or a newly filed look
card, and counts for the gate only on a read of GitHub made for that answer (:func:`gate_read`).
"""

from __future__ import annotations

import contextlib
import copy
import fcntl
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, NamedTuple

from ae_omni_policies import preset_runs
from ae_omni_policies.continuation import GIT_MODE_NUDGE_TEXTS

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_GIT_MODE_STATE_FILE"
STATE_FILE_NAME = "ae-git-mode.json"
#: The installed ``ae-merge`` policy (2026-12-11): floors are kept only for its repositories,
#: so a flood of attaches of other pull requests cannot fill :data:`MAX_FLOORS`.
#: :data:`POLICY_FILE_ENV` overrides the path (empty: none).
POLICY_FILE = "/etc/ae-merge/policy.json"
POLICY_FILE_ENV = "AE_GIT_MODE_POLICY_FILE"
#: Without a readable policy, the GitHub owners whose repositories keep floors.
FALLBACK_OWNERS = frozenset({"analyticendeavors"})
POLICY_RECHECK_S = 60.0

Mode = Literal["ask", "ready", "main"]
MODES: tuple[Mode, ...] = ("ask", "ready", "main")
DEFAULT_MODE: Mode = "ask"
#: The mode :func:`migrate_defaults` gives every chat that exists at the first deploy.
EXISTING_CHAT_MODE: Mode = "ready"
MIGRATION = "existing-chats-ready-v1"
#: The words the owner sees, and the chat's notice line uses.
LABELS: dict[str, str] = {
    "ask": "Ask me to merge",
    "ready": "Merge when ready",
    "main": "Through to main",
}
#: Higher is stricter; the gate's read takes the highest.
_STRICTNESS = {"ready": 0, "main": 1, "ask": 2}
# The recorded merge mode only (:func:`_merged_mode`): ``main`` is a claim about every chat
# behind the pull request, so any ``ready`` outranks it here. The gate's order is unchanged.
_RECORD_STRICTNESS = {"main": 0, "ready": 1, "ask": 2}
#: A floor is collected only after its pull request has been closed (unmerged) this long.
FLOOR_KEEP_S = 90 * 86400
#: A floor's ``at`` (last seen) is rewritten at most this often, so a read writes rarely.
SEEN_REFRESH_S = 3600
#: How far up a chain a lead is looked for (``sessions.FAMILY_DEPTH``).
CHAIN_DEPTH = 8
#: A floor whose pull request was never confirmed open or closed (``unknown``) is dropped this
#: long after it was made; the sweep (:func:`sweep_due`) confirms most within hours.
UNKNOWN_KEEP_S = 86400
#: The most floors the store keeps; past it a new pull request gets no floor (and reads Ask).
#: Merged ones leave at once and unconfirmed ones after a day, so normal use stays far below.
MAX_FLOORS = 5000
#: A merged, missing (404) or long-closed pull request is remembered this long, so a scan of an
#: old chat's list does not make its floor again; at most :data:`MAX_TOMBSTONES` are kept.
TOMBSTONE_KEEP_S = 180 * 86400
MAX_TOMBSTONES = 20000
#: A handoff's record that it created the new lead is kept this long (:func:`link_handoff`).
PENDING_KEEP_S = FLOOR_KEEP_S
#: The sweep checks a floor's pull request on GitHub again after this long.
SWEEP_RECHECK_S = 6 * 3600
#: The runner registry's relationships, plus ``card`` (a look card was filed). Only ``created``
#: can let a new floor start at its lead's mode, and only with evidence: the caller passes the
#: sessions whose claim GitHub confirmed (``confirmed``, :mod:`.git_mode_created`, 2026-12-11).
#: A registry ``created`` alone, unchecked, seeds ``ask`` like any other first tracker.
RELATIONSHIPS = ("created", "worked_on", "attached", "inferred", "card")
WIDENS = "created"
#: Also widens when confirmed, by the tracking session's own branch claim only (2026-12-31,
#: rule 1 of :mod:`.git_mode_created`).
BY_CLAIM = ("worked_on", "attached")

#: A branch claim with no pull request bound to it is dropped this long after it was made.
CLAIM_KEEP_S = 3 * 86400
#: The most branch claims the store keeps; past it a new claim is refused (nothing is evicted).
MAX_CLAIMS = 5000
#: The most contested claim rows kept (a contested row is kept :data:`FLOOR_KEEP_S` so the name
#: cannot be claimed cleanly again soon); marking a new one contested drops the longest contested
#: past this.
MAX_CONTESTED = 500

#: The owner's "Merge for me" yes (2026-12-11, :func:`say_yes`) counts for this long after the
#: press, and only at the head it was pressed for; a later push never extends it.
YES_KEEP_S = 24 * 3600
#: The ``card`` of a look approval a "Looks good, merge for me" press wrote (``covers_look``):
#: it goes with that yes (taken back with it), and its void is told by the yes's note alone.
MERGE_FOR_ME_CARD = "merge-for-me"

#: Posted into the chat when the owner changes its mode, one fixed text per mode
#: (kept in :mod:`ae_omni_policies.continuation`, which registers them as server notes).
NUDGE_TEXTS: dict[str, str] = dict(GIT_MODE_NUDGE_TEXTS)

_KEYS = (
    "modes",
    "floors",
    "parents",
    "unverified",
    "successors",
    "pending",
    "approvals",
    "yeses",
    "tombstones",
    "cleared",
    "migrations",
    "branch_claims",
)
_PULL_URL = re.compile(r"https://github\.com/[^/\s]+/[^/\s]+/pull/[1-9][0-9]*")
_SHA = re.compile(r"[0-9a-f]{40}")
_FLOOR_STATES = ("open", "closed", "unknown")
#: A floor's optional key: the leads whose entry is still the ``ask`` seed (2026-12-14).
_SEEDS = "seeds"
#: A floor's optional key: the leads already dealt with for the unclaimed-branch note
#: (:mod:`.git_mode_say`, 2026-12-31). At most :data:`MAX_NOTED`; it goes with the floor.
_NOTED = "noted"
MAX_NOTED = 20
#: The ``migrations`` entry holding when the unclaimed-branch note went live.
NOTE_MARKER = "unclaimed-branch-note-v1"
#: How the file keeps a carried look approval's ``seen`` and ``carried_at``: a ``migrations``
#: entry ``look-carried:<seen>:<head>:<pull request>`` holding ``carried_at``. Older code
#: refuses a whole store whose approval has a key it does not know, and takes any entry here.
_CARRIED = "look-carried:"
_CARRIED_KEY = re.compile(rf"{_CARRIED}([0-9a-f]{{40}}):([0-9a-f]{{40}}):({_PULL_URL.pattern})")
_CLAIM_KEY = re.compile(r"[a-z0-9_.-]+/[a-z0-9_.-]+:[^\s]+")
_TOMBSTONE_STATES = ("merged", "closed", "missing")


def _empty() -> dict[str, Any]:
    return {key: {} for key in _KEYS}


class StoreError(OSError):
    """The Git mode store cannot be trusted; callers fail closed."""


class StoreUnreadable(StoreError):
    """The file cannot be read, or what it holds is not a valid Git mode store."""


class StoreUnwritable(StoreError):
    """A change could not be saved (or the file could not be locked); nothing was kept."""


class FloorCapReached(StoreUnwritable):
    """The store holds :data:`MAX_FLOORS` floors, so no new one was added."""


# ---------------------------------------------------------------------------
# The store


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _valid(mode: object) -> bool:
    return isinstance(mode, str) and mode in MODES


def _object(value: object, where: str, keys: dict[str, Any]) -> dict[str, Any]:
    """*value* as a dict holding exactly *keys* (name -> check), else :class:`StoreUnreadable`."""
    if not isinstance(value, dict) or set(value) != set(keys):
        raise StoreUnreadable(f"{where} must hold exactly {', '.join(sorted(keys))}")
    for name, check in keys.items():
        if not check(value[name]):
            raise StoreUnreadable(f"{where}.{name} is not valid")
    return value


def _table(raw: dict[str, Any], key: str) -> dict[str, Any]:
    table = raw.get(key, {})
    if not isinstance(table, dict):
        raise StoreUnreadable(f"{key} must be an object")
    if not all(isinstance(name, str) and name for name in table):
        raise StoreUnreadable(f"{key} has a key that is not a non-empty string")
    return table


def _unpack_carried(data: dict[str, Any]) -> None:
    """Put each :data:`_CARRIED` entry back on its approval. One whose approval is gone, at
    another head or given after the carry (older code ran meanwhile) is dropped."""
    names = [name for name in data["migrations"] if name.startswith(_CARRIED)]
    if not names:
        return
    data["migrations"] = dict(data["migrations"])
    data["approvals"] = dict(data["approvals"])
    for name in names:
        carried_at = data["migrations"].pop(name)
        parts = _CARRIED_KEY.fullmatch(name)
        if parts is None or not _number(carried_at):
            raise StoreUnreadable(f"migrations[{name}] is not a carried look approval")
        seen, head, url = parts.groups()
        row = data["approvals"].get(url)
        if not isinstance(row, dict) or row.get("head") != head:
            continue
        if not (_number(row.get("at")) and row["at"] > carried_at):
            data["approvals"][url] = {**row, "seen": seen, "carried_at": carried_at}


def _pack_carried(data: dict[str, Any]) -> dict[str, Any]:
    """*data* as the file keeps it: every carried approval with its old five keys, what the carry
    added in a :data:`_CARRIED` entry."""
    approvals, entries = dict(data["approvals"]), dict(data["migrations"])
    for url, row in data["approvals"].items():
        if "seen" in row:
            entries[f"{_CARRIED}{row['seen']}:{row['head']}:{url}"] = row["carried_at"]
            approvals[url] = {k: v for k, v in row.items() if k not in ("seen", "carried_at")}
    return {**data, "approvals": approvals, "migrations": entries}


def validate(raw: object) -> dict[str, Any]:
    """*raw* (a parsed file) as a store, every part checked; :class:`StoreUnreadable` names the
    first part that is wrong. A missing table reads as empty; an unknown one is an error."""
    if not isinstance(raw, dict):
        raise StoreUnreadable("the top level must be an object")
    if unknown := sorted(set(raw) - set(_KEYS)):
        raise StoreUnreadable(f"unknown keys: {', '.join(map(str, unknown))}")
    data = {key: _table(raw, key) for key in _KEYS}
    _unpack_carried(data)
    text = lambda v: isinstance(v, str) and bool(v)  # noqa: E731
    for sid, row in data["modes"].items():
        _object(row, f"modes[{sid}]", {"mode": _valid, "at": _number, "by": text})
    for url, floor in data["floors"].items():
        if not _PULL_URL.fullmatch(url):
            raise StoreUnreadable(f"floors key {url!r} is not a pull request URL")
        for optional in (_SEEDS, _NOTED):
            # Optional (seeds 2026-12-14, noted 2026-12-31): an older floor has neither.
            if not (isinstance(floor, dict) and optional in floor):
                continue
            ids = floor[optional]
            if not (
                isinstance(ids, list) and all(text(s) for s in ids) and len(set(ids)) == len(ids)
            ):
                raise StoreUnreadable(f"floors[{url}].{optional} is not a list of lead ids")
            floor = {k: v for k, v in floor.items() if k != optional}
        _object(
            floor,
            f"floors[{url}]",
            {
                "leads": lambda v: (
                    isinstance(v, dict) and all(text(k) and _valid(m) for k, m in v.items())
                ),
                "trackers": lambda v: (
                    isinstance(v, dict)
                    and all(text(t) and r in RELATIONSHIPS for t, r in v.items())
                ),
                "at": _number,
                "since": _number,
                "state": lambda v: v in _FLOOR_STATES,
                "closed_at": lambda v: v is None or _number(v),
                "checked_at": lambda v: v is None or _number(v),
            },
        )
    for table in ("parents", "unverified"):
        for sid, target in data[table].items():
            if not text(target) or target == sid:
                raise StoreUnreadable(f"{table}[{sid}] is not another session id")
    for table in ("successors", "pending"):
        for sid, link in data[table].items():
            _object(
                link,
                f"{table}[{sid}]",
                {"to": lambda v, sid=sid: text(v) and v != sid, "at": _number},
            )
    for url, row in data["approvals"].items():
        if not _PULL_URL.fullmatch(url):
            raise StoreUnreadable(f"approvals key {url!r} is not a pull request URL")
        approval_keys: dict[str, Any] = {
            "head": lambda v: isinstance(v, str) and bool(_SHA.fullmatch(v)),
            "at": _number,
            "by_user": text,
            "card": text,
            "session": text,
        }
        if isinstance(row, dict) and ("seen" in row or "carried_at" in row):
            # Written by a carry (:func:`_void_stale`, 2026-12-31), always both.
            approval_keys["seen"] = approval_keys["head"]
            approval_keys["carried_at"] = _number
        _object(row, f"approvals[{url}]", approval_keys)
    for url, row in data["yeses"].items():
        if not _PULL_URL.fullmatch(url):
            raise StoreUnreadable(f"yeses key {url!r} is not a pull request URL")
        _object(
            row,
            f"yeses[{url}]",
            {
                "head": lambda v: isinstance(v, str) and bool(_SHA.fullmatch(v)),
                "at": _number,
                "by_user": text,
                "session": text,
                "covers_look": lambda v: isinstance(v, bool),
            },
        )
    for url, row in data["tombstones"].items():
        if not _PULL_URL.fullmatch(url):
            raise StoreUnreadable(f"tombstones key {url!r} is not a pull request URL")
        buried: dict[str, Any] = {"state": lambda v: v in _TOMBSTONE_STATES, "at": _number}
        if isinstance(row, dict) and "mode" in row and row.get("state") == "merged":
            buried["mode"] = _valid  # optional (2026-12-31): the mode at the merge
        _object(row, f"tombstones[{url}]", buried)
    for url, gone in data["cleared"].items():
        if not _PULL_URL.fullmatch(url):
            raise StoreUnreadable(f"cleared key {url!r} is not a pull request URL")
        if not isinstance(gone, dict) or not all(text(k) and _number(t) for k, t in gone.items()):
            raise StoreUnreadable(f"cleared[{url}] is not lead ids with times")
    for name, at in data["migrations"].items():
        if not _number(at):
            raise StoreUnreadable(f"migrations[{name}] is not a time")
    for key, row in data["branch_claims"].items():
        if not _CLAIM_KEY.fullmatch(key):
            raise StoreUnreadable(f"branch_claims key {key!r} is not owner/repo:branch")
        claim_keys: dict[str, Any] = {
            "session": text,
            "at": _number,
            "contested": lambda v: isinstance(v, bool),
            "missing": lambda v: isinstance(v, bool),
            "pr": lambda v: v is None or (isinstance(v, str) and bool(_PULL_URL.fullmatch(v))),
        }
        if isinstance(row, dict) and ("rebound" in row or "bound_at" in row):
            # Written once by a rebind (:func:`bind_claim`); rows without them are as before.
            claim_keys["rebound"] = lambda v: v is True
            claim_keys["bound_at"] = _number
        if isinstance(row, dict) and "contested_at" in row:
            claim_keys["contested_at"] = _number  # when the row was marked contested
        _object(row, f"branch_claims[{key}]", claim_keys)
    return data


class GitModeState:
    """The store: :meth:`locked` is a read-validate-change-save transaction under a thread lock
    and an ``flock``. Memory only when *path* is None."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._memory: dict[str, Any] = _empty()
        self._thread = threading.RLock()
        self._held: tuple[preset_runs.Signature, dict[str, Any]] | None = None

    def _read(self) -> dict[str, Any]:
        if self.path is None:
            return copy.deepcopy(self._memory)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return _empty()
        except (OSError, ValueError) as exc:
            raise StoreUnreadable(f"the Git mode store at {self.path} cannot be read") from exc
        try:
            return validate(raw)
        except StoreUnreadable as exc:
            raise StoreUnreadable(f"the Git mode store at {self.path} is damaged: {exc}") from exc

    def snapshot(self) -> dict[str, Any]:
        """The validated store for reading only, without the lock; parsed again only when the
        file's signature changed. Shared by every caller: never change it, hand out copies.

        :raises StoreUnreadable: The file cannot be read or is not a valid store.
        """
        if self.path is None:
            return self._read()
        signature = preset_runs.file_signature(self.path)
        held = self._held
        if signature is not None and held is not None and held[0] == signature:
            return held[1]
        data = self._read()
        if signature is not None:
            self._held = (signature, data)
        return data

    def _write(self, data: dict[str, Any]) -> None:
        self._held = None
        if self.path is None:
            self._memory = copy.deepcopy(data)
            return
        data = _pack_carried(data)
        if not data.get("branch_claims"):
            # Left out while empty, so a store with no claims still reads in older code.
            data = {k: v for k, v in data.items() if k != "branch_claims"}
        tmp: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
            tmp = None
        except OSError as exc:
            raise StoreUnwritable(f"the Git mode store at {self.path} cannot be saved") from exc
        finally:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)

    @contextlib.contextmanager
    def locked(self) -> Iterator[dict[str, Any]]:
        """Yield the validated store to change in place; saved when the block ends cleanly and
        something changed. An error in the block saves nothing. Blocking.

        :raises StoreUnreadable: The file cannot be read or is not a valid store.
        :raises StoreUnwritable: The file cannot be locked, or the change cannot be saved.
        """
        with self._thread:
            handle = None
            if self.path is not None:
                try:
                    lock_path = self.path.with_name(self.path.name + ".io.lock")
                    lock_path.parent.mkdir(parents=True, exist_ok=True)
                    handle = open(lock_path, "a")  # noqa: SIM115 (closed below)
                    fcntl.flock(handle, fcntl.LOCK_EX)
                except OSError as exc:
                    if handle is not None:
                        handle.close()
                    raise StoreUnwritable(
                        f"the Git mode store at {self.path} cannot be locked"
                    ) from exc
            try:
                data = self._read()
                before = json.dumps(data, sort_keys=True)
                yield data
                if json.dumps(data, sort_keys=True) != before:
                    self._write(data)
            finally:
                if handle is not None:
                    handle.close()


_policy_cache: dict[str, Any] = {}


def _policy_doc() -> dict[str, Any] | None:
    """The installed ``ae-merge`` policy's ``repos`` object (keys lower case), read at most
    every :data:`POLICY_RECHECK_S`; ``None`` when it is missing, unreadable or not the
    expected shape (``{"repos": {"owner/repo": {...}}}``)."""
    raw = os.environ.get(POLICY_FILE_ENV, POLICY_FILE)
    path = (raw or "").strip()
    now = time.monotonic()
    held = _policy_cache.get(path)
    if held is not None and now - held[0] < POLICY_RECHECK_S:
        return held[1]
    repos: dict[str, Any] | None = None
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                listed = json.load(fh).get("repos")
            if isinstance(listed, dict):
                repos = {str(k).lower(): v for k, v in listed.items()}
        except (OSError, ValueError, AttributeError):
            repos = None
    _policy_cache[path] = (now, repos)
    return repos


def policy_repos() -> frozenset[str] | None:
    """The ``owner/repo`` slugs (lower case) the installed ``ae-merge`` policy lists, or
    ``None`` without a readable policy. No fallback: branch claims need the policy itself."""
    return _policy_repos()


def _policy_repos() -> frozenset[str] | None:
    """The ``owner/repo`` slugs (lower case) the installed ``ae-merge`` policy lists, or
    ``None`` without a readable policy (:func:`_policy_doc`)."""
    doc = _policy_doc()
    return frozenset(doc) if doc is not None else None


def look_policy(repo: str) -> tuple[str, ...] | None:
    """The ``ui_paths`` globs the ``ae-merge`` policy gives *repo* for its UI look gate.
    ``None`` when the policy is unreadable, lists no such repository, or its ``ui_paths`` is
    not a list of strings: the look is then unknown, never guessed."""
    doc = _policy_doc()
    entry = doc.get(repo.lower()) if doc is not None else None
    if not isinstance(entry, dict):
        return None
    globs = entry.get("ui_paths", [])
    if not isinstance(globs, list) or not all(isinstance(g, str) for g in globs):
        return None
    return tuple(globs)


def policy_covers(pr: str) -> bool:
    """Whether canonical pull request URL *pr* is in a repository the ``ae-merge`` policy
    lists (without a readable policy: owned by one of :data:`FALLBACK_OWNERS`)."""
    parts = pr.split("/")
    if len(parts) < 7:
        return False
    owner, repo = parts[3].lower(), parts[4].lower()
    repos = _policy_repos()
    if repos is not None:
        return f"{owner}/{repo}" in repos
    return owner in FALLBACK_OWNERS


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """:data:`STATE_FILE_ENV` (empty: memory only), else the ``/data`` file if ``/data`` exists."""
    env = environ if environ is not None else os.environ
    if STATE_FILE_ENV in env:
        raw = (env[STATE_FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: GitModeState | None = None


def shared_state() -> GitModeState:
    """The one state object per path the routes use."""
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = GitModeState(path)
    return _shared


def reset_shared() -> None:
    """Forget the shared state object and the cached ``ae-merge`` policy (tests)."""
    global _shared
    _shared = None
    _policy_cache.clear()


def strictest(modes: Iterable[str]) -> str | None:
    """The strictest of *modes* (``ask`` over ``main`` over ``ready``); ``None`` for none."""
    found = [m for m in modes if _valid(m)]
    return max(found, key=lambda m: _STRICTNESS[m]) if found else None


# ---------------------------------------------------------------------------
# Families and resolution


def label_chain(session_id: str, store: Any) -> list[str]:
    """*session_id*, then each lead its ``ae.orch`` label names (upstream ``valid_lead_id``: the
    lead exists and has the same owner). Agent-writable, so it only ever makes a mode stricter.
    Loop-safe and capped at :data:`CHAIN_DEPTH`. Blocking."""
    from omnigent.server.ae_family_prompts import valid_lead_id

    chain = [session_id]
    current = session_id
    for _ in range(CHAIN_DEPTH):
        conv = store.get_conversation(current)
        if conv is None:
            break
        parent = valid_lead_id(conv, store)
        if parent is None or parent in chain:
            break
        chain.append(parent)
        current = parent
    return chain


def stored_chain(data: Mapping[str, Any], session_id: str) -> list[str]:
    """*session_id*, then its recorded lead and each successor, top lead last. A session with a
    successor (a lead that handed off) is passed through. Loop-safe."""
    chain = [session_id]
    current = session_id
    for _ in range(CHAIN_DEPTH * 2):
        link = data["successors"].get(current)
        nxt = link["to"] if link else data["parents"].get(current)
        if not isinstance(nxt, str) or nxt in chain:
            break
        chain.append(nxt)
        current = nxt
    return chain


def latest_successor(data: Mapping[str, Any], session_id: str) -> str:
    """The lead that now stands for *session_id*, following only the server's own handoff
    links (``successors``). Loop-safe."""
    seen = {session_id}
    current = session_id
    for _ in range(CHAIN_DEPTH * 2):
        link = data["successors"].get(current)
        if not link or link["to"] in seen:
            break
        current = link["to"]
        seen.add(current)
    return current


def _rows_of(data: Mapping[str, Any], chain: Iterable[str]) -> list[str]:
    """The modes stored on *chain*, leaving out any session that handed off."""
    modes = data["modes"]
    return [modes[sid]["mode"] for sid in chain if sid in modes and sid not in data["successors"]]


@dataclass
class Resolved:
    """A session's Git mode as the server reads it."""

    session_id: str
    lead_id: str
    mode: str
    default: bool
    chain: list[str] = field(default_factory=list)

    @property
    def is_child(self) -> bool:
        return self.lead_id != self.session_id


def resolve_in(
    data: Mapping[str, Any], session_id: str, store: Any, labelled_chain: list[str] | None = None
) -> Resolved:
    """*session_id*'s mode, inside a transaction: the strictest row on its stored chain, else
    :data:`DEFAULT_MODE`; then the stricter of that and any row on its ``ae.orch`` chain. A
    chain holding an unverified child (:func:`record_child`) reads ``ask``, with the lead its
    request named as ``lead_id`` (so it is a child: its own mode cannot be set). Blocking
    (reads the label chain, unless *labelled_chain* is that chain read already)."""
    chain = stored_chain(data, session_id)
    own = strictest(_rows_of(data, chain))
    if labelled_chain is None:
        labelled_chain = label_chain(session_id, store)
    labelled = strictest(_rows_of(data, labelled_chain))
    # The label only ever adds strictness; it never supplies a mode the stored chain lacks.
    mode = strictest([own or DEFAULT_MODE, labelled or own or DEFAULT_MODE]) or DEFAULT_MODE
    lead_id = chain[-1]
    unverified = next((sid for sid in chain if sid in data["unverified"]), None)
    if unverified is not None:
        mode = "ask"  # the stricter of the named lead's mode and ask
        # The chip and the nudge point at the lead the request named; its mode never applies.
        named = stored_chain(data, data["unverified"][unverified])[-1]
        if named not in chain:
            lead_id = named
    return Resolved(
        session_id=session_id,
        lead_id=lead_id,
        mode=mode,
        default=own is None,
        chain=chain,
    )


def resolve(session_id: str, store: Any, state: GitModeState | None = None) -> Resolved:
    """*session_id*'s mode (:func:`resolve_in` in its own read). Blocking.

    :raises StoreError: The store cannot be read.
    """
    return resolve_in((state or shared_state()).snapshot(), session_id, store)


def may_run_bridge(
    state: GitModeState, store: Any, session_id: str, scheduled: Callable[[], bool]
) -> bool:
    """Whether chat *session_id* may ask the gate to merge a bridge: a lead (no lead of its
    own, not unverified) that either has a stored row with every row on its stored and
    ``ae.orch`` chains ``main``, or was made by a scheduled run (*scheduled*, asked only
    then) and has no row on either chain. Blocking.

    :raises StoreError: The store cannot be read.
    """
    data = state.snapshot()
    held = resolve_in(data, session_id, store)
    if held.is_child or any(sid in data["unverified"] for sid in held.chain):
        return False
    rows = data["modes"]
    chats = {*held.chain, *label_chain(session_id, store)}
    found = [rows[sid]["mode"] for sid in chats if sid in rows]
    if session_id in rows:
        return all(mode == "main" for mode in found)
    return not found and scheduled()


def notice_line(session_id: str, store: Any, state: GitModeState | None = None) -> str | None:
    """``Git mode: <words>`` for the chat's per-turn notice; ``None`` when it cannot be read.

    For the notice builder in upstream ``omnigent/inner/ae_roles.py`` to call (a fork patch
    wires it in). Never raises.
    """
    try:
        held = resolve(session_id, store, state)
    except Exception:  # noqa: BLE001 (a broken store must never block a turn)
        return None
    return f"Git mode: {LABELS[held.mode]}"


# ---------------------------------------------------------------------------
# Writes


def set_mode(
    state: GitModeState, session_id: str, mode: str, by: str, now: float | None = None
) -> str | None:
    """Store *mode* for *session_id*; answers the mode stored before (``None``: none was).

    The owner's write, so it is also the one way to lower a floor: every pull request floor
    that holds *session_id*, or a lead that handed off to it, takes *mode* for it.

    :raises ValueError: For a mode outside :data:`MODES`.
    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    if not _valid(mode):
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    stamp = time.time() if now is None else now
    with state.locked() as data:
        before = data["modes"].get(session_id)
        data["modes"][session_id] = {"mode": mode, "at": stamp, "by": by}
        covered = {session_id} | _predecessors(data, session_id)
        for floor in data["floors"].values():
            for lead in covered & set(floor["leads"]):
                floor["leads"][lead] = mode
            _unmark(floor, covered)
        return before["mode"] if before else None


def record_child(
    state: GitModeState, child_id: str, *, caller: str | None = None, named: str | None = None
) -> bool:
    """Record the family child the server's ``create_session`` just started. With *caller* (the
    calling session the MCP tool sends, when it is also the lead the request named): the
    child's lead is *caller*'s own resolved lead, and the child reads that chain's mode. With
    *named* only (any other create): the child is recorded as unverified under *named*: it
    reads ``ask``, the stricter of that lead's mode and ``ask``, and points at that lead. Write
    once. Answers whether it was written.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    with state.locked() as data:
        if child_id in data["parents"] or child_id in data["unverified"]:
            return False
        if child_id in data["modes"]:
            return False
        if caller:
            lead = stored_chain(data, caller)[-1]
            if lead == child_id:
                return False
            data["parents"][child_id] = lead
            return True
        if not named or named == child_id:
            return False
        data["unverified"][child_id] = named
        return True


def _predecessors(data: Mapping[str, Any], session_id: str) -> set[str]:
    """Every lead whose handoff links lead, in one or more steps, to *session_id*."""
    out: set[str] = set()
    for sid in data["successors"]:
        current = sid
        for _ in range(CHAIN_DEPTH * 2):
            link = data["successors"].get(current)
            if not link:
                break
            current = link["to"]
            if current == session_id:
                out.add(sid)
                break
    return out


def link_handoff(
    state: GitModeState,
    store: Any,
    old_id: str,
    new_id: str,
    now: float | None = None,
    *,
    created: bool,
) -> bool:
    """The server's own lead handoff (``hand_off_session``): *old_id* now resolves to *new_id*,
    whose row becomes the stricter of the old lead's mode and its own (a handoff never lowers a
    mode). *created* says the server's handoff just made *new_id*: that is recorded as pending
    (``old -> new``) in the same transaction. A handoff that found an existing session by its
    ``ae.orch_key`` (agent-writable) passes ``created=False`` and links only when the pending
    record names that session. The ``ae.handoff_to`` label never links. Answers whether *old_id*
    is linked to *new_id* afterwards. Safe to run again. Blocking.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    if old_id == new_id:
        return False
    stamp = time.time() if now is None else now
    with state.locked() as data:
        if created:
            data["pending"][old_id] = {"to": new_id, "at": stamp}
        pending = data["pending"].get(old_id)
        if pending is None or pending["to"] != new_id:
            return False
        existing = data["successors"].get(old_id)
        if existing is not None and existing["to"] == new_id:
            return True
        if existing is not None:
            _unlink(data, old_id, stamp)
        old_mode = resolve_in(data, old_id, store).mode
        rows = data["modes"]
        prior = rows.get(new_id)
        mode = strictest([old_mode, prior["mode"] if prior else old_mode]) or "ask"
        if prior is None or prior["mode"] != mode:
            rows[new_id] = {"mode": mode, "at": stamp, "by": f"handoff from {old_id}"}
        data["successors"][old_id] = {"to": new_id, "at": stamp}
        return True


def _unlink(data: dict[str, Any], old_id: str, now: float) -> None:
    """Drop *old_id*'s link. Never lowers: the new lead keeps its row (an owner's later write
    there is not lost), and the old lead's row, if it has one, becomes the stricter of its own
    and the new lead's. An old lead with no row reads the default, ``ask``."""
    link = data["successors"].pop(old_id)
    rows = data["modes"]
    mine, theirs = rows.get(old_id), rows.get(link["to"])
    if mine is not None and theirs is not None:
        mode = strictest([mine["mode"], theirs["mode"]]) or "ask"
        if mode != mine["mode"]:
            rows[old_id] = {"mode": mode, "at": now, "by": f"handoff to {link['to']} undone"}


def unlink_handoff(
    state: GitModeState, old_id: str, new_id: str, now: float | None = None
) -> bool:
    """Undo :func:`link_handoff` (the handoff to *new_id* was put back): the link goes; nothing
    is lowered (:func:`_unlink`). Nothing happens when *old_id* is not linked to *new_id*.
    Answers whether a link was removed.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        link = data["successors"].get(old_id)
        if link is None or link["to"] != new_id:
            return False
        _unlink(data, old_id, stamp)
        return True


def approve_look(
    state: GitModeState,
    pr: str,
    head: str,
    by_user: str,
    card: str,
    now: float | None = None,
    *,
    session: str,
) -> None:
    """Record *by_user*'s look approval of pull request *pr* at *head*. The gate reads
    ``look_approved`` for that head only, and only while *by_user* owns every lead the pull
    request has (checked by the read route).

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        data["approvals"][pr] = {
            "head": head,
            "at": stamp,
            "by_user": by_user,
            "card": card,
            "session": session,
        }


# ---------------------------------------------------------------------------
# The owner's "Merge for me" yes (2026-12-11)
#
# One record per pull request, beside the look approval and with the same rules: bound to one
# head, owner only (the read route checks ``by_user`` holds the owner grant on every lead), and
# deleted for good the first time any read sees another head or a closed pull request. It also
# lapses :data:`YES_KEEP_S` after the press. It clears only the Ask mode stop: ``ae-merge`` is
# the only reader (``owner_yes`` on the gate's read), and no server path merges on it. A press
# with ``covers_look`` (the button read "Looks good, merge for me") also writes the look
# approval for that head, card :data:`MERGE_FOR_ME_CARD`, so the gate reads both for it.


def say_yes(
    state: GitModeState,
    pr: str,
    head: str,
    by_user: str,
    session: str,
    now: float | None = None,
    *,
    covers_look: bool = False,
) -> dict[str, Any]:
    """Record *by_user*'s one-time yes to merging *pr* at *head*, pressed on *session*'s step;
    a new press replaces the old one. With *covers_look*, the look approval of *head* is written
    too, unless one the owner gave on that head is stored already. Answers the stored record.
    The route checks everything before this.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    row = {
        "head": head,
        "at": stamp,
        "by_user": by_user,
        "session": session,
        "covers_look": covers_look,
    }
    with state.locked() as data:
        _drop_look_of(data, pr, data["yeses"].get(pr))
        data["yeses"][pr] = dict(row)
        held = data["approvals"].get(pr)
        # A look card's own approval of this head stays (Take it back leaves it alone). One that
        # only carried here is replaced: the owner looks at this head now.
        if covers_look and not (held and held["head"] == head and "seen" not in held):
            data["approvals"][pr] = {
                "head": head,
                "at": stamp,
                "by_user": by_user,
                "card": MERGE_FOR_ME_CARD,
                "session": session,
            }
    return row


def _drop_look_of(data: dict[str, Any], pr: str, yes: Mapping[str, Any] | None) -> None:
    """Delete the look approval *yes* wrote (``covers_look``), if it is still the stored one."""
    if not yes or not yes.get("covers_look"):
        return
    look = data["approvals"].get(pr)
    if look and look["card"] == MERGE_FOR_ME_CARD and look["head"] == yes["head"]:
        del data["approvals"][pr]


def take_back(state: GitModeState, pr: str, by_user: str) -> dict[str, Any] | None:
    """The owner's Take it back: delete *by_user*'s yes to merge *pr* (and the look approval it
    wrote). Safe to repeat. Answers the deleted record, ``None`` when there was none.

    :raises PermissionError: The stored yes is another user's (nothing is deleted).
    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    with state.locked() as data:
        yes = data["yeses"].get(pr)
        if yes is None:
            return None
        if yes["by_user"] != by_user:
            raise PermissionError("the yes was given by another user")
        del data["yeses"][pr]
        _drop_look_of(data, pr, yes)
        return copy.deepcopy(yes)


def void_yes(state: GitModeState, pr: str, at: float) -> dict[str, Any] | None:
    """Delete *pr*'s yes pressed at *at* (GitHub shows a force-push, close, reopen or other
    change since then), and the look approval it wrote; a newer press is left alone. Answers
    the deleted record, else ``None``.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    with state.locked() as data:
        yes = data["yeses"].get(pr)
        if yes is None or yes["at"] != at:
            return None
        del data["yeses"][pr]
        _drop_look_of(data, pr, yes)
        return copy.deepcopy(yes)


def yes_of(state: GitModeState, pr: str, now: float | None = None) -> dict[str, Any] | None:
    """*pr*'s stored yes while it is younger than :data:`YES_KEEP_S`, else ``None``. From the
    store only (no head check: callers compare ``head``). Blocking.

    :raises StoreError: The store cannot be read.
    """
    stamp = time.time() if now is None else now
    yes = state.snapshot()["yeses"].get(pr)
    if yes is None or stamp - yes["at"] > YES_KEEP_S:
        return None
    return copy.deepcopy(yes)


def approval_of(state: GitModeState, pr: str) -> str | None:
    """The head of *pr*'s stored look approval, else ``None``. From the store only. Blocking.

    :raises StoreError: The store cannot be read.
    """
    held = state.snapshot()["approvals"].get(pr)
    return held["head"] if held else None


def look_approval(state: GitModeState, pr: str) -> dict[str, Any] | None:
    """A copy of *pr*'s stored look approval (``head``, ``at``, ``by_user``, ``card``,
    ``session``; once carried, ``seen`` and ``carried_at`` too), else ``None``. From the store
    only. Blocking.

    :raises StoreError: The store cannot be read.
    """
    with state.locked() as data:
        held = data["approvals"].get(pr)
        return dict(held) if held else None


def yeses_of_sessions(
    state: GitModeState, sessions: Collection[str], now: float | None = None
) -> dict[str, dict[str, Any]]:
    """The live yeses pressed on any of *sessions* (URL -> record), for the chat's Git chip.
    Blocking.

    :raises StoreError: The store cannot be read.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        return {
            url: copy.deepcopy(yes)
            for url, yes in data["yeses"].items()
            if yes["session"] in sessions and stamp - yes["at"] <= YES_KEEP_S
        }


# ---------------------------------------------------------------------------
# Floors


def _new_floor(now: float) -> dict[str, Any]:
    return {
        "leads": {},
        "trackers": {},
        "at": now,
        "since": now,
        "state": "unknown",
        "closed_at": None,
        "checked_at": None,
    }


def _marks(floor: Mapping[str, Any]) -> set[str]:
    """The leads whose entry in *floor* is still the ``ask`` seed (none on an old floor)."""
    return set(floor.get(_SEEDS) or ())


def _set_marks(floor: dict[str, Any], marks: set[str]) -> None:
    """Store *marks* on *floor*, only for leads it holds; the key is left out when empty."""
    kept = sorted(marks & set(floor["leads"]))
    if kept:
        floor[_SEEDS] = kept
    else:
        floor.pop(_SEEDS, None)


def _unmark(floor: dict[str, Any], leads: Iterable[str]) -> None:
    """Remove the seed mark of every lead in *leads* from *floor*."""
    if _SEEDS in floor:
        _set_marks(floor, _marks(floor) - set(leads))


def _stale(floor: Mapping[str, Any], now: float) -> bool:
    if floor["state"] == "closed":
        return floor["closed_at"] is not None and now - floor["closed_at"] > FLOOR_KEEP_S
    return floor["state"] == "unknown" and now - floor["since"] > UNKNOWN_KEEP_S


def _bury(data: dict[str, Any], pr: str, why: str, now: float) -> None:
    """Remember that *pr* is merged, missing or long closed, so no scan makes its floor again.
    A merged record is final: a later 404 or close never replaces it."""
    held = data["tombstones"].get(pr)
    if held is not None and held["state"] == "merged" and why != "merged":
        return
    data["tombstones"][pr] = {"state": why, "at": now}


def _collect(data: dict[str, Any], now: float) -> None:
    """Drop floors closed (unmerged) longer than :data:`FLOOR_KEEP_S` (remembered as closed),
    floors never confirmed open or closed within :data:`UNKNOWN_KEEP_S` of being made, approvals
    that old with no floor left, and tombstones, clearances and pending handoffs past their
    time. A floor of an open pull request is never collected."""
    floors = data["floors"]
    for url in [u for u, f in floors.items() if _stale(f, now)]:
        if floors[url]["state"] == "closed":
            _bury(data, url, "closed", now)
        del floors[url]
    approvals = data["approvals"]
    for url in [
        u for u, a in approvals.items() if u not in floors and now - a["at"] > FLOOR_KEEP_S
    ]:
        del approvals[url]
    yeses = data["yeses"]
    for url in [u for u, y in yeses.items() if now - y["at"] > YES_KEEP_S]:
        _drop_look_of(data, url, yeses.pop(url))
    tombstones = data["tombstones"]
    for url in [u for u, t in tombstones.items() if now - t["at"] > TOMBSTONE_KEEP_S]:
        del tombstones[url]
    if len(tombstones) > MAX_TOMBSTONES:
        oldest = sorted(tombstones, key=lambda u: tombstones[u]["at"])
        for url in oldest[: len(tombstones) - MAX_TOMBSTONES]:
            del tombstones[url]
    for url, gone in list(data["cleared"].items()):
        for lead in [k for k, at in gone.items() if now - at > TOMBSTONE_KEEP_S]:
            del gone[lead]
        if not gone:
            del data["cleared"][url]
    pending = data["pending"]
    for old in [k for k, p in pending.items() if now - p["at"] > PENDING_KEEP_S]:
        del pending[old]
    claims = data["branch_claims"]
    for key in [k for k, row in claims.items() if _claim_retired(data, row, now)]:
        del claims[key]


def _claim_expired(row: Mapping[str, Any], now: float) -> bool:
    """Whether an unbound, uncontested claim is past :data:`CLAIM_KEEP_S` (it then counts as
    absent everywhere, collected or not)."""
    return row["pr"] is None and not row["contested"] and now - row["at"] > CLAIM_KEEP_S


def _claim_retired(data: Mapping[str, Any], row: Mapping[str, Any], now: float) -> bool:
    """Whether a branch claim is past its time: an unbound one :data:`CLAIM_KEEP_S` after it
    was made (:func:`_claim_expired`); a contested one (kept, so the name cannot be claimed
    cleanly again soon) and a bound one :data:`FLOOR_KEEP_S` after it was made; a bound one
    also once its pull request merged, went missing or was closed long enough to be collected
    (a recent close can reopen, so it keeps its claim)."""
    if _claim_expired(row, now):
        return True
    bound = row["pr"]
    if bound is not None and bound in data["tombstones"]:
        return True
    return now - row.get("bound_at", row["at"]) > FLOOR_KEEP_S


def _retire_claims(data: dict[str, Any], pr: str) -> None:
    """Drop every branch claim bound to *pr* (it merged or is missing)."""
    claims = data["branch_claims"]
    for key in [k for k, row in claims.items() if row["pr"] == pr]:
        del claims[key]


def merged_at_of(pr: str, pull: Mapping[str, Any] | None) -> object:
    """GitHub's ``merged_at`` in its answer *pull* for pull request URL *pr*, for the recorded
    mode; ``None`` when the answer names another repository than the URL (a rename)."""
    base = (pull or {}).get("base")
    repo = base.get("repo") if isinstance(base, Mapping) else None
    name = str(repo.get("full_name") or "") if isinstance(repo, Mapping) else ""
    if name.lower() != "/".join(pr.split("/")[3:5]).lower():
        return None
    return (pull or {}).get("merged_at")


def _merged_mode(
    data: Mapping[str, Any], pr: str, store: Any, merged_at: object, now: float
) -> str | None:
    """The mode to record for merged *pr*. ``main`` only when every chat behind it was on
    Through to main since before the merge: every floor lead entry, every current tracker's
    resolved mode and every mode row on their stored and ``ae.orch`` label chains is ``main``
    (any ``ready`` records ``ready``, any ``ask`` records ``ask``). ``None`` (unknown, never
    guessed) with no floor or lead, a floor lead with no row on its stored chain, a row or
    handoff link written at or after GitHub's *merged_at*, no readable *merged_at*, or a chat
    that cannot be read."""
    floor = data["floors"].get(pr)
    if floor is None or not isinstance(merged_at, str):
        return None
    try:
        merged = datetime.fromisoformat(merged_at.replace("Z", "+00:00")).timestamp()
        if store is None:
            from omnigent.runtime import get_conversation_store

            store = get_conversation_store()
        held = _resolve_all(data, floor["trackers"], store)
        leads, created = _leads(data, pr, floor["trackers"], held)
        after = copy.deepcopy(floor)
        _merge_leads(data, pr, after, leads, created, now)
        rows = data["modes"]
        if not after["leads"] or not all(
            any(sid in rows for sid in stored_chain(data, lead)) for lead in after["leads"]
        ):
            return None
        cleared = data["cleared"].get(pr, {})
        trackers = [sid for sid in floor["trackers"] if held[sid].lead_id not in cleared]
        chats: set[str] = set()
        for sid in [*after["leads"], *trackers]:
            chats.update(stored_chain(data, sid))
            chats.update(label_chain(sid, store))
    except Exception:  # noqa: BLE001 (the merge is still noted, with no mode)
        _logger.warning("git mode: could not tell which mode %s merged under", pr)
        return None
    found = [rows[sid] for sid in chats if sid in rows]
    links = [data["successors"][sid] for sid in chats if sid in data["successors"]]
    if any(row["at"] >= merged for row in [*found, *links]):
        return None
    modes = [
        *after["leads"].values(),
        *(held[sid].mode for sid in trackers),
        *(row["mode"] for row in found),
    ]
    return max(modes, key=_RECORD_STRICTNESS.__getitem__)


def _note_state(
    data: dict[str, Any],
    pr: str,
    pull_state: str | None,
    now: float,
    store: Any = None,
    merged_at: object = None,
) -> None:
    """``merged`` drops *pr*'s floor and approval and remembers it, with the mode it merged
    under the first time it is noted (:func:`_merged_mode`; *store* is the conversation store,
    the runtime's when ``None``; *merged_at* is GitHub's, :func:`merged_at_of`); ``closed``
    marks it (kept, it can reopen); ``open`` clears the mark and forgets a closed or missing
    tombstone. ``None`` (unread) changes nothing."""
    floor = data["floors"].get(pr)
    if pull_state == "merged":
        _retire_claims(data, pr)
    if pull_state == "merged":
        held = data["tombstones"].get(pr)
        if held is not None and held["state"] == "merged":
            mode = held.get("mode")  # the first note decides, for good
        else:
            mode = _merged_mode(data, pr, store, merged_at, now)
        data["floors"].pop(pr, None)
        data["approvals"].pop(pr, None)
        data["yeses"].pop(pr, None)
        _bury(data, pr, "merged", now)
        if mode is not None:
            data["tombstones"][pr]["mode"] = mode
        return
    if pull_state == "open":
        held = data["tombstones"].get(pr)
        if held is not None and held["state"] != "merged":
            del data["tombstones"][pr]
    if floor is None or pull_state is None:
        return
    if floor["checked_at"] is None or now - floor["checked_at"] > SEEN_REFRESH_S:
        floor["checked_at"] = now  # rewritten hourly at most, so a read writes rarely
    if pull_state == "closed":
        if floor["state"] != "closed":
            floor["state"], floor["closed_at"] = "closed", now
    elif pull_state == "open" and floor["state"] != "open":
        floor["state"], floor["closed_at"] = "open", None


class LookProof(NamedTuple):
    """GitHub shows that *head* of pull request *pr* is *seen*, the head the owner looked at,
    plus commits that touch no screen (:func:`.look_carry.prove`, the only maker)."""

    pr: str
    seen: str
    head: str


def _predates(observed_at: float | None, row: Mapping[str, Any]) -> bool:
    """Whether a read made at *observed_at* is older than *row* or its last carry."""
    return observed_at is not None and observed_at < max(row["at"], row.get("carried_at", 0))


def _stale_against(
    row: Mapping[str, Any], head: str | None, pull_state: str | None, observed_at: float | None
) -> bool:
    if _predates(observed_at, row):
        return False
    return pull_state == "closed" or (head is not None and head != row["head"])


def _void_stale(
    data: dict[str, Any],
    pr: str,
    head: str | None,
    pull_state: str | None,
    observed_at: float | None = None,
    yes_out: dict[str, dict[str, Any]] | None = None,
    proof: LookProof | None = None,
    needs_look: bool = False,
) -> dict[str, Any] | None:
    """Delete *pr*'s look approval, and its "Merge for me" yes, the first time a read sees
    another head or a closed pull request, so a force-push back to the approved head or a
    reopen never revives either. A read made before the record (*observed_at*, wall clock,
    earlier than its ``at``, or than its last carry: a cached answer) never voids it. Answers the
    deleted approval (its ``session`` is where the withdrawal note goes), else ``None``; a
    deleted yes goes in *yes_out* (URL -> record) for the caller's note.

    A *proof* for exactly this read's *head* and the head the owner saw moves the approval of an
    open pull request to *head* instead (2026-12-31): ``seen`` stays the head the owner saw, so
    the next push is compared with that one. The yes, and an approval a Merge for me press
    wrote, never move. *needs_look*, the read shows a ``needs-look`` label
    (:func:`.look_carry.asks_look`), deletes a carried approval at any head; one the owner gave
    on this very head answers the label and stays."""
    yes = data["yeses"].get(pr)
    if yes is not None and _stale_against(yes, head, pull_state, observed_at):
        del data["yeses"][pr]
        if yes_out is not None:
            yes_out[pr] = copy.deepcopy(yes)
    approval = data["approvals"].get(pr)
    if approval is None:
        return None
    asked = needs_look and "seen" in approval and not _predates(observed_at, approval)
    if not asked and not _stale_against(approval, head, pull_state, observed_at):
        return None
    seen = approval.get("seen", approval["head"])
    if (
        head is not None
        and not needs_look
        and pull_state == "open"
        and observed_at is not None
        and approval["card"] != MERGE_FOR_ME_CARD
        and proof == LookProof(pr, seen, head)
    ):
        approval.update(head=head, seen=seen, carried_at=observed_at)
        _logger.info(
            "git mode: the look approval of %s carries from %s to %s", pr, seen[:9], head[:9]
        )
        return None
    del data["approvals"][pr]
    return copy.deepcopy(approval)


def observe(
    state: GitModeState,
    pr: str,
    head: str | None,
    pull_state: str | None,
    now: float | None = None,
    observed_at: float | None = None,
    yes_out: dict[str, dict[str, Any]] | None = None,
    merged_at: object = None,
    proof: LookProof | None = None,
    needs_look: bool = False,
) -> dict[str, Any] | None:
    """GitHub was just read for *pr* (the merge watcher, a refused look approval; *observed_at*
    when the read started, see :func:`_void_stale`): note its
    state (a merge drops the floor) and void a look approval of another head or a closed pull
    request, saved before the caller answers, so a force-push back cannot revive it (*proof*
    carries a look approval to this head instead and *needs_look* voids a carried one,
    :func:`_void_stale`). Answers the voided approval, else ``None``; a voided "Merge for me"
    yes goes in *yes_out*. Blocking.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        voided = _void_stale(data, pr, head, pull_state, observed_at, yes_out, proof, needs_look)
        _note_state(data, pr, pull_state, stamp, merged_at=merged_at)
        return voided


def _floor_for(data: dict[str, Any], pr: str, now: float) -> dict[str, Any] | None:
    """*pr*'s floor, made when it has none; ``None`` for a merged, missing or long-closed pull
    request (its tombstone) and for one outside the ``ae-merge`` policy's repositories
    (:func:`policy_covers`: ``ae-merge`` asks for those anyway).

    :raises FloorCapReached: The store already holds :data:`MAX_FLOORS` floors.
    """
    floor = data["floors"].get(pr)
    if floor is not None:
        return floor
    if pr in data["tombstones"] or not policy_covers(pr):
        return None
    if len(data["floors"]) >= MAX_FLOORS:
        _collect(data, now)
    if len(data["floors"]) >= MAX_FLOORS:
        raise FloorCapReached(f"the Git mode store already holds {MAX_FLOORS} floors")
    floor = _new_floor(now)
    data["floors"][pr] = floor
    return floor


def _merge_leads(
    data: Mapping[str, Any],
    pr: str,
    floor: dict[str, Any],
    leads: Mapping[str, str],
    created: set[str],
    now: float,
    lifts: Mapping[str, str] | None = None,
) -> str | None:
    """Merge *leads* (lead id -> resolved mode) into *floor*, each at the strictest it has held;
    answers the floor's strictest mode. A floor with no entry yet is decided only by a lead in
    *created* (a tracker whose registry says it created the pull request): with none, every
    lead starts at a seed of ``ask`` that only the owner's write (:func:`set_mode`) lowers, and
    each lead whose own mode is not ``ask`` is marked as seeded (``seeds``).

    A marked lead that is also in *created* (its claim confirmed) lifts its own entry to
    ``lifts[lead]``, the strictest mode across every stored tracker of that lead (the caller
    computes it; without it nothing lifts), and loses its mark. Another lead's entry is never
    lowered. A marked lead resolving to ``ask`` now (a real Ask) loses its mark. A lead the
    owner cleared from this pull request (:func:`clear_lead`) is never added back."""
    cleared = data["cleared"].get(pr, {})
    recorded = floor["leads"]
    marks = _marks(floor)
    seed = not recorded and not (created & set(leads))
    for lead, mode in leads.items():
        if lead in cleared or not _valid(mode):
            continue
        lift = (lifts or {}).get(lead)
        if lead in recorded and lead in marks and lead in created and _valid(lift):
            merged = lift  # its own seed, now confirmed as the creator
            marks.discard(lead)
        elif lead in recorded:
            merged = strictest([recorded[lead], mode]) or "ask"
        else:
            merged = "ask" if seed else mode
            if seed and mode != "ask":
                marks.add(lead)
        if mode == "ask":
            marks.discard(lead)  # a real Ask: the entry is no longer only a seed
        if recorded.get(lead) != merged:
            recorded[lead] = merged
            floor["at"] = now
    if marks != _marks(floor):
        _set_marks(floor, marks)
    if now - floor["at"] > SEEN_REFRESH_S:
        floor["at"] = now
    return strictest(recorded.values())


def _lift_modes(
    data: Mapping[str, Any],
    store: Any,
    floor: Mapping[str, Any],
    trackers: Mapping[str, str],
    held: Mapping[str, Resolved],
    chains: Mapping[str, list[str]] | None,
    prior: Iterable[str] = (),
) -> dict[str, str] | None:
    """Lead id -> the strictest mode across every stored tracker of *floor*, every tracker it
    held before this pass removed any (*prior*), and every one of *trackers* (this pass's)
    resolving to it: the value a confirmed creator's seed lifts to, never laxer than a tracker
    the floor held. ``None`` when a tracker cannot be resolved (nothing lifts: fail closed)."""
    every = dict.fromkeys([*prior, *floor["trackers"], *trackers])
    try:
        resolved = {
            sid: held[sid]
            if sid in held
            else resolve_in(data, sid, store, (chains or {}).get(sid))
            for sid in every
        }
    except Exception:  # noqa: BLE001 (an unreadable chat lifts nothing; the scan goes on)
        _logger.warning("git mode: could not resolve a tracker, so no seed lifts this pass")
        return None
    out: dict[str, str] = {}
    for found in resolved.values():
        out[found.lead_id] = strictest([out.get(found.lead_id, found.mode), found.mode]) or "ask"
    return out


def _resolve_all(
    data: Mapping[str, Any],
    session_ids: Iterable[str],
    store: Any,
    chains: Mapping[str, list[str]] | None = None,
) -> dict[str, Resolved]:
    return {
        sid: resolve_in(data, sid, store, (chains or {}).get(sid))
        for sid in dict.fromkeys(session_ids)
    }


def _leads(
    data: Mapping[str, Any],
    pr: str,
    trackers: Mapping[str, str],
    held: Mapping[str, Resolved],
    confirmed: Collection[str] = (),
) -> tuple[dict[str, str], set[str]]:
    """``(lead -> strictest mode, leads with a confirmed created tracker)`` for *trackers*
    (session id -> relationship), leaving out leads the owner cleared from *pr*. A tracker
    counts as created only when it is in *confirmed* (the sessions whose claim GitHub
    confirmed) and its relationship is ``created`` or one of :data:`BY_CLAIM`."""
    cleared = data["cleared"].get(pr, {})
    leads: dict[str, str] = {}
    created: set[str] = set()
    for sid, relationship in trackers.items():
        found = held[sid]
        if found.lead_id in cleared:
            continue
        leads[found.lead_id] = (
            strictest([leads.get(found.lead_id, found.mode), found.mode]) or "ask"
        )
        if relationship in (WIDENS, *BY_CLAIM) and sid in confirmed:
            created.add(found.lead_id)
    return leads, created


def leads_in(
    data: Mapping[str, Any],
    session_ids: Iterable[str],
    store: Any,
    chains: Mapping[str, list[str]] | None = None,
) -> dict[str, str]:
    """Each session mapped to its lead's mode (the strictest when two of one family disagree).
    *chains* holds label chains read already (:func:`label_chain`), by session id."""
    leads: dict[str, str] = {}
    for held in _resolve_all(data, session_ids, store, chains).values():
        leads[held.lead_id] = strictest([leads.get(held.lead_id, held.mode), held.mode]) or "ask"
    return leads


def _record(
    data: dict[str, Any],
    store: Any,
    pr: str,
    trackers: Mapping[str, str],
    now: float,
    chains: Mapping[str, list[str]] | None = None,
    *,
    add: bool,
    confirmed: Collection[str] = (),
    prior: Iterable[str] = (),
) -> str | None:
    """Raise *pr*'s floor to *trackers*' leads (session id -> relationship); with *add*, they
    also become its trackers. *confirmed*: the sessions whose ``created`` claim on *pr* GitHub
    confirmed (the only evidence that lets a new floor widen). Answers the floor's strictest
    mode, ``None`` for no floor.

    :raises FloorCapReached: *pr* has no floor and the store is full.
    """
    held = _resolve_all(data, trackers, store, chains)
    leads, created = _leads(data, pr, trackers, held, confirmed)
    if pr not in data["floors"] and not leads:
        return None
    floor = _floor_for(data, pr, now)
    if floor is None:
        return None
    lifts = None
    if created & _marks(floor):
        lifts = _lift_modes(data, store, floor, trackers, held, chains, prior)
    mode = _merge_leads(data, pr, floor, leads, created, now, lifts)
    if add:
        cleared = data["cleared"].get(pr, {})
        for sid, relationship in trackers.items():
            if held[sid].lead_id not in cleared:
                floor["trackers"][sid] = relationship
    return mode


def record_tracking(
    state: GitModeState,
    store: Any,
    by_pr: Mapping[str, Mapping[str, str]],
    now: float | None = None,
    seen: Mapping[str, tuple[str | None, str | None]] | None = None,
    *,
    confirmed: Mapping[str, Collection[str]] | None = None,
    observed_at: float | None = None,
    yes_out: dict[str, dict[str, Any]] | None = None,
    merged_at: Mapping[str, object] | None = None,
) -> tuple[dict[str, str | None], dict[str, dict[str, Any]]]:
    """The server saw each pull request in *by_pr* tracked by those sessions (session id ->
    relationship: ``attached`` from the guard, the chat's registry relationship from a look
    card): raise its floor to their leads' modes, in one transaction; a new floor seeds ``ask``
    unless *confirmed* (pull request -> sessions whose ``created`` claim GitHub confirmed) names
    one of its trackers (:func:`_merge_leads`). *seen* maps a pull request to the ``(head,
    state)`` read from GitHub at *observed_at* (wall clock), which voids a look approval of
    another head unless the approval is newer than that read (:func:`_void_stale`), and a
    carried one in any case: only a look card being filed passes it, and that card asks for the
    look itself. Answers ``(pr -> floor, pr -> voided approval)``; the caller posts the
    withdrawal note for each voided approval once this has saved. Blocking.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    out: dict[str, str | None] = {}
    voided: dict[str, dict[str, Any]] = {}
    with state.locked() as data:
        for pr, (head, pull_state) in (seen or {}).items():
            gone = _void_stale(data, pr, head, pull_state, observed_at, yes_out)
            if gone is None and "seen" in data["approvals"].get(pr, {}):
                gone = data["approvals"].pop(pr)
            if gone is not None:
                voided[pr] = gone
            _note_state(data, pr, pull_state, stamp, store, (merged_at or {}).get(pr))
        for pr, trackers in by_pr.items():
            if not _PULL_URL.fullmatch(pr):
                continue
            proven = (confirmed or {}).get(pr, ())
            out[pr] = _record(data, store, pr, trackers, stamp, add=False, confirmed=proven)
    return out, voided


def unseeded(
    state: GitModeState,
    prs: Iterable[str],
    now: float | None = None,
    *,
    claimants: Mapping[str, Collection[str]] | None = None,
) -> set[str]:
    """Those of canonical pull request URLs *prs* whose floor has no lead yet (or that have
    no floor and no tombstone), in a repository the ``ae-merge`` policy covers: the ones where
    a confirmed ``created`` tracker would decide the seed. With *claimants* (pull request ->
    the sessions claiming ``created`` on it), also those whose floor holds a seed mark of a
    lead on one claimant's stored chain (:func:`stored_chain`): a confirmed claim there lifts
    that lead's own seed. Old floors are collected first (:func:`_collect`), as
    :func:`record_scan` does, so a floor about to expire counts as gone. Blocking.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    wanted = {pr for pr in prs if policy_covers(pr)}
    if not wanted:
        return set()
    with state.locked() as data:
        _collect(data, time.time() if now is None else now)
        out: set[str] = set()
        for pr in wanted:
            if pr in data["tombstones"]:
                continue
            floor = data["floors"].get(pr) or {}
            if not floor.get("leads"):
                out.add(pr)
                continue
            marks = _marks(floor)
            for sid in (claimants or {}).get(pr, ()) if marks else ():
                if marks & set(stored_chain(data, sid)):
                    out.add(pr)
                    break
        return out


def record_scan(
    state: GitModeState,
    store: Any,
    read: Mapping[str, Mapping[str, str]],
    now: float | None = None,
    *,
    confirmed: Mapping[str, Collection[str]] | None = None,
    defer: Collection[str] = (),
) -> int:
    """A scan read these sessions' tracked pull requests (*read*: session id -> {canonical URL:
    registry relationship}, empty for none). For each session read: it becomes a tracker of
    each pull request it lists (whose floor takes its lead's mode; a new floor seeds ``ask``
    unless *confirmed*, pull request -> sessions whose ``created`` claim GitHub confirmed,
    names one of its trackers) and stops being a tracker of any other. A pull request in
    *defer* (a ``created`` claim GitHub could not decide this pass) is left as it is, so the
    next pass decides its seed. A session that
    could not be read is not in *read* and keeps its records. A merged, missing or long-closed
    pull request gets no floor again; a new one past :data:`MAX_FLOORS` is skipped and logged as
    an error. Answers how many trackers changed. Blocking.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    clean = {
        sid: {
            pr: (rel if rel in RELATIONSHIPS else "inferred")
            for pr, rel in urls.items()
            if isinstance(pr, str) and _PULL_URL.fullmatch(pr)
        }
        for sid, urls in read.items()
    }
    # The label chains are store reads: done before the lock, so a gate read never waits on them.
    # A chat whose chain cannot be read counts as unread this pass and keeps its records.
    chains: dict[str, list[str]] = {}
    for sid in [s for s, urls in clean.items() if urls]:
        try:
            chains[sid] = label_chain(sid, store)
        except Exception:  # noqa: BLE001 (one unreadable chat never stops the pass)
            _logger.warning("git mode: could not read %s's lead, kept as it was", sid)
            del clean[sid]
    by_pr: dict[str, dict[str, str]] = {}
    for sid, urls in clean.items():
        for pr, rel in urls.items():
            by_pr.setdefault(pr, {})[sid] = rel
    changed = 0
    skipped = 0
    with state.locked() as data:
        _collect(data, stamp)
        # An undecided claim holds back only a floor with no lead yet (its seed is decided by
        # the next pass); a seeded floor's trackers keep moving and nothing lifts.
        defer = {pr for pr in defer if not (data["floors"].get(pr) or {}).get("leads")}
        # The trackers each floor held before this pass's removals: a lift is never laxer than
        # one of them (_lift_modes).
        held_before = {pr: list(f["trackers"]) for pr, f in data["floors"].items()}
        for pr, floor in data["floors"].items():
            if pr in defer:
                continue
            kept = {
                t: clean[t][pr] if t in clean else r
                for t, r in floor["trackers"].items()
                if t not in clean or pr in clean[t]
            }
            if kept != floor["trackers"]:
                changed += len(set(floor["trackers"]) ^ set(kept))
                floor["trackers"] = kept
        for pr in sorted(by_pr):
            if pr in defer:
                continue
            before = set((data["floors"].get(pr) or {}).get("trackers") or ())
            proven = (confirmed or {}).get(pr, ())
            try:
                _record(
                    data,
                    store,
                    pr,
                    by_pr[pr],
                    stamp,
                    chains,
                    add=True,
                    confirmed=proven,
                    prior=held_before.get(pr, ()),
                )
            except FloorCapReached:
                skipped += 1
                continue
            after = set((data["floors"].get(pr) or {}).get("trackers") or ())
            changed += len(after - before)
    if skipped:
        _logger.error(
            "git mode: %d pull requests were not recorded because the store holds %d floors; "
            "they read Ask until floors are collected",
            skipped,
            MAX_FLOORS,
        )
    return changed


def set_tracker(
    state: GitModeState,
    store: Any,
    pr: str,
    session_id: str,
    present: bool,
    now: float | None = None,
) -> None:
    """After an attach (*present*) or a remove went through: add *session_id* to *pr*'s
    trackers as ``attached`` (raising its floor to the lead's mode; a new floor seeds ``ask``)
    or take it out (the floor keeps the mode).

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    if not _PULL_URL.fullmatch(pr):
        return
    stamp = time.time() if now is None else now
    chains = {session_id: label_chain(session_id, store)} if present else {}
    with state.locked() as data:
        if present:
            floor = data["floors"].get(pr)
            # An attach never turns an existing tracker's ``created`` into ``attached``.
            relationship = (floor or {}).get("trackers", {}).get(session_id, "attached")
            _record(data, store, pr, {session_id: relationship}, stamp, chains, add=True)
            return
        floor = data["floors"].get(pr)
        if floor is not None and session_id in floor["trackers"]:
            del floor["trackers"][session_id]


def floor_of(state: GitModeState, store: Any, pr: str) -> tuple[dict[str, str], dict[str, str]]:
    """``(floor leads, current tracker leads)`` for *pr*, from the store only; both empty when
    it has no record. Blocking.

    :raises StoreError: The store cannot be read.
    """
    data = state.snapshot()
    held = data["floors"].get(pr)
    if held is None:
        return {}, {}
    resolved = _resolve_all(data, held["trackers"], store)
    return dict(held["leads"]), _leads(data, pr, held["trackers"], resolved)[0]


def holders_of(state: GitModeState, pr: str) -> set[str]:
    """The sessions recorded as tracking *pr*, and its look approval's card chat; empty when it
    has no record. From the store only. Blocking.

    :raises StoreError: The store cannot be read.
    """
    with state.locked() as data:
        held = data["floors"].get(pr)
        out = set(held["trackers"]) if held else set()
        approval = data["approvals"].get(pr)
        if approval and approval.get("session"):
            out.add(approval["session"])
        return out


def clear_lead(
    state: GitModeState, store: Any, pr: str, lead_id: str, now: float | None = None
) -> bool:
    """Take *lead_id* (a deleted or ownerless lead; the route checks) out of *pr*'s floor, drop
    every tracker that resolves to it, and remember the clearance for *pr*, so a later scan of
    that lead's unchanged children does not put it back. Answers whether it was there.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        floor = data["floors"].get(pr)
        if floor is None:
            return False
        held = _resolve_all(data, floor["trackers"], store)
        gone = [t for t in floor["trackers"] if t == lead_id or held[t].lead_id == lead_id]
        found = lead_id in floor["leads"] or bool(gone)
        floor["leads"].pop(lead_id, None)
        _unmark(floor, {lead_id})
        for sid in gone:
            del floor["trackers"][sid]
        data["cleared"].setdefault(pr, {})[lead_id] = stamp
        return found


def sweep_due(state: GitModeState, limit: int, now: float | None = None) -> list[str]:
    """Up to *limit* floors whose pull request the sweep should read on GitHub: never confirmed
    ones first, oldest floor (``since``) first, so a flood of new floors cannot starve the ones
    already waiting; then open ones not checked within :data:`SWEEP_RECHECK_S`, least recently
    checked first. A closed floor waits for its collection. Blocking.

    :raises StoreError: The store cannot be read.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        due = [
            (
                floor["state"] != "unknown",
                (floor["since"] or 0.0)
                if floor["state"] == "unknown"
                else (floor["checked_at"] or 0.0),
                url,
            )
            for url, floor in data["floors"].items()
            if floor["state"] != "closed"
            and (floor["checked_at"] is None or stamp - floor["checked_at"] > SWEEP_RECHECK_S)
        ]
    return [url for _, _, url in sorted(due)[: max(0, limit)]]


def record_sweep(
    state: GitModeState,
    seen: Mapping[str, str | None],
    now: float | None = None,
    observed_at: float | None = None,
    yes_out: dict[str, dict[str, Any]] | None = None,
    merged_at: Mapping[str, object] | None = None,
) -> dict[str, dict[str, Any]]:
    """The sweep read these pull requests (URL -> ``open``, ``closed``, ``merged``, ``missing``
    for a 404, ``None`` when the read failed): merged and missing ones lose their floor and are
    remembered, closed ones are marked, and every one counts as checked. *observed_at* is when
    the sweep began reading (an approval made after it is never voided). Answers the look
    approvals a merged or closed read voided (URL -> approval). Blocking.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    voided: dict[str, dict[str, Any]] = {}
    with state.locked() as data:
        for pr, pull_state in seen.items():
            if pull_state == "missing":
                data["floors"].pop(pr, None)
                data["approvals"].pop(pr, None)
                data["yeses"].pop(pr, None)
                _retire_claims(data, pr)
                _bury(data, pr, "missing", stamp)
                continue
            if pull_state == "closed":
                gone = _void_stale(data, pr, None, pull_state, observed_at, yes_out)
                if gone is not None:
                    voided[pr] = gone
            _note_state(data, pr, pull_state, stamp, merged_at=(merged_at or {}).get(pr))
            floor = data["floors"].get(pr)
            if floor is not None:
                floor["checked_at"] = stamp
    return voided


# ---------------------------------------------------------------------------
# Branch claims (2026-12-14)

ClaimOutcome = Literal["claimed", "held", "contested", "exists", "full"]


def claim_key(repo: str, branch: str) -> str:
    """The store key of a claim on *branch* in ``owner/repo`` *repo* (repository lower case)."""
    return f"{repo.strip().lower()}:{branch}"


def put_claim(
    state: GitModeState,
    repo: str,
    branch: str,
    session_id: str,
    *,
    missing: bool,
    now: float | None = None,
) -> ClaimOutcome:
    """Record *session_id*'s claim on *branch* of *repo*, first claim wins, stamped with the
    server's clock. *missing* is GitHub's answer, read just before, that no such branch exists.

    Answers ``held`` when this session or a session on its stored chain (its lead, when a
    helper claims its lead's branch) holds it already, and nothing changes; ``exists`` when
    the branch is already on GitHub (nothing is marked; a contested claim is dropped then,
    its name being taken); ``contested`` when a session off that chain holds it while the
    branch is still missing (the claim is marked contested and counts for nobody from then
    on; a contested claim answers ``contested`` to anyone); ``full`` at :data:`MAX_CLAIMS`
    (nothing is evicted, nothing written); else ``claimed``.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    key = claim_key(repo, branch)
    if not _CLAIM_KEY.fullmatch(key):
        raise ValueError(f"{key!r} is not owner/repo:branch")
    stamp = time.time() if now is None else now
    with state.locked() as data:
        _collect(data, stamp)
        claims = data["branch_claims"]
        held = claims.get(key)
        if held is not None and held["contested"]:
            if not missing:
                del claims[key]  # the branch exists now: the contest has nothing left to guard
                return "exists"
            return "contested"
        if held is not None and held["session"] in stored_chain(data, session_id):
            return "held"
        if not missing:
            return "exists"
        if held is not None:
            held["contested"] = True
            held["contested_at"] = stamp
            # Only here, never on a plain claim, and never this key: evicting before the lookup
            # would let the caller that triggers it claim a just-evicted name cleanly.
            contested = sorted(
                (k for k, row in claims.items() if row["contested"] and k != key),
                key=lambda k: claims[k].get("contested_at", claims[k]["at"]),
            )
            for old_key in contested[: max(0, len(contested) + 1 - MAX_CONTESTED)]:
                del claims[old_key]
            return "contested"
        if len(claims) >= MAX_CLAIMS:
            return "full"
        claims[key] = {
            "session": session_id,
            "at": stamp,
            "contested": False,
            "missing": True,
            "pr": None,
        }
        return "claimed"


def claims_of(
    state: GitModeState, session_id: str, now: float | None = None
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """``(stored chain of session_id, claim key -> claim)`` for every claim a session on that
    chain holds, in one read (:func:`stored_chain`); an expired unbound claim
    (:func:`_claim_expired`) is left out. Blocking.

    :raises StoreError: The store cannot be read.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        chain = stored_chain(data, session_id)
        on_chain = set(chain)
        return chain, {
            key: dict(row)
            for key, row in data["branch_claims"].items()
            if row["session"] in on_chain and not _claim_expired(row, stamp)
        }


def bind_claim(
    state: GitModeState,
    key: str,
    session_id: str,
    pr: str,
    now: float | None = None,
    rebind: bool = True,
) -> bool:
    """Bind claim *key* to pull request *pr*, the first one confirmed from it. Answers whether
    the claim still counts for *pr*: it exists and has not expired unbound
    (:func:`_claim_expired`), *session_id* holds it, it is not contested, and it is unbound,
    bound to *pr* already, or (once, and only with *rebind*) bound to a pull request now
    stored closed. Blocking.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    with state.locked() as data:
        row = data["branch_claims"].get(key)
        if (
            row is None
            or row["session"] != session_id
            or row["contested"]
            or not row["missing"]
            or _claim_expired(row, stamp)
        ):
            return False
        if row["pr"] is None:
            row["pr"] = pr
        elif row["pr"] != pr:
            # One rebind per claim, only once the pull request it was bound to is stored closed
            # (a lead closed it and opened another from the same branch). ``at`` stays the claim
            # time the evidence rules compare against; ``bound_at`` restarts the keep time. No
            # floor or a floor still open (or merged, whose claim is already gone) refuses.
            old_floor = data["floors"].get(row["pr"])
            if (
                not rebind
                or row.get("rebound")
                or old_floor is None
                or old_floor["state"] != "closed"
            ):
                return False
            row["pr"], row["rebound"], row["bound_at"] = pr, True, stamp
        return row["pr"] == pr


def note_since(state: GitModeState, now: float | None = None) -> float:
    """When the unclaimed-branch note went live on this store, stored on the first call, so
    nothing recorded or opened before it is ever told.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    with state.locked() as data:
        return data["migrations"].setdefault(NOTE_MARKER, time.time() if now is None else now)


def note_due(state: GitModeState, pr: str, lead: str, since: float) -> bool:
    """Whether *lead*'s entry on *pr*'s floor (made at or after *since*) is still the ``ask``
    seed and nobody has dealt with its note yet. Blocking.

    :raises StoreError: The store cannot be read.
    """
    floor = state.snapshot()["floors"].get(pr)
    if floor is None or floor["since"] < since or lead not in _marks(floor):
        return False
    noted = floor.get(_NOTED, ())
    return lead not in noted and len(noted) < MAX_NOTED


def take_note(state: GitModeState, store: Any, pr: str, lead: str) -> bool:
    """Mark *lead*'s note for *pr* dealt with; ``False`` when it was already, the floor is
    gone or its list is full, or since :func:`note_due` the lead's entry stopped being the
    ``ask`` seed or its mode became ``ask`` (nothing is marked then). Saved before the caller
    posts, so a note never goes twice.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    with state.locked() as data:
        floor = data["floors"].get(pr)
        if floor is None or lead not in _marks(floor):
            return False
        if resolve_in(data, lead, store).mode == "ask":
            return False
        noted = floor.get(_NOTED, [])
        if lead in noted or len(noted) >= MAX_NOTED:
            return False
        floor[_NOTED] = [*noted, lead]
        return True


# ---------------------------------------------------------------------------
# The gate's read


@dataclass
class Tracking:
    """What the read route found for one pull request."""

    leads: dict[str, str] = field(default_factory=dict)  # current tracker leads -> mode
    floor: str | None = None
    floor_leads: dict[str, str] = field(default_factory=dict)  # every lead the floor holds
    floor_seeds: list[str] = field(default_factory=list)  # floor leads still on the ask seed
    head: str | None = None
    approved_head: str | None = None
    approved_by: str | None = None
    approver_owns: bool = False  # the approver holds the owner grant on every live lead
    store_problem: str | None = None  # the store could not be read or saved
    github_problem: str | None = None  # GitHub could not be read, or gave no head
    alias_problem: str | None = None  # GitHub names another repository
    outside_policy: bool = False  # not a repository the ae-merge policy covers: never read
    pull_state: str | None = None  # GitHub's ``open``, ``closed`` or ``merged``; None unread
    away_head_ok: bool = False
    withdrawn: dict[str, Any] | None = None  # the look approval this read voided, if any
    # The owner's "Merge for me" yes (2026-12-11): the stored one, if younger than YES_KEEP_S.
    yes: dict[str, Any] | None = None
    yes_owner_owns: bool = False  # its by_user holds the owner grant on every live lead
    yes_events_ok: bool = False  # GitHub shows no force-push, close or reopen since the press
    yes_withdrawn: dict[str, Any] | None = None  # the yes this read voided, if any


def gate_read(
    state: GitModeState,
    store: Any,
    pr: str,
    pull_state: str | None,
    head: str | None = None,
    now: float | None = None,
    observed_at: float | None = None,
    merged_at: object = None,
    proof: LookProof | None = None,
    needs_look: bool = False,
    asked_at: float | None = None,
) -> Tracking:
    """The gate's read, from the store only (no chat is read): note the pull request's state,
    void a look approval of another *head* or a closed pull request, resolve the leads of the
    sessions recorded as tracking it and raise its floor to them, in one transaction (after the
    caller has read the pull request), so an owner's change cannot be undone by a read that
    started before it; *observed_at* is when that read was made (a cached read is older than
    a newer approval and never voids it), *proof* carries a look approval to *head* and
    *needs_look* voids a carried one (:func:`_void_stale`). A carried approval is answered only
    when the read was made since *asked_at*, when this request began, and since the carry: an
    older one could miss a label added meanwhile, so the approval is then kept but not answered.
    A pull request with no record has no leads and no floor. Blocking.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    stamp = time.time() if now is None else now
    yes_out: dict[str, dict[str, Any]] = {}
    with state.locked() as data:
        # The fresh read is noted first, so collection judges this floor by what GitHub just said.
        withdrawn = _void_stale(
            data, pr, head, pull_state, observed_at, yes_out, proof, needs_look
        )
        _note_state(data, pr, pull_state, stamp, store, merged_at)
        _collect(data, stamp)
        held = data["floors"].get(pr)
        leads: dict[str, str] = {}
        floor = None
        if held is not None:
            resolved = _resolve_all(data, held["trackers"], store)
            leads, created = _leads(data, pr, held["trackers"], resolved)
            floor = _merge_leads(data, pr, held, leads, created, stamp)
        approval = data["approvals"].get(pr)
        if approval is not None and "seen" in approval:
            if (
                observed_at is None
                or asked_at is None
                or observed_at < max(asked_at, approval["carried_at"])
            ):
                approval = None  # kept in the store, not answered
        yes = data["yeses"].get(pr)  # _collect dropped one past YES_KEEP_S
        return Tracking(
            leads=leads,
            floor=floor,
            floor_leads=dict(held["leads"]) if held else {},
            floor_seeds=sorted(_marks(held)) if held else [],
            head=head,
            approved_head=approval["head"] if approval else None,
            approved_by=approval["by_user"] if approval else None,
            withdrawn=withdrawn,
            yes=copy.deepcopy(yes) if yes else None,
            yes_withdrawn=yes_out.get(pr),
        )


def merged_record(state: GitModeState, pr: str) -> tuple[bool, str | None]:
    """``(merged, mode)`` from *pr*'s tombstone: whether it was noted as merged, and the mode
    it merged under (``None``: unknown). Blocking.

    :raises StoreError: The store cannot be read.
    """
    row = state.snapshot()["tombstones"].get(pr)
    if row is None or row["state"] != "merged":
        return False, None
    return True, row.get("mode")


#: Why a read answers ``ask``; ``None`` when it does not.
ASK_REASONS = ("mode", "alias", "store", "github", "untracked")


def gate_answer(pr: str, found: Tracking) -> dict[str, Any]:
    """The answer of ``GET /v1/ae/git-mode?pr=``: exactly ``pr``, ``mode``, ``reason``,
    ``ask_reason``, ``sessions``, ``head``, ``away``, ``look_approved`` and ``owner_yes``;
    ``mode`` is always one of :data:`MODES`.

    ``ask_reason`` names why the answer is ``ask`` (:data:`ASK_REASONS`: a chat's mode or the
    floor, a repository alias, the store, GitHub unread or with no head, no record of the pull
    request) and is ``None`` for ``ready`` or ``main``. ``look_approved`` is true only when an
    approval is stored for exactly ``head``, its approver holds the owner grant on every live
    lead (:attr:`Tracking.approver_owns`) and ``ask_reason`` is ``mode`` or ``None``: an
    approval never answers any other ask. ``away`` is true when Away is on, the master chat's
    merge check passed this head in the current window and the mode already allows a merge; it
    never changes ``mode`` (an agent can forge the merge check's caller, so Away cannot widen
    an Ask chat).

    ``owner_yes`` (2026-12-11) is true only when the owner's "Merge for me" yes is stored for
    exactly ``head`` (younger than :data:`YES_KEEP_S`), its ``by_user`` holds the owner grant on
    every live lead (:attr:`Tracking.yes_owner_owns`), GitHub shows no force-push, close or
    reopen since the press (:attr:`Tracking.yes_events_ok`), and ``ask_reason`` is ``mode`` or
    ``None``. It never changes ``mode``: ``ae-merge`` reads it and lets it clear only the Ask
    mode stop; every other gate still applies.

    Order: GitHub naming another repository asks; an unreadable store asks; GitHub unread or
    with no head asks; no record (no tracker lead and no floor lead) asks; else the stricter of
    the current tracker leads' strictest mode and the floor.
    """
    leads = sorted(found.leads)
    approved = (
        found.store_problem is None
        and found.head is not None
        and found.approved_head == found.head
        and found.approver_owns
    )
    yes = found.yes or {}
    said_yes = (
        found.store_problem is None
        and found.head is not None
        and yes.get("head") == found.head
        and found.yes_owner_owns
        and found.yes_events_ok
    )

    def answer(mode: str, reason: str, ask_reason: str | None = None) -> dict[str, Any]:
        return {
            "pr": pr,
            "mode": mode,
            "reason": reason,
            "ask_reason": ask_reason,
            "sessions": leads,
            "head": found.head,
            "away": found.away_head_ok and mode != "ask" and ask_reason is None,
            "look_approved": approved and ask_reason in (None, "mode"),
            "owner_yes": said_yes and ask_reason in (None, "mode"),
        }

    if found.outside_policy:
        return answer(
            "ask",
            "This pull request's repository is not in the ae-merge policy, so the server keeps "
            "no record of it and asks the owner.",
            "untracked",
        )
    if found.alias_problem:
        return answer("ask", found.alias_problem, "alias")
    if found.store_problem:
        return answer("ask", found.store_problem, "store")
    if found.github_problem or found.head is None:
        return answer(
            "ask",
            found.github_problem or "GitHub gave no head for this pull request, so it asks.",
            "github",
        )
    today = strictest(found.leads.values())
    if today is None and found.floor is None:
        # A merge drops the record (2026-12-31): say why there is none, same answer.
        reason = {
            "merged": "This pull request is already merged, so there is nothing to merge.",
            "closed": "This pull request is closed, so there is nothing to merge.",
        }.get(
            found.pull_state or "",
            "No chat is recorded as tracking this pull request, so it asks the owner.",
        )
        return answer("ask", reason, "untracked")
    mode = strictest(m for m in (today, found.floor) if m) or "ask"  # never another value
    why = "mode" if mode == "ask" else None
    if today is None:
        return answer(
            mode,
            f"{LABELS[mode]}: no chat tracks it now, and a chat that tracked it before is set "
            "to that.",
            why,
        )
    own_asks = {lead for lead, held in found.floor_leads.items() if held == "ask"}
    if mode == "ask" and mode != today and own_asks and own_asks <= set(found.leads):
        # The ask comes only from today's own leads' floor entries (2026-12-14).
        whose = "this chat's" if len(own_asks) == 1 else "these chats'"
        if own_asks <= set(found.floor_seeds):
            return answer(
                mode,
                f"{LABELS[mode]}: {whose} own first record of this pull request starts at Ask "
                "(attached before it was confirmed as its creator); it lifts once the server "
                "confirms the chat opened it from a branch it claimed, or when the owner sets "
                "the chat's Git mode.",
                why,
            )
        return answer(
            mode,
            f"{LABELS[mode]}: {whose} own earlier record of it is at Ask, and only the owner "
            "setting the chat's Git mode lowers it.",
            why,
        )
    if mode != today:
        return answer(
            mode,
            f"{LABELS[mode]}: a chat that tracked it before is set to that, and moving a pull "
            "request between chats never lowers its mode.",
            why,
        )
    count = len(leads)
    which = "the chat that tracks it" if count == 1 else f"the strictest of {count} chats"
    return answer(mode, f"{LABELS[mode]}, from {which}.", why)


# ---------------------------------------------------------------------------
# The one-time default for existing chats


def _every_session(store: Any) -> list[Any]:
    """Every top-level (``kind="default"``) session, archived included, with no cap."""
    rows: list[Any] = []
    after: str | None = None
    while True:
        page = store.list_conversations(
            limit=200,
            after=after,
            kind="default",
            include_archived=True,
            order="desc",
            sort_by="created_at",
        )
        rows.extend(page.data)
        if not page.has_more or not page.last_id:
            return rows
        after = page.last_id


def migrate_defaults(state: GitModeState, store: Any, now: float | None = None) -> int | None:
    """Once (:data:`MIGRATION`): every chat that exists now keeps Merge when ready. A family
    child whose ``ae.orch`` names a valid lead gets that lead recorded as its parent; every
    other session with no row gets a ``ready`` row. With a file, a marker file beside it also
    stops a re-run if the store file alone is lost (a re-run would widen chats set to Ask).
    Answers how many rows were written, ``None`` when it had already run or the store is memory
    only (refused and logged: memory is empty at every start, so it would widen every chat set
    to Ask on each restart). Blocking.

    :raises StoreError: The store cannot be read or the change cannot be saved.
    """
    from omnigent.server.ae_family_prompts import valid_lead_id

    if state.path is None:
        _logger.error(
            "git mode: the store is memory only (%s is empty), so the one-time Merge when ready "
            "default for existing chats was NOT run; every chat reads Ask until a file store is "
            "set and the server restarts",
            STATE_FILE_ENV,
        )
        return None
    stamp = time.time() if now is None else now
    marker = state.path.with_name(state.path.name + ".migrated") if state.path else None
    with state.locked() as data:
        done = MIGRATION in data["migrations"] or (marker is not None and marker.exists())
        if done:
            data["migrations"].setdefault(MIGRATION, stamp)
        else:
            written = 0
            for conv in _every_session(store):
                if conv.id in data["modes"] or conv.id in data["parents"]:
                    continue
                lead = valid_lead_id(conv, store)
                if lead is not None and lead != conv.id:
                    data["parents"][conv.id] = lead
                else:
                    data["modes"][conv.id] = {
                        "mode": EXISTING_CHAT_MODE,
                        "at": stamp,
                        "by": MIGRATION,
                    }
                    written += 1
            data["migrations"][MIGRATION] = stamp
    if marker is not None and not marker.exists():
        try:
            marker.write_text(f"{MIGRATION} {stamp}\n", encoding="utf-8")
        except OSError:
            _logger.warning("git mode: could not write the migration marker %s", marker)
    return None if done else written


__all__ = [
    "ASK_REASONS",
    "CLAIM_KEEP_S",
    "DEFAULT_MODE",
    "EXISTING_CHAT_MODE",
    "LABELS",
    "MAX_CLAIMS",
    "MAX_FLOORS",
    "MERGE_FOR_ME_CARD",
    "MODES",
    "NUDGE_TEXTS",
    "RELATIONSHIPS",
    "STATE_FILE_ENV",
    "YES_KEEP_S",
    "FloorCapReached",
    "GitModeState",
    "Resolved",
    "StoreError",
    "StoreUnreadable",
    "StoreUnwritable",
    "Tracking",
    "approve_look",
    "bind_claim",
    "claim_key",
    "claims_of",
    "clear_lead",
    "floor_of",
    "gate_answer",
    "gate_read",
    "holders_of",
    "label_chain",
    "leads_in",
    "link_handoff",
    "look_policy",
    "merged_record",
    "migrate_defaults",
    "notice_line",
    "observe",
    "policy_covers",
    "policy_repos",
    "put_claim",
    "record_child",
    "record_scan",
    "record_sweep",
    "record_tracking",
    "reset_shared",
    "resolve",
    "resolve_in",
    "say_yes",
    "set_mode",
    "set_tracker",
    "shared_state",
    "state_path",
    "stored_chain",
    "strictest",
    "sweep_due",
    "take_back",
    "unlink_handoff",
    "unseeded",
    "validate",
    "void_yes",
    "yes_of",
    "yeses_of_sessions",
]
