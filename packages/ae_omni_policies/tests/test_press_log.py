"""The press log (2026-12-12): the file itself, and one line from each owner write route.

The route tests reuse ``test_git_mode``'s environment (its autouse ``_env``) and
``test_prs``'s GitHub mocks.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from test_git_mode import (  # noqa: F401 (_env is an autouse fixture)
    BROWSER,
    URL,
    _env,
    _filed,
    _scan,
    _session,
    _tracked_pull,
    gpull,
)
from test_prs import GH, NEW_SHA, REPO, SHA, mock_card

from ae_omni_policies import press_log
from ae_omni_policies import router as router_module

CLIENT = {**BROWSER, "User-Agent": "PressTest/1.0 (" + "x" * 200 + ")"}
PR = REPO.lower() + "#5"


@pytest.fixture(autouse=True)
def _log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "press.jsonl"
    monkeypatch.setenv(press_log.FILE_ENV, str(path))
    return path


async def _drained() -> list[dict[str, Any]]:
    """Wait for the log writes the routes started without awaiting."""
    while router_module._PRESS_TASKS:
        await asyncio.gather(*list(router_module._PRESS_TASKS))
        # gather of tasks that already ended returns without yielding: let their discard run.
        await asyncio.sleep(0)
    return press_log.read()


async def _only(route: str) -> dict[str, Any]:
    await _drained()
    rows = [r for r in press_log.read() if r["route"] == route]
    assert len(rows) == 1, press_log.read()
    return rows[0]


@pytest.fixture(scope="module")
def _left_by_a_closed_loop() -> Iterator[None]:
    """A finished write still in the set. Module scope: set up before the per-test reset."""
    loop = asyncio.new_event_loop()
    task = loop.create_task(asyncio.sleep(0))
    loop.run_until_complete(task)
    loop.close()
    router_module._PRESS_TASKS.add(task)
    yield
    router_module._PRESS_TASKS.discard(task)


async def test_a_write_left_by_a_closed_loop_does_not_hang_the_drain(
    _left_by_a_closed_loop: None,
) -> None:
    # Checked before draining: with the task still there the drain would never end.
    assert not router_module._PRESS_TASKS
    assert await _drained() == []


@pytest.mark.timeout(10)
async def test_a_write_that_ended_a_moment_ago_does_not_hang_the_drain() -> None:
    """The set is emptied by a callback that runs one loop pass after the task ends."""
    task = asyncio.create_task(asyncio.sleep(0))
    router_module._PRESS_TASKS.add(task)
    task.add_done_callback(router_module._PRESS_TASKS.discard)
    while not task.done():
        await asyncio.sleep(0)
    assert task in router_module._PRESS_TASKS  # ended, its callback has not run yet
    assert await _drained() == []
    assert not router_module._PRESS_TASKS


# ── the file ────────────────────────────────────────────────────────────


def test_entries_read_back_newest_first_and_bad_lines_are_skipped(_log: Path) -> None:
    for n in range(3):
        press_log.record({"n": n})
    with _log.open("a") as handle:
        handle.write("not json\n")
    assert [r["n"] for r in press_log.read()] == [2, 1, 0]
    assert [r["n"] for r in press_log.read(limit=2)] == [2, 1]


def test_past_two_megabytes_the_newest_half_stays_and_it_is_still_jsonl(
    _log: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(press_log, "MAX_BYTES", 2000)
    for n in range(60):
        press_log.record({"n": n, "pad": "p" * 40})
    rows = press_log.read(limit=1000)
    assert rows[0]["n"] == 59 and len(rows) < 60
    assert [r["n"] for r in rows] == sorted((r["n"] for r in rows), reverse=True)
    assert all(json.loads(line) for line in _log.read_text().splitlines())
    assert _log.stat().st_size <= 2000 + 100
    assert not _log.with_name("press.jsonl.tmp").exists()


def test_the_real_limit_is_two_megabytes() -> None:
    assert press_log.MAX_BYTES == 2 * 1024 * 1024


def test_an_unwritable_path_does_not_raise(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(press_log.FILE_ENV, str(tmp_path / "missing-dir" / "p.jsonl"))
    press_log.record({"n": 1})
    assert "not written" in caplog.text
    assert press_log.read() == []


def test_an_empty_env_means_no_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(press_log.FILE_ENV, "")
    monkeypatch.chdir(tmp_path)
    press_log.record({"n": 1})
    assert press_log.log_path() is None
    assert press_log.read() == []
    assert os.listdir(tmp_path) == []


# ── the routes ──────────────────────────────────────────────────────────


def _client_fields(row: dict[str, Any]) -> None:
    assert row["client"]["user_agent"] == CLIENT["User-Agent"][:160]
    assert len(row["client"]["user_agent"]) == 160
    assert row["client"]["origin"] == "omnigent://internal"
    assert row["client"]["sec_fetch_site"] == "same-origin"
    assert "at" in row and row["at"].endswith("Z")
    assert row["auth"] == "cookie"


async def test_ready_writes_one_entry(client: httpx.AsyncClient) -> None:
    with respx.mock(assert_all_called=False) as mock:
        routes = mock_card(mock, 5, pull_extra={"draft": True, "mergeable_state": "draft"})
        marked: list[bool] = []

        def read(request: httpx.Request) -> httpx.Response:
            if marked:
                return httpx.Response(200, json=gpull())
            return httpx.Response(200, json=gpull(draft=True, mergeable_state="draft"))

        routes["pull"].mock(side_effect=read)
        graphql = mock.post(f"{GH}/graphql").respond(
            200,
            json={"data": {"markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}}},
        )
        graphql.mock(
            side_effect=lambda request: (
                marked.append(True)
                or httpx.Response(
                    200,
                    json={
                        "data": {
                            "markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}
                        }
                    },
                )
            )
        )
        stale = await client.post(
            f"/v1/ae/prs/{REPO}/5/ready", json={"sha": NEW_SHA}, headers=CLIENT
        )
        done = await client.post(f"/v1/ae/prs/{REPO}/5/ready", json={"sha": SHA}, headers=CLIENT)
    assert stale.status_code == 409 and done.status_code == 200, done.text
    rows = [r for r in await _drained() if r["route"] == "ready"]
    assert [r["outcome"] for r in rows] == ["done", "refused"]
    assert rows[1]["detail"].startswith("409 ") and rows[1]["head"] == NEW_SHA
    assert rows[0]["pr"] == PR and rows[0]["head"] == SHA
    _client_fields(rows[0])


async def test_merge_writes_one_entry(client: httpx.AsyncClient) -> None:
    sid = await _session(client, "Shipping")
    with respx.mock(assert_all_called=False) as mock:
        mock_card(mock, 5)
        mock.put(f"{GH}/repos/{REPO}/pulls/5/merge").respond(
            200, json={"sha": "m", "merged": True}
        )
        response = await client.post(
            f"/v1/ae/prs/{REPO}/5/merge", json={"sha": SHA, "session_id": sid}, headers=CLIENT
        )
    assert response.status_code == 200, response.text
    row = await _only("merge")
    assert (row["pr"], row["head"], row["outcome"], row["session_id"]) == (PR, SHA, "done", sid)
    _client_fields(row)


async def test_a_merge_github_will_not_make_is_logged_as_failed(
    client: httpx.AsyncClient,
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        mock_card(mock, 5)
        mock.put(f"{GH}/repos/{REPO}/pulls/5/merge").respond(500, json={"message": "boom"})
        response = await client.post(
            f"/v1/ae/prs/{REPO}/5/merge", json={"sha": SHA}, headers=CLIENT
        )
    assert response.status_code == 502
    row = await _only("merge")
    assert row["outcome"] == "failed" and row["detail"].startswith("502 ")


async def test_a_press_log_failure_leaves_a_merge_at_200(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(entry: Any) -> None:
        raise RuntimeError("disk gone")

    monkeypatch.setattr(press_log, "record", broken)
    with respx.mock(assert_all_called=False) as mock:
        mock_card(mock, 5)
        mock.put(f"{GH}/repos/{REPO}/pulls/5/merge").respond(
            200, json={"sha": "m", "merged": True}
        )
        response = await client.post(
            f"/v1/ae/prs/{REPO}/5/merge", json={"sha": SHA}, headers=CLIENT
        )
    assert response.status_code == 200, response.text
    assert response.json()["merged"] is True


async def test_early_refusals_write_nothing(client: httpx.AsyncClient) -> None:
    refused = await client.post(
        f"/v1/ae/prs/{REPO}/5/merge", json={"sha": SHA}, headers={"Sec-Fetch-Site": "cross-site"}
    )
    assert refused.status_code == 403
    assert await _drained() == []


async def test_yes_and_take_back_write_one_entry_each(client: httpx.AsyncClient) -> None:
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=gpull())
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(200, json=[])
        mock.post(url__regex=r".*/events.*").respond(200, json={})
        yes = await client.post(
            f"/v1/ae/prs/{REPO}/5/yes", json={"sha": SHA, "session_id": lead}, headers=CLIENT
        )
        back = await client.delete(f"/v1/ae/prs/{REPO}/5/yes", headers=CLIENT)
    assert yes.status_code == 200 and back.status_code == 200, (yes.text, back.text)
    said, took = await _only("yes"), await _only("yes_back")
    assert (said["pr"], said["head"], said["outcome"], said["session_id"]) == (
        PR,
        SHA,
        "done",
        lead,
    )
    assert (took["pr"], took["head"], took["outcome"]) == (PR, None, "done")
    _client_fields(said)
    _client_fields(took)


async def test_a_refused_yes_is_logged_with_its_status(client: httpx.AsyncClient) -> None:
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    with respx.mock(assert_all_called=False) as mock:
        _tracked_pull(mock, head=NEW_SHA)
        refused = await client.post(
            f"/v1/ae/prs/{REPO}/5/yes", json={"sha": SHA, "session_id": lead}, headers=CLIENT
        )
    assert refused.status_code == 409, refused.text
    row = await _only("yes")
    assert row["outcome"] == "refused" and row["detail"].startswith("409 ")


async def test_approve_look_writes_one_entry(client: httpx.AsyncClient) -> None:
    sid = await _session(client, "Lead")
    _scan({sid: [URL]})
    card_id = await _filed(sid)
    with respx.mock(assert_all_called=False) as mock:
        _tracked_pull(mock)
        mock.post(url__regex=r".*/events.*").respond(200, json={})
        response = await client.post(
            f"/v1/ae/cards/{card_id}/approve-look", json={"sha": SHA}, headers=CLIENT
        )
    assert response.status_code == 200, response.text
    row = await _only("approve_look")
    assert (row["pr"], row["head"], row["outcome"], row["session_id"]) == (PR, SHA, "done", sid)
    _client_fields(row)
    assert router_module  # the route module is the one under test


# ── review round 1 ──────────────────────────────────────────────────────


async def test_an_exception_after_a_github_merge_is_logged_as_error_and_still_raises(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("secret detail never logged")

    monkeypatch.setattr(router_module.git_center, "refresh_now", boom)
    with respx.mock(assert_all_called=False) as mock:
        mock_card(mock, 5)
        mock.put(f"{GH}/repos/{REPO}/pulls/5/merge").respond(
            200, json={"sha": "m", "merged": True}
        )
        with pytest.raises(RuntimeError):
            await client.post(f"/v1/ae/prs/{REPO}/5/merge", json={"sha": SHA}, headers=CLIENT)
    row = await _only("merge")
    # The merge landed before the failure, so the entry says so (2026-12-13).
    assert row["outcome"] == "error_after_write" and row["detail"] == "RuntimeError"
    assert "secret" not in json.dumps(row)
    assert "wrote" not in row


async def test_an_exception_before_the_github_write_lands_is_logged_as_plain_error(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("secret detail never logged")

    monkeypatch.setattr(router_module.prs, "forget", boom)
    with respx.mock(assert_all_called=False) as mock:
        mock_card(mock, 5)
        mock.put(f"{GH}/repos/{REPO}/pulls/5/merge").respond(
            200, json={"sha": "m", "merged": False, "message": "no"}
        )
        with pytest.raises(RuntimeError):
            await client.post(f"/v1/ae/prs/{REPO}/5/merge", json={"sha": SHA}, headers=CLIENT)
    row = await _only("merge")
    assert row["outcome"] == "error" and row["detail"] == "RuntimeError"


async def test_a_non_owner_approve_look_writes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await _session(client, "Lead")
    _scan({sid: [URL]})
    card_id = await _filed(sid)

    async def not_owner(user: Any, session_id: str) -> bool:
        return False

    monkeypatch.setattr(router_module, "_owns_by_grant", not_owner)
    with respx.mock(assert_all_called=False) as mock:
        _tracked_pull(mock)
        response = await client.post(
            f"/v1/ae/cards/{card_id}/approve-look", json={"sha": SHA}, headers=CLIENT
        )
    assert response.status_code == 403, response.text
    assert await _drained() == []


async def test_a_mark_ready_whose_follow_up_read_fails_is_still_done(
    client: httpx.AsyncClient,
) -> None:
    with respx.mock(assert_all_called=False) as mock:
        routes = mock_card(mock, 5, pull_extra={"draft": True, "mergeable_state": "draft"})
        marked: list[bool] = []

        def read(request: httpx.Request) -> httpx.Response:
            if marked:
                return httpx.Response(500)
            return httpx.Response(200, json=gpull(draft=True, mergeable_state="draft"))

        routes["pull"].mock(side_effect=read)
        mock.post(f"{GH}/graphql").mock(
            side_effect=lambda request: (
                marked.append(True)
                or httpx.Response(
                    200,
                    json={
                        "data": {
                            "markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}
                        }
                    },
                )
            )
        )
        response = await client.post(
            f"/v1/ae/prs/{REPO}/5/ready", json={"sha": SHA}, headers=CLIENT
        )
    assert response.status_code == 502
    row = await _only("ready")
    assert row["outcome"] == "done" and row["detail"].startswith("502 ")


async def test_bearer_and_cookie_callers_are_told_apart_and_no_secret_is_written(
    client: httpx.AsyncClient, _log: Path
) -> None:
    secret_cookie, secret_token = "session=cookie-secret-value", "bearer-secret-value"
    with respx.mock(assert_all_called=False) as mock:
        mock_card(mock, 5)
        mock.put(f"{GH}/repos/{REPO}/pulls/5/merge").respond(
            200, json={"sha": "m", "merged": True}
        )
        await client.post(
            f"/v1/ae/prs/{REPO}/5/ready",
            json={"sha": SHA},
            headers={**BROWSER, "Cookie": secret_cookie},
        )
        await client.post(
            f"/v1/ae/prs/{REPO}/5/ready",
            json={"sha": SHA},
            headers={
                **BROWSER,
                "Authorization": f"Bearer {secret_token}",
                "Cookie": secret_cookie,
            },
        )
    rows = [r for r in await _drained() if r["route"] == "ready"]
    assert sorted(r["auth"] for r in rows) == ["bearer", "cookie"]
    text = _log.read_text()
    assert secret_cookie not in text and secret_token not in text and "cookie-secret" not in text


def test_a_trim_in_another_process_makes_the_writer_reopen(
    _log: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    press_log.record({"n": 0})
    real_flock = fcntl.flock
    swapped: list[bool] = []

    def swap_then_lock(handle: Any, op: int) -> None:
        if not swapped:  # another process trims (replaces the file) before we hold the lock
            swapped.append(True)
            tmp = _log.with_name("other.tmp")
            tmp.write_bytes(_log.read_bytes())
            os.replace(tmp, _log)
        real_flock(handle, op)

    monkeypatch.setattr(press_log.fcntl, "flock", swap_then_lock)
    press_log.record({"n": 1})
    assert [r["n"] for r in press_log.read()] == [1, 0]


def test_a_partial_last_line_is_kept_apart_from_the_next_entry(_log: Path) -> None:
    _log.write_text('{"n": 0}\n{"n": 1, "cut')
    press_log.record({"n": 2})
    assert [r["n"] for r in press_log.read()] == [2, 0]
    assert len(_log.read_text().splitlines()) == 3


async def test_the_answer_does_not_wait_on_a_slow_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    release = threading.Event()
    started = threading.Event()

    def slow(entry: Any) -> None:
        started.set()
        release.wait(10)

    monkeypatch.setattr(press_log, "record", slow)
    with respx.mock(assert_all_called=False) as mock:
        mock_card(mock, 5)
        mock.put(f"{GH}/repos/{REPO}/pulls/5/merge").respond(
            200, json={"sha": "m", "merged": True}
        )
        try:
            response = await asyncio.wait_for(
                client.post(f"/v1/ae/prs/{REPO}/5/merge", json={"sha": SHA}, headers=CLIENT), 8
            )
            assert response.status_code == 200
            assert router_module._PRESS_TASKS  # still writing when the answer went out
        finally:
            release.set()
    await _drained()
    assert not router_module._PRESS_TASKS
