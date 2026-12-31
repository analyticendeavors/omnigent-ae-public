"""Draft reply (2026-12-11): label, thread read, text checks, the pop-up frame, prepare and post.

GitHub is a fake behind ``git_issue_actions.TRANSPORT``; no network call is made.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from ae_omni_policies import (
    browser_click,
    community_draft,
    deploy_state,
    git_issue_actions,
    git_issues,
    github,
    labels,
    owner_confirm,
    relay,
)
from ae_omni_policies.community_draft import DraftError, Item

SESSION = "conv_draft"
KEY = "owner@example.com"
REPO = "contoso/skins"
ITEM = Item(REPO, 1, True)
DRAFT_LABELS = {
    labels.ATTENTION: "community:contoso/skins#1",
    labels.ATTENTION_ACTION: "draft",
}


class GitHub:
    """Enough of GitHub's REST API for one thread on contoso/skins."""

    def __init__(self) -> None:
        self.login = "octo-a"
        self.issue: dict[str, Any] = {
            "number": 1,
            "title": "Skins do not load",
            "body": "It fails​ on start.\n\nSteps: open it.",
            "state": "open",
            "locked": False,
            "user": {"login": "outside-user"},
            "created_at": "2026-12-01T10:00:00Z",
        }
        self.comments: list[dict[str, Any]] = []
        self.private = False
        self.posted: list[str] = []
        self.comment_status = 201
        self.comment_error: Exception | None = None
        self.users = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/user":
            self.users += 1
            return httpx.Response(200, json={"login": self.login})
        if path == f"/repos/{REPO}":
            return httpx.Response(200, json={"private": self.private})
        if path == f"/repos/{REPO}/issues/1":
            return httpx.Response(200, json=self.issue)
        if path == f"/repos/{REPO}/issues/1/comments":
            if request.method == "POST":
                if self.comment_status != 201:
                    return httpx.Response(self.comment_status, json={"message": "nope"})
                self.posted.append(json.loads(request.content)["body"])
                if self.comment_error is not None:
                    raise self.comment_error
                return httpx.Response(
                    201,
                    json={"id": 77, "html_url": "https://github.com/contoso/skins/issues/1#c77"},
                )
            page = int(request.url.params.get("page", "1"))
            return httpx.Response(200, json=self.comments[(page - 1) * 100 : page * 100])
        if path == f"/repos/{REPO}/pulls/1/reviews":
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={"message": "Not Found"})


@pytest.fixture()
def gh(monkeypatch: pytest.MonkeyPatch) -> GitHub:
    fake = GitHub()
    community_draft.reset()
    owner_confirm.reset()
    monkeypatch.setattr(git_issue_actions, "TRANSPORT", httpx.MockTransport(fake))
    monkeypatch.setattr(github, "_logins", {})
    monkeypatch.setattr(relay, "PICK_WAIT_S", 0.0)
    monkeypatch.setenv("AE_GITHUB_TOKEN", "t")
    monkeypatch.delenv(community_draft.POST_TOKEN_ENV, raising=False)
    monkeypatch.setenv(git_issues.OWNER_ENV, KEY)
    monkeypatch.setenv(git_issues.PEOPLE_ENV, "octo-a=Ana=owner@example.com")
    return fake


@pytest.fixture()
def chat(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The chat's labels, in memory."""
    held = dict(DRAFT_LABELS)
    monkeypatch.setattr(community_draft, "_labels", lambda _sid: dict(held))
    monkeypatch.setattr(community_draft, "_set", lambda _sid, updates: held.update(updates))
    monkeypatch.setattr(community_draft, "_clear", lambda _sid, key: held.pop(key, None))
    return held


def held_read(*, read_ago: float = 60, scope: str = "community:account:contoso") -> Any:
    return {
        "_facts": {
            "community": {
                "accounts": ["contoso"],
                "scopes": {scope: {"ok": True, "read_at": time.time() - read_ago, "error": None}},
                "threads": [
                    {"repo": "Contoso/Skins", "number": 1, "title": "Skins", "form": None},
                    {
                        "repo": "contoso/product-feedback",
                        "number": 4,
                        "title": "[Diagram] it broke",
                        "form": "the Diagram Tool form",
                    },
                ],
            }
        }
    }


# ── label ─────────────────────────────────────────────────────────────────────────────────────


def test_a_good_label_parses_and_a_watched_repo_gives_the_item() -> None:
    item = community_draft.session_item(DRAFT_LABELS, held_read())
    assert item == Item("contoso/skins", 1, True)
    off = {**DRAFT_LABELS, labels.DRAFT_POST: labels.DRAFT_POST_OFF}
    assert community_draft.session_item(off, held_read()).post_allowed is False


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "community:contoso/skins",
        "community:contoso/skins#0",
        "community:a b/c#1",
        "community:contoso#1",
        "git:contoso/skins#1",
        "community:../x#1",
    ],
)
def test_a_bad_or_missing_label_is_refused(value: Any) -> None:
    given = (
        {**DRAFT_LABELS, labels.ATTENTION: value}
        if value is not None
        else {labels.ATTENTION_ACTION: "draft"}
    )
    with pytest.raises(DraftError) as caught:
        community_draft.session_item(given, held_read())
    assert caught.value.status == 409


def test_a_chat_without_the_draft_action_is_refused() -> None:
    with pytest.raises(DraftError, match="not a Draft reply chat"):
        community_draft.session_item({labels.ATTENTION: "community:contoso/skins#1"}, held_read())


@pytest.mark.parametrize("case", ["no read", "other account", "stale", "failed first read"])
def test_a_repo_outside_the_last_good_read_is_refused(case: str) -> None:
    held: Any = held_read()
    if case == "no read":
        held = None
    elif case == "other account":
        held = held_read(scope="community:account:fabrikam")
    elif case == "stale":
        held = held_read(read_ago=2 * 86400)
    else:
        held["_facts"]["community"]["scopes"]["community:account:contoso"]["read_at"] = None
    with pytest.raises(DraftError, match="not in the watched community list"):
        community_draft.session_item(DRAFT_LABELS, held)


def test_the_form_scope_watches_only_its_own_repo_and_marks_form_items() -> None:
    held = held_read(scope="community:form:contoso/product-feedback")
    form_labels = {**DRAFT_LABELS, labels.ATTENTION: "community:contoso/product-feedback#4"}
    assert community_draft.session_item(form_labels, held).repo == "contoso/product-feedback"
    assert community_draft.form_item(held, "contoso/product-feedback", 4) is True
    assert community_draft.form_item(held, "contoso/skins", 1) is False
    with pytest.raises(DraftError):
        community_draft.session_item(DRAFT_LABELS, held)


# ── read_thread ───────────────────────────────────────────────────────────────────────────────


async def test_the_thread_is_fenced_plain_and_followed_by_the_data_note(gh: GitHub) -> None:
    gh.comments = [
        {"user": {"login": "bad login!"}, "created_at": "2026-12-02T00:00:00Z", "body": "````x"},
        {"user": {"login": "octo-b"}, "created_at": "2026-12-03T00:00:00Z", "body": "\x1b[31mhi"},
    ]
    text = await community_draft.read_thread(SESSION, ITEM)
    fence = "`````"
    assert text.startswith(fence + "\n") and text.endswith(community_draft.DATA_NOTE)
    assert f"\n{fence}\n{community_draft.DATA_NOTE}" in text
    assert "​" not in text and "\x1b" not in text
    assert "outside-user 2026-12-01T10:00:00Z opened it" in text
    assert "It fails on start.\n\nSteps: open it." in text
    assert "unknown 2026-12-02T00:00:00Z" in text and "bad login" not in text


async def test_a_long_thread_drops_the_oldest_middle_comments_with_a_note(gh: GitHub) -> None:
    gh.comments = [
        {
            "user": {"login": f"u{i}"},
            "created_at": f"2026-12-02T00:{i:02d}:00Z",
            "body": "w" * 9000,
        }
        for i in range(10)
    ]
    text = await community_draft.read_thread(SESSION, ITEM)
    assert len(text) < community_draft.THREAD_MAX + 500
    assert "older comment(s) left out to fit]" in text
    assert "u9 " in text and "u0 " not in text and "opened it" in text


async def test_a_partial_comment_read_fails_and_reads_are_capped(gh: GitHub) -> None:
    gh.comments = [{"user": {"login": "x"}, "body": "c"}] * 1000  # ten full pages: refused
    with pytest.raises(DraftError) as caught:
        await community_draft.read_thread(SESSION, ITEM)
    assert caught.value.status == 502
    gh.comments = []
    for _ in range(community_draft.READS_MAX - 1):
        await community_draft.read_thread(SESSION, ITEM)
    with pytest.raises(DraftError) as capped:
        await community_draft.read_thread(SESSION, ITEM)
    assert capped.value.status == 429


# ── check_text ────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("", "empty"),
        ("x" * 4001, "4001 characters"),
        ("hi\x07", "hidden character"),
        ("zero​width", "hidden character"),
        ("bidi‮flip", "hidden character"),
        ("tag\U000e0041", "hidden character"),
        ("no\u00a0break", "hidden character"),
        ("em\u2003space", "hidden character"),
        ("ideographic\u3000space", "hidden character"),
        ("filler\u3164here", "hidden character"),
        ("filler\u115fhere", "hidden character"),
        ("filler\u1160here", "hidden character"),
        ("filler\uffa0here", "hidden character"),
        ("braille\u2800blank", "hidden character"),
        ("click data:text/html,x", "data: link"),
        ("open file:/etc/passwd", "file: link"),
        ("run javascript:alert(1)", "javascript: link"),
        ("write mailto:a@b.c", "mailto: link"),
        ("write to someone@example.com for help", "email address"),
        ("mail first.last+tag@example.org.", "email address"),
        ("see ftp://evil.example", "ftp: link"),
        ("sep line", "hidden character"),
        ("<!-- hidden -->", "raw HTML"),
        ('<a href="//evil.example">here</a>', "raw HTML"),
        ("</b>", "raw HTML"),
        ("&#104;ttps://evil.example", "entity"),
        ("&amp; more", "entity"),
        ("See [1].\n\n[1]: evil.example", "reference-style"),
        ("[docs](//evil.example)", "https://"),
        ("[docs](http://evil.example)", "https://"),
        ("[docs](javascript:alert(1))", "https://"),
        ("go to http://evil.example now", "http: link"),
        ("mailto:someone@example.com", "mailto: link"),
        ("visit www.evil.example", "www."),
        ("https://gіthub.com/x", "plain ASCII"),
        ("https://github.com@evil.example/", "plain ASCII"),
        ("thanks @someone-else", "@someone-else"),
        ("see ~/notes or /" + "home/someone/x", "box path"),
        ("our box.tailnet.ts.net host", "tailnet"),
    ],
)
def test_check_text_refuses(text: str, why: str) -> None:
    with pytest.raises(DraftError, match=why) as caught:
        community_draft.check_text(text, "outside-user")
    assert caught.value.status == 400


@pytest.mark.parametrize(
    "text",
    [
        "the data: it is all there",
        "Attach the log file: it helps.",
        "Note: javascript: is off here.",
        "Try again, then mailto:\nthanks.",
        "See https://github.com/contoso/skins for more.",
    ],
)
def test_check_text_lets_a_bare_scheme_word_before_a_space_through(text: str) -> None:
    community_draft.check_text(text, "outside-user")


def test_check_text_refuses_the_host_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(community_draft.socket, "gethostname", lambda: "ae-box-one")
    with pytest.raises(DraftError, match="host name"):
        community_draft.check_text("it ran on AE-BOX-ONE", "outside-user")


def test_check_text_lists_every_link_reference_and_the_authors_mention() -> None:
    text = (
        "Thanks @outside-user! See [the docs](https://example.com/docs). Also "
        "https://github.com/contoso/skins/issues/3, contoso/other#12, #4 and GH-7. "
        "Note: plain words with a colon are fine."
    )
    links, mentions = community_draft.check_text(text, "outside-user")
    assert links == [
        "https://example.com/docs",
        "https://github.com/contoso/skins/issues/3",
        "contoso/other#12",
        "#4",
        "GH-7",
    ]
    assert mentions == ["@outside-user"]


def test_no_mention_is_allowed_when_the_author_is_unknown() -> None:
    with pytest.raises(DraftError):
        community_draft.check_text("hi @unknown", "unknown")


# ── frame ─────────────────────────────────────────────────────────────────────────────────────


def test_the_frame_is_word_for_word() -> None:
    got = community_draft.frame(
        "7Q2K", "contoso/skins", 1, "octo-a", "Hi there", ["https://a.example"], []
    )
    assert got == (
        "Post this reply on contoso/skins#1 as octo-a? ref 7Q2K\n"
        "\n"
        "It goes up exactly as below, as one public comment.\n"
        "Links in it: https://a.example\n"
        "Mentions: none\n"
        "\n"
        "```\n"
        "Hi there\n"
        "```\n"
        "\n"
        "Question: Post this reply on contoso/skins#1?"
    )


def test_the_frame_fence_outlasts_a_backtick_run_in_the_text() -> None:
    got = community_draft.frame("AB12", REPO, 1, "octo-a", "code ```` here", [], ["@x"])
    assert "\n`````\ncode ```` here\n`````\n" in got and "ref AB12" in got
    assert "Links in it: none\nMentions: @x" in got


# ── prepare and post ──────────────────────────────────────────────────────────────────────────


def click(
    payload: dict[str, Any], choice: str = community_draft.POST_IT, mark: bool = True
) -> None:
    ticket = owner_confirm.get(payload["ticket"], community_draft.KIND, KEY)
    assert ticket is not None
    pending = {"params": {"message": ticket.message, "requestedSchema": ticket.schema}}
    token = browser_click.came_from_browser.set((KEY, SESSION, "e1") if mark else None)
    try:
        owner_confirm.record(
            SESSION, {"action": "accept", "content": {"choice": choice}}, pending, "e1"
        )
    finally:
        browser_click.came_from_browser.reset(token)


async def test_post_puts_up_the_ticket_text_exactly_and_sets_both_labels(
    gh: GitHub, chat: dict[str, str]
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Thanks @outside-user.")
    assert payload["options"] == ["Post it", "Do not post"]
    assert payload["schema"]["properties"]["choice"]["enum"] == ["Post it", "Do not post"]
    assert payload["message"].startswith("Post this reply on contoso/skins#1 as octo-a? ref ")
    assert chat[labels.DRAFT_ASKS] == "1"
    click(payload)
    answer = await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert answer["posted"] is True and answer["url"].endswith("#c77")
    assert gh.posted == ["Thanks @outside-user."] and gh.users == 1
    assert chat[labels.DRAFT_POSTED] == "77" and chat[labels.STATUS] == labels.REVIEW
    with pytest.raises(DraftError, match="already"):
        await community_draft.prepare(KEY, KEY, SESSION, ITEM, "again")


async def test_post_is_refused_without_a_pick_or_with_a_pick_that_was_not_a_click(
    gh: GitHub, chat: dict[str, str]
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    with pytest.raises(DraftError, match="No Post it click"):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    # That refusal closed the ticket, so the second case gets a pop-up of its own.
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload, mark=False)
    with pytest.raises(DraftError, match="no browser click recorded"):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert gh.posted == []


async def test_post_is_refused_for_another_chats_ticket_and_after_do_not_post(
    gh: GitHub, chat: dict[str, str]
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)
    with pytest.raises(DraftError) as other:
        await community_draft.post(KEY, KEY, "conv_other", payload["ticket"])
    assert other.value.status == 404
    with pytest.raises(DraftError):
        await community_draft.post("someone@example.com", KEY, SESSION, payload["ticket"])
    assert gh.posted == []


async def test_post_is_refused_after_do_not_post_was_recorded(
    gh: GitHub, chat: dict[str, str]
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload, choice=community_draft.DO_NOT_POST)
    ticket = owner_confirm.get(payload["ticket"], community_draft.KIND, KEY)
    assert ticket is not None and ticket.picked == community_draft.DO_NOT_POST
    with pytest.raises(DraftError) as caught:
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert caught.value.status == 409
    assert gh.posted == [] and gh.users == 0 and labels.DRAFT_POSTED not in chat


@pytest.mark.parametrize("change", ["label", "posted"])
async def test_post_is_refused_after_a_label_change(
    gh: GitHub, chat: dict[str, str], change: str
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)
    if change == "label":
        chat[labels.ATTENTION] = "community:contoso/skins#2"
    else:
        chat[labels.DRAFT_POSTED] = "5"
    with pytest.raises(DraftError):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert gh.posted == []


@pytest.mark.parametrize("case", ["closed", "locked", "private", "form title", "form label"])
async def test_post_is_refused_on_a_target_that_may_not_take_it(
    gh: GitHub, chat: dict[str, str], case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)
    if case == "closed":
        gh.issue["state"] = "closed"
    elif case == "locked":
        gh.issue["locked"] = True
    elif case == "private":
        gh.private = True
    elif case == "form title":
        rules = (("skins", "[diagram]", "the Diagram Tool form"),)
        monkeypatch.setattr(community_draft.community_issues, "FORM_RULES", rules)
        gh.issue["title"] = "[Diagram] broke"
    else:
        chat[labels.DRAFT_POST] = labels.DRAFT_POST_OFF
    with pytest.raises(DraftError) as caught:
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert caught.value.status == 409 and gh.posted == []


async def test_a_form_item_cannot_even_open_a_pop_up(gh: GitHub, chat: dict[str, str]) -> None:
    with pytest.raises(DraftError, match="Diagram Tool"):
        await community_draft.prepare(KEY, KEY, SESSION, Item(REPO, 1, False), "Hello.")


async def test_a_403_names_the_token_and_a_new_pop_up_can_post(
    gh: GitHub, chat: dict[str, str]
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)
    gh.comment_status = 403
    with pytest.raises(DraftError, match="the post token cannot comment on contoso/skins"):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    ticket = owner_confirm.get(payload["ticket"], community_draft.KIND, KEY)
    assert ticket is not None and ticket.closed is True and ticket.state() != "open"
    assert labels.DRAFT_POSTED not in chat and chat[labels.STATUS] == labels.REVIEW
    # The old ticket posts nothing more, even once GitHub would take the comment.
    gh.comment_status = 201
    with pytest.raises(DraftError):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert gh.posted == []
    # A new pop-up opens at once (an answered ticket left open blocked it for ten minutes on a
    # throwaway server, 2026-12-11), and the owner's click on it posts.
    again = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    assert again["ticket"] != payload["ticket"] and chat[labels.DRAFT_ASKS] == "2"
    click(again)
    answer = await community_draft.post(KEY, KEY, SESSION, again["ticket"])
    assert answer["posted"] is True and gh.posted == ["Hello."]


async def test_without_a_post_token_no_pop_up_opens_and_a_lost_token_closes_the_ticket(
    gh: GitHub, chat: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)
    monkeypatch.delenv("AE_GITHUB_TOKEN")
    with pytest.raises(DraftError, match="No post token is set") as caught:
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert caught.value.status == 503 and gh.posted == []
    ticket = owner_confirm.get(payload["ticket"], community_draft.KIND, KEY)
    assert ticket is not None and ticket.closed is True
    assert owner_confirm.waiting(community_draft.KIND, SESSION) == 0
    # With no token no pop-up is raised at all, and none is counted.
    with pytest.raises(DraftError, match="No post token is set"):
        await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    assert owner_confirm.waiting(community_draft.KIND, SESSION) == 0
    assert chat[labels.DRAFT_ASKS] == "1"


async def test_a_post_with_no_recorded_click_closes_the_ticket_so_the_chat_can_ask_again(
    gh: GitHub, chat: dict[str, str]
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    with pytest.raises(DraftError, match="No Post it click") as caught:
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert caught.value.status == 409 and gh.posted == []
    assert owner_confirm.waiting(community_draft.KIND, SESSION) == 0
    again = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    assert again["ticket"] != payload["ticket"]


async def test_a_definite_rejection_clears_the_mark_and_closes_the_ticket(
    gh: GitHub, chat: dict[str, str]
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)
    gh.comment_status = 422
    with pytest.raises(DraftError, match=r"Nothing was posted\. GitHub refused the comment"):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    ticket = owner_confirm.get(payload["ticket"], community_draft.KIND, KEY)
    assert ticket is not None and ticket.closed is True and ticket.state() != "open"
    assert labels.DRAFT_POSTED not in chat and gh.posted == []
    assert owner_confirm.waiting(community_draft.KIND, SESSION) == 0
    again = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    assert again["ticket"] != payload["ticket"]


@pytest.mark.parametrize("status", [408, 500, 502, 504])
async def test_a_server_error_on_the_write_counts_as_no_answer(
    gh: GitHub, chat: dict[str, str], status: int
) -> None:
    """A gateway can answer 502 or 504 after GitHub stored the comment, so nothing is retried."""
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)
    gh.comment_status = status
    with pytest.raises(DraftError, match="did not answer") as caught:
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert caught.value.status == 502
    assert chat[labels.DRAFT_POSTED] == labels.DRAFT_POSTED_UNKNOWN
    ticket = owner_confirm.get(payload["ticket"], community_draft.KIND, KEY)
    assert ticket is not None and ticket.closed is True and ticket.state() != "open"
    with pytest.raises(DraftError):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert gh.posted == []


async def test_an_unanswered_write_marks_the_chat_and_posts_nothing_more(
    gh: GitHub, chat: dict[str, str]
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)
    gh.comment_error = httpx.ReadTimeout("lost")
    with pytest.raises(DraftError) as caught:
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert caught.value.status == 502
    assert "did not answer" in caught.value.message
    assert "https://github.com/contoso/skins/issues/1" in caught.value.message
    assert "post nothing more" in caught.value.message
    # The post tool tells this answer from a plain refusal by these words.
    assert "may or may not be on the thread" in caught.value.message
    assert chat[labels.DRAFT_POSTED] == labels.DRAFT_POSTED_UNKNOWN
    assert chat[labels.STATUS] == labels.REVIEW
    ticket = owner_confirm.get(payload["ticket"], community_draft.KIND, KEY)
    assert ticket is not None and ticket.closed is True and ticket.state() != "open"
    gh.comment_error = None
    with pytest.raises(DraftError):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    with pytest.raises(DraftError, match="already sent its one reply"):
        await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Again.")
    assert gh.posted == ["Hello."]


async def test_a_cancelled_write_is_marked_unknown_and_the_cancel_goes_on(
    gh: GitHub, chat: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)

    async def cancelled(*_a: Any, **_k: Any) -> Any:
        raise asyncio.CancelledError

    monkeypatch.setattr(github.GitHubClient, "comment", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert chat[labels.DRAFT_POSTED] == labels.DRAFT_POSTED_UNKNOWN
    ticket = owner_confirm.get(payload["ticket"], community_draft.KIND, KEY)
    assert ticket is not None and ticket.closed is True and ticket.state() != "open"


async def test_a_failed_pending_mark_sends_nothing_and_closes_the_ticket(
    gh: GitHub, chat: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)

    def broken(_sid: str, _updates: dict[str, str]) -> None:
        raise RuntimeError("store down")

    monkeypatch.setattr(community_draft, "_set", broken)
    with pytest.raises(DraftError) as caught:
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert caught.value.status == 503 and gh.posted == []
    ticket = owner_confirm.get(payload["ticket"], community_draft.KIND, KEY)
    assert ticket is not None and ticket.closed is True and ticket.state() != "open"
    assert owner_confirm.waiting(community_draft.KIND, SESSION) == 0


async def test_a_failed_final_mark_still_reports_the_post_and_keeps_the_block(
    gh: GitHub, chat: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)

    def flaky(_sid: str, updates: dict[str, str]) -> None:
        if updates.get(labels.DRAFT_POSTED) == labels.DRAFT_POSTED_PENDING:
            chat.update(updates)
            return
        raise RuntimeError("store down")

    monkeypatch.setattr(community_draft, "_set", flaky)
    answer = await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert answer["posted"] is True and answer["url"].endswith("#c77")
    assert chat[labels.DRAFT_POSTED] == labels.DRAFT_POSTED_PENDING
    with pytest.raises(DraftError, match="already sent its one reply"):
        await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Again.")


async def test_four_parallel_prepares_make_one_ticket_and_count_one_pop_up(
    gh: GitHub, chat: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    real = github.GitHubClient.issue

    async def slow(self: Any, *args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0.01)
        return await real(self, *args, **kwargs)

    monkeypatch.setattr(github.GitHubClient, "issue", slow)
    results = await asyncio.gather(
        *(community_draft.prepare(KEY, KEY, SESSION, ITEM, f"Reply {n}.") for n in range(4)),
        return_exceptions=True,
    )
    tickets = [r for r in results if isinstance(r, dict)]
    refused = [r for r in results if isinstance(r, DraftError)]
    assert len(tickets) == 1 and len(refused) == 3
    assert chat[labels.DRAFT_ASKS] == "1"
    assert community_draft._locks == {}


async def test_two_approved_tickets_for_one_chat_post_one_comment(
    gh: GitHub, chat: dict[str, str]
) -> None:
    first = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "First.")

    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        message = community_draft.frame(nonce, REPO, 1, "octo-a", "Second.", [], [])
        return (
            message,
            [community_draft.POST_IT, community_draft.DO_NOT_POST],
            [community_draft.DO_NOT_POST],
        )

    other = owner_confirm.open_ticket(
        community_draft.KIND,
        KEY,
        SESSION,
        build,
        {"repo": REPO, "number": 1, "text": "Second."},
        community_draft.schema(REPO, 1),
    )
    click(first)
    click({"ticket": other.id})
    results = await asyncio.gather(
        community_draft.post(KEY, KEY, SESSION, first["ticket"]),
        community_draft.post(KEY, KEY, SESSION, other.id),
        return_exceptions=True,
    )
    assert len([r for r in results if isinstance(r, dict)]) == 1
    assert len([r for r in results if isinstance(r, DraftError)]) == 1
    assert len(gh.posted) == 1


async def test_a_pick_recorded_on_the_loop_during_the_wait_is_seen(
    gh: GitHub, chat: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(relay, "PICK_WAIT_S", 0.4)
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")

    async def later() -> None:
        await asyncio.sleep(0.05)
        click(payload)

    answer, _ = await asyncio.gather(
        community_draft.post(KEY, KEY, SESSION, payload["ticket"]), later()
    )
    assert answer["posted"] is True and gh.posted == ["Hello."]


@pytest.mark.parametrize("case", ["form title", "closed", "locked"])
async def test_prepare_refuses_a_target_that_may_not_take_a_reply(
    gh: GitHub, chat: dict[str, str], monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    if case == "form title":
        rules = (("skins", "[diagram]", "the Diagram Tool form"),)
        monkeypatch.setattr(community_draft.community_issues, "FORM_RULES", rules)
        gh.issue["title"] = "[Diagram] broke"
    elif case == "closed":
        gh.issue["state"] = "closed"
    else:
        gh.issue["locked"] = True
    with pytest.raises(DraftError) as caught:
        await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    assert caught.value.status == 409
    assert (
        labels.DRAFT_ASKS not in chat and owner_confirm.waiting(community_draft.KIND, SESSION) == 0
    )


async def test_the_post_token_must_be_the_owners_login_before_every_comment(
    gh: GitHub, chat: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(community_draft.POST_TOKEN_ENV, "separate")
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Hello.")
    click(payload)
    gh.login = "someone-else"
    with pytest.raises(DraftError, match="acts as someone-else, not as octo-a"):
        await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    assert gh.posted == []


async def test_only_the_owner_may_prepare_and_three_pop_ups_is_the_most(
    gh: GitHub, chat: dict[str, str]
) -> None:
    with pytest.raises(DraftError) as caught:
        await community_draft.prepare("other@example.com", "other@example.com", SESSION, ITEM, "x")
    assert caught.value.status == 403
    first = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "One.")
    with pytest.raises(DraftError, match="still open"):
        await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Two.")
    click(first, choice=community_draft.DO_NOT_POST)
    await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Two.")
    owner_confirm.reset()
    await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Three.")
    owner_confirm.reset()
    with pytest.raises(DraftError, match="3 post pop-ups"):
        await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Four.")
    assert chat[labels.DRAFT_ASKS] == "3"


async def test_prepare_refuses_a_text_check_before_it_counts(
    gh: GitHub, chat: dict[str, str]
) -> None:
    with pytest.raises(DraftError):
        await community_draft.prepare(KEY, KEY, SESSION, ITEM, "see www.evil.example")
    assert labels.DRAFT_ASKS not in chat


# ── the drafter check file ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("line", "state"),
    [
        ("ok cli=2.1.0 sdk=0.9.1 at=2026-12-11T03:00:00Z\n", "ok"),
        ("fail cli=2.1.0 sdk=0.9.1 at=2026-12-11T03:00:00Z why=team notice found\n", "fail"),
        ("stale at=2026-12-11T03:00:00Z\n", "stale"),
        (None, "missing"),
        ("", "missing"),
        ("ok cli=2.1.0 sdk=0.9.1 at=x why=odd\n", "missing"),
        ("fail cli=2.1.0 sdk=0.9.1 at=x\n", "missing"),
        ("ok cli=1 sdk=1 at=x\nok cli=1 sdk=1 at=y\n", "missing"),
        ("ok cli=1 sdk=1 at=x " + "y" * 5000 + "\n", "missing"),
        ("okay\n", "missing"),
    ],
)
def test_the_drafter_check_reads_one_plain_line(
    tmp_path: Path, line: str | None, state: str
) -> None:
    if line is not None:
        (tmp_path / deploy_state.DRAFTER_CHECK).write_text(line)
    got = deploy_state.drafter_check(tmp_path)
    assert got["state"] == state
    if state == "ok":
        assert (got["cli"], got["sdk"], got["why"]) == ("2.1.0", "0.9.1", None)
    if state == "fail":
        assert got["why"] == "team notice found"
    if state == "stale":
        assert got["at"] == "2026-12-11T03:00:00Z"
    assert deploy_state.DRAFTER_CHECK in deploy_state.STATE_FILES


def test_the_drafter_check_reads_agent_names_with_or_without_their_tools(tmp_path: Path) -> None:
    """Since 2026-12-18 the check writes each agent with its tools; only the names count."""
    path = tmp_path / deploy_state.DRAFTER_CHECK
    tools = "community-drafter:draft_thread+draft_ready,issues-reviewer:review_items+review_ready"
    for word, names in (
        (tools, ["community-drafter", "issues-reviewer"]),
        ("community-drafter,issues-reviewer", ["community-drafter", "issues-reviewer"]),
    ):
        path.write_text(f"ok cli=2.1.0 sdk=0.9.1 agents={word} at=2026-12-18T03:00:00Z\n")
        assert deploy_state.drafter_check(tmp_path)["agents"] == names
        assert deploy_state.reviewer_check_ok(tmp_path)


def test_the_drafter_check_is_read_from_the_mounted_state_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # In the server container the host folder is mounted read only at /host-auto-update and
    # AE_AUTO_UPDATE_STATE names it (deploy/docker-compose.override.yml).
    (tmp_path / "drafter-check").write_text("ok cli=2.1.0 sdk=0.9.1 at=2026-12-11T03:00:00Z\n")
    monkeypatch.setenv("AE_AUTO_UPDATE_STATE", str(tmp_path))
    assert deploy_state.drafter_check()["state"] == "ok"
    monkeypatch.setenv("AE_AUTO_UPDATE_STATE", str(tmp_path / "absent"))
    assert deploy_state.drafter_check()["state"] == "missing"


async def test_thread_text_reply_text_and_tokens_reach_no_log_line_and_no_label(
    gh: GitHub,
    chat: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv(community_draft.POST_TOKEN_ENV, "post-token-value")
    caplog.set_level(logging.DEBUG)
    await community_draft.read_thread(SESSION, ITEM)
    payload = await community_draft.prepare(KEY, KEY, SESSION, ITEM, "Reply words here.")
    click(payload)
    await community_draft.post(KEY, KEY, SESSION, payload["ticket"])
    logged = caplog.text
    for secret in ("It fails on start", "Reply words here", "post-token-value"):
        assert secret not in logged
        assert not [v for v in chat.values() if secret in v]
