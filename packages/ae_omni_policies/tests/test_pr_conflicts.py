"""A pull request that conflicts with its base: read, listed and asked for (2026-12-10)."""

# ruff: noqa: F811 (fixtures imported from test_cards are named again as arguments)

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_cards import _state, _World, world  # noqa: F401 (fixtures)
from test_merge_watch import REPO, URL, FakeGitHub, Harness, _pull

from ae_omni_policies import continuation, github, labels, merge_watch, pr_conflicts, prs
from ae_omni_policies import router as router_module
from ae_omni_policies.card_markers import refuse_card_markers

KEY = f"{REPO}#196"
SHA = "a" * 40


def _open(mergeable: bool | None, *, head: str = SHA, **extra: Any) -> dict[str, Any]:
    return _pull(
        mergeable=mergeable,
        mergeable_state={True: "clean", False: "dirty", None: "unknown"}[mergeable],
        head={"sha": head, "ref": "topic", "repo": {"full_name": REPO}},
        base={"ref": "main", "repo": {"full_name": REPO}},
        user={"login": "ae-automation-bot"},
        **extra,
    )


def _ok(body: dict[str, Any], etag: str) -> httpx.Response:
    return httpx.Response(200, json=body, headers={"etag": etag})


@pytest.fixture()
def gh() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture()
async def harness(tmp_path: Path, gh: FakeGitHub, monkeypatch: pytest.MonkeyPatch):
    made = Harness(tmp_path / "ae-merge-watch.json", gh)
    yield made
    await made.watcher.aclose()
    monkeypatch.setattr(merge_watch, "current", None)


def test_a_conflicting_draft_reads_conflicted() -> None:
    draft = _open(False, draft=True)
    draft["mergeable_state"] = "draft"  # GitHub says "draft" for every draft
    assert prs.mergeability(draft)["state"] == "conflicted"
    assert pr_conflicts.reading(draft) is True
    assert prs.mergeability(_open(True, draft=True))["state"] == "draft"


async def test_the_watcher_keeps_the_last_value_and_clears_on_merge(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [
        _ok(_open(False), '"1"'),
        _ok(_open(None), '"2"'),
        _ok(_pull("merged"), '"3"'),
    ]
    await harness.tick()
    since = harness.watcher.conflicts[KEY]["since"]
    await harness.tick()
    assert harness.watcher.conflicts[KEY]["conflict"] is True
    assert harness.watcher.conflicts[KEY]["since"] == since
    await harness.tick()
    assert KEY not in harness.watcher.conflicts


async def test_conflicts_live_beside_the_records_so_a_rollback_keeps_them(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [_ok(_open(False), '"1"')]
    await harness.tick()
    body = json.loads(harness.path.read_text())
    assert body["conflicts"][KEY]["conflict"] is True
    # The previous release builds each record from every key of its row.
    assert "conflict" not in body["prs"][KEY] and "head" not in body["prs"][KEY]
    await harness.restart()
    assert harness.watcher.conflicts[KEY]["head"] == SHA


async def test_a_record_never_read_is_fetched_without_its_etag(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [_ok(_open(True), '"1"')]
    await harness.tick()
    harness.watcher.conflicts.clear()  # as a store written by the release before
    await harness.tick()
    assert "if-none-match" not in gh.seen[-1].headers
    await harness.tick()
    assert gh.seen[-1].headers["if-none-match"] == '"1"'


async def test_the_cooldown_is_per_head_and_survives_a_restart(
    harness: Harness, gh: FakeGitHub
) -> None:
    gh.answers = [_ok(_open(False), '"1"')]
    await harness.tick()
    now = harness.clock[0]
    assert harness.watcher.claim_fix(KEY, SHA, now) is None
    await harness.restart()
    assert harness.watcher.claim_fix(KEY, SHA, now + 60) == now
    assert harness.watcher.claim_fix(KEY, "b" * 40, now + 60) is None
    assert harness.watcher.claim_fix(KEY, "b" * 40, now + 60 + pr_conflicts.COOLDOWN_S) is None
    # The chat the line went to is kept too, across a restart (2026-12-17).
    harness.watcher.claim_fix(KEY, "c" * 40, now + 120, "conv_a")
    await harness.restart()
    assert harness.watcher.conflicts[KEY]["sent_to"] == "conv_a"


def test_a_new_head_github_has_not_worked_out_is_unknown_not_the_old_conflict() -> None:
    held = pr_conflicts.entry({}, _open(False), 1.0)
    assert pr_conflicts.entry(held, _open(None), 2.0)["conflict"] is True  # same head
    moved = pr_conflicts.entry(held, _open(None, head="b" * 40), 2.0)
    # Unknown is no end: the start is kept for a new head that still conflicts (fix round 1).
    assert moved["conflict"] is None and moved["since"] == 1.0
    again = pr_conflicts.entry(moved, _open(False, head="b" * 40), 3.0)
    assert again["conflict"] is True and again["since"] == 1.0
    assert pr_conflicts.entry(moved, _open(True, head="b" * 40), 3.0)["since"] is None


def test_fixing_lasts_fix_wait_at_one_head() -> None:
    held = pr_conflicts.entry({}, _open(False), 1.0) | {"sent_head": SHA, "sent_at": 100.0}
    assert pr_conflicts.fixing(held, 100.0 + pr_conflicts.FIX_WAIT_S - 1)
    assert not pr_conflicts.fixing(held, 100.0 + pr_conflicts.FIX_WAIT_S)
    assert not pr_conflicts.fixing(held | {"head": "b" * 40}, 101.0)
    assert not pr_conflicts.fixing(held | {"conflict": False}, 101.0)


def test_the_fixed_text_is_a_server_note_an_agent_cannot_send() -> None:
    text = pr_conflicts.fix_text(REPO, 196, "main", URL)
    # Several presses reach the chat as one message of such lines (the web's aeFixJoin.ts).
    for sent in (text, f"{text}\n{text}\nDo these in one go, then report once."):
        assert continuation.is_system_continuation(sent)
        event = {
            "type": "tool_call",
            "target": "sys_session_send",
            "data": {"arguments": {"input": sent}},
        }
        assert refuse_card_markers(event)["result"] == "DENY"


# ── the list and the route ───────────────────────────────────────────────


class _Watch:
    """The routes' view of the watcher: the real one, its GitHub answered from a table."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.pull = _open(False)
        self.tracked = {URL: [{"id": "conv_a"}]}
        self.session: dict[str, Any] = {"labels": {}}
        self.watcher = merge_watch.MergeWatcher(
            github.GitHubSettings(token="test-token", login="octocat"),
            discover=None,  # type: ignore[arg-type] (never ticked)
            post=None,  # type: ignore[arg-type]
            store=merge_watch.StateFile(tmp_path / "watch.json"),
        )
        self.watcher.records[KEY] = merge_watch.Watched(
            repo=REPO, number=196, url=URL, state="open", sessions=["conv_a"]
        )
        self.watcher.conflicts[KEY] = pr_conflicts.entry({}, self.pull, 1.0)
        monkeypatch.setattr(merge_watch, "current", self.watcher)

        async def tracked(convs: Any, fetch: Any, **_kw: Any) -> Any:
            return self.tracked, [], len(convs)

        async def fresh(*_: Any) -> dict[str, Any]:
            return self.pull

        async def session(request: Any, session_id: str) -> dict[str, Any]:
            return self.session

        async def authors(client: Any = None) -> set[str]:
            return {"ae-automation-bot", "octocat"}

        monkeypatch.setattr(prs, "tracked_by_session", tracked)
        monkeypatch.setattr(router_module, "_fresh_pull", fresh)
        monkeypatch.setattr(router_module, "_session_body", session)
        monkeypatch.setattr(self.watcher, "own_authors", authors)


@pytest.fixture
def watch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Watch:
    return _Watch(monkeypatch, tmp_path)


async def _conflict_rows(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    body = (await client.get("/v1/ae/cards/waiting?conflicts=1")).json()
    return [item for item in body["items"] if item["kind"] == "conflict"]


async def test_a_conflict_waits_on_you_once_the_chat_is_idle(
    client: httpx.AsyncClient, world: _World, watch: _Watch
) -> None:
    world.add("conv_a")
    (row,) = await _conflict_rows(client)
    assert (row["id"], row["session_id"], row["can_fix"]) == (f"conflict:{KEY}", "conv_a", True)
    assert row["url"] == URL and row["fix_sent_at"] is None
    # Round 4: conflicts always list, so every reader's counts agree.
    plain = (await client.get("/v1/ae/cards/waiting")).json()
    assert plain["total"] == 1 and plain["counts"]["conflict"] == 1

    world.add("conv_a", labels={labels.STATUS: labels.REFERENCE})
    assert await _conflict_rows(client) == []


@pytest.mark.parametrize("case", ["busy", "new"])
async def test_the_button_is_there_at_once_and_counts_as_no_ones(
    client: httpx.AsyncClient, world: _World, watch: _Watch, case: str
) -> None:
    """A busy chat's conflict, or one first seen a minute ago, is listed for its button."""
    if case == "busy":
        world.add("conv_a", live_status="running")
    else:
        world.add("conv_a")
        watch.watcher.conflicts[KEY]["since"] = watch.watcher._clock() - 60
    body = (await client.get("/v1/ae/cards/waiting")).json()
    (row,) = [i for i in body["items"] if i["kind"] == "conflict"]
    assert row["with_chat"] is True and row["can_fix"] is True
    assert body["total"] == 0 and body["counts"]["conflict"] == 0
    assert body["counts_by_session"] == {}
    # The press works in that state too.
    assert (await _fix(client)).status_code == 200


async def test_no_conflict_row_for_a_chat_the_caller_may_not_see(
    client: httpx.AsyncClient, world: _World, watch: _Watch
) -> None:
    world.add("conv_a")
    world.hidden.add("conv_a")
    assert await _conflict_rows(client) == []


async def _fix(client: httpx.AsyncClient, **headers: str) -> httpx.Response:
    return await client.post(
        "/v1/ae/prs/fix-conflicts",
        json={"session_id": "conv_a", "pr": URL},
        headers={"Sec-Fetch-Site": "same-origin"} | headers,
    )


async def test_fix_conflicts_returns_the_line_once_per_head(
    client: httpx.AsyncClient, world: _World, watch: _Watch
) -> None:
    world.add("conv_a")
    done = await _fix(client)
    assert done.status_code == 200, done.text
    assert done.json()["message"] == pr_conflicts.fix_text(REPO, 196, "main", URL)
    assert world.posts == []  # the page sends it, through the chat's own queue
    assert (await _fix(client)).status_code == 429
    (row,) = await _conflict_rows(client)
    assert row["fix_sent_at"] is not None


@pytest.mark.parametrize(
    "case",
    ["archived", "reference", "reviewer", "fork", "author", "clean", "unknown", "untracked"],
)
async def test_fix_conflicts_refuses(
    client: httpx.AsyncClient, world: _World, watch: _Watch, case: str
) -> None:
    world.add("conv_a", archived=case == "archived")
    if case == "reference":
        world.add("conv_a", labels={labels.STATUS: labels.REFERENCE})
    elif case == "reviewer":
        watch.session = {"labels": {labels.ROLE: "reviewer"}}
    elif case == "fork":
        watch.pull["head"]["repo"] = {"full_name": "someone/repo"}
    elif case == "author":
        watch.pull["user"] = {"login": "someone"}
    elif case in ("clean", "unknown"):
        watch.pull = _open(True if case == "clean" else None)
    elif case == "untracked":
        watch.tracked = {}
    response = await _fix(client)
    assert response.status_code in (403, 409), response.text
    assert "message" not in response.json()


async def test_fix_conflicts_takes_only_the_browser(
    client: httpx.AsyncClient, world: _World, watch: _Watch
) -> None:
    world.add("conv_a")
    for headers in (
        {"Sec-Fetch-Site": "none"},
        {"Authorization": "Bearer x"},
        {"Origin": "https://elsewhere.example"},
    ):
        assert (await _fix(client, **headers)).status_code == 403, headers


# ── a sent fix is the chat's, not the owner's (2026-12-17) ──────────────


async def test_a_sent_fix_lists_as_the_chats_and_counts_nothing(
    client: httpx.AsyncClient, world: _World, watch: _Watch
) -> None:
    world.add("conv_a")
    assert (await _fix(client)).status_code == 200
    (row,) = await _conflict_rows(client)
    assert row["fixing"] is True and row["fix_sent_to"] == "conv_a"
    assert row["fix_sent_to_title"] and row["fix_chat_busy"] is False
    plain = (await client.get("/v1/ae/cards/waiting")).json()
    assert plain["total"] == 0 and plain["counts"].get("conflict", 0) == 0
    assert plain["counts_by_session"].get("conv_a", 0) == 0
    # The chat running the fix still lists the row, now busy.
    world.add("conv_a", live_status="running")
    (row,) = await _conflict_rows(client)
    assert row["fixing"] is True and row["fix_chat_busy"] is True


async def test_a_sent_fix_to_a_chat_the_caller_cannot_open_names_nothing(
    client: httpx.AsyncClient, world: _World, watch: _Watch
) -> None:
    """Fix round 1, F2: no id, title or busy state of a chat the caller may not open, and no
    stand-in from the owning chat's state."""
    world.add("conv_a")
    world.add("conv_hidden")
    world.hidden.add("conv_hidden")
    assert (await _fix(client)).status_code == 200
    watch.watcher.conflicts[KEY]["sent_to"] = "conv_hidden"
    world.add("conv_a", live_status="running")  # the owning chat's state is no stand-in
    (row,) = await _conflict_rows(client)
    assert row["fixing"] is True
    assert row["fix_sent_to"] is None and row["fix_sent_to_title"] is None
    assert row["fix_chat_busy"] is None


async def test_a_sent_fix_returns_to_the_owner_after_fix_wait(
    client: httpx.AsyncClient, world: _World, watch: _Watch
) -> None:
    world.add("conv_a")
    assert (await _fix(client)).status_code == 200
    held = watch.watcher.conflicts[KEY]
    held["sent_at"] -= pr_conflicts.FIX_WAIT_S
    (row,) = await _conflict_rows(client)
    assert not row.get("fixing") and row["fix_sent_at"] == held["sent_at"]
    plain = (await client.get("/v1/ae/cards/waiting")).json()
    assert plain["total"] == 1 and plain["counts"]["conflict"] == 1


async def test_a_new_head_still_conflicting_counts_again(
    client: httpx.AsyncClient, world: _World, watch: _Watch
) -> None:
    world.add("conv_a")
    assert (await _fix(client)).status_code == 200
    held = watch.watcher.conflicts[KEY]
    watch.watcher.conflicts[KEY] = pr_conflicts.entry(held, _open(False, head="b" * 40), 2.0)
    (row,) = await _conflict_rows(client)
    assert not row.get("fixing") and row["fix_sent_at"] is None
    assert (await client.get("/v1/ae/cards/waiting")).json()["total"] == 1


async def test_a_new_head_github_has_not_read_lists_no_row(
    client: httpx.AsyncClient, world: _World, watch: _Watch
) -> None:
    world.add("conv_a")
    held = watch.watcher.conflicts[KEY]
    watch.watcher.conflicts[KEY] = pr_conflicts.entry(held, _open(None, head="b" * 40), 2.0)
    assert await _conflict_rows(client) == []
