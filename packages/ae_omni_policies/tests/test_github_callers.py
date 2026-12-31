"""Both of GitHub's counters, who used them, and the reserve (``github_callers.py``,
``gh_calls.py``, ``GET /v1/ae/github-limit``, the ``/rate_limit`` read). Nothing here reaches
GitHub."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from omnigent.runtime import get_conversation_store
from omnigent.server.auth import LEVEL_OWNER, LEVEL_READ

from ae_omni_policies import (
    gh_calls,
    git_center,
    github,
    github_budget,
    github_callers,
    merge_watch,
    router,
)

TOKEN = "bot-token"
LOGIN = "example-bot"


@pytest.fixture(autouse=True)
def _empty(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("AE_GITHUB_TOKEN", TOKEN)
    monkeypatch.setenv("AE_GITHUB_LOGIN", LOGIN)
    github_budget.reset()
    yield
    github_budget.reset()


def headers(used: int, resource: str = "core", minutes: int = 30) -> dict[str, str]:
    return {
        "x-ratelimit-resource": resource,
        "x-ratelimit-limit": "5000",
        "x-ratelimit-remaining": str(5000 - used),
        "x-ratelimit-reset": str(int(time.time()) + minutes * 60),
    }


def folder() -> Path:
    path = Path(os.environ["AE_AUTO_UPDATE_STATE"])
    path.mkdir(parents=True, exist_ok=True)
    return path


def commands(*lines: tuple[float, str, str]) -> None:
    """The wrapper's file: ``(seconds ago, chat or "-", kind)`` each."""
    (folder() / "gh-calls").mkdir(exist_ok=True)
    now = time.time()
    for ago, chat, kind in lines:
        name = time.strftime("%Y%m%d%H", time.gmtime(now - ago))
        with (folder() / "gh-calls" / name).open("a") as file:
            file.write(f"{int(now - ago)}\t{chat}\t{kind}\n")
    gh_calls.reset()
    gh_calls.refresh()


def test_graphql_and_rest_are_counted_apart() -> None:
    github_budget.note(TOKEN, headers(100))
    github_budget.note(TOKEN, headers(4900, "graphql"))
    github_budget.note(TOKEN, headers(30, "search"))
    assert github_budget.view(TOKEN)["used"] == 100
    assert github_budget.view(TOKEN, resource="graphql")["used"] == 4900
    assert github_budget.pace(TOKEN) == "full"
    assert github_budget.pace(TOKEN, resource="graphql") == "reserve"


async def test_a_graphql_answer_of_the_client_counts() -> None:
    def answer(_request: httpx.Request) -> httpx.Response:
        ready = {"markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}}
        return httpx.Response(200, json={"data": ready}, headers=headers(7, "graphql"))

    settings = github.GitHubSettings(token=TOKEN)
    async with github.GitHubClient(settings, transport=httpx.MockTransport(answer)) as client:
        await client.mark_ready("PR_1")
    assert github_budget.view(TOKEN, resource="graphql")["used"] == 7
    assert github_budget.view(TOKEN)["used"] is None


def test_the_gh_commands_since_githubs_last_word_are_added() -> None:
    github_budget.note(TOKEN, headers(4480, "graphql"), time.time() - 300)
    assert github_callers.held_back(TOKEN) is None
    commands(
        *[(200.0, "conv_a", "pr view")] * 30,
        *[(400.0, "conv_a", "pr view")] * 50,  # GitHub's number has these already
        *[(200.0, "conv_a", "api rest")] * 50,
        *[(200.0, "conv_a", "local")] * 50,
    )
    got = github_callers.graphql_view(github.GitHubSettings.from_env())
    assert (got["used"], got["remaining"]) == (4510, 490)
    assert "kept for merges" in (github_callers.held_back(TOKEN) or "")
    assert github_budget.view(TOKEN, resource="graphql")["used"] == 4480


@pytest.mark.parametrize("status", [403, 429])
@pytest.mark.parametrize("resource", ["core", "graphql"])
@pytest.mark.parametrize("minutes", [10, 40])
async def test_a_refusal_holds_until_the_refill_it_names(
    monkeypatch: pytest.MonkeyPatch, status: int, resource: Any, minutes: int
) -> None:
    """GitHub has more than one count of an account: ``/rate_limit`` may show room, under another
    refill or another limit, while calls are refused."""

    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={}, headers=headers(5000, resource, minutes=10))

    settings = github.GitHubSettings(token=TOKEN)
    async with github.GitHubClient(settings, transport=httpx.MockTransport(refuse)) as client:
        with pytest.raises(github.GitHubError):
            await client.pull("contoso/web", 7)
    roomy = counts(minutes=minutes)
    for count in roomy["resources"].values():
        count |= {"limit": 12_500, "remaining": 12_000}
    asked = rate_limit(monkeypatch, roomy)
    await read()
    assert len(asked) == 1
    got = github_budget.view(TOKEN, resource=resource)
    assert (got["warn"], got["remaining"]) == (True, 0)
    assert abs(got["resets_at"] - time.time() - 600) < 5
    assert github_budget.pace(TOKEN, resource=resource) == "reserve"
    if resource == "graphql":
        assert "kept for merges" in (github_callers.held_back(TOKEN) or "")
    # At the refill it is over.
    after = github_budget.view(TOKEN, time.time() + 660, resource)
    assert after["warn"] is False
    assert after["remaining"] == (12_000 if minutes == 40 else None)


def test_the_file_nobody_writes_is_not_read() -> None:
    stop = {"at": time.time() - 60, "until": time.time() + 300}
    key = hashlib.sha256(f"github.com:login:{LOGIN}".encode()).hexdigest()[:24]
    text = json.dumps({"stops": {key: stop}})
    (folder() / "gh-pr-memory.json").write_text(text)
    commands()
    got = github_callers.graphql_view(github.GitHubSettings.from_env())
    assert (got["warn"], got["remaining"]) == (False, None)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        "[]",
        '{"stops": []}',
        '{"stops": {"a": 1, "b": {"at": "x", "until": null}}}',
        "[" * 100_000,
        "\xff\x00",
    ],
)
def test_broken_files_mean_nothing_is_known(text: str) -> None:
    calls = folder() / "gh-calls"
    calls.mkdir()
    now = int(time.time())
    good = f"{now}\tconv_a\tpr view\n"
    (calls / time.strftime("%Y%m%d%H", time.gmtime(now))).write_text(
        f"{text}\n{now}\n{now}\tconv a\tpr view\n{now}\tconv_a\t<b>\n{now}\tconv_a\tpr view\tx\n"
        f"{now + 9999}\tconv_a\tpr view\n-1\t-\tpr view\n{good}"
    )
    gh_calls.refresh()
    assert gh_calls.by_chat() == {"conv_a": {"graphql": 1}}


def test_a_line_still_being_written_does_not_count() -> None:
    commands((60.0, "conv_a", "pr view"), (60.0, "conv_a", "other graphql"))
    (file,) = (folder() / "gh-calls").iterdir()
    with file.open("a") as out:
        out.write(f"{int(time.time())}\tconv_a\tpr view")
    gh_calls.reset()
    gh_calls.refresh()
    assert gh_calls.by_chat() == {"conv_a": {"graphql": 2}}


async def test_the_lines_are_added_up_in_the_thread_that_reads_them(
    monkeypatch: pytest.MonkeyPatch, client: httpx.AsyncClient
) -> None:
    commands(*[(60.0, "conv_a", "pr view")] * 9)
    gh_calls.reset()
    ran: list[int] = []
    add_up = gh_calls._add_up

    def seen(files: list[bytes], now: float) -> Any:
        ran.append(threading.get_ident())
        return add_up(files, now)

    monkeypatch.setattr(gh_calls, "_add_up", seen)
    rate_limit(monkeypatch)
    answers = await asyncio.gather(*(client.get("/v1/ae/github-limit") for _ in range(4)))
    assert [a.json()["callers"][0]["calls"] for a in answers] == [9] * 4
    # Once for all four, and not on the event loop's thread.
    assert len(ran) == 1 and ran[0] != threading.get_ident()


def test_a_link_or_a_folder_in_place_of_a_file_is_not_read(tmp_path: Path) -> None:
    calls = folder() / "gh-calls"
    calls.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text(f"{int(time.time())}\tconv_a\tpr view\n")
    (calls / time.strftime("%Y%m%d%H", time.gmtime())).symlink_to(elsewhere)
    gh_calls.refresh()
    assert gh_calls.by_chat() == {}


async def test_calls_are_named_by_the_outermost_job_and_free_ones_left_out() -> None:
    @github_callers.labelled(github_callers.CARDS)
    async def card(status: int = 200, *, app: bool = False) -> None:
        github_callers.answered(TOKEN, status, headers(1), app=app)

    @github_callers.labelled(github_callers.MERGE_WATCH)
    async def watch() -> None:
        await card()

    await card()
    await card()
    await card(304)
    await card(app=True)
    await watch()
    github_callers.answered(TOKEN, 200, headers(1, "graphql"))
    github_callers.answered("another-token", 200, headers(1))
    got = {label: dict(calls) for _, label, calls in github_callers.top(TOKEN)}
    assert got == {
        github_callers.CARDS: {"core": 2},
        github_callers.MERGE_WATCH: {"core": 1},
        github_callers.UNNAMED: {"graphql": 1},
    }


def test_the_server_forgets_its_calls_after_an_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    now = time.time()
    github_callers.answered(TOKEN, 200, headers(1))
    monkeypatch.setattr(github_callers.time, "time", lambda: now + 3660)
    assert github_callers.top(TOKEN) == []
    github_callers.answered("t", 200, headers(1))
    assert len(github_callers._minutes) == 1


def test_five_at_most_and_the_first_of_each_counter_is_among_them() -> None:
    commands(
        *[(60.0, f"conv_{n}", "api rest") for n in range(7) for _ in range(9 - n)],
        (60.0, "-", "pr view"),
    )
    got = github_callers.top(TOKEN)
    assert len(got) == github_callers.TOP
    assert got[0][0] == "conv_0" and got[0][2]["core"] == 9
    assert (got[-1][1], got[-1][2]["graphql"]) == (github_callers.SCRIPTS, 1)


async def test_the_watcher_names_its_own_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """The loops carry their names: one that lost it would count as the server's others."""
    seen: list[str | None] = []

    class Stop(BaseException):
        pass

    async def tick(_self: Any) -> None:
        seen.append(github_callers._job.get())
        raise Stop

    monkeypatch.setattr(merge_watch.MergeWatcher, "tick", tick)
    watcher = object.__new__(merge_watch.MergeWatcher)
    watcher._clock = time.monotonic

    async def closed() -> None:
        return None

    watcher.aclose = closed  # type: ignore[method-assign]
    with pytest.raises(Stop):
        await watcher.run()
    assert seen == [github_callers.MERGE_WATCH]


async def test_the_route_names_a_chat_only_to_somebody_who_may_open_it(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    owner = {"X-Forwarded-Email": "owner@example.com"}
    member = {"X-Forwarded-Email": "member@example.com"}
    chat = get_conversation_store().create_conversation(title="Quarterly plan").id
    store = router._permission_store()
    assert store is not None
    for user in ("owner@example.com", "member@example.com"):
        store.ensure_user(user)
    store.grant("owner@example.com", chat, LEVEL_OWNER)
    commands(
        *[(60.0, chat, "pr view")] * 3,
        *[(60.0, "conv_gone", "api rest")] * 2,
        (60.0, "-", "pr checks"),
    )
    github_budget.note(TOKEN, headers(2500))
    github_budget.note(TOKEN, headers(4990, "graphql"), time.time())
    got = (await client.get("/v1/ae/github-limit", headers=owner)).json()
    assert got["callers"] == [
        {"label": "Quarterly plan", "calls": 3, "graphql": 3},
        {"label": "Another chat", "calls": 2, "graphql": 0},
        {"label": "Scripts", "calls": 1, "graphql": 1},
    ]
    assert (got["used"], got["graphql"]["used"]) == (2500, 4990)
    assert set(got["graphql"]) == {
        "limit",
        "used",
        "remaining",
        "resets_at",
        "runs_out_at",
        "warn",
    }
    response = await client.get("/v1/ae/github-limit", headers=member)
    assert [row["label"] for row in response.json()["callers"]] == [
        "Another chat",
        "Another chat",
        "Scripts",
    ]
    assert chat not in response.text and "Quarterly" not in response.text
    # A share opens it.
    store.grant("member@example.com", chat, LEVEL_READ)
    again = (await client.get("/v1/ae/github-limit", headers=member)).json()
    assert again["callers"][0]["label"] == "Quarterly plan"
    assert (await client.get("/v1/ae/github-limit")).status_code == 401


REPO = "contoso/web"
GIT = {"AE_GITHUB_TOKEN": TOKEN, "AE_GIT_REPOS": REPO}


async def test_a_background_git_load_stops_at_the_reserve_and_a_press_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json={"data": None}, headers=headers(4400, "graphql"))

    monkeypatch.setattr(git_center, "_settings_for", lambda *_: git_center.Settings(GIT))
    transport = httpx.MockTransport(answer)
    git_center.reset_cache()
    # 598 left, and the five calls this load may make are claimed (two for the repo, three pages
    # of the account's community search): it goes on.
    github_budget.note(TOKEN, headers(4402, "graphql"))
    await git_center.overview(transport=transport)
    assert "/graphql" in asked
    assert not github_budget._claimed
    assert [label for _, label, _ in github_callers.top(TOKEN)] == [github_callers.GIT_CARD]
    # 504 left: the five would eat into the reserve, two would not.
    asked.clear()
    git_center.reset_cache()
    github_budget.note(TOKEN, headers(4496, "graphql"))
    held = await git_center.overview(transport=transport)
    assert "/graphql" not in asked
    assert "kept for merges" in held["error"] and TOKEN not in json.dumps(held)
    assert not github_budget._claimed
    await git_center.overview(fresh=True, transport=transport)
    assert "/graphql" in asked
    git_center.reset_cache()


@pytest.mark.parametrize(
    ("repos", "view_only", "calls"),
    [
        ("contoso/web", "", 2 + 3),
        ("contoso/web,contoso/api", "", 4 + 3),
        ("contoso/web,fabrikam/app", "", 4 + 6),
        ("contoso/web,fabrikam/app", "fabrikam/app", 4 + 3),  # never searched
        ("contoso/web,contoso/product-feedback", "", 4 + 3 + 3),  # and its form
    ],
)
async def test_a_load_claims_every_graphql_call_it_can_make(
    monkeypatch: pytest.MonkeyPatch, repos: str, view_only: str, calls: int
) -> None:
    claimed: list[int] = []
    monkeypatch.setattr(github_budget, "claim", lambda _t, n, _r: claimed.append(n))
    rate_limit(monkeypatch)
    answer = httpx.MockTransport(lambda _request: httpx.Response(200, json={"data": None}))
    env = GIT | {"AE_GIT_REPOS": repos, "AE_GIT_VIEW_ONLY": view_only}
    await git_center.load(git_center.Settings(env), transport=answer)
    assert claimed == [calls]


async def test_a_press_that_joins_a_held_back_load_reads_for_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    started, gate = asyncio.Event(), asyncio.Event()

    async def rate(_request: httpx.Request) -> httpx.Response:
        started.set()
        await gate.wait()
        return httpx.Response(200, json=counts(graphql=4600))

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json={"data": None})

    monkeypatch.setattr(github, "RATE_TRANSPORT", httpx.MockTransport(rate))
    monkeypatch.setattr(git_center, "_settings_for", lambda *_: git_center.Settings(GIT))
    git_center.reset_cache()
    transport = httpx.MockTransport(answer)
    background = asyncio.create_task(git_center.overview(transport=transport))
    await asyncio.wait_for(started.wait(), 5)
    press = asyncio.create_task(git_center.overview(fresh=True, transport=transport))
    await asyncio.sleep(0)
    gate.set()
    assert "kept for merges" in (await background)["error"]
    assert "kept for merges" not in ((await press)["error"] or "")
    assert "/graphql" in asked
    git_center.reset_cache()


# ── GET /rate_limit (2026-12-23) ─────────────────────────────────────


def counts(core: int = 100, graphql: int = 200, minutes: int = 30) -> dict[str, Any]:
    reset = int(time.time()) + minutes * 60
    return {
        "resources": {
            name: {"limit": 5000, "used": used, "remaining": 5000 - used, "reset": reset}
            for name, used in (("core", core), ("graphql", graphql))
        }
    }


def rate_limit(monkeypatch: pytest.MonkeyPatch, answer: Any = None) -> list[httpx.Request]:
    """Answer the read with *answer* (a body, a response or an error); the requests made."""
    asked: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        got = counts() if answer is None else answer
        if isinstance(got, Exception):
            raise got
        return got if isinstance(got, httpx.Response) else httpx.Response(200, json=got)

    monkeypatch.setattr(github, "RATE_TRANSPORT", httpx.MockTransport(reply))
    return asked


def used(resource: str = "core") -> Any:
    return github_budget.view(TOKEN, None, resource)["used"]  # type: ignore[arg-type]


async def read() -> None:
    await github.read_rate_limit(TOKEN, github.API_URL)


async def read_to_the_end() -> None:
    """With counts at hand :func:`read` does not wait for what it started."""
    await read()
    await github._rate_reads[TOKEN]


def a_minute_later(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = time.monotonic  # it goes on: the event loop reads it too
    monkeypatch.setattr(github_budget.time, "monotonic", lambda: clock() + 61)


async def test_the_read_keeps_both_counters(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = rate_limit(monkeypatch)
    await read()
    assert (used(), used("graphql")) == (100, 200)
    assert [r.url.path for r in asked] == ["/rate_limit"]
    assert asked[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert github_callers.top(TOKEN) == []  # the read is free: nobody's call


async def test_a_window_with_another_refill_is_kept_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    github_budget.note(TOKEN, headers(4000, minutes=20))
    rate_limit(monkeypatch, counts(core=10, minutes=30))
    await read()
    assert len(github_budget._windows[TOKEN]) == 2
    assert used() == 4000


@pytest.mark.parametrize(
    "body",
    [
        [],
        {},
        {"resources": []},
        {"resources": {"core": None, "graphql": "x"}},
        {"resources": {"core": {"limit": 5000}}},
        {"resources": {"core": {"limit": "5000", "remaining": "1", "reset": "1"}}},
        {"resources": {"core": {"limit": 0, "remaining": 0, "reset": int(time.time()) + 600}}},
        {"resources": {"core": {"limit": 5000, "remaining": 1, "reset": 1}}},
        httpx.Response(200, text="not json"),
    ],
)
async def test_a_bad_body_is_ignored(monkeypatch: pytest.MonkeyPatch, body: Any) -> None:
    asked = rate_limit(monkeypatch, body)
    await read()
    assert asked and (used(), used("graphql")) == (None, None)


async def test_the_good_half_of_a_partial_body_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    rate_limit(monkeypatch, {"resources": {"graphql": counts()["resources"]["graphql"]}})
    await read()
    assert (used(), used("graphql")) == (None, 200)


async def test_one_read_a_minute_and_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []
    gate = asyncio.Event()

    async def reply(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        await gate.wait()
        return httpx.Response(200, json=counts())

    monkeypatch.setattr(github, "RATE_TRANSPORT", httpx.MockTransport(reply))
    callers = [asyncio.create_task(read()) for _ in range(5)]
    await asyncio.sleep(0.05)
    assert len(asked) == 1 and not any(task.done() for task in callers)
    gate.set()
    await asyncio.gather(*callers)
    assert used("graphql") == 200
    github_budget._windows.clear()  # even with nothing kept, the minute holds
    await read()
    assert len(asked) == 1
    a_minute_later(monkeypatch)
    await read()
    assert len(asked) == 2


async def test_no_read_while_githubs_answers_give_both(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = rate_limit(monkeypatch)
    github_budget.note(TOKEN, headers(1))
    github_budget.note(TOKEN, headers(1, "graphql"))
    await read()
    assert asked == []
    a_minute_later(monkeypatch)
    await read_to_the_end()
    assert len(asked) == 1


@pytest.mark.parametrize("jump", [-1800, 1000])
async def test_a_changed_clock_neither_stops_nor_doubles_the_read(
    monkeypatch: pytest.MonkeyPatch, jump: int
) -> None:
    asked = rate_limit(monkeypatch)
    await read()
    now = time.time()
    monkeypatch.setattr(github_budget.time, "time", lambda: now + jump)
    await read()
    assert len(asked) == 1
    a_minute_later(monkeypatch)
    await read_to_the_end()
    assert len(asked) == 2


async def test_with_counts_at_hand_nobody_waits_for_the_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = asyncio.Event()

    async def reply(_request: httpx.Request) -> httpx.Response:
        await gate.wait()
        return httpx.Response(200, json=counts(core=300, graphql=400))

    monkeypatch.setattr(github, "RATE_TRANSPORT", httpx.MockTransport(reply))
    github_budget.note(TOKEN, headers(100))
    github_budget.note(TOKEN, headers(200, "graphql"))
    a_minute_later(monkeypatch)
    await asyncio.wait_for(read(), 1)
    assert (used(), used("graphql")) == (100, 200)
    # It goes on by itself.
    gate.set()
    await github._rate_reads[TOKEN]
    assert (used(), used("graphql")) == (300, 400)


async def test_the_git_card_decides_on_the_fresh_count_not_the_last_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json={"data": None})

    monkeypatch.setattr(git_center, "_settings_for", lambda *_: git_center.Settings(GIT))
    git_center.reset_cache()
    github_budget.note(TOKEN, headers(100))
    github_budget.note(TOKEN, headers(200, "graphql"))
    a_minute_later(monkeypatch)
    # Chats used nearly all of it since; both counts are known, so only a wait shows it.

    async def slow(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.3)
        return httpx.Response(200, json=counts(core=100, graphql=4900))

    monkeypatch.setattr(github, "RATE_TRANSPORT", httpx.MockTransport(slow))
    held = await git_center.overview(transport=httpx.MockTransport(answer))
    assert "kept for merges" in held["error"] and "/graphql" not in asked
    git_center.reset_cache()


async def test_without_counts_the_wait_is_short_and_the_read_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert github.RATE_WAIT_S <= 2
    gate = asyncio.Event()

    async def reply(_request: httpx.Request) -> httpx.Response:
        await gate.wait()
        return httpx.Response(200, json=counts())

    monkeypatch.setattr(github, "RATE_TRANSPORT", httpx.MockTransport(reply))
    monkeypatch.setattr(github, "RATE_WAIT_S", 0.05)
    await asyncio.wait_for(read(), 1)
    assert used() is None
    gate.set()
    await github._rate_reads[TOKEN]
    assert used() == 100


async def test_one_counter_heard_is_not_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = rate_limit(monkeypatch)
    github_budget.note(TOKEN, headers(1))
    await read()
    assert len(asked) == 1


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError(f"refused, sent Bearer {TOKEN}"),
        httpx.Response(401, json=counts()),
        httpx.Response(403, json=counts()),
        httpx.Response(429, json=counts()),
        httpx.Response(503, json=counts()),
    ],
)
async def test_a_failed_read_changes_nothing_and_waits_a_minute(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failure: Any
) -> None:
    caplog.set_level(logging.DEBUG)
    github_budget.note(TOKEN, headers(7))
    asked = rate_limit(monkeypatch, failure)
    await read()
    await read()
    assert len(asked) == 1
    assert (used(), used("graphql")) == (7, None)
    assert "/rate_limit" in caplog.text and TOKEN not in caplog.text
    a_minute_later(monkeypatch)
    await read()
    assert len(asked) == 2


async def test_a_slow_read_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    assert github.RATE_TIMEOUT_S <= 5

    async def never(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return httpx.Response(200, json=counts())

    monkeypatch.setattr(github, "RATE_TRANSPORT", httpx.MockTransport(never))
    monkeypatch.setattr(github, "RATE_TIMEOUT_S", 0.05)
    await asyncio.wait_for(read(), 3)
    assert used() is None


async def test_the_route_reads_before_it_answers(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = rate_limit(monkeypatch)
    got = (await client.get("/v1/ae/github-limit")).json()
    assert (got["used"], got["graphql"]["used"]) == (100, 200)
    assert len(asked) == 1


async def test_the_git_card_reads_before_it_decides_on_the_reserve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, json={"data": None})

    reads = rate_limit(monkeypatch, counts(graphql=4600))
    monkeypatch.setattr(git_center, "_settings_for", lambda *_: git_center.Settings(GIT))
    git_center.reset_cache()
    held = await git_center.overview(transport=httpx.MockTransport(answer))
    assert len(reads) == 1 and "/graphql" not in asked
    assert "kept for merges" in held["error"]
    # A person's refresh is never held back, so it has nothing to ask.
    github_budget.reset()
    await git_center.overview(fresh=True, transport=httpx.MockTransport(answer))
    assert len(reads) == 1 and "/graphql" in asked
    git_center.reset_cache()
