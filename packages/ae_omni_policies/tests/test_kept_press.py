"""A Merge for me press made while GitHub's hourly limit is spent (2026-12-22): held as a note,
run once GitHub answers again, and never a yes before that."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
from fastapi import FastAPI
from test_git_mode import (  # noqa: F401 (the fixtures run by name)
    BROWSER,
    NEW_SHA,
    URL,
    _data,
    _env,
    _events,
    _filed,
    _no_quiet_runs,
    _read,
    _scan,
    _session,
    gpull,
)
from test_prs import GH, REPO, SHA

from ae_omni_policies import (
    continuation,
    git_mode,
    github,
    kept_press,
    merge_watch,
    press_log,
    progress,
    prs,
)
from ae_omni_policies import router as router_module

PULL = f"{GH}/repos/{REPO}/pulls/5"
YES = f"/v1/ae/prs/{REPO}/5/yes"
LIMITED = {"x-ratelimit-remaining": "0"}


@pytest.fixture(autouse=True)
def told(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[str, str]]]:
    """The notes a release posts; the watcher is on and nothing is held."""
    sent: list[tuple[str, str]] = []

    async def post(_app: object, _identity: object, lead: str, text: str) -> str:
        sent.append((lead, text))
        return "posted"

    monkeypatch.setenv(kept_press.STATE_FILE_ENV, "")
    monkeypatch.setattr(merge_watch, "current", SimpleNamespace(records={}))
    monkeypatch.setattr(merge_watch, "post_live", post)
    kept_press.reset_shared()
    yield sent
    kept_press.reset_shared()


def _refuse(mock: respx.MockRouter, wait_s: int = 1200) -> respx.Route:
    reset = str(int(time.time()) + wait_s)
    return mock.get(PULL).respond(403, headers={**LIMITED, "x-ratelimit-reset": reset}, json={})


def _held() -> dict[str, Any] | None:
    return kept_press.row_of(kept_press.shared_state(), URL)


def _due() -> None:
    """The limit has reset: the next release tries the press."""
    with kept_press.shared_state().locked() as rows:
        for row in rows.values():
            row["next_try"] = 0.0


async def _press(client: httpx.AsyncClient, lead: str, **extra: Any) -> httpx.Response:
    body = {"sha": SHA, "session_id": lead, **extra}
    keeps = {router_module.KEEP_PRESS_HEADER: "1"}  # as the page sends it
    return await client.post(YES, json=body, headers={**BROWSER, **keeps})


async def _keep(client: httpx.AsyncClient, **extra: Any) -> str:
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    with respx.mock(assert_all_called=False) as mock:
        _refuse(mock)
        _events(mock, lead)
        answer = await _press(client, lead, **extra)
    assert answer.status_code == 200, answer.text
    assert answer.json()["kept"] is True and answer.json()["yes"] is False
    return lead


async def _release(pull: dict[str, Any] | None = None, events: list[Any] | None = None) -> None:
    _due()
    with respx.mock(assert_all_called=False) as mock:
        mock.get(PULL).respond(200, json=pull or gpull())
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(200, json=events or [])
        await router_module.release_kept_presses(FastAPI())


def _user() -> str:
    """Whose press the tests' browser makes."""
    return str(router_module.RESERVED_USER_LOCAL)


def _yeses() -> dict[str, Any]:
    return _data(git_mode.shared_state())["yeses"]


async def test_a_press_during_the_limit_is_held_then_runs_once_with_its_own_time(
    client: httpx.AsyncClient, told: list[tuple[str, str]]
) -> None:
    before = time.time()
    lead = await _keep(client, covers_look=True)
    held = _held()
    assert held is not None and before <= held["at"] <= time.time()
    assert 1190 <= held["until"] - time.time() <= 1201
    # A note only: no yes, no look approval, and no chat was told.
    assert _yeses() == {} and _data(git_mode.shared_state())["approvals"] == {} and told == []
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(PULL).respond(200, json=gpull())
        await router_module.release_kept_presses(FastAPI())  # not due yet
        assert route.call_count == 0
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(200, json=[])
        assert (await _read(client))["owner_yes"] is False
    await _release()
    await _release()
    assert told == [(lead, continuation.owner_yes_text(URL, SHA))]
    assert _yeses()[URL]["at"] == held["at"] and _yeses()[URL]["head"] == SHA
    assert _held() is None
    with respx.mock(assert_all_called=False) as mock:
        mock.get(PULL).respond(200, json=gpull())
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(200, json=[])
        read = await _read(client)
    assert read["owner_yes"] is True and read["look_approved"] is True


@pytest.mark.parametrize("event", ["head_ref_force_pushed", "closed", "ready_for_review"])
async def test_a_change_during_the_wait_voids_the_yes_even_back_at_the_same_commit(
    client: httpx.AsyncClient, event: str
) -> None:
    lead = await _keep(client)
    await _release()
    assert URL in _yeses()
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with respx.mock(assert_all_called=False) as mock:
        mock.get(PULL).respond(200, json=gpull())
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(
            200, json=[{"event": event, "created_at": since}]
        )
        _events(mock, lead)
        assert (await _read(client))["owner_yes"] is False
    assert _yeses() == {}


@pytest.mark.parametrize(
    "now",
    [{"head": {"sha": NEW_SHA, "ref": "x"}}, {"state": "closed"}, {"draft": True}],
    ids=["new-commit", "closed", "draft"],
)
async def test_a_pull_request_that_changed_ends_the_press_and_says_so(
    client: httpx.AsyncClient, told: list[tuple[str, str]], now: dict[str, Any]
) -> None:
    await _keep(client)
    await _release(gpull(**now))
    held = _held()
    assert held is not None and held["ended"] == "changed"
    assert _yeses() == {} and told == []
    await _release()  # it never runs again, even with the old commit back
    assert _yeses() == {}


@pytest.mark.parametrize("status", [404, 500, 301])
async def test_only_githubs_limit_holds_a_press(client: httpx.AsyncClient, status: int) -> None:
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    with respx.mock(assert_all_called=False) as mock:
        mock.get(PULL).respond(status, json={"message": "no"})
        answer = await _press(client, lead)
    assert answer.status_code == 502
    assert _held() is None


async def test_a_press_is_not_held_while_the_watcher_is_off(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(merge_watch, "current", None)
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    with respx.mock(assert_all_called=False) as mock:
        _refuse(mock)
        assert (await _press(client, lead)).status_code == 502
    assert _held() is None


@pytest.mark.parametrize(
    "seen", [{"head": {"sha": NEW_SHA, "ref": "x"}}, {"state": "closed"}, {"draft": True}]
)
async def test_a_press_the_server_knows_is_wrong_is_refused_whatever_the_age_of_that_read(
    client: httpx.AsyncClient, seen: dict[str, Any]
) -> None:
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    git_mode.approve_look(git_mode.shared_state(), URL, NEW_SHA, "owner", "card", session=lead)
    prs.note_pull(REPO, 5, gpull(**seen))
    stamp, facts = prs._noted[(REPO.lower(), 5)]
    prs._noted[(REPO.lower(), 5)] = (stamp - 5000, facts)
    with respx.mock(assert_all_called=False) as mock:
        _refuse(mock)
        answer = await _press(client, lead, covers_look=True)
    assert answer.status_code == 409
    assert _held() is None
    # A stale tab never touches a newer look approval.
    assert _data(git_mode.shared_state())["approvals"][URL]["head"] == NEW_SHA


async def test_a_chat_that_does_not_track_it_is_refused_during_the_limit_too(
    client: httpx.AsyncClient,
) -> None:
    lead = await _session(client, "Lead")
    other = await _session(client, "Other")
    _scan({lead: [URL]})
    with respx.mock(assert_all_called=False) as mock:
        _refuse(mock)
        answer = await _press(client, other)
    assert answer.status_code == 409
    assert _held() is None


async def test_take_it_back_ends_a_held_press_and_one_being_released(
    client: httpx.AsyncClient,
    told: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _keep(client)
    taken = await client.delete(YES, headers=BROWSER)
    assert taken.status_code == 200 and taken.json()["taken_back"] is True
    await _release()
    assert _yeses() == {} and told == []
    # Taken back while the release waits for GitHub: no yes appears after it.
    await _keep(client)
    real = router_module._read_pull_now

    async def slow(url: str, **kw: Any) -> Any:
        got = await real(url, **kw)
        assert (await client.delete(YES, headers=BROWSER)).json()["taken_back"] is True
        return got

    monkeypatch.setattr(router_module, "_read_pull_now", slow)
    await _release()
    assert _yeses() == {} and told == []


async def test_a_second_limit_waits_again_and_other_failures_end_after_ten_minutes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _keep(client)
    _due()
    with respx.mock(assert_all_called=False) as mock:
        _refuse(mock, 600)
        await router_module.release_kept_presses(FastAPI())
    held = _held()
    assert held is not None and held["ended"] is None and held["failing_since"] is None
    assert 590 <= held["until"] - time.time() <= 601
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(PULL).respond(500, json={})
        _due()
        await router_module.release_kept_presses(FastAPI())
        await router_module.release_kept_presses(FastAPI())  # waits RETRY_S
        assert route.call_count == 1
        assert (_held() or {})["ended"] is None
        with kept_press.shared_state().locked() as rows:
            rows[URL]["failing_since"] -= kept_press.GIVE_UP_S
        _due()
        await router_module.release_kept_presses(FastAPI())
    assert (_held() or {})["ended"] == "unconfirmed"
    assert _yeses() == {}


async def test_a_note_that_does_not_arrive_is_sent_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _keep(client)
    answers = ["retry", "posted"]

    async def post(*_args: object) -> str:
        return answers.pop(0)

    monkeypatch.setattr(merge_watch, "post_live", post)
    await _release()
    assert URL in _yeses() and _held() is not None
    await _release()
    assert _held() is None and answers == []


async def test_a_new_press_that_goes_through_replaces_the_held_one(
    client: httpx.AsyncClient, told: list[tuple[str, str]]
) -> None:
    lead = await _keep(client)
    with respx.mock(assert_all_called=False) as mock:
        mock.get(PULL).respond(200, json=gpull())
        _events(mock, lead)
        assert (await _press(client, lead)).json()["yes"] is True
    assert _held() is None
    await _release()
    assert told == []


async def test_a_held_press_is_on_no_one_in_the_list_and_the_progress_view(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(router_module.look_merge, "SETTLE_S", 0.0)  # past a push's settling time
    lead = await _keep(client)
    step = {
        "id": "m1",
        "ask": "a1",
        "name": "Merge",
        "kind": "wait",
        "owner": f"pr:{REPO}#5",
        "state": "next",
        "after": [],
    }
    body = progress.ProgressPost.model_validate(
        {"asks": [{"id": "a1", "title": "T"}], "checkpoints": [step]}
    )
    progress.write_record(progress.shared_state(), lead, body, progress.Facts(), time.time())

    async def reads(head: str) -> tuple[bool, bool, int, dict[str, Any]]:
        card = {"title": "T", "head_sha": head, "state": "open", "draft": False}
        card["ci"] = {"state": "pending", "passing": 1, "total": 2} if head == SHA else {}
        prs._noted.clear()
        prs._cards[(REPO.lower(), 5)] = (time.monotonic(), card)
        router_module._progress_facts.forget(lead)
        with respx.mock(assert_all_called=False) as mock:
            mock.get(url__startswith=GH).respond(200, json=[])
            listed = (await client.get("/v1/ae/cards/waiting")).json()
            view = (await client.get(f"/v1/ae/sessions/{lead}/progress")).json()
        item = next(i for i in listed["items"] if i["id"] == f"prstep:{lead}:m1")
        found = next(c for a in view["asks"] for c in a["checkpoints"] if c["id"] == "m1")
        merging = bool(item.get("merging")), bool(found.get("merging"))
        return *merging, listed["total"], item["pr"]

    held = _held()
    assert held is not None
    *seen, facts = await reads(SHA)
    assert seen == [True, True, 0]
    assert facts["yes"] is None
    assert facts["kept"] == {"at": held["at"], "head": SHA, "until": held["until"]}
    # Its checks still to pass: the owner has acted, so it is held, not "getting ready".
    waiting = (await client.get("/v1/ae/cards/waiting")).json()["items"]
    assert not any(item.get("getting_ready") for item in waiting)
    *seen, facts = await reads(NEW_SHA)  # a push the server has read: the owner's again
    assert seen == [False, False, 1] and facts["kept"] is None
    kept_press.end(kept_press.shared_state(), URL, held["at"], "unconfirmed")
    *seen, facts = await reads(SHA)
    assert seen == [False, False, 0] and facts["kept_ended"] == "unconfirmed"  # a quiet line


async def test_a_look_card_with_a_held_press_stays_off_the_owner_however_long_it_waits(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    lead = await _keep(client, covers_look=True)
    card_id = await _filed(lead)
    card = {"title": "T", "head_sha": SHA, "state": "open", "draft": False}
    clock = {"now": 1000.0}
    monkeypatch.setattr(router_module.look_merge.time, "monotonic", lambda: clock["now"])
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=GH).respond(200, json=[])
        for _ in range(4):
            prs._cards[(REPO.lower(), 5)] = (clock["now"], card | {"ci": {"state": "passing"}})
            listed = (await client.get("/v1/ae/cards/waiting")).json()
            item = next(i for i in listed["items"] if i["id"] == card_id)
            assert item["merging"] is True and "merge_stalled" not in item
            assert item["pr"]["kept"]["head"] == SHA
            clock["now"] += 170


async def test_a_press_asks_github_though_an_earlier_read_failed(
    client: httpx.AsyncClient,
) -> None:
    """An outage that is over must not refuse a press from memory for up to an hour."""
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    settings = github.GitHubSettings.from_env()
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(PULL).respond(502, json={})
        async with github.GitHubClient(settings) as gh:
            for _ in range(2):
                with pytest.raises(github.GitHubError):
                    await gh.pull(REPO, 5)
        assert route.call_count == 1  # a background reader waits
        mock.get(PULL).respond(200, json=gpull())
        _events(mock, lead)
        assert (await _press(client, lead)).status_code == 200


def test_the_file_survives_a_restart_forgets_old_rows_and_reads_empty_when_damaged(
    tmp_path: Path,
) -> None:
    path = tmp_path / "kept.json"
    row = {"head": SHA, "by_user": "owner", "session": "s1", "covers_look": False}
    kept_press.keep(kept_press.KeptPresses(path), URL, **row, at=100.0, until=700.0)
    again = kept_press.KeptPresses(path)
    assert kept_press.held_at(kept_press.row_of(again, URL, 200.0), SHA)
    assert list(kept_press.due(again, 699.0)) == [] and list(kept_press.due(again, 700.0)) == [URL]
    assert kept_press.take_back(again, URL, "someone-else") is None
    assert kept_press.row_of(again, URL, 101.0 + kept_press.KEEP_S) is None
    path.write_text("{", encoding="utf-8")
    assert kept_press.row_of(again, URL, 200.0) is None


async def test_the_watcher_runs_the_held_presses_every_round_even_while_paused(
    tmp_path: Path,
) -> None:
    rounds: list[int] = []

    async def release() -> None:
        rounds.append(1)
        raise RuntimeError("never stops the watcher")

    async def scan(_watched: set[str]) -> None:
        return None

    async def post(_sid: str, _text: str) -> Any:
        return "posted"

    watcher = merge_watch.MergeWatcher(
        github.GitHubSettings(token="t"),
        discover=scan,
        post=post,
        store=merge_watch.StateFile(tmp_path / "w.json"),
        release=release,
    )
    watcher.paused = {"t": time.time() + 900}
    await watcher.tick()
    await watcher.tick()
    await watcher.aclose()
    assert len(rounds) == 2


async def test_a_page_that_cannot_show_a_held_press_gets_the_error_and_nothing_is_held(
    client: httpx.AsyncClient,
) -> None:
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    with respx.mock(assert_all_called=False) as mock:
        _refuse(mock)
        body = {"sha": SHA, "session_id": lead}
        answer = await client.post(YES, json=body, headers=BROWSER)
    assert answer.status_code == 502 and _held() is None


async def test_a_restart_during_the_limit_keeps_the_held_press_in_sight(
    client: httpx.AsyncClient,
) -> None:
    """Nothing is read yet and GitHub refuses: the press would still run, so it still shows."""
    lead = await _keep(client, covers_look=True)
    card_id = await _filed(lead)
    prs._cards.clear()
    prs._noted.clear()
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=GH).respond(
            403, headers={**LIMITED, "x-ratelimit-reset": str(int(time.time()) + 900)}, json={}
        )
        items = (await client.get("/v1/ae/cards/waiting")).json()["items"]
        assert await router_module._yes_at_head(f"{REPO}#5", URL) is True
    item = next(i for i in items if i["id"] == card_id)
    assert item["merging"] is True and item["pr"]["kept"]["head"] == SHA
    assert item["pr"]["head"] is None


@pytest.mark.parametrize("gone", ["owner", "policy", "chat"])
async def test_a_held_press_ends_when_its_owner_could_not_press_any_more(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, gone: str
) -> None:
    await _keep(client)

    async def no(*_args: object) -> None:
        return None

    if gone == "policy":
        monkeypatch.setattr(git_mode, "policy_covers", lambda _url: False)
    elif gone == "chat":
        monkeypatch.setattr(router_module, "_conversation", no)
    else:
        monkeypatch.setattr(router_module, "_owns_by_grant", no)
    await _release()
    if gone == "owner":  # a lookup that failed once reads the same, so it is asked again
        assert (_held() or {})["ended"] is None
        with kept_press.shared_state().locked() as rows:
            rows[URL]["failing_since"] -= kept_press.GIVE_UP_S
        await _release()
    assert (_held() or {})["ended"] == "unconfirmed" and _yeses() == {}


async def test_an_older_held_press_never_replaces_a_newer_yes(
    client: httpx.AsyncClient, told: list[tuple[str, str]]
) -> None:
    lead = await _keep(client, covers_look=True)
    newer = git_mode.say_yes(git_mode.shared_state(), URL, SHA, "owner", lead)
    await _release()
    assert _yeses()[URL] == newer and _held() is None and told == []
    assert _data(git_mode.shared_state())["approvals"] == {}


@pytest.mark.parametrize("answer", ["drop", "retry"])
async def test_a_yes_no_chat_was_told_of_goes_back_to_the_owner(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    await _keep(client, covers_look=True)

    async def post(*_args: object) -> str:
        return answer

    monkeypatch.setattr(merge_watch, "post_live", post)
    await _release()
    if answer == "retry":  # the yes stands while the note is tried again for ten minutes
        assert URL in _yeses() and (_held() or {})["ended"] is None
        with kept_press.shared_state().locked() as rows:
            rows[URL]["failing_since"] -= kept_press.GIVE_UP_S
        await _release()
    assert (_held() or {})["ended"] == "unconfirmed" and _yeses() == {}
    assert _data(git_mode.shared_state())["approvals"] == {}


async def test_sending_the_note_again_never_brings_back_a_yes_that_is_gone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _keep(client)

    async def post(*_args: object) -> str:
        return "retry"

    monkeypatch.setattr(merge_watch, "post_live", post)
    await _release()
    git_mode.void_yes(git_mode.shared_state(), URL, _yeses()[URL]["at"])
    await _release()
    assert _yeses() == {} and (_held() or {})["ended"] == "changed"  # and the card says why


async def test_a_look_card_says_a_new_commit_cancelled_the_kept_press(
    client: httpx.AsyncClient,
) -> None:
    lead = await _keep(client, covers_look=True)
    card_id = await _filed(lead)
    await _release(gpull(head={"sha": NEW_SHA, "ref": "topic"}))
    assert (_held() or {})["ended"] == "changed"
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=GH).respond(200, json=[])
        items = (await client.get("/v1/ae/cards/waiting")).json()["items"]
    item = next(i for i in items if i["id"] == card_id)
    assert item["kept_ended"] == "changed" and not item.get("merging")


async def test_a_held_press_that_cannot_be_read_is_not_said_to_be_taken_back(
    client: httpx.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(kept_press.STATE_FILE_ENV, str(tmp_path / "kept.json"))
    lead = await _keep(client)
    real = Path.read_text

    def broken(self: Path, *args: Any, **kwargs: Any) -> str:
        if self.name == "kept.json":
            raise PermissionError("no")
        return real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", broken)
        git_mode.say_yes(git_mode.shared_state(), URL, SHA, _user(), lead, now=time.time() - 9)
        assert (await client.delete(YES, headers=BROWSER)).status_code == 503
        assert _yeses() == {}  # a normal yes is taken back all the same
        assert _held() is None  # a page still loads
        await router_module.release_kept_presses(FastAPI())  # and the watcher goes on
    assert _held() is not None
    await _release()  # taken back meanwhile, so it does not run
    assert _yeses() == {} and _held() is None
    await _keep(client)
    assert (await client.delete(YES, headers=BROWSER)).json()["taken_back"] is True


def test_a_press_still_on_its_way_is_not_held_after_a_later_act() -> None:
    state = kept_press.KeptPresses(None)
    row = {"head": SHA, "by_user": "o", "session": "s1", "covers_look": False}
    early = time.time() - 5
    until = early + 900
    kept_press.keep(state, URL, **row, at=early + 1, until=until)
    with pytest.raises(kept_press.TakenBack):  # a later press is held already
        kept_press.keep(state, URL, **row, at=early, until=until)
    assert kept_press.take_back(state, URL, "o") is not None
    with pytest.raises(kept_press.TakenBack):
        kept_press.keep(state, URL, **row, at=early, until=until)
    kept_press.keep(state, URL, **row, at=time.time() + 1, until=until)  # a new press


async def test_one_press_that_fails_never_holds_up_the_others(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _keep(client)
    other = URL.replace("/5", "/6")
    with kept_press.shared_state().locked() as rows:
        rows[other] = dict(rows[URL])
    _due()
    tried: list[str] = []

    async def boom(_app: object, _state: object, url: str, _row: object) -> None:
        tried.append(url)
        raise RuntimeError("no")

    monkeypatch.setattr(router_module, "_release_kept_press", boom)
    await router_module.release_kept_presses(FastAPI())
    assert sorted(tried) == sorted([URL, other])
    assert (_held() or {})["failing_since"] is not None


async def test_the_press_log_says_kept_then_how_it_ended(
    client: httpx.AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(press_log.FILE_ENV, str(tmp_path / "p.jsonl"))
    await _keep(client)
    for task in list(router_module._PRESS_TASKS):
        await task
    await _release()
    rows = [(r["route"], r["outcome"], r["head"]) for r in press_log.read()]
    assert rows == [("yes_release", "done", SHA), ("yes", "kept", SHA)]


async def test_the_checks_of_an_older_commit_are_not_shown_for_a_new_one() -> None:
    settings = github.GitHubSettings.from_env()
    key = (REPO.lower(), 5)
    now = time.monotonic()
    ci = {"state": "pending", "passing": 1, "total": 2}
    prs._cards[key] = (now - 1, {"head_sha": SHA, "state": "open", "draft": False, "ci": ci})
    prs._noted[key] = (now, {"head_sha": SHA, "state": "open", "draft": False})
    assert (prs.held_card(settings, REPO, 5) or {})["ci"] == ci
    prs._noted[key] = (now, {"head_sha": NEW_SHA, "state": "open", "draft": False})
    assert "ci" not in (prs.held_card(settings, REPO, 5) or {})


async def test_a_normal_press_taken_back_while_github_is_read_stores_no_yes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    real = router_module._read_pull_now

    async def slow(url: str) -> Any:
        got = await real(url)
        assert (await client.delete(YES, headers=BROWSER)).status_code == 200
        return got

    with respx.mock(assert_all_called=False) as mock:
        mock.get(PULL).respond(200, json=gpull())
        _events(mock, lead)
        with monkeypatch.context() as patch:
            patch.setattr(router_module, "_read_pull_now", slow)
            assert (await _press(client, lead)).status_code == 409
        assert _yeses() == {}
        assert (await _press(client, lead)).json()["yes"] is True  # a new press counts


async def test_a_lead_owner_lookup_that_fails_once_does_not_end_a_held_press(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _keep(client)

    async def no(*_args: object) -> bool:
        return False

    with monkeypatch.context() as patch:
        patch.setattr(router_module, "_owns_every_lead", no)
        await _release()
    assert (_held() or {})["ended"] is None and _yeses() == {}
    await _release()
    assert URL in _yeses() and _held() is None


def test_a_take_back_never_lands_inside_a_normal_press_when_the_file_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "kept.json"
    path.mkdir()  # reading it is an OSError
    monkeypatch.setenv(kept_press.STATE_FILE_ENV, str(path))
    state = kept_press.shared_state()
    order: list[str] = []

    def take_back() -> None:
        with pytest.raises(OSError):
            kept_press.take_back(state, URL, "o")
        order.append("taken back")

    def say_yes(*_args: object, **_kwargs: object) -> dict[str, Any]:
        thread.start()
        thread.join(0.3)
        order.append("stored")
        return {}

    thread = threading.Thread(target=take_back)
    monkeypatch.setattr(git_mode, "say_yes", say_yes)
    router_module._store_press(URL, "o", now=time.time())
    thread.join(5)
    assert order == ["stored", "taken back"]
