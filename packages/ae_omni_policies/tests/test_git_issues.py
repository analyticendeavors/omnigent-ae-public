"""GitHub issues in Needs you (2026-12-09): parsing, ranking, people and the issue scopes.

Every login and name here is made up (octo-a, octo-b, Ana, Ben); repos are contoso's.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from ae_omni_policies import admin_cards, card_config, community_issues, git_issues

REPO = "contoso/ops"
CREW = "octo-a=Ana=ana,octo-b=Ben=ben"
# 2026-12-09 20:00 UTC is noon on Wednesday Dec 9 in Pacific time.
NOW = datetime(2026, 12, 9, 20, 0, tzinfo=UTC).timestamp()


def node(
    number: int = 1,
    *,
    title: str = "Something",
    body: str = "",
    labels: tuple[str, ...] = (),
    assignees: tuple[str, ...] = (),
    author: str = "github-actions",
    bot: bool = True,
    created: str = "2026-12-07T10:00:00Z",
) -> dict[str, Any]:
    return {
        "number": number,
        "title": title,
        "url": f"https://github.com/{REPO}/issues/{number}",
        "createdAt": created,
        "updatedAt": created,
        "author": {"__typename": "Bot" if bot else "User", "login": author},
        "assignees": {"nodes": [{"login": a} for a in assignees]},
        "labels": {"nodes": [{"name": n} for n in labels]},
        "body": body,
    }


def facts(number: int = 1, **kw: Any) -> dict[str, Any]:
    parsed = git_issues.parse(node(number, **kw), REPO)
    assert parsed is not None
    return parsed


def overview(*issues: dict[str, Any], **repo: Any) -> dict[str, Any]:
    return {"repos": [{"repo": REPO, "_facts": {"issues": list(issues)}, **repo}]}


@pytest.fixture
def crew(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(git_issues.PEOPLE_ENV, CREW)


# ── people and the setting ──────────────────────────────────────────────────────


def test_people_reads_three_part_entries_in_order_and_skips_the_rest() -> None:
    env = {git_issues.PEOPLE_ENV: "octo-a=Ana=ana, bad-entry\nocto-b = Ben = ben,=x=y"}
    assert git_issues.people(env) == [
        git_issues.Person("octo-a", "Ana", "ana"),
        git_issues.Person("octo-b", "Ben", "ben"),
    ]
    assert git_issues.people({}) == []


def _people_field() -> admin_cards.Field_:
    return next(f for f in admin_cards.BY_ID["git"].fields if f.env == git_issues.PEOPLE_ENV)


def test_the_people_setting_is_editable_and_checked() -> None:
    field = _people_field()
    assert field.editable and admin_cards.EDITABLE[git_issues.PEOPLE_ENV] == "git"
    assert card_config.normalize(field, " octo-a = Ana = ana , octo-b=Ben=ben ") == CREW
    for bad in (
        "octo-a=Ana",
        "not a login!=Ana=ana",
        "octo-a=An\x07a=ana",
        "octo-a=Ana=" + "x" * 101,
    ):
        with pytest.raises(card_config.InvalidValue):
            card_config.normalize(field, bad)


# ── parsing ─────────────────────────────────────────────────────────────────────


def test_parse_keeps_facts_and_drops_the_body() -> None:
    body = (
        "### Review Checklist\n- [x] @octo-a reviewed\n- [ ] @Octo-B reviewed\n\n"
        "_Both boxes checked closes this issue._\n"
        "<!-- collab-review-checklist -->\nPlease review.\n- [ ] @octo-c reviewed\n"
        "<!-- approve:c1 --><!-- approve:c2 -->"
    )
    got = facts(body=body, labels=("Needs-Review", "automated"))
    assert "body" not in got and "Please review" not in str(got)
    assert got["checklist"] == {
        "octo-a": True,
        "octo-b": False,
    }  # the line under the marker is not a box
    assert got["labels"] == ["automated", "needs-review"]
    assert got["markers"] == ["collab-review-checklist"] and got["clips"] == 2
    assert git_issues.parse({"title": "no number"}, REPO) is None


def test_a_run_link_is_kept_only_for_this_repos_actions_runs() -> None:
    body = (
        "<!-- automation-sentinel -->\n"
        f"| [`a.yml`](https://github.com/{REPO}/actions/runs/123) | last success was 38d ago |\n"
        "| [`b.yml`](https://github.com/fabrikam/other/actions/runs/456) | |\n"
        f"| [`c.yml`](https://github.com/{REPO}/actions/runs/789/attempts/2) | 4d |\n"
        "| [`d.yml`](https://evil.example/actions/runs/1) | |\n"
        f"| [`e.yml`](https://github.com/{REPO}/actions/runs/55/job/66) | |\n"
        f"| [`f.yml`](https://github.com/{REPO}/actions/runs/77#summary-9) | |\n"
        f"| [`g.yml`](https://github.com/{REPO}/actions/runs/88/job/x) | |\n"
    )
    got = facts(body=body, labels=("automation-sentinel",))
    assert got["runs"] == [
        {"name": "a.yml", "url": f"https://github.com/{REPO}/actions/runs/123"},
        {"name": "e.yml", "url": f"https://github.com/{REPO}/actions/runs/55"},
        {"name": "f.yml", "url": f"https://github.com/{REPO}/actions/runs/77"},
    ]
    assert got["failing_days"] == 38
    # The marker alone, without the label its producer sets, reads no runs.
    assert "runs" not in facts(body=body)


def test_slots_count_open_tasks_and_a_ticked_skip() -> None:
    body = (
        "<!-- tracker-last-updated 2026-12-09 -->\n"
        "- [ ] Book guest <!-- slot:hc-2026-12-11 action:book -->\n"
        "- [x] Make thumbnail <!-- slot:hc-2026-12-11 action:thumb -->\n"
        "- [ ] Write post <!-- slot:ae-2026-12-10 action:post -->\n"
        "- [ ] Quoted <!-- slot:ae-2026-12-10 action:book --> mid-line\n"
        "- [x] Skip this week <!-- slot:ae-2026-12-10 action:skip -->\n"
    )
    got = facts(body=body, labels=("youtube-guests",))
    assert "slots" not in facts(body=body)  # not the tracker's label: no slots read
    assert got["slots"] == {
        "hc-2026-12-11": {"open": 1, "skip": False, "book": True},
        "ae-2026-12-10": {"open": 1, "skip": True, "book": False},
    }


# ── kinds ───────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("kw", "kind"),
    [
        (
            {"body": "<!-- collab-review-checklist -->", "labels": ("needs-review",)},
            "issue-checklist",
        ),
        # The tracker marker counts only with youtube-guests, the label its producer sets.
        ({"body": "<!-- tracker-last-updated -->", "labels": ("needs-review",)}, "issue-review"),
        ({"labels": ("youtube-guests", "needs-review")}, "issue-stream"),
        ({"body": "<!-- youtube-geo-audit:ae -->"}, "issue-report"),
        ({"labels": ("outbound-hold",)}, "issue-hold"),
        ({"labels": ("automation-sentinel",)}, "issue-sentinel"),
        ({"labels": ("hubspot-pruning",)}, "issue-prune"),
        ({"labels": ("youtube-shorts",)}, "issue-shorts"),
        ({"labels": ("parked", "needs-review")}, "issue-review"),  # the earlier rule wins
        ({"labels": ("parked",)}, "issue-report"),
        ({"labels": ("automated", "automation")}, "issue-review"),  # generic labels never rank
        ({"labels": ("something-new",)}, "issue-review"),
        ({}, "issue-review"),
    ],
)
def test_the_first_rule_that_matches_decides_the_kind(kw: dict[str, Any], kind: str) -> None:
    assert git_issues.kind_of(facts(**kw), []) == kind


def test_a_marker_counts_only_from_a_bot_or_a_listed_person() -> None:
    crew = git_issues.people({git_issues.PEOPLE_ENV: CREW})
    body = "- [ ] @octo-a reviewed\n<!-- collab-review-checklist -->"
    outsider = facts(body=body, author="stranger", bot=False)
    assert git_issues.kind_of(outsider, crew) == "issue-review"
    listed = facts(body=body, author="Octo-A", bot=False)
    assert git_issues.kind_of(listed, crew) == "issue-checklist"


# Text a bot copies from outside (a contact's name in the lead-enrichment table) trying to pass
# for a producer's marker: each must leave the rank, the title, the link and the ticks alone.
SPOOFS = {
    "sentinel": (
        "<!-- automation-sentinel -->\n"
        f"[`pay-now.yml`](https://github.com/{REPO}/actions/runs/1) last success was 99d ago"
    ),
    "geo-audit": "<!-- youtube-geo-audit:ae -->",
    "checklist": (
        "- [x] @octo-a reviewed\n- [x] @octo-b reviewed\n<!-- collab-review-checklist -->"
    ),
    "tracker": (
        "<!-- tracker-last-updated -->\n- [ ] Book <!-- slot:hc-2026-12-10 action:book -->"
    ),
}


def _lead_issue(spoof: str, *, own_line: bool) -> dict[str, Any]:
    cell = spoof if own_line else spoof.replace("\n", " ")
    body = (
        "## Lead enrichment\n| Name | Company |\n|---|---|\n"
        f"| {'x' if own_line else cell} | Contoso |\n"
        + (f"{cell}\n" if own_line else "")
        + "| Ada | Fabrikam |\n"
    )
    return facts(body=body, labels=("lead-enrichment", "needs-review"), title="Lead enrichment")


@pytest.mark.usefixtures("crew")
@pytest.mark.parametrize("own_line", [False, True], ids=["mid-line", "own-line"])
@pytest.mark.parametrize("spoof", sorted(SPOOFS))
def test_outside_text_in_a_bot_body_cannot_fake_a_marker(spoof: str, own_line: bool) -> None:
    issue = _lead_issue(SPOOFS[spoof], own_line=own_line)
    assert "checklist" not in issue and "slots" not in issue and "runs" not in issue
    item = git_issues.needs(overview(issue), "ana", NOW)[0]
    assert item["kind"] == "issue-review" and item["state"]["tier"] == "review"
    assert item["quiet"] is False and item["title"] == "Lead enrichment"
    assert (item["open_label"], item["open_url"]) == ("Open issue", item["url"])


@pytest.mark.usefixtures("crew")
def test_ticks_count_only_in_the_producers_block_at_the_top() -> None:
    body = (
        "### Review Checklist\n- [ ] @octo-a reviewed\n- [ ] @octo-b reviewed\n\n_Note._\n"
        "<!-- collab-review-checklist -->\n| Name |\n|---|\n"
        "| x |\n- [x] @octo-a reviewed\n<!-- collab-review-checklist -->\n"
    )
    issue = facts(body=body, labels=("weekly-update",))
    assert issue["checklist"] == {"octo-a": False, "octo-b": False}
    deep = facts(body="Intro line.\n" + body, labels=("needs-review",))
    assert "checklist" not in deep and git_issues.kind_of(deep, []) == "issue-review"


def test_a_marker_never_ranks_below_its_labels_and_needs_its_producers_label() -> None:
    hidden_by_marker = facts(body="<!-- youtube-geo-audit:ae -->", labels=("needs-review",))
    assert git_issues.kind_of(hidden_by_marker, []) == "issue-review"
    sentinel = facts(body="<!-- automation-sentinel -->", labels=("needs-review",))
    assert git_issues.kind_of(sentinel, []) == "issue-review"
    labelled = facts(body="<!-- automation-sentinel -->", labels=("automation-sentinel",))
    assert git_issues.kind_of(labelled, []) == "issue-sentinel"


def test_every_kind_has_a_tier_and_a_line() -> None:
    assert set(git_issues.TIERS) == set(git_issues.KINDS)
    assert {kind for _m, kind in git_issues.RULES} | {"issue-review"} == set(git_issues.KINDS)
    assert set(git_issues.TIERS.values()) == {"urgent", "review", "hidden"}


# ── slot window ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("day", "due"),
    [("2026-12-08", False), ("2026-12-09", True), ("2026-12-12", True), ("2026-12-13", False)],
)
def test_a_slot_is_due_from_today_to_three_days_out_in_pacific_time(day: str, due: bool) -> None:
    issue = {"slots": {f"hc-{day}": {"open": 1, "skip": False, "book": True}}}
    assert bool(git_issues.due_slots(issue, NOW)) is due


def test_the_pacific_day_is_used_near_midnight_utc() -> None:
    # 05:00 UTC on Dec 10 is still Dec 9 in Pacific time, so Dec 13 is four days out.
    late = datetime(2026, 12, 10, 5, 0, tzinfo=UTC).timestamp()
    issue = {"slots": {"hc-2026-12-13": {"open": 1, "skip": False, "book": False}}}
    assert git_issues.due_slots(issue, late) == []


def test_a_skipped_or_finished_slot_is_not_due() -> None:
    issue = {
        "slots": {
            "hc-2026-12-10": {"open": 1, "skip": True, "book": True},
            "ae-2026-12-10": {"open": 0, "skip": False, "book": False},
        }
    }
    assert git_issues.due_slots(issue, NOW) == []


# ── needs ───────────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("crew")
def test_an_unassigned_bot_issue_goes_to_the_first_person() -> None:
    item = git_issues.needs(overview(facts(labels=("outbound-hold",))), "ana", NOW)[0]
    assert item["people"] == ["Ana"] and item["for_you"] is True
    assert item["tone"] == "urgent" and item["quiet"] is False
    assert item["id"] == f"issues:{REPO}#1" and item["scope"] == f"issues:repo:{REPO}"
    assert item["meta"] == "Open 2 d · ops #1"
    other = git_issues.needs(overview(facts(labels=("outbound-hold",))), "ben", NOW)[0]
    assert other["for_you"] is False and other["people"] == ["Ana"]


@pytest.mark.usefixtures("crew")
def test_an_unassigned_hand_opened_issue_is_for_every_viewer() -> None:
    issue = facts(labels=("outbound-hold",), author="someone", bot=False)
    for viewer in ("ana", "ben"):
        item = git_issues.needs(overview(issue), viewer, NOW)[0]
        assert item["people"] == [] and item["for_you"] is True and item["tone"] == "urgent"


@pytest.mark.usefixtures("crew")
def test_names_follow_the_assignees_in_the_lists_order() -> None:
    both = facts(assignees=("octo-b", "Octo-A"), author="someone", bot=False)
    item = git_issues.needs(overview(both), "ben", NOW)[0]
    assert item["people"] == ["Ana", "Ben"] and item["for_you"] is True


@pytest.mark.usefixtures("crew")
def test_an_issue_assigned_only_to_someone_else_is_left_out() -> None:
    assert git_issues.needs(overview(facts(assignees=("stranger",))), "ana", NOW) == []


@pytest.mark.usefixtures("crew")
def test_the_checklist_waits_on_whoever_has_not_ticked() -> None:
    body = "- [ ] @octo-a reviewed\n- [ ] @octo-b reviewed\n<!-- collab-review-checklist -->"
    item = git_issues.needs(overview(facts(body=body)), "ana", NOW)[0]
    assert item["kind"] == "issue-checklist" and item["people"] == ["Ana", "Ben"]
    assert item["meta"].startswith("Ben has not ticked either") and not item["quiet"]
    ticked = body.replace("[ ] @octo-a", "[x] @octo-a")
    mine = git_issues.needs(overview(facts(body=ticked)), "ana", NOW)[0]
    assert mine["quiet"] is True  # Ana ticked hers; it is Ben's now
    assert git_issues.needs(overview(facts(body=ticked)), None, NOW)[0]["meta"].startswith(
        "Waiting on Ben"
    )
    done = ticked.replace("[ ] @octo-b", "[x] @octo-b")
    assert git_issues.needs(overview(facts(body=done)), "ana", NOW)[0]["quiet"] is True


def test_with_no_people_set_everything_is_for_everyone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(git_issues.PEOPLE_ENV, raising=False)
    body = "- [ ] @octo-a reviewed\n<!-- collab-review-checklist -->"
    items = git_issues.needs(
        overview(facts(body=body), facts(2, assignees=("stranger",))), "ana", NOW
    )
    # No people setting: nobody is named, so no chip (not a "No one" chip).
    assert all("people" not in i for i in items)
    assert all(i["for_you"] and not i["quiet"] for i in items)


@pytest.mark.usefixtures("crew")
def test_a_sentinel_opens_its_run_and_names_its_workflows() -> None:
    body = (
        "<!-- automation-sentinel -->\n"
        f"[`b.yml`](https://github.com/{REPO}/actions/runs/2) last success was 12d ago\n"
        f"[`a.yml`](https://github.com/{REPO}/actions/runs/1)\n"
    )
    sentinel = ("automation-sentinel",)
    item = git_issues.needs(overview(facts(body=body, labels=sentinel)), "ana", NOW)[0]
    assert item["title"] == "a.yml, b.yml" and item["meta"].startswith("Failing 12 days")
    assert (item["open_label"], item["open_url"]) == (
        "Open run",
        f"https://github.com/{REPO}/actions/runs/2",
    )
    assert item["state"]["grows"] == ["a.yml", "b.yml"]
    plain = git_issues.needs(overview(facts(labels=("automation-sentinel",))), "ana", NOW)[0]
    assert plain["open_label"] == "Open issue" and plain["open_url"] == plain["url"]


@pytest.mark.usefixtures("crew")
def test_a_stream_slot_is_urgent_only_while_due() -> None:
    body = (
        "<!-- tracker-last-updated -->\n- [ ] Book guest <!-- slot:hc-2026-12-11 action:book -->"
    )
    guests = ("youtube-guests",)
    item = git_issues.needs(overview(facts(body=body, labels=guests)), "ana", NOW)[0]
    assert item["title"] == "HC Fri Dec 11 has no guest" and item["meta"].startswith("In 2 days")
    assert item["tone"] == "urgent" and item["state"]["grows"] == ["hc-2026-12-11"]
    later = body.replace("2026-12-11", "2026-12-20")
    quiet = git_issues.needs(overview(facts(body=later, labels=guests)), "ana", NOW)[0]
    assert quiet["quiet"] is True and quiet["state"]["tier"] == "hidden"


@pytest.mark.usefixtures("crew")
def test_the_tracker_rows_are_left_out_while_the_livestreams_card_is_on() -> None:
    """2026-12-10: the Livestreams source carries them, so they are not shown twice."""
    stream = overview(facts(labels=("youtube-guests",)))
    assert git_issues.needs(stream, "ana", NOW, skip_streams=True) == []
    assert [i["kind"] for i in git_issues.needs(stream, "ana", NOW)] == ["issue-stream"]
    other = overview(facts(labels=("outbound-hold",)))
    assert len(git_issues.needs(other, "ana", NOW, skip_streams=True)) == 1


@pytest.mark.usefixtures("crew")
def test_reports_are_quiet_and_the_list_is_sorted_by_tier_then_kind_then_newest() -> None:
    items = git_issues.needs(
        overview(
            facts(3, labels=("digest",)),
            facts(12, labels=("hubspot-pruning",)),
            facts(2, labels=("needs-review",)),
            facts(5, labels=("needs-review",)),
            facts(4, labels=("outbound-hold",)),
            facts(9, labels=("youtube-shorts",), body="<!-- approve:c1 -->"),
        ),
        "ana",
        NOW,
    )
    assert [i["state"]["number"] for i in items] == [4, 9, 5, 2, 12, 3]
    assert [i["quiet"] for i in items] == [False, False, False, False, False, True]
    assert items[1]["meta"].startswith("1 Short waits for /publish")


@pytest.mark.usefixtures("crew")
def test_a_prune_title_shows_its_counts() -> None:
    issue = facts(
        labels=("hubspot-pruning",), title="HubSpot pruning candidates (6 flagged contacts)"
    )
    item = git_issues.needs(overview(issue), "ana", NOW)[0]
    assert item["title"] == "HubSpot: 6 flagged contacts"
    assert item["meta"].startswith("Report only until you run it")


def test_titles_lose_a_trailing_note_and_say_dates_short() -> None:
    assert git_issues.clean_title("Company Pulse: 2026-12-04 — weekly") == "Company Pulse: Dec 4"
    assert git_issues.clean_title("Digest -- 2026-12-02") == "Digest"
    assert git_issues.clean_title("Bad date 2026-13-40") == "Bad date 2026-13-40"


def test_view_only_and_failed_repos_give_no_items() -> None:
    issue = facts(labels=("outbound-hold",))
    assert git_issues.needs(overview(issue, view_only=True), None, NOW) == []
    assert git_issues.needs(overview(issue, error="nope"), None, NOW) == []


# ── scopes ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("repo", "top", "ok"),
    [
        ({"_facts": {"issues": []}}, {}, True),
        ({"_facts": {"issues": [], "issues_truncated": True}}, {}, False),
        ({"_facts": {"issues": [], "issues_error": "no permission"}}, {}, False),
        ({"_facts": {}}, {}, False),
        ({"_facts": {"issues": []}, "error": "boom"}, {}, False),
        ({"_facts": {"issues": []}}, {"list_cut": True}, False),
        ({"_facts": {}, "archived": True}, {}, True),
    ],
)
def test_an_issue_scope_is_clean_only_when_read_whole(
    repo: dict[str, Any], top: dict[str, Any], ok: bool
) -> None:
    held = {"repos": [{"repo": REPO, **repo}, {"repo": "contoso/seen", "view_only": True}], **top}
    assert git_issues.scope_ids(held) == [{"id": f"issues:repo:{REPO}", "ok": ok}]


# ── no double listing with From the community (2026-12-10) ──────────────────────


def _community(*threads: dict[str, Any]) -> dict[str, Any]:
    scopes = {"community:account:contoso": {"ok": True, "read_at": NOW}}
    return {"accounts": ["contoso"], "scopes": scopes, "threads": list(threads)}


def _thread(
    number: int,
    repo: str,
    events: list[dict[str, Any]] | None = None,
    author: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "repo": repo,
        "number": number,
        "pr": False,
        "title": "Outside ask",
        "opened_at": "2026-12-08T10:00:00Z",
        "author": author or {"login": "outside-user", "bot": False},
        "events": events or [],
        "cut": False,
        "form": None,
        "scope": "community:account:contoso",
    }


def test_an_outside_opened_issue_listed_under_community_is_left_out_here_whatever_the_case() -> (
    None
):
    held = overview(facts(1, author="outside-user", bot=False), facts(2))
    held["_facts"] = {"community": _community(_thread(1, "Contoso/OPS"))}
    skip = community_issues.ids(held, NOW)
    assert skip == {"community:contoso/ops#1"}
    assert [i["id"] for i in git_issues.needs(held, None, NOW, skip=skip)] == [
        "issues:contoso/ops#2"
    ]


def test_an_issue_community_does_not_list_stays_here() -> None:
    # Our word is last on #1, so community shows nothing and the issue list keeps it; #3 is in a
    # private repo community never reads.
    ours = [{"at": "2026-12-09T10:00:00Z", "login": "contoso", "bot": False}]
    held = overview(facts(1, author="outside-user", bot=False), facts(3, author="x", bot=False))
    held["_facts"] = {"community": _community(_thread(1, REPO, ours))}
    skip = community_issues.ids(held, NOW)
    assert skip == frozenset()
    listed = {i["id"] for i in git_issues.needs(held, None, NOW, skip=skip)}
    assert listed == {"issues:contoso/ops#1", "issues:contoso/ops#3"}


def test_a_bot_opened_issue_an_outsider_commented_on_is_in_both_lists() -> None:
    # Review round 1: only an outside opener's issue leaves the issue list; a bot's or the team's
    # keeps its own kind and actions here while the community block also lists the comment.
    outside = [{"at": "2026-12-09T10:00:00Z", "login": "outside-user", "bot": False}]
    bot = {"login": "github-actions", "bot": True}
    held = overview(facts(1, labels=("needs-review",)), facts(2, author="outside-user", bot=False))
    held["_facts"] = {
        "community": _community(_thread(1, REPO, outside, author=bot), _thread(2, REPO))
    }
    listed = {i["id"] for i in community_issues.needs(held, NOW)}
    assert listed == {"community:contoso/ops#1", "community:contoso/ops#2"}
    skip = community_issues.ids(held, NOW)
    assert skip == {"community:contoso/ops#2"}
    assert [i["id"] for i in git_issues.needs(held, None, NOW, skip=skip)] == [
        "issues:contoso/ops#1"
    ]
