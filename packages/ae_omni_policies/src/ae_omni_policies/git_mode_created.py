"""Confirm on GitHub that a chat really created the pull request it says it created
(2026-12-11, Git mode round 5).

Upstream's runner registry marks a pull request ``created`` from any tool output that prints
its URL after a ``gh pr create`` command (``gh pr create --help`` followed by an ``echo``, or
an "already exists" message piped through ``tail``, both qualify). In Git mode a ``created``
tracker lets a new floor start at its lead's mode instead of the ``ask`` seed, so that claim
is checked before it counts:

1. GitHub's ``created_at`` for the pull request is after the chat's own creation time.
2. The pull request's head branch equals the chat's branch: the one the server recorded when
   it made the chat's worktree (``Conversation.git_branch``), else the ``ae.branch`` label the
   AE create route wrote when it created the chat (2026-12-12; helpers work in worktrees the
   lead made by shell, so they have no ``git_branch``). The runner's GitHub panel is not used:
   once a chat tracks a pull request, the panel reports that pull request's own head branch,
   which would make the check compare the pull request with itself (the round-5 reason for not
   using the label; it does not apply to a label the server wrote at create). The label counts
   only for a chat created at or after :data:`LABEL_SINCE`, whose ``ae.repo`` label (when it
   has one) names the pull request's base repository, and whose pull request's earliest commit
   was authored after the chat was created (so a helper handed a shared branch whose pull
   request someone else opened is not its creator). A chat with neither a branch nor a
   qualifying label has nothing to compare, so its claim is not confirmed.
3. The head branch lives in the base repository (``head.repo.full_name`` equals
   ``base.repo.full_name``), so a fork's branch of the same name does not count (round 6).

Branch claims and the full evidence rule (2026-12-14). A lead that makes its worktrees by shell
has no ``git_branch`` and no server-written label, so it claims its branch with the server
(``claim_branch``; :func:`git_mode.put_claim`) before its first commit. Chat S created pull
request P only when all of these hold:

1. S's registry relationship for P is ``created``, or it is ``worked_on`` or ``attached``
   (:data:`git_mode.BY_CLAIM`, 2026-12-31: a ``gh pr create`` inside a longer command is
   recorded that way) and S itself holds a live, uncontested claim for P's base repository,
   unbound or bound to P (:func:`with_claimed`, read from the store before any GitHub call).
   For those two only S's own claim for P's branch can answer yes: not one bound to an earlier,
   closed pull request (someone else may have reused the branch), a claim of another session on
   its chain, a ``git_branch``, the label or a quiet run. ``inferred`` and ``card`` never count.
2. A branch source on S's stored chain names P's ``head.ref``: a server ``git_branch``, a branch
   claim, the owner-stored quiet-run branch, or S's own ``ae.branch`` label as above. A
   ``git_branch`` counts only when its session's ``ae.repo`` label names P's base repository
   (the server keeps no worktree origin, so without the label it does not count). A claim
   counts only for P's base repository, uncontested, written while GitHub had no such branch,
   and unbound or bound to P (:func:`git_mode.bind_claim` binds it to the first P confirmed).
   The label counts only for a pull request opened before :data:`LABEL_UNTIL`, which closes the
   hole where an agent writes that label itself.
3. P's head repository equals its base repository.
4. P was opened after S was created and after the claim's ``at``.
5. P's own commits were all authored after the claim's ``at`` (label: P's earliest commit after S
   was created). Own (2026-12-31) means on none of the base repository's protected long-lived
   branches: GitHub also lists what a merge of ``main`` brought in, and those old commits say
   nothing about who made the branch (:func:`_own_since`). No own commit is a no. Commit dates
   can be forged, so this is a cheap filter, not a defence.
6. P's author (``user.login``) is one of the agent logins the server is configured with
   (:data:`AGENT_LOGINS_ENV`), or the quiet run's stored bot account; unset, nothing is
   confirmed. A squatted claim then cannot lift a human's or another bot's pull request.

Any check failing, or the chat or its branch unknown, is a definite no: the floor seeds
``ask``. A definite answer is remembered per chat and pull request (the facts it rests on do
not change) for :data:`REMEMBER_S`. GitHub unreadable, the scan's read budget spent
(:data:`git_mode_pulls.SCAN_BUDGET`) or the chat store unreadable is no answer at all: the
scan leaves that pull request as it is and asks again next pass (round 6, 2026-12-11).
At most :data:`CONCURRENCY` checks run at once.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Any

from ae_omni_policies import git_mode_pulls, labels

_logger = logging.getLogger(__name__)

REMEMBER_S = 3600.0
REMEMBER_MAX = 1024
CONCURRENCY = 4
#: Commits GitHub answers per page; a list this long may be cut off.
COMMITS_PAGE = 100
#: Long-lived branches one check compares with, one GitHub call each.
MAX_LONG_LIVED = 4

#: 2026-12-12T19:00:00Z. Chats created earlier were migrated to Merge when ready, and their
#: ``ae.branch`` labels must not become claimants.
LABEL_SINCE = 1797102000.0
#: 2026-12-15T00:00:00Z, the branch claims deploy. The ``ae.branch`` label counts only for a
#: pull request opened before it; after it, a branch claim is the evidence.
LABEL_UNTIL = 1797292800.0
#: The server setting naming the GitHub logins its agents open pull requests as (comma
#: separated, any case). Unset or empty: no created claim is confirmed (rule 6).
AGENT_LOGINS_ENV = "AE_GIT_MODE_AGENT_LOGINS"

_SHA = re.compile(r"[0-9a-f]{40}")

PullFetch = Callable[[str], Awaitable[dict[str, Any] | None]]

#: (session, pull request, own claim only): a no for an ``attached`` row never answers for a
#: later ``created`` one.
_held: dict[tuple[str, str, bool], tuple[float, bool]] = {}


def reset() -> None:
    """Forget every remembered answer (tests)."""
    _held.clear()


def _epoch(raw: object) -> float | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _repo_of(side: object) -> str | None:
    repo = side.get("repo") if isinstance(side, Mapping) else None
    name = repo.get("full_name") if isinstance(repo, Mapping) else None
    return name.lower() if isinstance(name, str) and name else None


def _head_ref(pull: Mapping[str, Any]) -> str | None:
    head = pull.get("head")
    ref = head.get("ref") if isinstance(head, Mapping) else None
    return ref if isinstance(ref, str) and ref else None


def agent_logins(environ: Mapping[str, str] | None = None) -> frozenset[str]:
    """The agent logins :data:`AGENT_LOGINS_ENV` names, lower case; empty when unset."""
    raw = (os.environ if environ is None else environ).get(AGENT_LOGINS_ENV) or ""
    return frozenset(part.strip().lower() for part in raw.split(",") if part.strip())


def _login(pull: Mapping[str, Any]) -> str | None:
    user = pull.get("user")
    login = user.get("login") if isinstance(user, Mapping) else None
    return login.lower() if isinstance(login, str) and login else None


def _label(conv: Any, key: str) -> str | None:
    found = getattr(conv, "labels", None)
    return labels.label(found, key) if isinstance(found, Mapping) else None


def chat_branch(conv: Any) -> tuple[str, bool] | None:
    """The branch chat *conv* is for and whether it came from the ``ae.branch`` label:
    ``Conversation.git_branch`` first (today's rules), else the label for a chat created at or
    after :data:`LABEL_SINCE`. ``None`` when the chat has neither."""
    if conv is None:
        return None
    branch = getattr(conv, "git_branch", None)
    if branch:
        return branch, False
    named = _label(conv, labels.BRANCH)
    born = getattr(conv, "created_at", None)
    if named and isinstance(born, (int, float)) and float(born) >= LABEL_SINCE:
        return named, True
    return None


def matches(conv: Any, pull: Mapping[str, Any] | None) -> bool:
    """Whether GitHub's *pull* was opened after chat *conv* was created, from the chat's branch
    (:func:`chat_branch`; a label's ``ae.repo`` must also name the base repository).
    ``False`` for anything missing. Does not read commits: see :func:`confirm`."""
    if conv is None or not isinstance(pull, Mapping):
        return False
    opened = _epoch(pull.get("created_at"))
    born = getattr(conv, "created_at", None)
    chosen = chat_branch(conv)
    if opened is None or not isinstance(born, (int, float)) or chosen is None:
        return False
    branch, from_label = chosen
    base = _repo_of(pull.get("base"))
    if from_label:
        if opened >= LABEL_UNTIL:
            return False  # after the claims deploy a label is no evidence (rule 2)
        repo = _label(conv, labels.REPO)
        if repo and repo.lower() != base:
            return False
    same_repo = _repo_of(pull.get("head")) is not None and _repo_of(pull.get("head")) == base
    return opened > float(born) and _head_ref(pull) == branch and same_repo


def _earliest_authored(rows: object) -> float | None:
    """The earliest commit author date in a commits page, or ``None`` when the page is empty
    or any commit on it has no readable author date (malformed evidence: no answer)."""
    if not isinstance(rows, list) or not rows:
        return None
    dates: list[float] = []
    for row in rows:
        commit = row.get("commit") if isinstance(row, Mapping) else None
        author = commit.get("author") if isinstance(commit, Mapping) else None
        at = _epoch(author.get("date") if isinstance(author, Mapping) else None)
        if at is None:
            return None
        dates.append(at)
    return min(dates)


async def github_pull(url: str) -> dict[str, Any] | None:
    """GitHub's record of canonical pull request URL *url*, or ``None`` when it cannot be
    read (the default *fetch* for :func:`confirm_read`)."""
    from ae_omni_policies import github, prs

    parsed = prs.parse_pull_url(url)
    settings = github.GitHubSettings.from_env()
    if parsed is None or not settings.configured:
        return None
    try:
        async with github.GitHubClient(settings, app_reads=False) as client:
            return await client.pull(*parsed, conditional=False)
    except github.GitHubError:
        return None


async def github_outside(key: str) -> dict[str, Any] | None:
    """What a head has that each protected long-lived branch lacks. *key* is
    ``outside:<head sha>:<canonical URL>``; answers ``{"branches": [{"name", "total",
    "commits"}]}``, one entry per protected branch of the base repository named in
    :data:`prs.LONG_LIVED_BRANCHES` or under :data:`prs.LONG_LIVED_PREFIXES` (``total`` is
    ``None`` when that comparison cannot be read), or ``None`` when the branches cannot be
    listed. Only protected ones, so a branch a chat just made hides nothing.
    At most :data:`MAX_LONG_LIVED` branches, so five GitHub calls for one unit of the scan's
    budget; leaving a branch out only makes the check stricter."""
    from ae_omni_policies import github, prs

    _, _, rest = key.partition(":")
    sha, _, url = rest.partition(":")
    parsed = prs.parse_pull_url(url)
    settings = github.GitHubSettings.from_env()
    if parsed is None or not settings.configured or not _SHA.fullmatch(sha):
        return None
    repo = parsed[0]
    found: list[dict[str, Any]] = []
    try:
        async with github.GitHubClient(settings, app_reads=False) as client:
            names = [
                name
                for name in await client.protected_branches(repo)
                if name in prs.LONG_LIVED_BRANCHES or name.startswith(prs.LONG_LIVED_PREFIXES)
            ]
            names.sort(key=lambda name: name not in prs.LONG_LIVED_BRANCHES)
            for name in names[:MAX_LONG_LIVED]:
                total: int | None = None
                rows: list[dict[str, Any]] = []
                # Unreadable: the other branches may settle it without this one.
                with contextlib.suppress(github.GitHubError):
                    total, rows = await client.commits_outside(repo, name, sha)
                found.append({"name": name, "total": total, "commits": rows})
    except github.GitHubError:
        return None
    return {"branches": found}


async def github_commits(key: str) -> dict[str, Any] | None:
    """The first page of commits of the pull request behind *key* (``commits:<canonical
    URL>``), as ``{"commits": [...]}``, or ``None`` when it cannot be read."""
    from ae_omni_policies import github, prs

    parsed = prs.parse_pull_url(key.removeprefix("commits:"))
    settings = github.GitHubSettings.from_env()
    if parsed is None or not settings.configured:
        return None
    try:
        async with github.GitHubClient(settings, app_reads=False) as client:
            return {"commits": await client.pull_commits(*parsed)}
    except github.GitHubError:
        return None


class _Unread(Exception):
    """The chat store could not be read: no answer this time."""


def _conversation(session_id: str) -> Any:
    from omnigent.runtime import get_conversation_store

    try:
        return get_conversation_store().get_conversation(session_id)
    except Exception as exc:
        raise _Unread(session_id) from exc


def _quiet_chain(session_id: str) -> list[str]:
    """*session_id* and every lead above it in the Git mode store's recorded parents (the
    server's own record: a helper's mode is inherited along it; the agent-writable ``ae.orch``
    labels can only make a mode stricter, so they are not read here). Blocking.

    :raises git_mode.StoreError: The store cannot be read (the caller treats that as no answer).
    """
    from ae_omni_policies import git_mode

    with git_mode.shared_state().locked() as data:
        return git_mode.stored_chain(data, session_id)


def _quiet_run_fits(session_id: str, pull: Mapping[str, Any]) -> bool:
    """For a quiet scheduled run (:mod:`ae_omni_policies.scheduled_quiet`), or a helper whose
    lead chain holds one, the pull request's author must be the task's bot account, its head
    branch the task's expected branch and its base repository the task's repository, as the
    owner stored them; labels alone can be written by the run. A run whose setting is gone
    fits nothing. ``True`` for any chat with no quiet run in its chain.

    :raises scheduled_quiet.StoreError: The table cannot be read.
    """
    return _quiet_check(session_id, pull)[1]


def _quiet_check(session_id: str, pull: Mapping[str, Any]) -> tuple[bool, bool]:
    """``(a quiet run is on the chain, the pull request fits every one)``: see
    :func:`_quiet_run_fits`. A fitting quiet run is also a branch source and an author check
    (rules 2 and 6): its bot, branch and repository are the owner's stored values.

    :raises scheduled_quiet.StoreError: The table cannot be read.
    """
    from omnigent.runtime import get_conversation_store

    from ae_omni_policies import scheduled_quiet

    store = get_conversation_store()
    user = pull.get("user")
    login = user.get("login") if isinstance(user, Mapping) else None
    present = False
    for sid in _quiet_chain(session_id):
        expected = scheduled_quiet.expectation(store, sid)
        if expected is None:
            continue
        present = True
        if not (expected.bot and expected.branch and expected.repo):
            return True, False
        if not (
            isinstance(login, str)
            and login.lower() == expected.bot.lower()
            and _head_ref(pull) == expected.branch
            and _repo_of(pull.get("base")) == expected.repo.lower()
        ):
            return True, False
    return present, True


_warned_no_logins: list[bool] = []


def _warn_no_logins() -> None:
    """Say once per process that no created claim can be confirmed (rule 6 fails closed)."""
    if not _warned_no_logins:
        _warned_no_logins.append(True)
        _logger.warning(
            "git mode: %s is not set, so no chat is confirmed as the creator of a pull "
            "request and every new one starts at Ask; set it to the GitHub login the agents "
            "open pull requests as",
            AGENT_LOGINS_ENV,
        )


class _Undecided(Exception):
    """Something the evidence rests on cannot be read now: no answer this time."""


def _chain_branches(chain: list[str]) -> set[tuple[str, str | None]]:
    """``(git_branch, repository)`` of every session on *chain* with a server-recorded
    ``git_branch`` (rule 2); the repository is the session's ``ae.repo`` label, lower case, or
    ``None`` when it has none (the server keeps no worktree origin). Blocking.

    :raises _Unread: A chat on the chain cannot be read.
    """
    found: set[tuple[str, str | None]] = set()
    for sid in chain:
        conv = _conversation(sid)
        branch = getattr(conv, "git_branch", None) if conv is not None else None
        if isinstance(branch, str) and branch:
            repo = _label(conv, labels.REPO)
            found.add((branch, repo.strip().lower() if repo else None))
    return found


async def _earliest(pr: str, commits: PullFetch | None) -> float:
    """The earliest author date on *pr*'s first page of commits.

    :raises _Undecided: Unreadable, the budget spent, an empty page or an unreadable date.
    """
    read = await git_mode_pulls.read(f"commits:{pr}", commits or github_commits, budget="scan")
    if read.pull is None:
        raise _Undecided("commits")
    first = _earliest_authored(read.pull.get("commits"))
    if first is None:
        raise _Undecided("commit dates")
    return first


def _by_sha(rows: list[Any]) -> dict[str, Any]:
    """Commit rows by SHA.

    :raises _Undecided: A row has no full SHA, or two rows share one.
    """
    found: dict[str, Any] = {}
    for row in rows:
        sha = row.get("sha") if isinstance(row, Mapping) else None
        if not isinstance(sha, str) or not _SHA.fullmatch(sha) or sha in found:
            raise _Undecided("commit shas")
        found[sha] = row
    return found


async def _own_since(
    pr: str,
    pull: Mapping[str, Any],
    since: float,
    commits: PullFetch | None,
    outside: PullFetch | None,
) -> bool:
    """Whether *pr*'s own commits (rule 5) were all authored after *since*, and there is one.

    When every commit of a whole list is newer, that is the answer. Otherwise the list may hold
    commits a merge brought in, so only those that no protected long-lived branch has are kept.
    A list cut off at :data:`COMMITS_PAGE` could hide an old one, so it settles nothing: a
    branch with more than that many commits of its own is a no.

    :raises _Undecided: Something it rests on cannot be read now, or the reads are of two heads.
    """
    head = pull.get("head")
    sha = head.get("sha") if isinstance(head, Mapping) else None
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise _Undecided("head")
    read = await git_mode_pulls.read(f"commits:{pr}", commits or github_commits, budget="scan")
    listed = (read.pull or {}).get("commits")
    first = _earliest_authored(listed)
    if first is None:
        raise _Undecided("commits")
    whole = []
    if len(listed) < COMMITS_PAGE:
        whole.append(_by_sha(listed))
        if sha not in whole[0]:
            raise _Undecided("head")  # pushed between the two reads
        if first > since:
            return True
    key = f"outside:{sha}:{pr}"
    read = await git_mode_pulls.read(key, outside or github_outside, budget="scan")
    if read.pull is None:
        raise _Undecided("long-lived branches")
    # Its own branch may be long-lived by name (release/x): it holds all of its commits.
    branches = [b for b in read.pull["branches"] if b["name"] != _head_ref(pull)]
    compared = [_by_sha(b["commits"]) for b in branches if b["total"] == len(b["commits"])]
    if compared:
        whole += compared
        own = [row for at, row in whole[0].items() if all(at in rows for rows in whole)]
        first = _earliest_authored(own)
        if own and first is None:
            raise _Undecided("commit dates")
        if first is not None and first > since:
            return True
    if any(b["total"] is None for b in branches):
        raise _Undecided("long-lived branches")  # the unread one may hold the old commits
    return False


async def _decide(
    session_id: str,
    pr: str,
    conv: Any,
    fetch: PullFetch,
    pull: Mapping[str, Any] | None,
    commits: PullFetch | None,
    outside: PullFetch | None = None,
    own_claim: bool = False,
) -> tuple[bool, bool]:
    """``(answer, cacheable)`` for :func:`confirm` (the evidence rule in the module docstring).

    :raises _Undecided: Something it rests on cannot be read now.
    """
    from ae_omni_policies import git_mode

    try:
        chain, claims = await asyncio.to_thread(
            git_mode.claims_of, git_mode.shared_state(), session_id
        )
        branches = await asyncio.to_thread(_chain_branches, chain)
    except (git_mode.StoreError, _Unread) as exc:
        raise _Undecided("store") from exc
    chosen = chat_branch(conv)
    label = chosen[0] if chosen is not None and chosen[1] else None
    if own_claim:  # rule 1: only the claim this session holds itself
        branches, label = set(), None
        claims = {
            k: row
            for k, row in claims.items()
            if row["session"] == session_id and row["pr"] in (None, pr)
        }
    try:
        quiet = (await asyncio.to_thread(_quiet_check, session_id, {}))[0]
        if not (branches or claims or label or (quiet and not own_claim)):
            return False, False  # nothing to compare yet; a later read may have a branch
        if pull is None:
            read = await git_mode_pulls.read(pr, fetch, budget="scan")
            if read.pull is None:
                raise _Undecided("pull")  # GitHub unreadable or the budget spent: next pass
            pull = read.pull
        quiet_fits = quiet and (await asyncio.to_thread(_quiet_check, session_id, pull))[1]
    except _Undecided:
        raise
    except Exception as exc:  # cannot tell, so no answer this time
        _logger.warning("git mode: quiet-run table unreadable for %s", session_id)
        raise _Undecided("quiet") from exc
    head, base = _head_ref(pull), _repo_of(pull.get("base"))
    opened = _epoch(pull.get("created_at"))
    born = getattr(conv, "created_at", None)
    # Rules 3 and 4 (the chat's side), and a quiet run on the chain must fit.
    if (
        head is None
        or base is None
        or _repo_of(pull.get("head")) != base
        or opened is None
        or not isinstance(born, (int, float))
        or opened <= float(born)
        or (quiet and not quiet_fits)
    ):
        return False, True
    # Rule 6: an agent login the server names, or the quiet run's stored bot.
    logins = agent_logins()
    if not logins and not quiet:
        _warn_no_logins()
    if not (quiet or _login(pull) in logins):
        return False, True
    # A git_branch counts only for the repository its session names; unknown never counts.
    if (quiet and not own_claim) or (head, base) in branches:
        return True, True
    key = git_mode.claim_key(base, head)
    row = claims.get(key)
    if (
        row is not None
        and not row["contested"]
        and row["missing"]
        and (row["pr"] in (None, pr) or not row.get("rebound"))  # bind_claim decides a rebind
        and opened > row["at"]
    ):
        if await _own_since(pr, pull, row["at"], commits, outside):
            try:
                bound = await asyncio.to_thread(
                    git_mode.bind_claim,
                    git_mode.shared_state(),
                    key,
                    row["session"],
                    pr,
                    rebind=not own_claim,
                )
            except git_mode.StoreError as exc:
                raise _Undecided("store") from exc
            if bound:
                return True, False  # a claim can be contested later: never remembered
    if label is not None and label == head and matches(conv, pull):
        return await _earliest(pr, commits) > float(born), True
    return False, True


async def confirm(
    session_id: str,
    pr: str,
    fetch: PullFetch,
    *,
    pull: Mapping[str, Any] | None = None,
    commits: PullFetch | None = None,
    outside: PullFetch | None = None,
    own_claim: bool = False,
) -> bool | None:
    """Whether *session_id* created canonical pull request URL *pr* (the evidence rule in the
    module docstring): ``True``, ``False``, or ``None`` when it cannot be told now (GitHub
    unreadable, the scan's read budget spent, the chat store or the Git mode store unreadable).
    *pull* is GitHub's record when the caller already read it; otherwise it is read through
    :func:`git_mode_pulls.read` with *fetch* on the scan's budget. A claim or a label also reads
    the pull request's first page of commits (*commits*, default :func:`github_commits`, same
    budget), and a claim whose list holds an older commit or fills the page reads the branches
    (*outside*, default :func:`github_outside`, same budget). A claim that
    confirms is bound to *pr* (:func:`git_mode.bind_claim`). *own_claim*: only a claim
    *session_id* holds itself may answer yes (a ``worked_on`` or ``attached`` row, rule 1)."""
    key = (session_id, pr, own_claim)
    now = time.monotonic()
    held = _held.get(key)
    if held is not None and now - held[0] < REMEMBER_S:
        return held[1]
    try:
        conv = await asyncio.to_thread(_conversation, session_id)
    except _Unread:
        return None
    if conv is None:
        return False  # not remembered: a chat that reads later may have its branch then
    try:
        answer, remember = await _decide(
            session_id, pr, conv, fetch, pull, commits, outside, own_claim
        )
    except _Undecided:
        return None
    if remember:
        if len(_held) >= REMEMBER_MAX:
            _held.clear()
        _held[key] = (now, answer)
    if not answer:
        _logger.info("git mode: %s was not confirmed as the creator of %s", session_id, pr)
    return answer


async def confirm_read(
    read: Mapping[str, Mapping[str, str]],
    unseeded: set[str],
    fetch: PullFetch,
    commits: PullFetch | None = None,
) -> tuple[dict[str, set[str]], set[str]]:
    """Check every ``created`` claim in *read* (session id -> pull request URL -> registry
    relationship) on a pull request in *unseeded* (one with no floor leads yet), at most
    :data:`CONCURRENCY` at once. Answers ``(confirmed, deferred)``: pull request -> the
    sessions whose claim GitHub confirmed (the evidence :func:`git_mode.record_scan` needs to
    widen), and the pull requests with a claim that could not be decided this pass, which the
    scan leaves as they are. A definite no is in neither, so that floor seeds ``ask``."""
    claims = [
        (sid, pr)
        for sid, tracked in read.items()
        for pr, relationship in tracked.items()
        if relationship == "created" and pr in unseeded
    ]
    return await _confirm_all(claims, fetch, commits)


async def _confirm_all(
    claims: list[tuple[str, str]],
    fetch: PullFetch,
    commits: PullFetch | None,
    own_claim: bool = False,
) -> tuple[dict[str, set[str]], set[str]]:
    """:func:`confirm` for each ``(session, pull request)``, as :func:`confirm_read` answers."""
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(sid: str, pr: str) -> bool | None:
        async with gate:
            return await confirm(sid, pr, fetch, commits=commits, own_claim=own_claim)

    answers = await asyncio.gather(*(one(sid, pr) for sid, pr in claims))
    confirmed: dict[str, set[str]] = {}
    deferred: set[str] = set()
    for (sid, pr), answer in zip(claims, answers, strict=True):
        if answer is True:
            confirmed.setdefault(pr, set()).add(sid)
        elif answer is None:
            deferred.add(pr)
    return confirmed, deferred


def _own_claim_rows(state: Any, read: Mapping[str, Mapping[str, str]]) -> list[tuple[str, str]]:
    """The ``worked_on`` and ``attached`` rows of *read* worth asking GitHub about (rule 1),
    from the store alone: the session holds a live, uncontested claim for the pull request's
    base repository, unbound or bound to it. Blocking.

    :raises git_mode.StoreError: The store cannot be read.
    """
    from ae_omni_policies import git_mode, prs

    rows = [
        (sid, pr)
        for sid, tracked in read.items()
        for pr, relationship in tracked.items()
        if relationship in git_mode.BY_CLAIM
    ]
    if not rows:
        return []
    now = time.time()
    held: dict[str, list[tuple[str, str | None]]] = {}
    for key, row in state.snapshot()["branch_claims"].items():
        if row["contested"] or not row["missing"] or git_mode._claim_expired(row, now):
            continue
        held.setdefault(row["session"], []).append((key.partition(":")[0], row["pr"]))
    out = []
    for sid, pr in rows:
        parsed = prs.parse_pull_url(pr) if sid in held else None
        if parsed and any(
            repo == parsed[0].lower() and bound in (None, pr) for repo, bound in held[sid]
        ):
            out.append((sid, pr))
    return out


async def with_claimed(
    state: Any,
    read: Mapping[str, Mapping[str, str]],
    confirmed: Mapping[str, set[str]],
    deferred: set[str],
) -> dict[str, Any]:
    """*confirmed* and *deferred* (:func:`confirm_read`'s answer for the ``created`` rows)
    with the ``worked_on`` and ``attached`` rows the session's own claim proves (rule 1), as
    the ``confirmed`` and ``defer`` arguments of :func:`git_mode.record_scan`.

    :raises git_mode.StoreError: The store cannot be read or saved.
    """
    from ae_omni_policies import git_mode

    every = {sid: set(found) for sid, found in confirmed.items()}
    out = {"confirmed": every, "defer": set(deferred)}
    rows = await asyncio.to_thread(_own_claim_rows, state, read)
    if not rows:
        return out
    claimants: dict[str, set[str]] = {}
    for sid, pr in rows:
        claimants.setdefault(pr, set()).add(sid)
    fresh = await asyncio.to_thread(git_mode.unseeded, state, claimants, claimants=claimants)
    more, later = await _confirm_all(
        [(sid, pr) for sid, pr in rows if pr in fresh], github_pull, None, own_claim=True
    )
    for pr, sids in more.items():
        every.setdefault(pr, set()).update(sids)
    out["defer"] |= later
    return out


__all__ = [
    "AGENT_LOGINS_ENV",
    "COMMITS_PAGE",
    "CONCURRENCY",
    "LABEL_SINCE",
    "LABEL_UNTIL",
    "MAX_LONG_LIVED",
    "REMEMBER_MAX",
    "REMEMBER_S",
    "PullFetch",
    "agent_logins",
    "chat_branch",
    "confirm",
    "confirm_read",
    "github_commits",
    "github_outside",
    "github_pull",
    "matches",
    "reset",
    "with_claimed",
]
