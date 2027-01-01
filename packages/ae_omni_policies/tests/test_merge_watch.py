"""merge_watch.py: one note per merge or close, polled with ETags, kept across restarts.

GitHub is an ``httpx.MockTransport`` that answers from a queue per pull request
and records what was asked; the scan and the poster are stubs; the clock is a
list the tests move. Added 2026-10-21 with the watcher.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from ae_omni_policies import auth, cards, github, merge_watch, prs
from ae_omni_policies.continuation import is_system_continuation
from ae_omni_policies.merge_watch import MergeWatcher, Scan, StateFile, Watched

REPO = "octo/repo"
URL = f"https://github.com/{REPO}/pull/196"
NOW = 1_800_000_000.0
MERGED_AT = "2027-01-15T08:00:00Z"  # NOW is 2027-01-15T08:00:00Z


def _pull(state: str = "open", **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "number": 196,
        "title": "Add an Accounts card",
        "html_url": URL,
        "state": "closed" if state != "open" else "open",
        "merged": state == "merged",
        "merged_at": MERGED_AT if state == "merged" else None,
        "closed_at": MERGED_AT if state != "open" else None,
    }
    if state == "merged":
        body |= {"merge_commit_sha": "11c89f51" + "0" * 32, "merged_by": {"login": "octocat"}}
    return body | extra


class FakeGitHub:
    """Answers ``GET /repos/octo/repo/pulls/196`` from a queue; repeats the last answer."""

    def __init__(self) -> None:
        self.answers: list[httpx.Response] = []
        self.seen: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        assert request.url.path == f"/repos/{REPO}/pulls/196"
        if len(self.answers) > 1:
            return self.answers.pop(0)
        return self.answers[0]

    def ok(self, state: str, etag: str, headers: dict[str, str] | None = None) -> httpx.Response:
        # An open pull request as GitHub answers once it has worked out its mergeable.
        pull = _pull(state, mergeable=True) if state == "open" else _pull(state)
        return httpx.Response(200, json=pull, headers={"etag": etag, **(headers or {})})


class Harness:
    """One watcher with its fakes; :meth:`restart` builds a new one on the same file."""

    def __init__(self, path: Path | None, gh: FakeGitHub) -> None:
        self.path = path
        self.gh = gh
        self.clock = [NOW]
        self.tracked: dict[str, list[str]] | None = {URL: ["conv_a"]}
        self.unread: set[str] = set()
        self.asked_for: list[set[str]] = []
        self.posted: list[tuple[str, str]] = []
        self.outcomes: list[merge_watch.PostOutcome] = []
        self.close_tries: list[str] = []
        self.busy: set[str] = set()
        self.already_closed: set[str] = set()
        self.store = StateFile(path)
        self.watcher = self._build()

    def _build(self) -> MergeWatcher:
        async def discover(watched: set[str]) -> Scan | None:
            self.asked_for.append(set(watched))
            if self.tracked is None:
                return None
            read = {sid for ids in self.tracked.values() for sid in ids} | watched
            return Scan(self.tracked, frozenset(read - self.unread))

        async def post(session_id: str, text: str) -> merge_watch.PostOutcome:
            self.posted.append((session_id, text))
            return self.outcomes.pop(0) if self.outcomes else "posted"

        async def close_reviewer(session_id: str, still_open: bool) -> bool:
            if session_id in self.already_closed:
                return True
            if still_open:
                return False
            self.close_tries.append(session_id)
            return session_id not in self.busy

        return MergeWatcher(
            github.GitHubSettings(token="test-token"),
            discover=discover,
            post=post,
            store=self.store,
            clock=lambda: self.clock[0],
            transport=httpx.MockTransport(self.gh.handler),
            close_reviewer=close_reviewer,
        )

    async def restart(self) -> None:
        await self.watcher.aclose()
        if self.path is None:
            self.store = StateFile(None)
        self.watcher = self._build()

    async def tick(self, advance: float = merge_watch.POLL_INTERVAL_S) -> None:
        await self.watcher.tick()
        self.clock[0] += advance


@pytest.fixture()
def gh() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture()
async def harness(tmp_path: Path, gh: FakeGitHub, monkeypatch: pytest.MonkeyPatch):
    made = Harness(tmp_path / "ae-merge-watch.json", gh)
    # The GitHub client's shared wait after a failed read runs on the watcher's clock too.
    monkeypatch.setattr(
        github,
        "time",
        SimpleNamespace(monotonic=lambda: made.clock[0], time=lambda: made.clock[0]),
    )
    yield made
    await made.watcher.aclose()


async def test_a_merge_posts_one_note_and_leaves_the_poll_set(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [gh.ok("open", '"e1"'), httpx.Response(304), gh.ok("merged", '"e2"')]
    await harness.tick()  # first read: open, no note
    await harness.tick()  # 304: nothing changed
    assert harness.posted == []
    await harness.tick()  # merged
    assert len(harness.posted) == 1
    session_id, text = harness.posted[0]
    assert session_id == "conv_a"
    assert text == (
        "Merge watcher: PR #196 (Add an Accounts card) merged at 08:00Z as 11c89f51 by "
        f"octocat. {URL} Continue: delete its branch and worktree, then check the deploy."
    )
    assert is_system_continuation(text)
    calls = len(gh.seen)
    for _ in range(5):
        await harness.tick()
    assert len(harness.posted) == 1
    assert len(gh.seen) == calls, "a merged pull request is no longer polled"
    assert harness.watcher.pollable(harness.clock[0]) == []


async def test_a_close_without_merging_says_so(harness: Harness, gh: FakeGitHub) -> None:
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("closed", '"e2"')]
    await harness.tick()
    await harness.tick()
    assert len(harness.posted) == 1
    text = harness.posted[0][1]
    assert text.startswith(
        "Merge watcher: PR #196 (Add an Accounts card) was closed without merging at 08:00Z. "
    )
    assert "merged at" not in text
    assert is_system_continuation(text)


def _look_card() -> str:
    return cards.file_card(
        cards.shared_state(),
        "conv_a",
        kind="look",
        text="Look at the new page?",
        merge_pr={"repo": REPO, "number": 196, "sha": "a" * 40},
    )["id"]


@pytest.fixture()
def cards_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(cards.STATE_FILE_ENV, str(tmp_path / "cards.json"))
    cards.reset_shared()
    yield
    cards.reset_shared()


async def test_a_merge_settles_the_look_card(
    harness: Harness, gh: FakeGitHub, cards_file: None
) -> None:
    card_id = _look_card()
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("merged", '"e2"')]
    await harness.tick()
    assert cards.get_card(cards.shared_state(), card_id)["answered_at"] is None
    await harness.tick()
    card = cards.get_card(cards.shared_state(), card_id)
    assert card["answer"] == "Merged on GitHub at 08:00Z, outside this card; nothing to approve."


async def test_a_close_settles_the_look_card(
    harness: Harness, gh: FakeGitHub, cards_file: None
) -> None:
    card_id = _look_card()
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("closed", '"e2"')]
    await harness.tick()
    await harness.tick()
    card = cards.get_card(cards.shared_state(), card_id)
    assert card["answer"] == "Closed without merging at 08:00Z; nothing to approve."


async def test_a_pull_request_first_seen_merged_long_ago_still_settles_its_look_card(
    harness: Harness, gh: FakeGitHub, cards_file: None
) -> None:
    card_id = _look_card()
    old = _pull("merged", merged_at="2027-01-15T07:00:00Z", closed_at="2027-01-15T07:00:00Z")
    gh.answers = [httpx.Response(200, json=old, headers={"etag": '"e1"'})]
    await harness.tick()
    card = cards.get_card(cards.shared_state(), card_id)
    assert card["answer"] == "Merged on GitHub at 07:00Z, outside this card; nothing to approve."
    assert harness.posted == []


async def test_a_new_head_feeds_the_held_card_and_moves_the_look_card(
    harness: Harness, gh: FakeGitHub, cards_file: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-12-17: a look card kept the head it was filed at and the held card was up to a
    minute old, so a press after a push was refused. The 10 s read now feeds both."""
    monkeypatch.setattr(prs, "_refresh_card_later", lambda *_a: None)
    monkeypatch.setattr(prs, "_noted", {})
    card_id = _look_card()
    new = "b" * 40
    first = _pull(head={"sha": "a" * 40, "ref": "topic"}, mergeable=True)
    moved = _pull(head={"sha": new, "ref": "topic"}, mergeable=True)
    gh.answers = [
        httpx.Response(200, json=first, headers={"etag": '"e1"'}),
        httpx.Response(200, json=moved, headers={"etag": '"e2"'}),
    ]
    await harness.tick()
    settings = github.GitHubSettings(token="test-token")
    assert prs.held_card(settings, REPO, 196)["head_sha"] == "a" * 40
    assert cards.get_card(cards.shared_state(), card_id)["merge_pr"]["sha"] == "a" * 40
    await harness.tick()
    assert prs.held_card(settings, REPO, 196)["head_sha"] == new
    bound = cards.get_card(cards.shared_state(), card_id)["merge_pr"]
    assert (bound["sha"], bound["filed_sha"]) == (new, "a" * 40)


async def test_an_unknown_mergeable_keeps_no_etag_and_the_conflict_keeps_its_start(
    harness: Harness, gh: FakeGitHub
) -> None:
    """Fix round 1, F5: a new head GitHub has not worked out is read in full until it has, so a
    304 cannot hide the conflict it then finds, and that conflict keeps the earlier start."""
    new = "b" * 40
    gh.answers = [
        httpx.Response(
            200, json=_pull(head={"sha": "a" * 40}, mergeable=False), headers={"etag": '"e1"'}
        ),
        httpx.Response(
            200, json=_pull(head={"sha": new}, mergeable=None), headers={"etag": '"e2"'}
        ),
        httpx.Response(
            200, json=_pull(head={"sha": new}, mergeable=False), headers={"etag": '"e3"'}
        ),
    ]
    await harness.tick()
    (key,) = harness.watcher.conflicts
    since = harness.watcher.conflicts[key]["since"]
    assert since is not None
    await harness.tick()
    assert harness.watcher.conflicts[key]["conflict"] is None
    await harness.tick()
    assert gh.seen[1].headers.get("if-none-match") == '"e1"'
    assert "if-none-match" not in gh.seen[2].headers
    held = harness.watcher.conflicts[key]
    assert held["conflict"] is True and held["since"] == since


async def test_a_cards_store_error_does_not_break_the_poll(
    harness: Harness, gh: FakeGitHub, cards_file: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: Any, **kwargs: Any) -> list[str]:
        raise OSError("disk gone")

    monkeypatch.setattr(cards, "settle_look_cards_for", boom)
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("merged", '"e2"')]
    await harness.tick()
    await harness.tick()
    assert len(harness.posted) == 1


async def test_the_304_path_sends_the_etag_and_changes_nothing(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [gh.ok("open", '"e1"'), httpx.Response(304)]
    await harness.tick()
    assert "if-none-match" not in gh.seen[0].headers
    for _ in range(3):
        await harness.tick()
    assert [request.headers.get("if-none-match") for request in gh.seen[1:]] == ['"e1"'] * 3
    record = harness.watcher.records[f"{REPO}#196"]
    assert record.state == "open" and record.etag == '"e1"' and record.errors == 0
    assert harness.posted == []


async def test_a_restart_catches_a_merge_made_while_down_and_never_reposts(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [gh.ok("open", '"e1"')]
    await harness.tick()
    assert harness.watcher.records[f"{REPO}#196"].state == "open"
    # The server goes down; the merge lands an hour later; the scan is slow to answer.
    harness.clock[0] += 3600
    harness.tracked = None
    gh.answers = [gh.ok("merged", '"e2"')]
    await harness.restart()
    await harness.tick()
    assert len(harness.posted) == 1 and "merged at 08:00Z" in harness.posted[0][1]
    assert gh.seen[-1].headers.get("if-none-match") == '"e1"', "the ETag survives a restart"
    # Another restart after the note went out: no second note, no poll.
    calls = len(gh.seen)
    await harness.restart()
    for _ in range(3):
        await harness.tick()
    assert len(harness.posted) == 1
    assert len(gh.seen) == calls


async def test_a_note_written_before_a_crash_is_delivered_after_it(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("merged", '"e2"')]
    await harness.tick()
    harness.outcomes = ["retry"]
    await harness.tick()  # merged; the session's host is offline
    assert len(harness.posted) == 1
    await harness.restart()
    harness.clock[0] += 60
    await harness.tick()
    assert len(harness.posted) == 2, "the undelivered note is tried again after the restart"
    await harness.tick()
    assert len(harness.posted) == 2


async def test_a_pull_request_first_seen_merged_long_ago_stays_quiet(
    harness: Harness, gh: FakeGitHub
) -> None:
    harness.clock[0] = NOW + merge_watch.FIRST_SIGHT_WINDOW_S + 60
    gh.answers = [gh.ok("merged", '"e1"')]
    await harness.tick()
    assert harness.posted == []
    assert harness.watcher.records[f"{REPO}#196"].state == "merged"


async def test_a_merge_before_the_first_scan_listed_it_is_still_announced(
    harness: Harness, gh: FakeGitHub
) -> None:
    harness.clock[0] = NOW + 120
    gh.answers = [gh.ok("merged", '"e1"')]
    await harness.tick()
    assert len(harness.posted) == 1


@pytest.mark.parametrize(
    ("answer", "wait"),
    [
        (
            httpx.Response(
                403,
                json={"message": "API rate limit exceeded"},
                headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW) + 300)},
            ),
            300,
        ),
        (httpx.Response(429, headers={"retry-after": "45"}), 45),
        (httpx.Response(429), merge_watch.RATE_LIMIT_DEFAULT_S),
    ],
)
async def test_a_rate_limit_pauses_every_poll(
    harness: Harness, gh: FakeGitHub, answer: httpx.Response, wait: float
) -> None:
    gh.answers = [answer, gh.ok("open", '"e1"')]
    await harness.tick(advance=0)
    assert max(harness.watcher.paused.values()) == NOW + wait
    calls = len(gh.seen)
    harness.clock[0] = NOW + wait - 1
    await harness.tick(advance=0)
    assert len(gh.seen) == calls, "no GitHub call while paused"
    harness.clock[0] = NOW + wait
    await harness.tick(advance=0)
    assert len(gh.seen) == calls + 1
    assert harness.watcher.records[f"{REPO}#196"].state == "open"


async def test_repeated_rate_limits_without_headers_double_the_pause(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [httpx.Response(429)]
    await harness.tick(advance=0)
    first = max(harness.watcher.paused.values()) - harness.clock[0]
    harness.clock[0] = max(harness.watcher.paused.values())
    await harness.tick(advance=0)
    assert max(harness.watcher.paused.values()) - harness.clock[0] == 2 * first


async def test_an_ordinary_failure_backs_off_that_pull_request_only(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [httpx.Response(404, json={"message": "Not Found"}), gh.ok("open", '"e1"')]
    await harness.tick(advance=0)
    record = harness.watcher.records[f"{REPO}#196"]
    assert record.errors == 1 and record.next_poll == NOW + 20
    assert harness.watcher.paused == {}
    await harness.tick(advance=0)
    assert len(gh.seen) == 1
    # The watcher is due again, but the client asks no reader's failed read again for a minute.
    harness.clock[0] = NOW + 20
    await harness.tick(advance=0)
    assert len(gh.seen) == 1 and record.next_poll == NOW + 60
    harness.clock[0] = NOW + 60
    await harness.tick(advance=0)
    assert len(gh.seen) == 2
    assert record.state == "open" and record.errors == 0


async def test_a_renamed_repository_is_watched_under_its_new_name(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The merge is still announced, and nothing read under the new name reaches Git mode's
    gate for the old one, before or after a restart with the old name in the file."""
    asked: list[str] = []
    state = ["open"]

    def moved(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        if request.url.path == f"/repos/{REPO}/pulls/196":
            there = "https://api.github.com/repositories/77/pulls/196"
            return httpx.Response(301, headers={"location": there}, json={"message": "Moved"})
        if request.url.path == "/repositories/77":
            return httpx.Response(200, json={"full_name": "octo/renamed"})
        assert request.url.path == "/repos/octo/renamed/pulls/196"
        return harness.gh.ok(state[0], f'"{state[0]}"')

    gated: list[Any] = []

    async def observed(*args: Any) -> None:
        gated.append(args)

    monkeypatch.setattr(harness.gh, "handler", moved)
    monkeypatch.setattr(merge_watch, "_observe_git_mode", observed)
    await harness.restart()
    for _ in range(5):
        await harness.tick()
    assert harness.watcher.records[f"{REPO}#196"].state == "open"
    assert asked.count(f"/repos/{REPO}/pulls/196") == 1
    assert asked.count("/repositories/77") == 1
    github.reset_read_memory()
    await harness.restart()
    asked.clear()
    state[0] = "merged"
    await harness.tick()
    assert asked == [
        f"/repos/{REPO}/pulls/196",
        "/repositories/77",
        "/repos/octo/renamed/pulls/196",
    ]
    assert [session for session, _ in harness.posted] == ["conv_a"]
    assert gated == [] and prs.noted_head(REPO, 196) is None


async def test_every_session_that_tracks_it_is_told(harness: Harness, gh: FakeGitHub) -> None:
    harness.tracked = {URL: ["conv_b", "conv_a"]}
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("merged", '"e2"')]
    await harness.tick()
    await harness.tick()
    assert sorted(session for session, _ in harness.posted) == ["conv_a", "conv_b"]


async def test_a_refused_note_is_dropped_and_a_failing_one_given_up(
    harness: Harness, gh: FakeGitHub
) -> None:
    harness.tracked = {URL: ["conv_a", "conv_b"]}
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("merged", '"e2"')]
    harness.outcomes = ["drop", *["retry"] * merge_watch.MAX_POST_ATTEMPTS]
    await harness.tick()
    for _ in range(merge_watch.MAX_POST_ATTEMPTS + 2):
        await harness.tick(advance=merge_watch.MAX_POST_BACKOFF_S)
    assert [session for session, _ in harness.posted].count("conv_a") == 1
    assert [session for session, _ in harness.posted].count("conv_b") == (
        merge_watch.MAX_POST_ATTEMPTS
    )
    assert harness.watcher.records[f"{REPO}#196"].pending == {}


def test_the_state_file_round_trips_and_survives_garbage(tmp_path: Path) -> None:
    path = tmp_path / "watch.json"
    store = StateFile(path)
    record = Watched(repo=REPO, number=196, url=URL, state="open", etag='"e1"')
    store.save({record.key: record})
    assert store.load() == {record.key: record}
    path.write_text("{not json", encoding="utf-8")
    assert store.load() == {}
    path.write_text('{"prs": {"x": {"repo": 1}, "y": {"state": "bogus"}}}', encoding="utf-8")
    assert store.load() == {}


def test_the_state_path_and_the_switch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(merge_watch, "DATA_DIR", tmp_path / "missing")
    assert merge_watch.state_path({}) is None
    monkeypatch.setattr(merge_watch, "DATA_DIR", tmp_path)
    assert merge_watch.state_path({}) == tmp_path / "ae-merge-watch.json"
    assert merge_watch.state_path({"AE_MERGE_WATCH_FILE": "/x/y.json"}) == Path("/x/y.json")
    assert merge_watch.enabled({}) is True
    assert merge_watch.enabled({"AE_MERGE_WATCH": "0"}) is False


async def test_start_stays_off_without_a_token_or_when_switched_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AE_MERGE_WATCH", "0")
    monkeypatch.setenv("AE_GITHUB_TOKEN", "test-token")
    assert merge_watch.start(object()) is None  # type: ignore[arg-type]
    monkeypatch.setenv("AE_MERGE_WATCH", "1")
    monkeypatch.delenv("AE_GITHUB_TOKEN")
    assert merge_watch.start(object()) is None  # type: ignore[arg-type]


class _Provider:
    def __init__(self, source: str, mint: Callable[[str, int], str | None]) -> None:
        self.source = source
        self.mint = mint

    def mint_runner_token(self, user_id: str, ttl_seconds: int) -> str | None:
        return self.mint(user_id, ttl_seconds)


async def test_the_owner_identity_per_auth_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    import omnigent.server.auth as upstream_auth

    identity = merge_watch.OwnerIdentity()
    owners = {"conv_a": "owner@example.com"}
    monkeypatch.setattr(identity, "owner", owners.get)
    provider = _Provider("oidc", lambda user, ttl: f"jwt-for-{user}-{ttl}")
    monkeypatch.setattr(auth, "provider", lambda: provider)
    monkeypatch.setattr(upstream_auth, "auth_mode", lambda p: p.source)
    assert await identity.headers("conv_a") == {
        "authorization": f"Bearer jwt-for-owner@example.com-{merge_watch.TOKEN_TTL_S}"
    }
    assert await identity.headers("conv_none") is None
    provider.mint = lambda user, ttl: None
    assert await identity.headers("conv_a") is None
    provider.source = "header"
    monkeypatch.setattr(upstream_auth, "resolve_auth_header", lambda: "X-Forwarded-Email")
    monkeypatch.setattr(upstream_auth, "authentication_requires_identity", lambda p: True)
    assert await identity.headers("conv_a") == {"X-Forwarded-Email": "owner@example.com"}
    assert await identity.headers("conv_none") is None
    monkeypatch.setattr(upstream_auth, "authentication_requires_identity", lambda p: False)
    assert await identity.headers("conv_none") == {}
    provider.source = "none"
    assert await identity.headers("conv_none") == {}
    provider.source = "custom"
    assert await identity.headers("conv_a") is None


async def test_headers_for_user_takes_the_given_user_per_auth_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import omnigent.server.auth as upstream_auth

    identity = merge_watch.OwnerIdentity()

    def no_owner_lookup(_session_id: str) -> str:
        raise AssertionError("headers_for_user must not look up an owner")

    monkeypatch.setattr(identity, "owner", no_owner_lookup)
    provider = _Provider("oidc", lambda user, ttl: f"jwt-for-{user}-{ttl}")
    monkeypatch.setattr(auth, "provider", lambda: provider)
    monkeypatch.setattr(upstream_auth, "auth_mode", lambda p: p.source)
    assert await identity.headers_for_user("row@example.com") == {
        "authorization": f"Bearer jwt-for-row@example.com-{merge_watch.TOKEN_TTL_S}"
    }
    assert await identity.headers_for_user(None) is None  # never a token for a default user
    provider.source = "header"
    monkeypatch.setattr(upstream_auth, "resolve_auth_header", lambda: "X-Forwarded-Email")
    monkeypatch.setattr(upstream_auth, "authentication_requires_identity", lambda p: False)
    assert await identity.headers_for_user("row@example.com") == {
        "X-Forwarded-Email": "row@example.com"
    }
    assert await identity.headers_for_user(None) == {}
    provider.source = "none"
    assert await identity.headers_for_user("row@example.com") == {}
    assert await identity.headers_for_user(None) == {}


async def test_the_note_reaches_the_events_route_as_the_owner(
    client: httpx.AsyncClient, app: Any, ae_permissions: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The live path on the AE app: the owner grant from the permission store, then
    # the in-process POST /v1/sessions/{id}/events with the owner's header. The
    # test server has no runner, so the route answers 503 after auth passed (a
    # retry); as someone else the same post is refused and dropped.
    from tests.server.helpers import create_test_session

    client.headers.update({"X-Forwarded-Email": "owner@example.com"})
    sid = (await create_test_session(client, title="Ship the card"))["id"]
    del client.headers["X-Forwarded-Email"]
    identity = merge_watch.OwnerIdentity()
    assert identity.owner(sid) == "owner@example.com"
    note = "Merge watcher: PR #196 (Add an Accounts card) merged at 08:00Z as 11c89f51."
    assert await merge_watch.post_live(app, identity, sid, note) == "retry"
    monkeypatch.setattr(identity, "owner", lambda _sid: "member@example.com")
    assert await merge_watch.post_live(app, identity, sid, note) == "drop"
    monkeypatch.setattr(identity, "owner", lambda _sid: None)
    assert await merge_watch.post_live(app, identity, sid, note) == "drop"


async def test_the_app_lifespan_starts_and_stops_the_watcher(
    app: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Mounted through DEBUG_ROUTERS: FastAPI merges the router's lifespan into the app's.
    import asyncio

    monkeypatch.setenv("AE_MERGE_WATCH", "1")
    monkeypatch.setenv("AE_GITHUB_TOKEN", "test-token")
    monkeypatch.setattr(merge_watch, "state_path", lambda: None)
    events: list[str] = []

    async def run(self: MergeWatcher) -> None:
        events.append("started")
        try:
            await asyncio.Event().wait()
        finally:
            events.append("stopped")

    monkeypatch.setattr(MergeWatcher, "run", run)
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0)
        assert events == ["started"]
    assert events == ["started", "stopped"]


async def test_a_session_that_attaches_after_the_merge_is_told_once(
    harness: Harness, gh: FakeGitHub
) -> None:
    # Codex review, 2026-10-21: a second session attached between two scans.
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("merged", '"e2"')]
    await harness.tick()
    await harness.tick()
    assert [sid for sid, _ in harness.posted] == ["conv_a"]
    harness.tracked = {URL: ["conv_a", "conv_b"]}
    harness.clock[0] += merge_watch.DISCOVERY_INTERVAL_S
    await harness.tick()
    harness.clock[0] += merge_watch.DISCOVERY_INTERVAL_S
    await harness.tick()
    assert [sid for sid, _ in harness.posted] == ["conv_a", "conv_b"]


async def test_a_session_the_scan_could_not_read_keeps_its_place(
    harness: Harness, gh: FakeGitHub
) -> None:
    # Review, 2026-10-21: a host offline at the last scan must not cost its session the note.
    harness.tracked = {URL: ["conv_a", "conv_b"]}
    gh.answers = [gh.ok("open", '"e1"')]
    await harness.tick()
    assert harness.asked_for[0] == set()
    harness.tracked, harness.unread = {URL: ["conv_b"]}, {"conv_a"}
    harness.clock[0] += merge_watch.DISCOVERY_INTERVAL_S
    await harness.tick()
    assert harness.asked_for[-1] == {"conv_a", "conv_b"}, "watched sessions are always read"
    assert harness.watcher.records[f"{REPO}#196"].sessions == ["conv_a", "conv_b"]


async def test_a_closed_then_reopened_pull_request_is_announced_when_it_merges(
    harness: Harness, gh: FakeGitHub
) -> None:
    # Review, 2026-10-21: closing and reopening to rerun CI.
    gh.answers = [
        gh.ok("open", '"e1"'),
        gh.ok("closed", '"e2"'),
        httpx.Response(304),
        gh.ok("open", '"e3"'),
        gh.ok("merged", '"e4"'),
    ]
    for _ in range(5):
        await harness.tick()
    notes = [text for _, text in harness.posted]
    assert len(notes) == 2
    assert "closed without merging" in notes[0] and "merged at" in notes[1]


async def test_a_post_that_hangs_is_given_up_without_a_second_try(
    harness: Harness, gh: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Review, 2026-10-21: a post held on an approval must not stall the loop or repeat.
    import asyncio

    monkeypatch.setattr(merge_watch, "POST_TIMEOUT_S", 0.05)
    calls: list[str] = []

    async def hang(session_id: str, text: str) -> merge_watch.PostOutcome:
        calls.append(session_id)
        await asyncio.sleep(10)
        return "posted"

    harness.watcher._post = hang  # type: ignore[method-assign]
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("merged", '"e2"')]
    await harness.tick()
    await harness.tick()
    await harness.tick()
    assert calls == ["conv_a"]
    assert harness.watcher.records[f"{REPO}#196"].pending == {}


class _FixedIdentity(merge_watch.OwnerIdentity):
    async def headers(self, session_id: str) -> dict[str, str] | None:
        return {"x-test": "owner"}


def _fake_call(
    monkeypatch: pytest.MonkeyPatch,
    *,
    get: httpx.Response | Exception,
    post: httpx.Response | None = None,
) -> list[str]:
    calls: list[str] = []

    async def fake(app: Any, method: str, path: str, headers: Any, body: Any = None):
        calls.append(method)
        if method == "GET":
            if isinstance(get, Exception):
                raise get
            return get
        return post or httpx.Response(200)

    monkeypatch.setattr(merge_watch, "_call", fake)
    return calls


async def _post() -> str:
    return await merge_watch.post_live(None, _FixedIdentity(), "conv_a", "note")  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def no_master_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    """post_live asks the master chat store; an empty in-memory one keeps it off disk."""
    from ae_omni_policies import master_chat

    empty = master_chat.MasterChatStore(None)
    monkeypatch.setattr(master_chat, "store", lambda: empty)


@pytest.fixture
def outside_container(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(merge_watch, "_in_container", lambda: False)


async def test_a_note_a_policy_refused_is_dropped_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    denied = httpx.Response(200, json={"queued": False, "denied": True, "reason": "Slots full"})
    _fake_call(monkeypatch, get=httpx.Response(200, json={}), post=denied)
    assert await _post() == "drop"


async def test_a_deleted_worktree_is_dropped_outside_a_container(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outside_container: None
) -> None:
    for gone in (tmp_path / "gone" / "inner", tmp_path / "gone"):
        calls = _fake_call(monkeypatch, get=httpx.Response(200, json={"workspace": str(gone)}))
        assert await _post() == "drop"
        assert calls == ["GET"]


async def test_a_file_in_place_of_the_workspace_is_dropped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outside_container: None
) -> None:
    file = tmp_path / "file"
    file.write_text("x")
    _fake_call(monkeypatch, get=httpx.Response(200, json={"workspace": str(file)}))
    assert await _post() == "drop"


async def test_a_missing_host_path_posts_inside_a_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(merge_watch, "_in_container", lambda: True)
    calls = _fake_call(monkeypatch, get=httpx.Response(200, json={"workspace": "/home/u/x"}))
    assert await _post() == "posted"
    assert calls == ["GET", "POST"]


@pytest.mark.parametrize("workspace", ["relative/dir", "C:\\Users\\x"])
async def test_a_path_that_is_not_absolute_posix_posts(
    monkeypatch: pytest.MonkeyPatch, outside_container: None, workspace: str
) -> None:
    calls = _fake_call(monkeypatch, get=httpx.Response(200, json={"workspace": workspace}))
    assert await _post() == "posted"
    assert calls == ["GET", "POST"]


async def test_a_stat_permission_error_posts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outside_container: None
) -> None:
    def deny(path: str) -> None:
        raise PermissionError(path)

    monkeypatch.setattr(merge_watch.os, "stat", deny)
    calls = _fake_call(monkeypatch, get=httpx.Response(200, json={"workspace": str(tmp_path)}))
    assert await _post() == "posted"
    assert calls == ["GET", "POST"]


async def test_a_gone_workspace_is_dropped_without_a_post(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outside_container: None
) -> None:
    gone = httpx.Response(200, json={"workspace": str(tmp_path / "deleted-worktree")})
    calls = _fake_call(monkeypatch, get=gone)
    assert await _post() == "drop"
    assert calls == ["GET"]


async def test_an_existing_workspace_still_posts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _fake_call(monkeypatch, get=httpx.Response(200, json={"workspace": str(tmp_path)}))
    assert await _post() == "posted"
    assert calls == ["GET", "POST"]


@pytest.mark.parametrize(
    "get",
    [
        httpx.ConnectError("down"),
        httpx.Response(500),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"workspace": ""}),
    ],
)
async def test_an_unknown_workspace_still_posts(
    monkeypatch: pytest.MonkeyPatch, get: httpx.Response | Exception
) -> None:
    calls = _fake_call(monkeypatch, get=get)
    assert await _post() == "posted"
    assert calls == ["GET", "POST"]


async def test_a_workspace_missing_refusal_is_dropped_not_retried(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    body = {"error": {"code": "WORKSPACE_MISSING", "message": "The workspace no longer exists"}}
    _fake_call(
        monkeypatch,
        get=httpx.Response(200, json={"workspace": str(tmp_path)}),
        post=httpx.Response(409, json=body),
    )
    assert await _post() == "drop"


@pytest.mark.parametrize(
    "session",
    [
        {"archived": True, "workspace": "/home/u/x", "labels": {}},
        {"archived": False, "labels": {"ae.role": "reviewer", "ae.status": "reference"}},
        {"archived": False, "labels": {"ae.role": "helper"}},
        {"archived": False, "labels": {"ae.orch": "654398e2785d482aaca4b4732d238804"}},
        {"archived": False, "labels": {}, "parent_session_id": "conv_parent"},
        {
            "archived": False,
            "labels": {"ae.role": "builder", "ae.orch": "conv_lead", "ae.status": "reference"},
        },
    ],
)
async def test_an_archived_or_finished_helper_chat_is_not_woken_in_a_container(
    monkeypatch: pytest.MonkeyPatch, session: dict[str, Any]
) -> None:
    # The container cannot see the host's disk, so the workspace check is off there; waking
    # such a chat relaunches its runner in a deleted worktree and fails it.
    monkeypatch.setattr(merge_watch, "_in_container", lambda: True)
    calls = _fake_call(monkeypatch, get=httpx.Response(200, json=session))
    assert await _post() == "drop"
    assert calls == ["GET"]


@pytest.mark.parametrize("role", ["lead", "planner", "builder"])
async def test_a_lead_planner_or_builder_chat_still_gets_the_note(
    monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    monkeypatch.setattr(merge_watch, "_in_container", lambda: True)
    session = {"archived": False, "workspace": "/home/u/x", "labels": {"ae.role": role}}
    calls = _fake_call(monkeypatch, get=httpx.Response(200, json=session))
    assert await _post() == "posted"
    assert calls == ["GET", "POST"]


@pytest.mark.parametrize(
    "session",
    [
        {"archived": False, "labels": {"ae.orch": "1"}},
        {"archived": False, "labels": {}},
        {"archived": False, "labels": {"ae.role": "builder", "ae.orch": "conv_lead"}},
        {"archived": False, "labels": {"ae.role": "lead", "ae.status": "reference"}},
    ],
)
async def test_a_top_level_or_builder_chat_without_a_finished_role_gets_the_note(
    monkeypatch: pytest.MonkeyPatch, session: dict[str, Any]
) -> None:
    monkeypatch.setattr(merge_watch, "_in_container", lambda: True)
    calls = _fake_call(monkeypatch, get=httpx.Response(200, json=session))
    assert await _post() == "posted"
    assert calls == ["GET", "POST"]


async def test_a_dropped_note_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    # A drop ends the note for that session: _deliver records it as notified, never retries.
    monkeypatch.setattr(merge_watch, "_in_container", lambda: True)
    _fake_call(monkeypatch, get=httpx.Response(200, json={"archived": True, "labels": {}}))
    assert await _post() == "drop"


async def test_an_unreadable_session_still_gets_the_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _fake_call(monkeypatch, get=httpx.Response(500))
    assert await _post() == "posted"
    assert calls == ["GET", "POST"]


@pytest.mark.parametrize("mode", ["off", "ask"])
async def test_a_master_chat_set_to_off_is_never_posted_to(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Merge notes, child prompt wakes and child reports all post through post_live."""
    from ae_omni_policies import master_chat

    mine = master_chat.MasterChatStore(None)
    mine.set(master_chat.SINGLE_USER_KEY, "conv_a")
    mine.set_mode(master_chat.SINGLE_USER_KEY, mode)
    monkeypatch.setattr(master_chat, "store", lambda: mine)
    calls = _fake_call(monkeypatch, get=httpx.Response(200, json={}))
    if mode == "off":
        assert await _post() == "drop" and calls == []
    else:
        assert await _post() == "posted" and "POST" in calls


# ── reviewer chats close once their pull request merged (2026-12-31) ───────


SCAN = merge_watch.DISCOVERY_INTERVAL_S


async def _merge(harness: Harness, gh: FakeGitHub) -> None:
    """Open, then merged; the scan that ran is older than the merge."""
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("merged", '"e2"')]
    await harness.tick()
    await harness.tick()
    assert harness.watcher.records[f"{REPO}#196"].state == "merged"


def _other_open(harness: Harness, *sessions: str) -> Watched:
    other = Watched(repo=REPO, number=7, url=URL, state="open", sessions=list(sessions))
    other.seen_at = harness.clock[0]
    other.next_poll = harness.clock[0] + 1e6  # this fake answers for 196 only
    harness.watcher.records[other.key] = other
    return other


async def test_a_merge_closes_its_reviewers_once_after_a_fresh_scan(
    harness: Harness, gh: FakeGitHub
) -> None:
    harness.tracked = {URL: ["conv_a", "conv_r"]}
    await _merge(harness, gh)
    await harness.tick(SCAN)
    assert harness.close_tries == [], "the last scan is older than the merge"
    await harness.tick()
    assert harness.close_tries == ["conv_a", "conv_r"]
    assert harness.watcher.closing == {}
    await harness.restart()
    for _ in range(3):
        await harness.tick(SCAN)
    assert harness.close_tries == ["conv_a", "conv_r"], "one reopened later stays open"


async def test_a_pull_request_taken_on_just_before_the_merge_keeps_the_reviewer(
    harness: Harness, gh: FakeGitHub
) -> None:
    await _merge(harness, gh)
    _other_open(harness, "conv_a")  # what the scan after the merge finds
    await harness.tick(SCAN)
    await harness.tick()
    assert harness.close_tries == [] and harness.watcher.closing


async def test_a_reviewer_listed_only_after_the_merge_is_closed_too(
    harness: Harness, gh: FakeGitHub
) -> None:
    await _merge(harness, gh)
    harness.tracked = {URL: ["conv_a", "conv_late"]}
    await harness.tick(SCAN)
    await harness.tick()
    assert harness.close_tries == ["conv_a", "conv_late"]


async def test_a_close_without_merging_leaves_the_reviewers(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [gh.ok("open", '"e1"'), gh.ok("closed", '"e2"')]
    for _ in range(4):
        await harness.tick(SCAN)
    assert harness.close_tries == [] and harness.watcher.closing == {}


async def test_a_busy_reviewer_is_tried_again_each_minute_and_over_a_restart(
    harness: Harness, gh: FakeGitHub
) -> None:
    harness.tracked = {URL: ["conv_a", "conv_r"]}
    harness.busy = {"conv_a"}
    await _merge(harness, gh)
    await harness.tick(SCAN)
    await harness.tick()
    await harness.tick()
    assert harness.close_tries == ["conv_a", "conv_r"], "not on every ten-second pass"
    assert [row["sessions"] for row in harness.store.load_closing().values()] == [["conv_a"]]
    await harness.restart()
    harness.busy = set()
    await harness.tick()
    assert harness.close_tries == ["conv_a", "conv_r", "conv_a"]
    assert harness.store.load_closing() == {}


async def test_a_hanging_close_is_cut_off_and_the_others_are_saved(
    harness: Harness, gh: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness.tracked = {URL: ["conv_a", "conv_b", "conv_r"]}
    await _merge(harness, gh)
    saved: list[Any] = []

    async def close(session_id: str, still_open: bool) -> bool:
        if session_id == "conv_r":
            return True
        await asyncio.sleep(0.02)
        saved.append(harness.store.load_closing()[f"{REPO}#196"]["sessions"])
        await asyncio.sleep(30)
        return True

    monkeypatch.setattr(merge_watch, "CLOSE_TIMEOUT_S", 0.2)
    harness.watcher._close_reviewer = close
    harness.clock[0] += SCAN
    began = time.monotonic()
    await harness.tick()
    assert time.monotonic() - began < 5, "side by side, not one timeout after the other"
    assert saved == [["conv_a", "conv_b"]] * 2, "written before the batch ended"


async def test_a_reviewer_that_never_settles_is_given_up_without_a_last_try(
    harness: Harness, gh: FakeGitHub
) -> None:
    harness.busy = {"conv_a"}
    await _merge(harness, gh)
    await harness.tick(SCAN)
    await harness.tick(merge_watch.PRUNE_SETTLED_S + 1)
    assert harness.close_tries == ["conv_a"]
    harness.busy = set()
    await harness.tick()
    assert harness.close_tries == ["conv_a"] and harness.watcher.closing == {}


async def test_a_reviewer_of_another_open_pull_request_waits(
    harness: Harness, gh: FakeGitHub
) -> None:
    await _merge(harness, gh)
    other = _other_open(harness, "conv_a")
    await harness.tick(SCAN)
    await harness.tick(SCAN)
    assert harness.close_tries == []
    other.state = "closed"
    await harness.tick()
    assert harness.close_tries == ["conv_a"]


async def test_one_that_closed_itself_leaves_the_list_while_the_other_is_open(
    harness: Harness, gh: FakeGitHub
) -> None:
    await _merge(harness, gh)
    other = _other_open(harness, "conv_a")
    harness.already_closed = {"conv_a"}
    await harness.tick(SCAN)
    await harness.tick(SCAN)
    harness.already_closed = set()  # its owner reopens it
    other.state = "closed"
    await harness.tick(SCAN)
    assert harness.close_tries == []


async def test_one_closed_and_reopened_before_the_fresh_scan_stays_open(
    harness: Harness, gh: FakeGitHub
) -> None:
    harness.already_closed = {"conv_a"}
    harness.watcher._next_close = harness.clock[0] + 1e6  # a pass for another one just ran
    await _merge(harness, gh)  # looked at right away, never closed on the older scan
    harness.already_closed = set()  # its owner reopens it
    await harness.tick(SCAN)
    await harness.tick(SCAN)
    assert harness.close_tries == [] and harness.watcher.closing == {}


def _row(sid: str, title: str | None, **held: str) -> SimpleNamespace:
    base = {"ae.role": "reviewer", "ae.orch": "conv_lead", "ae.repo": "Octo/Repo"}
    return SimpleNamespace(id=sid, title=title, labels=base | held)


def test_a_reviewer_that_tracks_nothing_is_found_by_its_title() -> None:
    found = {URL: ["conv_lead", "r_both"]}
    rows = [
        _row("r_both", "Review PR 196 round 1"),
        _row("r_title", "Review PR #196, round 1: security"),
        _row("r_wrong", "Review PR 7"),  # no chat tracks it: nothing new is watched
        _row("r_none", "Review the docs"),
        _row("r_untitled", None),
        _row("r_badrepo", "Review PR 7", **{"ae.repo": f"{REPO}/pull/196?x"}),
        _row("builder", "Builder: PR 196", **{"ae.role": "builder"}),
        SimpleNamespace(
            id="r_norepo", title="PR 196", labels={"ae.role": "reviewer", "ae.orch": "conv_lead"}
        ),
        SimpleNamespace(
            id="r_top", title="PR 196", labels={"ae.role": "reviewer", "ae.repo": REPO}
        ),
    ]
    merge_watch._add_titled_reviewers(found, rows)
    assert found == {URL: ["conv_lead", "r_both", "r_title"]}


@pytest.mark.parametrize(
    ("title", "named"),
    [
        ("Review PR 7 round 8", {7}),
        ("Review 8: PR 7 drops in two bar patterns", {7}),
        ("re-review pr7", {7}),
        ("Review PRs 7, 8 and 9", {7, 8, 9}),
        ("Review PR 7 and #8", {7, 8}),
        ("Review PR #7/#8", {7, 8}),
        ("Review PR 7 & pr 8", {7, 8}),
        ("Review PR 7 with PR 8", {7, 8}),
        (f"Review https://github.com/{REPO}/pull/9", {9}),
        ("Review follow-up to PR 7", set()),
        ("Review PR 8 after PR #7", {8}),
    ],
)
def test_the_pull_requests_a_title_names(title: str, named: set[int]) -> None:
    found: dict[str, list[str]] = {f"https://github.com/{REPO}/pull/{n}": [] for n in (7, 8, 9)}
    merge_watch._add_titled_reviewers(found, [_row("r", title)])
    assert {int(url.rsplit("/", 1)[1]) for url, ids in found.items() if ids} == named


async def _close_live(
    monkeypatch: pytest.MonkeyPatch,
    *,
    held: dict[str, str],
    live: str = "idle",
    answer: int = 200,
    still_open: bool = False,
    identity: merge_watch.OwnerIdentity | None = None,
    **extra: Any,
) -> tuple[bool, list[Any]]:
    import omnigent.runtime

    from ae_omni_policies import retention

    fields = {"id": "conv_r", "archived": False, "labels": held, "pending_elicitation_count": 0}
    conv = SimpleNamespace(**(fields | extra))
    store = SimpleNamespace(get_conversation=lambda _id: conv)
    monkeypatch.setattr(omnigent.runtime, "get_conversation_store", lambda: store)

    async def state(_store: Any, _conv: Any) -> str:
        return live

    calls: list[Any] = []

    async def fake(app: Any, method: str, path: str, headers: Any, body: Any = None):
        calls.append((method, path, headers.get("x-test"), body))
        return httpx.Response(answer)

    monkeypatch.setattr(retention, "live_state", state)
    monkeypatch.setattr(merge_watch, "_call", fake)
    done = await merge_watch.close_reviewer_live(
        None,  # type: ignore[arg-type]
        identity or _FixedIdentity(),
        "conv_r",
        still_open,
    )
    return done, calls


class _NoOwner(merge_watch.OwnerIdentity):
    """The owner lookup failed, as it does while the permission store is locked."""

    async def headers(self, session_id: str) -> dict[str, str] | None:
        return None


REVIEWER = {"ae.role": "reviewer", "ae.orch": "conv_lead", "ae.status": "review"}


async def test_a_finished_reviewer_is_set_to_reference_as_its_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    done, calls = await _close_live(monkeypatch, held=REVIEWER)
    assert done
    body = {"labels": {"ae.status": "reference"}}
    assert calls == [("PATCH", "/v1/sessions/conv_r", "owner", body)]


@pytest.mark.parametrize(
    ("held", "extra"),
    [
        (REVIEWER | {"ae.role": "builder"}, {}),
        (REVIEWER | {"ae.role": "lead"}, {}),
        ({"ae.orch": "conv_lead"}, {}),
        ({"ae.role": "reviewer", "ae.status": "review"}, {}),  # top level: the owner's own chat
        (REVIEWER | {"ae.status": "parked"}, {}),
        (REVIEWER | {"ae.status": "reference"}, {}),
        (REVIEWER, {"archived": True}),
    ],
)
async def test_every_other_chat_is_left_alone_for_good(
    monkeypatch: pytest.MonkeyPatch, held: dict[str, str], extra: dict[str, Any]
) -> None:
    assert await _close_live(monkeypatch, held=held, **extra) == (True, [])
    assert await _close_live(monkeypatch, held=held, still_open=True, **extra) == (True, [])


@pytest.mark.parametrize(
    ("held", "live", "extra"),
    [
        (REVIEWER, "running", {}),
        (REVIEWER | {"ae.gate": "open"}, "idle", {}),
        (REVIEWER | {"ae.status": "blocked"}, "idle", {}),
        (REVIEWER, "idle", {"still_open": True}),
        (REVIEWER, "idle", {"identity": _NoOwner()}),
        (REVIEWER, "idle", {"pending_elicitation_count": 1}),
    ],
)
async def test_a_reviewer_with_something_outstanding_is_looked_at_again(
    monkeypatch: pytest.MonkeyPatch, held: dict[str, str], live: str, extra: dict[str, Any]
) -> None:
    assert await _close_live(monkeypatch, held=held, live=live, **extra) == (False, [])


@pytest.mark.parametrize(("answer", "settled"), [(503, False), (429, False), (403, True)])
async def test_a_failing_close_is_tried_again_and_a_refused_one_is_not(
    monkeypatch: pytest.MonkeyPatch, answer: int, settled: bool
) -> None:
    done, calls = await _close_live(monkeypatch, held=REVIEWER, answer=answer)
    assert done is settled and len(calls) == 1
