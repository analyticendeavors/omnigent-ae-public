"""Quiet scheduled runs (2026-12-14): the sidecar tables, the fingerprint, the fire observer,
the owner's route, and the places that make a quiet run's pull request trackable.

Real SQLite stores throughout (the retention tests' ``World``); the fire observer is called with
a real ``FireEvent``.
"""

from __future__ import annotations

import gc
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import Request
from omnigent.runtime import get_conversation_store
from omnigent.server.scheduled import retention as upstream_retention
from omnigent.server.scheduled import task_account
from test_retention import REFERENCE, TASK_NAME, World

from ae_omni_policies import (
    auth,
    git_mode,
    git_mode_created,
    git_mode_scan,
    labels,
    retention,
    scheduled_quiet,
)
from ae_omni_policies import router as router_module

BROWSER = {"Sec-Fetch-Site": "same-origin"}
BEARER = {**BROWSER, "Authorization": "Bearer cli-token"}
SETTING = {
    "quiet": True,
    "mode": "main",
    "branch": "claude/design-system-extraction-02b086",
    "repo": "acme/design",
    "bot": "acme-bot",
}


@pytest.fixture()
def world(ae_stores: dict[str, Any], db_uri: str) -> World:
    return World(ae_stores, db_uri)


@pytest.fixture(autouse=True)
def _cookie_checked(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    async def checked(request: Request, user: Any) -> tuple[str | None, bool]:
        why, _ = await auth.browser_problem(request, user)
        return why, why is None

    monkeypatch.setattr(router_module, "browser_problem", checked)
    yield


def _event(world: World, task: Any, conv_id: str) -> Any:
    return upstream_retention.FireEvent(task=task, conversation_id=conv_id, deps=world.deps)


def _set(world: World, task: Any, **over: Any) -> scheduled_quiet.TaskRow:
    return scheduled_quiet.set_task(world.tasks, task, owner="local", **{**SETTING, **over})


# ── the tables ───────────────────────────────────────────────────────────────


def test_task_and_run_rows_round_trip(world: World) -> None:
    task = world.task()
    row = _set(world, task)
    assert scheduled_quiet.get_task(world.tasks, task.id) == row
    assert [r.task_id for r in scheduled_quiet.list_quiet_tasks(world.tasks)] == [task.id]
    _set(world, task, quiet=False)
    assert scheduled_quiet.list_quiet_tasks(world.tasks) == []
    run = scheduled_quiet.RunRow("conv_a", task.id, scheduled_quiet.PENDING, 5.0)
    scheduled_quiet.put_run(world.tasks, run)
    assert scheduled_quiet.get_run(world.tasks, "conv_a") == run
    assert scheduled_quiet.pending_run_ids(get_conversation_store()) == {"conv_a"}
    scheduled_quiet.put_run(world.tasks, replace(run, state=scheduled_quiet.OK))
    assert scheduled_quiet.pending_run_ids(world.tasks) == set()
    scheduled_quiet.delete_run(world.tasks, "conv_a")
    scheduled_quiet.delete_task(world.tasks, task.id)
    assert scheduled_quiet.get_run(world.tasks, "conv_a") is None
    assert scheduled_quiet.get_task(world.tasks, task.id) is None


def test_a_store_without_a_database_keeps_rows_in_memory() -> None:
    store = SimpleNamespace()
    run = scheduled_quiet.RunRow("c", "t", scheduled_quiet.PENDING, 1.0)
    scheduled_quiet.put_run(store, run)
    assert scheduled_quiet.pending_run_ids(store) == {"c"}


def test_a_freed_engine_is_not_remembered_as_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Readiness was kept by ``id(engine)``: an engine at a reused address then got no tables."""
    from omnigent.db import utils
    from sqlalchemy import create_engine

    url = f"sqlite:///{tmp_path / 'quiet.db'}"
    monkeypatch.setattr(utils, "get_or_create_engine", lambda location: create_engine(location))
    gc.collect()
    before = len(scheduled_quiet._ready_engines)
    engine = scheduled_quiet._engine_for(SimpleNamespace(storage_location=url))
    assert len(scheduled_quiet._ready_engines) > before
    engine.dispose()
    del engine
    gc.collect()
    assert len(scheduled_quiet._ready_engines) <= before


def test_an_unreadable_table_raises_store_error_and_expectation_fails_closed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_store: Any) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(scheduled_quiet, "_engine_for", broken)
    with pytest.raises(scheduled_quiet.StoreError):
        scheduled_quiet.get_task(world.tasks, "t")
    with pytest.raises(scheduled_quiet.StoreError):
        scheduled_quiet.pending_run_ids(world.tasks)
    with pytest.raises(scheduled_quiet.StoreError):
        scheduled_quiet.expectation(world.tasks, "c")


def test_set_task_refuses_an_unknown_mode(world: World) -> None:
    with pytest.raises(ValueError, match="mode"):
        _set(world, world.task(), mode="away")


# ── the fingerprint ──────────────────────────────────────────────────────────


def test_fingerprint_follows_the_task_not_its_last_run(world: World) -> None:
    task = world.task()
    before = scheduled_quiet.fingerprint(world.tasks, task)
    ran = world.tasks.update(task.id, last_run_at=123, last_run_conversation_id="0" * 32)
    assert scheduled_quiet.fingerprint(world.tasks, ran) == before
    for change in ({"prompt": "something else"}, {"max_cost_usd": 3.0}, {"rrule": "FREQ=DAILY"}):
        edited = world.tasks.update(task.id, **change)
        assert scheduled_quiet.fingerprint(world.tasks, edited) != before, change
        world.tasks.update(task.id, **{k: getattr(task, k) for k in change})


def test_fingerprint_covers_the_account_pin(world: World) -> None:
    task = world.task()
    before = scheduled_quiet.fingerprint(world.tasks, task)
    task_account.set_account(world.tasks, task.id, "AE Backup")
    assert scheduled_quiet.fingerprint(world.tasks, task) != before


# ── the observer ─────────────────────────────────────────────────────────────


def test_registered_ahead_of_retention() -> None:
    import ae_omni_policies

    assert ae_omni_policies.QUIET_RUNS_REGISTERED is True
    seen = upstream_retention.registered_fire_observers()
    assert seen.index(scheduled_quiet.on_fired) < seen.index(retention.prune_after_fire)


async def test_a_quiet_task_run_is_archived_labelled_and_given_its_mode(world: World) -> None:
    task = world.task()
    _set(world, task)
    conv = world.run(task, session_labels={})
    await scheduled_quiet.on_fired(_event(world, task, conv))
    held = world.conversations.get_conversation(conv)
    assert held.archived is True
    assert held.labels[labels.BRANCH] == SETTING["branch"]
    assert held.labels[labels.REPO] == SETTING["repo"]
    assert git_mode.resolve(conv, world.conversations).mode == "main"
    assert scheduled_quiet.get_run(world.tasks, conv).state == scheduled_quiet.PENDING
    assert scheduled_quiet.expectation(world.tasks, conv) == (
        "acme-bot",
        SETTING["branch"],
        "acme/design",
    )
    assert scheduled_quiet.get_run(world.tasks, conv).user_id == getattr(task, "user_id", None)


async def test_a_task_with_no_row_is_left_alone(world: World) -> None:
    task = world.task()
    conv = world.run(task, session_labels={})
    await scheduled_quiet.on_fired(_event(world, task, conv))
    held = world.conversations.get_conversation(conv)
    assert held.archived is False and labels.BRANCH not in held.labels
    assert scheduled_quiet.get_run(world.tasks, conv) is None


async def test_an_edited_task_leaves_its_run_visible(world: World) -> None:
    task = world.task()
    _set(world, task)
    edited = world.tasks.update(task.id, prompt="new prompt")
    conv = world.run(edited, session_labels={})
    await scheduled_quiet.on_fired(_event(world, edited, conv))
    held = world.conversations.get_conversation(conv)
    assert held.archived is False and labels.BRANCH not in held.labels
    assert scheduled_quiet.get_run(world.tasks, conv) is None
    assert git_mode.resolve(conv, world.conversations).mode == "ask"


async def test_quiet_off_applies_nothing(world: World) -> None:
    task = world.task()
    _set(world, task, quiet=False, mode="ready")
    conv = world.run(task, session_labels={})
    await scheduled_quiet.on_fired(_event(world, task, conv))
    held = world.conversations.get_conversation(conv)
    assert held.archived is False
    assert labels.BRANCH not in held.labels and labels.REPO not in held.labels
    assert git_mode.resolve(conv, world.conversations).mode != "ready"
    assert scheduled_quiet.get_run(world.tasks, conv) is None


async def test_an_unreadable_table_leaves_the_run_visible(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = world.task()
    _set(world, task)
    conv = world.run(task, session_labels={})

    def broken(*_a: Any, **_k: Any) -> None:
        raise scheduled_quiet.StoreError("down")

    monkeypatch.setattr(scheduled_quiet, "get_task", broken)
    await scheduled_quiet.on_fired(_event(world, task, conv))
    assert world.conversations.get_conversation(conv).archived is False


async def test_the_whole_fire_path_archives_a_quiet_run(world: World) -> None:
    """A real fire through upstream's fire path, with an injected launch."""
    import asyncio
    import uuid

    from omnigent.server.scheduled import fire as fire_mod
    from omnigent.server.scheduled.fire import build_on_fire
    from tests.server.scheduled.test_fire import (
        FakeAgentStore,
        FakeHostRegistry,
        FakeHostStore,
        FakePermissionStore,
        _FakeAgent,
        _FakeHost,
    )

    host_id = uuid.uuid4().hex
    task = world.task()
    task = world.tasks.update(task.id, host_id=host_id, workspace="/home/user")
    _set(world, task)

    async def launch(conv: Any, fired: Any) -> None:
        return None

    agent_store = FakeAgentStore({task.agent_id: _FakeAgent(task.agent_id)})
    agent_store.supports_user_agents = False
    deps = replace(
        world.deps,
        agent_store=agent_store,
        permission_store=FakePermissionStore(),
        host_store=FakeHostStore({host_id: _FakeHost(host_id, "local")}),
        host_registry=FakeHostRegistry(online={host_id}),
    )
    assert await build_on_fire(deps, launch_dispatch=launch)(0, task.id)
    for _ in range(200):
        pending = [t for t in fire_mod._PENDING_FIRES if not t.done()]
        if not pending:
            break
        await asyncio.gather(*pending, return_exceptions=True)
    fired = world.tasks.get(task.id).last_run_conversation_id
    assert fired is not None
    assert world.conversations.get_conversation(fired).archived is True
    assert scheduled_quiet.get_run(world.tasks, fired).state == scheduled_quiet.PENDING


# ── retention, the scan and the created check ────────────────────────────────


def test_retention_keeps_an_unjudged_quiet_run() -> None:
    from omnigent.entities.conversation import Conversation

    conv = Conversation(
        id="c1",
        created_at=1,
        updated_at=1,
        root_conversation_id="c1",
        title=TASK_NAME,
        labels=dict(REFERENCE),
    )
    kwargs = {"task_name": TASK_NAME, "just_fired": "new", "live": retention.IDLE}
    assert retention.keep_reason(conv, **kwargs) is None
    assert (
        retention.keep_reason(conv, quiet_pending=frozenset({"c1"}), **kwargs)
        == "quiet run not yet judged"
    )


async def test_prune_skips_a_pending_quiet_run(world: World) -> None:
    task = world.task()
    old = world.run(task, archived=True)
    scheduled_quiet.put_run(
        world.tasks, scheduled_quiet.RunRow(old, task.id, scheduled_quiet.PENDING, 1.0)
    )
    just_fired = world.run(task)
    assert await world.prune(task, just_fired, keep=1) == []
    assert world.exists(old)
    scheduled_quiet.put_run(
        world.tasks, scheduled_quiet.RunRow(old, task.id, scheduled_quiet.OK, 1.0)
    )
    assert await world.prune(task, just_fired, keep=1) == [old]


def test_the_scan_reads_an_archived_pending_quiet_run_every_pass() -> None:
    active = SimpleNamespace(id="a", archived=False, labels={})
    archived = SimpleNamespace(id="b", archived=True, labels={})
    quiet_run = SimpleNamespace(id="c", archived=True, labels={})
    rows = [active, archived, quiet_run]
    assert git_mode_scan.chosen_chats(rows, False, {"c"}) == [active, quiet_run]
    assert git_mode_scan.chosen_chats(rows, False, set()) == [active]
    assert git_mode_scan.chosen_chats(rows, True, set()) == rows


async def test_the_created_claim_needs_the_stored_bot_and_branch(world: World) -> None:
    task = world.task()
    _set(world, task)
    conv = world.run(task, session_labels={})
    await scheduled_quiet.on_fired(_event(world, task, conv))

    def pull(login: str, ref: str, base: str = "Acme/Design") -> dict[str, Any]:
        return {
            "user": {"login": login},
            "head": {"ref": ref},
            "base": {"repo": {"full_name": base}},
        }

    fits = git_mode_created._quiet_run_fits
    assert fits(conv, pull("acme-bot", SETTING["branch"])) is True
    assert fits(conv, pull("ACME-BOT", SETTING["branch"])) is True
    assert fits(conv, pull("someone-else", SETTING["branch"])) is False
    assert fits(conv, pull("acme-bot", "other-branch")) is False
    assert fits(conv, {}) is False
    assert fits(conv, pull("acme-bot", SETTING["branch"], base="acme/other")) is False
    plain = world.conversations.create_conversation(title="plain").id
    assert fits(plain, pull("anyone", "any")) is True


async def test_a_quiet_runs_stored_branch_and_bot_confirm_its_created_claim(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The evidence rule (2026-12-14): the owner-stored branch is the run's branch source and
    its stored bot stands in for the agent login, so no agent login needs to be set."""
    monkeypatch.delenv(git_mode_created.AGENT_LOGINS_ENV, raising=False)
    task = world.task()
    _set(world, task)
    conv = world.run(task, session_labels={})
    await scheduled_quiet.on_fired(_event(world, task, conv))
    url = "https://github.com/acme/design/pull/3"
    here = {"full_name": "Acme/Design"}

    def opened(login: str, ref: str = SETTING["branch"]) -> dict[str, Any]:
        return {
            "created_at": "2099-01-01T00:00:00Z",
            "user": {"login": login},
            "head": {"ref": ref, "repo": here},
            "base": {"repo": here},
        }

    async def confirm(pull: dict[str, Any]) -> bool | None:
        git_mode_created.reset()
        return await git_mode_created.confirm(conv, url, _no_fetch, pull=pull)

    async def _no_fetch(_url: str) -> dict[str, Any] | None:
        return None

    assert await confirm(opened("acme-bot")) is True
    assert await confirm(opened("someone-else")) is False
    assert await confirm(opened("acme-bot", "other-branch")) is False


async def test_a_helper_of_a_quiet_run_gets_the_runs_expectation(world: World) -> None:
    task = world.task()
    _set(world, task)
    lead = world.run(task, session_labels={})
    await scheduled_quiet.on_fired(_event(world, task, lead))
    helper = world.conversations.create_conversation(title="helper").id
    other = world.conversations.create_conversation(title="not a helper").id
    git_mode.record_child(git_mode.shared_state(), helper, caller=lead)
    good = {
        "user": {"login": "acme-bot"},
        "head": {"ref": SETTING["branch"]},
        "base": {"repo": {"full_name": "acme/design"}},
    }
    fits = git_mode_created._quiet_run_fits
    assert fits(helper, good) is True
    assert fits(helper, {**good, "head": {"ref": "another-branch"}}) is False
    assert fits(helper, {**good, "user": {"login": "someone"}}) is False
    assert fits(other, {**good, "head": {"ref": "another-branch"}}) is True


async def test_a_deleted_setting_leaves_the_run_with_no_claim(world: World) -> None:
    task = world.task()
    _set(world, task)
    conv = world.run(task, session_labels={})
    await scheduled_quiet.on_fired(_event(world, task, conv))
    scheduled_quiet.delete_task(world.tasks, task.id)
    assert scheduled_quiet.expectation(world.tasks, conv) == scheduled_quiet.NOTHING
    good = {
        "user": {"login": "acme-bot"},
        "head": {"ref": SETTING["branch"]},
        "base": {"repo": {"full_name": "acme/design"}},
    }
    assert git_mode_created._quiet_run_fits(conv, good) is False


def test_enabled_at_is_kept_across_saves_and_restarts_after_quiet_goes_off(world: World) -> None:
    task = world.task()
    first = scheduled_quiet.set_task(world.tasks, task, owner="o", now=100.0, **SETTING)
    again = scheduled_quiet.set_task(world.tasks, task, owner="o", now=200.0, **SETTING)
    assert first.enabled_at == again.enabled_at == 100.0
    off = scheduled_quiet.set_task(
        world.tasks, task, owner="o", now=300.0, **{**SETTING, "quiet": False}
    )
    on = scheduled_quiet.set_task(world.tasks, task, owner="o", now=400.0, **SETTING)
    assert off.enabled_at == 0.0 and on.enabled_at == 400.0


def test_the_heartbeat_is_stored(world: World) -> None:
    assert scheduled_quiet.get_beat(world.tasks) is None
    scheduled_quiet.put_beat(world.tasks, 5.0)
    scheduled_quiet.put_beat(world.tasks, 9.0)
    assert scheduled_quiet.get_beat(world.tasks) == 9.0


# ── the owner's route ────────────────────────────────────────────────────────


def test_the_run_settings_write_has_the_browser_gate_and_the_json_and_origin_checks() -> None:
    from omnigent.server.routes._content_type import require_json_content_type
    from omnigent.server.routes._origin import require_trusted_origin

    found = False
    for route in router_module.router.routes:
        if getattr(route, "path", "") == "/scheduled-tasks/{task_id}/run-settings":
            if "PUT" not in route.methods:  # type: ignore[attr-defined]
                continue
            found = True
            calls = {dep.call for dep in route.dependant.dependencies}  # type: ignore[attr-defined]
            assert {
                auth.require_browser_caller,
                require_json_content_type,
                require_trusted_origin,
            } <= calls
    assert found


async def test_the_owner_saves_and_reads_back_a_setting(
    client: httpx.AsyncClient, world: World
) -> None:
    task = world.task()
    path = f"/v1/ae/scheduled-tasks/{task.id}/run-settings"
    assert (await client.get(path)).json() == {"configured": False}
    saved = await client.put(path, json=SETTING, headers=BROWSER)
    assert saved.status_code == 200, saved.text
    assert saved.json()["current"] is True and saved.json()["mode"] == "main"
    assert (await client.get(path)).json()["current"] is True
    world.tasks.update(task.id, prompt="edited after saving")
    assert (await client.get(path)).json()["current"] is False


async def test_a_bearer_or_a_non_browser_caller_cannot_save_a_setting(
    client: httpx.AsyncClient, world: World
) -> None:
    task = world.task()
    path = f"/v1/ae/scheduled-tasks/{task.id}/run-settings"
    for headers in (BEARER, {}, {"Sec-Fetch-Site": "cross-site"}):
        refused = await client.put(path, json=SETTING, headers=headers)
        assert refused.status_code == 403, (headers, refused.text)
    assert scheduled_quiet.get_task(world.tasks, task.id) is None


async def test_bad_bodies_and_unknown_tasks_are_refused(
    client: httpx.AsyncClient, world: World
) -> None:
    task = world.task()
    path = f"/v1/ae/scheduled-tasks/{task.id}/run-settings"
    for body in (
        {**SETTING, "mode": "away"},
        {**SETTING, "repo": "not a repo"},
        {**SETTING, "extra": 1},
        {k: v for k, v in SETTING.items() if k != "bot"},
    ):
        assert (await client.put(path, json=body, headers=BROWSER)).status_code == 422, body
    missing = await client.put(
        "/v1/ae/scheduled-tasks/nope/run-settings", json=SETTING, headers=BROWSER
    )
    assert missing.status_code == 404


async def test_only_the_tasks_owner_may_save_a_setting(
    client: httpx.AsyncClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = world.task()  # created with no owner
    monkeypatch.setattr(router_module, "_acl_user", lambda _user: "someone@example.com")
    path = f"/v1/ae/scheduled-tasks/{task.id}/run-settings"
    refused = await client.put(path, json=SETTING, headers=BROWSER)
    assert refused.status_code == 403
    assert (await client.get(path)).status_code == 403
    assert scheduled_quiet.get_task(world.tasks, task.id) is None
