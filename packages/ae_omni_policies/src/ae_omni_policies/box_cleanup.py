"""The box-side cleanups behind the Box health card's buttons (2026-10-29).

Why: on 2026-10-28 the box's ``/tmp`` ran out of inodes because nothing aged Claude Code's
per-session temp folders or the test leftovers at the top of ``/tmp``. PR 1 shows the
bloat; this module removes it when a box admin presses a button, with the same two-day
rule the box's tmpfiles rule applies (``ae-claude-tmp-guard`` protects live sessions).

Four actions, run as the relay's own user (never root) on the relay's own files:

- ``claude_scratch``: ``<root>/<project>/<session uuid>`` folders under the Claude temp
  roots whose newest mtime is older than the stale age;
- ``tmp_litter``: top-level ``/tmp`` entries whose names match a fixed allowlist;
- ``review_checkouts``: ``/tmp/<name>-review.<id>`` clones with no uncommitted changes;
- ``docker_prune``: dangling images and build cache older than the stale age.

Every action makes the checks in :func:`preflight`, :func:`check_root` and
:func:`Remover.remove`: no root, no symlink-unsafe ``rmtree``, a root that is a real
folder, direct children found with ``os.scandir`` (never joined from outside names),
no symlink, an owner that is this user, the whole tree proven old, an inode that has
not changed, no process working inside, no git worktree, and a non-blocking ``flock``
that the temp guard's lock on a live session folder makes fail.

Privacy: this module names no folder, project, session or file in what it returns.
It returns counts, sizes, name-pattern groups and fixed reason words only; names stay
in its memory.

Container items are cleaned by the relay (``box_health_relay.container_clean``), which
holds the fixed ``docker exec`` templates.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import itertools
import json
import logging
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from ae_omni_policies import box_health_scan
from ae_omni_policies.box_health import SKIP_REASONS
from ae_omni_policies.tmp_litter_extra import (
    ENV_NAME,
    SUFFIX6_TIGHT,
    TEMPFILE8,
    host_env_value,
)

_logger = logging.getLogger("ae_omni_policies.box_cleanup")

Action = Literal["claude_scratch", "tmp_litter", "review_checkouts", "docker_prune"]
ACTIONS: tuple[Action, ...] = ("claude_scratch", "tmp_litter", "review_checkouts", "docker_prune")

# Each run stops after this many top-level items or seconds and says ``partial``.
MAX_ITEMS = 5000
MAX_SECONDS = 120.0
GIT_TIMEOUT_S = 10
DOCKER_TIMEOUT_S = 300

PROJECT_RE = re.compile(r"^-[A-Za-z0-9._-]{1,200}$")
SESSION_RE = box_health_scan.UUID_RE
REVIEW_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}-review\.[A-Za-z0-9]{6,}$")

# The only top-level /tmp names tmp_litter may remove (2026-10-29, tightened to the shapes
# the box really has: mktemp's six-character suffix, never a looser tail). The group is the
# label the card already shows.
#
# Names are a heuristic, not proof. The backstop is that /tmp on the box is a RAM tmpfs wiped
# at every boot, and systemd's tmp.conf (``q /tmp 1777 root root 10d``) already removes any
# entry unread for 10 days regardless of name, so this sweep only shortens that to two days
# for these shapes. Still, a pattern must never match a name a person would choose: the
# six-character groups need a digit anywhere in the six, or a capital letter in positions 2 to
# 6 (a capital in position 1 alone does not count, so media-Photos is kept), and tmp* needs a
# digit (2026-11-05).
#
# 2026-11-25: 11 more shapes, from the ~11,000 old entries the card counted as "other" (tool
# scratch folders: lightsync, chrome-glob and the like). Their prefixes are generic
# words a person could also pick, so their random part must also look random: it must switch
# character class (lowercase, capital, digit; for the eight-character tempfile shape, letter and
# non-letter) at least three times (``_mixed``). That refuses names a person types, in any case:
# take01, Take01, Run001, Bob202, HTTPS1, 2026Q4, 202611, backup01, release1. Real random
# suffixes pass about 72 percent of the time (six characters) and 59 percent (eight); the rest
# are left to the Fix chat and systemd's 10-day rule, the price of never matching a typed name.
# Not added: org.chromium.Chromium.*, whose folders look idle while a live browser still owns the
# socket in them, and which ``prove_tree`` cannot tell apart from a dead one. The sweep timer
# shares this table, so these shapes are also removed unattended every six hours; the first sweep
# after deploy clears the backlog, up to MAX_ITEMS per run.
#
# 2026-12-29: prefixes that belong to one box's own tools are not listed here; the box names
# them in AE_TMP_LITTER_EXTRA (tmp_litter_extra.py), and they follow the built-ins.
_SUFFIX6 = r"(?=[A-Za-z0-9]{0,5}[0-9]|[A-Za-z0-9][A-Za-z0-9]{0,4}[A-Z])[A-Za-z0-9]{6}"
MIXED_MIN_SWITCHES = 3


def _char_class(char: str, *, eight: bool) -> str:
    if eight:
        return "letter" if char.isalpha() else "other"
    return "lower" if char.islower() else "upper" if char.isupper() else "digit"


def _mixed(rand: str) -> bool:
    """Whether a random part switches character class often enough to be machine-made."""
    eight = len(rand) == 8
    kinds = [_char_class(c, eight=eight) for c in rand]
    return sum(a != b for a, b in itertools.pairwise(kinds)) >= MIXED_MIN_SWITCHES


_BUILTIN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("sec-appr-*", re.compile(rf"^sec-appr-{_SUFFIX6}$")),
    ("sec-push-*", re.compile(rf"^sec-push-(?:get-)?{_SUFFIX6}$")),
    ("sec-*", re.compile(rf"^sec-{_SUFFIX6}$")),
    ("media-*", re.compile(rf"^media-{_SUFFIX6}$")),
    ("dfs-*", re.compile(rf"^dfs-{_SUFFIX6}$")),
    ("plex-*", re.compile(rf"^plex-{_SUFFIX6}$")),
    ("tmp*", re.compile(r"^tmp(?=[a-z0-9_]{0,7}[0-9])[a-z0-9_]{8}$")),
    ("omnigent-codex-skills-*", re.compile(rf"^omnigent-codex-skills-{_SUFFIX6}$")),
    ("omnigent-osenv-*", re.compile(rf"^omnigent-osenv-{_SUFFIX6}$")),
    ("omnigent-navigation-test-*", re.compile(rf"^omnigent-navigation-test-{SUFFIX6_TIGHT}\Z")),
    ("desk-reviewed-*", re.compile(rf"^desk-reviewed-{SUFFIX6_TIGHT}\Z")),
    ("omnigent-update-test-*", re.compile(rf"^omnigent-update-test-{SUFFIX6_TIGHT}\Z")),
    ("chrome-glob-*", re.compile(rf"^chrome-glob-{SUFFIX6_TIGHT}\Z")),
    ("lightsync-*", re.compile(rf"^lightsync-{SUFFIX6_TIGHT}\Z")),
    ("rotation-test-*", re.compile(rf"^rotation-test-{SUFFIX6_TIGHT}\Z")),
    ("omnigent-pytest-*", re.compile(rf"^omnigent-pytest-{TEMPFILE8}\Z")),
    ("wdbg-prof-*", re.compile(r"^wdbg-prof-[0-9a-f]{8,16}\Z")),
    ("uv-setuptools-*.lock", re.compile(r"^uv-setuptools-[0-9a-f]{16}\.lock\Z")),
    ("uv-*.lock", re.compile(r"^uv-[0-9a-f]{16}\.lock\Z")),
    ("pi-usage-*.json", re.compile(r"^pi-usage-[0-9]{1,10}\.json\Z")),
    ("dotnet-diagnostic-*", re.compile(r"^dotnet-diagnostic-(?P<pid>[0-9]{1,10})-[0-9]+-socket$")),
    (
        "clr-debug-pipe-*",
        re.compile(r"^clr-debug-pipe-(?P<pid>[0-9]{1,10})-[0-9]+-(?:in|out)$"),
    ),
)


def litter_patterns() -> tuple[tuple[str, re.Pattern[str]], ...]:
    """The built-in shapes, then the box's own (``AE_TMP_LITTER_EXTRA``)."""
    extras = box_health_scan.box_extras()
    return _BUILTIN_PATTERNS + tuple((extra.label, extra.cleanup) for extra in extras)


LITTER_PATTERNS = litter_patterns()


def litter_group(name: str) -> tuple[str, re.Match[str]] | None:
    """The allowlisted group a top-level /tmp name belongs to; ``None`` when it matches none."""
    for group, pattern in LITTER_PATTERNS:
        if hit := pattern.match(name):
            if "rand" in hit.groupdict() and not _mixed(hit.group("rand")):
                return None
            return group, hit
    return None


class Refused(Exception):
    """The run cannot start; the message is a fixed phrase safe to post."""


@dataclass
class Candidate:
    """One thing the run may remove, as the scan saw it."""

    path: str
    dev: int
    ino: int
    is_dir: bool
    group: str = ""
    files: int = 1
    bytes: int = 0
    cutoff: float = 0.0
    """The age line the tree was proven against; proven again just before removal."""
    top_git: bool = False
    """The one ``.git`` allowed is the top-level folder (a review checkout)."""
    newest: float = 0.0
    """The newest mtime the scan proved for the item; the cap on a confirmed count keeps
    the oldest items first."""
    parent_dev: int = 0
    parent_ino: int = 0
    session_dev: int = 0
    session_ino: int = 0
    """For a scratch item: the ``scratchpad`` folder it sits in and the chat folder above it.
    The Remover opens both without following a link and refuses the item when either is no
    longer the planned one."""


@dataclass
class Plan:
    """What a run would remove now. Counts only leave this module."""

    candidates: list[Candidate] = field(default_factory=list)
    skipped: Counter[str] = field(default_factory=Counter)
    partial: bool = False
    item_skipped: Counter[str] = field(default_factory=Counter)
    items: list[Candidate] = field(default_factory=list)
    """Old top-level ``scratchpad`` entries of chat folders that are kept whole. Counted apart:
    never in :attr:`count`, :attr:`files` or :attr:`bytes`, and never cut by ``cap``."""

    @property
    def item_count(self) -> int:
        return len(self.items)

    @property
    def item_bytes(self) -> int:
        return sum(c.bytes for c in self.items)

    @property
    def count(self) -> int:
        return len(self.candidates)

    @property
    def files(self) -> int:
        return sum(c.files for c in self.candidates)

    @property
    def bytes(self) -> int:
        return sum(c.bytes for c in self.candidates)

    def order(self) -> None:
        """Oldest first by proven newest mtime, ties by path, so every limit that follows
        (the item clock, the confirmed count) keeps the same, oldest items."""
        self.candidates.sort(key=lambda c: (c.newest, c.path))
        self.items.sort(key=lambda c: (c.newest, c.path))

    def cap(self, expected: int | None) -> None:
        """Keep only the *expected* oldest candidates; the rest stay for a later run and
        are counted under ``over_confirmed``. A plan no larger than *expected*, or no
        *expected*, is only put in order."""
        self.order()
        if expected is None or len(self.candidates) <= expected:
            return
        self.skipped["over_confirmed"] += len(self.candidates) - max(expected, 0)
        del self.candidates[max(expected, 0) :]

    def groups(self) -> dict[str, int]:
        out: Counter[str] = Counter()
        for c in self.candidates:
            if c.group:
                out[c.group] += 1
        return dict(out)


@dataclass
class Outcome:
    """What a run did."""

    removed: int = 0
    bytes_freed: int = 0
    skipped: Counter[str] = field(default_factory=Counter)
    removed_groups: Counter[str] = field(default_factory=Counter)
    errors: list[str] = field(default_factory=list)
    partial: bool = False
    removed_items: int = 0
    bytes_items: int = 0
    """Scratch items removed and their size; never part of ``removed`` or ``bytes_freed``."""

    def error(self, exc: OSError) -> None:
        code = errno.errorcode.get(exc.errno or 0, "EIO")
        if code not in self.errors and len(self.errors) < 20:
            self.errors.append(code)


def preflight(*, geteuid: Callable[[], int] = os.geteuid) -> None:
    """The checks every action makes before it touches anything.

    :raises Refused: Running as root, or a platform whose ``rmtree`` can be raced through a
        symlink.
    """
    if geteuid() == 0:
        raise Refused("the cleanup refuses to run as root")
    if not shutil.rmtree.avoids_symlink_attacks:
        raise Refused("this platform's rmtree is not safe against symlink races")


def check_root(root: str) -> bool:
    """Whether *root* is an absolute path to a real folder (not a link) that resolves to itself."""
    if not os.path.isabs(root):
        return False
    try:
        info = os.lstat(root)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and os.path.realpath(root) == root


def busy_targets(uid: int, proc: str = "/proc") -> list[str]:
    """Where *uid*'s processes work: each one's working folder and open files. Link targets
    only; nothing is read. A candidate is in use when one of these is inside it."""
    found: set[str] = set()
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return []
    me = str(os.getpid())
    for pid in pids:
        if pid == me:
            continue  # this run's own handles (the folder it has open to lock it)
        base = f"{proc}/{pid}"
        try:
            if os.stat(base).st_uid != uid:
                continue
            found.add(os.readlink(f"{base}/cwd"))
            for fd in os.listdir(f"{base}/fd"):
                with contextlib.suppress(OSError):
                    found.add(os.readlink(f"{base}/fd/{fd}"))
        except OSError:
            continue
    return sorted(found)


def in_use(path: str, targets: Sequence[str]) -> bool:
    prefix = path.rstrip("/") + "/"
    return any(t == path or t.startswith(prefix) for t in targets)


def pid_alive(pid: int, proc: str = "/proc") -> bool:
    return os.path.exists(f"{proc}/{pid}")


class Clock:
    """The run's item cap and seconds cap."""

    def __init__(
        self,
        max_items: int = MAX_ITEMS,
        max_seconds: float = MAX_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.items_left = max_items
        self._clock = clock
        self._deadline = clock() + max_seconds

    def spend(self) -> bool:
        if self.items_left <= 0 or self._clock() > self._deadline:
            return False
        self.items_left -= 1
        return True


def _owned(info: os.stat_result, uid: int) -> bool:
    return info.st_uid == uid


WALK_ENTRIES = 100_000
WALK_SECONDS = 10.0


@dataclass
class Proof:
    """What a walk of one candidate's tree showed."""

    newest: float = 0.0
    files: int = 0
    bytes: int = 0
    partial: bool = False
    foreign: bool = False
    git: bool = False
    crossdev: bool = False

    def reason(self, cutoff: float) -> str | None:
        """The fixed word for why the tree must be kept, or ``None`` when it is proven old,
        whole, ours, one filesystem and holds no git checkout."""
        if self.foreign:
            return "foreign"
        if self.git:
            return "git"
        if self.crossdev:
            return "mount"
        if self.partial:
            return "unproven"
        if self.newest >= cutoff:
            return "recent"
        return None


ITEM_GROUP = "scratch_items"
ITEM_DAYS_DEFAULT = 7.0
ITEM_DAYS_MIN = 2.0
SCRATCH_NAME = "scratchpad"
_VCS_NAMES = frozenset({".git", ".hg", ".svn"})
_BARE_REPO = frozenset({"HEAD", "objects", "refs"})


def _vcs_name(name: str) -> bool:
    return name in _VCS_NAMES or name.endswith(".git")


def item_days_for(item_days: float, stale_days: float) -> float:
    """The item age in days: *item_days* (the default when it is not a finite number above
    zero), never below the stale age or two days."""
    if not isinstance(item_days, (int, float)) or not math.isfinite(item_days) or item_days <= 0:
        item_days = ITEM_DAYS_DEFAULT
    return max(float(item_days), stale_days, ITEM_DAYS_MIN)


@dataclass
class ItemScan:
    """What one session walk found in its ``scratchpad`` folder: a proof per top-level entry."""

    dev: int = 0
    ino: int = 0
    proofs: dict[str, Proof] = field(default_factory=dict)
    symlinks: int = 0
    ok: bool = False
    """The scratchpad is a real folder, ours, on the session's filesystem."""


def _add(proof: Proof, info: os.stat_result, top_dev: int, uid: int, *, atime: bool) -> None:
    proof.files += 1
    is_dir = stat.S_ISDIR(info.st_mode)
    if is_dir or info.st_nlink <= 1:
        proof.bytes += info.st_blocks * 512  # a hard link's data lives on elsewhere
    proof.newest = max(proof.newest, info.st_mtime)
    if atime and not is_dir:
        # Folder atime is always fresh (the scans read folders); a file's shows a read.
        proof.newest = max(proof.newest, info.st_atime)
    if info.st_uid != uid:
        proof.foreign = True
    if info.st_dev != top_dev:
        proof.crossdev = True


def prove_tree(
    path: str,
    uid: int,
    *,
    top_git: bool = False,
    budget: box_health_scan.Budget | None = None,
    items: ItemScan | None = None,
) -> Proof:
    """Walk *path* (symlinks listed, never followed) and report its newest mtime, its size,
    and whether any entry belongs to another user, sits on another filesystem, or is a
    ``.git`` (below the top level when *top_git*). An unreadable folder or a cap hit makes
    the walk ``partial``: its age cannot be proven.

    With *items* the same walk also proves each top-level entry of ``<path>/scratchpad`` on
    its own (newest mtime or file atime, size, owner, filesystem, any VCS checkout), so the
    tree is never walked twice."""
    proof = Proof()
    budget = budget or box_health_scan.Budget(WALK_ENTRIES, WALK_SECONDS)
    try:
        top = os.lstat(path)
    except OSError:
        proof.partial = True
        return proof
    proof.newest = top.st_mtime
    proof.bytes = top.st_blocks * 512
    scratch = os.path.join(path, SCRATCH_NAME)
    if items is not None:
        try:
            sp = os.lstat(scratch)
        except OSError:
            sp = None
        if sp and stat.S_ISDIR(sp.st_mode) and sp.st_uid == uid and sp.st_dev == top.st_dev:
            items.ok, items.dev, items.ino = True, sp.st_dev, sp.st_ino
    # Frame: folder, depth, the item proof it belongs to, whether it is the scratchpad.
    stack: list[tuple[str, int, Proof | None, bool]] = [(path, 0, None, False)]
    while stack:
        here, depth, item, is_scratch = stack.pop()
        try:
            handle = os.scandir(here)
        except OSError:
            proof.partial = True
            if item is not None:
                item.partial = True
            elif is_scratch and items is not None:
                items.ok = False
            continue
        names: set[str] = set()
        with handle:
            for entry in handle:
                if not budget.spend():
                    proof.partial = True
                    return proof
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    proof.partial = True
                    if item is not None:
                        item.partial = True
                    continue
                sub = item
                if is_scratch and items is not None:
                    if stat.S_ISLNK(info.st_mode):
                        items.symlinks += 1
                    else:
                        sub = Proof(newest=info.st_mtime)
                        sub.git = _vcs_name(entry.name)
                        items.proofs[entry.name] = sub
                if item is not None or sub is not None:
                    names.add(entry.name)
                proof.files += 1
                proof.bytes += info.st_blocks * 512
                proof.newest = max(proof.newest, info.st_mtime)
                if info.st_uid != uid:
                    proof.foreign = True
                if entry.name == ".git" and not (top_git and depth == 0):
                    proof.git = True
                if sub is not None:
                    _add(sub, info, top.st_dev, uid, atime=True)
                    if item is not None and _vcs_name(entry.name):
                        sub.git = True
                if info.st_dev != top.st_dev:
                    proof.crossdev = True
                    continue
                if stat.S_ISDIR(info.st_mode):
                    stack.append(
                        (
                            entry.path,
                            depth + 1,
                            sub,
                            items is not None
                            and items.ok
                            and depth == 0
                            and entry.path == scratch,
                        )
                    )
        if item is not None and names >= _BARE_REPO:
            item.git = True
    return proof


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_MAX_FD_DEPTH = 200


def prove_item_fd(fd: int, name: str, uid: int, budget: box_health_scan.Budget) -> Proof:
    """Prove the folder open as *fd* (an item named *name*) the way an item is judged at
    planning: newest mtime or file atime, owner, filesystem, VCS names and bare-repo shape.
    Every step goes through descriptors opened without following links, never a path, so a
    rename after the open cannot make this prove one tree while the removal takes another."""
    proof = Proof()
    top = os.fstat(fd)
    proof.newest = top.st_mtime
    proof.bytes = top.st_blocks * 512
    proof.git = _vcs_name(name)

    def walk(dfd: int, depth: int) -> bool:
        """``False`` when the budget ran out (the proof is partial)."""
        try:
            handle = os.scandir(dfd)
        except OSError:
            proof.partial = True
            return True
        names: set[str] = set()
        with handle:
            for entry in handle:
                if not budget.spend():
                    proof.partial = True
                    return False
                names.add(entry.name)
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    proof.partial = True
                    continue
                _add(proof, info, top.st_dev, uid, atime=True)
                if _vcs_name(entry.name):
                    proof.git = True
                if info.st_dev != top.st_dev or not stat.S_ISDIR(info.st_mode):
                    continue
                if depth >= _MAX_FD_DEPTH:
                    proof.partial = True
                    continue
                try:
                    child = os.open(entry.name, _DIR_FLAGS, dir_fd=dfd)
                except OSError:
                    proof.partial = True
                    continue
                try:
                    if not walk(child, depth + 1):
                        return False
                finally:
                    os.close(child)
        if names >= _BARE_REPO:
            proof.git = True
        return True

    walk(fd, 0)
    return proof


def plan_claude_scratch(
    roots: Iterable[str],
    *,
    now: float,
    stale_days: float,
    uid: int,
    budget: box_health_scan.Budget,
    clock: Clock,
    locks: frozenset[tuple[int, int, int]] = frozenset(),
    live: frozenset[str] | set[str] = frozenset(),
    targets: Sequence[str] = (),
    group_max_entries: int = box_health_scan.GROUP_MAX_ENTRIES,
    item_days: float | None = None,
) -> Plan:
    """Session folders ``<root>/<project>/<session uuid>`` that are provably older than the
    stale age and not in use. Each session walks under its own share of *budget*
    (*group_max_entries*): one past its share is left alone (its age cannot be proven) and
    planning goes on with the next; only *budget* or *clock* running out ends planning.

    With *item_days* (see :func:`item_days_for` for the floor) a session kept only because it
    is ``recent`` or holds a ``git`` checkout also yields its old top-level ``scratchpad``
    entries as ``plan.items``, proven in the same walk."""
    plan = Plan()
    cutoff = now - stale_days * box_health_scan.DAY_S
    item_cutoff = (
        None
        if item_days is None
        else now - item_days_for(item_days, stale_days) * box_health_scan.DAY_S
    )
    for root in roots:
        if not check_root(root):
            plan.skipped["symlink"] += 1 if os.path.lexists(root) else 0
            continue
        try:
            projects = os.scandir(root)
        except OSError:
            continue
        with projects:
            for project in projects:
                if not PROJECT_RE.match(project.name):
                    continue
                try:
                    pinfo = project.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISLNK(pinfo.st_mode) or not stat.S_ISDIR(pinfo.st_mode):
                    plan.skipped["symlink"] += 1
                    continue
                if not _owned(pinfo, uid):
                    plan.skipped["foreign"] += 1
                    continue
                if _plan_sessions(
                    plan,
                    project.path,
                    cutoff,
                    uid,
                    budget,
                    clock,
                    locks,
                    live,
                    targets,
                    group_max_entries,
                    item_cutoff,
                ):
                    return plan
    return plan


def _plan_sessions(
    plan: Plan,
    project_path: str,
    cutoff: float,
    uid: int,
    budget: box_health_scan.Budget,
    clock: Clock,
    locks: frozenset[tuple[int, int, int]],
    live: frozenset[str] | set[str],
    targets: Sequence[str],
    group_max_entries: int,
    item_cutoff: float | None = None,
) -> bool:
    """Plan the sessions of one project. ``True`` when the whole plan must stop (the scan
    budget or the item clock ran out); a session over its own share only sets ``partial``."""
    try:
        sessions = os.scandir(project_path)
    except OSError:
        return False
    with sessions:
        for session in sessions:
            if not SESSION_RE.match(session.name):
                continue
            if not clock.spend():
                plan.partial = True
                return True
            try:
                info = session.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                plan.skipped["symlink"] += 1
                continue
            if not _owned(info, uid):
                plan.skipped["foreign"] += 1
                continue
            ident = (os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
            if session.path in live or ident in locks:
                plan.skipped["locked"] += 1
                continue
            share = budget.child(group_max_entries)
            scan = ItemScan()
            proof = prove_tree(
                session.path, uid, budget=share, items=scan if item_cutoff is not None else None
            )
            if budget.exhausted:
                plan.skipped["unproven"] += 1
                plan.partial = True
                return True
            if share.capped:
                plan.skipped["unproven"] += 1
                plan.partial = True
                continue
            if reason := proof.reason(cutoff):
                plan.skipped[reason] += 1
                if (
                    item_cutoff is not None
                    and reason in ("recent", "git")
                    and scan.ok
                    and not (proof.foreign or proof.crossdev or proof.partial)
                    and not in_use(session.path, targets)
                    and _plan_items(
                        plan, session.path, info, scan, uid, item_cutoff, clock, targets
                    )
                ):
                    return True
                continue
            if in_use(session.path, targets):
                plan.skipped["running"] += 1
                continue
            plan.candidates.append(
                Candidate(
                    path=session.path,
                    dev=info.st_dev,
                    ino=info.st_ino,
                    is_dir=True,
                    files=proof.files + 1,
                    bytes=proof.bytes,
                    cutoff=cutoff,
                    newest=proof.newest,
                )
            )
    return False


def _plan_items(
    plan: Plan,
    session_path: str,
    session: os.stat_result,
    scan: ItemScan,
    uid: int,
    item_cutoff: float,
    clock: Clock,
    targets: Sequence[str],
) -> bool:
    """Add the old, whole, ours, VCS-free top-level ``scratchpad`` entries of a kept session
    to ``plan.items``. ``True`` when the item clock ran out (planning must stop)."""
    plan.item_skipped["symlink"] += scan.symlinks
    scratch = os.path.join(session_path, SCRATCH_NAME)
    for name, proof in sorted(scan.proofs.items()):
        if proof.foreign:
            reason: str | None = "foreign"
        elif proof.git:
            reason = "git"
        elif proof.crossdev:
            reason = "mount"
        elif proof.partial:
            reason = "unproven"
        elif proof.newest >= item_cutoff:
            reason = "recent"
        else:
            reason = None
        if reason:
            plan.item_skipped[reason] += 1
            continue
        path = os.path.join(scratch, name)
        if in_use(path, targets):
            plan.item_skipped["running"] += 1
            continue
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISLNK(info.st_mode) or not _owned(info, uid):
            plan.item_skipped["changed"] += 1
            continue
        if not clock.spend():
            plan.partial = True
            return True
        plan.items.append(
            Candidate(
                path=path,
                dev=info.st_dev,
                ino=info.st_ino,
                is_dir=stat.S_ISDIR(info.st_mode),
                group=ITEM_GROUP,
                files=proof.files,
                bytes=proof.bytes,
                cutoff=item_cutoff,
                newest=proof.newest,
                parent_dev=scan.dev,
                parent_ino=scan.ino,
                session_dev=session.st_dev,
                session_ino=session.st_ino,
            )
        )
    return False


def plan_tmp_litter(
    root: str,
    *,
    now: float,
    stale_days: float,
    uid: int,
    clock: Clock,
    targets: Sequence[str] = (),
    alive: Callable[[int], bool] = pid_alive,
) -> Plan:
    """Top-level entries of *root* that match :data:`LITTER_PATTERNS`, owned by *uid* and
    older than the stale age. A folder's own mtime is not trusted: ``prove_tree`` walks the
    whole tree and keeps it when any file is newer; a debug socket or pipe whose process is
    still alive is kept."""
    plan = Plan()
    cutoff = now - stale_days * box_health_scan.DAY_S
    if not check_root(root):
        return plan
    try:
        handle = os.scandir(root)
    except OSError:
        return plan
    with handle:
        for entry in handle:
            hit = litter_group(entry.name)
            if hit is None:
                continue
            group, match = hit
            if not clock.spend():
                plan.partial = True
                break
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            mode = info.st_mode
            if stat.S_ISLNK(mode):
                plan.skipped["symlink"] += 1
                continue
            if not (is_dir := stat.S_ISDIR(mode)) and not any(
                f(mode) for f in (stat.S_ISREG, stat.S_ISSOCK, stat.S_ISFIFO)
            ):
                continue
            if not _owned(info, uid):
                plan.skipped["foreign"] += 1
                continue
            if info.st_mtime >= cutoff:
                plan.skipped["recent"] += 1
                continue
            if "pid" in match.groupdict() and alive(int(match.group("pid"))):
                plan.skipped["alive"] += 1
                continue
            files, size = 1, 0 if is_dir else info.st_blocks * 512
            if is_dir:
                proof = prove_tree(entry.path, uid)
                if reason := proof.reason(cutoff):
                    plan.skipped[reason] += 1
                    continue
                if in_use(entry.path, targets):
                    plan.skipped["running"] += 1
                    continue
                files, size = proof.files + 1, proof.bytes
            elif in_use(entry.path, targets):
                # An old lock or usage file a process still holds open: unlinking it would
                # let another process create a new inode and bypass the lock.
                plan.skipped["running"] += 1
                continue
            plan.candidates.append(
                Candidate(
                    path=entry.path,
                    dev=info.st_dev,
                    ino=info.st_ino,
                    is_dir=is_dir,
                    group=group,
                    files=files,
                    bytes=size,
                    cutoff=cutoff,
                    newest=proof.newest if is_dir else info.st_mtime,
                )
            )
    return plan


GitStatus = Callable[[str], int | None]
"""Whether a clone has uncommitted changes: 0 clean, 1 changes, ``None`` could not tell."""


def _git(path: str, *args: str) -> str | None:
    """Output of one read-only ``git -C path ...`` within the timeout; ``None`` when it
    failed or timed out (the caller then keeps the checkout)."""
    try:
        done = subprocess.run(
            ["git", "-C", path, *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_S,
            check=False,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def git_status_of(path: str) -> int | None:
    """0 only when nothing in the clone would be lost: no uncommitted change, no stash and
    no commit that is not on a remote. 1 when something would be; ``None`` when git could
    not tell (kept, like 1)."""
    for args in (
        ("status", "--porcelain", "--ignore-submodules"),
        ("stash", "list"),
        ("log", "--branches", "--not", "--remotes", "-n", "1", "--format=%H"),
    ):
        out = _git(path, *args)
        if out is None:
            return None
        if out.strip():
            return 1
    return 0


def plan_review_checkouts(
    root: str,
    *,
    now: float,
    stale_days: float,
    uid: int,
    clock: Clock,
    targets: Sequence[str] = (),
    status: GitStatus | None = None,
) -> Plan:
    """``<name>-review.<id>`` git clones at the top of *root*, owned by *uid*, older than the
    stale age. ``.git`` must be a folder. With *status* given, a clone with changes is kept
    (``changes``); without it (the offer) every such clone is counted, since the check
    runs git once per clone."""
    plan = Plan()
    cutoff = now - stale_days * box_health_scan.DAY_S
    if not check_root(root):
        return plan
    try:
        handle = os.scandir(root)
    except OSError:
        return plan
    with handle:
        for entry in handle:
            if not REVIEW_RE.match(entry.name):
                continue
            if not clock.spend():
                plan.partial = True
                break
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                plan.skipped["symlink"] += 1
                continue
            if not _owned(info, uid):
                plan.skipped["foreign"] += 1
                continue
            if info.st_mtime >= cutoff:
                plan.skipped["recent"] += 1
                continue
            try:
                git = os.lstat(os.path.join(entry.path, ".git"))
            except OSError:
                plan.skipped["git"] += 1
                continue
            if not stat.S_ISDIR(git.st_mode):
                plan.skipped["git"] += 1
                continue
            proof = prove_tree(entry.path, uid, top_git=True)
            if reason := proof.reason(cutoff):
                plan.skipped[reason] += 1
                continue
            if in_use(entry.path, targets):
                plan.skipped["running"] += 1
                continue
            if status is not None and status(entry.path) != 0:
                plan.skipped["changes"] += 1
                continue
            plan.candidates.append(
                Candidate(
                    path=entry.path,
                    dev=info.st_dev,
                    ino=info.st_ino,
                    is_dir=True,
                    files=proof.files + 1,
                    bytes=proof.bytes,
                    cutoff=cutoff,
                    top_git=True,
                    newest=proof.newest,
                )
            )
    return plan


class Remover:
    """Removes planned candidates, checking each again right before."""

    def __init__(
        self,
        roots: Sequence[str],
        uid: int,
        clock: Clock | None = None,
        *,
        status: GitStatus | None = None,
        proc: str = "/proc",
        walk_entries: int = WALK_ENTRIES,
    ) -> None:
        self._walk_entries = max(WALK_ENTRIES, walk_entries)
        self._roots = tuple(r.rstrip("/") for r in roots)
        self._uid = uid
        self._clock = clock or Clock()
        self._status = status
        self._proc = proc

    def _inside_root(self, path: str) -> bool:
        return any(path.startswith(root + "/") for root in self._roots)

    def _remove_item(self, candidate: Candidate, outcome: Outcome) -> bool:
        """Remove one scratchpad item of a kept chat. Everything runs from descriptors opened
        without following links: the chat folder (held under an exclusive lock, which the temp
        guard's shared lock on a live chat makes fail), the scratchpad inside it, then the item
        inside that. The age and VCS proof is taken from the item's own descriptor, so a rename
        after the open cannot make it prove one tree while the delete takes another."""
        path = candidate.path
        scratch_path = os.path.dirname(path)
        session_path = os.path.dirname(scratch_path)
        name = os.path.basename(path)
        session_fd = scratch_fd = item_fd = -1
        try:
            session_fd = os.open(session_path, _DIR_FLAGS)
            held = os.fstat(session_fd)
            if (held.st_dev, held.st_ino) != (candidate.session_dev, candidate.session_ino) or (
                not _owned(held, self._uid)
            ):
                outcome.skipped["changed"] += 1
                return False
            try:
                fcntl.flock(session_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                outcome.skipped["locked"] += 1
                return False
            targets = busy_targets(self._uid, self._proc)
            if in_use(session_path, targets):
                outcome.skipped["running"] += 1
                return False
            scratch_fd = os.open(SCRATCH_NAME, _DIR_FLAGS, dir_fd=session_fd)
            sheld = os.fstat(scratch_fd)
            if (sheld.st_dev, sheld.st_ino) != (candidate.parent_dev, candidate.parent_ino):
                outcome.skipped["changed"] += 1
                return False
            info = os.stat(name, dir_fd=scratch_fd, follow_symlinks=False)
            if (
                (info.st_dev, info.st_ino) != (candidate.dev, candidate.ino)
                or stat.S_ISLNK(info.st_mode)
                or not _owned(info, self._uid)
            ):
                outcome.skipped["changed"] += 1
                return False
            if in_use(path, targets):
                outcome.skipped["running"] += 1
                return False
            if not candidate.is_dir:
                if max(info.st_mtime, info.st_atime) >= candidate.cutoff:
                    outcome.skipped["recent"] += 1
                    return False
            else:
                item_fd = os.open(name, _DIR_FLAGS, dir_fd=scratch_fd)
                iheld = os.fstat(item_fd)
                if (iheld.st_dev, iheld.st_ino) != (candidate.dev, candidate.ino):
                    outcome.skipped["changed"] += 1
                    return False
                proof = prove_item_fd(
                    item_fd,
                    name,
                    self._uid,
                    box_health_scan.Budget(self._walk_entries, WALK_SECONDS),
                )
                if reason := self._item_reason(proof, candidate):
                    outcome.skipped[reason] += 1
                    return False
            # The scratchpad's name must still lead to the folder held open, or this proved
            # and would delete a tree that is no longer where the plan found it.
            now = os.lstat(scratch_path)
            if (now.st_dev, now.st_ino) != (sheld.st_dev, sheld.st_ino):
                outcome.skipped["changed"] += 1
                return False
            if not candidate.is_dir:
                os.unlink(name, dir_fd=scratch_fd)
                return True
            failures: list[OSError] = []
            shutil.rmtree(
                name,
                dir_fd=scratch_fd,
                onexc=lambda _fn, _p, exc: failures.append(exc),  # type: ignore[arg-type]
            )
            for exc in failures:
                if isinstance(exc, OSError):
                    outcome.error(exc)
            return not failures
        except FileNotFoundError:
            outcome.skipped["changed"] += 1
            return False
        except OSError as exc:
            outcome.error(exc)
            return False
        finally:
            for fd in (item_fd, scratch_fd, session_fd):
                if fd >= 0:
                    os.close(fd)

    @staticmethod
    def _item_reason(proof: Proof, candidate: Candidate) -> str | None:
        if proof.foreign:
            return "foreign"
        if proof.git:
            return "git"
        if proof.crossdev:
            return "mount"
        if proof.partial:
            return "unproven"
        return "recent" if proof.newest >= candidate.cutoff else None

    def remove(self, candidate: Candidate, outcome: Outcome) -> bool:
        """Remove *candidate*; ``True`` when it is gone. A reason word or an error code is
        added to *outcome* otherwise."""
        path = candidate.path
        if not self._inside_root(path):
            outcome.skipped["changed"] += 1
            return False
        if candidate.parent_ino:
            return self._remove_item(candidate, outcome)
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            outcome.skipped["changed"] += 1
            return False
        except OSError as exc:
            outcome.error(exc)
            return False
        if (
            (info.st_dev, info.st_ino) != (candidate.dev, candidate.ino)
            or stat.S_ISLNK(info.st_mode)
            or not _owned(info, self._uid)
        ):
            outcome.skipped["changed"] += 1
            return False
        if not candidate.is_dir:
            if info.st_mtime >= candidate.cutoff:
                outcome.skipped["recent"] += 1
                return False
            # Checked again by name against the parent's descriptor, then unlinked through it.
            # This narrows the window to a same-user rename between the check and the call;
            # other users cannot rename an entry in sticky /tmp.
            parent_fd = -1
            try:
                parent_fd = os.open(
                    os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                )
                now_info = os.stat(os.path.basename(path), dir_fd=parent_fd, follow_symlinks=False)
                if (now_info.st_dev, now_info.st_ino) != (candidate.dev, candidate.ino):
                    outcome.skipped["changed"] += 1
                    return False
                if in_use(path, busy_targets(self._uid, self._proc)):
                    outcome.skipped["running"] += 1
                    return False
                os.unlink(os.path.basename(path), dir_fd=parent_fd)
            except FileNotFoundError:
                outcome.skipped["changed"] += 1
                return False
            except OSError as exc:
                outcome.error(exc)
                return False
            finally:
                if parent_fd >= 0:
                    os.close(parent_fd)
            return True
        fd = -1
        try:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            held = os.fstat(fd)
            if (held.st_dev, held.st_ino) != (candidate.dev, candidate.ino):
                outcome.skipped["changed"] += 1
                return False
            try:
                # The temp guard holds a shared lock on every live session's folder, so an
                # exclusive try fails for a session that is running.
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                outcome.skipped["locked"] += 1
                return False
            # The tree is proven old again now, under the lock: a file written since the
            # scan (a nested edit does not move a folder's own mtime) keeps it.
            proof = prove_tree(
                path,
                self._uid,
                top_git=candidate.top_git,
                budget=box_health_scan.Budget(self._walk_entries, WALK_SECONDS),
            )
            if reason := proof.reason(candidate.cutoff):
                outcome.skipped[reason] += 1
                return False
            # Live use and, for a review checkout, the git checks are repeated now too: a
            # process may have started working here, or a change been made, since the plan.
            if in_use(path, busy_targets(self._uid, self._proc)):
                outcome.skipped["running"] += 1
                return False
            if candidate.top_git and self._status is not None and self._status(path) != 0:
                outcome.skipped["changes"] += 1
                return False
            failures: list[OSError] = []
            # Removed by name against the parent's descriptor opened without following links,
            # after a check that the name still points at the folder held open. This narrows
            # the window to a same-user rename between the check and the call; other users
            # cannot rename an entry in sticky /tmp.
            parent_fd = os.open(
                os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            )
            try:
                same = os.stat(os.path.basename(path), dir_fd=parent_fd, follow_symlinks=False)
                if (same.st_dev, same.st_ino) != (held.st_dev, held.st_ino):
                    outcome.skipped["changed"] += 1
                    return False
                shutil.rmtree(
                    os.path.basename(path),
                    dir_fd=parent_fd,
                    onexc=lambda _fn, _p, exc: failures.append(exc),  # type: ignore[arg-type]
                )
            finally:
                os.close(parent_fd)
            for exc in failures:
                if isinstance(exc, OSError):
                    outcome.error(exc)
            return not os.path.lexists(path)
        except OSError as exc:
            outcome.error(exc)
            return False
        finally:
            if fd >= 0:
                os.close(fd)


def run_plan(plan: Plan, remover: Remover, clock: Clock | None = None) -> Outcome:
    """Remove every candidate of *plan*, then fold the plan's skips into the outcome."""
    outcome = Outcome(skipped=Counter(plan.skipped), partial=plan.partial)
    clock = clock or Clock()
    for candidate in (*plan.candidates, *plan.items):
        if not clock.spend():
            outcome.partial = True
            break
        if remover.remove(candidate, outcome):
            if candidate.group == ITEM_GROUP:
                outcome.removed_items += 1
                outcome.bytes_items += candidate.bytes
                continue
            outcome.removed += 1
            outcome.bytes_freed += candidate.bytes
            if candidate.group:
                outcome.removed_groups[candidate.group] += 1
    return outcome


AE_GATE = "/usr/local/sbin/ae-gate"


def prune_docker(run: Callable[[Sequence[str], float], tuple[int, str]], hours: int) -> Outcome:
    """Dangling images and build cache older than *hours*; never volumes or containers.

    *run* runs an argument list (no shell) and gives (status, output)."""
    outcome = Outcome()
    until = f"until={max(1, int(hours))}h"
    # Root hardening: with the root-owned gate installed, its fixed prunes (dangling images and
    # build cache older than 168h) run. The age is fixed in the gate, so *hours* is ignored under
    # it. The direct calls are removed after the cutover.
    if os.access(AE_GATE, os.X_OK):
        argvs: tuple[tuple[str, ...], ...] = (
            ("sudo", "-n", AE_GATE, "prune-images"),
            ("sudo", "-n", AE_GATE, "prune-builder"),
        )
    else:
        argvs = (
            ("docker", "image", "prune", "-f", "--filter", until),
            ("docker", "builder", "prune", "-f", "--filter", until),
        )
    for argv in argvs:
        code, out = run(argv, DOCKER_TIMEOUT_S)
        if code != 0:
            outcome.errors.append("ETIMEDOUT" if code == 124 else "EIO")
            continue
        outcome.bytes_freed += parse_reclaimed(out)
        outcome.removed += 1
    return outcome


_UNITS = {"B": 1, "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4}


def parse_reclaimed(text: str) -> int:
    """``Total reclaimed space: 1.2GB`` as bytes (0 when absent)."""
    hit = re.search(r"Total reclaimed space:\s*([0-9.]+)\s*([kKMGT]?B)", text)
    if not hit:
        return 0
    try:
        return int(float(hit.group(1)) * _UNITS[hit.group(2).upper()])
    except (KeyError, ValueError):
        return 0


def run_argv(argv: Sequence[str], timeout: float) -> tuple[int, str]:
    try:
        done = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return 124, ""
    except OSError:
        return 127, ""
    return done.returncode, done.stdout


def host_run(
    action: Action,
    *,
    roots: Sequence[str],
    tmp: str,
    now: float,
    stale_days: float,
    max_entries: int,
    max_seconds: float,
    uid: int | None = None,
    docker_run: Callable[[Sequence[str], float], tuple[int, str]] = run_argv,
    git_status: GitStatus = git_status_of,
    geteuid: Callable[[], int] = os.geteuid,
    proc: str = "/proc",
    locks_path: str = "/proc/locks",
    expected: int | None = None,
    remove_seconds: float = MAX_SECONDS,
    group_max_entries: int = box_health_scan.GROUP_MAX_ENTRIES,
    item_days: float | None = None,
) -> Outcome:
    """One host-side action, start to finish.

    With *item_days* (the hourly auto-clean passes it; a button press never does, since the
    confirm text names folders only) ``claude_scratch`` also removes old scratchpad items of
    chats it keeps. They share the run's removal clock; what is left waits for the next run.

    With *expected* (the count the admin confirmed) a fresh plan holding more items than
    that removes only the *expected* oldest (ties by path) and counts the rest as
    ``over_confirmed``, so a run never removes more than was confirmed and an item that
    aged meanwhile waits for the next run.

    :raises Refused: When the preflight checks fail.
    """
    preflight(geteuid=geteuid)
    uid = os.getuid() if uid is None else uid
    clock = Clock(max_entries, max_seconds)  # planning only reads; removal has its own cap
    if action == "docker_prune":
        return prune_docker(docker_run, max(1, int(stale_days * 24)))
    targets = busy_targets(uid, proc)
    all_roots = [*roots, tmp]
    if action == "claude_scratch":
        live = box_health_scan.live_session_dirs(roots, uid, proc)
        plan = plan_claude_scratch(
            roots,
            now=now,
            stale_days=stale_days,
            uid=uid,
            budget=box_health_scan.Budget(max_entries, max_seconds),
            clock=clock,
            locks=box_health_scan.read_locks(locks_path),
            live=live,
            targets=targets,
            group_max_entries=group_max_entries,
            item_days=item_days,
        )
    elif action == "tmp_litter":
        plan = plan_tmp_litter(
            tmp, now=now, stale_days=stale_days, uid=uid, clock=clock, targets=targets
        )
    else:
        plan = plan_review_checkouts(
            tmp,
            now=now,
            stale_days=stale_days,
            uid=uid,
            clock=clock,
            targets=targets,
            status=git_status,
        )
    plan.cap(expected)
    remover = Remover(
        all_roots,
        uid,
        status=git_status if action == "review_checkouts" else None,
        proc=proc,
        walk_entries=group_max_entries,
    )
    return run_plan(plan, remover, Clock(MAX_ITEMS, remove_seconds))


def dry_run_counts(
    *,
    roots: Sequence[str],
    tmp: str,
    now: float,
    stale_days: float,
    max_entries: int,
    max_seconds: float,
    uid: int | None = None,
    proc: str = "/proc",
    locks_path: str = "/proc/locks",
    group_max_entries: int = box_health_scan.GROUP_MAX_ENTRIES,
    item_days: float | None = None,
) -> dict[str, dict[str, object]]:
    """What each host action would remove, as counts only. Deletes nothing. With *item_days*
    the old scratchpad items of kept chats are counted apart, under ``scratch_items``."""
    uid = os.getuid() if uid is None else uid
    clock = Clock(max_entries, max_seconds)
    targets = busy_targets(uid, proc)
    scratch = plan_claude_scratch(
        roots,
        now=now,
        stale_days=stale_days,
        uid=uid,
        budget=box_health_scan.Budget(max_entries, max_seconds),
        clock=clock,
        locks=box_health_scan.read_locks(locks_path),
        live=box_health_scan.live_session_dirs(roots, uid, proc),
        targets=targets,
        group_max_entries=group_max_entries,
        item_days=item_days,
    )
    litter = plan_tmp_litter(
        tmp,
        now=now,
        stale_days=stale_days,
        uid=uid,
        clock=Clock(max_entries, max_seconds),
        targets=targets,
    )
    reviews = plan_review_checkouts(
        tmp,
        now=now,
        stale_days=stale_days,
        uid=uid,
        clock=Clock(max_entries, max_seconds),
        targets=targets,
    )
    out: dict[str, dict[str, object]] = {}
    for name, plan in (
        ("claude_scratch", scratch),
        ("tmp_litter", litter),
        ("review_checkouts", reviews),
    ):
        out[name] = {
            "count": plan.count,
            "files": plan.files,
            "bytes": plan.bytes,
            "skipped": dict(plan.skipped),
            "partial": plan.partial,
        }
        if name == "tmp_litter":
            out[name]["groups"] = plan.groups()
    if item_days is not None:
        out[ITEM_GROUP] = {
            "count": scratch.item_count,
            "files": sum(c.files for c in scratch.items),
            "bytes": scratch.item_bytes,
            "skipped": dict(scratch.item_skipped),
            "partial": scratch.partial,
        }
    return out


def sweep(
    *,
    tmp: str = "/tmp",
    stale_days: float = 2,
    now: float | None = None,
    max_entries: int = MAX_ITEMS,
    max_seconds: float = MAX_SECONDS,
) -> Outcome:
    """The unattended sweep: ``tmp_litter`` only (the action is a literal, never an argument),
    with the age floored at two days. *tmp* is a keyword so tests run on a temp folder.

    :raises Refused: When the preflight checks fail, or *tmp* is missing or not a real folder.
    """
    if not check_root(tmp):
        raise Refused(
            "the temp folder is missing or not a real folder (a link, or not an absolute "
            "path); check that /tmp exists and is a plain directory"
        )
    return host_run(
        "tmp_litter",
        roots=[],
        tmp=tmp,
        now=time.time() if now is None else now,
        stale_days=max(2.0, stale_days),
        max_entries=max_entries,
        max_seconds=max_seconds,
        expected=None,
    )


SWEEP_LOG_NAME = "tmp-litter-sweep.jsonl"
"""The sweep log sits next to the relay's state file (``AE_BOX_HEALTH_STATE_FILE``), in the
user's state folder, so the unattended sweep and the relay of one user share it."""
SWEEP_LOG_KEEP = 50
"""Records kept; the oldest go first."""
_SWEEP_KEYS = ("at", "removed", "bytes", "skipped", "failed")


def sweep_log_path(state_file: Path) -> Path:
    """Where the sweep log lives for the relay settings' *state_file*."""
    return state_file.parent / SWEEP_LOG_NAME


def sweep_record(outcome: Outcome, now: float) -> dict[str, int | bool]:
    """One run as counts only: no file, folder or group name, and no error text."""
    return {
        "at": int(now),
        "removed": int(outcome.removed),
        "bytes": int(outcome.bytes_freed),
        "skipped": int(sum(outcome.skipped.values())),
        "failed": len(outcome.errors),
        "partial": bool(outcome.partial),
    }


def read_sweep_log(path: Path) -> list[dict[str, int | bool]]:
    """The records in *path*, oldest first; a missing, unreadable or damaged line is left out."""
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return []
    out: list[dict[str, int | bool]] = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        if not all(
            isinstance(row.get(k), int) and not isinstance(row.get(k), bool) and row[k] >= 0
            for k in _SWEEP_KEYS
        ):
            continue
        out.append({**{k: row[k] for k in _SWEEP_KEYS}, "partial": row.get("partial") is True})
    return out


def last_sweep(path: Path) -> dict[str, int | bool] | None:
    """The newest record, or ``None`` when there is none."""
    rows = read_sweep_log(path)
    return rows[-1] if rows else None


SWEEP_LOCK_WAIT_S = 2.0
"""The longest an append waits for another run's lock before it gives up."""


@contextlib.contextmanager
def _sweep_lock(path: Path) -> Iterator[bool]:
    """An exclusive ``flock`` on the empty sibling ``<log>.lock``, tried without blocking for at
    most :data:`SWEEP_LOCK_WAIT_S`. Yields ``False`` when it could not be taken."""
    handle = None
    held = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + SWEEP_LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = True
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES) or time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        yield held
    finally:
        if handle is not None:
            if held:
                with contextlib.suppress(OSError):
                    fcntl.flock(handle, fcntl.LOCK_UN)
            with contextlib.suppress(OSError):
                os.close(handle)


def append_sweep_record(path: Path, outcome: Outcome, now: float) -> bool:
    """Add one record and keep the last :data:`SWEEP_LOG_KEEP`, written whole to a temp file in
    the same folder and renamed over the log, all under a lock so overlapping runs do not lose
    a record. Never raises; ``False`` when it could not write (or the lock stayed taken), which
    must not change the sweep's result."""
    tmp = ""
    try:
        with _sweep_lock(path) as locked:
            if not locked:
                _logger.warning("sweep log not written (lock busy)")
                return False
            rows = [*read_sweep_log(path), sweep_record(outcome, now)][-SWEEP_LOG_KEEP:]
            fd, tmp = tempfile.mkstemp(prefix=".sweep-log-", dir=str(path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
            return True
    except Exception as exc:  # noqa: BLE001 (a log failure never reaches the sweep)
        _logger.warning("sweep log not written (%s)", exc.__class__.__name__)
        if tmp:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
        return False


def _load_box_shapes() -> None:
    """Take the box's own shapes from host.env when no unit put them in the environment, so a
    dry run typed in a shell or a Fix chat lists what the timer sweep would remove."""
    global LITTER_PATTERNS
    if ENV_NAME in os.environ or (value := host_env_value()) is None:
        return
    os.environ[ENV_NAME] = value
    box_health_scan.LITTER_GROUPS = box_health_scan.litter_groups()
    LITTER_PATTERNS = litter_patterns()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ae_omni_policies.box_cleanup",
        description=(
            "--dry-run prints what the box cleanups would remove now (counts only, deletes "
            "nothing). --sweep removes the old test leftovers at the top of /tmp, as the "
            "ae-tmp-litter-sweep timer does."
        ),
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--sweep", action="store_true")
    parser.add_argument(
        "--stale-days",
        type=float,
        default=2,
        help="age in days; --sweep never uses less than 2",
    )
    args = parser.parse_args(argv)
    _load_box_shapes()
    from ae_omni_policies import box_health_relay

    settings = box_health_relay.settings_from_env()
    if args.sweep:
        try:
            outcome = sweep(
                stale_days=args.stale_days,
                max_entries=settings.max_entries,
                max_seconds=settings.max_seconds,
            )
        except Refused as exc:
            sys.stderr.write(
                f"box_cleanup --sweep refused: {exc} (deploy/README.md, /tmp leftover sweep)\n"
            )
            return 2
        append_sweep_record(sweep_log_path(settings.state_file), outcome, time.time())
        errors = Counter(outcome.errors)
        json.dump(
            {
                "removed": outcome.removed,
                "bytes_freed": outcome.bytes_freed,
                "partial": outcome.partial,
                "skipped": dict(outcome.skipped),
                "groups": dict(outcome.removed_groups),
                "errors": dict(errors),
            },
            sys.stdout,
        )
        sys.stdout.write("\n")
        return 1 if outcome.errors and outcome.removed == 0 else 0
    home = str(Path.home())
    uid = os.getuid()
    roots = [
        box_health_relay._expand(t.replace("{uid}", str(uid)), home) for t in settings.claude_roots
    ]
    counts = dry_run_counts(
        roots=roots,
        tmp="/tmp",
        now=time.time(),
        stale_days=args.stale_days,
        max_entries=settings.max_entries,
        max_seconds=settings.max_seconds,
        group_max_entries=settings.group_max_entries,
    )
    json.dump(counts, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


__all__ = [
    "ACTIONS",
    "LITTER_PATTERNS",
    "SKIP_REASONS",
    "Candidate",
    "Clock",
    "Outcome",
    "Plan",
    "Refused",
    "Remover",
    "append_sweep_record",
    "check_root",
    "dry_run_counts",
    "host_run",
    "last_sweep",
    "litter_group",
    "plan_claude_scratch",
    "plan_review_checkouts",
    "plan_tmp_litter",
    "preflight",
    "prune_docker",
    "read_sweep_log",
    "run_plan",
    "sweep",
    "sweep_log_path",
    "sweep_record",
]

if __name__ == "__main__":
    raise SystemExit(main())
