"""In-place actions on GitHub issues in Needs you (2026-12-09, phase 2).

``POST /v1/ae/attention/issue-act`` (router.py) hands :func:`act` an item it found in the
viewer's own cached list, so the repo and the issue number always come from the server's read,
never from the request. Its own actions, each with the server's ``AE_GITHUB_TOKEN``:

- **Mark reviewed** ticks the viewer's own ``- [ ] @<login> reviewed`` line of a review
  checklist. The token acts as its own ``GET /user`` login (``AE_GITHUB_LOGIN`` is ignored here),
  and only the viewer whose ``AE_GIT_ISSUE_PEOPLE`` GitHub login is that same login may tick it.
  The body is read fresh, exactly one line may change, the edit is checked to change one line
  only, and a read after it confirms the tick.
- **Approve** comments ``/publish`` on a livestream-shorts review issue whose body (read fresh,
  unchanged since the list was read) shows at least one approved clip and every approved clip
  complete. Same rule on who: it is the token's login commenting.
- **Run prune** dispatches the pruning workflow named for the issue's label (a code constant)
  with ``execute=true`` and ``from_issue=<number>`` on the repo's default branch. It is refused
  while a run of that workflow is queued or in progress, and for six hours after the last
  dispatch for the same issue (a log under ``/data``). The workflow prunes only ids both in the
  issue's reviewed list and in its own fresh list.

An area (:mod:`ae_omni_policies.areas`) may add actions of its own, which run here too.

Every action: the fingerprint the row was drawn with must match the cached item's (409 when the
list was read again since), one action at a time per issue (409), and the author must be a bot
or a configured person. Nothing here is called for a viewer who is not an OmniGent admin.

What stays open: GitHub has no conditional PATCH for an issue body, so an edit made between the
fresh read and the PATCH is overwritten; the one-line check and the read after narrow that.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import re
import tempfile
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from ae_omni_policies import areas, git_issues, github

_logger = logging.getLogger(__name__)

#: Tests put an ``httpx.MockTransport`` here; ``None`` is the network.
TRANSPORT: httpx.AsyncBaseTransport | None = None

#: Pruning label to the workflow file Run prune dispatches. Never taken from a request.
WORKFLOWS: dict[str, str] = {
    "mailchimp-pruning": "mailchimp-monthly-pruning.yml",
    "hubspot-pruning": "hubspot-monthly-pruning.yml",
}
#: A second Run prune for the same issue waits this long after a dispatch.
BLOCK_S = 6 * 3600.0
#: Run statuses that mean a run of the workflow has not finished yet.
RUNNING = frozenset({"queued", "in_progress", "waiting", "requested", "pending"})
#: The comment Approve posts (the livestream-shorts publish watcher's command, no date: tomorrow).
PUBLISH = "/publish"
#: The publish watcher's first line on every comment it posts; such a comment is never a command.
SHORTS_BOT_MARK = "<!-- box-shorts-bot -->"
_PUBLISH_LINE = re.compile(r"^/publish(?:[ \t]+\S+)*[ \t]*(?:\r?\n|$)")
#: A failed ``GET /user`` is asked again after this long, so a list read never waits on it twice.
LOGIN_RETRY_S = 300.0
#: How long Mark reviewed waits before its one second read of the ticked body.
READ_BACK_WAIT_S = 1.0

FILE_ENV = "AE_ISSUE_ACTIONS_FILE"
FILE_NAME = "ae-issue-actions.json"
DATA_DIR = Path("/data")

CODE_CHANGED = "issue_changed"
CODE_BUSY = "issue_action_busy"
CODE_REFUSED = "issue_action_refused"
CODE_GITHUB = "issue_github_failed"
CODE_BLOCKED = "issue_prune_blocked"


class ActError(Exception):
    """An action refused or failed: the HTTP status, an error code and a sentence for the row.

    *unsure* marks a failure after a write was sent (a PATCH, a comment, a dispatch): GitHub may
    have taken it, so the page says to check the issue or run instead of "Nothing changed".
    """

    def __init__(self, status: int, code: str, message: str, *, unsure: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.unsure = unsure


# ── who the token is ─────────────────────────────────────────────────────────────────────────

_actor: dict[tuple[str, str], str] = {}
_actor_failed: dict[tuple[str, str], float] = {}


def reset() -> None:
    """Forget the token's login, failed lookups, actions in flight and done marks (tests)."""
    _actor.clear()
    _actor_failed.clear()
    _busy.clear()
    _done.clear()
    for area in areas.registered():
        area.reset()


# ── done marks ───────────────────────────────────────────────────────────────────────────────

#: How long a done action's fingerprint hides its button when the Git reread did not land in
#: time: past it, the held list has been read again on the 300 s cycle anyway.
DONE_S = 900.0
_done: dict[str, float] = {}


def mark_done(fingerprint: str) -> None:
    """Remember that the action drawn with *fingerprint* is done, so the list stops offering it
    even while the held Git answer still shows the old issue (review fix, 2026-12-09)."""
    now = time.monotonic()
    for key in [k for k, at in _done.items() if now - at >= DONE_S]:
        del _done[key]
    _done[fingerprint] = now


def is_done(fingerprint: str) -> bool:
    at = _done.get(fingerprint)
    return at is not None and time.monotonic() - at < DONE_S


def settings() -> github.GitHubSettings:
    return github.GitHubSettings.from_env()


def client(config: github.GitHubSettings) -> github.GitHubClient:
    # Its reads decide what it writes, so they are made as the account that writes.
    return github.GitHubClient(config, transport=TRANSPORT, app_reads=False)


async def actor_login(*, strict: bool = False) -> str | None:
    """The login ``AE_GITHUB_TOKEN`` acts as, from ``GET /user`` (cached per token).

    ``None`` without a token or when GitHub does not say (asked again after
    :data:`LOGIN_RETRY_S`); with *strict* a failure raises :class:`ActError` instead.
    """
    config = settings()
    if not config.configured:
        if strict:
            raise ActError(503, CODE_REFUSED, github.HOW_TO_ENABLE)
        return None
    key = (config.api_url, config.token)
    if key in _actor:
        return _actor[key]
    if not strict and time.monotonic() - _actor_failed.get(key, -1e18) < LOGIN_RETRY_S:
        return None
    try:
        async with client(config) as gh:
            login = await gh.token_login()
    except github.GitHubError as exc:
        _actor_failed[key] = time.monotonic()
        _logger.warning("issue actions: the token's login was not read (%s)", exc)
        if strict:
            raise ActError(
                502, CODE_GITHUB, f"Could not ask GitHub who the server's token is ({exc})."
            ) from exc
        return None
    _actor[key] = login
    _actor_failed.pop(key, None)
    return login


# ── the dispatch log ─────────────────────────────────────────────────────────────────────────


def _log_path() -> Path | None:
    raw = os.environ.get(FILE_ENV)
    if raw is not None:
        return Path(raw.strip()) if raw.strip() else None
    return DATA_DIR / FILE_NAME if DATA_DIR.is_dir() else None


def _read_log(path: Path) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        # An unreadable log could hide a dispatch made an hour ago: refuse rather than guess.
        raise ActError(
            503,
            CODE_REFUSED,
            f"The log of started runs ({path.name}) could not be read, so a recent run cannot be "
            "ruled out. Fix or remove the file on the server, then try again.",
        ) from exc
    entries = raw.get("dispatches") if isinstance(raw, dict) else None
    return {k: v for k, v in (entries or {}).items() if isinstance(v, dict)}


def _write_log(path: Path, entries: dict[str, dict[str, Any]]) -> None:
    tmp: str | None = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".ae-issue-actions-", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"version": 1, "dispatches": entries}, sort_keys=True))
        os.replace(tmp, path)
    except OSError as exc:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
        raise ActError(
            503,
            CODE_REFUSED,
            f"The log of started runs ({path.name}) could not be written, so nothing was started. "
            "Check the server's /data volume, then try again.",
        ) from exc


def _logged_at(entry: Any, now: float) -> float:
    """When *entry* was dispatched, at most *now*; a damaged entry counts as none (0)."""
    try:
        at = float((entry or {}).get("at") or 0)
    except (AttributeError, TypeError, ValueError):
        return 0.0
    return min(at, now) if math.isfinite(at) else 0.0


# ── the action ───────────────────────────────────────────────────────────────────────────────

_busy: set[str] = set()


def _clock(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).astimezone(git_issues.PACIFIC).strftime("%H:%M")


def _offered(item: Mapping[str, Any], action: str, step: int | None) -> str | None:
    """The fingerprint *action* was drawn with on the cached *item*; ``None``: not offered."""
    if area := areas.for_action(action):
        return area.offered(item, action, step)
    offered = item.get("act") or {}
    return offered.get("fp") if offered.get("do") == action else None


async def act(
    item: Mapping[str, Any],
    action: str,
    fingerprint: str,
    viewer: str | None,
    *,
    reference: str | None = None,
    step: int | None = None,
) -> dict[str, Any]:
    """Take *action* on the cached *item* for *viewer*; raises :class:`ActError` when refused.

    Returns ``{id, action, already, message}``; ``already`` is true when GitHub already shows it
    done (a ticked box, a ``/publish`` still waiting for the publish watcher, an area's comment).
    *reference* and *step* go with an area's own actions.
    """
    area = areas.for_action(action)
    offered = _offered(item, action, step)
    if offered is None:
        labels = {**git_issues.ACT_LABELS, **(area.action_labels if area else {})}
        name = labels.get(action, action)
        raise ActError(
            409, CODE_CHANGED, f"This issue does not offer {name} for you now; reload the list."
        )
    # An area's actions read GitHub again and answer "already" themselves.
    if offered != fingerprint or (area is None and is_done(fingerprint)):
        raise ActError(
            409,
            CODE_CHANGED,
            "The issue changed since this list was drawn; reload the list and check it again.",
        )
    state = item["state"]
    repo, number = str(state["repo"]), int(state["number"])
    key = f"{repo}#{number}"
    if key in _busy:
        raise ActError(
            409, CODE_BUSY, "Another action on this issue is still running; wait for it."
        )
    _busy.add(key)
    try:
        config = settings()
        if not config.configured:
            raise ActError(503, CODE_REFUSED, github.HOW_TO_ENABLE)
        async with client(config) as gh:
            if action == "reviewed":
                return await _mark_reviewed(gh, item, repo, number, viewer)
            if action == "approve":
                return await _approve(gh, item, repo, number, viewer)
            if area:
                return await area.act(
                    gh, item, action, repo, number, viewer, reference=reference, step=step
                )
            return await _prune(gh, item, repo, number, viewer)
    finally:
        _busy.discard(key)


def _answer(item: Mapping[str, Any], action: str, message: str, already: bool) -> dict[str, Any]:
    return {"id": item["id"], "action": action, "already": already, "message": message}


async def _as_viewer(viewer: str | None) -> str:
    """The token's login, when it is *viewer*'s own configured GitHub login; else refused."""
    me = git_issues.owner_person(viewer)
    if me is None:
        raise ActError(
            403,
            CODE_REFUSED,
            f"The server's GitHub token writes only for its owner ({git_issues.OWNER_ENV} in the "
            "server's environment, mapped in the Git card's Issue people), and that is not you. "
            "Open the issue on GitHub instead.",
        )
    actor = await actor_login(strict=True)
    if actor is None or actor.lower() != me.login.lower():
        raise ActError(
            403,
            CODE_REFUSED,
            f"The server's GitHub token acts as {actor}, not as {me.login}, so it cannot do this "
            "in your name. Open the issue on GitHub instead.",
        )
    return actor


async def _fresh(gh: github.GitHubClient, repo: str, number: int) -> dict[str, Any]:
    """The issue as GitHub has it now; an issue that is closed or a pull request is refused."""
    try:
        issue = await gh.issue(repo, number)
    except github.GitHubError as exc:
        raise ActError(502, CODE_GITHUB, f"Could not read the issue from GitHub ({exc}).") from exc
    if issue.get("state") != "open" or issue.get("pull_request"):
        raise ActError(409, CODE_CHANGED, "The issue is closed on GitHub now; reload the list.")
    user = issue.get("user") or {}
    login = str(user.get("login") or "")
    trusted = user.get("type") == "Bot" or login.lower().removesuffix("[bot]") in {
        b.lower() for b in git_issues.BOT_LOGINS
    }
    if not trusted and login.lower() not in {p.login.lower() for p in git_issues.people()}:
        raise ActError(
            403,
            CODE_REFUSED,
            f"The issue was opened by {login or 'an unknown account'}, who is not a bot or one of "
            "the Git card's Issue people, so it is not acted on from here.",
        )
    return issue


def _body(issue: Mapping[str, Any]) -> str:
    return str(issue.get("body") or "")[: git_issues.BODY_MAX]


def _same_body(
    item: Mapping[str, Any],
    issue: Mapping[str, Any],
    action: str,
    body_print: Callable[[str], str] = git_issues.body_print,
) -> None:
    """Refuse when the fresh body is not the one the row was drawn from, by *body_print*."""
    expected = git_issues.act_print(item["state"], body_print(_body(issue)), action)
    if expected != _offered(item, action, None):
        raise ActError(
            409,
            CODE_CHANGED,
            "The issue was edited on GitHub since this list was read; reload the list and check "
            "it again.",
        )


def tick_own_line(body: str, login: str) -> tuple[str, bool]:
    """``(new body, already ticked)`` with *login*'s one review line above the checklist marker
    ticked; raises :class:`ActError` unless there is exactly one such line in the producer's
    block. Only that line's ``[ ]`` changes, and the result is checked to differ in one line."""
    if git_issues.checklist(body) is None:
        raise ActError(
            409,
            CODE_CHANGED,
            "The review checklist is not at the top of the issue any more; open it on GitHub.",
        )
    marker = git_issues.checklist_marker(body)
    assert marker is not None  # checklist() found it
    lines = body[:marker].split("\n")
    own = re.compile(r"^(\s*[-*] \[)([ xX])(\] @" + re.escape(login) + r" reviewed\s*)$", re.I)
    hits = [n for n, line in enumerate(lines) if own.match(line.rstrip("\r"))]
    if len(hits) != 1:
        raise ActError(
            409,
            CODE_CHANGED,
            f"The checklist has {'no' if not hits else len(hits)} review line for @{login}; "
            "open the issue on GitHub.",
        )
    return _tick_line(body, hits[0], own)


def _tick_line(body: str, n: int, box: re.Pattern[str]) -> tuple[str, bool]:
    """``(new body, already ticked)`` with line *n*, which *box* matches as (before, mark, after),
    ticked. The result is checked to differ in that one line."""
    lines = body.split("\n")
    m = box.match(lines[n].rstrip("\r"))
    assert m is not None
    if m.group(2) != " ":
        return body, True
    cr = "\r" if lines[n].endswith("\r") else ""
    lines[n] = f"{m.group(1)}x{m.group(3)}{cr}"
    new = "\n".join(lines)
    before, after = body.split("\n"), new.split("\n")
    changed = [i for i, (a, b) in enumerate(zip(before, after, strict=False)) if a != b]
    if len(before) != len(after) or changed != [n]:
        raise ActError(500, CODE_REFUSED, "The edit would change more than one line; not sent.")
    return new, False


async def _mark_reviewed(
    gh: github.GitHubClient, item: Mapping[str, Any], repo: str, number: int, viewer: str | None
) -> dict[str, Any]:
    login = await _as_viewer(viewer)
    issue = await _fresh(gh, repo, number)
    body = str(issue.get("body") or "")
    if len(body) > git_issues.BODY_MAX:
        raise ActError(409, CODE_REFUSED, "The issue is too long to edit from here; open it.")
    new, already = tick_own_line(body, login)
    if already:
        return _answer(item, "reviewed", "Your box was already ticked on GitHub.", True)
    # The report may have been rewritten since the row was drawn: never tick unseen text.
    _same_body(item, issue, "reviewed")
    try:
        await gh.edit_issue_body(repo, number, new)
    except github.GitHubError as exc:
        raise ActError(
            502, CODE_GITHUB, f"GitHub did not answer the tick ({exc}).", unsure=True
        ) from exc
    if not await _ticked_after(gh, repo, number, lambda after: tick_own_line(after, login)[1]):
        raise ActError(
            502,
            CODE_GITHUB,
            "GitHub answered, but reading the issue again does not show your box ticked.",
            unsure=True,
        )
    _logger.info("issue action: %s ticked @%s reviewed on %s#%s", viewer, login, repo, number)
    return _answer(item, "reviewed", "Marked reviewed on GitHub.", False)


async def _ticked_after(
    gh: github.GitHubClient, repo: str, number: int, ticked_in: Callable[[str], bool]
) -> bool:
    """Whether the issue's body shows the box ticked, by *ticked_in*, read again once after
    :data:`READ_BACK_WAIT_S` when the first read does not (GitHub can lag its own PATCH)."""
    for attempt in range(2):
        if attempt:
            await asyncio.sleep(READ_BACK_WAIT_S)
        try:
            after = await gh.issue(repo, number)
            ticked = ticked_in(str(after.get("body") or ""))
        except (github.GitHubError, ActError):
            ticked = False
        if ticked:
            return True
    return False


def publish_waiting(comments: list[dict[str, Any]], login: str) -> bool:
    """Whether *login*'s latest ``/publish`` comment has had no reply from the watcher yet."""
    waiting = False
    for comment in comments:
        text = str(comment.get("body") or "").lstrip("﻿")
        if text.startswith(SHORTS_BOT_MARK):
            waiting = False
        elif _PUBLISH_LINE.match(text) and (
            str((comment.get("user") or {}).get("login") or "").lower() == login.lower()
        ):
            waiting = True
    return waiting


async def _approve(
    gh: github.GitHubClient, item: Mapping[str, Any], repo: str, number: int, viewer: str | None
) -> dict[str, Any]:
    login = await _as_viewer(viewer)
    issue = await _fresh(gh, repo, number)
    labels = {str((n or {}).get("name") or "").lower() for n in issue.get("labels") or []}
    if git_issues.SHORTS_LABEL not in labels:
        raise ActError(409, CODE_CHANGED, "The issue is not a Shorts review any more; reload.")
    _same_body(item, issue, "approve")
    ready = git_issues.shorts_ready(_body(issue))
    if not ready:
        raise ActError(
            409,
            CODE_CHANGED,
            "No clip is ready to publish: tick Approve, one title, Who speaks is right and the "
            "Host on GitHub first.",
        )
    try:
        comments = await gh.issue_comments(repo, number)
    except github.GitHubError as exc:
        raise ActError(502, CODE_GITHUB, f"Could not read the issue's comments ({exc}).") from exc
    if publish_waiting(comments, login):
        return _answer(
            item,
            "approve",
            "A /publish is already waiting for the box; it answers on the issue within about "
            "ten minutes.",
            True,
        )
    try:
        await gh.comment(repo, number, PUBLISH)
    except github.GitHubError as exc:
        raise ActError(
            502, CODE_GITHUB, f"GitHub did not take the /publish comment ({exc}).", unsure=True
        ) from exc
    _logger.info("issue action: %s commented /publish on %s#%s", viewer, repo, number)
    clips = f"{ready} {'Short' if ready == 1 else 'Shorts'}"
    return _answer(
        item,
        "approve",
        f"Approved: /publish posted for {clips}. The box answers on the issue within about ten "
        "minutes.",
        False,
    )


async def _prune(
    gh: github.GitHubClient, item: Mapping[str, Any], repo: str, number: int, viewer: str | None
) -> dict[str, Any]:
    issue = await _fresh(gh, repo, number)
    user = issue.get("user") or {}
    if user.get("type") != "Bot":
        raise ActError(
            403, CODE_REFUSED, "Only a pruning report a workflow opened can be run from here."
        )
    labels = {str((n or {}).get("name") or "").lower() for n in issue.get("labels") or []}
    found = [label for label in WORKFLOWS if label in labels]
    if len(found) != 1:
        raise ActError(409, CODE_CHANGED, "The issue is not a pruning report any more; reload.")
    _same_body(item, issue, "prune")
    if git_issues.prune_list(_body(issue), found[0]) is None:
        raise ActError(
            409, CODE_CHANGED, "The report carries no reviewed list to prune from; open it."
        )
    workflow = WORKFLOWS[found[0]]

    def blocked(entries: Mapping[str, Any], now: float) -> str | None:
        at = _logged_at(entries.get(f"{repo}#{number}"), now)
        if now - at >= BLOCK_S:
            return None
        return (
            f"Run prune was started for this report at {_clock(at)} PT; it can be started "
            f"again after {_clock(at + BLOCK_S)} PT. Check the run on GitHub first."
        )

    await _start_run(
        gh,
        repo,
        workflow,
        {"execute": "true", "from_issue": str(number)},
        key=f"{repo}#{number}",
        entry={"by": viewer or ""},
        blocked=blocked,
        name="Run prune",
        again="this report can be run again in six hours",
    )
    _logger.info("issue action: %s dispatched %s for %s#%s", viewer, workflow, repo, number)
    return _answer(
        item,
        "prune",
        f"Run prune started: {workflow} runs on the reviewed list and reports on a new issue.",
        False,
    )


def _run_id(run: Mapping[str, Any]) -> int:
    ident = run.get("id")
    return ident if type(ident) is int else 0


async def _start_run(
    gh: github.GitHubClient,
    repo: str,
    workflow: str,
    inputs: Mapping[str, str],
    *,
    key: str,
    entry: Mapping[str, Any],
    blocked: Callable[[Mapping[str, Any], float], str | None],
    name: str,
    again: str,
) -> None:
    """Dispatch *workflow* once: never beside an unfinished run of it, never while *blocked* says
    why not from the log, and always written to the log (under *key*) before GitHub is asked."""
    path = _log_path()
    if path is None:
        # An in-memory log forgets a dispatch on restart, so a run could be started twice.
        raise ActError(
            503,
            CODE_REFUSED,
            f"{name} needs the server's dispatch log on disk (the /data volume, or "
            f"{FILE_ENV}), so a run is never started twice; it has none. Run it from GitHub.",
        )
    async with _log_lock():
        entries = _read_log(path)
        now = time.time()
        if why := blocked(entries, now):
            raise ActError(409, CODE_BLOCKED, why)
        try:
            runs = await gh.workflow_runs(repo, workflow)
            branch = str((await gh.repository(repo)).get("default_branch") or "")
        except github.GitHubError as exc:
            raise ActError(
                502, CODE_GITHUB, f"Could not check the runs of {workflow} ({exc})."
            ) from exc
        if any(str(r.get("status") or "") in RUNNING for r in runs):
            raise ActError(
                409,
                CODE_BLOCKED,
                f"A run of {workflow} is queued or in progress; wait for it to finish.",
            )
        if not branch:
            raise ActError(502, CODE_GITHUB, f"GitHub did not name {repo}'s default branch.")
        # Recorded before the dispatch: a dispatch that may have landed is never repeated blind.
        entries = {k: v for k, v in entries.items() if now - _logged_at(v, now) < BLOCK_S}
        before = entries.get(key)
        # The run this starts gets a higher id than any there is now.
        after = max(map(_run_id, runs), default=0)
        entries[key] = {**entry, "at": now, "workflow": workflow, "after": after}
        _write_log(path, entries)
        try:
            status, why = await gh.dispatch_workflow(repo, workflow, branch, inputs)
        except github.GitHubError as exc:
            raise ActError(
                502,
                CODE_GITHUB,
                f"No answer from GitHub while starting {workflow} ({exc}), so it may have "
                f"started; {again}.",
                unsure=True,
            ) from exc
        if 400 <= status < 500:
            # A definite refusal, so nothing started: the block is lifted again.
            entries.pop(key, None)
            if before is not None:
                entries[key] = before
            _write_log(path, entries)
            raise ActError(502, CODE_GITHUB, f"GitHub did not start {workflow} ({why}).")
        if status != 204:
            # A 5xx may still have queued the run: the block stays.
            raise ActError(
                502,
                CODE_GITHUB,
                f"GitHub answered {status} while starting {workflow} ({why}), so it may have "
                f"started; {again}.",
                unsure=True,
            )
        if "sure" in entry:
            entries[key]["sure"] = True
            # Started is started: a log that cannot be written now only keeps the longer block.
            with contextlib.suppress(ActError):
                _write_log(path, entries)


_lock: asyncio.Lock | None = None
_lock_loop: asyncio.AbstractEventLoop | None = None


def _log_lock() -> asyncio.Lock:
    """One dispatch at a time across issues, so two never race the log file."""
    global _lock, _lock_loop
    loop = asyncio.get_running_loop()
    if _lock is None or _lock_loop is not loop:
        _lock, _lock_loop = asyncio.Lock(), loop
    return _lock


__all__ = [
    "BLOCK_S",
    "PUBLISH",
    "WORKFLOWS",
    "ActError",
    "act",
    "actor_login",
    "is_done",
    "mark_done",
    "publish_waiting",
    "reset",
    "tick_own_line",
]
