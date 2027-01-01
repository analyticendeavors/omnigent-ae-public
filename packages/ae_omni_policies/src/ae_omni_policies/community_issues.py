"""Issues and pull requests from outside people, for the Admin Center's Needs you list.

Added 2026-12-10 as the ``community`` source ("From the community"). People outside the team
sometimes open issues and pull requests on the owner's public repositories, often on a repo the
Git card's list never names. This module finds them with no repository list to keep up:

* The watched accounts are the owners of the Git card's company repos that are not view-only
  (a view-only repo can belong to someone else's org, which must never be watched or trusted).
* Per account, one GraphQL search, ``user:<account> is:open is:public archived:false``, returns
  every open issue and pull request in that account's public repos, with the last 30 timeline
  events of each (comments, reviews, commits, reopens, ready for review). The same call sums
  the open issues and pull requests of the public repos the account owns; a search total that
  does not match marks the account as not cleanly read, because GitHub can leave items out of
  search. Only owned repos are summed (``ownerAffiliations: OWNER``, 2026-12-10): without it a
  user account's list also holds every public repo the user is a collaborator on, which the
  ``user:`` search never covers, and one such repo with open issues made every read of that
  account fail on the first live load.
* One more search reads the ``product-feedback`` repo's open ``[diagram]`` issues: the Diagram
  Tool's feedback form files them under a trusted login, so an author check alone misses them.

Who counts as community is decided by login, never by GitHub's author association: not a bot,
not a login in ``AE_GIT_ISSUE_PEOPLE`` ("Issue people") and not one of the watched account
names, all compared in lower case. A row shows while the last human event on the thread is an
outside person's; seven days or more since that event it turns urgent.

Everything is read inside the Git card's company load (:mod:`ae_omni_policies.git_center`) and
held in the answer's ``_facts["community"]``, which never reaches the page. A failed or partial
read marks that scope as not read and keeps its last rows for at most :data:`CARRY_S` after the
scope's last good read, so a failure never reads as "nothing needs you".

Titles and logins are written by strangers: they pass through :func:`question_shape.plain`
(control and format characters out) and the issue source's cleaners, and the row's link is built
here from the repo and number, never taken from GitHub's answer.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from ae_omni_policies import git_issues, question_shape

_logger = logging.getLogger(__name__)

SOURCE = "community"
KINDS = ("community-new", "community-reply", "community-late")
#: Their last word this old or older turns the row red (urgent).
LATE_S = 7 * 86400
#: Rows of a scope whose read failed are kept this long after its last good read, then dropped.
CARRY_S = 24 * 3600
#: Search pages read per account; more means the scope was cut.
MAX_PAGES = 3
PAGE = 100
#: The last timeline events read per thread (30 since review round 1, 2026-12-10: bots fill 15).
TIMELINE = 30
#: (repo name, title prefix, meta words): issues a trusted login files for someone else.
FORM_RULES = (("product-feedback", "[diagram]", "the Diagram Tool form"),)
TIMEOUT_S = 25.0

_LOGIN = re.compile(r"^[A-Za-z0-9-]{1,39}$")
_REPO = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
#: A GraphQL error type as GitHub writes one (``RATE_LIMITED``). Anything else is not repeated
#: in the stored reason or the log: the field comes from the response body.
_ERROR_TYPE = re.compile(r"^[A-Z][A-Z0-9_]{0,39}$")

_ACTOR = "__typename login"
_EVENTS = f"""
  ... on IssueComment {{ createdAt isMinimized author {{ {_ACTOR} }} }}
  ... on ReopenedEvent {{ createdAt actor {{ {_ACTOR} }} }}
"""
_PR_EVENTS = f"""
  ... on PullRequestReview {{ submittedAt author {{ {_ACTOR} }} }}
  ... on PullRequestCommit {{ commit {{ committedDate author {{ user {{ {_ACTOR} }} }} }} }}
  ... on ReadyForReviewEvent {{ createdAt actor {{ {_ACTOR} }} }}
"""
_THREAD = f"""
  number title createdAt
  author {{ {_ACTOR} }}
  repository {{ nameWithOwner isPrivate isArchived }}
"""

SEARCH_QUERY = f"""
query($q: String!, $after: String, $owner: String!, $withRepos: Boolean!) {{
  search(type: ISSUE, query: $q, first: {PAGE}, after: $after) {{
    issueCount
    pageInfo {{ hasNextPage endCursor }}
    nodes {{
      __typename
      ... on Issue {{
        {_THREAD}
        timelineItems(last: {TIMELINE}, itemTypes: [ISSUE_COMMENT, REOPENED_EVENT]) {{
          filteredCount
          nodes {{ __typename {_EVENTS} }}
        }}
      }}
      ... on PullRequest {{
        {_THREAD}
        timelineItems(
          last: {TIMELINE}
          itemTypes: [
            ISSUE_COMMENT, PULL_REQUEST_REVIEW, PULL_REQUEST_COMMIT, REOPENED_EVENT,
            READY_FOR_REVIEW_EVENT
          ]
        ) {{
          filteredCount
          nodes {{ __typename {_EVENTS} {_PR_EVENTS} }}
        }}
      }}
    }}
  }}
  repositoryOwner(login: $owner) @include(if: $withRepos) {{
    repositories(first: 100, privacy: PUBLIC, isArchived: false, ownerAffiliations: OWNER) {{
      pageInfo {{ hasNextPage }}
      nodes {{ issues(states: OPEN) {{ totalCount }} pullRequests(states: OPEN) {{ totalCount }} }}
    }}
  }}
}}
"""


def account_query(account: str) -> str:
    return f"user:{account} is:open is:public archived:false sort:updated-desc"


def form_query(repo: str, prefix: str) -> str:
    return f'repo:{repo} is:open in:title "{prefix}"'


#: The scope a load stands on when the sweep configuration failed and no owner is left to read.
ALL_SCOPE = "community:all"


def account_scope(account: str) -> str:
    return f"community:account:{account.lower()}"


def form_scope(repo: str) -> str:
    return f"community:form:{repo.lower()}"


def item_id(repo: str, number: int) -> str:
    """The row id; no kind in it, so turning red keeps a dismissal. Lower case, as GitHub's
    casing and the configured names can differ."""
    return f"community:{repo.lower()}#{int(number)}"


# ── parsing ───────────────────────────────────────────────────────────────────


def _stamp(iso: Any) -> float:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("nan")


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _who(actor: Any) -> dict[str, Any]:
    """``{login, bot}`` of a GraphQL actor; a deleted user (no actor) is ``login`` None."""
    if not isinstance(actor, Mapping):
        return {"login": None, "bot": False}
    login = question_shape.plain(str(actor.get("login") or "")) or None
    return {"login": login, "bot": actor.get("__typename") == "Bot"}


def _event(node: Mapping[str, Any]) -> dict[str, Any] | None:
    """One timeline node as ``{at, login, bot}``, or ``None`` when it does not count."""
    kind = node.get("__typename")
    if kind == "IssueComment":
        if node.get("isMinimized"):
            return None  # hidden as spam or off topic: not a word anyone waits on
        return {"at": node.get("createdAt"), **_who(node.get("author"))}
    if kind == "PullRequestReview":
        if not node.get("submittedAt"):
            return None  # a pending review nobody else can see yet
        return {"at": node.get("submittedAt"), **_who(node.get("author"))}
    if kind == "PullRequestCommit":
        # GitHub maps a commit to a user by its author email, and the committer types its date: a
        # commit with no mapped user is no signal, and :func:`last_word` counts one only from an
        # outside login, with its time held inside the thread's life.
        commit = node.get("commit") or {}
        user = (commit.get("author") or {}).get("user")
        if not isinstance(user, Mapping) or not user.get("login"):
            return None
        return {"at": commit.get("committedDate"), "commit": True, **_who(user)}
    if kind in ("ReopenedEvent", "ReadyForReviewEvent"):
        return {"at": node.get("createdAt"), **_who(node.get("actor"))}
    return None


def parse(
    node: Mapping[str, Any], scope: str, *, form: str | None = None
) -> dict[str, Any] | None:
    """A search node as the thread facts :func:`needs` reads, or ``None`` when it is skipped.

    Skipped: a node of another type, a repo name of an unexpected shape, and (outside the form
    rule) a private or archived repo. *form* is the form rule's meta words for a form search.
    """
    kind = node.get("__typename")
    if kind not in ("Issue", "PullRequest"):
        return None
    repo_node = node.get("repository") or {}
    repo = str(repo_node.get("nameWithOwner") or "")
    if not _REPO.match(repo):
        return None
    if repo_node.get("isArchived") or (form is None and repo_node.get("isPrivate")):
        return None
    try:
        number = int(node["number"])
    except (KeyError, TypeError, ValueError):
        return None
    timeline = node.get("timelineItems") or {}
    nodes = [n for n in timeline.get("nodes") or [] if isinstance(n, Mapping)]
    events = [e for e in (_event(n) for n in nodes) if e is not None]
    return {
        "repo": repo,
        "number": number,
        "pr": kind == "PullRequest",
        "title": question_shape.plain(str(node.get("title") or "")),
        "opened_at": node.get("createdAt"),
        "author": _who(node.get("author")),
        "events": events,
        # More events than were read: an older word may sit outside the window.
        "cut": int(timeline.get("filteredCount") or 0) > len(nodes),
        "form": form,
        "scope": scope,
    }


# ── reading ───────────────────────────────────────────────────────────────────


async def _search(
    client: httpx.AsyncClient,
    url: str,
    headers: Mapping[str, str],
    q: str,
    owner: str,
    *,
    with_repos: bool,
) -> tuple[list[dict[str, Any]], int, dict[str, Any] | None, str | None]:
    """(nodes, search total, the repositories block, error) over at most :data:`MAX_PAGES`."""
    nodes: list[dict[str, Any]] = []
    total = 0
    repos: dict[str, Any] | None = None
    after: str | None = None
    for page in range(MAX_PAGES):
        variables = {"q": q, "after": after, "owner": owner, "withRepos": with_repos and not page}
        try:
            response = await client.post(
                url,
                headers=dict(headers),
                json={"query": SEARCH_QUERY, "variables": variables},
                timeout=TIMEOUT_S,
            )
        except httpx.HTTPError as exc:
            return nodes, total, repos, f"GitHub did not answer ({type(exc).__name__})."
        if response.status_code != 200:
            return nodes, total, repos, f"GitHub answered HTTP {response.status_code}."
        try:
            body = response.json()
        except ValueError:
            return nodes, total, repos, "GitHub's answer was not JSON."
        if not isinstance(body, Mapping):
            return nodes, total, repos, "GitHub's answer had an unexpected shape."
        errors = body.get("errors")
        if errors:
            first = errors[0] if isinstance(errors, list) and errors else {}
            kind = first.get("type") if isinstance(first, Mapping) else None
            what = kind if isinstance(kind, str) and _ERROR_TYPE.fullmatch(kind) else ""
            return nodes, total, repos, f"GitHub's search returned {what or 'an error'}."
        data = body.get("data") or {}
        found = data.get("search") if isinstance(data, Mapping) else None
        if not isinstance(found, Mapping):
            return nodes, total, repos, "GitHub's search came back empty."
        if not page:
            total = int(found.get("issueCount") or 0)
            owner_node = data.get("repositoryOwner")
            if with_repos:
                repos = (owner_node or {}).get("repositories") if owner_node else None
        page_nodes = found.get("nodes")
        if not isinstance(page_nodes, list):
            return nodes, total, repos, "GitHub's search answer had no item list."
        if any(not _complete(n) for n in page_nodes):
            return nodes, total, repos, "GitHub's search left items out or half read."
        nodes += page_nodes
        info = found.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            if len(nodes) != total:
                return (
                    nodes,
                    total,
                    repos,
                    (f"GitHub's search counted {total} open items but returned {len(nodes)}."),
                )
            return nodes, total, repos, None
        after = info.get("endCursor")
    return nodes, total, repos, f"More than {MAX_PAGES * PAGE} open items; the list was cut."


def _complete(node: Any) -> bool:
    """A search node with every field :func:`parse` needs (a null node is a partial answer)."""
    if not isinstance(node, Mapping):
        return False
    if node.get("__typename") not in ("Issue", "PullRequest"):
        return True  # another type is skipped by parse, never half read
    repo = node.get("repository")
    timeline = node.get("timelineItems")
    return (
        isinstance(node.get("number"), int)
        and isinstance(node.get("createdAt"), str)
        and "author" in node
        and isinstance(repo, Mapping)
        and isinstance(repo.get("nameWithOwner"), str)
        and isinstance(timeline, Mapping)
        and isinstance(timeline.get("nodes"), list)
    )


def _mismatch(total: int, repos: Mapping[str, Any] | None) -> str | None:
    """Why the search total cannot be believed against the repos' own open counts, if it cannot."""
    if not isinstance(repos, Mapping):
        return "The account's public repos could not be counted."
    open_count = sum(
        int(((n or {}).get("issues") or {}).get("totalCount") or 0)
        + int(((n or {}).get("pullRequests") or {}).get("totalCount") or 0)
        for n in repos.get("nodes") or []
    )
    more = bool((repos.get("pageInfo") or {}).get("hasNextPage"))
    # Past 100 repos the sum is a floor: only a search total below it is a sure mismatch.
    if total < open_count or (total != open_count and not more):
        return f"The search found {total} open items but the public repos hold {open_count}."
    return None


async def read(
    client: httpx.AsyncClient,
    graphql_url: str,
    accounts: Sequence[tuple[str, str, str]],
    form_repo: tuple[str, str, str] | None,
    previous: Mapping[str, Any] | None,
    now: float,
    config_error: str | None = None,
) -> dict[str, Any]:
    """The ``_facts["community"]`` of one company load.

    *accounts* are ``(account, token, no-token note)`` for each watched account; *form_repo* is
    ``(owner/product-feedback, token, no-token note)`` when that repo is on the list. *previous*
    is the last held facts, for carrying a failed scope's rows forward. *config_error* says the
    sweep configuration (where most of the repo list comes from) could not be read: then a scope
    the last facts had and this load lacks is kept as failed, never dropped as if read clean.
    """
    scopes: dict[str, dict[str, Any]] = {}
    threads: list[dict[str, Any]] = []
    old = previous if isinstance(previous, Mapping) else {}
    old_scopes = old.get("scopes") or {}
    old_threads = old.get("threads") or []

    def failed(scope: str, error: str) -> None:
        last_good = (old_scopes.get(scope) or {}).get("read_at")
        keep = isinstance(last_good, (int, float)) and now - float(last_good) <= CARRY_S
        scopes[scope] = {"ok": False, "read_at": last_good if keep else None, "error": error}
        if keep:
            threads.extend(t for t in old_threads if t.get("scope") == scope)

    async def one(account: str, token: str, note: str) -> None:
        scope = account_scope(account)
        if not token:
            failed(scope, note)
            return
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        nodes, total, repos, error = await _search(
            client, graphql_url, headers, account_query(account), account, with_repos=True
        )
        error = error or _mismatch(total, repos)
        if error:
            _logger.warning("community: %s not read cleanly: %s", scope, error)
            failed(scope, error)
            return
        scopes[scope] = {"ok": True, "read_at": now, "error": None}
        threads.extend(t for t in (parse(n, scope) for n in nodes) if t is not None)

    async def form(repo: str, token: str, note: str) -> None:
        scope = form_scope(repo)
        if not token:
            failed(scope, note)
            return
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        name = repo.partition("/")[2].lower()
        for rule_repo, prefix, words in FORM_RULES:
            if rule_repo != name:
                continue
            nodes, _total, _repos, error = await _search(
                client, graphql_url, headers, form_query(repo, prefix), "", with_repos=False
            )
            if error:
                failed(scope, error)
                return
            for node in nodes:
                title = question_shape.plain(str(node.get("title") or ""))
                if title.lower().startswith(prefix):
                    thread = parse(node, scope, form=words)
                    if thread is not None and thread["repo"].lower() == repo.lower():
                        threads.append(thread)
        scopes[scope] = {"ok": True, "read_at": now, "error": None}

    for account, token, note in accounts:
        await one(account, token, note)
    if form_repo is not None:
        await form(*form_repo)
    watched = [a.lower() for a, _t, _n in accounts]
    if config_error:
        for sid in old_scopes:
            if sid not in scopes:
                failed(sid, config_error)
        watched += [a for a in old.get("accounts") or [] if a not in watched]
        if not scopes:
            # A first load with no owner left: one failed scope, so the source reads as unknown and
            # never as cleanly read with nothing open (fix check 1, 2026-12-10).
            scopes[ALL_SCOPE] = {"ok": False, "read_at": None, "error": config_error}
    return {
        "accounts": watched,
        "scopes": scopes,
        "threads": threads,
    }


def form_repo_of(repos: Sequence[str]) -> str | None:
    """The first listed repo whose name part has a form rule, as written in the list."""
    names = {rule[0] for rule in FORM_RULES}
    return next((r for r in repos if r.partition("/")[2].lower() in names), None)


def most_searches(form: str | None) -> int:
    """The most GraphQL calls the read of one form repo makes."""
    name = (form or "").partition("/")[2].lower()
    return MAX_PAGES * sum(rule[0] == name for rule in FORM_RULES)


# ── needs ─────────────────────────────────────────────────────────────────────


def _facts(held: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    facts = ((held or {}).get("_facts") or {}).get(SOURCE)
    return facts if isinstance(facts, Mapping) else None


def trusted(who: Mapping[str, Any], people: frozenset[str], accounts: frozenset[str]) -> bool:
    """A bot, a listed person or a watched account. A deleted user (no login) is not."""
    login = str(who.get("login") or "").lower()
    if who.get("bot") or login.endswith("[bot]") or login in git_issues.BOT_LOGINS:
        return True
    return bool(login) and (login in people or login in accounts)


def is_bot(who: Mapping[str, Any]) -> bool:
    login = str(who.get("login") or "").lower()
    return bool(who.get("bot")) or login.endswith("[bot]") or login in git_issues.BOT_LOGINS


def shown_login(login: Any) -> str:
    text = question_shape.plain(str(login or ""))
    return text if _LOGIN.match(text) else "unknown"


def form_applies(
    thread: Mapping[str, Any], people: frozenset[str], accounts: frozenset[str]
) -> bool:
    """The form rule holds only for an issue a trusted person (not a bot) opened."""
    author = thread.get("author") or {}
    return (
        bool(thread.get("form"))
        and not thread.get("pr")
        and not is_bot(author)
        and trusted(author, people, accounts)
    )


def outside_opener(
    thread: Mapping[str, Any], people: frozenset[str], accounts: frozenset[str]
) -> bool:
    """The opening post is an outside person's (a form issue's counts as theirs)."""
    author = thread.get("author") or {}
    return form_applies(thread, people, accounts) or not trusted(author, people, accounts)


def last_word(
    thread: Mapping[str, Any],
    people: frozenset[str],
    accounts: frozenset[str],
    now: float | None = None,
) -> tuple[str, float, bool, bool] | None:
    """(login, time, ours-before, unread) of the outside word the thread waits on, or ``None``.

    The newest human event decides (bots skipped), whoever opened the thread; when that event has
    no readable time the next older theirs gives it. A form issue's opening post is theirs. With
    only bots in the window the opening post decides, so a trusted opener lists nothing. A commit
    counts only from an outside login, its time held between the opening and *now*. When the
    window was cut and holds no human event, the last word is unknown: an outside opener's thread
    stays listed with *unread* true and the opening time, never late on that basis.
    """
    opening = {"at": thread.get("opened_at"), **dict(thread.get("author") or {})}
    form = form_applies(thread, people, accounts)
    opened = _stamp(opening.get("at"))

    def counts(event: Mapping[str, Any]) -> bool:
        if is_bot(event):
            return False
        return not event.get("commit") or not trusted(event, people, accounts)

    later = [e for e in thread.get("events") or [] if counts(e)]
    if thread.get("cut") and not later:
        if not outside_opener(thread, people, accounts) or math.isnan(opened):
            return None
        login = "" if form else str(opening.get("login") or "")
        return login, opened, False, True
    human = [(i, e) for i, e in enumerate([opening, *later]) if i or not is_bot(e)]

    def theirs(i: int, event: Mapping[str, Any]) -> bool:
        return (i == 0 and form) or not trusted(event, people, accounts)

    for pos in range(len(human) - 1, -1, -1):
        i, event = human[pos]
        if not theirs(i, event):
            return None
        at = _stamp(event.get("at"))
        if math.isnan(at):
            continue
        if event.get("commit"):
            at = max(at, opened) if not math.isnan(opened) else at
            at = min(at, now) if now is not None else at
        ours_before = any(not theirs(j, e) for j, e in human[:pos])
        login = "" if (i == 0 and form) else str(event.get("login") or "")
        return login, at, ours_before, False
    return None


def _ago(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    return f"{int(seconds // 86400)} d ago"


def _live_scopes(facts: Mapping[str, Any], now: float) -> frozenset[str]:
    """Scopes whose last good read is at most :data:`CARRY_S` old. The Git load keeps its last
    answer while every repo fails, so the limit is applied here as well as in :func:`read`."""
    live = set()
    for sid, scope in (facts.get("scopes") or {}).items():
        at = (scope or {}).get("read_at")
        if isinstance(at, (int, float)) and now - float(at) <= CARRY_S:
            live.add(sid)
    return frozenset(live)


def _rows(
    held: Mapping[str, Any] | None, now: float, people: Sequence[str] | None
) -> list[tuple[dict[str, Any], bool]]:
    """(item, opened by an outside person) for each listed thread."""
    facts = _facts(held)
    if facts is None:
        return []
    crew = people if people is not None else [p.login for p in git_issues.people()]
    trusted_people = frozenset(p.lower() for p in crew)
    accounts = frozenset(str(a).lower() for a in facts.get("accounts") or [])
    live = _live_scopes(facts, now)
    out: list[tuple[dict[str, Any], bool]] = []
    seen: set[str] = set()
    for thread in facts.get("threads") or []:
        if str(thread.get("scope") or "") not in live:
            continue
        rid = item_id(thread["repo"], thread["number"])
        if rid in seen:
            continue
        word = last_word(thread, trusted_people, accounts, now)
        if word is None:
            continue
        seen.add(rid)
        login, at, ours_before, unread = word
        repo, number, pr = str(thread["repo"]), int(thread["number"]), bool(thread.get("pr"))
        late = not unread and now - at >= LATE_S
        kind = "community-late" if late else "community-reply" if ours_before else "community-new"
        form = form_applies(thread, trusted_people, accounts)
        who = f"from {thread['form']}" if form and not login else f"from {shown_login(login)}"
        head = f"{repo.partition('/')[2]} #{number} · {who}"
        if unread:
            meta = f"{head} · last word not read"
        elif kind == "community-new":
            meta = f"{head} · no reply yet"
        elif kind == "community-reply":
            meta = f"{head} · replied {_ago(max(0.0, now - at))}"
        else:
            meta = head
        since = _iso(at)
        item = {
            "id": rid,
            "kind": kind,
            "tone": "urgent" if late else "review",
            "title": git_issues.clean_title(str(thread.get("title") or "")) or f"#{number}",
            "meta": meta,
            "url": f"https://github.com/{repo}/{'pull' if pr else 'issues'}/{number}",
            "since": since,
            "state": {"repo": repo.lower(), "number": number, "pr": pr, "word": since},
            "scope": str(thread.get("scope") or ""),
            "for_you": True,
        }
        out.append((item, outside_opener(thread, trusted_people, accounts)))
    out.sort(key=lambda pair: (pair[0]["tone"] != "urgent", pair[0]["since"]))
    return out


def needs(
    held: Mapping[str, Any] | None, now: float, people: Sequence[str] | None = None
) -> list[dict[str, Any]]:
    """The community items of the held Git answer, late first, then oldest outside word first.

    *people* are the trusted logins; ``None`` reads "Issue people". Each item: ``{id, kind,
    tone, title, meta, url, since, state, scope, for_you}``.
    """
    return [item for item, _outside in _rows(held, now, people)]


def ids(held: Mapping[str, Any] | None, now: float) -> frozenset[str]:
    """The ids the issue source leaves out: listed here and opened by an outside person. A team
    or bot issue an outsider commented on stays in the issue list too, with its own kind."""
    return frozenset(item["id"] for item, outside in _rows(held, now, None) if outside)


def pull_ids(facts: Mapping[str, Any]) -> frozenset[str]:
    """The ids of the pull request threads in *facts*."""
    return frozenset(
        item_id(str(t["repo"]), t["number"]) for t in facts.get("threads") or [] if t.get("pr")
    )


def hide(facts: Mapping[str, Any], names: frozenset[str]) -> dict[str, Any]:
    """The community *facts* without issue threads of the repositories in *names* (lower case),
    pull requests kept. A form scope of theirs reads as failed, and each one a scope here
    covers gets a failed scope of its own, so the source reads as unknown. The owner's account
    scope stays as read: its other repositories are still tidied and recorded."""
    threads = [
        t
        for t in facts.get("threads") or []
        if t.get("pr") or str(t.get("repo")).lower() not in names
    ]
    scopes = dict(facts.get("scopes") or {})
    for name in sorted(names):
        form = form_scope(name)
        if form not in scopes and account_scope(name.partition("/")[0]) not in scopes:
            continue
        if form in scopes:
            scopes[form] = {**scopes[form], "ok": False}
        scopes[f"community:hidden:{name}"] = {"ok": False, "read_at": None, "error": "hidden"}
    return {**facts, "threads": threads, "scopes": scopes}


def scope_ids(held: Mapping[str, Any] | None) -> list[dict[str, Any]] | None:
    """``{id, ok, read_at}`` per scope, or ``None`` when the held answer has no community facts."""
    facts = _facts(held)
    if facts is None:
        return None
    out = []
    for sid, scope in (facts.get("scopes") or {}).items():
        read_at = scope.get("read_at")
        out.append(
            {
                "id": sid,
                "ok": bool(scope.get("ok")),
                "read_at": _iso(float(read_at)) if isinstance(read_at, (int, float)) else None,
            }
        )
    return out


def worse(old: Mapping[str, Any], now: Mapping[str, Any]) -> str | None:
    """A dismissed row comes back only when they write again (turning red does not)."""
    return "they wrote again" if old.get("word") != now.get("word") else None


BACK_IF = "they write again"
