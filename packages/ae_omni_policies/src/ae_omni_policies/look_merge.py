"""What a look card bound to a pull request says about its merge (2026-12-16).

Its stall rule and :func:`getting_ready` also serve a plain merge step (2026-12-22), whose own
rule is :func:`step_waits` (2026-12-24).

Three facts, all for the waiting list and none read by ``ae-merge``:

- **merging**: the owner's Merge for me yes (with the look) is in at the card's commit, so the
  card is listed but on no one, as a merge wait is (2026-12-14). It comes back on the owner when
  the merge stalls: the checks are done and the chat has been idle for :data:`STALL_S`, which is
  what a stop of the gate looks like from here (the gate answers the chat, never the server).
- **getting_ready**: the owner cannot act on the card yet (:func:`look_waits`, 2026-12-23): only
  their own Merge passes and GitHub would refuse it now, or the pull request is a draft. The
  card is listed but on no one until it can be pressed, or until it stalls.
- **own_press**: the first changed file the installed ``ae-merge`` policy always sends to the
  owner, yes or no. The card then offers the owner's own Merge instead of Merge for me. It
  covers the gate's file lists only (:func:`own_press_file`); any other stop shows as a stall.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ae_omni_policies import git_mode, prs

#: How long the checks must be done and the chat idle before a yes counts as stalled: long
#: enough for the chat to wake after the last check and run the gate.
STALL_S = 180.0
#: The same while checks still run (or, before a yes, one has failed or the pull request is a
#: draft, :func:`as_waited`): a check that never reports must not hide the card for the
#: yes's whole day. Longer than the slowest CI run seen on this box (about 90 minutes).
PENDING_STALL_S = 2 * 3600.0
MAX_STALLS = 512
#: How long a look card may wait for the first read of its commit's changed files, which say
#: whether only the owner's own Merge passes. Past it the card shows: a read that keeps failing
#: must not hide one that takes a yes.
FILES_READ_S = 60.0
#: How long after a push a merge step stays quiet whatever its checks say (2026-12-24). GitHub
#: lists a push's checks over about 25 s, so "2 of 2 passed" can come before the slow ones are
#: listed, and the held card can be a minute old.
SETTLE_S = 90.0

# card id -> (whether its checks were still running, when that idle spell was first seen, when
# it was last seen), monotonic
_idle_since: dict[str, tuple[bool, float, float]] = {}
# (card id, commit) -> when its files were first seen unread, monotonic
_unread_since: dict[tuple[str, str], float] = {}
# ``owner/repo#n`` -> (its head, "" while not read, when that head was first seen), monotonic
_head_since: dict[str, tuple[str, float]] = {}


@dataclass(frozen=True)
class AskGlobs:
    """The file globs of one repository's policy that always ask the owner."""

    paths: tuple[str, ...] = ()  # ask_paths: every checked path, case kept
    names: tuple[str, ...] = ()  # patch_series.ask_paths_ci: the pull request's own files
    inner: tuple[str, ...] = ()  # the paths inside added patches


def files_pending(card_id: str, sha: str, globs: AskGlobs | None) -> bool:
    """Whether the unread changed files of the look card *card_id* at *sha* may still hold one
    of *globs*: for :data:`FILES_READ_S` from the first ask, and never with no glob to match."""
    if globs is None or not (globs.paths or globs.names or globs.inner):
        return False
    now = time.monotonic()
    if len(_unread_since) >= MAX_STALLS and (card_id, sha) not in _unread_since:
        _unread_since.pop(next(iter(_unread_since)))
    return now - _unread_since.setdefault((card_id, sha), now) < FILES_READ_S


def _strings(value: Any) -> tuple[str, ...]:
    return tuple(g for g in value if isinstance(g, str)) if isinstance(value, list) else ()


def ask_globs(repo: str) -> AskGlobs | None:
    """*repo*'s globs from the installed policy; ``None`` when it lists no such repository or
    cannot be read (the card then says nothing about the owner's own press)."""
    entry = (git_mode._policy_doc() or {}).get(repo.lower())
    if not isinstance(entry, Mapping):
        return None
    series = entry.get("patch_series")
    series = series if isinstance(series, Mapping) else None
    paths = _strings(entry.get("ask_paths"))
    names = _strings(series.get("ask_paths_ci")) if series else ()
    inner = paths + _strings(series.get("inner_ask_paths")) + names if series else ()
    # The gate's twin: ``**/*word*`` also matches a folder of that name inside a patch.
    twins = tuple(g + "/**" for g in inner if g.startswith("**/*") and g.endswith("*"))
    return AskGlobs(paths, names, inner + twins)


def _first(globs: Iterable[str], paths: Iterable[str], *, any_case: bool) -> str | None:
    flags = re.IGNORECASE if any_case else 0
    regexes = [re.compile(prs.glob_regex(glob).pattern, flags) for glob in globs]
    return next((p for p in paths if any(r.fullmatch(p) for r in regexes)), None)


def own_press_file(globs: AskGlobs, own: Iterable[str], inner: Iterable[str]) -> str | None:
    """The first changed path the gate's file lists always ask the owner about: *own* are the
    pull request's own files, *inner* the upstream paths inside the patches it adds."""
    own, inner = list(own), list(inner)
    return (
        _first(globs.paths, own + inner, any_case=False)
        or _first(globs.names, own, any_case=True)
        or _first(globs.inner, inner, any_case=True)
    )


def yes_covers(bound: Mapping[str, Any], yes: Mapping[str, Any] | None, look: str | None) -> bool:
    """Whether the stored *yes* is for the commit *bound* names, and its look is approved too
    (*look* is the approved head): a yes without the look still waits on the owner."""
    sha = str(bound.get("sha") or "").lower()
    return bool(
        sha
        and yes is not None
        and str(yes.get("head") or "").lower() == sha
        and (look or "").lower() == sha
    )


def getting_ready(pull: Mapping[str, Any] | None) -> bool:
    """Whether a merge wait on *pull* (the held card) is not worth the owner's press yet
    (2026-12-22): an open pull request that is a draft or has a check that has not passed.
    ``False`` when the head or the checks are not read, or there are no checks: it then stays
    the owner's, never hidden by mistake."""
    pull = pull or {}
    ci = pull.get("ci") or {}
    passed, total = ci.get("passing"), ci.get("total")
    if pull.get("state") != "open" or not pull.get("head_sha") or ci.get("state") == "unknown":
        return False
    if not isinstance(passed, int) or not isinstance(total, int) or total < 1:
        return False
    return passed < total or pull.get("draft") is True


def look_waits(pull: Mapping[str, Any] | None, own_press: bool) -> bool:
    """Whether a look card on *pull* (the held card) has no button the owner can use yet
    (2026-12-23). A draft takes neither a yes nor a merge. With *own_press* the card offers only
    the owner's own Merge, which stays off while the pull request is :func:`getting_ready` or
    GitHub says it cannot merge. A "Looks good, merge for me" works before the checks pass, so
    that card is not one of these. ``False`` when it cannot be told, but for a pull request read
    before whose new head's checks are still to be read: the card must not blink up at a push."""
    pull = pull or {}
    if pull.get("state") != "open" or not pull.get("head_sha"):
        return False
    if pull.get("draft") is True:
        return True
    if not own_press:
        return False
    return _pushed(pull) or getting_ready(pull) or merge_refused(pull) is not None


def _pushed(pull: Mapping[str, Any]) -> bool:
    """Whether *pull* was read before a push and its new head's checks are still to be read:
    :func:`prs.held_card` drops the older head's."""
    return "ci" not in pull and "merge" in pull


def _settling(name: str, pull: Mapping[str, Any]) -> bool:
    """Whether the head of *name* (``owner/repo#n``) was first seen under :data:`SETTLE_S` ago,
    or the pull request is not read yet for less than that. GitHub's own time of its last change
    ends it early, so a merge that was ready before a restart, or before anyone looked, does not
    wait. A head that cannot be read for a moment keeps the time of the last one."""
    now = time.monotonic()
    head = str(pull.get("head_sha") or "").lower()
    was, since = _head_since.pop(name, (head, now))
    if head and head != was:
        was, since = head, now
    if len(_head_since) >= MAX_STALLS:
        _head_since.pop(next(iter(_head_since)))
    _head_since[name] = (was, since)
    try:
        changed = datetime.fromisoformat(str(pull.get("updated_at"))).timestamp()
    except ValueError:
        changed = None
    if changed is not None and time.time() - changed >= SETTLE_S and not _pushed(pull):
        return False
    return now - since < SETTLE_S


def step_waits(
    name: str, pull: Mapping[str, Any] | None, review_awaited: Callable[[], bool]
) -> bool:
    """Whether a merge step on *name* (``owner/repo#n``; *pull* is the held card) cannot merge on
    a press yet, so it is on no one (2026-12-24): a draft, a head whose checks are not read, a
    head just pushed (:func:`_settling`), a check that has not passed, or a review still to be
    recorded for the head (*review_awaited*, asked last since it may read GitHub), or a conflict or
    an old base, which the chat puts right. A block by branch protection may want the owner, so it
    stays theirs. A pull request never read, or checks whose read failed, are the owner's once the
    settling time is over, never hidden by mistake."""
    pull = pull or {}
    if pull.get("state") not in (None, "open"):
        return False
    settling = _settling(name, pull)  # first: a draft's time counts too
    if settling or pull.get("draft") is True or _pushed(pull) or getting_ready(pull):
        return True
    if (pull.get("mergeable") or {}).get("state") in ("conflicted", "behind"):
        return True
    ci = pull.get("ci") or {}
    if ci.get("state") == "unknown" or not isinstance(ci.get("total"), int):
        return False
    return review_awaited()


def merge_refused(pull: Mapping[str, Any]) -> str | None:
    """Why GitHub would refuse a merge of *pull* now, as its card says it; ``None`` when it would
    not, or while its checks or its mergeability are still being read."""
    merge, able = pull.get("merge") or {}, pull.get("mergeable") or {}
    if merge.get("allowed") is not False or able.get("state") in (None, "checking"):
        return None
    if ((pull.get("ci") or {}).get("state")) in (None, "unknown"):
        return None
    return str(merge.get("reason") or "") or None


def as_waited(pull: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """*pull* as :func:`stalled` reads it for a merge nobody has said yes to: no one can press on
    a draft or past a failed check, and both are the chat's to put right, so its checks being
    done does not start the short limit (a failed check since 2026-12-24)."""
    if pull is None:
        return None
    ci = pull.get("ci") or {}
    if not (pull.get("draft") or ci.get("state") == "failing"):
        return pull
    return {**pull, "ci": {**ci, "state": "pending"}}


def stalled(
    card_id: str, pull: Mapping[str, Any] | None, busy: bool, now: float | None = None
) -> bool:
    """Whether the merge behind *card_id* (a look card's yes, a look card that :func:`look_waits`,
    or a merge step that :func:`step_waits`) has had nothing running for :data:`STALL_S`:
    the chat is idle (*busy* false) and the checks of *pull* (the held card) are done. With
    checks running or not read yet, the limit is :data:`PENDING_STALL_S`. Only reads see the
    chat, so a gap of :data:`STALL_S` between two starts the spell over: it may have worked."""
    stamp = time.monotonic() if now is None else now
    if busy:
        _idle_since.pop(card_id, None)
        return False
    pending = ((pull or {}).get("ci") or {}).get("state") in (None, "pending")
    was, since, seen = _idle_since.pop(card_id, (pending, stamp, stamp))
    if was != pending or (stamp - seen >= STALL_S and seen - since < STALL_S):
        since = stamp
    if len(_idle_since) >= MAX_STALLS:
        _idle_since.pop(next(iter(_idle_since)))
    _idle_since[card_id] = (pending, since, stamp)
    return stamp - since >= (PENDING_STALL_S if pending else STALL_S)


def forget(card_id: str) -> None:
    """Drop what is held about *card_id* (its wait is over, so a new one starts over)."""
    _idle_since.pop(card_id, None)
