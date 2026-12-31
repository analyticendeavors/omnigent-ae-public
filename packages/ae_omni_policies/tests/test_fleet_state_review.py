"""Review round 1 on the fleet snapshot (2026-12-03): recorded re-briefs, the deploy boundary,
merged pull requests, failed sources, and two users who never see or move each other's rows."""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_router import _session, home  # noqa: F401
from tests.server.helpers import create_test_session

from ae_omni_policies import deploy_state, fleet_state, labels, master_chat, prs
from ae_omni_policies import router as router_module

pytestmark = pytest.mark.usefixtures("home")

WORKING = {labels.STATUS: "working"}
PR = "https://github.com/o/r/pull/1"
OWNER = {"X-Forwarded-Email": "owner@example.com"}
MEMBER = {"X-Forwarded-Email": "member@example.com"}


@pytest.fixture(autouse=True)
def _stores(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    fleet_state.reset_store(fleet_state.SeenStore(tmp_path / "seen.json"))
    master_chat.reset_store(master_chat.MasterChatStore(tmp_path / "master.json"))
    router_module._owner_identity._permissions = None
    state = tmp_path / "auto-update"
    state.mkdir()
    monkeypatch.setenv("AE_AUTO_UPDATE_STATE", str(state))

    async def lot_ok(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"lot": {"ok": True, "items": []}}

    monkeypatch.setattr(router_module, "your_move_view", lot_ok)
    yield
    fleet_state.reset_store()
    master_chat.reset_store()


async def _master(client: httpx.AsyncClient) -> str:
    sid = await _session(client, "Master chat", {labels.STATUS: "reference"})
    master_chat.store().set(master_chat.SINGLE_USER_KEY, sid)
    return sid


def _pulls(monkeypatch: pytest.MonkeyPatch, items: list[dict[str, Any]], errors: Any = ()) -> None:
    async def fake(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"items": items, "errors": list(errors)}

    monkeypatch.setattr(router_module, "pull_requests", fake)


def _digest(client_json: dict[str, Any]) -> dict[str, Any]:
    return client_json


async def _look(client: httpx.AsyncClient, master: str, **extra: Any) -> dict[str, Any]:
    params = {"session_id": master, "full": True} | extra
    return (await client.get("/v1/ae/fleet-state", params=params)).json()


async def _gate(client: httpx.AsyncClient, master: str) -> dict[str, Any]:
    return (await client.get("/v1/ae/fleet-state/gate", params={"session_id": master})).json()


def _pr_card(sid: str, ci: str = "failing") -> dict[str, Any]:
    return {"url": PR, "state": "open", "ci": {"state": ci}, "sessions": [{"id": sid}]}


# ── H1: re-briefs are recorded, never inferred ─────────────────────────


async def test_a_rebrief_counts_only_once_the_server_recorded_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    work = await _session(client, "Build it", WORKING)
    _pulls(monkeypatch, [_pr_card(work)])
    first = await _look(client, master)
    assert "rebriefed" not in first["sessions"][0]["pr"][0]
    # Nothing in the chat's own text decides it: the row has no record until post_message sends
    # one. The gate wakes while the chat has not looked, then stays quiet.
    assert (await _gate(client, master))["wake"] is False  # first() above was a look
    assert "rebriefed" not in (await _look(client, master))["sessions"][0]["pr"][0]
    body = {"session_id": master, "target": work, "pr": PR, "problem": "ci"}
    refused = await client.post("/v1/ae/fleet-state/rebriefs", json=body | {"session_id": work})
    assert refused.status_code == 403
    for bad in ({"pr": "not a url"}, {"target": "conv_nobody"}, {"problem": "mood"}):
        got = await client.post("/v1/ae/fleet-state/rebriefs", json=body | bad)
        assert got.status_code in (404, 422), (bad, got.text)
        assert master_chat.store().rebriefs(master_chat.SINGLE_USER_KEY) == set()
    odd = {"pr": PR + "?x=1#frag"}
    assert (await client.post("/v1/ae/fleet-state/rebriefs", json=body | odd)).status_code == 200
    assert master_chat.store().rebriefs(master_chat.SINGLE_USER_KEY) == {(PR, "ci")}
    assert (await client.post("/v1/ae/fleet-state/rebriefs", json=body)).status_code == 200
    second = await _look(client, master)
    assert second["sessions"][0]["pr"][0]["rebriefed"] is True
    for _ in range(3):
        assert (await _gate(client, master))["wake"] is False


async def test_a_new_problem_on_the_same_pr_wakes_once_and_a_gone_problem_forgets(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    work = await _session(client, "Build it", WORKING)
    store = master_chat.store()
    store.add_rebrief(master_chat.SINGLE_USER_KEY, PR, "conflict", work)
    conflict = _pr_card(work, "passing") | {"mergeable": {"state": "conflicted"}}
    _pulls(monkeypatch, [conflict])
    await _look(client, master)
    assert (await _gate(client, master))["wake"] is False
    # The conflict is fixed but CI goes red: a problem with no record, so one wake.
    _pulls(monkeypatch, [_pr_card(work)])
    assert (await _gate(client, master))["wake"] is True
    assert (await _gate(client, master))["wake"] is True  # still unlooked: wakes until it looks
    await _look(client, master)
    for _ in range(3):
        assert (await _gate(client, master))["wake"] is False  # looked, not yet recorded: quiet
    # The conflict record was forgotten once the conflict went away.
    assert store.rebriefs(master_chat.SINGLE_USER_KEY) == set()


def test_the_store_keeps_rebriefs_per_user_and_lets_old_ones_lapse(tmp_path: Path) -> None:
    store = master_chat.MasterChatStore(tmp_path / "m.json")
    store.add_rebrief("a", PR, "ci", "conv_1")
    store.add_rebrief("a", PR, "ci", "conv_1")
    assert store.rebriefs("a") == {(PR, "ci")} and store.rebriefs("b") == set()
    again = master_chat.MasterChatStore(tmp_path / "m.json")
    assert again.rebriefs("a") == {(PR, "ci")}
    later = time.time() + master_chat.REBRIEF_TTL_S + 1
    assert again.rebriefs("a", later) == set()


# ── M2: the deploy boundary and the merged list ────────────────────────


def _merged(url: str, merged_at: str, updated_at: str | None = None) -> dict[str, Any]:
    return {
        "url": url,
        "state": "merged",
        "merged_at": merged_at,
        "updated_at": updated_at or merged_at,
        "sessions": [{"id": "conv_ref"}],
    }


def _stamp(delta_h: float) -> str:
    return (datetime.now(UTC) + timedelta(hours=delta_h)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hold(monkeypatch: pytest.MonkeyPatch, cards: list[dict[str, Any]], **files: str) -> None:
    state = Path(os.environ["AE_AUTO_UPDATE_STATE"])
    (state / "hold-upstream").write_text("held\n")
    for name, text in files.items():
        (state / name.replace("_", "-")).write_text(text)

    async def merged(*_a: Any, **_k: Any) -> list[dict[str, Any]]:
        return cards

    monkeypatch.setattr(router_module, "_fleet_merged", merged)


def _line(at: str, result: str) -> str:
    return f"{at} from=ae-v1 to=ae-v2 result={result}\n"


async def test_a_reference_sessions_merged_pr_is_listed_after_the_last_deploy(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    _hold(
        monkeypatch,
        [
            _merged("https://github.com/o/r/pull/7", _stamp(-1)),
            _merged("https://github.com/o/r/pull/6", _stamp(-30)),
        ],
        last=_line(_stamp(-0.5), "on-hold"),
        last_ok=_line(_stamp(-10), "ok"),
    )
    body = await _look(client, master)
    assert body["deploy"]["merged_unreleased"] == ["https://github.com/o/r/pull/7"]
    assert body["deploy"]["held"] is True and body["deploy"]["why"]


async def test_a_rolled_back_deploy_does_not_advance_the_boundary(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    state = Path(os.environ["AE_AUTO_UPDATE_STATE"])
    # ``previous`` is written before a deploy runs: here a rolled-back one wrote it just now.
    (state / "previous").write_text("ae-v1\n")
    _hold(
        monkeypatch,
        [_merged("https://github.com/o/r/pull/7", _stamp(-5))],
        last=_line(_stamp(-0.1), "rolled-back"),
        last_ok=_line(_stamp(-20), "ok"),
    )
    body = await _look(client, master)
    assert body["deploy"]["merged_unreleased"] == ["https://github.com/o/r/pull/7"]


async def test_a_comment_after_the_deploy_does_not_relist_a_released_pr(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    _hold(
        monkeypatch,
        [_merged("https://github.com/o/r/pull/5", _stamp(-12), updated_at=_stamp(-1))],
        last=_line(_stamp(-0.5), "on-hold"),
        last_ok=_line(_stamp(-10), "ok"),
    )
    assert (await _look(client, master))["deploy"]["merged_unreleased"] == []


def test_snapshot_reads_the_hold_file_the_boundary_and_an_unreadable_last(tmp_path: Path) -> None:
    (tmp_path / "last").write_text(_line("2026-12-01T10:00:00Z", "noop"))
    (tmp_path / "last-ok").write_text(_line("2026-11-30T09:00:00Z", "ok"))
    (tmp_path / "hold-upstream").write_text("x")
    block = deploy_state.snapshot(tmp_path)
    assert block["held"] is True and block["pending"] == "unknown"
    assert block["released_at"] == "2026-11-30T09:00:00Z"
    (tmp_path / "last-ok").write_text("garbage")
    assert "released_at" not in deploy_state.snapshot(tmp_path)
    (tmp_path / "last").unlink()
    gone = deploy_state.snapshot(tmp_path)
    assert gone["state"] == "unknown" and "no pass lines" in gone["why"]


async def test_fleet_merged_reads_pull_requests_of_closed_sessions_inside_14_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    recent, old = "https://github.com/o/r/pull/2", "https://github.com/o/r/pull/3"

    class Settings:
        configured = True

    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_a: Any) -> None:
            return None

    async def scan(_fetch: Any, **_k: Any) -> dict[str, Any]:
        # Both belong to a session that is already reference (closed on merge).
        return {"by_url": {recent: [{"id": "conv_ref"}], old: [{"id": "conv_ref"}]}}

    async def read_card(_client: Any, _repo: str, number: int) -> dict[str, Any]:
        when = _stamp(-24) if number == 2 else _stamp(-24 * 20)
        return {
            "state": "merged",
            "url": f"https://github.com/o/r/pull/{number}",
            "merged_at": when,
        }

    monkeypatch.setattr(router_module.github.GitHubSettings, "from_env", lambda: Settings())
    monkeypatch.setattr(router_module.github, "GitHubClient", lambda _s: FakeClient())
    monkeypatch.setattr(prs, "scan", scan)
    monkeypatch.setattr(prs, "read_card", read_card)
    cards = await router_module._fleet_merged(None, None, [], [])  # type: ignore[arg-type]
    assert [c["url"] for c in cards] == [recent]


# ── M5 and L4: failed sources ──────────────────────────────────────────


async def test_a_source_that_answers_200_with_errors_still_shows_in_sources(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    await _session(client, "Build it", WORKING)
    healthy = await _look(client, master)
    assert healthy["sources"] == []
    _pulls(monkeypatch, [], errors=[{"message": "GitHub rate limited"}])
    failing = await _look(client, master)
    assert any("pull requests" in s and "rate limited" in s for s in failing["sources"])


async def test_a_persistent_failure_wakes_once_until_the_chat_looks(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    await _look(client, master)
    assert (await _gate(client, master))["wake"] is False
    _pulls(monkeypatch, [], errors=[{"message": "GitHub down"}])
    assert (await _gate(client, master))["wake"] is True
    await _look(client, master)  # the chat read the failure
    for _ in range(3):
        assert (await _gate(client, master))["wake"] is False


async def test_a_raising_slot_limit_or_admin_probe_leaves_a_source_note_not_a_500(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)

    def boom() -> Any:
        raise RuntimeError("no limit file")

    monkeypatch.setattr(router_module.slot_limit, "resolve", boom)
    body = await client.get("/v1/ae/fleet-state", params={"session_id": master})
    assert body.status_code == 200
    assert any(s.startswith("slot limit") for s in body.json()["sources"])


async def test_a_raising_admin_probe_leaves_a_source_note_not_a_500(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)

    async def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("no accounts file")

    monkeypatch.setattr(router_module.shared_accounts_routes, "admin_state", boom)
    body = await client.get("/v1/ae/fleet-state", params={"session_id": master})
    assert body.status_code == 200
    assert any(s.startswith("admin state") for s in body.json()["sources"]), body.json()["sources"]


async def test_a_github_error_answer_does_not_prune_recorded_rebriefs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    master = await _master(client)
    work = await _session(client, "Build it", WORKING)
    store = master_chat.store()
    store.add_rebrief(master_chat.SINGLE_USER_KEY, PR, "ci", work)
    _pulls(monkeypatch, [], errors=[{"message": "GitHub down"}])
    await _look(client, master)
    assert store.rebriefs(master_chat.SINGLE_USER_KEY) == {(PR, "ci")}
    # On recovery the problem is still there and still counts as re-briefed: no second wake.
    _pulls(monkeypatch, [_pr_card(work)])
    body = await _look(client, master)
    assert body["sessions"][0]["pr"][0]["rebriefed"] is True
    assert (await _gate(client, master))["wake"] is False


# ── L2: the master chat keeps its baseline ─────────────────────────────


async def test_another_session_calling_fleet_state_cannot_evict_the_master_row(
    client: httpx.AsyncClient,
) -> None:
    master = await _master(client)
    await _look(client, master)
    others = [await _session(client, f"Lead {n}", WORKING) for n in range(5)]
    for sid in others:
        await client.get("/v1/ae/fleet-state", params={"session_id": sid})
    assert fleet_state.store().get(master_chat.SINGLE_USER_KEY, master) is not None


# ── multi-user scoping, L1 ─────────────────────────────────────────────


async def _own(client: httpx.AsyncClient, who: dict[str, str], title: str, seed: Any) -> str:
    client.headers.update(who)
    try:
        return (await create_test_session(client, title=title, labels=seed))["id"]
    finally:
        del client.headers["X-Forwarded-Email"]


async def test_two_users_never_see_or_move_each_others_rows(
    client: httpx.AsyncClient, ae_permissions: set[str]
) -> None:
    owner_master = await _own(client, OWNER, "Owner master", {labels.STATUS: "reference"})
    member_master = await _own(client, MEMBER, "Member master", {labels.STATUS: "reference"})
    owner_work = await _own(client, OWNER, "Owner work", WORKING)
    member_work = await _own(client, MEMBER, "Member work", WORKING)
    master_chat.store().set("owner@example.com", owner_master)
    master_chat.store().set("member@example.com", member_master)
    path = "/v1/ae/fleet-state"
    mine = (await client.get(path, params={"session_id": owner_master}, headers=OWNER)).json()
    theirs = (await client.get(path, params={"session_id": member_master}, headers=MEMBER)).json()
    assert [r["id"] for r in mine["sessions"]] == [owner_work]
    assert [r["id"] for r in theirs["sessions"]] == [member_work]
    # Neither can name the other's chat, read through it, or mark anything seen for it.
    for who, other in ((MEMBER, owner_master), (OWNER, member_master)):
        stolen = await client.get(path, params={"session_id": other}, headers=who)
        assert stolen.status_code == 404
        gate = await client.get(f"{path}/gate", params={"session_id": other}, headers=who)
        assert gate.json()["wake"] is True and "not your master chat" in gate.json()["reason"]
    seen = fleet_state.store().get("owner@example.com", owner_master)
    assert seen is not None and seen["v"] == mine["v"]
    assert fleet_state.store().get("member@example.com", owner_master) is None
    # A change in the member's work moves the member's token, not the owner's.
    await _own(client, MEMBER, "Member extra", WORKING)
    again = (await client.get(path, params={"session_id": owner_master}, headers=OWNER)).json()
    assert again["changes"] is None
    moved = (await client.get(path, params={"session_id": member_master}, headers=MEMBER)).json()
    assert moved["changes"]["added"]


async def test_a_non_admin_gets_no_deploy_hold_in_the_snapshot(
    client: httpx.AsyncClient, ae_permissions: set[str]
) -> None:
    member_master = await _own(client, MEMBER, "Member master", {labels.STATUS: "reference"})
    master_chat.store().set("member@example.com", member_master)
    state = Path(os.environ["AE_AUTO_UPDATE_STATE"])
    (state / "hold-upstream").write_text("x")
    (state / "last").write_text(_line(_stamp(-1), "on-hold"))
    path = "/v1/ae/fleet-state"
    member = (await client.get(path, params={"session_id": member_master}, headers=MEMBER)).json()
    assert set(member["deploy"]) <= {"state", "running", "merged_unreleased"}
    owner = (await client.get(path, headers=OWNER)).json()
    assert owner["deploy"]["held"] is True and "why" in owner["deploy"]
