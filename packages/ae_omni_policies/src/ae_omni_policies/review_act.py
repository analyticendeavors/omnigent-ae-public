"""Act from the issues Review chat (2026-12-18): a typed proposal, done on the owner's click.

The confined ``issues-reviewer`` chat (:mod:`ae_omni_policies.issues_review`) may propose one
action per call with ``review_propose(k, pick)``: *k* is an item of the server's own record for
the chat, *pick* one of the options the server built for it. The chat never names a repository,
issue, workflow, run, ref or any text. The routes in :mod:`ae_omni_policies.router` call this
module:

- :func:`build` makes an item's options from the server's own facts and GitHub's API: the row's
  Mark reviewed (never Run prune or Approve: they delete contacts and publish Shorts, so they keep
  their own row buttons), a rerun of a failed workflow, a dispatch of an allowlisted workflow, and
  Close as completed or not planned. ``review_items`` records each item's options in the chat's
  record (:meth:`issues_review.RecordStore.set_options`).
- :func:`prepare` takes the recorded option, builds the item's options again from a fresh read,
  requires the same option among them, counts the proposal (at most :data:`PROPOSALS_MAX` per
  chat) and opens an ``act`` ticket whose frame (:func:`frame`) holds only server-built words.
- :func:`act` runs after the owner's own browser or desktop click (``act`` is in
  ``owner_confirm.CLICK_ONLY_KINDS``), once, from what the ticket recorded at prepare time. The
  reads it makes only verify; they never choose the target.

Workflow facts: an issue body's run links (``facts["runs"]``, parsed in :mod:`.git_issues`) are
only hints to which workflows failed. A rerun is offered only when the newest run of that
workflow on the default branch, read from the API, is a finished failure triggered by
``schedule`` or ``push``, on the default branch's current head, in the item's own repository.
Every workflow word shown comes from the API (``run.path``, ``run.name``), never from the issue.
A workflow file of :data:`git_issue_actions.WORKFLOWS` (the pruning runs) is never offered, and
a dispatch never passes inputs. On a sentinel row (``issue-sentinel``) nothing is offered unless
the issue's author is exactly ``github-actions[bot]``.

What stays open (the plan's known gaps): injected issue text can steer the chat into proposing
a real but needless action that the owner presses without reading; a rerun runs the same commit
again; GitHub can change between the check and the write.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from typing import Any, Literal

from ae_omni_policies import (
    attention,
    git_issue_actions,
    git_issues,
    github,
    issues_review,
    owner_confirm,
    relay,
)

_logger = logging.getLogger(__name__)

KIND = owner_confirm.ACT_KIND
#: Proposals one reviewer chat may show, counted in the server's record for the chat.
PROPOSALS_MAX = 20
#: The most options one item offers (the gate's ``pick`` range).
PICKS_MAX = 9
DO_IT = "Do it"
SKIP = "Skip"
#: The one author whose sentinel issues the reviewer may act on.
SENTINEL_AUTHOR = "github-actions[bot]"
SENTINEL_KIND = "issue-sentinel"
#: Triggers of a failed run the reviewer may rerun (never a dispatch or a pull request run).
RERUN_EVENTS = frozenset({"schedule", "push"})
#: Triggers of a failed run whose workflow may be dispatched again.
DISPATCH_EVENTS = frozenset({"schedule", "push", "workflow_dispatch"})
#: Per repository (lower case ``owner/name``), the workflow files the reviewer may propose to
#: start again with ``workflow_dispatch`` on the default branch, with no inputs. Each entry is a
#: code change, reviewed like one; empty means no dispatch is offered anywhere.
DISPATCH_ALLOW: dict[str, frozenset[str]] = {}
#: A second rerun or dispatch of the same workflow waits this long (the Run prune log's file).
COOLDOWN_S = 3600.0
#: Run links read from one issue's body.
RUN_HINTS_MAX = 3
#: ``review_items`` shows the chat's recorded options again for this long instead of reading
#: GitHub for every item; a proposal still rebuilds its one item fresh.
REUSE_S = 300.0
_WORKFLOW_PATH = re.compile(r"^\.github/workflows/([A-Za-z0-9_.-]{1,100}\.ya?ml)$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_CLOSE_REASONS = {"completed": "completed", "not_planned": "not planned"}

ActError = git_issue_actions.ActError
CODE_CHANGED = git_issue_actions.CODE_CHANGED
CODE_REFUSED = git_issue_actions.CODE_REFUSED
CODE_GITHUB = git_issue_actions.CODE_GITHUB
CODE_BLOCKED = git_issue_actions.CODE_BLOCKED
CODE_TICKET = "review_act_ticket"

#: One lock per chat id, with its holder count; as :mod:`.community_draft`'s (one process).
_locks: dict[str, list[Any]] = {}


def reset() -> None:
    """Forget the per-chat locks (tests)."""
    _locks.clear()


@contextlib.asynccontextmanager
async def _session_lock(session_id: str) -> AsyncIterator[None]:
    entry = _locks.get(session_id)
    if entry is None:
        entry = _locks[session_id] = [asyncio.Lock(), 0]
    entry[1] += 1
    try:
        async with entry[0]:
            yield
    finally:
        entry[1] -= 1
        if entry[1] == 0 and _locks.get(session_id) is entry:
            del _locks[session_id]


# ── options ───────────────────────────────────────────────────────────────────────────────────


def run_hints(held: Mapping[str, Any] | None, repo: str, number: int) -> list[int]:
    """The run ids the item's issue body linked to, from the held Git read (hints only)."""
    prefix = f"https://github.com/{repo}/actions/runs/".lower()
    for row in (held or {}).get("repos") or []:
        if str(row.get("repo") or "").lower() != repo.lower():
            continue
        for issue in (row.get("_facts") or {}).get("issues") or []:
            if issue.get("number") != number:
                continue
            ids: list[int] = []
            for run in issue.get("runs") or []:
                url = str((run or {}).get("url") or "")
                tail = url[len(prefix) :] if url.lower().startswith(prefix) else ""
                if tail.isdigit() and int(tail) not in ids:
                    ids.append(int(tail))
            return ids[:RUN_HINTS_MAX]
    return []


def _full_name(value: Any) -> str:
    return str((value or {}).get("full_name") or "").lower() if isinstance(value, Mapping) else ""


def _ours(run: Mapping[str, Any], repo: str) -> bool:
    """Whether *run* ran in *repo* on *repo*'s own code (not a fork's)."""
    return (
        _full_name(run.get("repository")) == repo.lower() == _full_name(run.get("head_repository"))
    )


def _name(run: Mapping[str, Any]) -> str:
    """The workflow's name as GitHub's API gives it, cleaned and short."""
    return " ".join(issues_review.clean(run.get("name")).split())[:80] or "workflow"


def _failed(run: Mapping[str, Any]) -> bool:
    return run.get("status") == "completed" and run.get("conclusion") == "failure"


def _pruning(file: str) -> bool:
    return file in set(git_issue_actions.WORKFLOWS.values())


def live_fingerprint(issue: Mapping[str, Any], repo: str) -> str | None:
    """The row fingerprint of a fresh REST issue read, built as the Git card's GraphQL read
    builds it (same parse, same caps), so a press can tell the issue changed since the
    pop-up even while the held list is older. ``None`` when the issue makes no row."""
    user = issue.get("user") or {}
    bot = user.get("type") == "Bot"
    login = str(user.get("login") or "")
    node = {
        "number": issue.get("number"),
        "title": issue.get("title"),
        "url": issue.get("html_url"),
        "createdAt": issue.get("created_at"),
        # GraphQL names an app by its slug, without the REST "[bot]" suffix.
        "author": {
            "login": login.removesuffix("[bot]") if bot else login,
            "__typename": "Bot" if bot else "User",
        },
        "labels": {
            "nodes": [
                {"name": label.get("name")}
                for label in (issue.get("labels") or [])[:20]
                if isinstance(label, Mapping)
            ]
        },
        "assignees": {
            "nodes": [
                {"login": person.get("login")}
                for person in (issue.get("assignees") or [])[:10]
                if isinstance(person, Mapping)
            ]
        },
        "body": issue.get("body"),
    }
    facts = git_issues.parse(node, repo)
    if facts is None:
        return None
    held = {"repos": [{"repo": repo, "_facts": {"issues": [facts]}}]}
    rows = git_issues.needs(held, None, time.time())
    return attention.fingerprint(rows[0]["state"]) if rows else None


def _sentinel_author_ok(issue: Mapping[str, Any]) -> bool:
    user = issue.get("user") or {}
    return user.get("login") == SENTINEL_AUTHOR and user.get("type") == "Bot"


async def _workflow_options(
    gh: github.GitHubClient, repo: str, hints: Sequence[int]
) -> list[dict[str, Any]]:
    """Rerun and dispatch options for the failed workflows *hints* point at (see the docstring)."""
    repository = await gh.repository(repo)
    if _full_name(repository) != repo.lower():
        return []  # renamed or moved: the item's place is not the repository's any more
    branch = str(repository.get("default_branch") or "")
    if not branch:
        return []
    head = await gh.branch_head(repo, branch)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for run_id in hints[:RUN_HINTS_MAX]:
        try:
            hinted = await gh.workflow_run(repo, run_id)
        except github.GitHubError:
            continue  # a deleted or unreadable run is a hint that leads nowhere
        match = _WORKFLOW_PATH.match(str(hinted.get("path") or ""))
        if match is None or not _ours(hinted, repo) or match[0] in seen:
            continue
        path, file = match[0], match[1]
        seen.add(path)
        if _pruning(file):
            continue
        runs = await gh.workflow_runs(repo, file, branch)
        newest = runs[0] if runs else None
        if (
            newest is None
            or not isinstance(newest.get("id"), int)
            or not _ours(newest, repo)
            or newest.get("path") != path
            or newest.get("head_branch") != branch
            or not _failed(newest)
        ):
            continue
        sha = str(newest.get("head_sha") or "")
        common = {
            "path": path,
            "name": _name(newest),
            "branch": branch,
            "run": newest["id"],
            "head": sha,
        }
        if newest.get("event") in RERUN_EVENTS and sha == head and _SHA.match(sha):
            out.append({"verb": "rerun", "key": f"rerun:{newest['id']}:{sha}", **common})
        if file in DISPATCH_ALLOW.get(repo.lower(), frozenset()) and (
            newest.get("event") in DISPATCH_EVENTS
        ):
            out.append(
                {"verb": "dispatch", "key": f"dispatch:{path}:{branch}:{newest['id']}", **common}
            )
    return out


async def build(
    item: Mapping[str, Any], hints: Sequence[int], gh: github.GitHubClient | None
) -> list[dict[str, Any]]:
    """Item *item*'s options in a stable order, at most :data:`PICKS_MAX`: Mark reviewed when the
    row offers it, then reruns and dispatches, then the two Close reasons. *gh* ``None`` (no
    token) offers nothing. Raises :class:`github.GitHubError` when GitHub cannot be read."""
    if gh is None or item.get("gone"):
        return []
    repo, number = issues_review.place(item)
    out: list[dict[str, Any]] = []
    act = item.get("act") or {}
    if act.get("do") == "reviewed" and isinstance(act.get("fp"), str):
        out.append({"verb": "reviewed", "key": f"reviewed:{act['fp']}", "fp": act["fp"]})
    if item.get("kind") == SENTINEL_KIND:
        if not _sentinel_author_ok(await gh.issue(repo, number)):
            return []
        room = PICKS_MAX - len(out) - len(_CLOSE_REASONS)
        out += (await _workflow_options(gh, repo, hints))[:room]
    for reason in _CLOSE_REASONS:
        out.append({"verb": "close", "key": f"close:{reason}", "reason": reason})
    return out[:PICKS_MAX]


def option_text(option: Mapping[str, Any]) -> str:
    """One option in words, built only from server facts and GitHub's API."""
    verb = option.get("verb")
    if verb == "reviewed":
        return "Mark reviewed: tick your own review box on the issue"
    if verb == "close":
        return f"Close the issue as {_CLOSE_REASONS[str(option['reason'])]}, with no comment"
    run = f"run {option['run']} on {option['branch']} at {str(option['head'])[:7]}"
    if verb == "rerun":
        return f"Rerun the failed jobs of {option['name']} ({option['path']}), {run}"
    return (
        f"Start {option['name']} ({option['path']}) again on {option['branch']} with no inputs "
        f"(its newest run, {run}, failed)"
    )


def option_lines(items: Sequence[Mapping[str, Any]], built: Mapping[int, Any]) -> str:
    """The ``options`` block of ``review_items``: per item, its numbered options or why none.

    *built* maps an item number to its option list, or to a string saying why there is none."""
    lines: list[str] = []
    for k, item in enumerate(items, start=1):
        if item.get("gone"):
            continue
        found = built.get(k)
        if isinstance(found, str) or not found:
            lines.append(f"Item {k}: no actions ({found or 'none offered for this item'}).")
            continue
        lines.append(f"Item {k}:")
        lines += [f"  {n}) {option_text(o)}" for n, o in enumerate(found, start=1)]
    return "\n".join(lines)


async def build_all(
    items: Sequence[Mapping[str, Any]], held: Mapping[str, Any] | None
) -> dict[int, list[dict[str, Any]] | str]:
    """Every open item's options for ``review_items``; a GitHub failure on one item names it."""
    config = git_issue_actions.settings()
    if not config.configured:
        return dict.fromkeys(range(1, len(items) + 1), "the server has no GitHub token")
    out: dict[int, list[dict[str, Any]] | str] = {}
    async with git_issue_actions.client(config) as gh:
        for k, item in enumerate(items, start=1):
            if item.get("gone"):
                continue
            try:
                repo, number = issues_review.place(item)
                out[k] = await build(item, run_hints(held, repo, number), gh)
            except (github.GitHubError, issues_review.ReviewError) as exc:
                _logger.info("review act: no options for item %d (%s)", k, type(exc).__name__)
                out[k] = "GitHub could not be read for it; ask again later"
    return out


def recorded(
    record: Mapping[str, Any] | None, items: Sequence[Mapping[str, Any]]
) -> dict[int, list[dict[str, Any]] | str] | None:
    """The options recorded for *items* when younger than :data:`REUSE_S` and still for the
    same item at every number, else ``None`` (build them again)."""
    record = record or {}
    shown = record.get("options")
    at = record.get("options_at")
    if not isinstance(shown, Mapping) or not isinstance(at, int | float):
        return None
    if not 0 <= time.time() - at < REUSE_S:
        return None
    out: dict[int, list[dict[str, Any]] | str] = {}
    for k, item in enumerate(items, start=1):
        if item.get("gone"):
            continue
        entry = shown.get(str(k))
        if not isinstance(entry, Mapping) or entry.get("id") != item.get("id"):
            return None
        found = entry.get("options")
        out[k] = list(found) if isinstance(found, list) else str(entry.get("why") or "")
    return out


def to_record(
    items: Sequence[Mapping[str, Any]], built: Mapping[int, list[dict[str, Any]] | str]
) -> dict[str, dict[str, Any]]:
    """*built* as the chat's record keeps it: ``{k: {id, options}}`` or ``{k: {id, why}}``."""
    return {
        str(k): {"id": items[k - 1]["id"], "options" if isinstance(found, list) else "why": found}
        for k, found in built.items()
    }


# ── the pop-up ────────────────────────────────────────────────────────────────────────────────


def frame(nonce: str, repo: str, number: int, option: Mapping[str, Any]) -> str:
    """The pop-up's text, every word server-built (no model or issue words)."""
    verb = option.get("verb")
    head = {
        "reviewed": "Mark your review box ticked",
        "close": f"Close the issue as {_CLOSE_REASONS.get(str(option.get('reason')), '?')}",
        "rerun": "Rerun the failed jobs of one workflow run",
        "dispatch": "Start one workflow again",
    }[str(verb)]
    lines = [
        f"{head} on {repo}#{number}? ref {nonce}",
        "",
        "Proposed by the issues Review chat, which read the issue's text. Check the link first.",
        f"Issue: {issues_review.link(repo, number)}",
    ]
    if verb in ("rerun", "dispatch"):
        run_url = f"https://github.com/{repo}/actions/runs/{option['run']}"
        lines += [
            f"Workflow: {option['name']} ({option['path']})",
            f"Failed run: {run_url}, commit {str(option['head'])[:7]} on {option['branch']}",
        ]
    if verb == "rerun":
        lines.append("It reruns only that run's failed jobs, on the same commit.")
    elif verb == "dispatch":
        lines.append(f"It starts a new run on {option['branch']} with no inputs.")
    elif verb == "close":
        lines.append("No comment is posted.")
    lines += ["", f"Question: {head.lower()} on {repo}#{number}?"]
    return "\n".join(lines)


def schema(question: str) -> Callable[[str, str, tuple[str, ...]], dict[str, Any]]:
    def make(_nonce: str, _message: str, options: tuple[str, ...]) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "choice": {"type": "string", "title": question, "enum": list(options)},
            },
            "required": ["choice"],
        }

    return make


# ── prepare and act ───────────────────────────────────────────────────────────────────────────


async def prepare(
    user_key: str,
    session_id: str,
    k: int,
    pick: int,
    item: Mapping[str, Any],
    held: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Open the pop-up's ticket for option *pick* of item *k*: ``{ticket, message, options,
    schema}``. Raises :class:`ActError`. Holds the chat's lock throughout."""
    async with _session_lock(session_id):
        return await _prepare(user_key, session_id, k, pick, item, held)


async def _prepare(
    user_key: str,
    session_id: str,
    k: int,
    pick: int,
    item: Mapping[str, Any],
    held: Mapping[str, Any] | None,
) -> dict[str, Any]:
    store = issues_review.store()
    record = store.get(session_id) or {}
    offered = (record.get("options") or {}).get(str(k))
    if not isinstance(offered, Mapping) or offered.get("id") != item.get("id"):
        raise ActError(
            409, CODE_CHANGED, f"Item {k} has no options yet: call review_items, then propose."
        )
    choices = offered.get("options") or []
    if not 1 <= pick <= len(choices):
        raise ActError(
            400,
            CODE_REFUSED,
            f"Item {k} has {len(choices)} options; pick is one of their numbers.",
        )
    if owner_confirm.waiting(KIND, session_id):
        raise ActError(409, CODE_BLOCKED, "A pop-up from this chat is still open; wait for it.")
    if int(record.get("asks") or 0) >= PROPOSALS_MAX:
        raise ActError(
            429,
            CODE_BLOCKED,
            f"This chat already showed {PROPOSALS_MAX} pop-ups, the most it may. Write the "
            "rest as lines for the owner.",
        )
    config = git_issue_actions.settings()
    if not config.configured:
        raise ActError(503, CODE_REFUSED, github.HOW_TO_ENABLE)
    repo, number = issues_review.place(item)
    wanted = str(choices[pick - 1].get("key"))
    try:
        async with git_issue_actions.client(config) as gh:
            fresh = await build(item, run_hints(held, repo, number), gh)
    except github.GitHubError as exc:
        raise ActError(502, CODE_GITHUB, f"GitHub could not be read ({exc}).") from exc
    option = next((o for o in fresh if o.get("key") == wanted), None)
    if option is None:
        raise ActError(
            409,
            CODE_CHANGED,
            f"Item {k}'s option {pick} is no longer offered: GitHub changed. Call review_items "
            "again.",
        )
    if not store.count_ask(session_id, PROPOSALS_MAX):
        raise ActError(429, CODE_BLOCKED, f"This chat already showed {PROPOSALS_MAX} pop-ups.")

    def make(nonce: str) -> tuple[str, list[str], list[str]]:
        return frame(nonce, repo, number, option), [DO_IT, SKIP], [SKIP]

    data = {
        "item_id": str(item["id"]),
        "k": k,
        "kind": str(item.get("kind") or ""),
        "fingerprint": str(item.get("fingerprint") or ""),
        "repo": repo,
        "number": number,
        "option": dict(option),
    }
    try:
        ticket = owner_confirm.open_ticket(
            KIND, user_key, session_id, make, data, schema(f"Do it on {repo}#{number}?")
        )
    except owner_confirm.TicketError as exc:
        raise ActError(429, CODE_BLOCKED, str(exc)) from exc
    return {
        "ticket": ticket.id,
        "message": ticket.message,
        "options": list(ticket.options),
        "schema": ticket.schema,
    }


def target(ticket_id: str, user_key: str, session_id: str) -> dict[str, Any] | None:
    """``{repo, number, verb}`` of the chat's own ticket, for the press log; else ``None``."""
    ticket = owner_confirm.get(ticket_id, KIND, user_key)
    if ticket is None or ticket.master_id != session_id:
        return None
    data = ticket.data
    return {
        "repo": data.get("repo"),
        "number": data.get("number"),
        "verb": (data.get("option") or {}).get("verb"),
    }


async def act(
    user_key: str,
    viewer: str,
    session_id: str,
    ticket_id: str,
    items: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Do the ticket's action after the owner's click: ``{done, verb, message}``. Raises
    :class:`ActError`. Every check comes before the claim; after it the ticket is used."""
    await asyncio.to_thread(
        owner_confirm.wait_for_pick,
        owner_confirm.get(ticket_id, KIND, user_key),
        relay.PICK_WAIT_S,
    )
    async with _session_lock(session_id):
        return await _act(user_key, viewer, session_id, ticket_id, items)


def cancel(user_key: str, session_id: str, ticket_id: str) -> bool:
    """Close this chat's ticket when it is still open (no answer and not claimed). ``True``
    when it was closed now; a picked, claimed or closed ticket is left as it is."""
    ticket = owner_confirm.get(ticket_id, KIND, user_key)
    if ticket is None or ticket.master_id != session_id:
        return False
    if ticket.state() != "open" or ticket.picked is not None or ticket.data.get("unclicked"):
        return False
    owner_confirm.close(ticket)
    return True


def _refuse(ticket: owner_confirm.Ticket, status: int, code: str, message: str) -> ActError:
    owner_confirm.close(ticket)
    return ActError(status, code, message)


async def _act(
    user_key: str,
    viewer: str,
    session_id: str,
    ticket_id: str,
    items: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    ticket = owner_confirm.get(ticket_id, KIND, user_key)
    if ticket is None or ticket.master_id != session_id:
        raise ActError(404, CODE_TICKET, "No such pop-up ticket for this chat. Propose again.")
    state = ticket.state()
    if state != "open":
        raise ActError(409, CODE_TICKET, f"That pop-up's ticket is {state}. Nothing was done.")
    if why := owner_confirm.refuse_unclicked(ticket, "Nothing was done."):
        raise ActError(409, CODE_TICKET, why)
    if ticket.picked != DO_IT:
        raise _refuse(ticket, 409, CODE_TICKET, "No Do it click was recorded; nothing was done.")
    data = ticket.data
    k = int(data["k"])
    item = items[k - 1] if 1 <= k <= len(items) else None
    if item is None or item.get("gone") or item.get("id") != data["item_id"]:
        raise _refuse(
            ticket, 409, CODE_CHANGED, f"Item {k} is no longer open on the list; nothing was done."
        )
    if str(item.get("fingerprint") or "") != data["fingerprint"]:
        raise _refuse(
            ticket, 409, CODE_CHANGED, f"Item {k} changed since the pop-up; nothing was done."
        )
    if not owner_confirm.claim(ticket):
        raise ActError(409, CODE_TICKET, "That pop-up's ticket was already used.")
    option = data["option"]
    try:
        return await _run(
            item, option, str(data["repo"]), int(data["number"]), viewer, data["fingerprint"]
        )
    finally:
        owner_confirm.close(ticket)


async def _run(
    item: Mapping[str, Any],
    option: Mapping[str, Any],
    repo: str,
    number: int,
    viewer: str,
    fingerprint: str,
) -> dict[str, Any]:
    verb = str(option.get("verb"))
    if verb == "reviewed":
        answer = await git_issue_actions.act(item, "reviewed", str(option["fp"]), viewer)
        git_issue_actions.mark_done(str(option["fp"]))
        return {"done": True, "verb": verb, "message": answer["message"]}
    config = git_issue_actions.settings()
    if not config.configured:
        raise ActError(503, CODE_REFUSED, github.HOW_TO_ENABLE)
    async with git_issue_actions.client(config) as gh:
        issue = await _read(gh.issue(repo, number), "the issue")
        if issue.get("state") != "open" or issue.get("pull_request"):
            raise ActError(
                409, CODE_CHANGED, "The issue is closed on GitHub now; nothing was done."
            )
        if item.get("kind") == SENTINEL_KIND and not _sentinel_author_ok(issue):
            raise ActError(403, CODE_REFUSED, f"The issue was not opened by {SENTINEL_AUTHOR}.")
        # The held list may be older than GitHub: the live issue must still be the one shown.
        if live_fingerprint(issue, repo) != fingerprint:
            raise ActError(
                409,
                CODE_CHANGED,
                "The issue changed on GitHub since the pop-up; nothing was done.",
            )
        # The token writes in the owner's name, so only for the owner (as the row buttons).
        await git_issue_actions._as_viewer(viewer)
        if verb == "close":
            reason: Literal["completed", "not_planned"] = (
                "completed" if option["reason"] == "completed" else "not_planned"
            )
            try:
                await gh.close_issue(repo, number, reason, "")
            except github.GitHubError as exc:
                raise ActError(
                    502, CODE_GITHUB, f"GitHub did not answer the close ({exc}).", unsure=True
                ) from exc
            _logger.info("review act: %s closed %s#%s as %s", viewer, repo, number, reason)
            return {
                "done": True,
                "verb": verb,
                "message": f"Closed {repo}#{number} as {_CLOSE_REASONS[reason]}.",
            }
        if verb in ("rerun", "dispatch"):
            return await _workflow(gh, repo, option, viewer)
    raise ActError(400, CODE_REFUSED, "Unknown action; nothing was done.")


async def _read(call: Awaitable[Any], what: str) -> Any:
    try:
        return await call
    except github.GitHubError as exc:
        raise ActError(502, CODE_GITHUB, f"Could not read {what} from GitHub ({exc}).") from exc


async def _workflow(
    gh: github.GitHubClient, repo: str, option: Mapping[str, Any], viewer: str
) -> dict[str, Any]:
    """Verify the ticket's run is still the newest failure on the default branch's head, then
    rerun its failed jobs or dispatch its workflow, under the Run prune log's lock and file."""
    verb, path, run_id = str(option["verb"]), str(option["path"]), int(option["run"])
    match = _WORKFLOW_PATH.match(path)
    if match is None or _pruning(match[1]):
        raise ActError(403, CODE_REFUSED, "That workflow is not started from here.")
    file = match[1]
    if verb == "dispatch" and file not in DISPATCH_ALLOW.get(repo.lower(), frozenset()):
        raise ActError(403, CODE_REFUSED, f"{file} is not on the dispatch list any more.")
    repository = await _read(gh.repository(repo), "the repository")
    branch = str(repository.get("default_branch") or "")
    if _full_name(repository) != repo.lower() or branch != option["branch"]:
        raise ActError(409, CODE_CHANGED, "The repository's default branch changed.")
    head = await _read(gh.branch_head(repo, branch), "the default branch")
    run = await _read(gh.workflow_run(repo, run_id), "the run")
    events = RERUN_EVENTS if verb == "rerun" else DISPATCH_EVENTS
    if (
        not _ours(run, repo)
        or run.get("path") != path
        or run.get("head_branch") != branch
        or run.get("head_sha") != option["head"]
        or run.get("event") not in events
        or not _failed(run)
    ):
        raise ActError(409, CODE_CHANGED, f"Run {run_id} is not the failed run it was.")
    if verb == "rerun" and head != option["head"]:
        raise ActError(
            409, CODE_CHANGED, f"{branch} moved since the pop-up; a rerun would run old code."
        )
    newest = await _read(gh.workflow_runs(repo, file, branch), "the workflow's runs")
    if not newest or newest[0].get("id") != run_id:
        raise ActError(409, CODE_CHANGED, f"{file} has run again since; nothing was done.")
    if verb == "rerun":
        await _start(gh, repo, file, viewer, lambda: gh.rerun_failed_jobs(repo, run_id), ok=201)
        message = f"Rerunning the failed jobs of run {run_id} ({file})."
    else:
        await _start(
            gh, repo, file, viewer, lambda: gh.dispatch_workflow(repo, file, branch, {}), ok=204
        )
        message = f"Started {file} on {branch} with no inputs."
    _logger.info("review act: %s %s %s on %s", viewer, verb, file, repo)
    return {"done": True, "verb": verb, "message": message}


async def _start(
    gh: github.GitHubClient,
    repo: str,
    file: str,
    viewer: str,
    send: Callable[[], Awaitable[tuple[int, str]]],
    *,
    ok: int,
) -> None:
    """Refuse while a run of *file* is unfinished or within :data:`COOLDOWN_S` of the last start
    from here; record the start before sending it (Run prune's log and lock)."""
    path = git_issue_actions._log_path()
    if path is None:
        raise ActError(
            503,
            CODE_REFUSED,
            "Starting a workflow needs the server's dispatch log on disk (the /data volume), so "
            "a run is never started twice; it has none. Start it from GitHub.",
        )
    async with git_issue_actions._log_lock():
        entries = git_issue_actions._read_log(path)
        key = f"{repo}#{file}"
        now = time.time()
        at = git_issue_actions._logged_at(entries.get(key), now)
        if now - at < COOLDOWN_S:
            raise ActError(
                409,
                CODE_BLOCKED,
                f"{file} was started from here at {git_issue_actions._clock(at)} PT; it can be "
                f"started again after {git_issue_actions._clock(at + COOLDOWN_S)} PT.",
            )
        runs = await _read(gh.workflow_runs(repo, file), "the workflow's runs")
        if any(str(r.get("status") or "") in git_issue_actions.RUNNING for r in runs):
            raise ActError(
                409, CODE_BLOCKED, f"A run of {file} is queued or in progress; wait for it."
            )
        entries = {
            k: v
            for k, v in entries.items()
            if now - git_issue_actions._logged_at(v, now) < git_issue_actions.BLOCK_S
        }
        entries[key] = {"at": now, "by": viewer, "workflow": file}
        git_issue_actions._write_log(path, entries)
        try:
            status, why = await send()
        except github.GitHubError as exc:
            raise ActError(
                502,
                CODE_GITHUB,
                f"No answer from GitHub while starting {file} ({exc}), so it may have started.",
                unsure=True,
            ) from exc
        if 400 <= status < 500:
            entries.pop(key, None)
            git_issue_actions._write_log(path, entries)
            raise ActError(502, CODE_GITHUB, f"GitHub did not start {file} ({why}).")
        if status != ok:
            raise ActError(
                502,
                CODE_GITHUB,
                f"GitHub answered {status} while starting {file} ({why}), so it may have started.",
                unsure=True,
            )


__all__ = [
    "DISPATCH_ALLOW",
    "DO_IT",
    "KIND",
    "PICKS_MAX",
    "PROPOSALS_MAX",
    "SKIP",
    "act",
    "build",
    "build_all",
    "cancel",
    "frame",
    "option_lines",
    "option_text",
    "prepare",
    "recorded",
    "reset",
    "run_hints",
    "target",
    "to_record",
]
