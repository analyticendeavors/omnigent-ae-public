"""github_reader.py: the server's reads ask as the GitHub App, its writes never do.

GitHub is one ``httpx.MockTransport`` that serves the App's token calls and the repositories and
records which account asked; the clock is moved by hand; the RSA key is made for the run. Names
and tokens are made up. Added 2026-12-23.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import re
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from ae_omni_policies import (
    git_mode,
    git_mode_created,
    git_mode_pulls,
    git_mode_scan,
    github,
    github_app,
    github_budget,
    github_reader,
    key_health,
    merge_watch,
    prs,
    router,
)

NOW = 1_800_000_000.0
BOT = "bot-token-made-up"
OWN, OTHER, AWAY = "example-org/app", "second-org/site", "stranger/tool"
SHA = "a" * 40
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = _KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.TraditionalOpenSSL,
    serialization.NoEncryption(),
).decode()


class Fake:
    """GitHub: the App is installed on two of the three owners."""

    def __init__(self, clock: list[float]) -> None:
        self.clock = clock
        self.installs = {"example-org": 77, "second-org": 88}
        self.minted: list[int] = []
        self.mint_status = 201
        #: (account, method, path, If-None-Match) of every call but the App's own setup.
        self.calls: list[tuple[str, str, str, str | None]] = []
        self.setup: list[str] = []
        self.versions: Counter[str] = Counter()
        #: What an account is answered instead of a 200, by (account, path pattern).
        self.instead: dict[tuple[str, str], Callable[[], httpx.Response]] = {}
        #: Calls GitHub counts: every answer but a 304.
        self.used: Counter[str] = Counter()
        #: Whether an ETag outlives the App token it was got with; ``False`` is the worst case.
        self.etag_survives = True

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        path = request.url.path
        if path.startswith("/users/"):
            self.setup.append(path)
            found = self.installs.get(path.split("/")[2])
            return httpx.Response(200 if found else 404, json={"id": found} if found else {})
        if path.startswith("/app/installations/"):
            self.setup.append(path)
            if self.mint_status != 201:
                return httpx.Response(self.mint_status, json={})
            self.minted.append(int(path.split("/")[3]))
            ends = datetime.fromtimestamp(self.clock[0] + 3600, UTC)
            token = f"ghs_made_up_{len(self.minted)}_{self.minted[-1]}"
            return httpx.Response(201, json={"token": token, "expires_at": ends.isoformat()})
        token = request.headers["authorization"].removeprefix("Bearer ")
        account = "bot" if token == BOT else "app" + token.rpartition("_")[2]
        sent = request.headers.get("if-none-match")
        self.calls.append((account, request.method, path, sent))
        for (who, pattern), answer in self.instead.items():
            if account.startswith(who) and re.fullmatch(pattern, path):
                return answer()
        got_by = account if self.etag_survives else token
        etag = f'W/"{path} {self.versions[path]} {got_by}"'
        self.used[account] += sent != etag
        headers = {
            "etag": etag,
            "x-ratelimit-resource": "core",
            "x-ratelimit-limit": "5000",
            "x-ratelimit-remaining": str(5000 - self.used[account]),
            "x-ratelimit-reset": str(int(NOW + 3700)),
        }
        if sent == etag:
            return httpx.Response(304, headers=headers)
        return httpx.Response(200, headers=headers, json=self._body(path))

    def _body(self, path: str) -> Any:
        if re.fullmatch(r"/repos/[^/]+/[^/]+/pulls/[0-9]+", path):
            return {
                "number": int(path.rpartition("/")[2]),
                "title": "A change",
                "state": "open",
                "mergeable": True,
                "head": {"sha": SHA},
            }
        if path.endswith("/check-runs"):
            return {"check_runs": []}
        if path.endswith("/status"):
            return {"statuses": []}
        if path.endswith(("/pulls", "/comments", "/events", "/files", "/commits", "/reviews")):
            return []
        if "/matching-refs/" in path:
            return []
        if "/compare/" in path:
            return {"status": "ahead", "total_commits": 0, "commits": []}
        if path.endswith("/branches"):
            return [{"name": "main"}]
        if path == "/user":
            return {"login": "made-up-bot"}
        if path.endswith("/runs"):
            return {"workflow_runs": []}
        if "/branches/" in path:
            return {"commit": {"sha": SHA}}
        return {"full_name": "example-org/moved"}

    def who(self) -> list[str]:
        """The accounts asked since the last look, which are then forgotten."""
        asked = [call[0] for call in self.calls]
        self.calls.clear()
        return asked


@pytest.fixture()
def clock() -> list[float]:
    return [NOW]


def _clear() -> None:
    github_app.clear_caches()
    github.reset_read_memory()
    github.reset_etag_cache()
    github_budget.reset()


@pytest.fixture()
def gh(clock: list[float], monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AE_GITHUB_APP_ID", "123456")
    monkeypatch.setenv("AE_GITHUB_APP_PRIVATE_KEY", PEM)
    monkeypatch.delenv(github_reader.ENABLED_ENV, raising=False)
    moving = SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0])
    for module in (github, github_reader, github_budget):
        monkeypatch.setattr(module, "time", moving)
    monkeypatch.setattr(github_app, "_clock", lambda: clock[0])
    _clear()
    yield Fake(clock)
    _clear()


def _client(gh: Fake, **extra: Any) -> github.GitHubClient:
    settings = github.GitHubSettings(token=BOT, repos=(OWN,))
    return github.GitHubClient(settings, transport=httpx.MockTransport(gh), **extra)


def _refused(status: int, **headers: str) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(status, headers=headers, json={"message": "no"})


def _count(left: int, resets_at: float) -> dict[str, str]:
    return {
        "x-ratelimit-resource": "core",
        "x-ratelimit-limit": "5000",
        "x-ratelimit-remaining": str(left),
        "x-ratelimit-reset": str(int(resets_at)),
    }


async def _card_reads(client: github.GitHubClient, repo: str = OWN) -> None:
    await client.pull(repo, 1)
    await client.reviews(repo, 1)
    await client.check_runs(repo, SHA)
    await client.statuses(repo, SHA)


# ── who asks ───────────────────────────────────────────────────────


async def test_a_read_moves_to_the_app_once_the_bot_could_make_it(gh: Fake) -> None:
    async with _client(gh) as client:
        await _card_reads(client)
        assert gh.who() == ["bot"] * 4 and gh.setup == []
        await _card_reads(client)
        assert gh.who() == ["app77"] * 4
    # The proof is the process's, not the client's; another number of the same kind counts.
    async with _client(gh) as client:
        await client.pull(OWN, 2)
    assert gh.who() == ["app77"] and gh.minted == [77]


async def test_the_listed_reads_go_to_the_app_and_every_other_stays(gh: Fake) -> None:
    Read = Callable[[github.GitHubClient], Any]
    moved: list[Read] = [
        lambda c: c.pull(OWN, 1),
        lambda c: c.pull_following(OWN, 1),
        lambda c: c.pull_if_changed(OWN, 1, None),
        lambda c: c.open_pulls_between(OWN, "dev", "main"),
        lambda c: c.open_pulls_in(OWN),
        lambda c: c.pull_commits(OWN, 1),
        lambda c: c.pull_files(OWN, 1),
        lambda c: c.reviews(OWN, 1),
        lambda c: c.issue_comments(OWN, 1),
        lambda c: c.issue_events(OWN, 1),
        lambda c: c.check_runs(OWN, SHA),
        lambda c: c.statuses(OWN, SHA),
        lambda c: c.compare_status(OWN, "v1", "main"),
        lambda c: c.commits_outside(OWN, "main", SHA),
        lambda c: c.tag_names(OWN, "v"),
    ]
    stays: list[Read] = [
        lambda c: c.pull(OWN, 1, ask_now=True),
        lambda c: c.reviews(OWN, 1, ask_now=True),
        lambda c: c.check_runs(OWN, SHA, ask_now=True),
        lambda c: c.statuses(OWN, SHA, ask_now=True),
        lambda c: c.repository(OWN),
        lambda c: c.issue(OWN, 1),
        lambda c: c.workflow_runs(OWN, "ci.yml"),
        lambda c: c.workflow_run(OWN, 5),
        lambda c: c.branch_head(OWN, "main"),
        lambda c: c.branch_exists(OWN, "main"),
        lambda c: c._get(f"/repos/{OWN}/commits/{SHA}"),
        lambda c: c._get(f"/repos/{OWN}/collaborators/someone/permission"),
        lambda c: c._get("/user"),
        lambda c: c._get("/repositories/77"),
    ]
    async with _client(gh) as client:
        for read in moved + stays:
            await read(client)
        assert gh.who()[0] == "bot"
        for at, read in enumerate(moved):
            await read(client)
            assert gh.who() == ["app77"], f"moved[{at}]"
        for at, read in enumerate(stays):
            await read(client)
            assert gh.who() == ["bot"], f"stays[{at}]"


def test_a_path_that_leads_out_of_its_repository_is_not_the_apps() -> None:
    assert github_reader.kind_of(f"/repos/{OWN}/compare/v1...a/b") == (OWN, "compare")
    assert github_reader.kind_of(f"/repos/{OWN}/compare/../../other/pulls/1") is None
    assert github_reader.kind_of("/repos/example-org/../pulls") is None


async def test_two_owners_in_one_client_and_one_without_the_app(gh: Fake) -> None:
    async with _client(gh) as client:
        for repo in (OWN, OTHER, AWAY):
            await client.pull(repo, 1)
        gh.who()
        await asyncio.gather(*(client.pull(repo, 1) for repo in (OWN, OTHER, AWAY)))
        assert sorted(gh.who()) == ["app77", "app88", "bot"]
        assert len({client.count_key(repo) for repo in (OWN, OTHER, AWAY)}) == 3
        assert client.count_key(AWAY) == BOT


async def test_a_repository_the_bot_cannot_read_never_becomes_readable(gh: Fake) -> None:
    gh.instead[("bot", rf"/repos/{OWN}/.*")] = _refused(404)
    async with _client(gh) as client:
        for _ in range(3):
            with pytest.raises(github.GitHubError, match="404"):
                await client.reviews(OWN, 1)
            with pytest.raises(github.GitHubError, match="404"):
                await client.check_runs(OWN, SHA)
        assert (await client.pull_if_changed(OWN, 1, None)).status == 404
    assert set(gh.who()) == {"bot"} and gh.setup == []


async def test_a_right_taken_from_the_bot_ends_the_apps_reading(
    gh: Fake, clock: list[float]
) -> None:
    async with _client(gh) as client:
        await client.check_runs(OWN, SHA)
        await client.check_runs(OWN, SHA)
        assert gh.who() == ["bot", "app77"]
        gh.instead[("bot", ".*")] = _refused(404)
        clock[0] += github_reader.PROOF_S
        for _ in range(2):
            with pytest.raises(github.GitHubError, match="404"):
                await client.check_runs(OWN, SHA)
        assert gh.who() == ["bot", "bot"]


async def test_the_proof_outlasts_its_hour_only_while_the_bot_is_in_its_reserve(
    gh: Fake, clock: list[float]
) -> None:
    async with _client(gh) as client:
        await client.reviews(OWN, 1)
        clock[0] += github_reader.PROOF_S + 1
        github_budget.note(BOT, _count(300, clock[0] + 1700))
        gh.who()
        await client.reviews(OWN, 1)
        assert gh.who() == ["app77"]
        clock[0] += github_reader.PROOF_MAX_S
        github_budget.note(BOT, _count(300, clock[0] + 1700))
        await client.reviews(OWN, 1)
        assert gh.who() == ["bot"]


async def test_the_switch_and_an_opted_out_client_keep_the_bot(
    gh: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _client(gh, app_reads=False) as client:
        await _card_reads(client)
        await _card_reads(client)
        assert client.count_key(OWN) == BOT
    monkeypatch.setenv(github_reader.ENABLED_ENV, "0")
    async with _client(gh) as client:
        await _card_reads(client)
        await client.pull_if_changed(OWN, 1, None)
        assert client.count_key(OWN) == BOT
    assert set(gh.who()) == {"bot"} and gh.setup == []


# ── writes ─────────────────────────────────────────────────────────

WRITES: dict[str, Callable[[github.GitHubClient], Any]] = {
    "update_branch": lambda c: c.update_branch(OWN, 1, SHA),
    "merge": lambda c: c.merge(OWN, 1, "squash", SHA),
    "mark_ready": lambda c: c.mark_ready("node"),
    "close_issue": lambda c: c.close_issue(OWN, 1, "completed", "done"),
    "create_issue": lambda c: c.create_issue(OWN, "title", "body"),
    "edit_issue_body": lambda c: c.edit_issue_body(OWN, 1, "body"),
    "comment": lambda c: c.comment(OWN, 1, "text"),
    "rerun_failed_jobs": lambda c: c.rerun_failed_jobs(OWN, 5),
    "dispatch_workflow": lambda c: c.dispatch_workflow(OWN, "ci.yml", "main", {}),
}


def test_every_write_method_is_in_the_list() -> None:
    sends = re.compile(r"self\._http\.(?!get\b|aclose\b)\w+\(")
    found = {
        name
        for name, method in inspect.getmembers(github.GitHubClient, inspect.isfunction)
        if sends.search(inspect.getsource(method))
    }
    assert found == set(WRITES)


@pytest.mark.parametrize("name", sorted(WRITES))
async def test_a_write_carries_the_bots_token(gh: Fake, name: str) -> None:
    async with _client(gh) as client:
        await _card_reads(client)
        await _card_reads(client)
        assert "app77" in gh.who()
        # The fake's answer is no write's answer; only who asked matters here.
        with contextlib.suppress(github.GitHubError):
            await WRITES[name](client)
    assert gh.calls and all(call[0] == "bot" and call[1] != "GET" for call in gh.calls)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PUT", f"/repos/{OWN}/pulls/1/merge"),
        ("POST", f"/repos/{OWN}/issues/1/comments"),
        ("PATCH", f"/repos/{OWN}/pulls/1"),
        ("DELETE", f"/repos/{OWN}/issues/1/labels/x"),
        ("POST", "/graphql"),
        ("GET", "/user"),
        ("GET", f"/repos/{OWN}"),
    ],
)
async def test_the_guard_stops_any_other_request_with_the_apps_token(
    gh: Fake, method: str, path: str
) -> None:
    async with _client(gh) as client:
        with pytest.raises(github_reader.NotARead) as caught:
            await client._http.request(
                method, path, headers={"Authorization": "Bearer ghs_made_up_secret"}
            )
    assert gh.calls == [] and "ghs_" not in str(caught.value)


async def _app_reader(client: github.GitHubClient, path: str) -> github_reader.Reader:
    await client._get(path)
    reader = await client._choose(path, bulk=False)
    assert reader.app
    return reader


@pytest.mark.parametrize(
    "url",
    [
        f"https://elsewhere.example/repos/{OWN}/pulls/1",
        f"http://api.github.com/repos/{OWN}/pulls/1",
        f"https://api.github.com:8443/repos/{OWN}/pulls/1",
        f"/repos/{OTHER}/pulls/1",
        f"/repos/{OWN}/pulls/1/files",
        f"/repos/{OWN}/pulls/%2e%2e/1",
    ],
)
async def test_the_guard_sends_only_the_read_that_was_chosen(gh: Fake, url: str) -> None:
    async with _client(gh) as client:
        reader = await _app_reader(client, f"/repos/{OWN}/pulls/1")
        headers = {"Authorization": f"Bearer {reader.token}"}
        gh.who()
        await client._http.get(
            f"/repos/{OWN}/pulls/2", headers=headers, extensions={"ae_reader": reader}
        )
        assert gh.who() == ["app77"]
        with pytest.raises(github_reader.NotARead):
            await client._http.get(url, headers=headers, extensions={"ae_reader": reader})
    assert gh.calls == []


async def test_a_name_from_outside_stays_inside_its_path(gh: Fake) -> None:
    async with _client(gh) as client:
        for _ in range(2):
            await client.check_runs(OWN, "x%2Fstatus?z")
            await client.compare_status(OWN, "v1", "topic/a?b#c")
            await client.tag_names(OWN, "v?x")
        assert [call[0] for call in gh.calls] == ["bot"] * 3 + ["app77"] * 3
        assert {call[2] for call in gh.calls} == {
            f"/repos/{OWN}/commits/x%2Fstatus?z/check-runs",
            f"/repos/{OWN}/compare/v1...topic/a?b#c",
            f"/repos/{OWN}/git/matching-refs/tags/v?x",
        }
    assert github_reader.kind_of(f"/repos/{OWN}/commits/x?z/check-runs") is None
    assert github_reader.kind_of("/repos/a%2Fb/c/pulls") is None


async def test_a_token_of_another_owners_installation_is_not_used(
    gh: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _client(gh) as client:
        other = await _app_reader(client, f"/repos/{OTHER}/pulls/1")
        await client.pull(OWN, 1)

        async def mixed_up(*_a: Any, **_k: Any) -> tuple[str, str]:
            return other.token, ""

        monkeypatch.setattr(github_app, "token_for_owner", mixed_up)
        gh.who()
        await client.pull(OWN, 1)
        assert gh.who() == ["bot"]


async def test_an_answer_that_echoes_the_token_does_not_pass_it_on(gh: Fake) -> None:
    async def echo(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith(("/users/", "/app/")) or not broken:
            return await gh(request)
        sent = request.headers["authorization"].removeprefix("Bearer ")
        return httpx.Response(500, json={"message": f"bad credentials {sent}"})

    broken: list[bool] = []
    settings = github.GitHubSettings(token=BOT, repos=(OWN,))
    async with github.GitHubClient(settings, transport=httpx.MockTransport(echo)) as client:
        await client.pull(OWN, 1)
        broken.append(True)
        said = []
        for press in (False, True, False):
            with pytest.raises(github.GitHubError, match="bad credentials") as caught:
                await client.pull(OWN, 1, ask_now=press)
            said.append(str(caught.value))
        said.append((await client.merge(OWN, 1, "squash", SHA)).message)
    said += [held.message for held in github._cooldowns.values()]
    assert len(said) >= 6 and not any("ghs_" in text or BOT in text for text in said)


# ── falling back ───────────────────────────────────────────────────


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_a_refused_app_read_is_asked_once_with_the_bot_which_keeps_it_an_hour(
    gh: Fake, clock: list[float], status: int
) -> None:
    async with _client(gh) as client:
        await _card_reads(client)
        gh.instead[("app", ".*/reviews")] = _refused(status)
        gh.who()
        assert await client.reviews(OWN, 1) == []
        assert gh.who() == ["app77", "bot"]
        assert await client.reviews(OWN, 2) == []
        assert gh.who() == ["bot"]
        await client.check_runs(OWN, SHA)  # another kind is not touched
        assert gh.who() == ["app77"]
        gh.instead.clear()
        clock[0] += github_reader.PIN_S
        await client.reviews(OWN, 1)
        await client.reviews(OWN, 1)
        assert gh.who()[-1] == "app77"


async def test_a_refused_poll_falls_back_and_a_missing_one_keeps_the_app(gh: Fake) -> None:
    async with _client(gh) as client:
        held = await client.pull_if_changed(OWN, 1, None)
        gh.instead[("app", ".*/pulls/1")] = _refused(404)
        gh.who()
        answer = await client.pull_if_changed(OWN, 1, held.etag)
        assert answer.status == 304 and gh.who() == ["app77", "bot"]
        await client.pull_if_changed(OWN, 2, None)
        assert gh.who() == ["bot"]
        github.reset_read_memory()
        await client.pull_if_changed(OWN, 2, None)
        # Missing for both: the answer is a 404.
        gh.instead = {(who, ".*/pulls/9"): _refused(404) for who in ("app", "bot")}
        gh.who()
        assert (await client.pull_if_changed(OWN, 9, None)).status == 404
        assert gh.who() == ["app77", "bot"]
        # The bot's 404 may mean it lost the repository, so it is asked before the App goes on.
        await client.pull_if_changed(OWN, 2, None)
        await client.pull_if_changed(OWN, 2, None)
        assert gh.who() == ["bot", "app77"]
        # Its wait holds for a card read too: neither account is asked again.
        with pytest.raises(github.GitHubError, match="404"):
            await client.pull(OWN, 9)
        assert gh.who() == []


async def test_at_the_apps_limit_a_poll_waits_and_a_single_read_asks_the_bot(gh: Fake) -> None:
    async with _client(gh) as client:
        await _card_reads(client)
        await client.issue_comments(OWN, 1)
        gh.instead[("app", ".*")] = _refused(403, **_count(0, NOW + 1800))
        gh.who()
        answer = await client.pull_if_changed(OWN, 1, None)
        assert answer.status == 403 and github.is_rate_limited(answer.status, answer.headers)
        with pytest.raises(github.GitHubError):
            await client.reviews(OWN, 1)
        assert "bot" not in gh.who()
        # Known to be empty by now, so the bot is asked at once.
        await client.issue_comments(OWN, 1)
        await client.pull(OWN, 1, conditional=False)
        assert gh.who() == ["bot", "bot"]
        github_budget.note(BOT, _count(500, NOW + 1700))
        for read in (client.issue_comments(OWN, 1), client.pull(OWN, 2, conditional=False)):
            with pytest.raises(github.GitHubError):
                await read
        assert "bot" not in gh.who()
        # A person's press is what the reserve is for.
        await client.pull(OWN, 1, conditional=False, ask_now=True)
        assert gh.who() == ["bot"]


@pytest.mark.parametrize("trouble", ["down", "rejected", "not installed", "not set up"])
async def test_without_an_app_token_the_bot_reads_as_before(
    gh: Fake, monkeypatch: pytest.MonkeyPatch, trouble: str
) -> None:
    if trouble == "not installed":
        gh.installs.clear()
    elif trouble == "not set up":
        monkeypatch.setattr(github_app, "config", lambda _env=None: None)
    else:
        gh.mint_status = 503 if trouble == "down" else 401
    async with _client(gh) as client:
        for _ in range(4):
            await _card_reads(client)
    assert set(gh.who()) == {"bot"}
    # Asked for once, not once a read: an outage must not hold every read up in turn.
    assert len(gh.setup) <= 2


async def test_a_server_error_is_an_error_as_before(gh: Fake) -> None:
    async with _client(gh) as client:
        await client.check_runs(OWN, SHA)
        gh.instead[("app", ".*")] = _refused(502)
        with pytest.raises(github.GitHubError, match="502"):
            await client.check_runs(OWN, SHA)
        assert gh.who() == ["bot", "app77"]


async def test_a_moved_repository_is_looked_up_by_the_bot(gh: Fake) -> None:
    there = "https://api.github.com/repositories/77/pulls/1"
    async with _client(gh) as client:
        await client.pull(OWN, 1)
        gh.instead[("", f"/repos/{OWN}/pulls/1")] = _refused(301, location=there)
        gh.who()
        name, _pull = await client.pull_following(OWN, 1)
        assert name == "example-org/moved" == client.moved_name(OWN)
        assert [(call[0], call[2]) for call in gh.calls] == [
            ("app77", f"/repos/{OWN}/pulls/1"),
            ("bot", "/repositories/77"),
            ("bot", "/repos/example-org/moved/pulls/1"),
        ]


# ── what the bot is refused, the App may not read ──────────────────


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize(("status", "ends"), [(404, True), (301, True), (403, True), (429, False)])
async def test_a_refusal_to_the_bot_ends_every_kind_of_that_repository(
    gh: Fake, clock: list[float], status: int, ends: bool, late: bool
) -> None:
    async with _client(gh) as client:
        await _card_reads(client)
        await client.reviews(OTHER, 1)
        gh.instead[("bot", f"/repos/{OWN}/.*")] = _refused(status)
        with pytest.raises(github.GitHubError):
            await client.pull(OWN, 1, conditional=False, ask_now=True)
        if late:  # the proof would still count in the bot's reserve
            clock[0] += github_reader.PROOF_S + 1
            github_budget.note(BOT, _count(300, clock[0] + 1700))
        gh.who()
        with contextlib.suppress(github.GitHubError):
            await client.reviews(OWN, 1)
        with contextlib.suppress(github.GitHubError):
            await client.check_runs(OWN, SHA)
        assert set(gh.who()) == ({"bot"} if ends else {"app77"})
        await client.reviews(OTHER, 1)
        assert gh.who() == ["app88"]  # another repository keeps its own


async def test_a_403_for_the_rate_limit_ends_nothing_and_a_401_ends_all(gh: Fake) -> None:
    async with _client(gh) as client:
        await client.reviews(OWN, 1)
        await client.reviews(OTHER, 1)
        gh.instead[("bot", ".*")] = _refused(403, **_count(0, NOW + 1800))
        with pytest.raises(github.GitHubError):
            await client.pull(OWN, 1, ask_now=True)
        gh.who()
        await client.reviews(OWN, 1)
        assert gh.who() == ["app77"]
        gh.instead[("bot", ".*")] = _refused(401)
        with pytest.raises(github.GitHubError):
            await client.pull(OWN, 1, ask_now=True)
        gh.who()
        for repo in (OWN, OTHER):
            with pytest.raises(github.GitHubError):
                await client.reviews(repo, 1)
        assert gh.who() == ["bot", "bot"]


# ── the bot's reserve ──────────────────────────────────────────────


@pytest.fixture()
def cards(clock: list[float], monkeypatch: pytest.MonkeyPatch) -> dict[Any, Any]:
    for name in ("_cards", "_card_errors", "_repos", "_card_refreshes", "_noted"):
        monkeypatch.setattr(prs, name, {})
    monkeypatch.setattr(prs, "_written", set())
    moving = SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0])
    monkeypatch.setattr(prs, "time", moving)
    monkeypatch.setenv("AE_GITHUB_TOKEN", BOT)
    return prs._cards


async def _learn(client: github.GitHubClient, *kinds: str) -> None:
    """Have the bot, then the App, make these *kinds* of read of OWN."""
    reads = {
        "pull": lambda: client.pull(OWN, 99),
        "reviews": lambda: client.reviews(OWN, 99),
        "checks": lambda: client.check_runs(OWN, SHA),
        "statuses": lambda: client.statuses(OWN, SHA),
    }
    for kind in kinds or reads:
        await reads[kind]()
        await reads[kind]()


async def test_background_cards_never_use_the_bots_reserve(gh: Fake, cards: Any) -> None:
    async with _client(gh) as client:
        await _learn(client, "pull")  # the App reads the pull, the bot would read the rest
        github_budget.note(BOT, _count(500, NOW + 3700))
        gh.who()
        for number in range(1, 6):
            with pytest.raises(github.GitHubError, match="kept for merges"):
                await prs.read_card(client, OWN, number)
        assert "bot" not in gh.who()
        # A person's press is what the reserve is for.
        assert (await prs.read_card(client, OWN, 1, fresh=True))["number"] == 1
        assert set(gh.who()) == {"bot"}
    assert not github_budget._claimed


async def test_a_card_claims_with_each_account_it_asks(
    gh: Fake, cards: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    claims: list[tuple[str, int]] = []
    real = github_budget.claim
    monkeypatch.setattr(
        github_budget, "claim", lambda who, n: (claims.append((who, n)), real(who, n))
    )
    async with _client(gh) as client:
        await _learn(client, "pull", "reviews")
        claims.clear()
        await prs.read_card(client, OWN, 1)
        assert dict(claims) == {client.count_key(OWN): 2, BOT: 3}
        await _learn(client)
        claims.clear()
        await prs.read_card(client, OWN, 2)
        assert claims == [(client.count_key(OWN), 4)]
    assert not github_budget._claimed


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_a_refused_background_read_leaves_the_reserve_alone(
    gh: Fake, clock: list[float], cards: Any, status: int
) -> None:
    async with _client(gh) as client:
        await _learn(client)
        await prs.read_card(client, OWN, 1)
        await prs.read_card(client, OWN, 1, fresh=True)
        shown = cards[(OWN, 1)][1]
        github_budget.note(BOT, _count(500, NOW + 3700))
        gh.instead[("app", ".*/check-runs")] = _refused(status)
        clock[0] += prs.SLOW_CARD_TTL_S + 1
        gh.who()
        # The card keeps what it has, never one with its checks missing.
        assert await prs.read_card(client, OWN, 1) == shown
        assert "bot" not in gh.who()
        gh.instead[("app", ".*/pulls/7")] = _refused(status)
        with pytest.raises(github.GitHubError):
            await client.pull_if_changed(OWN, 7, None)
        assert "bot" not in gh.who()
        # One call more than the reserve is there to be used.
        github_budget.reset()
        github_budget.note(BOT, _count(501, NOW + 3700))
        assert (await client.pull_if_changed(OWN, 7, None)).status == 200
        assert gh.who()[-1] == "bot"


async def test_held_cards_are_planned_by_the_account_that_reads_them(
    gh: Fake, clock: list[float], cards: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    refreshed: list[int] = []
    monkeypatch.setattr(
        prs, "_refresh_card_later", lambda _s, _r, number: refreshed.append(number)
    )
    settings = github.GitHubSettings(token=BOT)
    async with _client(gh) as client:
        await _learn(client)
        await prs.read_card(client, OWN, 1)
        clock[0] += prs.CARD_TTL_S + 1
        # The bot is in its reserve, the App reads this card in full: it is read.
        github_budget.note(BOT, _count(300, NOW + 3700))
        assert prs.held_card(settings, OWN, 1) and refreshed == [1]
        # The App is at its limit, the bot is healthy: it is not.
        github_budget.reset()
        github_budget.note(client.count_key(OWN), _count(0, NOW + 3700))
        assert prs.held_card(settings, OWN, 1) and refreshed == [1]


async def test_a_poll_that_would_cost_the_bot_a_reserved_call_waits(gh: Fake) -> None:
    async with _client(gh) as client:
        held = await client.pull_if_changed(AWAY, 1, None)
        github_budget.note(BOT, _count(500, NOW + 3700))
        gh.who()
        with pytest.raises(github.GitHubError):
            await client.pull_if_changed(AWAY, 2, None)
        assert gh.who() == []
        # One that is free while nothing changed goes on as it did.
        assert (await client.pull_if_changed(AWAY, 1, held.etag)).status == 304


# ── one account at its limit ───────────────────────────────────────


async def _nothing(*_args: Any) -> None:
    return None


async def test_an_installation_at_its_limit_stops_only_its_own_pull_requests(
    gh: Fake, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    urls = [f"https://github.com/{repo}/pull/{n}" for repo in (OWN, OTHER, AWAY) for n in (1, 2)]

    async def discover(_watched: set[str]) -> merge_watch.Scan:
        return merge_watch.Scan({url: ["conv_a"] for url in urls}, frozenset({"conv_a"}))

    monkeypatch.setattr(merge_watch, "_observe_git_mode", _nothing)
    monkeypatch.setattr(prs, "note_pull", lambda *_a: None)
    watcher = merge_watch.MergeWatcher(
        github.GitHubSettings(token=BOT),
        discover=discover,
        post=_nothing,  # type: ignore[arg-type]
        store=merge_watch.StateFile(None),
        clock=lambda: clock[0],
        transport=httpx.MockTransport(gh),
    )

    async def round_of() -> Counter[str]:
        gh.who()
        clock[0] += merge_watch.POLL_INTERVAL_S
        await watcher.tick()
        return Counter(gh.who())

    await round_of()
    assert await round_of() == {"app77": 2, "app88": 2, "bot": 2}
    gh.instead[("app77", ".*")] = _refused(403, **_count(0, NOW + 1800))
    await round_of()
    assert await round_of() == {"app88": 2, "bot": 2}
    gh.instead.clear()
    clock[0] = NOW + 1801
    assert (await round_of())["app77"] == 2
    await watcher.aclose()


async def test_the_sweep_skips_one_account_and_says_it_was_partial(
    gh: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    due = [f"https://github.com/{OWN}/pull/{n}" for n in range(1, 31)]
    due += [f"https://github.com/{OTHER}/pull/{n}" for n in range(1, 5)]
    seen: dict[str, Any] = {}

    def record(_state: Any, found: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        seen.update(found)
        return {}

    monkeypatch.setattr(git_mode_scan, "_etags", {})
    monkeypatch.setattr(git_mode_scan, "_limited", {}, raising=False)
    monkeypatch.setattr(
        git_mode, "sweep_due", lambda _s, limit: [url for url in due if url not in seen][:limit]
    )
    monkeypatch.setattr(git_mode, "record_sweep", record)
    monkeypatch.setattr(git_mode, "shared_state", lambda: None)
    monkeypatch.setattr(git_mode_pulls, "remember", lambda *_a, **_k: None)
    monkeypatch.setenv("AE_GITHUB_TOKEN", BOT)
    async with _client(gh) as client:
        for repo in (OWN, OTHER) * 2:
            await client.pull(repo, 99)
    real, mock = github.GitHubClient, httpx.MockTransport(gh)
    monkeypatch.setattr(github, "GitHubClient", lambda settings: real(settings, mock))
    gh.instead[("app77", ".*")] = _refused(403, **_count(0, NOW + 1800))
    gh.who()
    first = await git_mode_scan.sweep_once(None)
    second = await git_mode_scan.sweep_once(None)
    # Asked once at its limit; the other owner's four are read though thirty are due before them.
    assert Counter(gh.who()) == {"app77": 1, "app88": 4}
    assert first["failed"] == 30 and first["open"] == 4 and second["failed"] == 30
    assert set(seen) == set(due[30:])


async def test_the_sweep_reads_past_what_the_bots_reserve_holds_back(
    gh: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    due = [f"https://github.com/{AWAY}/pull/{n}" for n in range(1, 41)]
    due += [f"https://github.com/{OWN}/pull/{n}" for n in range(1, 31)]
    monkeypatch.setattr(git_mode_scan, "_etags", {})
    monkeypatch.setattr(git_mode_scan, "_limited", {})
    monkeypatch.setattr(git_mode, "sweep_due", lambda _s, limit: due[:limit])
    monkeypatch.setattr(git_mode, "record_sweep", lambda *_a, **_k: {})
    monkeypatch.setattr(git_mode, "shared_state", lambda: None)
    monkeypatch.setattr(git_mode_pulls, "remember", lambda *_a, **_k: None)
    monkeypatch.setenv("AE_GITHUB_TOKEN", BOT)
    async with _client(gh) as client:
        await _learn(client, "pull")
    real, mock = github.GitHubClient, httpx.MockTransport(gh)
    monkeypatch.setattr(github, "GitHubClient", lambda settings: real(settings, mock))
    github_budget.note(BOT, _count(500, NOW + 3700))
    gh.who()
    for _ in range(2):
        counts = await git_mode_scan.sweep_once(None)
        # Forty the bot would read come first: they wait, and a full batch of the App's is read.
        assert Counter(gh.who()) == {"app77": git_mode_scan.SWEEP_BATCH}
        assert counts["open"] == git_mode_scan.SWEEP_BATCH and counts["failed"] == 40


async def test_a_poll_held_back_is_no_failure_of_the_watcher(
    gh: Fake, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def discover(_watched: set[str]) -> merge_watch.Scan:
        url = f"https://github.com/{AWAY}/pull/1"
        return merge_watch.Scan({url: ["conv_a"]}, frozenset({"conv_a"}))

    monkeypatch.setattr(merge_watch, "_observe_git_mode", _nothing)
    monkeypatch.setattr(prs, "note_pull", lambda *_a: None)
    watcher = merge_watch.MergeWatcher(
        github.GitHubSettings(token=BOT),
        discover=discover,
        post=_nothing,  # type: ignore[arg-type]
        store=merge_watch.StateFile(None),
        clock=lambda: clock[0],
        transport=httpx.MockTransport(gh),
    )
    github_budget.note(BOT, _count(500, NOW + 3700))
    for _ in range(8):
        clock[0] += merge_watch.POLL_INTERVAL_S
        await watcher.tick()
    (record,) = watcher.records.values()
    assert gh.who() == [] and record.errors == 0 and record.next_poll == 0.0
    # The count refills: the very next poll reads it.
    github_budget.reset()
    clock[0] += merge_watch.POLL_INTERVAL_S
    await watcher.tick()
    assert gh.who() == ["bot"]
    await watcher.aclose()


async def test_the_background_facts_of_a_card_leave_the_reserve_alone(
    gh: Fake, clock: list[float], cards: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("_reviews", "_review_reads", "_review_errors", "_looks", "_look_reads"):
        monkeypatch.setattr(prs, name, {})
    monkeypatch.setattr(prs, "_look_tries", {})
    monkeypatch.setattr(prs, "_look_paths", {})
    real, mock = github.GitHubClient, httpx.MockTransport(gh)
    monkeypatch.setattr(github, "GitHubClient", lambda settings: real(settings, mock))
    settings, key = github.GitHubSettings(token=BOT), (AWAY.lower(), 1)

    async def ask() -> list[str]:
        prs.review_recorded_head(settings, AWAY, 1)
        prs.needs_look(settings, AWAY, 1, SHA, ("web/**",))
        await asyncio.gather(prs._review_reads[key], prs._look_reads[key])
        return gh.who()

    prs._reviews[key] = (-prs.REVIEW_RECORD_TTL_S * 9, SHA)
    prs._looks[key] = (SHA, ("web/**",), True)
    github_budget.note(BOT, _count(500, NOW + 3700))
    assert await ask() == []
    # What was known stays, and nothing is called an error.
    assert prs._reviews[key][1] == SHA and prs._looks[key][2] is True
    assert prs._review_errors == {}
    github_budget.reset()
    clock[0] += prs.REVIEW_RECORD_TTL_S + prs.LOOK_TTL_S
    assert set(await ask()) == {"bot"}


# ── reads that decide ──────────────────────────────────────────────


async def test_reads_that_decide_a_merge_ask_as_the_bot(
    gh: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AE_GITHUB_TOKEN", BOT)
    async with _client(gh) as client:
        for _ in range(2):
            await _card_reads(client)
            await client.pull_commits(OWN, 1)
            await client.issue_events(OWN, 1)
        # The App remembers a failure that says nothing about the bot.
        gh.instead[("app", ".*/pulls/1")] = _refused(502)
        with pytest.raises(github.GitHubError):
            await client.pull(OWN, 1)
    real, mock = github.GitHubClient, httpx.MockTransport(gh)
    monkeypatch.setattr(
        github, "GitHubClient", lambda settings, **extra: real(settings, mock, **extra)
    )
    url = f"https://github.com/{OWN}/pull/1"
    reads: list[Callable[[], Any]] = [
        lambda: router._read_pull(url),
        lambda: router._read_pull_now(url),
        lambda: router._fresh_pull(OWN, 1),
        lambda: git_mode_created.github_pull(url),
        lambda: git_mode_created.github_commits(f"commits:{url}"),
        lambda: git_mode_created.github_outside(f"outside:{SHA}:{url}"),
    ]
    for at, read in enumerate(reads):
        gh.who()
        assert await read(), at
        assert set(gh.who()) == {"bot"}, at
    # The rest build their client in the middle of a route: none may let the App read.
    for decides in (
        router.master_chat_merge_check,
        router._look_pull_refusal,
        router._no_change_since_yes,
    ):
        source = inspect.getsource(decides)
        assert "GitHubClient(settings, app_reads=False)" in source, decides.__name__


async def test_the_gate_answers_yes_only_from_what_the_bot_read() -> None:
    asked: list[str] = []

    async def fetch(url: str) -> dict[str, Any]:
        asked.append(url)
        return {"state": "open", "head": {"sha": SHA}}

    git_mode_pulls.reset()
    try:
        git_mode_pulls.remember("open", {"state": "open", "head": {"sha": "b" * 40}}, by_app=True)
        git_mode_pulls.remember("shut", {"state": "closed"}, by_app=True)
        git_mode_pulls.remember("bots", {"state": "open"})
        found = await git_mode_pulls.read("open", fetch)
        assert found.pull is not None and found.pull["head"]["sha"] == SHA
        assert (await git_mode_pulls.read("shut", fetch)).pull == {"state": "closed"}
        assert (await git_mode_pulls.read("bots", fetch)).pull == {"state": "open"}
        await git_mode_pulls.read("open", fetch)
        assert asked == ["open"]
    finally:
        git_mode_pulls.reset()


# ── the App's token ────────────────────────────────────────────────


async def test_reads_at_once_make_one_token(gh: Fake) -> None:
    async with _client(gh) as client:
        await client.pull(OWN, 1)
        gh.who()
        await asyncio.gather(*(client.pull(OWN, number) for number in range(1, 9)))
    assert gh.who() == ["app77"] * 8 and gh.minted == [77]


@pytest.mark.parametrize(
    ("answer", "waits"),
    [
        (_refused(429, **{"retry-after": "900"}), 900),
        (_refused(403, **_count(0, NOW + 1200)), 1200),
        (_refused(422), 120),
        (_refused(404), 120),
        (_refused(418), 120),
        (lambda: httpx.Response(201, text="not json"), 120),
        (lambda: httpx.Response(201, json={"token": ""}), 120),
    ],
)
async def test_every_failed_token_request_is_remembered(
    gh: Fake, clock: list[float], answer: Callable[[], httpx.Response], waits: int
) -> None:
    asked: list[float] = []

    async def github_says(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/access_tokens"):
            asked.append(clock[0])
            return answer()
        return await gh(request)

    settings = github.GitHubSettings(token=BOT, repos=(OWN,))
    async with github.GitHubClient(settings, transport=httpx.MockTransport(github_says)) as client:
        for _ in range(7):
            await client.reviews(OWN, 1)
        clock[0] += waits - 1
        await client.reviews(OWN, 1)
        assert len(asked) == 1 and set(gh.who()) == {"bot"}
        clock[0] += 2
        await client.reviews(OWN, 1)
        assert len(asked) == 2


async def test_what_is_kept_expires_and_has_a_cap(
    gh: Fake, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(github_reader, "MAX_KEPT", 5, raising=False)
    monkeypatch.setattr(github_app, "MAX_MINT_FAILURES", 5, raising=False)
    gh.installs = {f"owner-{n}": n + 1 for n in range(20)}
    bot = github_reader.Reader(BOT, BOT)
    async with _client(gh) as client:
        for n in range(9):
            await client.reviews(f"owner-{n}/app", 1)
            await client.reviews(f"owner-{n}/app", 1)
            github_reader.pin(bot, github.API_URL, f"/repos/owner-{n}/app/pulls/1/reviews")
        gh.mint_status = 503
        for n in range(10, 19):
            await github_app.token_for_owner(
                f"owner-{n}", api_url=github.API_URL, transport=httpx.MockTransport(gh)
            )
        kept = (
            github_reader._proven,
            github_reader._pinned,
            github_reader._names,
            github_app._mint_failures,
        )
        assert [len(store) for store in kept] == [5, 5, 5, 5]
        assert (github.API_URL, BOT, "owner-8/app", "reviews") in github_reader._proven
        clock[0] += github_reader.PROOF_MAX_S + 1
        await client.reviews(OWN, 1)
        github_reader.pin(bot, github.API_URL, f"/repos/{OWN}/pulls/1/reviews")
        assert len(github_reader._proven) == len(github_reader._pinned) == 1


async def test_the_switch_off_hides_the_apps_count(
    gh: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _client(gh) as client:
        await _learn(client, "pull")
    assert len(github_reader.app_counts()) == 1
    monkeypatch.setenv(github_reader.ENABLED_ENV, "0")
    assert github_reader.app_counts() == []


async def test_a_token_that_ends_mid_use_is_replaced_and_the_etags_stay(
    gh: Fake, clock: list[float]
) -> None:
    async with _client(gh) as client:
        await _card_reads(client)
        await client.pull(OWN, 1)
        name = client.count_key(OWN)
        clock[0] += 3000  # inside the ten minutes before it ends
        gh.calls.clear()
        await client.pull(OWN, 1)
        assert gh.minted == [77, 77] and client.count_key(OWN) == name
        assert gh.calls[0][0] == "app77" and gh.calls[0][3] is not None
        # Refused before its time: the bot answers, and the next kind gets a new token.
        gh.instead[("app", ".*/reviews")] = _refused(401)
        assert await client.reviews(OWN, 1) == []
        await client.pull(OWN, 1)
        assert gh.minted == [77, 77, 77]


async def test_an_etag_is_never_sent_by_the_account_that_did_not_get_it(gh: Fake) -> None:
    async with _client(gh) as client:
        first = await client.pull_if_changed(OWN, 1, None)
        second = await client.pull_if_changed(OWN, 1, first.etag)
        third = await client.pull_if_changed(OWN, 1, second.etag)
        assert [first.status, second.status, third.status] == [200, 200, 304]
        assert third.etag == second.etag != first.etag
        github_reader.reset()  # as after a restart: the bot asks first, an App ETag is held
        assert (await client.pull_if_changed(OWN, 1, second.etag)).status == 200
        for _ in range(3):
            await client.reviews(OWN, 1)
    sent = [(call[0], call[3]) for call in gh.calls]
    assert [etag is not None for _, etag in sent] == [
        False,
        False,
        True,
        False,
        False,
        False,
        True,
    ]
    assert all(etag is None or etag.endswith(f'{account}"') for account, etag in sent)


async def test_each_account_has_its_own_count_and_the_bots_health_is_its_own(
    gh: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    health: list[bool] = []
    monkeypatch.setattr(key_health, "record", lambda _key, ok, *_: health.append(ok))
    async with _client(gh) as client:
        await client.reviews(OWN, 1)
        for number in range(1, 5):
            await client.pull(OWN, number)
        assert github_budget.view(BOT)["used"] == 2
        assert github_budget.view(client.count_key(OWN))["used"] == 3
        assert [row["used"] for row in github_reader.app_counts()] == [3]
        assert "ghs_" not in client.count_key(OWN)
        assert health == [True, True]
        gh.instead[("app", ".*")] = _refused(401)
        await client.reviews(OWN, 1)
        assert health == [True, True, True]


async def test_a_background_card_is_paced_by_the_account_that_reads_it(
    gh: Fake, cards: Any
) -> None:
    async with _client(gh) as client:
        await prs.read_card(client, OWN, 1)
        await client.pull(OWN, 1)
        github_budget.note(BOT, _count(300, NOW + 3700))
        assert (await prs.read_card(client, OWN, 3))["number"] == 3
        with pytest.raises(github.GitHubError, match="kept for merges"):
            await prs.read_card(client, AWAY, 3)
        gh.who()
        # Merge's own fresh read is the bot's, all of it.
        await prs.read_card(client, OWN, 3, fresh=True)
        assert set(gh.who()) == {"bot"}


async def test_no_token_shows(gh: Fake, caplog: pytest.LogCaptureFixture) -> None:
    shown: list[str] = []
    async with _client(gh) as client:
        for status in (401, 403, 404, 500):
            gh.instead.clear()
            github_reader._pinned.clear()
            await client.check_runs(OWN, SHA)
            gh.instead[("", ".*/check-runs")] = _refused(status)
            with pytest.raises(github.GitHubError) as caught:
                await client.check_runs(OWN, SHA)
            shown.append(repr(caught.value))
        assert "app77" in gh.who()
        gh.instead.clear()
        github_reader._pinned.clear()
        await client.check_runs(OWN, SHA)
        reader = await client._choose(f"/repos/{OWN}/commits/{SHA}/check-runs", bulk=False)
        assert reader.app
        shown += [repr(reader), repr(client._bot), caplog.text]
    assert not any("ghs_" in text or BOT in text or "PRIVATE" in text for text in shown)


# ── an hour ────────────────────────────────────────────────────────


@pytest.mark.parametrize("etag_survives", [True, False])
async def test_a_made_up_hour_of_the_watcher_and_the_sweep(
    gh: Fake, clock: list[float], monkeypatch: pytest.MonkeyPatch, etag_survives: bool
) -> None:
    """12 open pull requests of two owners polled every 10 seconds, each changing every 5
    minutes, and a sweep of 24 others every 150 seconds; counted as GitHub counts."""
    gh.etag_survives = etag_survives
    paths = [f"/repos/{repo}/pulls/{n}" for repo in (OWN, OTHER) for n in range(1, 7)]
    urls = [f"https://github.com/{repo}/pull/{n}" for repo in (OWN, OTHER) for n in range(1, 7)]

    async def discover(_watched: set[str]) -> merge_watch.Scan:
        return merge_watch.Scan({url: ["conv_a"] for url in urls}, frozenset({"conv_a"}))

    async def post(_session: str, _text: str) -> merge_watch.PostOutcome:
        return "posted"

    async def nothing(*_args: Any) -> None:
        return None

    swept = [0]

    def due(_state: Any, limit: int) -> list[str]:
        swept[0] += 1
        return [f"https://github.com/{OWN}/pull/{swept[0] * 100 + n}" for n in range(limit)]

    monkeypatch.setattr(merge_watch, "_observe_git_mode", nothing)
    monkeypatch.setattr(prs, "note_pull", lambda *_a: None)
    monkeypatch.setattr(git_mode_scan, "_etags", {})
    monkeypatch.setattr(git_mode, "sweep_due", due)
    monkeypatch.setattr(git_mode, "record_sweep", lambda *_a, **_k: {})
    monkeypatch.setattr(git_mode, "shared_state", lambda: None)
    monkeypatch.setattr(git_mode_pulls, "remember", lambda *_a, **_k: None)
    monkeypatch.setenv("AE_GITHUB_TOKEN", BOT)
    real, mock = github.GitHubClient, httpx.MockTransport(gh)
    monkeypatch.setattr(
        github, "GitHubClient", lambda settings, transport=None: real(settings, transport or mock)
    )

    async def hour() -> dict[str, int]:
        clock[0] = NOW
        _clear()
        gh.used.clear()
        watcher = merge_watch.MergeWatcher(
            github.GitHubSettings(token=BOT),
            discover=discover,
            post=post,
            store=merge_watch.StateFile(None),
            clock=lambda: clock[0],
            transport=mock,
        )
        for tick in range(360):
            if tick % 30 == 7:
                gh.versions.update(paths)
            await watcher.tick()
            if tick % 15 == 0:
                await git_mode_scan.sweep_once(None)
            clock[0] += merge_watch.POLL_INTERVAL_S
        await watcher.aclose()
        return {"bot": gh.used["bot"], "app": gh.used["app77"] + gh.used["app88"]}

    monkeypatch.setenv(github_reader.ENABLED_ENV, "0")
    before = await hour()
    monkeypatch.setenv(github_reader.ENABLED_ENV, "1")
    after = await hour()
    print("before", before, "after", after)
    # Each watched one is read in full at the start and at its 12 changes.
    assert before == {"bot": 12 * 13 + 24 * 24, "app": 0}
    assert after["bot"] <= 24
    assert before["bot"] <= after["app"] + after["bot"] <= before["bot"] + 48
