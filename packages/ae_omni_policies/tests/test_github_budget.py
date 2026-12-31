"""The count of GitHub's hourly limit and its warning (``github_budget.py``)."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from ae_omni_policies import github, github_budget

START = 1_798_000_000.0
RESET = int(START + 3600)
TOKEN = "t"


@pytest.fixture(autouse=True)
def _empty() -> Iterator[None]:
    github_budget.reset()
    yield
    github_budget.reset()


def headers(used: int, reset: int = RESET, limit: int = 5000, resource: str = "core"):
    return {
        "x-ratelimit-resource": resource,
        "x-ratelimit-limit": str(limit),
        "x-ratelimit-remaining": str(limit - used),
        "x-ratelimit-reset": str(reset),
    }


def fill(per_minute: int, minutes: int, first: int = 0) -> float:
    """Steady use from the start of the hour; returns the time of the last answer."""
    at = START
    for minute in range(minutes + 1):
        at = START + minute * 60
        github_budget.note(TOKEN, headers(first + per_minute * minute), at)
    return at


def test_half_gone_early_warns_and_says_when_it_runs_out() -> None:
    at = fill(per_minute=119, minutes=21, first=1)
    got = github_budget.view(TOKEN, at)
    assert got["warn"] is True
    assert (got["limit"], got["used"], got["remaining"]) == (5000, 2500, 2500)
    # 2,500 left at 119 a minute is 21 more minutes.
    assert got["runs_out_at"] == pytest.approx(at + 21 * 60, abs=30)
    assert got["resets_at"] == RESET


def test_a_pace_that_lasts_to_the_refill_does_not_warn() -> None:
    at = fill(per_minute=60, minutes=50)
    got = github_budget.view(TOKEN, at)
    assert (got["used"], got["warn"], got["runs_out_at"]) == (3000, False, None)


def test_a_fast_start_under_half_does_not_warn_yet() -> None:
    at = fill(per_minute=200, minutes=5)
    got = github_budget.view(TOKEN, at)
    assert got["warn"] is False
    assert got["runs_out_at"] is not None


def test_a_burst_that_stopped_clears_the_warning() -> None:
    at = fill(per_minute=300, minutes=10)
    assert github_budget.view(TOKEN, at)["warn"] is True
    for minute in range(1, 13):
        github_budget.note(TOKEN, headers(3000 + minute), at + minute * 60)
    assert github_budget.view(TOKEN, at + 12 * 60)["warn"] is False


def test_an_empty_limit_warns_until_the_refill_and_no_longer() -> None:
    github_budget.note(TOKEN, headers(5000), START + 1800)
    got = github_budget.view(TOKEN, START + 1900)
    assert (got["warn"], got["remaining"], got["runs_out_at"]) == (True, 0, int(START + 1900))
    assert github_budget.view(TOKEN, RESET + 1.0)["warn"] is False
    assert github_budget.view(TOKEN, RESET + 1.0)["used"] is None


def test_the_fullest_of_two_counts_is_the_answer() -> None:
    github_budget.note(TOKEN, headers(296, RESET), START + 60)
    github_budget.note(TOKEN, headers(436, RESET - 330), START + 61)
    github_budget.note(TOKEN, headers(297, RESET), START + 62)
    assert github_budget.view(TOKEN, START + 63)["used"] == 436


def test_the_count_that_runs_out_first_warns_even_when_another_is_fuller() -> None:
    for minute in range(11):
        at = START + 1800 + minute * 60
        github_budget.note(TOKEN, headers(2600, int(START + 2580)), at)
        github_budget.note(TOKEN, headers(1300 + 130 * minute, RESET), at)
    got = github_budget.view(TOKEN, START + 2400)
    assert (got["warn"], got["used"], got["resets_at"]) == (True, 2600, RESET)


def test_a_burst_after_an_idle_gap_warns_at_once() -> None:
    github_budget.note(TOKEN, headers(100), START + 1800)
    github_budget.note(TOKEN, headers(3000), START + 2460)
    assert github_budget.view(TOKEN, START + 2460)["warn"] is True


def test_a_late_answer_never_lowers_the_count() -> None:
    github_budget.note(TOKEN, headers(400), START + 60)
    github_budget.note(TOKEN, headers(390, RESET + 1), START + 61)
    assert github_budget.view(TOKEN, START + 62)["used"] == 400


@pytest.mark.parametrize(
    "bad",
    [
        {},
        headers(10, resource="graphql"),
        {**headers(10), "x-ratelimit-remaining": "many"},
        {**headers(10), "x-ratelimit-limit": "0"},
        headers(10, reset=int(START - 5)),
        headers(10, reset=int(START + 90_000)),
        {**headers(10), "x-ratelimit-reset": "9" * 5000},
    ],
)
def test_other_answers_are_ignored(bad: dict[str, str]) -> None:
    github_budget.note(TOKEN, bad, START)
    assert github_budget.view(TOKEN, START)["limit"] is None


def test_one_reading_keeps_its_warning_instead_of_dropping_it_a_minute_later() -> None:
    github_budget.note(TOKEN, headers(2500), START + 1200)
    for later in (0, 59, 61, 300):
        assert github_budget.view(TOKEN, START + 1200 + later)["warn"] is True


def test_a_token_out_of_use_is_forgotten_after_its_refill() -> None:
    github_budget.note("old", headers(10), START + 60)
    github_budget.note(TOKEN, headers(10, RESET + 3600), RESET + 60.0)
    assert set(github_budget._windows) == {TOKEN}


def test_counts_are_kept_per_token() -> None:
    github_budget.note("other", headers(4000), START + 60)
    assert github_budget.view(TOKEN, START + 61)["used"] is None


def test_the_pace_follows_the_warning_then_keeps_the_last_calls() -> None:
    assert github_budget.pace(TOKEN, START) == "full"
    at = fill(per_minute=119, minutes=21, first=1)
    assert github_budget.pace(TOKEN, at) == "slow"
    github_budget.note(TOKEN, headers(4499), at + 1)
    assert github_budget.pace(TOKEN, at + 1) == "slow"
    github_budget.note(TOKEN, headers(4500), at + 2)
    assert github_budget.pace(TOKEN, at + 2) == "reserve"
    # However slow the pace is now, and until the refill, not after it.
    assert github_budget.pace(TOKEN, RESET - 1.0) == "reserve"
    assert github_budget.pace(TOKEN, RESET + 1.0) == "full"


def test_a_small_limit_keeps_a_share_not_500_calls() -> None:
    github_budget.note(TOKEN, headers(2, limit=60), START + 60)
    assert github_budget.pace(TOKEN, START + 61) == "full"
    github_budget.note(TOKEN, headers(54, limit=60), START + 62)
    assert github_budget.pace(TOKEN, START + 63) == "reserve"


def test_either_count_can_reach_the_reserve() -> None:
    github_budget.note(TOKEN, headers(100, RESET), START + 60)
    github_budget.note(TOKEN, headers(4600, RESET - 330), START + 61)
    assert github_budget.pace(TOKEN, START + 62) == "reserve"
    assert "It refills in 53 minutes." in github_budget.reserve_text(TOKEN, START + 62)


def test_reads_that_start_together_cannot_pass_the_reserve() -> None:
    github_budget.note(TOKEN, headers(4460), START + 3000)
    started = 0
    while github_budget.pace(TOKEN, START + 3001) != "reserve":
        github_budget.claim(TOKEN, 4)
        started += 1
    assert started == 10  # 540 left: 40 calls, then only the 500 kept
    for _ in range(started):
        github_budget.release(TOKEN, 4)
    assert github_budget.pace(TOKEN, START + 3001) != "reserve"
    assert not github_budget._claimed


async def test_every_client_answer_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(github_budget.time, "time", lambda: START + 60)

    def answer(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"login": "someone"}, headers=headers(12))

    settings = github.GitHubSettings(token=TOKEN)
    async with github.GitHubClient(settings, transport=httpx.MockTransport(answer)) as client:
        await client._http.get("/user")
    assert github_budget.view(TOKEN)["used"] == 12


async def test_the_route_answers_from_memory(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AE_GITHUB_TOKEN", TOKEN)
    now = github_budget.time.time()
    github_budget.note(TOKEN, headers(5000, reset=int(now + 900)), now)
    got = (await client.get("/v1/ae/github-limit")).json()
    assert (got["warn"], got["used"], got["remaining"]) == (True, 5000, 0)
    assert TOKEN not in got.values()
    monkeypatch.delenv("AE_GITHUB_TOKEN")
    assert (await client.get("/v1/ae/github-limit")).json()["warn"] is False
