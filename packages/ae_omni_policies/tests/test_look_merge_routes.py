"""The waiting list's routes on a look card whose merge the owner said yes to (2026-12-16)."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest
import respx
from test_git_mode import (  # noqa: F401 (the fixtures run by name)
    BROWSER,
    NEW_SHA,
    URL,
    _data,
    _env,
    _events,
    _filed,
    _no_quiet_runs,
    _scan,
    _session,
    gpull,
)
from test_prs import GH, REPO, SHA

from ae_omni_policies import cards, git_mode, github, look_merge, progress, prs
from ae_omni_policies import router as router_module


async def test_a_look_cards_yes_takes_it_off_the_owner_until_the_merge_stalls(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Looks good, merge for me (2026-12-16): the card left the count only on the merge, so the
    owner still read "1 on you" after acting. A yes the gate does not act on comes back."""
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    card_id = await _filed(lead)
    body = progress.ProgressPost.model_validate(
        {
            "asks": [{"id": "a1", "title": "T"}],
            "checkpoints": [
                {
                    "id": "u1",
                    "ask": "a1",
                    "name": "Look at the page",
                    "kind": "wait",
                    "owner": "user",
                    "state": "needs_you",
                    "card_id": card_id,
                    "after": [],
                }
            ],
        }
    )
    progress.write_record(progress.shared_state(), lead, body, progress.Facts(), time.time())
    look_merge._idle_since.clear()

    def checks(state: str) -> None:
        card = {"title": "PR 5", "head_sha": SHA, "state": "open", "draft": False}
        prs._cards[(REPO.lower(), 5)] = (time.monotonic(), card | {"ci": {"state": state}})

    async def reads() -> tuple[bool, bool, int, int]:
        listed = (await client.get("/v1/ae/cards/waiting")).json()
        item = next(i for i in listed["items"] if i["id"] == card_id)
        router_module._waiting_cache.clear()  # a stall is no write, so its count waits 2 s
        assert bool(item.get("merging")) == (item["pr"] is not None)
        view = (await client.get(f"/v1/ae/sessions/{lead}/progress")).json()
        return (
            bool(item.get("merging")),
            bool(item.get("merge_stalled")),
            listed["total"],
            view["counts"]["on_you"],
        )

    path = f"/v1/ae/prs/{REPO}/5/yes"
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=gpull())
        mock.get(f"{GH}/repos/{REPO}/pulls/5/files").respond(200, json=[])
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(200, json=[])
        _events(mock, lead)
        checks("passing")
        assert await reads() == (False, False, 1, 1)
        yes = {"sha": SHA, "session_id": lead, "covers_look": True}
        said = await client.post(path, json=yes, headers=BROWSER)
        assert said.status_code == 200, said.text
        assert await reads() == (True, False, 0, 0)  # no wait for the merge
        assert cards.get_card(cards.shared_state(), card_id)["answered_at"] is None
        # Not read yet (a restart while GitHub refuses): the owner's, never hidden (review).
        held, noted = dict(prs._cards), dict(prs._noted)
        prs._cards.clear()
        prs._noted.clear()
        with monkeypatch.context() as quiet:
            quiet.setattr(prs, "_refresh_card_later", lambda *_a: None)
            assert await reads() == (False, False, 1, 1)
        prs._cards.update(held)
        prs._noted.update(noted)
        # Nothing runs any more: the gate stopped, so it is the owner's again.
        monkeypatch.setattr(look_merge, "STALL_S", 0.0)
        assert await reads() == (False, True, 1, 1)
        checks("pending")
        assert await reads() == (True, False, 0, 0)
        taken = await client.delete(path, headers=BROWSER)
        assert taken.status_code == 200
        assert await reads() == (False, False, 1, 1)
        # A yes without the look still waits on the owner.
        await client.post(path, json=yes | {"covers_look": False}, headers=BROWSER)
        assert await reads() == (False, False, 1, 1)


async def test_a_look_card_names_the_file_only_the_owners_own_merge_passes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate never lets a yes past its file lists, so the card says so from the start and
    a yes given anyway never hides it."""
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    card_id = await _filed(lead)
    monkeypatch.setattr(
        look_merge, "ask_globs", lambda _: look_merge.AskGlobs(names=("justfile",))
    )
    monkeypatch.setattr(prs, "changed_paths", lambda *_: (["docs/a.md", "justfile"], []))
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=gpull())
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(200, json=[])
        _events(mock, lead)
        yes = {"sha": SHA, "session_id": lead, "covers_look": True}
        said = await client.post(f"/v1/ae/prs/{REPO}/5/yes", json=yes, headers=BROWSER)
        assert said.status_code == 200, said.text
        listed = (await client.get("/v1/ae/cards/waiting")).json()
    item = next(i for i in listed["items"] if i["id"] == card_id)
    assert item["own_press"] == "justfile" and "merging" not in item
    assert listed["total"] == 1


async def test_a_look_card_follows_the_live_head_and_a_second_press_passes(
    client: httpx.AsyncClient,
) -> None:
    """Option A (2026-12-17): commits after the pictures no longer dead-end the card. The item
    carries GitHub's head, a refusal names it, the card moves to it and the next press acts."""
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    card_id = await _filed(lead)
    moved = gpull(head={"ref": "b", "sha": NEW_SHA})
    prs.note_pull(REPO, 5, moved)
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(200, json=moved)
        mock.get(f"{GH}/repos/{REPO}/pulls/5/files").respond(200, json=[])
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(200, json=[])
        _events(mock, lead)
        listed = (await client.get("/v1/ae/cards/waiting")).json()
        item = next(i for i in listed["items"] if i["id"] == card_id)
        assert item["live_head"] == NEW_SHA and item["merge_pr"]["sha"] == SHA
        stale = {"sha": SHA, "session_id": lead, "covers_look": True}
        said = await client.post(f"/v1/ae/prs/{REPO}/5/yes", json=stale, headers=BROWSER)
        assert said.status_code == 409 and said.json()["error"]["code"] == prs.CODE_HEAD_MOVED
        assert said.json()["error"]["head"] == NEW_SHA
        bound = cards.get_card(cards.shared_state(), card_id)["merge_pr"]
        assert (bound["sha"], bound["filed_sha"]) == (NEW_SHA, SHA)
        live = stale | {"sha": NEW_SHA}
        said = await client.post(f"/v1/ae/prs/{REPO}/5/yes", json=live, headers=BROWSER)
        assert said.status_code == 200, said.text
        approved = await client.post(
            f"/v1/ae/cards/{card_id}/approve-look", json={"sha": NEW_SHA}, headers=BROWSER
        )
        assert approved.status_code == 200, approved.text


async def test_an_approve_look_refused_for_a_moved_head_names_it_and_moves_the_card(
    client: httpx.AsyncClient,
) -> None:
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    card_id = await _filed(lead)
    path = f"/v1/ae/cards/{card_id}/approve-look"
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(
            200, json=gpull(head={"ref": "b", "sha": NEW_SHA})
        )
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(200, json=[])
        _events(mock, lead)
        moved = await client.post(path, json={"sha": SHA}, headers=BROWSER)
        assert moved.status_code == 409 and moved.json()["error"]["head"] == NEW_SHA
        assert cards.get_card(cards.shared_state(), card_id)["merge_pr"]["sha"] == NEW_SHA
        again = await client.post(path, json={"sha": NEW_SHA}, headers=BROWSER)
    assert again.status_code == 200, again.text


async def test_a_look_card_names_a_live_head_only_from_a_fresh_read(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix round 1, F7: a cached card or a read past its minute names no live head."""
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    card_id = await _filed(lead)
    key = (REPO.lower(), 5)
    monkeypatch.setitem(prs._cards, key, (time.monotonic(), {"head_sha": NEW_SHA}))
    monkeypatch.setitem(
        prs._noted, key, (time.monotonic() - prs.CARD_TTL_S - 1, {"head_sha": NEW_SHA})
    )

    async def item() -> dict[str, Any]:
        with respx.mock(assert_all_called=False) as mock:
            mock.get(f"{GH}/repos/{REPO}/pulls/5/files").respond(200, json=[])
            listed = (await client.get("/v1/ae/cards/waiting")).json()
        return next(i for i in listed["items"] if i["id"] == card_id)

    assert "live_head" not in await item()
    prs.note_pull(REPO, 5, gpull(head={"ref": "b", "sha": NEW_SHA}))
    assert (await item())["live_head"] == NEW_SHA


async def test_an_approve_look_after_a_background_rebind_approves_only_the_shown_head(
    client: httpx.AsyncClient,
) -> None:
    """Fix round 1, F1: the watcher moves the card while a page still shows the filed head. A
    press naming that head is refused with the head the card has now; a page from before the
    body carried a sha is told to reload; the press naming the shown head approves it."""
    lead = await _session(client, "Lead")
    _scan({lead: [URL]})
    card_id = await _filed(lead)
    assert cards.rebind_look_cards_for(cards.shared_state(), REPO, 5, NEW_SHA) == [card_id]
    path = f"/v1/ae/cards/{card_id}/approve-look"
    with respx.mock(assert_all_called=False) as mock:
        mock.get(f"{GH}/repos/{REPO}/pulls/5").respond(
            200, json=gpull(head={"ref": "b", "sha": NEW_SHA})
        )
        mock.get(f"{GH}/repos/{REPO}/issues/5/events").respond(200, json=[])
        _events(mock, lead)
        stale = await client.post(path, json={"sha": SHA}, headers=BROWSER)
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == prs.CODE_HEAD_MOVED
        assert stale.json()["error"]["head"] == NEW_SHA
        old_page = await client.post(path, json={}, headers=BROWSER)
        assert old_page.status_code == 409 and "reload" in old_page.text, old_page.text
        assert _data(git_mode.shared_state())["approvals"] == {}
        assert cards.get_card(cards.shared_state(), card_id)["answered_at"] is None
        shown = await client.post(path, json={"sha": NEW_SHA}, headers=BROWSER)
    assert shown.status_code == 200, shown.text
    assert shown.json()["sha"] == NEW_SHA


def test_a_refused_note_is_not_told() -> None:
    assert router_module._told(httpx.Response(200, json={"queued": True})) == "posted"
    refused = httpx.Response(200, json={"denied": True, "reason": "Slots full"})
    assert router_module._told(refused) == "refused: Slots full"
    assert router_module._told(httpx.Response(500)) == "HTTP 500"


RUNNING = {"state": "pending", "passing": 6, "total": 7}
PASSED = {"state": "passing", "passing": 7, "total": 7}


def _held(ci: dict[str, Any], **change: Any) -> None:
    card = {"title": "PR 5", "head_sha": SHA, "state": "open", "draft": False}
    prs._cards[(REPO.lower(), 5)] = (time.monotonic(), card | {"ci": ci} | change)


@pytest.fixture()
async def own(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """``(chat, card)``: a look card whose merge only the owner's own press passes, with the
    chat's merge step and a step of the owner's both on that card."""
    monkeypatch.setattr(prs, "_refresh_card_later", lambda *_a: None)
    look = look_merge.AskGlobs(names=("justfile",))
    monkeypatch.setattr(look_merge, "ask_globs", lambda _: look)
    monkeypatch.setattr(prs, "changed_paths", lambda *_: (["justfile"], []))
    look_merge._idle_since.clear()
    look_merge._unread_since.clear()
    prs._noted.clear()
    chat = await _session(client, "Lead")
    _scan({chat: [URL]})
    card_id = await _filed(chat)
    step = {"ask": "a1", "kind": "wait", "card_id": card_id, "after": []}
    mine = {"id": "u1", "name": "Look", "owner": "user", "state": "needs_you"}
    merge = {"id": "m1", "name": "Merge", "owner": f"pr:{REPO}#5", "state": "next"}
    deploy = {"id": "d1", "ask": "a1", "name": "Deploy", "kind": "build", "owner": "lead"}
    deploy |= {"state": "next", "after": ["u1"], "size_min": 5}
    body = progress.ProgressPost.model_validate(
        {
            "asks": [{"id": "a1", "title": "T"}],
            "checkpoints": [step | mine, step | merge, deploy],
        }
    )
    progress.write_record(progress.shared_state(), chat, body, progress.Facts(), time.time())
    return chat, card_id


async def _look(client: httpx.AsyncClient, chat: str, card_id: str) -> dict[str, Any] | None:
    """The quiet card's ``pr`` facts, or ``None`` when the card is on the owner; every count
    agrees with it."""
    router_module._waiting_cache.clear()  # a stall is no write, so its count waits 2 s
    listed = (await client.get("/v1/ae/cards/waiting")).json()
    item = next(i for i in listed["items"] if i["id"] == card_id)
    view = (await client.get(f"/v1/ae/sessions/{chat}/progress")).json()
    quiet = item.get("getting_ready", False)
    assert (listed["counts"]["look"] == 0) == quiet
    assert (listed["counts_by_session"].get(chat, 0) == 0) == quiet
    assert (view["counts"]["on_you"] == 0) == quiet
    assert view["behind_you"] == (0 if quiet else 1)
    return item["pr"] if quiet else None


async def test_a_look_card_is_quiet_until_its_own_merge_can_be_pressed(
    client: httpx.AsyncClient, own: tuple[str, str]
) -> None:
    _held(RUNNING)
    facts = await _look(client, *own)
    assert facts is not None
    assert (facts["checks_passed"], facts["checks_total"], facts["refused"]) == (6, 7, None)
    _held(PASSED, merge={"allowed": True, "reason": None}, mergeable={"state": "clean"})
    assert await _look(client, *own) is None


async def test_a_look_card_github_would_not_merge_is_quiet_and_says_why(
    client: httpx.AsyncClient, own: tuple[str, str]
) -> None:
    off = {"allowed": False, "reason": "Behind the base branch."}
    _held(PASSED, merge=off, mergeable={"state": "behind"})
    facts = await _look(client, *own)
    assert facts is not None and facts["refused"] == "Behind the base branch."
    # GitHub still working it out is no refusal: the card does not blink away.
    _held(PASSED, merge=off, mergeable={"state": "checking"})
    assert await _look(client, *own) is None


@pytest.mark.parametrize(
    ("ci", "change"),
    [
        (RUNNING, {}),
        ({"state": "failing", "passing": 6, "total": 7}, {}),
        (PASSED, {"draft": True}),
    ],
    ids=["running", "failing", "draft"],
)
async def test_a_stuck_look_card_comes_back(
    client: httpx.AsyncClient,
    own: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
    ci: dict[str, Any],
    change: dict[str, Any],
) -> None:
    _held(ci, **change)
    monkeypatch.setattr(look_merge, "STALL_S", 0.0)
    assert await _look(client, *own) is not None
    monkeypatch.setattr(look_merge, "PENDING_STALL_S", 0.0)
    assert await _look(client, *own) is None
    monkeypatch.setattr(progress, "_busy", lambda _conv: True)
    assert await _look(client, *own) is not None


async def test_a_push_starts_a_quiet_look_cards_wait_over(
    client: httpx.AsyncClient, own: tuple[str, str]
) -> None:
    failing = {"state": "failing", "passing": 6, "total": 7}
    _held(failing)
    assert await _look(client, *own) is not None
    for spell, (was, since, seen) in list(look_merge._idle_since.items()):
        look_merge._idle_since[spell] = (was, since - look_merge.PENDING_STALL_S, seen)
    assert await _look(client, *own) is None
    _held(failing, head_sha=NEW_SHA)
    assert await _look(client, *own) is not None


async def test_a_look_card_that_takes_a_yes_shows_before_its_checks_pass(
    client: httpx.AsyncClient, own: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Looks good, merge for me works while the checks run, so that card asks at once. On a
    draft it is refused, and before the changed files are read it may not be on offer."""
    monkeypatch.setattr(prs, "changed_paths", lambda *_: (["docs/a.md"], []))
    _held(RUNNING)
    assert await _look(client, *own) is None
    _held(RUNNING, draft=True)
    assert await _look(client, *own) is not None
    monkeypatch.setattr(prs, "changed_paths", lambda *_: None)
    _held(RUNNING)
    assert await _look(client, *own) is not None
    # A read that keeps failing hides nothing for long, and no glob means nothing to wait for.
    with monkeypatch.context() as late:
        late.setattr(look_merge, "FILES_READ_S", 0.0)
        assert await _look(client, *own) is None
    monkeypatch.setattr(look_merge, "ask_globs", lambda _: look_merge.AskGlobs())
    assert await _look(client, *own) is None


async def test_a_look_card_with_choices_is_a_question_whatever_the_checks_say(
    client: httpx.AsyncClient, own: tuple[str, str]
) -> None:
    _held(RUNNING)
    with cards.shared_state().locked() as data:
        rows = data["cards"]
        rows = rows.values() if isinstance(rows, dict) else rows
        next(r for r in rows if r["id"] == own[1])["choices"] = ["Left", "Right"]
    assert await _look(client, *own) is None


async def test_a_push_does_not_bring_a_quiet_look_card_up(
    client: httpx.AsyncClient, own: tuple[str, str]
) -> None:
    """Between a push and the first read of its checks, the held card has none."""
    _held(RUNNING, merge={"allowed": False, "reason": "CI is still running."})
    prs.note_pull(REPO, 5, gpull(head={"sha": NEW_SHA, "ref": "b"}))
    assert "ci" not in (prs.held_card(github.GitHubSettings.from_env(), REPO.lower(), 5) or {})
    assert await _look(client, *own) is not None


async def test_a_quiet_look_cards_step_stays_off_the_owner_beside_a_pop_up(
    client: httpx.AsyncClient, own: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _held(RUNNING)
    asked = progress.Questions(cards={own[1]: 1.0}, popup=True)
    monkeypatch.setattr(progress, "open_questions", lambda _sid: asked)
    assert await _look(client, *own) is not None


async def test_a_look_card_not_read_yet_stays_the_owners(
    client: httpx.AsyncClient, own: tuple[str, str]
) -> None:
    prs._cards.clear()
    assert await _look(client, *own) is None
    _held({"state": "unknown", "passing": 1, "total": 2})
    assert await _look(client, *own) is None


async def test_a_quiet_look_card_needs_no_ask_me_to_merge(
    client: httpx.AsyncClient, own: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file lists stop the gate in every Git mode, so the card and its line do not depend
    on the mode."""

    async def never(*_a: object) -> None:
        return None

    monkeypatch.setattr(router_module, "_merge_on_owner", never)
    _held(RUNNING)
    assert await _look(client, *own) is not None
