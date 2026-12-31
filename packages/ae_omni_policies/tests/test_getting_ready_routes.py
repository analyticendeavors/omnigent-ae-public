"""A merge wait that cannot merge on a press yet is listed but on no one (2026-12-22, a draft or a
fresh push whatever its checks say and a review to record 2026-12-24): the waiting list and the
chat's progress view say the same at every step."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from test_git_mode import (  # noqa: F401 (the fixtures run by name)
    URL,
    _env,
    _no_quiet_runs,
    _scan,
    _session,
)
from test_prs import NEW_SHA, REPO, SHA

from ae_omni_policies import git_mode, look_merge, progress, prs
from ae_omni_policies import router as router_module

QUIET = (True, 0, 0)
ON_OWNER = (False, 1, 1)
Reads = Callable[[], Awaitable[tuple[bool, int, int]]]


def _card(ci: dict[str, Any] | None = None, **change: Any) -> None:
    """The held card: 6 of 8 checks passed unless *ci* says otherwise."""
    card = {"title": "PR 5", "head_sha": SHA, "state": "open", "draft": False}
    if ci is None:
        ci = {"state": "pending", "passing": 6, "total": 8}
    prs._cards[(REPO.lower(), 5)] = (time.monotonic(), card | {"ci": ci} | change)


@pytest.fixture()
async def lead(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(prs, "_refresh_card_later", lambda *_a: None)
    monkeypatch.setattr(look_merge, "SETTLE_S", 0.0)  # its own tests turn it on
    look_merge._idle_since.clear()
    look_merge._head_since.clear()
    prs.reset_cache()
    chat = await _session(client, "Lead")
    _scan({chat: [URL]})
    _record(chat)
    _card()
    return chat


def _record(chat: str, **more: Any) -> None:
    merge = {
        "id": "m1",
        "ask": "a1",
        "name": "Merge",
        "kind": "wait",
        "owner": f"pr:{REPO}#5",
        "state": "next",
        "after": [],
    }
    deploy = merge | {"id": "d1", "name": "Deploy", "kind": "build", "owner": "lead"}
    body = progress.ProgressPost.model_validate(
        {
            "asks": [{"id": "a1", "title": "T"}],
            "checkpoints": [merge | more, deploy | {"after": ["m1"], "size_min": 5}],
        }
    )
    progress.write_record(progress.shared_state(), chat, body, progress.Facts(), time.time())


@pytest.fixture()
def reads(client: httpx.AsyncClient, lead: str) -> Reads:
    async def read() -> tuple[bool, int, int]:
        """``(quiet, the list's total, the progress view's on_you)``, once every surface
        agrees."""
        listed = (await client.get("/v1/ae/cards/waiting")).json()
        item = next(i for i in listed["items"] if i["id"] == f"prstep:{lead}:m1")
        router_module._waiting_cache.clear()  # a stall is no write, so its count waits 2 s
        view = (await client.get(f"/v1/ae/sessions/{lead}/progress")).json()
        step = next(c for a in view["asks"] for c in a["checkpoints"] if c["id"] == "m1")
        quiet = item.get("getting_ready", False)
        assert step.get("getting_ready", False) == quiet
        on_owner = 0 if quiet else 1
        assert listed["counts"]["task"] == on_owner
        assert listed["counts_by_session"].get(lead, 0) == on_owner
        assert listed["counts_by_family"].get(lead, 0) == on_owner
        assert view["on_you_after"] == view["behind_you"] == on_owner
        assert view["asks"][0]["waits_on_you"] is (not quiet)
        counts = view["counts"]
        assert (counts["left"], counts["waiting"]) == (2, 2 - on_owner)
        return quiet, listed["total"], counts["on_you"]

    return read


async def test_it_is_quiet_until_every_check_passed(reads: Reads) -> None:
    assert await reads() == QUIET
    _card({"state": "failing", "passing": 7, "total": 8})
    assert await reads() == QUIET
    _card({"state": "passing", "passing": 8, "total": 8})
    assert await reads() == ON_OWNER


async def test_the_work_behind_it_has_no_time_yet_and_is_not_behind_the_owner(
    client: httpx.AsyncClient, lead: str
) -> None:
    view = (await client.get(f"/v1/ae/sessions/{lead}/progress")).json()
    assert (view["behind_you"], view["unknown_reason"]) == (0, "behind_merge")
    assert view["machine_unknown"] == 1 and view["machine_finish_at"] is None


@pytest.mark.parametrize(
    ("ci", "change"),
    [
        (None, {"head_sha": None}),
        ({}, {}),
        ({"state": "unknown", "passing": 1, "total": 2}, {}),
        ({"state": "none", "passing": 0, "total": 0}, {}),
        (None, {"state": "closed"}),
    ],
    ids=[
        "no head",
        "no checks read",
        "checks read failed",
        "no checks",
        "not open",
    ],
)
async def test_it_stays_the_owners_when_it_cannot_be_told(
    reads: Reads, ci: dict[str, Any] | None, change: dict[str, Any]
) -> None:
    _card(ci, **change)
    assert await reads() == ON_OWNER


async def test_it_stays_the_owners_with_no_card_read(reads: Reads) -> None:
    prs._cards.clear()
    assert await reads() == ON_OWNER


@pytest.mark.parametrize(
    "ci",
    [
        {},
        {"state": "none", "passing": 0, "total": 0},
        {"state": "unknown", "passing": 1, "total": 2},
    ],
    ids=["not read", "none", "read failed"],
)
async def test_a_draft_is_quiet_whatever_its_checks_say(reads: Reads, ci: dict[str, Any]) -> None:
    _card(ci, draft=True)
    assert await reads() == QUIET


def _push(draft: bool) -> None:
    """The merge watcher reads a new head; the card's own checks are the older commit's."""
    pull = {"head": {"sha": NEW_SHA}, "state": "open", "draft": draft}
    prs.note_pull(REPO, 5, pull)


GREEN = {"state": "passing", "passing": 8, "total": 8}


async def test_a_push_to_a_draft_is_quiet_before_its_checks_are_read(reads: Reads) -> None:
    """The owner's screenshot (2026-12-24): a draft, "checks unknown", and on them."""
    _card({"state": "pending", "passing": 1, "total": 4}, draft=True, merge={"allowed": False})
    assert await reads() == QUIET
    _push(draft=True)
    held = prs.held_card(router_module.github.GitHubSettings.from_env(), REPO, 5)
    assert held is not None and held["head_sha"] == NEW_SHA and "ci" not in held
    assert await reads() == QUIET


async def test_a_push_is_quiet_until_its_own_checks_pass(reads: Reads) -> None:
    _card(GREEN, merge={"allowed": True})
    assert await reads() == ON_OWNER
    _push(draft=False)
    assert await reads() == QUIET
    prs._noted.clear()
    _card({"state": "pending", "passing": 2, "total": 4}, head_sha=NEW_SHA)
    assert await reads() == QUIET
    _card(GREEN, head_sha=NEW_SHA)
    assert await reads() == ON_OWNER


async def test_a_push_seen_once_stays_known_while_the_card_is_old(
    reads: Reads, client: httpx.AsyncClient
) -> None:
    """The watcher notes a push once; GitHub's limit can keep the card from its re-read for longer
    than the note lasts, and the last commit's green checks must not ask for a press."""
    _card(GREEN, merge={"allowed": True})
    key = (REPO.lower(), 5)
    old = time.monotonic() - 3 * prs.CARD_TTL_S
    prs._cards[key] = (old, prs._cards[key][1])
    _push(draft=False)
    prs._noted[key] = (old + 1, prs._noted[key][1])
    assert await reads() == QUIET
    [item] = (await client.get("/v1/ae/cards/waiting")).json()["items"]
    assert (item["pr"]["head"], item["pr"]["checks_passed"]) == (NEW_SHA, None)
    _card(GREEN, head_sha=NEW_SHA)
    assert await reads() == ON_OWNER


async def test_a_push_starts_the_stall_over(reads: Reads, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(prs.REVIEW_RECORD_AUTHOR_ENV, "ae-owner")
    _card(GREEN)
    _reviewed(None)
    assert await reads() == QUIET
    for spell, (was, since, seen) in list(look_merge._idle_since.items()):
        look_merge._idle_since[spell] = (was, since - look_merge.STALL_S, seen)
    assert await reads() == ON_OWNER
    _card(GREEN, head_sha=NEW_SHA)
    assert await reads() == QUIET


async def test_a_failed_check_is_the_chats_to_put_right(
    reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Idle for the short limit, it asked for a press that could not merge (2026-12-24)."""
    monkeypatch.setattr(look_merge, "STALL_S", 0.0)
    _card({"state": "failing", "passing": 6, "pending": 1, "total": 8})
    assert await reads() == QUIET
    _card({"state": "failing", "passing": 7, "pending": 0, "total": 8})
    assert await reads() == QUIET


async def test_a_conflict_is_the_chats_to_put_right_and_named_on_the_line(
    reads: Reads, client: httpx.AsyncClient
) -> None:
    why = "Conflicts with the base branch."
    merge = {"allowed": False, "reason": why}
    _card(GREEN, mergeable={"state": "conflicted", "detail": why}, merge=merge)
    assert await reads() == QUIET
    [item] = (await client.get("/v1/ae/cards/waiting")).json()["items"]
    assert item["pr"]["refused"] == why
    # Branch protection may want the owner's own approval.
    _card(GREEN, mergeable={"state": "blocked", "detail": "Blocked."}, merge=merge)
    assert await reads() == ON_OWNER


@pytest.mark.parametrize(
    ("ci", "head"),
    [
        ({"state": "passing", "passing": 2, "total": 2}, SHA),
        ({"state": "none", "passing": 0, "total": 0}, SHA),
        ({}, None),
        (None, None),
    ],
    ids=["first checks passed", "no checks yet", "no head", "no card"],
)
async def test_a_head_just_seen_is_quiet_for_the_settling_time(
    reads: Reads, monkeypatch: pytest.MonkeyPatch, ci: dict[str, Any] | None, head: str | None
) -> None:
    """GitHub lists a push's checks one by one, so the first two passing is not all of them."""
    if ci is None:
        prs._cards.clear()
    else:
        _card(ci, head_sha=head)
    monkeypatch.setattr(look_merge, "SETTLE_S", 90.0)
    assert await reads() == QUIET
    name = f"{REPO}#5".lower()
    was, since = look_merge._head_since[name]
    look_merge._head_since[name] = (was, since - 80)
    assert await reads() == QUIET
    look_merge._head_since[name] = (was, since - 90)
    assert await reads() == ON_OWNER


async def test_a_pull_request_unchanged_for_a_while_does_not_settle(
    reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a restart every head is new to the server; GitHub's own time says it is not."""
    monkeypatch.setattr(look_merge, "SETTLE_S", 90.0)
    now = datetime.now(UTC)
    _card(GREEN, updated_at=(now - timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert await reads() == QUIET
    _card(GREEN, updated_at=(now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert await reads() == ON_OWNER


def _reviewed(head: str | None) -> None:
    """The review record was just read and passes for *head*."""
    prs._reviews[(REPO.lower(), 5)] = (time.monotonic(), head)
    prs._review_known.add((REPO.lower(), 5))


async def test_a_green_merge_is_quiet_until_its_review_is_recorded(
    reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(prs.REVIEW_RECORD_AUTHOR_ENV, "ae-owner")
    _card(GREEN)
    _reviewed(None)
    assert await reads() == QUIET
    _reviewed(NEW_SHA)  # another commit's
    assert await reads() == QUIET
    _reviewed(SHA)
    assert await reads() == ON_OWNER


async def test_a_forgotten_review_comes_back_to_the_owner(
    reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(prs.REVIEW_RECORD_AUTHOR_ENV, "ae-owner")
    _card(GREEN)
    _reviewed(None)
    assert await reads() == QUIET
    monkeypatch.setattr(look_merge, "STALL_S", 0.0)  # nothing at work, checks done
    assert await reads() == ON_OWNER


async def test_whether_a_review_is_awaited(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = router_module.github.GitHubSettings(token="t")
    monkeypatch.setenv(prs.REVIEW_RECORD_AUTHOR_ENV, "ae-owner")
    key = (REPO.lower(), 5)
    _reviewed(None)
    assert prs.review_awaited(settings, REPO, 5, SHA) is True
    assert prs.review_awaited(settings, REPO, 5, None) is False
    prs._review_failing[key] = time.monotonic()  # a failed read: the last answer still counts
    assert prs.review_awaited(settings, REPO, 5, SHA) is True
    prs._review_failing[key] -= prs.REVIEW_RECORD_TTL_S
    assert prs.review_awaited(settings, REPO, 5, SHA) is False
    prs._review_failing.clear()
    prs._review_known.clear()  # tried, and nothing was read
    assert prs.review_awaited(settings, REPO, 5, SHA) is False
    _reviewed(None)
    monkeypatch.delenv(prs.REVIEW_RECORD_AUTHOR_ENV)
    monkeypatch.delenv("AE_GITHUB_LOGIN", raising=False)
    assert prs.review_awaited(settings, REPO, 5, SHA) is False


async def test_an_awaited_review_is_read_again_after_a_minute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = router_module.github.GitHubSettings(token="t")
    monkeypatch.setenv(prs.REVIEW_RECORD_AUTHOR_ENV, "ae-owner")
    body = f"<!-- ae-review head={SHA} reviewers=2 open_high=0 open_medium=0 -->"
    calls: list[int] = []

    async def comments(_self: object, _repo: str, number: int) -> list[dict[str, Any]]:
        calls.append(number)
        return [
            {"user": {"login": "ae-owner"}, "body": body, "created_at": "2026-12-24T21:00:00Z"}
        ]

    monkeypatch.setattr(router_module.github.GitHubClient, "issue_comments", comments)
    key = (REPO.lower(), 5)
    prs._review_known.add(key)
    prs._reviews[key] = (time.monotonic() - prs.REVIEW_AWAITED_TTL_S + 5, None)
    assert prs.review_awaited(settings, REPO, 5, SHA) is True
    assert calls == [] and key not in prs._review_reads
    prs._reviews[key] = (time.monotonic() - prs.REVIEW_AWAITED_TTL_S, None)
    assert prs.review_awaited(settings, REPO, 5, SHA) is True
    await prs._review_reads[key]
    assert calls == [5]
    # Recorded for the head: nothing more to read here.
    prs._reviews[key] = (time.monotonic() - prs.REVIEW_RECORD_TTL_S, SHA)
    assert prs.review_awaited(settings, REPO, 5, SHA) is False
    assert calls == [5] and prs._review_reads[key].done()


async def test_a_first_review_read_held_back_by_githubs_limit_does_not_blink(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = router_module.github.GitHubSettings(token="t")
    monkeypatch.setenv(prs.REVIEW_RECORD_AUTHOR_ENV, "ae-owner")

    async def held_back(*_a: object) -> None:
        raise router_module.github.HeldBack("reserved")

    monkeypatch.setattr(router_module.github.GitHubClient, "issue_comments", held_back)
    key = (REPO.lower(), 5)
    assert prs.review_awaited(settings, REPO, 5, SHA) is True  # the first read is under way
    await prs._review_reads[key]
    assert prs.review_awaited(settings, REPO, 5, SHA) is False
    prs._reviews[key] = (time.monotonic() - prs.REVIEW_AWAITED_TTL_S, None)
    assert prs.review_awaited(settings, REPO, 5, SHA) is False  # the next try
    await prs._review_reads[key]
    # Read before, a while ago: one held-back read does not put the merge on the owner.
    prs._review_failing.clear()
    prs._review_known.add(key)
    prs._reviews[key] = (time.monotonic() - 3 * prs.REVIEW_RECORD_TTL_S, None)
    assert prs.review_awaited(settings, REPO, 5, SHA) is True
    await prs._review_reads[key]
    assert key in prs._review_failing
    assert prs.review_awaited(settings, REPO, 5, SHA) is True


async def test_it_stays_the_owners_when_the_store_cannot_be_read(
    lead: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_a: object, **_k: object) -> None:
        raise git_mode.StoreError("unreadable")

    monkeypatch.setattr(git_mode, "yes_of", down)
    view = await router_module._progress_view(lead, None)
    assert view["counts"]["on_you"] == 1


async def test_an_open_card_on_the_step_keeps_it_on_the_owner(
    lead: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The card is a question to answer now, whatever the checks say."""
    _record(lead, card_id="card_1")
    asked = progress.Questions(cards={"card_1": 1.0})
    monkeypatch.setattr(progress, "open_questions", lambda _sid: asked)
    record = progress.read_record(progress.shared_state(), lead)
    got = await router_module._live_facts(progress.Facts(), lead, None, record)
    assert got.questions is not None and got.questions.getting_ready
    view = progress.reconcile(record, got, time.time())
    assert view["counts"]["on_you"] == 1
    assert [s["getting_ready"] for s in progress.pr_merge_steps(view)] == [False]


async def test_a_draft_is_quiet_with_its_checks_done(
    reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    done = {"state": "passing", "passing": 8, "total": 8}
    _card(done, draft=True)
    assert await reads() == QUIET
    # Its review can outlast the short limit with the chat idle; the long one still applies.
    monkeypatch.setattr(look_merge, "STALL_S", 0.0)
    assert await reads() == QUIET
    monkeypatch.setattr(look_merge, "PENDING_STALL_S", 0.0)
    assert await reads() == ON_OWNER


@pytest.mark.parametrize("state", ["failing", "pending"])
async def test_a_stuck_merge_comes_back(
    reads: Reads, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    _card({"state": state, "passing": 6, "total": 8})
    assert await reads() == QUIET
    monkeypatch.setattr(look_merge, "STALL_S", 0.0)
    assert await reads() == QUIET
    monkeypatch.setattr(look_merge, "PENDING_STALL_S", 0.0)
    assert await reads() == ON_OWNER
    # Work in the chat or its lead starts the spell over.
    monkeypatch.setattr(progress, "_busy", lambda _conv: True)
    assert await reads() == QUIET


@pytest.mark.parametrize("busy", ["chat", "lead"])
async def test_the_chat_or_its_lead_at_work_keeps_it_quiet(
    monkeypatch: pytest.MonkeyPatch, lead: str, busy: str
) -> None:
    async def conv(session_id: str) -> str:
        return session_id

    monkeypatch.setattr(router_module, "_conversation", conv)
    monkeypatch.setattr(look_merge, "PENDING_STALL_S", 0.0)
    monkeypatch.setattr(progress, "_busy", lambda one: one == busy)
    assert await router_module._getting_ready(f"{REPO}#5", "chat", "lead") is True
    monkeypatch.setattr(progress, "_busy", lambda _one: False)
    assert await router_module._getting_ready(f"{REPO}#5", "chat", "lead") is False


async def test_the_owners_yes_moves_it_from_quiet_to_merging(
    client: httpx.AsyncClient, lead: str
) -> None:
    git_mode.say_yes(git_mode.shared_state(), URL, SHA, "owner", lead)
    listed = (await client.get("/v1/ae/cards/waiting")).json()
    [item] = [i for i in listed["items"] if i["id"] == f"prstep:{lead}:m1"]
    assert item["merging"] is True and "getting_ready" not in item
    assert listed["total"] == 0
