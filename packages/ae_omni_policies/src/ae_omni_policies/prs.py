"""Pull request cards with a Merge button, built on upstream's per-session PR tracking.

Added 2026-09-24. The owner works from their phone and merged every pull request by
hand on github.com. The cards put CI, mergeability, reviews and a Merge button
next to the session that opened the
pull request (patch P11, the session's GitHub panel) and on the Dashboard
(the extension's Open PRs section).

Which pull requests: upstream v0.14 tracks them per session
(https://github.com/omnigent-ai/omnigent/pull/6935): the host keeps a
registry per session (``omnigent/runner/session_prs.py``) of every pull
request the agent created, worked on, or the user linked, and serves it as
``prs`` on ``GET /v1/sessions/{id}/resources/github``. This module reads that
route through the server's own loopback, as the caller, rather than a second
copy of the registry: the registry lives on the host, not the server, and the
route already falls back from the runner to the host. It asks for the tracked list alone
(:mod:`ae_omni_policies.tracked_read`), so a scan costs no GitHub call.

What is on a card: GitHub's REST API, with ``AE_GITHUB_TOKEN``
(:mod:`ae_omni_policies.github`). Four calls per pull request (the pull, its
reviews, the head's check runs, the head's commit statuses) plus the repo's
merge settings, cached for :data:`CARD_TTL_S` (the Dashboard polls every 20
seconds and a fine-grained token has 5,000 calls an hour). The merge reads
everything fresh.

The merge gate is decided here, once, so the React card and the Dashboard card
show the same reason: open, not a draft, CI neither failing nor running,
GitHub's ``mergeable_state`` clean (or ``has_hooks``), and no review asking for
changes. The route re-checks it on a fresh read and pins the merge to the head
SHA the card showed, so a push after the card was read is never merged unseen.

Stale-while-revalidate (2026-09-26): the Dashboard opened in 3 to 5 seconds
on the owner's phone because ``GET /v1/ae/prs`` awaited the tracked-PR scan (2321
ms cold, 12 ms warm on the box) whenever the page had been closed for a
minute. The scan and the list's cards are now served from what is held and
refreshed in the background (:mod:`ae_omni_policies.swr`); only the first
scan after a server start, and a card never read, are awaited. ``fresh=true``
still awaits a scan (a merge and the MCP ``list_prs`` tool rely on it). A
card on the list can be up to :data:`CARD_TTL_S` plus one poll old, which is
safe because Merge re-reads the gate fresh and refuses a moved head.

Settled cards keep longer (2026-11-08): the session's GitHub panel polls the
card of every pull request in its registry every 30 seconds, merged ones
included, and the registry keeps merged pull requests on purpose. With one
TTL for every card, a lead session holding dozens of merged pull
requests cost about 130 calls a minute (four per card per minute), which used
up the token's 5,000 an hour about 40 minutes into every hour and broke every
``gh`` call on the box that shares the token. A merged card now keeps
:data:`MERGED_CARD_TTL_S` (finite, because the panel still shows CI, reviews
and the title on a merged card, so a late check run or a title edit shows the
same day) and a closed one :data:`CLOSED_CARD_TTL_S` (a reopen shows within
that). ``fresh=true`` still reads anew. The four card reads are conditional
(:mod:`ae_omni_policies.github`, ``If-None-Match``), so an open card that has
not changed is answered with a 304, which does not count against the limit.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

import httpx
from omnigent.entities.conversation import Conversation

from ae_omni_policies import (
    github,
    github_budget,
    github_callers,
    github_reader,
    labels,
    pr_compliance,
    pr_conflicts,
    sessions,
    tracked_read,
)
from ae_omni_policies.swr import SwrCache

if TYPE_CHECKING:
    from ae_omni_policies import merge_watch

_logger = logging.getLogger(__name__)

# Cards (four GitHub calls each) and the repo settings (one call), per process.
CARD_TTL_S = 60.0
# A settled card changes rarely; see "Settled cards keep longer" above (2026-11-08).
MERGED_CARD_TTL_S = 6 * 3600.0
#: A pull request merged longer ago than this is read without its checks and reviews. A list or
#: an open confirm may still show one merged just now with those facts, so it keeps them.
MERGED_ONE_READ_S = 3600.0
CLOSED_CARD_TTL_S = 15 * 60.0
#: How old a card may grow while GitHub's hourly limit is going too fast (2026-12-22).
SLOW_CARD_TTL_S = 5 * 60.0
REPO_TTL_S = 600.0
# Which pull requests each session tracks; the scan is one loopback per session.
SCAN_TTL_S = 60.0
# A scan older than this is awaited anew, even when refreshes keep failing (2026-10-28).
SCAN_MAX_STALE_S = 10 * 60.0
# A non-admin may force a re-scan of their own sessions this seldom.
FRESH_SCAN_GAP_S = 30.0
# One person's sessions: the newest this many are scanned, this many at a time.
MAX_SESSIONS = 40
# 12 since 2026-09-26 (was 6): the loopbacks are cheap in-process reads, and
# the cold scan of about 40 sessions took 2.3 s at 6.
SCAN_CONCURRENCY = 12
# GitHub computes mergeability on the first read after a push; one retry after
# this long usually has the answer.
MERGEABLE_RETRY_S = 1.5

CODE_NOT_CONFIGURED = "github_not_configured"
CODE_GITHUB_FAILED = "github_unavailable"
CODE_MERGE_BLOCKED = "merge_blocked"
CODE_HEAD_MOVED = "merge_head_moved"
CODE_MERGE_REFUSED = "merge_refused"
CODE_READY_BLOCKED = "ready_blocked"
CODE_READY_REFUSED = "ready_refused"
CODE_UPDATE_BLOCKED = "update_branch_blocked"
CODE_UPDATE_REFUSED = "update_branch_refused"

NOT_CONFIGURED = (
    "The server has no GitHub token (AE_GITHUB_TOKEN), so pull request cards and "
    "Merge are off. deploy/README.md, 'The GitHub token', has the one-time setup."
)
# Merging needs more than reading; said when GitHub refuses the merge itself.
MERGE_SCOPES_HINT = (
    "the token needs Contents and Pull requests: read and write on this repo "
    "(and Workflows: read and write when the pull request changes .github/workflows)"
)

_OWNER_REPO = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*$")
_PULL_PATH = re.compile(r"^/([^/]+)/([^/]+)/pull/([1-9][0-9]*)/?$")

LoopbackGet = Callable[[str], Awaitable[httpx.Response]]

_cards: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
#: (repo, n) -> (monotonic time, head_sha, state, draft) of a read a press made (note_pull).
_noted: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
_repos: dict[str, tuple[float, dict[str, Any]]] = {}
# One scan per caller (2026-10-28): the map is read as the caller, so a map kept for one
# user must never answer another's request. ``None`` is a single-user runtime.
_scan = SwrCache[str | None, dict[str, Any]](
    "pull request scan", SCAN_TTL_S, max_stale_s=SCAN_MAX_STALE_S
)
# The list's background card reads (2026-09-26): one per card at most, the
# last failure per card, and a generation that :func:`forget` bumps so a read
# that started before a merge never stores the pre-merge card.
_card_refreshes: dict[tuple[str, int], asyncio.Task[None]] = {}
_card_errors: dict[tuple[str, int], str] = {}
_card_generation = 0
#: Cards a button just wrote to (:func:`forget`), until they are read again: never held back.
_written: set[tuple[str, int]] = set()


def reset_cache() -> None:
    """Forget every cached card, repo and scan (tests, a changed setting)."""
    global _card_generation
    _cards.clear()
    _noted.clear()
    _written.clear()
    _repos.clear()
    _merge_backs.clear()
    _scan.reset()
    tracked_read.full_reads.reset()
    _fresh_scans.clear()
    _card_generation += 1
    for task in list(_card_refreshes.values()):
        # RuntimeError: its loop is closed (a finished test).
        with contextlib.suppress(RuntimeError):
            task.cancel()
    _card_refreshes.clear()
    _reviews.clear()
    _review_known.clear()
    _review_failing.clear()
    _review_errors.clear()
    for task in list(_review_reads.values()):
        with contextlib.suppress(RuntimeError):
            task.cancel()
    _review_reads.clear()
    _looks.clear()
    _look_tries.clear()
    _look_paths.clear()
    for task in list(_look_reads.values()):
        with contextlib.suppress(RuntimeError):
            task.cancel()
    _look_reads.clear()
    _card_errors.clear()
    pr_compliance.reset_cache()
    github.reset_etag_cache()
    github.reset_read_memory()


def valid_repo(owner: str, repo: str) -> bool:
    """Owner and name as GitHub spells them; never a dot-only segment."""
    return all(_OWNER_REPO.match(part) and part.strip(".") for part in (owner, repo))


def parse_pull_url(url: str) -> tuple[str, int] | None:
    """``owner/repo`` (lowercased, as upstream stores it) and the number, github.com only."""
    parts = urlsplit(url.strip())
    if parts.scheme != "https" or (parts.hostname or "").lower() != "github.com":
        return None
    match = _PULL_PATH.match(parts.path)
    if match is None or not valid_repo(match[1], match[2]):
        return None
    return f"{match[1]}/{match[2]}".lower(), int(match[3])


# ── the card ────────────────────────────────────────────────────────────


def ci_summary(runs: list[dict[str, Any]], statuses: list[dict[str, Any]]) -> dict[str, Any]:
    """Check runs and commit statuses folded into counts and one state.

    ``neutral`` and ``skipped`` runs count as passing (GitHub's own rollup);
    ``stale`` and ``action_required`` count as failing. Any failing makes the
    state failing, else any pending makes it pending.
    """
    passing = failing = pending = 0
    for run in runs:
        if run.get("status") != "completed":
            pending += 1
        elif run.get("conclusion") in github._FAILING:
            failing += 1
        else:
            passing += 1
    for status in statuses:
        state = status.get("state")
        if state == "success":
            passing += 1
        elif state in ("failure", "error"):
            failing += 1
        else:
            pending += 1
    total = passing + failing + pending
    if total == 0:
        state = "none"
    elif failing:
        state = "failing"
    elif pending:
        state = "pending"
    else:
        state = "passing"
    return {
        "state": state,
        "passing": passing,
        "failing": failing,
        "pending": pending,
        "total": total,
    }


def review_summary(reviews: list[dict[str, Any]], pull: dict[str, Any]) -> dict[str, Any]:
    """The latest deciding review per reviewer, and who is still asked.

    A comment review does not change a reviewer's standing; a dismissed one
    clears it. ``changes_requested`` wins over ``approved``; with neither,
    ``review_required`` when someone is still asked, else ``none``.
    """
    latest: dict[str, str] = {}
    for review in reviews:
        login = ((review.get("user") or {}).get("login") or "").lower()
        state = review.get("state")
        if not login or state not in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            continue
        latest[login] = state
    approvals = sum(1 for state in latest.values() if state == "APPROVED")
    changes = sum(1 for state in latest.values() if state == "CHANGES_REQUESTED")
    requested = [
        str(person.get("login"))
        for person in pull.get("requested_reviewers") or []
        if isinstance(person, dict) and person.get("login")
    ] + [
        str(team.get("slug") or team.get("name"))
        for team in pull.get("requested_teams") or []
        if isinstance(team, dict) and (team.get("slug") or team.get("name"))
    ]
    if changes:
        state = "changes_requested"
    elif approvals:
        state = "approved"
    elif requested:
        state = "review_required"
    else:
        state = "none"
    return {
        "state": state,
        "approvals": approvals,
        "changes_requested": changes,
        "requested": requested,
    }


def pull_state(pull: dict[str, Any]) -> str:
    """``open``, ``merged`` or ``closed``."""
    if pull.get("merged") or pull.get("merged_at"):
        return "merged"
    return "open" if pull.get("state") == "open" else "closed"


def look_settled_line(pull: Mapping[str, Any]) -> str:
    """The line a look card is answered with when its pull request is no longer open: merged
    or closed on GitHub, with the time GitHub reports (``HH:MMZ``) when it gives one."""
    merged = pull_state(dict(pull)) == "merged"
    stamp = pull.get("merged_at") if merged else pull.get("closed_at")
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        when = f" at {moment.astimezone(UTC).strftime('%H:%MZ')}"
    except ValueError:
        when = ""
    if merged:
        return f"Merged on GitHub{when}, outside this card; nothing to approve."
    return f"Closed without merging{when}; nothing to approve."


def update_branch_gate(pull: dict[str, Any]) -> dict[str, Any]:
    """Use raw mergeability so a draft's display state cannot hide behind/conflicts."""
    if pull_state(pull) != "open":
        return {"allowed": False, "reason": "Only an open pull request can be updated."}
    if pull.get("mergeable_state") == "dirty" or pull.get("mergeable") is False:
        return {"allowed": False, "reason": "Resolve conflicts with the base branch manually."}
    if pull.get("mergeable_state") == "behind":
        return {"allowed": True, "reason": None}
    return {"allowed": False, "reason": "GitHub has not confirmed this branch is behind its base."}


def mergeability(pull: dict[str, Any]) -> dict[str, str]:
    """GitHub's ``mergeable_state`` in the card's words.

    ``clean`` (and ``has_hooks``) merge; ``unstable`` is mergeable with
    non-required checks failing, which the CI gate catches on its own;
    ``dirty`` is ``conflicted``; ``blocked`` is branch protection (a required
    review or check); ``behind`` is a strict protection wanting the base merged
    in; ``unknown`` (or a null ``mergeable``) is GitHub still computing.
    """
    state = pull_state(pull)
    if state != "open":
        return {"state": state, "detail": f"The pull request is {state}."}
    raw = str(pull.get("mergeable_state") or "unknown")
    # Before the draft label (2026-12-10): a draft that conflicts hid it.
    if pr_conflicts.reading(pull) is True:
        return {"state": "conflicted", "detail": "Conflicts with the base branch."}
    if pull.get("draft") or raw == "draft":
        return {"state": "draft", "detail": "Draft: review details and mark ready for review."}
    if raw in ("clean", "has_hooks"):
        return {"state": "clean", "detail": "No conflicts with the base branch."}
    if raw == "unstable":
        return {
            "state": "unstable",
            "detail": "Mergeable, but a check that is not required failed.",
        }
    if raw == "blocked":
        return {
            "state": "blocked",
            "detail": "Blocked by branch protection (a required review or check).",
        }
    if raw == "behind":
        return {
            "state": "behind",
            "detail": "Behind the base branch, which protection requires to be merged in.",
        }
    return {"state": "checking", "detail": "GitHub is still checking mergeability."}


def merge_methods(repo: dict[str, Any] | None) -> tuple[list[str], str | None]:
    """The methods the repo allows, of squash and merge, and the default.

    The default is squash when allowed, else merge: GitHub's API has no
    per-repo default (the web UI remembers the last one per browser), so the
    first allowed method in :data:`github.MERGE_METHODS` stands in. A settings
    read that failed, or a token GitHub hides the fields from, offers both.
    """
    fields = {"squash": "allow_squash_merge", "merge": "allow_merge_commit"}
    if not repo or not any(name in repo for name in fields.values()):
        allowed = list(github.MERGE_METHODS)
    else:
        allowed = [method for method in github.MERGE_METHODS if repo.get(fields[method])]
    return allowed, (allowed[0] if allowed else None)


LONG_LIVED_BRANCHES = frozenset({"main", "master", "dev", "develop", "staging"})
LONG_LIVED_PREFIXES = ("release/", "hotfix/")


def _long_lived(ref: str) -> bool:
    return ref in LONG_LIVED_BRANCHES or ref.startswith(LONG_LIVED_PREFIXES)


def _shas(rows: list[dict[str, Any]]) -> set[str]:
    """The commit shas of *rows*; a row without a usable one adds none."""
    return {sha for row in rows if isinstance(sha := row.get("sha"), str) and sha}


#: (repo, head sha, base ref, base sha) -> the branch it merges back, or None; never a failed read.
_merge_backs: dict[tuple[str, str, str, str], str | None] = {}
MAX_MERGE_BACKS = 500


async def merged_back_branch(
    client: github.GitHubClient,
    repo: str,
    number: int,
    pull: Mapping[str, Any],
    default_branch: object,
) -> str | None:
    """*default_branch* when an open pull request merges it back into its base, else ``None``.

    Added 2026-12-31: a merge-back (main into dev on a topic branch) that is squashed drops the
    link between the two, so the next promotion conflicts. It is one when the pull request
    carries a commit that the default branch has and the base lacks, with or without a merge
    commit. Asked only into a long-lived base other than the default branch. Any GitHub error,
    :class:`github.HeldBack` too, or a missing field answers ``None`` and is not remembered:
    this read never costs the card. A shared commit is a yes at once; a no is remembered only
    when both lists are complete.

    Out of scope: a pull request with over 250 commits (GitHub lists no more), and a
    merge-back of a long-lived branch other than the default one.
    """
    head, base = pull.get("head") or {}, pull.get("base") or {}
    sha, head_ref = head.get("sha"), head.get("ref")
    base_ref, base_sha = base.get("ref"), base.get("sha")
    count = pull.get("commits")
    if (
        pull_state(dict(pull)) != "open"
        or not all(
            isinstance(value, str) and value
            for value in (default_branch, sha, head_ref, base_ref, base_sha)
        )
        or base_ref == default_branch
        or not _long_lived(base_ref)
        or _long_lived(head_ref)
        or not isinstance(count, int)
        or not 1 <= count <= 250
    ):
        return None
    key = (repo.lower(), sha, base_ref, base_sha)
    if key in _merge_backs:
        return _merge_backs[key]
    found: str | None = None
    try:
        # Oldest first, as the pull request's own list is: a merge-back carries the oldest.
        total, rows = await client.commits_outside(repo, base_ref, default_branch)
        lacked = _shas(rows)
        commits: list[dict[str, Any]] = []
        for page in range(1, (count + 99) // 100 + 1) if lacked else ():
            commits += await client.pull_commits(repo, number, page=page)
            if lacked & _shas(commits):
                found = default_branch
                break
    except github.GitHubError:
        return None
    # A "no" from a cut or shifting list is asked again.
    if found is None and not (
        total == len(rows) == len(lacked)
        and (not total or count == len(commits) == len(_shas(commits)))
    ):
        return None
    if len(_merge_backs) >= MAX_MERGE_BACKS:
        del _merge_backs[next(iter(_merge_backs))]
    _merge_backs[key] = found
    return found


def recommend_merge_method(
    methods: list[str],
    head_ref: str | None,
    base_ref: str | None,
    merged_back: str | None = None,
) -> tuple[str | None, str | None]:
    """The method a card recommends, and the one-line reason it shows.

    Added 2026-09-28 at the owner's request: the confirm step preselected squash on
    every card, and a squash is wrong when a pull request promotes one
    long-lived branch into another (dev into main, a release branch into
    main). Squashing that makes a new commit on the base that the head never
    gets, so the next promotion replays and conflicts. So: merge commit when
    the head branch is long-lived (:data:`LONG_LIVED_BRANCHES`, or a name under
    :data:`LONG_LIVED_PREFIXES`) or the pull request merges one back
    (*merged_back*, :func:`merged_back_branch`), squash for everything else, which is one
    change per pull request. When the repo allows only the other method, that
    one is recommended, since it is the only choice; with none allowed there
    is nothing to recommend.
    """
    if not methods:
        return None, None
    head = head_ref or ""
    base = base_ref or "the base branch"
    kept = head if _long_lived(head) else merged_back
    if kept:
        method = "merge"
        reason = (
            f"Merge commit keeps {kept} and {base} in step; "
            "a squash would make the next promotion conflict."
        )
    else:
        method = "squash"
        reason = f"Squash lands this change as one commit on {base}."
    if method not in methods:
        return methods[0], "The only method this repo allows."
    return method, reason


def merge_gate(card: dict[str, Any]) -> tuple[bool, str | None]:
    """Whether the Merge button is live, and the reason it is not."""
    state = card["state"]
    if state == "merged":
        return False, "Already merged."
    if state == "closed":
        return False, "Closed without merging."
    ci = card["ci"]
    if ci["state"] == "failing":
        return False, f"CI is failing: {ci['failing']} of {ci['total']} checks."
    if ci["state"] == "pending":
        return False, (
            f"CI is still running: {ci['passing']} of {ci['total']} checks passed, "
            f"{ci['pending']} to go."
        )
    if card["review"]["state"] == "changes_requested":
        return False, "A reviewer requested changes."
    mergeable = card["mergeable"]
    if mergeable["state"] not in ("clean", "unstable"):
        return False, mergeable["detail"]
    if not card["merge"]["methods"]:
        return False, "The repo allows neither squash nor merge commits."
    return True, None


async def _repo_settings(client: github.GitHubClient, repo: str) -> dict[str, Any] | None:
    now = time.monotonic()
    held = _repos.get(repo)
    if held is not None and now - held[0] < REPO_TTL_S:
        return held[1]
    try:
        settings = await client.repository(repo)
    except github.HeldBack:
        return held[1] if held is not None else None
    except github.GitHubError:
        return None
    _repos[repo] = (now, settings)
    return settings


def _card_ttl(card: dict[str, Any]) -> float:
    """How long *card* is served from the cache: longer once the pull request is settled."""
    state = card.get("state")
    if state == "merged":
        return MERGED_CARD_TTL_S
    if state == "closed":
        return CLOSED_CARD_TTL_S
    return CARD_TTL_S


def _changed_since(key: tuple[str, int], held: tuple[float, dict[str, Any]]) -> bool:
    """Whether a read newer than the *held* card saw another head, state or draft flag: the merge
    watcher notes every change it sees, and its unchanged answers cost nothing."""
    noted = _noted.get(key)
    return (
        noted is not None
        and noted[0] > held[0]
        and any(held[1].get(name) != value for name, value in noted[1].items())
    )


def _card_due(token: str, key: tuple[str, int], held: tuple[float, dict[str, Any]] | None) -> bool:
    """Whether a background read of this card may ask GitHub now (2026-12-22).

    At full pace: a missing card, or one past its TTL. While the hourly limit is going too fast
    (:func:`github_budget.pace`) a card may grow to :data:`SLOW_CARD_TTL_S`, and once only the
    calls kept for merges and buttons are left, only an open one whose Merge is off, or its
    button would stay off after the checks pass. A pull request known to have changed, or just
    written by a button (:func:`forget`), is read at its usual time in both.
    """
    if held is not None and time.monotonic() - held[0] < _card_ttl(held[1]):
        return False
    pace = github_budget.pace(token)
    if pace == "full" or key in _written:
        return True
    if held is None:
        return pace == "slow"
    if _changed_since(key, held):
        return True
    card = held[1]
    waits = card["state"] == "open" and not card["draft"] and not card["merge"]["allowed"]
    return (pace == "slow" or waits) and time.monotonic() - held[0] >= SLOW_CARD_TTL_S


def _card_plan(
    whose: Callable[[str, str], str], bot: str, repo: str, number: int, moved_to: str | None
) -> dict[str, int]:
    """The calls a background read of this card makes, by the account that will be asked:
    ``whose(repo, kind)`` is its name, *bot* the server's own; *moved_to* is the repository's
    new name when it was renamed."""
    if known_merged(repo, number) is not None:
        # A merged one takes one call: a long chat asks for hundreds of them at once.
        return {whose(repo, "pull"): 1}
    plan = Counter(whose(repo, kind) for kind in ("pull", "reviews", "checks", "statuses"))
    if _repos.get(moved_to or repo) is None:
        plan[bot] += 1  # the merge methods; an answer past its time is kept instead
    return dict(plan)


def _held_by(
    plan: dict[str, int], key: tuple[str, int], held: tuple[float, dict[str, Any]] | None
) -> str | None:
    """The first account of *plan* whose count keeps this card from being read now, else
    ``None``; any of them while the held card is within its time (:func:`_card_due`)."""
    return next((account for account in plan if not _card_due(account, key, held)), None)


def _count(change: Callable[[str, int], None], plan: dict[str, int]) -> None:
    """``github_budget.claim`` or ``release`` *plan* with each account it asks."""
    for account, calls in plan.items():
        change(account, calls)


@github_callers.labelled(github_callers.CARDS)
async def read_card(
    client: github.GitHubClient,
    repo: str,
    number: int,
    *,
    fresh: bool = False,
    follow: bool | None = None,
) -> dict[str, Any]:
    """One pull request's card; from the cache unless *fresh* or older than the TTL.

    *follow* reads a renamed repository under its new name (:func:`_read_card_now`): by default
    only when not *fresh*, because Merge, Ready and Update branch gate on a fresh card and must
    refuse a name that moved (2026-12-22).

    :raises github.GitHubError: When the pull request itself cannot be read, or when it is not
        held and the last calls of the hour are kept for merges and buttons (:func:`_card_due`).
    """
    key = (repo.lower(), number)
    held = _cards.get(key)
    # The accounts that read this card now: their counts pace the read, and take the claims.
    plan = (
        {}
        if fresh
        else _card_plan(client.count_key, client.token, repo, number, client.moved_name(repo))
    )
    waits_for = _held_by(plan, key, held)
    if waits_for is not None:
        if held is not None:
            return held[1]
        raise github.HeldBack(github_budget.reserve_text(waits_for))
    generation = _card_generation
    # Dated from its start: a change the merge watcher notes meanwhile is then the newer read.
    started = time.monotonic()
    # A fresh read (Merge, Ready, Update branch, a person's refresh) sends no ETag, and nothing
    # holds it back.
    _count(github_budget.claim, plan)
    try:
        with github_reader.sparing_the_bot(bool(plan) and client.token not in plan):
            card = await _read_card_now(
                client,
                repo,
                number,
                conditional=not fresh,
                follow=not fresh if follow is None else follow,
            )
    except github.HeldBack:
        if held is None:
            raise
        return held[1]
    finally:
        _count(github_budget.release, plan)
    if generation == _card_generation:
        _cards[key] = (started, card)
        _card_errors.pop(key, None)
        _written.discard(key)
    return card


def known_merged(repo: str, number: int) -> merge_watch.Watched | None:
    """The merge watcher's record of *repo*#*number* when it saw it merged, else ``None``.

    Merged is final on GitHub, and the watcher keeps it in its file, so a server start need not
    ask again. The cards are in memory only: each start read about 380 tracked pull requests
    anew, nearly all merged, at four calls each (2026-12-22).
    """
    from ae_omni_policies import merge_watch

    watcher = merge_watch.current
    record = watcher.records.get(f"{repo.lower()}#{number}") if watcher is not None else None
    return record if record is not None and record.state == "merged" else None


async def read_state(client: github.GitHubClient, repo: str, number: int) -> str:
    """``open``, ``merged`` or ``closed``: from :func:`known_merged`, else the card.

    :raises github.GitHubError: When the pull request cannot be read.
    """
    if known_merged(repo, number) is not None:
        return "merged"
    return str((await read_card(client, repo, number))["state"])


def _merged_long_ago(merged_at: Any) -> bool:
    """Whether GitHub's *merged_at* is over :data:`MERGED_ONE_READ_S` ago; ``False`` when it
    cannot be read."""
    try:
        return time.time() - datetime.fromisoformat(merged_at).timestamp() > MERGED_ONE_READ_S
    except (TypeError, ValueError):
        return False


async def _read_card_now(
    client: github.GitHubClient,
    repo: str,
    number: int,
    *,
    conditional: bool = True,
    follow: bool = True,
) -> dict[str, Any]:
    """Read one card from GitHub, bypassing and not touching the card cache.

    *conditional* sends the stored ETags (a 304 is free); ``False`` always takes
    GitHub's newest 200, and still stores its ETag for the next poll. With *follow*, a
    repository that was renamed or transferred is read under its new name; the card then
    names it in ``moved_to`` and cannot be merged. It keeps the old ``repo`` and ``url``, so
    whatever acts on it asks for the old name and is refused.

    A pull request merged over :data:`MERGED_ONE_READ_S` ago costs the one read (2026-12-22):
    nothing decides on its checks and reviews any more, and opening a long chat asks for a card
    for each of its hundred merged ones. Its ``ci`` and ``review`` say ``unknown``, never a
    pass nobody read.
    """
    asked = repo
    # Not following is a person's press or refresh: it never waits out a failed read, and the
    # server's own token reads all of it, as that account acts on the answer.
    press = not follow and not conditional
    if follow:
        repo, pull = await client.pull_following(repo, number, conditional=conditional)
    else:
        pull = await client.pull(repo, number, conditional=conditional, ask_now=press)
    if pull_state(pull) == "open" and pull.get("mergeable") is None:
        await asyncio.sleep(MERGEABLE_RETRY_S)
        # Never a 304 here: the retry wants GitHub's newest answer (2026-11-08).
        pull = await client.pull(repo, number, conditional=False, ask_now=press)
    sha = str((pull.get("head") or {}).get("sha") or "")
    settled = pull_state(pull) == "merged" and _merged_long_ago(pull.get("merged_at"))

    async def optional(call: Awaitable[list[dict[str, Any]]]) -> list[dict[str, Any]] | None:
        try:
            return await call
        except github.HeldBack:
            raise  # the card keeps what it has, rather than one with a part missing
        except github.GitHubError:
            return None

    reviews: list[dict[str, Any]] | None = None
    runs: list[dict[str, Any]] | None = None
    statuses: list[dict[str, Any]] | None = None
    settings: dict[str, Any] | None = None
    if not settled:
        reviews, runs, statuses, settings = await asyncio.gather(
            optional(client.reviews(repo, number, conditional=conditional, ask_now=press)),
            optional(client.check_runs(repo, sha, conditional=conditional, ask_now=press))
            if sha
            else asyncio.sleep(0, []),
            optional(client.statuses(repo, sha, conditional=conditional, ask_now=press))
            if sha
            else asyncio.sleep(0, []),
            _repo_settings(client, repo),
        )
    ci = ci_summary(runs or [], statuses or [])
    if runs is None or statuses is None:
        # A check read that failed is not a pass: the button stays off.
        ci = {**ci, "state": "unknown"}
    methods, _ = merge_methods(settings)
    head_ref = (pull.get("head") or {}).get("ref")
    base_ref = (pull.get("base") or {}).get("ref")
    merged_back = None
    if "merge" in methods and len(methods) > 1:  # otherwise there is nothing to choose
        default = (settings or {}).get("default_branch")
        merged_back = await merged_back_branch(client, repo, number, pull, default)
    recommended, why = recommend_merge_method(methods, head_ref, base_ref, merged_back)
    card: dict[str, Any] = {
        "repo": repo.lower(),
        "number": number,
        "url": pull.get("html_url") or f"https://github.com/{repo}/pull/{number}",
        "title": pull.get("title") or f"#{number}",
        "body": pull.get("body") if isinstance(pull.get("body"), str) else "",
        "additions": pull.get("additions") if isinstance(pull.get("additions"), int) else 0,
        "deletions": pull.get("deletions") if isinstance(pull.get("deletions"), int) else 0,
        "changed_files": (
            pull.get("changed_files") if isinstance(pull.get("changed_files"), int) else 0
        ),
        "state": pull_state(pull),
        "draft": bool(pull.get("draft")),
        "author": (pull.get("user") or {}).get("login"),
        "head_ref": head_ref,
        "base_ref": base_ref,
        "head_sha": sha or None,
        "updated_at": pull.get("updated_at"),
        "merged_at": pull.get("merged_at"),
        "ci": ci,
        "mergeable": mergeability(pull),
        "conflict": pull_state(pull) == "open" and pr_conflicts.reading(pull) is True,
        "review": review_summary(reviews or [], pull),
        "merge": {
            "methods": methods,
            "default_method": recommended,
            "recommended_method": recommended,
            "recommended_reason": why,
        },
    }
    if pull_state(pull) == "open" and (
        pull.get("mergeable_state") in ("behind", "dirty") or pull.get("mergeable") is False
    ):
        card["update_branch"] = update_branch_gate(pull)
    if reviews is None:
        card["review"]["state"] = "unknown"
    allowed, reason = merge_gate(card)
    if allowed and ci["state"] == "unknown":
        allowed, reason = False, "CI could not be read; refresh to try again."
    if repo.lower() != asked.lower():
        # Shown, never acted on: what this chat may merge is kept under the old name.
        card |= {
            "repo": asked.lower(),
            "url": f"https://github.com/{asked}/pull/{number}",
            "moved_to": repo,
        }
        card.pop("update_branch", None)
        allowed, reason = False, f"This repository moved to {repo}. Open the pull request there."
    card["merge"] |= {"allowed": allowed, "reason": reason}
    return card


def held_card(settings: github.GitHubSettings, repo: str, number: int) -> dict[str, Any] | None:
    """The cached card of *repo*#*number*, or ``None``; a stale or missing one is re-read in
    the background (:func:`_refresh_card_later`), never here, so a list of a thousand chats
    never waits on GitHub (the Merge for me step facts, 2026-12-11). A card read under a moved
    repository's new name is no fact about the old one, so it answers ``None`` (2026-12-22)."""
    key = (repo.lower(), number)
    held = _cards.get(key)
    if _refresh_due(settings, repo, number, held):
        _refresh_card_later(settings, repo, number)
    if held is not None and held[1].get("moved_to"):
        return None
    noted = _noted.get(key)
    if noted is not None and time.monotonic() - noted[0] < CARD_TTL_S:
        if held is None or noted[0] > held[0]:
            card = {**(held[1] if held is not None else {}), **noted[1]}
            if held is not None and held[1].get("head_sha") != card.get("head_sha"):
                card.pop("ci", None)  # the checks of an older commit say nothing about this one
            return card
    return held[1] if held is not None else None


def step_card(settings: github.GitHubSettings, repo: str, number: int) -> dict[str, Any] | None:
    """:func:`held_card` for a merge step, which must not go back to an older commit (2026-12-24):
    the watcher's note of a push ends after :data:`CARD_TTL_S` (an unchanged pull request is not
    noted again), and a card GitHub's limit kept from its re-read then says the last commit's
    checks passed. Until the card itself is read after the push, its checks are not known."""
    card = held_card(settings, repo, number)
    key = (repo.lower(), number)
    held, noted = _cards.get(key), _noted.get(key)
    if card is None or held is None or noted is None or noted[0] <= held[0]:
        return card
    if card.get("head_sha") == noted[1].get("head_sha"):
        return card
    return {name: fact for name, fact in card.items() if name != "ci"} | noted[1]


def noted_head(repo: str, number: int) -> str | None:
    """The head of the last :func:`note_pull` of *repo*#*number* while it is under
    :data:`CARD_TTL_S` old, else ``None``: a cached card can be older than a push, so a look
    card names only a head read this recently (fix round 1, 2026-12-17)."""
    noted = _noted.get((repo.lower(), number))
    if noted is None or time.monotonic() - noted[0] >= CARD_TTL_S:
        return None
    return noted[1].get("head_sha")


def last_seen(repo: str, number: int) -> dict[str, Any] | None:
    """The newest ``head_sha``, ``state`` and ``draft`` the server has read for *repo*#*number*,
    whatever its age, else ``None``. To refuse a press it already knows is wrong, never to
    accept one."""
    key = (repo.lower(), number)
    held, noted = _cards.get(key), _noted.get(key)
    if held is not None and held[1].get("moved_to"):
        held = None
    reads = [read for read in (held, noted) if read is not None]
    return max(reads, key=lambda read: read[0])[1] if reads else None


def note_pull(repo: str, number: int, pull: dict[str, Any]) -> None:
    """Note a fresh read of the pull request (*pull*, GitHub's own object): its head, state and
    draft flag, so :func:`held_card` agrees with what a Merge for me press just read instead of
    a card up to a minute old, or none after a restart (2026-12-14). Kept apart from the cards,
    so no list ever serves a card with only these three fields."""
    _noted[(repo.lower(), number)] = (
        time.monotonic(),
        {
            "head_sha": str((pull.get("head") or {}).get("sha") or "").lower() or None,
            "state": pull_state(pull),
            "draft": bool(pull.get("draft")),
        },
    )


#: How often the ae-review record of one pull request is re-read for the waiting list; a failed
#: read waits as long before the next try (review round 1: no retry storm when GitHub errors).
REVIEW_RECORD_TTL_S = 300.0
#: The same while a merge step waits on nothing but that record (:func:`review_awaited`).
REVIEW_AWAITED_TTL_S = 60.0
#: The account whose record ``ae-merge`` accepts, and its thresholds (the gate's own rule).
#: The env var naming that account (else ``AE_GITHUB_LOGIN``); with neither set no record passes.
REVIEW_RECORD_AUTHOR_ENV = "AE_REVIEW_RECORD_AUTHOR"
REVIEW_RECORD_MIN_REVIEWERS = 2
_REVIEW_MARKER = "<!-- ae-review"
#: The first line of a record, matched whole, as ``ae-merge`` reads it.
_REVIEW_RECORD = re.compile(
    r"<!-- ae-review head=([0-9a-f]{40}) reviewers=([0-9]+) open_high=([0-9]+)"
    r" open_medium=([0-9]+) -->"
)
# (repo, n) -> (monotonic time of the last try, head the latest record passes for, or None)
_reviews: dict[tuple[str, int], tuple[float, str | None]] = {}
_review_errors: dict[tuple[str, int], str] = {}
# The pull requests whose record has been read at least once.
_review_known: set[tuple[str, int]] = set()
# When the reads of a record began to fail or be held back, with none that worked since: monotonic
_review_failing: dict[tuple[str, int], float] = {}
_review_reads: dict[tuple[str, int], asyncio.Task[None]] = {}


def review_record_author(settings: github.GitHubSettings) -> str:
    """The account whose ``ae-review`` record ``ae-merge`` accepts, lower case; ``""`` when
    unset (then no record passes)."""
    import os

    return (os.environ.get(REVIEW_RECORD_AUTHOR_ENV) or settings.login or "").strip().lower()


def passing_review_head(rows: list[dict[str, Any]], author: str) -> str | None:
    """The head SHA the newest ``ae-review`` record by *author* (:func:`review_record_author`)
    passes for, by ``ae-merge``'s own rule (gate 7): of the comments by *author* whose body
    starts with ``<!-- ae-review``, the newest by ``created_at``, its first line matched whole
    (:data:`_REVIEW_RECORD`), at least :data:`REVIEW_RECORD_MIN_REVIEWERS` reviewers and no
    open high or medium finding. Else ``None``: a newer malformed or failing record, or a
    marker quoted inside another comment, never counts."""
    if not author:
        return None
    records = [
        row
        for row in rows
        if str(((row.get("user") or {}).get("login")) or "").lower() == author
        and isinstance(row.get("body"), str)
        and row["body"].startswith(_REVIEW_MARKER)
    ]
    if not records:
        return None
    newest = max(records, key=lambda row: str(row.get("created_at") or ""))
    first = newest["body"].split("\n", 1)[0].rstrip("\r")
    match = _REVIEW_RECORD.fullmatch(first)
    if match is None:
        return None
    head, reviewers, high, medium = match.groups()
    passes = int(reviewers) >= REVIEW_RECORD_MIN_REVIEWERS and int(high) == 0 == int(medium)
    return head if passes else None


def review_recorded_head(
    settings: github.GitHubSettings, repo: str, number: int, ttl_s: float = REVIEW_RECORD_TTL_S
) -> str | None:
    """The head SHA the latest ``ae-review`` record on *repo*#*number* passes for
    (:func:`passing_review_head`), from a cache re-read in the background at most every
    *ttl_s*, a failed read included; ``None`` when none is known yet. The
    record is written by the agent (``ae-merge`` checks it too), so it is shown as a fact the
    owner reads, never as proof of a review."""
    key = (repo.lower(), number)
    held = _reviews.get(key)
    if held is None or time.monotonic() - held[0] >= ttl_s:
        running = _review_reads.get(key)
        loop = asyncio.get_running_loop()
        if running is None or running.done() or running.get_loop() is not loop:
            generation = _card_generation
            # Stamped now, so a slow or failing read is not started again on the next poll.
            _reviews[key] = (time.monotonic(), held[1] if held is not None else None)

            @github_callers.labelled(github_callers.CARDS)
            async def run() -> None:
                try:
                    with github_reader.sparing_the_bot():
                        async with github.GitHubClient(settings) as client:
                            rows = await client.issue_comments(repo, number)
                except github.HeldBack:
                    if generation == _card_generation:
                        _review_failing.setdefault(key, time.monotonic())
                    return  # the fact stays as it was until the next try
                except Exception as exc:  # noqa: BLE001 (a background task must not raise unobserved)
                    _logger.warning(
                        "prs: reading the review record of %s#%s failed: %s",
                        repo,
                        number,
                        type(exc).__name__,
                    )
                    if generation == _card_generation:
                        _review_errors[key] = type(exc).__name__
                        _review_failing.setdefault(key, time.monotonic())
                    return
                if generation == _card_generation:
                    _reviews[key] = (
                        time.monotonic(),
                        passing_review_head(rows, review_record_author(settings)),
                    )
                    _review_known.add(key)
                    _review_failing.pop(key, None)
                    _review_errors.pop(key, None)

            _review_reads[key] = loop.create_task(run())
    return held[1] if held is not None else None


def review_awaited(
    settings: github.GitHubSettings, repo: str, number: int, head: str | None
) -> bool:
    """Whether a merge of *repo*#*number* at *head* still waits for its ``ae-review`` record
    (2026-12-24): the last read says none passes for *head*, or the first read is under way.
    ``False`` when it cannot be told (no accepted account, a first read that failed, or reads
    that have failed for :data:`REVIEW_RECORD_TTL_S`), so a merge step is never hidden for that.
    While none passes, it is read again every :data:`REVIEW_AWAITED_TTL_S`."""
    if not head or not review_record_author(settings):
        return False
    key = (repo.lower(), number)
    held = _reviews.get(key)
    if held is not None and (held[1] or "").lower() == head.lower():
        return False
    reviewed = review_recorded_head(settings, repo, number, REVIEW_AWAITED_TTL_S)
    failing = _review_failing.get(key)
    if key in _review_known:
        given_up = failing is not None and time.monotonic() - failing >= REVIEW_RECORD_TTL_S
        return not given_up and (reviewed or "").lower() != head.lower()
    reading = _review_reads.get(key)
    return failing is None and reading is not None and not reading.done()


#: How often the files of one pull request are re-read for the look fact; a failed read waits
#: as long before the next try. A new head is read at once (once per head).
LOOK_TTL_S = 300.0
#: ``ae-merge`` reads added ``patches/*.patch`` files of a repository with a ``patch_series``
#: for the upstream paths inside them (gate 9).
_PATCH_FILE = re.compile(r"patches/[^/]+\.patch")
_PATCH_SUBJECT = re.compile(r"Subject: \[PATCH [0-9]+/[0-9]+\] ")
_PATCH_GIT_HEAD = re.compile(r"\+diff --git a/(\S+) b/(\S+)")
_PATCH_OTHER_PATHS = (
    re.compile(r"\+(?:--- a/|\+\+\+ b/)(\S+)"),
    re.compile(r"\+(?:rename|copy) (?:from|to) (\S+)"),
)
_GLOB_TOKENS = re.compile(r"\*\*/|\*\*|\*|\?|[^*?]+")
_GLOB_ESCAPE = re.compile(r"[^A-Za-z0-9_/-]")
# (repo, n) -> (monotonic time of the last try, the head the caller asked for, its policy): the
# backoff, kept under the caller's head so a stale card head cannot start a read on every poll.
_look_tries: dict[tuple[str, int], tuple[float, str, tuple[str, ...]]] = {}
# (repo, n) -> (head read, policy, needs_look): the answer, under the head GitHub reported.
_looks: dict[tuple[str, int], tuple[str, tuple[str, ...], bool]] = {}
# (repo, n) -> (head, own paths, inner paths): the files are read once per head (a base change
# aside).
_look_paths: dict[tuple[str, int], tuple[str, list[str], list[str]]] = {}
_look_reads: dict[tuple[str, int], asyncio.Task[None]] = {}


def glob_regex(glob: str) -> re.Pattern[str]:
    """The regex of one ``ae-merge`` policy glob, built as its ``g2r`` jq function does:
    ``**/`` is any folders (or none), ``**`` anything, ``*`` anything but ``/``, ``?`` one
    character but ``/``, every other character literal; the whole path, case-insensitive
    (the UI look gate's ``test(...; "i")``)."""
    parts: list[str] = []
    for token in _GLOB_TOKENS.findall(glob):
        if token == "**/":
            parts.append("(.*/)?")
        elif token == "**":
            parts.append(".*")
        elif token == "*":
            parts.append("[^/]*")
        elif token == "?":
            parts.append("[^/]")
        else:
            parts.append(_GLOB_ESCAPE.sub(lambda m: "\\" + m.group(0), token))
    return re.compile("".join(parts), re.IGNORECASE)


def _patch_inner_paths(row: dict[str, Any]) -> list[str] | None:
    """The upstream paths written inside an added patch file, as gate 9 reads them, or
    ``None`` when the gate cannot read them (it asks for those on its own)."""
    patch = row.get("patch")
    if (
        row.get("status") != "added"
        or row.get("previous_filename") is not None
        or not isinstance(patch, str)
        or not patch
    ):
        return None
    lines = patch.split("\n")
    if row.get("additions") != sum(1 for line in lines if line.startswith("+")):
        return None
    paths: list[str] = []
    heads = [line for line in lines if line.startswith("+diff --git ")]
    if not heads:
        return None
    for line in heads:
        found = _PATCH_GIT_HEAD.fullmatch(line)
        if found is None:
            return None
        paths.extend(found.groups())
    for line in lines:
        for pattern in _PATCH_OTHER_PATHS:
            found = pattern.match(line)
            if found is not None:
                paths.append(found.group(1))
    return paths


def _renumbered_patch(row: dict[str, Any]) -> bool:
    """Whether *row* is a patch file whose one change is the ``n/N`` counter in its Subject
    line, as a patch export rewrites in every patch (the gate's ``hdronly``): it leaves these
    out, since some patch names hold a word its globs ask about."""
    lines = str(row.get("patch") or "").split("\n")
    changed = [(i, line) for i, line in enumerate(lines) if line.startswith(("-", "+"))]
    if (
        row.get("status") != "modified"
        or row.get("previous_filename") is not None
        or (row.get("additions"), row.get("deletions")) != (1, 1)
        or len(changed) != 2
        or sum(line.startswith("@@") for line in lines) != 1
        or any(line.startswith("\\") for line in lines)
    ):
        return False
    (i, old), (j, new) = changed
    if not (old.startswith("-") and new.startswith("+") and j == i + 1):
        return False
    rests = [_PATCH_SUBJECT.sub("", line[1:], count=1) for line in (old, new)]
    return rests[0] == rests[1] and all(_PATCH_SUBJECT.match(line[1:]) for line in (old, new))


def gate_paths(files: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """``(own, inner)``: each file's name and previous name (a patch that was only renumbered
    left out), and the upstream paths inside an added ``patches/*.patch`` (for every
    repository, as the gate does)."""
    own: list[str] = []
    inner: list[str] = []
    for row in files:
        name = str(row.get("filename") or "")
        if _PATCH_FILE.fullmatch(name) and _renumbered_patch(row):
            continue
        own.append(name)
        if row.get("previous_filename"):
            own.append(str(row["previous_filename"]))
        if _PATCH_FILE.fullmatch(name):
            inner.extend(_patch_inner_paths(row) or [])
    return [path for path in own if path], [path for path in inner if path]


def look_paths(files: list[dict[str, Any]]) -> list[str]:
    """The paths ``ae-merge`` checks (its ``CHECK_PATHS``): both lists of :func:`gate_paths`."""
    own, inner = gate_paths(files)
    return own + inner


def changed_paths(repo: str, number: int, head: str) -> tuple[list[str], list[str]] | None:
    """:func:`gate_paths` of *repo*#*number* at *head*, as :func:`needs_look` last read them in
    the background; ``None`` when that head's files are not read yet."""
    kept = _look_paths.get((repo.lower(), number))
    return (kept[1], kept[2]) if kept is not None and kept[0] == head else None


def needs_look_of(
    labels_on_pull: Iterable[str], paths: Iterable[str], ui_paths: Iterable[str]
) -> bool:
    """Whether the UI look gate (gate 11 of ``ae-merge``) would ask for a pull request with
    these labels and checked *paths* (:func:`look_paths`): a label named ``needs-look`` (any
    case), or a path matching a ``ui_paths`` glob."""
    if any(name.lower() == "needs-look" for name in labels_on_pull):
        return True
    regexes = [glob_regex(glob) for glob in ui_paths]
    return any(regex.fullmatch(path) for path in paths for regex in regexes)


def needs_look(
    settings: github.GitHubSettings,
    repo: str,
    number: int,
    head: str | None,
    policy: tuple[str, ...] | None,
) -> bool | None:
    """Whether the UI look gate would ask for *repo*#*number* at *head* (:func:`needs_look_of`),
    from a cache re-read in the background: at once for a head not tried yet, else at most
    every :data:`LOOK_TTL_S`, a failed read included, the try stamped under *head* itself so a
    stale card head cannot start a read on every poll. The changed files are read once per head
    (they change at one head only with a base change); a re-read checks the labels again. The
    answer is served only for the head GitHub reported, so ``None`` when not read yet, when
    *policy* (``git_mode.look_policy``) is missing, when the read failed, when the head moved
    during the read or the list is cut off at GitHub's 3,000 files. The fact only chooses which
    button label shows; ``ae-merge`` reads the look itself and never this."""
    if head is None or policy is None:
        return None
    key = (repo.lower(), number)
    held = _looks.get(key)
    current = held is not None and held[0] == head and held[1] == policy
    tried = _look_tries.get(key)
    due = (
        tried is None
        or time.monotonic() - tried[0] >= LOOK_TTL_S
        or ((tried[1] != head or tried[2] != policy) and not current)
    )
    if due:
        running = _look_reads.get(key)
        loop = asyncio.get_running_loop()
        if running is None or running.done() or running.get_loop() is not loop:
            generation = _card_generation
            # Stamped now, so a slow or failing read is not started again on the next poll.
            _look_tries[key] = (time.monotonic(), head, policy)

            @github_callers.labelled(github_callers.CARDS)
            async def run() -> None:
                try:
                    with github_reader.sparing_the_bot():
                        async with github.GitHubClient(settings) as client:
                            pull = await client.pull(repo, number)
                            read_head = str((pull.get("head") or {}).get("sha") or "")
                            kept = _look_paths.get(key)
                            if kept is not None and kept[0] == read_head:
                                own, inner = kept[1], kept[2]
                            else:
                                own, inner = gate_paths(await client.pull_files(repo, number))
                                # The pull and its files are read at different moments: read the
                                # pull again and drop the answer if its head moved meanwhile.
                                pull = await client.pull(repo, number, conditional=False)
                                if str((pull.get("head") or {}).get("sha") or "") != read_head:
                                    raise github.GitHubError(
                                        "the head moved while its files were read"
                                    )
                except github.HeldBack:
                    return  # the fact stays as it was until the next try
                except Exception as exc:  # noqa: BLE001 (a background task must not raise unobserved)
                    _logger.warning(
                        "prs: reading the files of %s#%s failed: %s",
                        repo,
                        number,
                        type(exc).__name__,
                    )
                    if generation == _card_generation:
                        _looks.pop(key, None)
                    return
                names = [
                    str(row.get("name") or "")
                    for row in pull.get("labels") or []
                    if isinstance(row, dict)
                ]
                if generation == _card_generation and read_head:
                    _look_paths[key] = (read_head, own, inner)
                    _looks[key] = (read_head, policy, needs_look_of(names, own + inner, policy))

            _look_reads[key] = loop.create_task(run())
    entry = _looks.get(key)
    return entry[2] if entry is not None and entry[0] == head and entry[1] == policy else None


def _settings_plan(settings: github.GitHubSettings, repo: str, number: int) -> dict[str, int]:
    """:func:`_card_plan` for a read that opens its own client."""
    whose = partial(github.count_key, settings)
    return _card_plan(whose, settings.token, repo, number, github.moved_name(settings, repo))


def _refresh_due(
    settings: github.GitHubSettings,
    repo: str,
    number: int,
    held: tuple[float, dict[str, Any]] | None,
) -> bool:
    """Whether a list may re-read this card in the background now (:func:`_held_by`)."""
    if held is not None and time.monotonic() - held[0] < _card_ttl(held[1]):
        return False  # most cards of a long list: nothing to plan
    plan = _settings_plan(settings, repo, number)
    return _held_by(plan, (repo.lower(), number), held) is None


def _refresh_card_later(settings: github.GitHubSettings, repo: str, number: int) -> None:
    """Re-read one list card in the background; the held card is served meanwhile.

    One read per card at most. A failure keeps the held card and is listed in
    ``errors`` beside it until a read succeeds; any other exception is logged
    by class name, never raised unobserved.
    """
    key = (repo.lower(), number)
    running = _card_refreshes.get(key)
    loop = asyncio.get_running_loop()
    if running is not None and not running.done() and running.get_loop() is loop:
        return
    generation = _card_generation
    started = time.monotonic()  # as in read_card

    @github_callers.labelled(github_callers.CARDS)
    async def run() -> None:
        try:
            with github_reader.sparing_the_bot(settings.token not in plan):
                async with github.GitHubClient(settings) as client:
                    card = await _read_card_now(client, repo, number)
        except github.HeldBack:
            return  # the held card stays, as for one that was not due
        except github.GitHubError as exc:
            if generation == _card_generation:
                _card_errors[key] = str(exc)
            return
        except Exception as exc:  # noqa: BLE001 (a background task must not raise unobserved)
            _logger.warning("prs: re-reading %s#%s failed: %s", repo, number, type(exc).__name__)
            if generation == _card_generation:
                _card_errors[key] = f"{type(exc).__name__}"
            return
        if generation == _card_generation:
            _cards[key] = (started, card)
            _card_errors.pop(key, None)
            _written.discard(key)

    # Claimed before the task runs, so a list that starts many counts each one.
    plan = _settings_plan(settings, repo, number)
    _count(github_budget.claim, plan)
    task = loop.create_task(run(), name=f"ae-prs:card:{repo}#{number}")
    _card_refreshes[key] = task

    def done(finished: asyncio.Task[None]) -> None:
        _count(github_budget.release, plan)
        if _card_refreshes.get(key) is finished:
            del _card_refreshes[key]

    task.add_done_callback(done)


def forget(repo: str, number: int) -> None:
    """Drop one card after a PR write, and refresh the scan on its next read.

    Background reads started before the write cannot replace the new card.
    """
    global _card_generation
    key = (repo.lower(), number)
    _card_generation += 1
    _written.add(key)
    _cards.pop(key, None)
    _noted.pop(key, None)
    _card_errors.pop(key, None)
    pr_compliance.forget(repo, number)
    github.forget_failures(repo, number)
    _scan.mark_stale()


# ── which pull requests the sessions track ─────────────────────────────


def _session_ref(conv: Conversation) -> dict[str, Any]:
    return {
        "id": conv.id,
        "title": sessions.display_title(conv),
        "status": labels.status_of(conv.labels),
    }


def _session_error(conv: Conversation, reason: str) -> dict[str, str]:
    """A session whose tracked list was not read: its id, its title and the bare reason."""
    return {"session_id": conv.id, "title": sessions.display_title(conv), "message": reason}


async def tracked_by_session(
    rows: Iterable[Conversation],
    fetch: LoopbackGet,
    *,
    cap: int | None | Literal["default"] = "default",
    pending: Collection[str] = (),
    waiting: bool = False,
    post: merge_watch.Post | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, str]], int]:
    """Every tracked pull request URL, with the sessions that track it.

    Every session read is also recorded in the Git mode store (:func:`_record_floors`): it
    tracks exactly the pull requests it listed, and each one's floor takes its lead's mode, so
    the gate answers from the store and a later move between chats cannot lower a mode. A
    session that could not be read keeps its records.

    The lists are the short ones (:mod:`ae_omni_policies.tracked_read`): no GitHub call. An
    active chat with an empty one gets a full read, a few per call and rarely; until one
    worked, the chat is an error here, never an empty list. Only a full read that worked, in
    this call, clears a chat's records (2026-12-23): an empty short list leaves them, and what
    a user detaches is taken off by the route itself (:mod:`.git_mode_guard`).

    :param rows: Top-level sessions, newest first; the first *cap* are read (``None``: all;
        by default :data:`MAX_SESSIONS`).
    :param pending: Archived or reference sessions that still work (quiet scheduled runs not
        yet judged): they get a full read like an active one.
    :param waiting: Somebody waits for these few sessions' answer: each may be read in full
        now, whatever its status, under :meth:`tracked_read.FullReads.start_now`'s limit.
    :param fetch: GET a server path as the caller (the router's loopback).
    :param post: Post a server note into a chat (the background scan only,
        :mod:`ae_omni_policies.git_mode_say`).
    :returns: ``(url -> [session refs], errors, sessions scanned)``. A session whose panel
        answered something that is not a JSON object is an error too.
    """
    if cap == "default":
        cap = MAX_SESSIONS  # read at call time, so a changed limit takes effect
    chosen = list(rows) if cap is None else list(rows)[:cap]
    gate = asyncio.Semaphore(SCAN_CONCURRENCY)
    by_url: dict[str, list[dict[str, Any]]] = {}
    errors: list[dict[str, str]] = []
    read: dict[str, dict[str, str]] = {}
    queue = tracked_read.full_reads

    def unread(conv: Conversation, reason: str) -> None:
        # A 404 means the session's workspace is gone; a 503 from a closed session means its
        # runner is. Either has nothing live to track, and its row would read "Read failed"
        # for ever (2026-12-08). It stays in ``errors`` (the merge watcher and the finished
        # list read it as unread) marked ``quiet``; only the panel's list leaves it out. So
        # does a chat with an empty list whose branch is not checked (2026-12-23). A
        # 503 from a parked or working session still shows: runner and host both offline.
        closed = labels.status_of(conv.labels) == labels.REFERENCE
        hide = reason in ("404", tracked_read.NOT_YET, tracked_read.CLOSED) or (
            reason == "503" and closed
        )
        errors.append(_session_error(conv, reason) | ({"quiet": "1"} if hide else {}))

    def looks(conv: Conversation) -> bool:
        return waiting or conv.id in pending or not tracked_read.quiet(conv)

    def not_checked(conv: Conversation) -> None:
        unread(conv, tracked_read.NOT_YET if looks(conv) else tracked_read.CLOSED)

    async def one(conv: Conversation, attempt: int | None = None) -> bool:
        """Read one chat's list, in full for an *attempt*; ``True`` when the registry lists
        nothing, which only a full read can confirm."""
        async with gate:
            answer = await tracked_read.read(fetch, conv.id, full=attempt is not None)
        if attempt is not None:
            queue.finish(conv.id, attempt, answer)
        if answer.error is not None:
            unread(conv, answer.error)
            return False
        listed: dict[str, str] = {}
        for entry in answer.prs:
            url = entry.get("url")
            parsed = parse_pull_url(url) if isinstance(url, str) else None
            if isinstance(url, str) and parsed is not None:
                by_url.setdefault(url.lower(), []).append(_session_ref(conv))
                # The runner registry's relationship: only ``created`` lets a new floor start
                # at its lead's mode (git_mode.record_scan); anything else seeds Ask.
                relationship = str(entry.get("relationship") or "inferred")
                key = f"https://github.com/{parsed[0]}/pull/{parsed[1]}"
                if listed.get(key) != "created":
                    listed[key] = relationship
        if answer.prs and attempt is None:
            queue.overtake(conv.id)
        # An empty entry clears the chat's records, so only a look that worked makes one, and
        # only while nothing newer was read.
        newest = attempt is None or queue.current(conv.id, attempt)
        if listed or (answer.looked and newest):
            read[conv.id] = listed
        elif not answer.prs:
            if answer.short:
                return True
            not_checked(conv)
        return False

    empty_now = await asyncio.gather(*(one(conv) for conv in chosen))
    # Recorded before the full reads, so a slow one holds nothing back and no old list lands late.
    await _record_floors(read, post)
    read.clear()
    empty = {conv.id: conv for conv, none in zip(chosen, empty_now, strict=True) if none}
    asking = [sid for sid, conv in empty.items() if looks(conv)]
    if waiting:
        due = {sid: n for sid in asking if (n := queue.start_now(sid)) is not None}
    else:
        due = queue.take(asking)
    for session_id in empty.keys() - due.keys():
        if not queue.known(session_id):
            not_checked(empty[session_id])
    await asyncio.gather(*(one(empty[sid], attempt) for sid, attempt in due.items()))
    # A look that a newer one of the same chat has overtaken clears nothing.
    await _record_floors(
        {sid: found for sid, found in read.items() if found or queue.current(sid, due[sid])},
        post,
    )
    return by_url, errors, len(chosen)


async def _record_floors(
    read: dict[str, dict[str, str]], post: merge_watch.Post | None = None
) -> None:
    """Record what each read session tracks in the Git mode store (:func:`git_mode.record_scan`).
    A store that cannot be saved is logged: the gate's own read then fails closed. With *post*,
    a chat whose ``created`` claim was refused may be told why (:mod:`.git_mode_say`)."""
    from omnigent.runtime import get_conversation_store

    from ae_omni_policies import git_mode, git_mode_created, git_mode_say

    if not read:
        return
    try:
        state = git_mode.shared_state()
        claimed: dict[str, set[str]] = {}
        for sid, tracked in read.items():
            for pr, rel in tracked.items():
                if rel == "created":
                    claimed.setdefault(pr, set()).add(sid)
        confirmed: dict[str, set[str]] = {}
        deferred: set[str] = set()
        refused: list[tuple[str, str]] = []
        since = 0.0
        if claimed:
            # Stored before any floor of this pass is made (git_mode.note_since).
            since = await asyncio.to_thread(git_mode.note_since, state)
            # A ``created`` claim widens a new floor, or lifts the claimant lead's own seed
            # (2026-12-14), only with GitHub's confirmation, passed to the store as evidence;
            # one GitHub cannot decide now waits for the next pass (git_mode_created,
            # 2026-12-11). unseeded() collects expired floors first.
            fresh = await asyncio.to_thread(git_mode.unseeded, state, claimed, claimants=claimed)
            confirmed, deferred = await git_mode_created.confirm_read(
                read, fresh, git_mode_created.github_pull
            )
            refused = [
                (sid, pr)
                for pr in sorted(fresh - deferred - set(confirmed))
                for sid in sorted(claimed[pr])
            ]
        await asyncio.to_thread(
            git_mode.record_scan,
            state,
            get_conversation_store(),
            read,
            **await git_mode_created.with_claimed(state, read, confirmed, deferred),
        )
    except Exception:  # noqa: BLE001 (a scan never fails on the store; the gate's read fails closed)
        _logger.warning("git mode: could not record what a scan read", exc_info=True)
        return
    if post is not None:
        await git_mode_say.say_unclaimed(state, refused, since, post)


async def scan(
    fetch: LoopbackGet, *, fresh: bool = False, user: str | None = None
) -> dict[str, Any]:
    """The tracked-PR map for *user*, stale-while-revalidate (2026-09-26).

    Under :data:`SCAN_TTL_S` old it is served as is; older, it is served at
    once while one background scan replaces it; only the first scan after a
    server start is awaited. *fresh* awaits a scan (sharing one in flight).
    A background scan that fails keeps the last map and adds
    ``refresh_error``. Only the sessions *user* may open are read, and the map
    is kept per user (2026-10-28); ``None`` reads every session.
    """

    async def load() -> dict[str, Any]:
        rows = await asyncio.to_thread(lambda: sessions.list_top_level(accessible_by=user))
        by_url, errors, scanned = await tracked_by_session(rows, fetch)
        return {"by_url": by_url, "errors": errors, "scanned": scanned}

    answer = await _scan.get(user, load, fresh=fresh)
    failed = _scan.last_error(user)
    return answer if failed is None else {**answer, "refresh_error": failed}


def cached_trackers() -> dict[tuple[str, int], set[str]]:
    """``(repo, number) -> ids of the sessions that track it``, from every scan already held.

    Never a read (2026-11-30, the progress view): a pull request no held scan names is absent.
    """
    out: dict[tuple[str, int], set[str]] = {}
    for user in _scan.held_keys():
        held = _scan.peek(user) or {}
        for url, refs in (held.get("by_url") or {}).items():
            parsed = parse_pull_url(url) if isinstance(url, str) else None
            if parsed is None:
                continue
            out.setdefault(parsed, set()).update(
                ref["id"]
                for ref in refs
                if isinstance(ref, dict) and isinstance(ref.get("id"), str)
            )
    return out


def _matches(url: object, repo: str, number: int) -> bool:
    parsed = parse_pull_url(url) if isinstance(url, str) else None
    return parsed is not None and parsed == (repo.lower(), number)


async def tracking_sessions(
    fetch: LoopbackGet, repo: str, number: int, *, user: str | None, fresh: bool = False
) -> list[str]:
    """Ids of the sessions *user* may open (at scan time) that track pull request *number*.

    From the per-user scan, which may be stale up to :data:`SCAN_MAX_STALE_S`: it says
    where to look, never that access still holds; the caller checks that per session.
    """
    tracked = await scan(fetch, fresh=fresh, user=user)
    return [
        ref["id"]
        for url, refs in tracked["by_url"].items()
        if _matches(url, repo, number)
        for ref in refs
    ]


async def session_track(fetch: LoopbackGet, session_id: str, repo: str, number: int) -> str | None:
    """How session *session_id* tracks the pull request (the registry relationship: ``created``,
    ``worked_on``, ``attached`` or ``inferred``, ``inferred`` when the panel names none), asked
    of its GitHub panel route; ``None`` when it does not track it or the panel cannot be read."""
    answer = await tracked_read.read(fetch, session_id)
    if answer.short and not answer.prs:
        # Known only from the chat's branch, perhaps. Somebody waits: look now, whatever the
        # chat's status, unless a full read started under a minute ago.
        attempt = tracked_read.full_reads.start_now(session_id)
        if attempt is None:
            return None
        answer = await tracked_read.read(fetch, session_id, full=True)
        tracked_read.full_reads.finish(session_id, attempt, answer)
    for entry in answer.prs:
        if _matches(entry.get("url"), repo, number):
            rel = entry.get("relationship")
            return rel if rel in ("created", "worked_on", "attached", "inferred") else "inferred"
    return None


async def session_tracks(fetch: LoopbackGet, session_id: str, repo: str, number: int) -> bool:
    """Whether session *session_id* tracks the pull request, asked of its GitHub panel route."""
    return await session_track(fetch, session_id, repo, number) is not None


_fresh_scans: dict[str | None, float] = {}


def fresh_scan_allowed(user: str | None) -> bool:
    """Whether *user* may force a re-scan now: one per :data:`FRESH_SCAN_GAP_S` (2026-10-28).

    Call :func:`note_fresh_scan` when the scan finishes; a failed or empty scan that
    never got that far does not use up the gap.
    """
    last = _fresh_scans.get(user)
    return last is None or time.monotonic() - last >= FRESH_SCAN_GAP_S


def note_fresh_scan(user: str | None) -> None:
    """Record that *user*'s forced re-scan has finished."""
    _fresh_scans[user] = time.monotonic()


async def open_pull_requests(
    fetch: LoopbackGet, *, fresh: bool = False, user: str | None = None
) -> dict[str, Any]:
    """``GET /v1/ae/prs``: every open pull request any session tracks, as cards.

    Always a 200 when the token is set: a session that could not be read and a
    pull request that could not be read are listed in ``errors`` beside the
    cards that could.
    """
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return {"configured": False, "note": NOT_CONFIGURED, "items": [], "errors": []}
    tracked = await scan(fetch, fresh=fresh, user=user)
    errors: list[dict[str, Any]] = [
        {
            "session_id": row["session_id"],
            "title": row.get("title", ""),
            "reason": row["message"],
            "message": f"session not read: {row['message']}",
        }
        for row in tracked["errors"]
        if not row.get("quiet")
    ]
    if tracked.get("refresh_error"):
        errors.append(
            {
                "message": "which sessions track what was not re-read "
                f"({tracked['refresh_error']}); showing the last scan"
            }
        )
    wanted = [(url, parse_pull_url(url)) for url in tracked["by_url"]]
    async with github.GitHubClient(settings) as client:

        async def one(url: str, repo: str, number: int) -> dict[str, Any] | None:
            key = (repo.lower(), number)
            held = _cards.get(key)
            if held is not None:
                # Stale-while-revalidate (2026-09-26): the held card now, a
                # fresh one on a later poll. Merge re-reads the gate fresh.
                if _refresh_due(settings, repo, number, held):
                    _refresh_card_later(settings, repo, number)
                card = held[1]
                failed = _card_errors.get(key)
                if failed:
                    message = f"showing the last read; re-reading failed: {failed}"
                    errors.append({"url": url, "message": message})
                return {**card, "sessions": tracked["by_url"][url]}
            if known_merged(repo, number) is not None:
                return None  # this list holds open ones only
            try:
                card = await read_card(client, repo, number)
            except github.GitHubError as exc:
                errors.append({"url": url, "message": str(exc)})
                return None
            return {**card, "sessions": tracked["by_url"][url]}

        cards = await asyncio.gather(
            *(one(url, *parsed) for url, parsed in wanted if parsed is not None)
        )
    items = [card for card in cards if card is not None and card["state"] == "open"]
    # An open pull request of a moved repository is a line, never a row: every list built from
    # these rows offers a merge, and what a chat may merge is kept under the old name. Tracked
    # under its new name too, that row says it all.
    listed = {(card["repo"], card["number"]) for card in items}
    for card in items:
        new = card.get("moved_to")
        if new and (new.lower(), card["number"]) not in listed:
            message = f"this repository moved to {new}; open the pull request there"
            errors.append({"url": card["url"], "message": message})
    items = [card for card in items if not card.get("moved_to")]
    items.sort(key=lambda card: str(card.get("updated_at") or ""), reverse=True)
    return {
        "configured": True,
        "items": items,
        "errors": errors,
        "sessions_scanned": tracked["scanned"],
    }


__all__ = [
    "CARD_TTL_S",
    "CODE_GITHUB_FAILED",
    "CODE_HEAD_MOVED",
    "CODE_MERGE_BLOCKED",
    "CODE_MERGE_REFUSED",
    "CODE_NOT_CONFIGURED",
    "MERGE_SCOPES_HINT",
    "NOT_CONFIGURED",
    "ci_summary",
    "forget",
    "fresh_scan_allowed",
    "merge_gate",
    "merge_methods",
    "mergeability",
    "note_fresh_scan",
    "note_pull",
    "noted_head",
    "open_pull_requests",
    "parse_pull_url",
    "read_card",
    "recommend_merge_method",
    "reset_cache",
    "review_summary",
    "scan",
    "session_track",
    "session_tracks",
    "tracked_by_session",
    "tracking_sessions",
    "valid_repo",
]
