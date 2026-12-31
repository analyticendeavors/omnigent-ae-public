"""In-place issue actions: Mark reviewed, Approve, Run prune (2026-12-09, phase 2).

GitHub is an ``httpx.MockTransport`` (``git_issue_actions.TRANSPORT``); nothing here writes to a
real GitHub. Names are made up (contoso/ops, octo-a, octo-b, owner@example.com).
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
from typing import Any

import httpx
import pytest
from starlette.requests import Request

from ae_omni_policies import auth, git_center, git_issue_actions, git_issues, github
from ae_omni_policies import router as router_module

REPO = "contoso/ops"
CREW = "octo-a=Ana=owner@example.com,octo-b=Ben=other@example.com"
NOW = 1_765_310_400.0  # 2026-12-09 20:00 UTC
OWNER = {"X-Forwarded-Email": "owner@example.com", "Sec-Fetch-Site": "same-origin"}
OTHER = {"X-Forwarded-Email": "other@example.com", "Sec-Fetch-Site": "same-origin"}
MEMBER = {"X-Forwarded-Email": "member@example.com", "Sec-Fetch-Site": "same-origin"}

CHECKLIST = (
    "### Review Checklist\n"
    "- [ ] @octo-a reviewed\n"
    "- [ ] @octo-b reviewed\n"
    "\n"
    "_Tick your box once you have looked._\n"
    "<!-- collab-review-checklist -->\n"
    "\n"
    "Weekly report text.\n"
)


def shorts_body(*, approve: bool = True, title: bool = True, speakers: bool = True) -> str:
    def box(on: bool) -> str:
        return "x" if on else " "

    return (
        "<!-- box-shorts video=abc123 channel=chan-b -->\n"
        "<!-- box-shorts-drawn-only -->\n"
        "## Clip c10\n"
        f"- [{box(title)}] First title <!-- title:c10:0 -->\n"
        "- [ ] Second title <!-- title:c10:1 -->\n"
        f"- [{box(speakers)}] Who speaks is right <!-- speakers:c10 -->\n"
        f"- [{box(approve)}] Approve <!-- approve:c10 -->\n"
        "## Host\n"
        "- [x] Host A <!-- host:host-a -->\n"
        "- [ ] Host B <!-- host:host-b -->\n"
    )


def prune_body(kind: str = "mailchimp", ids: int = 3, extra: str = "") -> str:
    data: dict[str, Any] = {"v": 1, "kind": kind, "ids": [f"id{n}" for n in range(ids)]}
    if kind == "mailchimp":
        data["segments"] = [11, 12]
    blob = base64.b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()
    return f"Candidates below.\n<!-- prune-list v1 {blob} -->\n{extra}"


def node(number: int, body: str, labels: tuple[str, ...], *, bot: bool = True) -> dict[str, Any]:
    return {
        "number": number,
        "title": f"Issue {number}",
        "url": f"https://github.com/{REPO}/issues/{number}",
        "createdAt": "2026-12-07T10:00:00Z",
        "updatedAt": "2026-12-07T10:00:00Z",
        "author": {"__typename": "Bot", "login": "github-actions"}
        if bot
        else {"__typename": "User", "login": "octo-a"},
        "assignees": {"nodes": []},
        "labels": {"nodes": [{"name": n} for n in labels]},
        "body": body,
    }


def overview(*nodes: dict[str, Any]) -> dict[str, Any]:
    issues = [git_issues.parse(n, REPO) for n in nodes]
    return {"repos": [{"repo": REPO, "_facts": {"issues": issues}}]}


class GitHub:
    """A tiny GitHub: one token's login, issues by number, comments, workflow runs."""

    def __init__(self) -> None:
        self.login = "octo-a"
        self.issues: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.runs: list[dict[str, Any]] = []
        self.dispatch_status = 204
        self.patch_takes = True
        self.lag = 0  # GETs after a PATCH that still answer the old body
        self.before: dict[int, str] = {}
        self.seen: list[tuple[str, str]] = []
        self.writes: list[tuple[str, str, Any]] = []

    def add(self, number: int, body: str, labels: tuple[str, ...], *, bot: bool = True) -> None:
        self.issues[number] = {
            "number": number,
            "state": "open",
            "body": body,
            "user": {
                "login": "github-actions[bot]" if bot else "octo-a",
                "type": "Bot" if bot else "User",
            },
            "labels": [{"name": n} for n in labels],
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.seen.append((request.method, path))
        if request.method != "GET":
            self.writes.append((request.method, path, json.loads(request.content or b"null")))
        if path == "/user":
            return httpx.Response(200, json={"login": self.login})
        prefix = f"/repos/{REPO}"
        if path == prefix:
            return httpx.Response(200, json={"default_branch": "main"})
        if path.startswith(f"{prefix}/actions/workflows/"):
            if path.endswith("/runs"):
                return httpx.Response(200, json={"workflow_runs": self.runs})
            return httpx.Response(self.dispatch_status, json={"message": "nope"})
        if path.startswith(f"{prefix}/issues/"):
            rest = path.removeprefix(f"{prefix}/issues/").split("/")
            number = int(rest[0])
            if number not in self.issues:
                return httpx.Response(404, json={"message": "Not Found"})
            if len(rest) == 2 and rest[1] == "comments":
                if request.method == "POST":
                    text = json.loads(request.content)["body"]
                    made = {"body": text, "user": {"login": self.login}}
                    self.comments.setdefault(number, []).append(made)
                    return httpx.Response(201, json=made)
                return httpx.Response(200, json=self.comments.get(number, []))
            if request.method == "PATCH":
                self.before[number] = self.issues[number]["body"]
                if self.patch_takes:
                    self.issues[number]["body"] = json.loads(request.content)["body"]
                return httpx.Response(200, json=self.issues[number])
            if self.lag and number in self.before:
                self.lag -= 1
                return httpx.Response(
                    200, json={**self.issues[number], "body": self.before[number]}
                )
            return httpx.Response(200, json=self.issues[number])
        return httpx.Response(404)


@pytest.fixture()
def gh(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> GitHub:
    fake = GitHub()
    monkeypatch.setenv(git_issues.OWNER_ENV, "owner@example.com")
    monkeypatch.setenv(git_issue_actions.FILE_ENV, str(tmp_path / "ae-issue-actions.json"))
    monkeypatch.setattr(git_issue_actions, "TRANSPORT", httpx.MockTransport(fake))
    monkeypatch.setattr(github, "_logins", {})  # who the token is, asked afresh per test
    monkeypatch.setenv("AE_GITHUB_TOKEN", "t")
    monkeypatch.setenv("AE_GITHUB_LOGIN", "someone-else")  # ignored: the token's /user counts
    monkeypatch.setenv(git_issues.PEOPLE_ENV, CREW)
    return fake


def items(held: dict[str, Any], viewer: str, actor: str | None) -> dict[int, dict[str, Any]]:
    """The viewer's issue items with their state, as ``attention.find`` hands them over."""
    return {int(i["state"]["number"]): i for i in git_issues.needs(held, viewer, NOW, actor)}


# ── what a row offers ─────────────────────────────────────────────────────────────────────────


def test_prune_list_needs_one_valid_block_of_the_labels_kind() -> None:
    assert git_issues.prune_list(prune_body(), "mailchimp-pruning") == {"ids": 3, "segments": 2}
    assert git_issues.prune_list(prune_body("hubspot", 5), "hubspot-pruning") == {
        "ids": 5,
        "segments": 0,
    }
    assert git_issues.prune_list(prune_body(), "hubspot-pruning") is None  # wrong kind
    two = prune_body() + prune_body().split("\n")[1] + "\n"
    assert git_issues.prune_list(two, "mailchimp-pruning") is None
    assert git_issues.prune_list("<!-- prune-list v1 !!! -->", "mailchimp-pruning") is None
    inline = "text <!-- prune-list v1 " + prune_body().split(" v1 ")[1]
    assert git_issues.prune_list(inline, "mailchimp-pruning") is None  # not a whole line


def _blob(data: dict[str, Any]) -> str:
    raw = base64.b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()
    return f"Big list.\n<!-- prune-list v1 {raw} -->\n"


def test_a_reference_prune_list_counts_from_its_count_and_says_segments_in_words() -> None:
    ref = {"v": 1, "kind": "mailchimp", "run": 42, "count": 1800, "sha256": "a" * 64}
    held = git_issues.prune_list(_blob(ref), "mailchimp-pruning")
    assert held == {"ids": 1800, "segments": None}
    text = git_issues.prune_confirm({"label": "mailchimp-pruning", **held})
    assert "1800 reviewed contacts" in text and "the dead segments it lists" in text
    for bad in (
        {**ref, "ids": ["x"]},  # both forms
        {**ref, "sha256": "A" * 64},
        {**ref, "count": -1},
        {**ref, "run": "42"},
        {k: v for k, v in ref.items() if k != "sha256"},
        {**ref, "v": True},
    ):
        assert git_issues.prune_list(_blob(bad), "mailchimp-pruning") is None, bad
    # Another mention of the marker anywhere fails the workflow, so it hides the button too.
    assert git_issues.prune_list(_blob(ref) + "see <!-- prune-list", "mailchimp-pruning") is None
    hub = {"v": 1, "kind": "hubspot", "ids": ["a"], "segments": [1]}
    assert git_issues.prune_list(_blob(hub), "hubspot-pruning") is None  # no segments for HubSpot


def test_shorts_ready_needs_an_approved_clip_with_every_other_tick() -> None:
    assert git_issues.shorts_ready(shorts_body()) == 1
    assert git_issues.shorts_ready(shorts_body(approve=False)) == 0
    assert git_issues.shorts_ready(shorts_body(title=False)) == 0
    assert git_issues.shorts_ready(shorts_body(speakers=False)) == 0
    no_host = shorts_body().replace("- [x] Host A", "- [ ] Host A")
    assert git_issues.shorts_ready(no_host) == 0
    two_hosts = shorts_body().replace("- [ ] Host B", "- [x] Host B")
    assert git_issues.shorts_ready(two_hosts) == 0
    two_titles = shorts_body().replace("- [ ] Second", "- [x] Second")
    assert git_issues.shorts_ready(two_titles) == 0
    assert git_issues.shorts_ready(shorts_body().split("\n", 1)[1]) == 0  # no marker


def _versions(drawn: str, plain: str | None) -> str:
    """The clip with version boxes, as an older drawn-only (or a two-version) issue has them."""
    lines = [f"- [{drawn}] Drawn comic version <!-- treatment:c10:drawn -->"]
    if plain is not None:
        lines.append(f"- [{plain}] Plain cut <!-- treatment:c10:plain -->")
    return shorts_body().replace("## Clip c10\n", "## Clip c10\n" + "\n".join(lines) + "\n")


def test_shorts_ready_follows_the_watchers_version_rules() -> None:
    # Drawn-only, one version and no box: the drawn section (its Who speaks line) is the version.
    assert git_issues.shorts_ready(shorts_body()) == 1
    # Drawn-only with the older Drawn box: only Drawn ticked passes.
    assert git_issues.shorts_ready(_versions("x", None)) == 1
    assert git_issues.shorts_ready(_versions(" ", None)) == 0
    # Two versions: exactly one ticked, and on a drawn-only issue that one must be Drawn.
    assert git_issues.shorts_ready(_versions("x", " ")) == 1
    assert git_issues.shorts_ready(_versions(" ", "x")) == 0
    assert git_issues.shorts_ready(_versions("x", "x")) == 0
    assert git_issues.shorts_ready(_versions(" ", " ")) == 0
    # Not drawn-only: a Plain cut to choose is left to GitHub (Open issue).
    mixed = _versions("x", " ").replace("<!-- box-shorts-drawn-only -->\n", "")
    assert git_issues.shorts_ready(mixed) == 0
    # No drawn section (a failed /fix rewrote it): refused as the watcher refuses it.
    gone = shorts_body().replace("- [x] Who speaks is right <!-- speakers:c10 -->\n", "")
    assert git_issues.shorts_ready(gone) == 0
    # Any host and channel token of the producer's shape.
    other = shorts_body().replace("channel=chan-b", "channel=x9").replace("host-a", "h-2")
    assert git_issues.shorts_ready(other) == 1


def _clips(n: int) -> str:
    """A ready drawn-only body with ``n`` approved clips."""
    head, _, rest = shorts_body().partition("## Clip c10\n")
    clip, _, host = rest.partition("## Host\n")
    clips = "".join(f"## Clip k{i}\n" + clip.replace("c10", f"k{i}") for i in range(n))
    return head + clips + "## Host\n" + host


def test_shorts_ready_refuses_more_approved_clips_than_the_watcher_takes(
    gh: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The publish watcher's MAX_APPROVED (its daily upload cap, 6 today) is the default.
    assert git_issues.shorts_ready(_clips(6)) == 6
    assert git_issues.shorts_ready(_clips(7)) == 0
    held = overview(
        node(1, _clips(6), ("youtube-shorts",)), node(2, _clips(7), ("youtube-shorts",))
    )
    rows = items(held, "owner@example.com", "octo-a")
    assert rows[1]["act"]["do"] == "approve"
    assert "act" not in rows[2]  # seven approved: the row keeps Open issue
    monkeypatch.setenv("AE_SHORTS_MAX_APPROVED", "7")
    assert git_issues.shorts_ready(_clips(7)) == 7
    monkeypatch.setenv("AE_SHORTS_MAX_APPROVED", "0")  # out of range: the default stands
    assert git_issues.shorts_ready(_clips(7)) == 0


def test_shorts_ready_holds_hosts_and_channels_to_the_lists_when_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = shorts_body()
    # Unset: any host key and channel code of the producer's shape (the test above).
    monkeypatch.setenv("AE_SHORTS_CHANNELS", "chan-a, Chan-B")
    monkeypatch.setenv("AE_SHORTS_HOSTS", "host-a,host-b")
    assert git_issues.shorts_ready(body) == 1
    assert git_issues.shorts_ready(body.replace("channel=chan-b", "channel=chan-z")) == 0
    # The ticked host must be listed; an unticked box outside the list does not matter.
    assert git_issues.shorts_ready(body.replace("host:host-a", "host:host-z")) == 0
    assert git_issues.shorts_ready(body.replace("host:host-b", "host:host-z")) == 1
    monkeypatch.setenv("AE_SHORTS_HOSTS", "host-b")  # Host A is ticked but no longer listed
    assert git_issues.shorts_ready(body) == 0
    monkeypatch.delenv("AE_SHORTS_CHANNELS")
    monkeypatch.delenv("AE_SHORTS_HOSTS")
    assert git_issues.shorts_ready(body.replace("channel=chan-b", "channel=chan-z")) == 1


def test_architecture_and_home_audit_reports_wait_under_the_hidden_link(gh: GitHub) -> None:
    held = overview(node(1, "", ("architecture",)), node(2, "", ("home-audit",)))
    rows = items(held, "owner@example.com", None)
    assert {r["kind"] for r in rows.values()} == {"issue-report"}
    assert all(r["quiet"] for r in rows.values())


def test_mark_reviewed_and_approve_only_for_the_viewer_the_token_is(gh: GitHub) -> None:
    held = overview(
        node(1, CHECKLIST, ()),
        node(2, shorts_body(), ("youtube-shorts",)),
        node(3, shorts_body(approve=False), ("youtube-shorts",)),
    )
    mine = items(held, "owner@example.com", "octo-a")
    assert mine[1]["act"]["do"] == "reviewed" and mine[1]["act"]["label"] == "Mark reviewed"
    assert mine[2]["act"]["do"] == "approve"
    assert "act" not in mine[3]  # nothing approved yet: the row keeps Open issue
    assert all(len(r["act"]["fp"]) == 16 for r in (mine[1], mine[2]))
    # Ben (another person) and an unmapped admin: never in the token's name.
    assert all("act" not in r for r in items(held, "other@example.com", "octo-a").values())
    assert all("act" not in r for r in items(held, "nobody@example.com", "octo-a").values())
    # The token is someone else, or GitHub did not say: no button for anyone.
    assert all("act" not in r for r in items(held, "owner@example.com", "octo-b").values())
    assert all("act" not in r for r in items(held, "owner@example.com", None).values())
    ticked = overview(node(1, CHECKLIST.replace("[ ] @octo-a", "[x] @octo-a"), ()))
    assert "act" not in items(ticked, "owner@example.com", "octo-a")[1]


def test_only_the_token_owner_from_the_environment_gets_the_tokens_buttons(
    gh: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = overview(node(1, CHECKLIST, ()), node(2, shorts_body(), ("youtube-shorts",)))
    # A second entry mapping the token's GitHub login to another admin gives them nothing.
    monkeypatch.setenv(git_issues.PEOPLE_ENV, CREW + ",octo-a=Mal=other@example.com")
    assert all("act" not in r for r in items(held, "other@example.com", "octo-a").values())
    assert git_issues.owner_person("other@example.com") is None
    assert {r["act"]["do"] for r in items(held, "owner@example.com", "octo-a").values()} == {
        "reviewed",
        "approve",
    }
    # Without AE_GITHUB_TOKEN_OWNER nobody gets them, the mapped owner included.
    monkeypatch.delenv(git_issues.OWNER_ENV)
    assert all("act" not in r for r in items(held, "owner@example.com", "octo-a").values())
    assert not git_issues.wants_actor(held, "owner@example.com")


async def test_a_second_mapping_of_the_tokens_login_cannot_act(
    gh: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh.add(1, CHECKLIST, ())
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    monkeypatch.setenv(git_issues.PEOPLE_ENV, CREW + ",octo-a=Mal=other@example.com")
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "reviewed", item["act"]["fp"], "other@example.com")
    assert caught.value.status == 403 and not caught.value.unsure and gh.writes == []


def test_the_people_field_refuses_a_github_login_twice() -> None:
    from ae_omni_policies import card_config

    with pytest.raises(card_config.InvalidValue, match="listed twice"):
        card_config._issue_people("octo-a=Ana=a@example.com,OCTO-A=Mal=m@example.com")
    assert card_config._issue_people("octo-a=Ana=a@example.com,octo-b=Ben=b@example.com")


def test_run_prune_is_offered_only_on_a_report_a_github_app_opened(gh: GitHub) -> None:
    for login in git_issues.BOT_LOGINS:  # a bot login on a user token: _prune would refuse it
        pat_user = node(4, prune_body(), ("mailchimp-pruning",))
        pat_user["author"] = {"__typename": "User", "login": login}
        assert "act" not in items(overview(pat_user), "nobody@example.com", None)[4]


def test_run_prune_needs_a_bots_report_with_a_list_and_says_what_it_does(gh: GitHub) -> None:
    held = overview(
        node(1, prune_body(), ("mailchimp-pruning",)),
        node(2, "no list", ("mailchimp-pruning",)),
        node(3, prune_body("hubspot"), ("hubspot-pruning",), bot=False),
    )
    rows = items(held, "nobody@example.com", None)
    act = rows[1]["act"]
    assert act["do"] == "prune" and act["label"] == "Run prune"
    assert "3 reviewed contacts" in act["confirm"] and "2 dead segments" in act["confirm"]
    assert "permanently" in act["confirm"] and "cannot be undone" in act["confirm"]
    assert "act" not in rows[2] and "act" not in rows[3]


def test_the_fingerprint_moves_with_the_body() -> None:
    a = git_issues.parse(node(1, CHECKLIST, ()), REPO)
    b = git_issues.parse(node(1, CHECKLIST + "more\n", ()), REPO)
    assert a is not None and b is not None and a["body_fp"] != b["body_fp"]


# ── Mark reviewed ─────────────────────────────────────────────────────────────────────────────


def test_tick_changes_only_the_own_line() -> None:
    new, already = git_issue_actions.tick_own_line(CHECKLIST, "octo-a")
    assert not already
    diff = [(a, b) for a, b in zip(CHECKLIST.split("\n"), new.split("\n"), strict=True) if a != b]
    assert diff == [("- [ ] @octo-a reviewed", "- [x] @octo-a reviewed")]
    crlf = CHECKLIST.replace("\n", "\r\n")
    new, _ = git_issue_actions.tick_own_line(crlf, "octo-b")
    assert new == crlf.replace("- [ ] @octo-b", "- [x] @octo-b")
    assert git_issue_actions.tick_own_line(new, "octo-b") == (new, True)


@pytest.mark.parametrize(
    "body",
    [
        CHECKLIST.replace("- [ ] @octo-a reviewed\n", ""),
        CHECKLIST.replace("- [ ] @octo-a reviewed\n", "- [ ] @octo-a reviewed\n" * 2),
        CHECKLIST.replace("<!-- collab-review-checklist -->", ""),
        "Outside text\n" + CHECKLIST,
    ],
    ids=["missing", "duplicate", "no-marker", "outside-text"],
)
def test_tick_refuses_unless_there_is_exactly_one_own_line(body: str) -> None:
    with pytest.raises(git_issue_actions.ActError) as caught:
        git_issue_actions.tick_own_line(body, "octo-a")
    assert caught.value.status == 409


async def test_mark_reviewed_edits_one_line_and_reads_after(gh: GitHub) -> None:
    gh.add(1, CHECKLIST, ())
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    done = await git_issue_actions.act(item, "reviewed", item["act"]["fp"], "owner@example.com")
    assert done["already"] is False
    assert [w[:2] for w in gh.writes] == [("PATCH", f"/repos/{REPO}/issues/1")]
    assert gh.writes[0][2] == {"body": CHECKLIST.replace("[ ] @octo-a", "[x] @octo-a")}
    assert gh.seen[-1] == ("GET", f"/repos/{REPO}/issues/1")  # the read after


async def test_an_already_ticked_box_answers_already_and_writes_nothing(gh: GitHub) -> None:
    gh.add(1, CHECKLIST.replace("[ ] @octo-a", "[x] @octo-a"), ())
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    done = await git_issue_actions.act(item, "reviewed", item["act"]["fp"], "owner@example.com")
    assert done["already"] is True and gh.writes == []


async def test_a_tick_github_did_not_keep_is_an_error(gh: GitHub) -> None:
    gh.add(1, CHECKLIST, ())
    gh.patch_takes = False
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "reviewed", item["act"]["fp"], "owner@example.com")
    assert caught.value.status == 502 and caught.value.unsure  # sent: the page says to check


async def test_mark_reviewed_refuses_a_report_changed_since_the_list_was_read(
    gh: GitHub,
) -> None:
    gh.add(1, CHECKLIST.replace("Weekly report text.", "Rewritten report text."), ())
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "reviewed", item["act"]["fp"], "owner@example.com")
    assert caught.value.status == 409 and not caught.value.unsure and gh.writes == []


async def test_the_read_back_is_tried_once_more_before_it_fails(gh: GitHub) -> None:
    gh.add(1, CHECKLIST, ())
    gh.lag = 1  # the first read after the PATCH still shows the old body
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    done = await git_issue_actions.act(item, "reviewed", item["act"]["fp"], "owner@example.com")
    assert done["already"] is False
    gets = [p for m, p in gh.seen if m == "GET" and p == f"/repos/{REPO}/issues/1"]
    assert len(gets) == 3  # the read before, the stale read after, the second read after


async def test_a_token_that_is_someone_else_ticks_nothing(gh: GitHub) -> None:
    gh.add(1, CHECKLIST, ())
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    gh.login = "octo-b"  # the token now answers as Ben
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "reviewed", item["act"]["fp"], "owner@example.com")
    assert caught.value.status == 403 and gh.writes == []


async def test_a_changed_fingerprint_or_action_answers_409_without_asking_github(
    gh: GitHub,
) -> None:
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    for action, fp in (("reviewed", "0" * 16), ("prune", item["act"]["fp"])):
        with pytest.raises(git_issue_actions.ActError) as caught:
            await git_issue_actions.act(item, action, fp, "owner@example.com")
        assert caught.value.status == 409
    assert gh.seen == []


async def test_one_action_at_a_time_per_issue(gh: GitHub) -> None:
    gh.add(1, CHECKLIST, ())
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    git_issue_actions._busy.add(f"{REPO}#1")
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "reviewed", item["act"]["fp"], "owner@example.com")
    assert caught.value.code == git_issue_actions.CODE_BUSY and gh.seen == []


async def test_an_outsiders_issue_is_not_acted_on(gh: GitHub) -> None:
    gh.add(1, CHECKLIST, ())
    gh.issues[1]["user"] = {"login": "stranger", "type": "User"}
    item = items(overview(node(1, CHECKLIST, ())), "owner@example.com", "octo-a")[1]
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "reviewed", item["act"]["fp"], "owner@example.com")
    assert caught.value.status == 403 and gh.writes == []


# ── Approve ───────────────────────────────────────────────────────────────────────────────────


async def test_approve_posts_publish_once(gh: GitHub) -> None:
    gh.add(2, shorts_body(), ("youtube-shorts",))
    item = items(
        overview(node(2, shorts_body(), ("youtube-shorts",))), "owner@example.com", "octo-a"
    )[2]
    done = await git_issue_actions.act(item, "approve", item["act"]["fp"], "owner@example.com")
    assert done["already"] is False
    assert gh.writes == [("POST", f"/repos/{REPO}/issues/2/comments", {"body": "/publish"})]
    again = await git_issue_actions.act(item, "approve", item["act"]["fp"], "owner@example.com")
    assert again["already"] is True and len(gh.writes) == 1
    # Once the watcher answered, a new Approve posts again.
    gh.comments[2].append({"body": git_issue_actions.SHORTS_BOT_MARK + "\nPublished."})
    await git_issue_actions.act(item, "approve", item["act"]["fp"], "owner@example.com")
    assert len(gh.writes) == 2


async def test_approve_refuses_a_body_edited_since_the_list_was_read(gh: GitHub) -> None:
    gh.add(2, shorts_body(approve=False), ("youtube-shorts",))
    item = items(
        overview(node(2, shorts_body(), ("youtube-shorts",))), "owner@example.com", "octo-a"
    )[2]
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "approve", item["act"]["fp"], "owner@example.com")
    assert caught.value.status == 409 and gh.writes == []


# ── Run prune ─────────────────────────────────────────────────────────────────────────────────


def _prune_item(gh: GitHub) -> dict[str, Any]:
    gh.add(3, prune_body(), ("mailchimp-pruning",))
    return items(
        overview(node(3, prune_body(), ("mailchimp-pruning",))), "owner@example.com", None
    )[3]


async def test_run_prune_dispatches_the_constant_workflow_on_the_default_branch(
    gh: GitHub,
) -> None:
    item = _prune_item(gh)
    await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert gh.writes == [
        (
            "POST",
            f"/repos/{REPO}/actions/workflows/mailchimp-monthly-pruning.yml/dispatches",
            {"ref": "main", "inputs": {"execute": "true", "from_issue": "3"}},
        )
    ]


async def test_run_prune_waits_for_a_run_in_flight(gh: GitHub) -> None:
    item = _prune_item(gh)
    gh.runs = [{"status": "completed"}, {"status": "in_progress"}]
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert caught.value.code == git_issue_actions.CODE_BLOCKED and gh.writes == []


async def test_run_prune_is_blocked_six_hours_after_a_dispatch(
    gh: GitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    log = tmp_path / "actions.json"
    monkeypatch.setenv(git_issue_actions.FILE_ENV, str(log))
    item = _prune_item(gh)
    await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert f"{REPO}#3" in json.loads(log.read_text())["dispatches"]
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert caught.value.code == git_issue_actions.CODE_BLOCKED and len(gh.writes) == 1
    real = git_issue_actions.time.time
    monkeypatch.setattr(git_issue_actions.time, "time", lambda: real() + 6 * 3600 + 1)
    await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert len(gh.writes) == 2


async def test_a_refused_dispatch_lifts_the_block(gh: GitHub) -> None:
    item = _prune_item(gh)
    gh.dispatch_status = 422
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert caught.value.status == 502
    gh.dispatch_status = 204
    await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert len(gh.writes) == 2


async def test_a_5xx_dispatch_keeps_the_block(gh: GitHub) -> None:
    item = _prune_item(gh)
    gh.dispatch_status = 500
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert caught.value.status == 502 and caught.value.unsure
    gh.dispatch_status = 204
    with pytest.raises(git_issue_actions.ActError) as again:
        await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert again.value.code == git_issue_actions.CODE_BLOCKED and len(gh.writes) == 1


async def test_without_a_log_on_disk_run_prune_is_refused(
    gh: GitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(git_issue_actions.FILE_ENV, "")
    item = _prune_item(gh)
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert caught.value.status == 503 and "dispatch log" in caught.value.message
    assert gh.writes == []


async def test_a_damaged_log_entry_counts_as_none_and_a_future_one_as_now(
    gh: GitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    log = tmp_path / "actions.json"
    monkeypatch.setenv(git_issue_actions.FILE_ENV, str(log))
    item = _prune_item(gh)
    log.write_text(json.dumps({"dispatches": {f"{REPO}#3": {"at": "soon"}}}))
    await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert len(gh.writes) == 1
    assert git_issue_actions._logged_at({"at": 10**12}, 5.0) == 5.0
    assert git_issue_actions._logged_at({"at": "nan"}, 5.0) == 0.0
    assert git_issue_actions._logged_at("junk", 5.0) == 0.0


async def test_an_unreadable_log_starts_nothing(
    gh: GitHub, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    log = tmp_path / "actions.json"
    log.write_text("{not json")
    monkeypatch.setenv(git_issue_actions.FILE_ENV, str(log))
    item = _prune_item(gh)
    with pytest.raises(git_issue_actions.ActError) as caught:
        await git_issue_actions.act(item, "prune", item["act"]["fp"], "owner@example.com")
    assert caught.value.status == 503 and gh.writes == []


# ── the route ─────────────────────────────────────────────────────────────────────────────────


@pytest.fixture()
def listed(monkeypatch: pytest.MonkeyPatch, gh: GitHub) -> dict[str, Any]:
    """The Git card's held read holds a checklist issue; a refresh is recorded, never run."""
    monkeypatch.setenv("AE_GIT_REPOS", REPO)
    gh.add(1, CHECKLIST, ())
    held: dict[str, Any] = {"data": overview(node(1, CHECKLIST, ())), "refreshed": []}

    async def cached(*, kick: bool = True) -> tuple[Any, Any, Any]:
        return held["data"], 30.0, None

    async def due() -> bool:
        return False

    async def refresh_now(login: str | None, **kw: Any) -> None:
        held["refreshed"].append(login)

    monkeypatch.setattr(git_center, "cached", cached)
    monkeypatch.setattr(git_center, "refresh_due", due)
    monkeypatch.setattr(git_center, "refresh_now", refresh_now)
    return held


async def _row(client: httpx.AsyncClient, headers: dict[str, str] = OWNER) -> dict[str, Any]:
    seen = (await client.get("/v1/ae/attention", headers=headers)).json()
    rows = [*seen["items"], *seen.get("quiet", [])]
    return next(i for i in rows if i["id"] == f"issues:{REPO}#1")


def _act(row: dict[str, Any], action: str | None = None) -> dict[str, Any]:
    return {"id": row["id"], "action": action or row["act"]["do"], "fingerprint": row["act"]["fp"]}


def test_the_route_has_the_browser_gate_and_the_json_and_origin_checks() -> None:
    from omnigent.server.routes._content_type import require_json_content_type
    from omnigent.server.routes._origin import require_trusted_origin

    route = next(
        r
        for r in router_module.router.routes
        if getattr(r, "path", "").endswith("/attention/issue-act")
    )
    calls = {dep.call for dep in route.dependant.dependencies}  # type: ignore[attr-defined]
    assert {
        auth.require_browser_caller,
        require_json_content_type,
        require_trusted_origin,
    } <= calls


async def test_the_route_ticks_the_box_and_reads_the_list_again(
    client: httpx.AsyncClient, ae_admins: set[str], listed: dict[str, Any], gh: GitHub
) -> None:
    row = await _row(client)
    assert row["act"]["do"] == "reviewed" and "state" not in row
    answer = await client.post("/v1/ae/attention/issue-act", json=_act(row), headers=OWNER)
    assert answer.status_code == 200, answer.text
    assert answer.json()["already"] is False
    assert [w[0] for w in gh.writes] == ["PATCH"]
    assert listed["refreshed"] == ["owner@example.com"]  # awaited before the answer


async def test_the_route_waits_for_the_reread_so_the_next_list_shows_it_done(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    listed: dict[str, Any],
    gh: GitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def reread(login: str | None, **kw: Any) -> None:
        await asyncio.sleep(0.01)
        ticked = CHECKLIST.replace("[ ] @octo-a", "[x] @octo-a")
        listed["data"] = overview(node(1, ticked, ()))

    monkeypatch.setattr(git_center, "refresh_now", reread)
    row = await _row(client)
    answer = await client.post("/v1/ae/attention/issue-act", json=_act(row), headers=OWNER)
    assert answer.status_code == 200
    assert "act" not in await _row(client)


async def test_a_slow_reread_still_hides_the_done_action(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    listed: dict[str, Any],
    gh: GitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = asyncio.Event()

    async def stuck(login: str | None, **kw: Any) -> None:
        await gate.wait()

    monkeypatch.setattr(git_center, "refresh_now", stuck)
    monkeypatch.setattr(router_module, "ISSUE_ACT_REFRESH_S", 0.05)
    row = await _row(client)
    answer = await client.post("/v1/ae/attention/issue-act", json=_act(row), headers=OWNER)
    assert answer.status_code == 200
    done = await _row(client)
    assert "act" not in done  # the held read is old, the done mark hides it
    assert done["done_fp"] == row["act"]["fp"]  # the page's proof of a run it got no answer for
    gate.set()
    await asyncio.sleep(0)


async def test_a_refusal_says_nothing_was_written_and_an_unsure_failure_does_not(
    client: httpx.AsyncClient, ae_admins: set[str], listed: dict[str, Any], gh: GitHub
) -> None:
    row = await _row(client)
    stale = await client.post(
        "/v1/ae/attention/issue-act", json={**_act(row), "fingerprint": "0" * 16}, headers=OWNER
    )
    assert stale.json()["error"]["nothing_written"] is True
    gh.patch_takes = False
    unsure = await client.post("/v1/ae/attention/issue-act", json=_act(row), headers=OWNER)
    assert unsure.status_code == 502 and unsure.json()["error"]["nothing_written"] is False


async def test_the_route_writes_a_press_log_line_for_each_press(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    listed: dict[str, Any],
    gh: GitHub,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    # 2026-12-18: these GitHub writes had no press-log line.
    from ae_omni_policies import press_log

    monkeypatch.setenv(press_log.FILE_ENV, str(tmp_path / "press.jsonl"))
    row = await _row(client)
    stale = {**_act(row), "fingerprint": "0" * 16}
    assert (
        await client.post("/v1/ae/attention/issue-act", json=stale, headers=OWNER)
    ).status_code == 409
    ok = await client.post("/v1/ae/attention/issue-act", json=_act(row), headers=OWNER)
    assert ok.status_code == 200, ok.text
    while router_module._PRESS_TASKS:
        await asyncio.gather(*list(router_module._PRESS_TASKS))
        await asyncio.sleep(0)  # see _drained in test_press_log.py
    lines = [r for r in press_log.read() if r["route"] == "issue_act"]
    assert sorted((r["outcome"], r["issue"], r["action"]) for r in lines) == [
        ("done", f"{REPO}#1", "reviewed"),
        ("refused", f"{REPO}#1", "reviewed"),
    ]
    assert {r["user"] for r in lines} == {"owner@example.com"}


async def test_the_route_refuses_a_member_a_bearer_a_cross_site_page_and_a_stale_row(
    client: httpx.AsyncClient, ae_admins: set[str], listed: dict[str, Any], gh: GitHub
) -> None:
    row = await _row(client)
    body = _act(row)
    refused = [
        await client.post("/v1/ae/attention/issue-act", json=body, headers=MEMBER),
        await client.post(
            "/v1/ae/attention/issue-act", json=body, headers={**OWNER, "Authorization": "Bearer x"}
        ),
        await client.post(
            "/v1/ae/attention/issue-act",
            json=body,
            headers={"X-Forwarded-Email": "owner@example.com"},
        ),
        await client.post(
            "/v1/ae/attention/issue-act",
            json=body,
            headers={**OWNER, "Sec-Fetch-Site": "cross-site"},
        ),
    ]
    assert [r.status_code for r in refused] == [403] * 4, [r.text for r in refused]
    stale = await client.post(
        "/v1/ae/attention/issue-act", json={**body, "fingerprint": "0" * 16}, headers=OWNER
    )
    assert stale.status_code == 409
    extra = await client.post(
        "/v1/ae/attention/issue-act", json={**body, "repo": "evil/repo"}, headers=OWNER
    )
    assert extra.status_code == 422
    elsewhere = await client.post(
        "/v1/ae/attention/issue-act", json={**body, "id": "prs:contoso/ops#1"}, headers=OWNER
    )
    assert elsewhere.status_code == 404
    plain = await client.post(
        "/v1/ae/attention/issue-act",
        content=json.dumps(body),
        headers={**OWNER, "Content-Type": "text/plain"},
    )
    assert plain.status_code == 415
    assert gh.writes == []


async def test_another_admin_cannot_tick_in_the_tokens_name(
    client: httpx.AsyncClient, ae_admins: set[str], listed: dict[str, Any], gh: GitHub
) -> None:
    ae_admins.add("other@example.com")
    owners = await _row(client)
    theirs = await _row(client, OTHER)
    assert "act" not in theirs
    answer = await client.post("/v1/ae/attention/issue-act", json=_act(owners), headers=OTHER)
    assert answer.status_code == 409 and gh.writes == []


async def test_a_real_oidc_cookie_reaches_the_action_and_a_bearer_does_not(
    client: httpx.AsyncClient,
    ae_admins: set[str],
    listed: dict[str, Any],
    gh: GitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The route's gate with upstream's own OIDC objects, as the Git card's route tests do."""
    from omnigent.server.auth import UnifiedAuthProvider
    from omnigent.server.oidc import OIDCConfig, mint_session_cookie

    from ae_omni_policies import browser_proof

    row = await _row(client)
    secret = bytes(range(32))
    values: dict[str, Any] = {
        "issuer": "https://idp.example.com",
        "client_id": "client",
        "client_secret": "",
        "redirect_uri": "https://omni.example.com/auth/callback",
        "cookie_secret": secret,
        "scopes": "openid email",
        "session_ttl_hours": 12,
        "provider_type": "oidc",
        "authorization_endpoint": "https://idp.example.com/authorize",
        "token_endpoint": "https://idp.example.com/token",
    }
    for field in dataclasses.fields(OIDCConfig):
        if field.name in values or field.default is not dataclasses.MISSING:
            continue
        if field.default_factory is dataclasses.MISSING:
            values[field.name] = False if field.type in (bool, "bool") else None
    prov = UnifiedAuthProvider("oidc", oidc_config=OIDCConfig(**values), local_single_user=False)
    auth.reset_provider_cache(prov)
    session = mint_session_cookie(
        user_id="owner@example.com", cookie_secret=secret, ttl_hours=1, provider="oidc"
    )
    proof = browser_proof.expected_proof(browser_proof.derive_key(secret), session)
    name = prov.session_cookie_name
    proof_name = browser_proof.proof_cookie_name(name.startswith("__Host-"))
    page = {**OWNER, "Cookie": f"{name}={session}; {proof_name}={proof}"}

    async def who(_request: Request) -> str:
        return "owner@example.com"

    monkeypatch.setattr(auth, "require_ae_user", who)
    bearer = await client.post(
        "/v1/ae/attention/issue-act",
        json=_act(row),
        headers={**OWNER, "Authorization": f"Bearer {session}"},
    )
    assert bearer.status_code == 403 and gh.writes == []
    ok = await client.post("/v1/ae/attention/issue-act", json=_act(row), headers=page)
    assert ok.status_code == 200, ok.text
    assert [w[0] for w in gh.writes] == ["PATCH"]
