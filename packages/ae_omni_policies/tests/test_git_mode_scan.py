"""The background scan reads each chat's tracked list without calling GitHub.

The runner is a fake that counts the ``gh`` calls each panel read would make: none for the
short read (``tracked_only``), one per tracked pull request and one for the branch for a full
one. The store half of a pass is in ``test_git_mode.py``.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from test_prs import pr_url

from ae_omni_policies import (
    finished,
    git_mode,
    git_mode_created,
    git_mode_scan,
    labels,
    prs,
    tracked_read,
)

#: A full answer that reached GitHub: an empty list in it is a fact.
REACHED = {"available": True, "authenticated": True, "repo": {"name_with_owner": "acme/app"}}


class Runner:
    """Every chat's runner: registries, branches with an unrecorded pull request, failures."""

    def __init__(self) -> None:
        self.registry: dict[str, list[str]] = {}
        self.branch: dict[str, str] = {}  # what only the full read finds
        self.fails: dict[str, int] = {}  # status of every read
        self.full_fails: dict[str, int] = {}  # status of the full read alone
        self.refused: set[str] = set()  # the full read answers 200, but gh was refused
        self.hold: dict[str, asyncio.Event] = {}  # the full read waits here
        self.old = False  # predates the flag: ignores it and answers in full
        self.gh = 0
        self.full: list[str] = []
        self.short: list[str] = []
        self.rows: list[Any] = []

    def chat(self, number: int, urls: list[str] | None = None, **extra: Any) -> str:
        row = {"id": f"{number:032x}", "labels": {}, "archived": False, "title": "Chat"}
        self.rows.append(SimpleNamespace(**(row | {"task_summary": None} | extra)))
        self.registry[row["id"]] = list(urls or [])
        return row["id"]

    async def call(self, _app: Any, method: str, path: str, headers: Any) -> httpx.Response:
        answer = self.answer(path)
        if "tracked_only" not in path and path.split("/")[3] in self.hold:
            await self.hold[path.split("/")[3]].wait()
        return answer

    def answer(self, path: str) -> httpx.Response:
        sid = path.split("/")[3]
        short = "tracked_only=true" in path and not self.old
        (self.short if short else self.full).append(sid)
        failed = self.fails.get(sid) or (None if short else self.full_fails.get(sid))
        if failed:
            return httpx.Response(failed, json={})
        listed = self.registry[sid]
        if not short:
            self.gh += 1 + len(listed)
            if not listed and sid in self.branch:
                listed.append(self.branch[sid])
        extra: dict[str, Any] = {"tracked_only": True}
        if not short:
            extra = REACHED | ({"authenticated": False} if sid in self.refused else {})
        found = [{"url": url, "relationship": "attached"} for url in listed]
        return httpx.Response(200, json={"prs": found} | extra)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(tracked_read, "time", SimpleNamespace(monotonic=lambda: now[0]))
    tracked_read.full_reads.reset()
    return now


@pytest.fixture
def runner(
    ae_stores: dict[str, Any], monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> Runner:
    box = Runner()
    monkeypatch.setattr(
        git_mode_scan.sessions, "list_every_top_level", lambda **_kw: (box.rows, False)
    )
    monkeypatch.setattr(git_mode_scan.merge_watch, "_call", box.call)
    monkeypatch.setattr(git_mode_created, "_quiet_check", lambda _sid, _pull: (False, True))
    return box


class Identity:
    async def headers(self, session_id: str) -> dict[str, str]:
        return {}


async def scan(quiet_too: bool = False) -> dict[str, Any]:
    return await git_mode_scan.scan_once(
        SimpleNamespace(),  # type: ignore[arg-type]
        Identity(),  # type: ignore[arg-type]
        quiet_too=quiet_too,
    )


def trackers(url: str) -> list[str]:
    with git_mode.shared_state().locked() as data:
        return sorted(data["floors"].get(url, {}).get("trackers", []))


async def test_sixty_passes_over_130_pull_requests_make_no_github_call(
    runner: Runner, clock: list[float]
) -> None:
    lead = runner.chat(1, [pr_url(n) for n in range(1, 131)])
    for _ in range(60):
        counts = await scan()
        clock[0] += 60
    assert runner.gh == 0 and runner.full == [] and len(runner.short) == 60
    assert counts["pull_requests"] == 130 and counts["unread"] == 0
    assert trackers(pr_url(130)) == [lead]


async def test_a_first_pass_over_500_chats_is_capped(runner: Runner) -> None:
    for n in range(500):
        runner.chat(n, [pr_url(n + 1)] if n % 2 else [])
    counts = await scan(quiet_too=True)
    assert len(runner.short) == 500
    assert len(runner.full) == tracked_read.FULL_PER_PASS == runner.gh
    # The empty lists nobody checked yet are unread, not empty.
    assert counts["unread"] == 250 - tracked_read.FULL_PER_PASS


async def test_the_empty_chats_take_turns_and_wait_ten_minutes(
    runner: Runner, clock: list[float]
) -> None:
    chats = [runner.chat(n) for n in range(7)]
    unread = []
    for _ in range(10):
        unread.append((await scan())["unread"])
        clock[0] += 60
    assert sorted(runner.full) == sorted(chats)  # each once in ten minutes, however many passes
    assert unread[:3] == [2, 0, 0]
    await scan()  # ten minutes after the first pass: its five are due again
    assert len(runner.full) == 12 and sorted(runner.full[7:]) == sorted(runner.full[:5])


async def test_a_pull_request_known_from_the_branch_is_found_once(
    runner: Runner, clock: list[float]
) -> None:
    sid = runner.chat(1)
    runner.branch[sid] = pr_url(9)
    await scan()
    assert trackers(pr_url(9)) == [sid] and len(runner.full) == 1
    clock[0] += 3600
    await scan()  # the full read recorded it, so the short one has it now
    assert trackers(pr_url(9)) == [sid] and len(runner.full) == 1


async def test_a_closed_chats_empty_list_gets_no_full_read_and_keeps_its_records(
    runner: Runner,
) -> None:
    archived = runner.chat(1, [pr_url(5)], archived=True)
    closed = runner.chat(2, [pr_url(5)], labels={labels.STATUS: labels.REFERENCE})
    await scan(quiet_too=True)
    runner.registry = {archived: [], closed: []}
    await scan(quiet_too=True)
    assert len(runner.short) == 4 and runner.full == []
    assert trackers(pr_url(5)) == [archived, closed]


async def test_a_quiet_run_not_yet_judged_is_looked_up(
    runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    run, old = runner.chat(1, archived=True), runner.chat(2, archived=True)
    runner.branch = {run: pr_url(9), old: pr_url(8)}

    async def pending() -> set[str]:
        return {run}

    monkeypatch.setattr(git_mode_scan, "_pending_quiet_runs", pending)
    await scan(quiet_too=True)
    assert runner.full == [run] and trackers(pr_url(9)) == [run]


async def test_a_full_read_that_could_not_ask_github_clears_nothing(
    runner: Runner, clock: list[float]
) -> None:
    sid = runner.chat(1, [pr_url(5)])
    await scan()
    runner.registry[sid] = []
    runner.refused.add(sid)
    assert (await scan())["unread"] == 1
    assert trackers(pr_url(5)) == [sid] and runner.full == [sid]
    clock[0] += tracked_read.FULL_EVERY_S
    runner.refused.clear()
    assert (await scan())["unread"] == 0 and trackers(pr_url(5)) == []


async def test_new_empty_chats_cannot_push_an_older_one_back(
    runner: Runner, clock: list[float]
) -> None:
    old = [runner.chat(n) for n in range(12)]
    for n in range(3):  # ceil(12 / 5) passes
        await scan()
        clock[0] += 60
        for new in range(5):  # newest first, as the store lists them
            runner.rows.insert(0, runner.rows.pop(runner.rows.index(_row(runner, n, new))))
    assert set(old) <= set(runner.full)


def _row(runner: Runner, batch: int, new: int) -> Any:
    runner.chat(1000 + batch * 10 + new)
    return runner.rows[-1]


async def test_a_good_empty_look_lasts_an_hour(runner: Runner, clock: list[float]) -> None:
    sid = runner.chat(1)
    assert (await scan())["unread"] == 0
    runner.full_fails[sid] = 503
    clock[0] += 60
    assert (await scan())["unread"] == 0  # known, and not due
    tracked_read.full_reads._chats[sid].due = clock[0] + 9999
    clock[0] += tracked_read.KNOWN_S
    assert (await scan())["unread"] == 1


async def test_two_passes_at_once_share_no_chat_and_keep_the_new_find(runner: Runner) -> None:
    """The slow pass read an empty list; the pull request found meanwhile keeps its tracker."""
    chats = [runner.chat(n) for n in range(10)]
    slow = chats[0]
    runner.hold[slow] = asyncio.Event()
    first = asyncio.create_task(scan())
    while slow not in runner.full:
        await asyncio.sleep(0)
    runner.registry[slow].append(pr_url(9))  # the agent opens one
    await scan()
    assert trackers(pr_url(9)) == [slow]
    runner.hold[slow].set()
    await first
    assert trackers(pr_url(9)) == [slow]
    assert sorted(runner.full) == sorted(chats)  # five each, nobody twice


async def test_a_look_that_was_overtaken_clears_nothing(
    runner: Runner, clock: list[float]
) -> None:
    sid = runner.chat(1, [pr_url(5)])
    await scan()
    runner.registry[sid] = []
    runner.hold[sid] = asyncio.Event()
    first = asyncio.create_task(scan())
    while sid not in runner.full:
        await asyncio.sleep(0)
    assert tracked_read.full_reads.start_now(sid) is None  # within the minute
    clock[0] += tracked_read.WAITING_EVERY_S
    assert tracked_read.full_reads.start_now(sid) is not None
    runner.hold[sid].set()
    await first
    assert trackers(pr_url(5)) == [sid] and not tracked_read.full_reads.known(sid)


async def test_a_hanging_full_read_ends_and_holds_nothing_back(
    runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tracked_read, "FULL_TIMEOUT_S", 0.5)
    stuck, found, lead = runner.chat(1), runner.chat(2), runner.chat(3, [pr_url(5)])
    runner.branch[found] = pr_url(9)
    runner.hold[stuck] = asyncio.Event()
    running = asyncio.create_task(scan())
    while stuck not in runner.full:
        await asyncio.sleep(0)
    assert trackers(pr_url(5)) == [lead]  # recorded before the full reads
    assert (await running)["unread"] == 1
    assert trackers(pr_url(9)) == [found] and not tracked_read.full_reads.known(stuck)


async def test_a_cancelled_pass_leaves_the_chat_unread(runner: Runner) -> None:
    sid = runner.chat(1)
    runner.hold[sid] = asyncio.Event()
    running = asyncio.create_task(scan())
    while sid not in runner.full:
        await asyncio.sleep(0)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert (await scan())["unread"] == 1 and runner.full == [sid]


async def test_a_list_of_another_forge_is_not_empty(runner: Runner) -> None:
    sid = runner.chat(1, [pr_url(5)])
    await scan()
    runner.registry[sid] = ["https://gitlab.com/a/b/-/merge_requests/1"]
    counts = await scan()
    assert runner.full == [] and counts["unread"] == 0 and trackers(pr_url(5)) == [sid]


async def test_the_finished_list_shows_a_closed_chat_as_before(runner: Runner) -> None:
    runner.chat(1, labels={labels.STATUS: labels.REFERENCE})
    failed = runner.chat(2)
    runner.full_fails[failed] = 503

    async def fetch(path: str) -> httpx.Response:
        return runner.answer(path)

    async def state(repo: str, number: int) -> str:
        return "open"

    found = [{"conv": row} for row in runner.rows]
    assert await finished._pull_chips(found, fetch, state) == ({}, {failed})


@pytest.mark.parametrize("status", [400, 404, 500, 503])
@pytest.mark.parametrize("old", [True, False])
async def test_a_failed_read_keeps_the_records_with_and_without_the_flag(
    runner: Runner, status: int, old: bool
) -> None:
    runner.old = old
    sid = runner.chat(1, [pr_url(5)])
    await scan()
    assert trackers(pr_url(5)) == [sid]
    runner.fails[sid] = status
    counts = await scan()
    assert counts["unread"] == 1 and trackers(pr_url(5)) == [sid]


async def test_a_failed_full_read_is_unknown_never_empty(
    runner: Runner, clock: list[float]
) -> None:
    """An empty short list whose branch look failed drops nothing, on that pass or the next."""
    sid = runner.chat(1, [pr_url(5)])
    await scan()
    runner.registry[sid], runner.full_fails[sid] = [], 503
    for _ in range(3):
        assert (await scan())["unread"] == 1
        assert trackers(pr_url(5)) == [sid]
        clock[0] += 60
    assert len(runner.full) == 1
    runner.full_fails.clear()
    clock[0] += 600
    assert (await scan())["unread"] == 0
    assert trackers(pr_url(5)) == []  # read in full, and it tracks nothing now


async def test_an_older_runner_answers_in_full_and_is_not_asked_twice(runner: Runner) -> None:
    runner.old = True
    lead, empty = runner.chat(1, [pr_url(5)]), runner.chat(2)
    counts = await scan()
    assert runner.full == [lead, empty] and counts["unread"] == 0
    assert trackers(pr_url(5)) == [lead]


async def test_the_merge_watcher_counts_one_pass_for_all_its_chats(
    runner: Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import merge_watch

    now = merge_watch.time.time()
    tracking = runner.chat(500, [pr_url(5)], updated_at=now)
    for n in range(prs.MAX_SESSIONS * 2 + 10):
        runner.chat(n, updated_at=now)
    held = {
        "ae.role": "reviewer",
        "ae.orch": tracking,
        "ae.repo": pr_url(5).split("/pull/")[0][19:],
    }
    runner.rows[-1].title, runner.rows[-1].labels = "Review PR 5 round 1", held
    monkeypatch.setattr(merge_watch.sessions, "list_top_level", lambda: runner.rows)
    found = await merge_watch.discover_live(SimpleNamespace(), Identity(), set())  # type: ignore[arg-type]
    assert len(runner.full) == tracked_read.FULL_PER_PASS
    assert found.by_url == {pr_url(5): [tracking, runner.rows[-1].id]}  # one by its title
    assert found.read == {tracking, *runner.full}  # the unchecked ones keep their place
