"""From the community (2026-12-10): who counts, when a row shows, and what a failed read keeps.

Nothing here reaches GitHub. Accounts and logins are made up (contoso, outside-user).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import httpx
import pytest

from ae_omni_policies import community_issues as ci

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC).timestamp()
DAY = 86400.0
ACCOUNTS = ["contoso", "fabrikam"]
PEOPLE = ["team-member"]


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def actor(login: str | None, bot: bool = False) -> dict[str, Any] | None:
    if login is None:
        return None
    return {"__typename": "Bot" if bot else "User", "login": login}


def comment(login: str | None, at: float, *, bot: bool = False, hidden: bool = False) -> dict:
    return {
        "__typename": "IssueComment",
        "createdAt": iso(at),
        "isMinimized": hidden,
        "author": actor(login, bot),
    }


def node(
    number: int = 1,
    *,
    author: str | None = "outside-user",
    bot: bool = False,
    title: str = "Add a dark skin",
    repo: str = "contoso/skins",
    opened: float = NOW - DAY,
    events: list[dict[str, Any]] | None = None,
    pr: bool = False,
    private: bool = False,
    archived: bool = False,
    total: int | None = None,
) -> dict[str, Any]:
    events = events or []
    return {
        "__typename": "PullRequest" if pr else "Issue",
        "number": number,
        "title": title,
        "createdAt": iso(opened),
        "author": actor(author, bot),
        "repository": {"nameWithOwner": repo, "isPrivate": private, "isArchived": archived},
        "timelineItems": {
            "filteredCount": len(events) if total is None else total,
            "nodes": events,
        },
    }


def held(*threads: dict[str, Any], scopes: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "_facts": {
            "community": {
                "accounts": ACCOUNTS,
                # Every thread's scope read cleanly just now, unless a test says otherwise.
                "scopes": scopes
                or {
                    "community:account:contoso": {"ok": True, "read_at": NOW},
                    **{t["scope"]: {"ok": True, "read_at": NOW} for t in threads},
                },
                "threads": list(threads),
            }
        }
    }


def items(*nodes: dict[str, Any], now: float = NOW, form: str | None = None) -> list[dict]:
    scope = ci.form_scope("contoso/product-feedback") if form else ci.account_scope("contoso")
    threads = [ci.parse(n, scope, form=form) for n in nodes]
    return ci.needs(held(*[t for t in threads if t]), now, PEOPLE)


# ── who counts ────────────────────────────────────────────────────────────────


def test_an_outside_author_gives_a_new_row() -> None:
    [item] = items(node(1))
    assert item["kind"] == "community-new" and item["tone"] == "review"
    assert item["meta"] == "skins #1 · from outside-user · no reply yet"
    assert item["id"] == "community:contoso/skins#1"
    assert item["scope"] == "community:account:contoso"
    assert item["url"] == "https://github.com/contoso/skins/issues/1"
    assert item["since"] == iso(NOW - DAY) and item["for_you"] is True
    assert item["state"] == {
        "repo": "contoso/skins",
        "number": 1,
        "pr": False,
        "word": iso(NOW - DAY),
    }


@pytest.mark.parametrize("login", ["team-member", "Team-Member", "contoso", "FABRIKAM"])
def test_a_trusted_author_gives_no_row(login: str) -> None:
    assert items(node(author=login)) == []


def test_a_watched_account_is_trusted_with_no_people_set() -> None:
    thread = ci.parse(node(author="contoso"), ci.account_scope("contoso"))
    assert ci.needs(held(thread), NOW, []) == []


@pytest.mark.parametrize(
    ("login", "bot"),
    [
        ("renovate", True),
        ("github-actions", False),
        ("ae-automation-bot", False),
        ("dependabot[bot]", False),
    ],
)
def test_bots_give_no_row(login: str, bot: bool) -> None:
    assert items(node(author=login, bot=bot)) == []


def test_a_deleted_user_counts_as_outside() -> None:
    [item] = items(node(author=None))
    assert "from unknown" in item["meta"]


# ── the diagram form rule ─────────────────────────────────────────────────────


def test_a_diagram_title_by_a_trusted_login_is_community() -> None:
    n = node(
        author="contoso",
        title="[diagram] bug: arrows overlap",
        repo="contoso/product-feedback",
        private=True,
    )
    [item] = items(n, form="the Diagram Tool form")
    assert item["meta"] == "product-feedback #1 · from the Diagram Tool form · no reply yet"
    assert item["scope"] == "community:form:contoso/product-feedback"


def test_a_diagram_title_elsewhere_is_not() -> None:
    assert items(node(author="contoso", title="[diagram] bug: x")) == []


def test_a_diagram_title_by_a_bot_is_not() -> None:
    n = node(author="github-actions", title="[diagram] bug", repo="contoso/product-feedback")
    assert items(n, form="the Diagram Tool form") == []


# ── the last word ─────────────────────────────────────────────────────────────


def test_our_reply_last_gives_no_row() -> None:
    assert items(node(events=[comment("team-member", NOW - 3600)])) == []


def test_their_reply_after_ours_is_they_replied() -> None:
    events = [comment("team-member", NOW - 5 * 3600), comment("outside-user", NOW - 2 * 3600)]
    [item] = items(node(events=events))
    assert item["kind"] == "community-reply"
    assert item["meta"].endswith("· replied 2 h ago")


def test_bot_comments_are_skipped() -> None:
    events = [comment("github-actions", NOW - 60), comment("renovate", NOW - 30, bot=True)]
    [item] = items(node(events=events))
    assert item["kind"] == "community-new"


def test_a_second_outsider_counts_as_theirs() -> None:
    events = [comment("team-member", NOW - 7200), comment("another-user", NOW - 3600)]
    [item] = items(node(events=events))
    assert item["kind"] == "community-reply" and item["since"] == iso(NOW - 3600)


def test_an_outside_comment_on_our_own_issue_is_listed() -> None:
    [item] = items(node(author="contoso", events=[comment("outside-user", NOW - 3600)]))
    assert item["kind"] == "community-reply" and "from outside-user" in item["meta"]


def test_a_minimized_comment_does_not_count() -> None:
    events = [comment("team-member", NOW - 7200), comment("spammer", NOW - 60, hidden=True)]
    assert items(node(events=events)) == []


def test_a_pending_review_of_ours_does_not_count() -> None:
    pending = {
        "__typename": "PullRequestReview",
        "submittedAt": None,
        "author": actor("team-member"),
    }
    [item] = items(node(pr=True, events=[pending]))
    assert item["kind"] == "community-new"


def test_their_commit_after_our_review_is_theirs() -> None:
    review = {
        "__typename": "PullRequestReview",
        "submittedAt": iso(NOW - 7200),
        "author": actor("team-member"),
    }
    push = {
        "__typename": "PullRequestCommit",
        "commit": {"committedDate": iso(NOW - 3600), "author": {"user": actor("outside-user")}},
    }
    [item] = items(node(pr=True, events=[review, push]))
    assert item["kind"] == "community-reply"


def test_a_trusted_review_on_a_pull_request_is_ours() -> None:
    review = {
        "__typename": "PullRequestReview",
        "submittedAt": iso(NOW - 60),
        "author": actor("team-member"),
    }
    assert items(node(pr=True, events=[review])) == []


@pytest.mark.parametrize("event", ["ReopenedEvent", "ReadyForReviewEvent"])
def test_a_reopen_or_ready_by_them_after_our_word_is_theirs(event: str) -> None:
    events = [
        comment("team-member", NOW - 7200),
        {"__typename": event, "createdAt": iso(NOW - 3600), "actor": actor("outside-user")},
    ]
    [item] = items(node(pr=True, events=events))
    assert item["kind"] == "community-reply"


# ── the seven day turn and pull requests ──────────────────────────────────────


def test_exactly_seven_days_is_late_and_urgent() -> None:
    [item] = items(node(opened=NOW - 7 * DAY))
    assert item["kind"] == "community-late" and item["tone"] == "urgent"
    assert item["meta"] == "skins #1 · from outside-user"


def test_six_days_23_hours_is_still_review() -> None:
    [item] = items(node(opened=NOW - 7 * DAY + 3600))
    assert item["kind"] == "community-new" and item["tone"] == "review"


def test_a_pull_request_links_to_pull() -> None:
    [item] = items(node(7, pr=True))
    assert item["url"] == "https://github.com/contoso/skins/pull/7" and item["state"]["pr"]


def test_archived_or_private_results_are_dropped() -> None:
    assert items(node(1, archived=True), node(2, private=True)) == []


# ── outside text is data ──────────────────────────────────────────────────────


def test_hidden_characters_leave_the_title_and_odd_logins_show_unknown() -> None:
    title = "Fix ‮evil‬ skin\U000e0041\U000e0042 now"
    [item] = items(node(title=title, author="bad login​"))
    assert item["title"] == "Fix evil skin now"
    assert "from unknown" in item["meta"]


def test_the_link_is_built_from_repo_and_number_only() -> None:
    n = node(repo="contoso/skins")
    n["url"] = "https://evil.example/phish"
    [item] = items(n)
    assert item["url"] == "https://github.com/contoso/skins/issues/1"


def test_a_repo_name_of_an_odd_shape_is_skipped() -> None:
    assert items(node(repo="contoso/skins/../x")) == []


def test_ids_are_lower_case() -> None:
    [item] = items(node(repo="Contoso/Skins"))
    assert item["id"] == "community:contoso/skins#1"
    assert ci.ids(held(ci.parse(node(repo="Contoso/Skins"), "s")), NOW) == {item["id"]}


def test_dismissal_comes_back_only_when_they_write_again() -> None:
    old = {"repo": "contoso/skins", "number": 1, "pr": False, "word": "2026-12-01T00:00:00Z"}
    assert ci.worse(old, dict(old)) is None
    assert ci.worse(old, {**old, "word": "2026-12-09T00:00:00Z"}) == "they wrote again"


# ── reading ───────────────────────────────────────────────────────────────────


class Search:
    """A fake GraphQL endpoint for :func:`community_issues.read`."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.queries: list[str] = []
        self.tokens: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        variables = json.loads(request.content)["variables"]
        self.queries.append(variables["q"])
        self.tokens.append(request.headers.get("authorization", ""))
        answer = self.answers.get(variables["q"], body([]))
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, int):
            return httpx.Response(answer, json={})
        return httpx.Response(200, json=answer)


def body(
    nodes: list[dict],
    *,
    total: int | None = None,
    opened: int | None = None,
    more: bool = False,
    errors: list | None = None,
) -> dict[str, Any]:
    count = len(nodes) if total is None else total
    out: dict[str, Any] = {
        "data": {
            "search": {
                "issueCount": count,
                "pageInfo": {"hasNextPage": more, "endCursor": "next"},
                "nodes": nodes,
            },
            "repositoryOwner": {
                "repositories": {
                    "pageInfo": {"hasNextPage": False},
                    "nodes": [
                        {
                            "issues": {"totalCount": count if opened is None else opened},
                            "pullRequests": {"totalCount": 0},
                        }
                    ],
                }
            },
        }
    }
    if errors:
        out["errors"] = errors
    return out


Q = ci.account_query("contoso")


async def read(
    fake: Search, previous: Any = None, *, now: float = NOW, token: str = "t-1", form: bool = False
) -> dict[str, Any]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
        form_repo = ("contoso/product-feedback", token, "no token") if form else None
        return await ci.read(
            client,
            "https://api.github.test/graphql",
            [("contoso", token, "Add AE_GIT_TOKEN_CONTOSO.")],
            form_repo,
            previous,
            now,
        )


async def test_a_clean_read_stores_threads_and_a_good_scope() -> None:
    facts = await read(Search({Q: body([node(1)])}))
    assert facts["scopes"]["community:account:contoso"] == {
        "ok": True,
        "read_at": NOW,
        "error": None,
    }
    assert [t["number"] for t in facts["threads"]] == [1]


async def test_a_third_page_cut_marks_the_scope_unclean() -> None:
    fake = Search(
        {Q: [body([node(1)], more=True), body([node(2)], more=True), body([node(3)], more=True)]}
    )
    facts = await read(fake)
    assert len(fake.queries) == 3
    assert facts["scopes"]["community:account:contoso"]["ok"] is False


async def test_a_search_total_that_misses_items_marks_the_scope_unclean() -> None:
    facts = await read(Search({Q: body([node(1)], opened=2)}))
    scope = facts["scopes"]["community:account:contoso"]
    assert scope["ok"] is False and "public repos hold 2" in scope["error"]


@pytest.mark.parametrize(
    "answer",
    [502, body([], errors=[{"type": "RATE_LIMITED", "message": "slow down"}])],
)
async def test_a_failed_read_carries_rows_forward_within_a_day(answer: Any) -> None:
    good = await read(Search({Q: body([node(1)])}), now=NOW - 23 * 3600)
    facts = await read(Search({Q: answer}), good)
    scope = facts["scopes"]["community:account:contoso"]
    assert scope["ok"] is False and scope["read_at"] == NOW - 23 * 3600
    assert [i["id"] for i in ci.needs(held(*facts["threads"]), NOW, PEOPLE)] == [
        "community:contoso/skins#1"
    ]


async def test_carried_rows_are_dropped_after_a_day_but_the_scope_stays_unread() -> None:
    good = await read(Search({Q: body([node(1)])}), now=NOW - 25 * 3600)
    facts = await read(Search({Q: 502}), good)
    scope = facts["scopes"]["community:account:contoso"]
    assert scope["ok"] is False and scope["read_at"] is None and facts["threads"] == []
    assert ci.scope_ids({"_facts": {"community": facts}}) == [
        {"id": "community:account:contoso", "ok": False, "read_at": None}
    ]


async def test_no_token_is_an_unread_scope_naming_the_variable() -> None:
    fake = Search({})
    facts = await read(fake, token="")
    assert fake.queries == []
    assert facts["scopes"]["community:account:contoso"]["error"] == "Add AE_GIT_TOKEN_CONTOSO."


async def test_the_form_search_keeps_only_diagram_titles_of_that_repo() -> None:
    fq = ci.form_query("contoso/product-feedback", "[diagram]")
    nodes = [
        node(1, author="contoso", title="[diagram] bug: x", repo="contoso/product-feedback"),
        node(
            2, author="contoso", title="Other [diagram] mention", repo="contoso/product-feedback"
        ),
    ]
    fake = Search({fq: body(nodes)})
    facts = await read(fake, form=True)
    assert fake.queries == [Q, fq]
    assert [(t["number"], t["form"]) for t in facts["threads"]] == [(1, "the Diagram Tool form")]
    assert facts["scopes"]["community:form:contoso/product-feedback"]["ok"] is True


def test_the_form_repo_is_found_by_name_in_the_list() -> None:
    assert ci.form_repo_of(["contoso/web", "Contoso/Product-Feedback"]) == (
        "Contoso/Product-Feedback"
    )
    assert ci.form_repo_of(["contoso/web"]) is None


# ── review round 1 (2026-12-10) ───────────────────────────────────────────────


def commit(login: str | None, at: float) -> dict[str, Any]:
    user = actor(login) if login else None
    return {
        "__typename": "PullRequestCommit",
        "commit": {"committedDate": iso(at), "author": {"user": user}},
    }


def test_rows_and_skip_ids_expire_a_day_after_the_last_good_read() -> None:
    # The Git load kept its old answer while every repo failed: no new read for 25 h.
    thread = ci.parse(node(1), ci.account_scope("contoso"))
    stale = held(
        thread, scopes={"community:account:contoso": {"ok": True, "read_at": NOW - 25 * 3600}}
    )
    assert ci.needs(stale, NOW, PEOPLE) == []
    assert ci.ids(stale, NOW) == frozenset()
    fresh = held(
        thread, scopes={"community:account:contoso": {"ok": True, "read_at": NOW - 23 * 3600}}
    )
    assert [i["id"] for i in ci.needs(fresh, NOW, PEOPLE)] == ["community:contoso/skins#1"]


@pytest.mark.parametrize(
    "answer",
    [
        body([None], total=1),  # type: ignore[list-item]
        body([], total=1, opened=1),
        body([{**node(1), "repository": None}]),
        body([{k: v for k, v in node(1).items() if k != "timelineItems"}]),
    ],
    ids=["null node", "fewer nodes than the total", "no repository", "no timeline"],
)
async def test_a_partial_search_answer_fails_the_scope_and_carries_rows(answer: Any) -> None:
    good = await read(Search({Q: body([node(1)])}), now=NOW - 3600)
    facts = await read(Search({Q: answer}), good)
    scope = facts["scopes"]["community:account:contoso"]
    assert scope["ok"] is False and scope["read_at"] == NOW - 3600
    assert [t["number"] for t in facts["threads"]] == [1]


@pytest.mark.parametrize(
    "answer",
    [body([None], total=1), body([], total=1)],  # type: ignore[list-item]
    ids=["null node", "fewer nodes than the total"],
)
async def test_a_partial_form_search_answer_fails_the_form_scope(answer: Any) -> None:
    fq = ci.form_query("contoso/product-feedback", "[diagram]")
    facts = await read(Search({fq: answer}), form=True)
    scope = facts["scopes"]["community:form:contoso/product-feedback"]
    assert scope["ok"] is False and facts["threads"] == []


async def _read_with(accounts: list[tuple[str, str, str]], previous: Any, config_error: Any):
    async with httpx.AsyncClient(transport=httpx.MockTransport(Search({}))) as client:
        return await ci.read(
            client, "https://api.github.test/graphql", accounts, None, previous, NOW, config_error
        )


async def test_a_failed_sweep_configuration_keeps_owners_it_no_longer_lists_as_failed() -> None:
    fq = ci.account_query("fabrikam")
    fake = Search({Q: body([node(1)]), fq: body([node(2, repo="fabrikam/web")])})
    async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
        good = await ci.read(
            client,
            "https://api.github.test/graphql",
            [("contoso", "t", ""), ("fabrikam", "t", "")],
            None,
            None,
            NOW - 3600,
        )
    # The configuration read fails and fabrikam's repos came only from it.
    facts = await _read_with(
        [("contoso", "t", "")], good, "The sweep configuration could not be read."
    )
    lost = facts["scopes"]["community:account:fabrikam"]
    assert lost["ok"] is False and lost["read_at"] == NOW - 3600
    assert lost["error"] == "The sweep configuration could not be read."
    assert "fabrikam" in facts["accounts"]
    assert sorted(t["number"] for t in facts["threads"]) == [2]  # contoso read clean, empty
    # A good configuration read may remove the owner.
    facts = await _read_with([("contoso", "t", "")], good, None)
    assert "community:account:fabrikam" not in facts["scopes"]
    assert facts["accounts"] == ["contoso"]


def test_a_trusted_openers_pull_request_with_an_unlinked_commit_is_not_listed() -> None:
    n = node(pr=True, author="team-member", events=[commit(None, NOW - 60)])
    assert items(n) == []


def test_a_commit_authored_as_the_owner_leaves_an_outside_pull_request_listed() -> None:
    [item] = items(node(pr=True, events=[commit("contoso", NOW - 60)]))
    assert item["kind"] == "community-new" and item["since"] == iso(NOW - DAY)


def test_a_commit_dated_2001_does_not_make_the_row_late() -> None:
    old = datetime(2001, 1, 1, tzinfo=UTC).timestamp()
    review = {
        "__typename": "PullRequestReview",
        "submittedAt": iso(NOW - 7200),
        "author": actor("team-member"),
    }
    [item] = items(node(pr=True, events=[review, commit("outside-user", old)]))
    assert item["kind"] == "community-reply" and item["tone"] == "review"
    assert item["since"] == iso(NOW - DAY)  # held at the opening, never before it


def test_a_window_cut_by_bots_keeps_the_row_and_says_the_last_word_is_unread() -> None:
    events = [comment("team-member", NOW - 9 * DAY)] + [
        comment("ci-bot", NOW - 8 * DAY + i, bot=True) for i in range(ci.TIMELINE)
    ]
    # The trusted reply sits outside the window: only the bots were read.
    n = node(opened=NOW - 10 * DAY, events=events[1:], total=len(events))
    [item] = items(n)
    assert item["kind"] == "community-new" and item["tone"] == "review"
    assert item["meta"] == "skins #1 · from outside-user · last word not read"


def test_an_all_bot_window_on_a_trusted_opening_post_lists_nothing() -> None:
    bots = [comment("ci-bot", NOW - i, bot=True) for i in range(5)]
    assert items(node(author="team-member", events=bots)) == []
    assert items(node(author="team-member", events=bots, total=40)) == []


def test_the_timeline_window_is_30() -> None:
    assert ci.TIMELINE == 30 and "last: 30" in ci.SEARCH_QUERY


def test_the_cross_check_counts_only_repos_the_account_owns() -> None:
    # A user account's repositories list also holds public repos the user only collaborates
    # on. The ``user:`` search never covers those, so summing them made every read of such an
    # account fail (2026-12-10: search 1, repos 15, 14 of them in another owner's repo).
    line = next(row for row in ci.SEARCH_QUERY.splitlines() if "repositories(" in row)
    assert "ownerAffiliations: OWNER" in line
    assert "privacy: PUBLIC" in line and "isArchived: false" in line


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("RATE_LIMITED", "GitHub's search returned RATE_LIMITED."),
        ("X" * 10_000, "GitHub's search returned an error."),
        ("RATE_LIMITED\nforged line", "GitHub's search returned an error."),
        ("rate limited <b>", "GitHub's search returned an error."),
        ({"nested": 1}, "GitHub's search returned an error."),
        (None, "GitHub's search returned an error."),
    ],
    ids=["plain-code", "oversized", "two-lines", "markup", "object", "none"],
)
async def test_only_a_plain_error_code_from_github_reaches_the_reason_and_the_log(
    kind: Any, reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    fake = Search({Q: body([], errors=[{"type": kind, "message": "ignored"}])})
    with caplog.at_level("WARNING", logger=ci.__name__):
        facts = await read(fake)
    assert facts["scopes"]["community:account:contoso"]["error"] == reason
    assert [r.getMessage() for r in caplog.records] == [
        f"community: community:account:contoso not read cleanly: {reason}"
    ]


async def test_a_failed_account_read_logs_its_reason(caplog: pytest.LogCaptureFixture) -> None:
    fake = Search({Q: body([node(1)], opened=15)})
    with caplog.at_level("WARNING", logger=ci.__name__):
        facts = await read(fake)
    assert facts["scopes"]["community:account:contoso"]["ok"] is False
    assert "The search found 1 open items but the public repos hold 15." in caplog.text


def test_the_form_rule_holds_only_for_an_issue_a_trusted_person_opened() -> None:
    form: dict[str, Any] = {
        "title": "[diagram] bug: x",
        "repo": "contoso/product-feedback",
        "private": True,
    }
    as_pr = items(node(author="contoso", pr=True, **form), form="the Diagram Tool form")
    assert as_pr == []  # a trusted opener's pull request is ours
    outside = items(node(author="outside-user", **form), form="the Diagram Tool form")
    assert outside[0]["meta"] == "product-feedback #1 · from outside-user · no reply yet"


def test_the_form_words_give_way_to_an_outside_commenter() -> None:
    form: dict[str, Any] = {
        "title": "[diagram] bug: x",
        "repo": "contoso/product-feedback",
        "private": True,
    }
    n = node(author="contoso", events=[comment("outside-user", NOW - 60)], **form)
    [item] = items(n, form="the Diagram Tool form")
    assert item["meta"].startswith("product-feedback #1 · from outside-user ·")


def test_a_non_utc_offset_is_late_at_exactly_seven_days() -> None:
    n = node()
    n["createdAt"] = (
        datetime.fromtimestamp(NOW - 7 * DAY, UTC).astimezone(timezone(timedelta(hours=-8)))
    ).isoformat()
    [item] = items(n)
    assert item["kind"] == "community-late" and item["tone"] == "urgent"
    n["createdAt"] = n["createdAt"].replace(":00-08:00", ":01-08:00")
    [item] = items(n)
    assert item["kind"] == "community-new"


def test_only_outside_opened_threads_are_skip_ids() -> None:
    scope = ci.account_scope("contoso")
    ours = ci.parse(
        node(1, author="dependabot[bot]", bot=True, events=[comment("outside-user", NOW - 60)]),
        scope,
    )
    theirs = ci.parse(node(2), scope)
    h = held(ours, theirs)
    assert {i["id"] for i in ci.needs(h, NOW, PEOPLE)} == {
        "community:contoso/skins#1",
        "community:contoso/skins#2",
    }
    assert ci.ids(h, NOW) == {"community:contoso/skins#2"}


async def test_a_failed_configuration_on_a_first_load_with_no_owner_is_never_clean() -> None:
    # Fix check 1: no previous facts, the configuration failed and no owner is left.
    facts = await _read_with([], None, "The sweep configuration could not be read.")
    assert facts["scopes"] == {
        ci.ALL_SCOPE: {
            "ok": False,
            "read_at": None,
            "error": "The sweep configuration could not be read.",
        }
    }
    assert ci.scope_ids({"_facts": {"community": facts}}) == [
        {"id": ci.ALL_SCOPE, "ok": False, "read_at": None}
    ]
    # A good configuration with no owner stays an empty clean read.
    assert (await _read_with([], None, None))["scopes"] == {}
