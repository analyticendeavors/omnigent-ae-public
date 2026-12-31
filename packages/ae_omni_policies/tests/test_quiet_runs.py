"""The judge for quiet scheduled runs (2026-12-14): the verdict table, then the sweep over real
SQLite stores with the GitHub reads, the unarchive and the note injected."""

from __future__ import annotations

import time
import uuid
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from omnigent.db.db_models import current_workspace_id, workspace_scope
from test_prs import pr_url
from test_retention import TASK_NAME, World

from ae_omni_policies import git_mode, labels, quiet_runs, retention, scheduled_quiet

NOW = 1_800_000_000.0


def facts(**over: Any) -> quiet_runs.Facts:
    base: dict[str, Any] = {
        "now": NOW,
        "pending_since": NOW - 600,
        "archived": True,
        "run_status": "succeeded",
        "live": retention.IDLE,
        "updated_at": NOW - 600,
        "pr_states": {},
        "bridge_open": False,
        "open_prs": (),
    }
    return quiet_runs.Facts(**{**base, **over})


@pytest.mark.parametrize(
    ("over", "kind", "reason"),
    [
        ({}, "ok", ""),
        ({"pr_states": {"u": "merged"}}, "ok", ""),
        ({"run_status": "failed"}, "surface", "the run did not succeed"),
        ({"run_status": None}, "surface", "the run did not succeed"),
        ({"live": retention.FAILED}, "surface", "its last turn failed"),
        ({"pending_elicitations": 1}, "surface", "it is waiting on an approval"),
        ({"gate_open": True}, "surface", "it has an open gate"),
        ({"status": labels.BLOCKED}, "surface", "its status is blocked"),
        ({"cap": 10.0, "spend": 9.0}, "surface", "it spent close to its cost cap"),
        ({"cap": 10.0, "spend": 8.9}, "ok", ""),
        ({"cap_missing": True}, "surface", "its cost cap is not attached"),
        ({"unpriced": True}, "surface", "its model was not priced"),
        ({"pr_states": {"u": "open"}}, "surface", "a pull request it made is not merged"),
        ({"pr_states": {"u": None}}, "wait", ""),
        ({"pr_states": None}, "wait", ""),
        ({"mode_missing": True}, "surface", "its Git mode was not stored"),
        ({"open_prs": ("p",)}, "surface", "a pull request it opened is still open"),
        ({"open_prs": None}, "wait", ""),
        ({"bridge_open": True}, "surface", "a dev to main pull request is still open"),
        ({"bridge_open": None}, "wait", ""),
        ({"open_cards": 1}, "surface", "it has a question waiting"),
        ({"no_usage": True}, "wait", ""),
        (
            {"open_cards": 1, "pending_since": NOW - 5 * 3600},
            "surface",
            "not finished after 4 hours",
        ),
        (
            {"bridge_open": None, "pending_since": NOW - 5 * 3600},
            "surface",
            "not finished after 4 hours",
        ),
        ({"pending_since": NOW - 5 * 3600}, "surface", "not finished after 4 hours"),
        ({"archived": False}, "surface", "owner"),
        ({"archived": False, "pending_since": NOW - 10, "updated_at": NOW - 10}, "wait", ""),
        ({"run_status": "running", "live": retention.RUNNING}, "wait", ""),
        ({"updated_at": NOW - 30}, "wait", ""),
    ],
)
def test_the_verdict_table(over: dict[str, Any], kind: str, reason: str) -> None:
    got = quiet_runs.judge(facts(**over))
    assert (got.kind, got.reason) == (kind, reason)


# ── the sweep ────────────────────────────────────────────────────────────────


class Env:
    """A world plus the injected edges, recording what the sweep does."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.now = time.time() + 3600  # the sessions are old enough to be settled
        self.notes: list[str] = []
        self.unarchived: list[str] = []
        self.pr: dict[str, str | None] = {}
        self.bridge: bool | None = False
        self.opened: list[str] | None = []
        self.cards: set[str] = set()
        self.caps: dict[str, float] = {}
        self.post_ok = True
        self.note_users: list[str | None] = []
        self.workspaces: list[int] = []
        self.task = world.task()
        scheduled_quiet.set_task(
            world.tasks,
            self.task,
            owner="local",
            quiet=True,
            mode="main",
            branch="b",
            repo="acme/design",
            bot="acme-bot",
        )

    async def post(self, text: str, user: str | None) -> bool:
        if self.post_ok:
            self.notes.append(text)
            self.note_users.append(user)
        return self.post_ok

    async def unarchive(self, sid: str) -> bool:
        self.unarchived.append(sid)
        self.workspaces.append(current_workspace_id())
        self.world.conversations.update_conversation(sid, archived=False)
        return True

    async def pr_states(self, urls: list[str]) -> dict[str, str | None]:
        return {u: self.pr.get(u) for u in urls}

    async def bridge_open(self, _repo: str) -> bool | None:
        return self.bridge

    async def open_prs(
        self, _repo: str, _branch: str, _bot: str, _born: float
    ) -> list[str] | None:
        return self.opened

    def policies(self) -> Any:
        caps = self.caps

        def list_for_session(sid: str) -> list[Any]:
            if sid not in caps:
                return []
            return [
                SimpleNamespace(
                    name=quiet_runs.COST_POLICY,
                    enabled=True,
                    factory_params={"max_cost_usd": caps[sid]},
                )
            ]

        return SimpleNamespace(list_for_session=list_for_session)

    def sweeper(self) -> quiet_runs.Sweeper:
        return quiet_runs.Sweeper(
            chats=self.world.conversations,
            tasks=self.world.tasks,
            policies=self.policies(),
            unarchive=self.unarchive,
            post=self.post,
            pr_states=self.pr_states,
            bridge_open=self.bridge_open,
            open_prs=self.open_prs,
            card_sessions=lambda: self.cards,
            state=git_mode.shared_state(),
            clock=lambda: self.now,
        )

    def conv(
        self,
        *,
        status: str = "succeeded",
        fired_ago: float = 1000,
        session_labels: dict[str, str] | None = None,
        live_status: str | None = None,
        pending: int = 0,
        finished_ago: float | None = None,
    ) -> str:
        """An archived run session and its run row, as the fire path leaves them."""
        store = self.world.conversations
        conv = store.create_conversation(title=TASK_NAME, labels=session_labels or {})
        store.update_conversation(conv.id, archived=True)
        if live_status is not None:
            store.set_session_live_status(conv.id, live_status)
        if pending:
            store.set_pending_elicitation_count(conv.id, pending)
        store.set_session_usage(conv.id, {"total_tokens": 10, "total_cost_usd": 0.5})
        fired = int(self.now - fired_ago)
        self.world.tasks.create_run(
            uuid.uuid4().hex,
            self.task.id,
            status,
            fired,
            conversation_id=conv.id,
            fired_at=fired,
            finished_at=None if finished_ago is None else int(self.now - finished_ago),
        )
        return conv.id

    def run(
        self,
        *,
        age: float = 600,
        status: str = "succeeded",
        mode: bool = True,
        user: str | None = None,
        **kw: Any,
    ) -> str:
        """A pending quiet run, recorded *age* seconds ago, with the mode the observer stores."""
        conv = self.conv(status=status, **kw)
        if mode:
            git_mode.set_mode(git_mode.shared_state(), conv, "main", "schedule:test")
        scheduled_quiet.put_run(
            self.world.tasks,
            scheduled_quiet.RunRow(
                conv, self.task.id, scheduled_quiet.PENDING, self.now - age, user_id=user
            ),
        )
        return conv

    def track(self, conv: str, url: str) -> None:
        """What the observer and the scan leave: a run mode and a floor for its pull request."""
        state = git_mode.shared_state()
        git_mode.set_mode(state, conv, "main", "schedule:test")
        git_mode.record_scan(state, self.world.conversations, {conv: {url: "inferred"}})

    def stores(self) -> dict[str, Any]:
        """The stores a tick uses, so no test reads the process-wide ones."""
        return {"chats": self.world.conversations, "tasks": self.world.tasks, "policies": None}

    def state_of(self, conv: str) -> str:
        return scheduled_quiet.get_run(self.world.tasks, conv).state


@pytest.fixture()
def env(ae_stores: dict[str, Any], db_uri: str) -> Env:
    return Env(World(ae_stores, db_uri))


async def test_a_clean_run_is_judged_ok_and_nothing_is_said(env: Env) -> None:
    conv = env.run()
    assert (await env.sweeper().run_pass())["ok"] == 1
    assert env.state_of(conv) == scheduled_quiet.OK
    assert env.notes == [] and env.unarchived == []
    assert env.world.conversations.get_conversation(conv).archived is True


async def test_a_failed_run_comes_back_with_one_note_however_many_passes(env: Env) -> None:
    conv = env.run(status="failed")
    sweeper = env.sweeper()
    await sweeper.run_pass()
    await sweeper.run_pass()
    assert env.unarchived == [conv]
    assert len(env.notes) == 1 and "the run did not succeed" in env.notes[0]
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    held = env.world.conversations.get_conversation(conv)
    assert held.archived is False and held.labels[labels.QUIET_SURFACED] == "1"


async def test_a_pending_approval_surfaces(env: Env) -> None:
    conv = env.run(pending=1)
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert "approval" in env.notes[0]


async def test_an_open_gate_surfaces(env: Env) -> None:
    env.run(session_labels={labels.GATE: labels.GATE_OPEN})
    await env.sweeper().run_pass()
    assert "open gate" in env.notes[0]


async def test_spend_near_the_cap_or_unpriced_surfaces(env: Env) -> None:
    near, unpriced, fine = env.run(), env.run(), env.run()
    store = env.world.conversations
    store.set_session_usage(near, {"total_tokens": 10, "total_cost_usd": 9.5})
    store.set_session_usage(unpriced, {"total_tokens": 10})
    store.set_session_usage(fine, {"total_tokens": 10, "total_cost_usd": 1.0})
    env.caps = {near: 10.0, fine: 10.0}
    await env.sweeper().run_pass()
    assert [env.state_of(c) for c in (near, unpriced, fine)] == [
        scheduled_quiet.SURFACED,
        scheduled_quiet.SURFACED,
        scheduled_quiet.OK,
    ]


async def test_a_task_cost_cap_with_no_attached_policy_surfaces(env: Env) -> None:
    env.world.tasks.update(env.task.id, max_cost_usd=5.0)
    conv = env.run()
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert "cost cap is not attached" in env.notes[0]


async def test_an_open_pull_request_or_an_open_bridge_surfaces(env: Env) -> None:
    url = pr_url(7)
    conv = env.run()
    env.track(conv, url)
    env.pr = {url: "open"}
    sweeper = env.sweeper()
    await sweeper.run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert "not merged" in env.notes[0]
    bridged = env.run()
    env.bridge = True
    await sweeper.run_pass()
    assert env.state_of(bridged) == scheduled_quiet.SURFACED
    assert "dev to main" in env.notes[1]


async def test_a_merged_pull_request_and_a_closed_bridge_are_ok(env: Env) -> None:
    url = pr_url(8)
    conv = env.run()
    env.track(conv, url)
    env.pr = {url: "merged"}
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.OK


async def test_a_run_with_no_stored_mode_cannot_be_judged_ok(env: Env) -> None:
    conv = env.run(mode=False)
    state = git_mode.shared_state()
    assert quiet_runs.tracked_pull_urls(state, conv) is None
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert "Git mode was not stored" in env.notes[0]


async def test_a_run_still_going_waits_then_stalls_after_four_hours(env: Env) -> None:
    conv = env.run(live_status="running")
    sweeper = env.sweeper()
    assert (await sweeper.run_pass())["waiting"] == 1
    assert env.state_of(conv) == scheduled_quiet.PENDING
    env.now += 5 * 3600
    await sweeper.run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert "4 hours" in env.notes[0]


async def test_an_owner_who_unarchived_it_gets_no_note(env: Env) -> None:
    conv = env.run()
    env.world.conversations.update_conversation(conv, archived=False)
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert env.notes == [] and env.unarchived == []
    row = scheduled_quiet.get_run(env.world.tasks, conv)
    assert row.noted_at is not None  # nothing owed


async def test_a_note_that_could_not_be_posted_is_retried_once_it_can(env: Env) -> None:
    conv = env.run(pending=1)
    env.post_ok = False
    sweeper = env.sweeper()
    await sweeper.run_pass()
    assert scheduled_quiet.get_run(env.world.tasks, conv).noted_at is None
    env.post_ok = True
    await sweeper.run_pass()
    await sweeper.run_pass()
    assert len(env.notes) == 1
    assert scheduled_quiet.get_run(env.world.tasks, conv).noted_at is not None


async def test_a_gone_task_or_session_drops_the_row_and_notes_only_if_pending(env: Env) -> None:
    gone_conv = env.run()
    await env.world.conversations.delete_conversation(gone_conv)
    done = env.run()
    scheduled_quiet.put_run(
        env.world.tasks,
        scheduled_quiet.RunRow(done, env.task.id, scheduled_quiet.OK, env.now - 9999, None),
    )
    await env.world.conversations.delete_conversation(done)
    await env.sweeper().run_pass()
    assert scheduled_quiet.get_run(env.world.tasks, gone_conv) is None
    assert scheduled_quiet.get_run(env.world.tasks, done) is None
    assert len(env.notes) == 1 and "removed" in env.notes[0]


async def test_a_deleted_task_surfaces_its_pending_run_and_drops_its_setting(env: Env) -> None:
    conv = env.run()
    env.world.tasks.update(env.task.id, state="deleted")
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert scheduled_quiet.get_task(env.world.tasks, env.task.id) is None


async def test_an_archived_recent_run_with_no_row_surfaces(env: Env) -> None:
    conv = env.conv(fired_ago=60)
    setting = scheduled_quiet.get_task(env.world.tasks, env.task.id)
    scheduled_quiet.put_task(env.world.tasks, replace(setting, enabled_at=env.now - 86400))
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert env.unarchived == [conv] and len(env.notes) == 1


async def test_an_unarchived_run_with_no_row_is_left_alone(env: Env) -> None:
    conv = env.conv(fired_ago=60)
    env.world.conversations.update_conversation(conv, archived=False)
    await env.sweeper().run_pass()
    assert env.notes == []


async def test_a_failure_judging_one_run_surfaces_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv = env.run()

    async def broken(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("cannot read")

    monkeypatch.setattr(retention, "live_state", broken)
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert "could not be judged: RuntimeError" in env.notes[0]


async def test_an_unreadable_store_fails_the_pass(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: Any, **_k: Any) -> None:
        raise scheduled_quiet.StoreError("down")

    monkeypatch.setattr(scheduled_quiet, "list_runs", broken)
    with pytest.raises(scheduled_quiet.StoreError):
        await env.sweeper().run_pass()


# ── the heartbeat ────────────────────────────────────────────────────────────


async def test_a_stale_heartbeat_posts_one_note_and_recovery_rearms_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiet_runs.reset()
    posted: list[str] = []

    async def post_note(session_id: str, text: str) -> bool:
        posted.append(text)
        return True

    monkeypatch.setattr(quiet_runs.master_alerts, "post_note", post_note)
    registry = {"_single_user": "master1"}
    start = time.time()
    quiet_runs._heartbeat = start - 20 * 60  # the last good pass was 20 minutes ago

    def broken(*_a: Any, **_k: Any) -> None:
        raise scheduled_quiet.StoreError("down")

    working = scheduled_quiet.list_runs
    monkeypatch.setattr(scheduled_quiet, "list_runs", broken)
    for step in range(3):
        await quiet_runs.tick(
            registry,
            app=None,  # type: ignore[arg-type]
            identity=None,  # type: ignore[arg-type]
            now=start + 100 * step,
            **env.stores(),
        )
    assert len(posted) == 1 and "has not run" in posted[0]
    monkeypatch.setattr(scheduled_quiet, "list_runs", working)
    counts = await quiet_runs.tick(
        registry,
        app=None,  # type: ignore[arg-type]
        identity=None,  # type: ignore[arg-type]
        now=start + 400,
        **env.stores(),
    )
    assert counts is not None
    assert quiet_runs._stale_noted is False and quiet_runs._heartbeat == start + 400


async def test_the_tick_runs_a_pass_at_most_once_a_minute(env: Env) -> None:
    quiet_runs.reset()
    start = time.time() + 10_000
    first, soon, later = [
        await quiet_runs.tick(
            {},
            app=None,  # type: ignore[arg-type]
            identity=None,  # type: ignore[arg-type]
            now=start + at,
            **env.stores(),
        )
        for at in (0, 5, 61)
    ]
    assert first is not None and soon is None and later is not None


# ── fix round 1 ──────────────────────────────────────────────────────────────


async def test_an_open_pull_request_on_the_run_branch_surfaces_though_the_store_holds_none(
    env: Env,
) -> None:
    conv = env.run()
    env.opened = [pr_url(31)]
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert "still open" in env.notes[0]


async def test_a_github_read_failure_keeps_the_run_pending_then_it_surfaces_at_four_hours(
    env: Env,
) -> None:
    conv = env.run()
    env.opened = None
    sweeper = env.sweeper()
    assert (await sweeper.run_pass())["waiting"] == 1
    assert env.state_of(conv) == scheduled_quiet.PENDING and env.notes == []
    env.bridge = None
    env.opened = []
    assert (await sweeper.run_pass())["waiting"] == 1
    env.now += 5 * 3600
    await sweeper.run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED and "4 hours" in env.notes[0]


async def test_an_exception_in_one_row_does_not_stop_the_next(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = env.run(age=900), env.run(age=600)
    real = retention.live_state

    async def flaky(chats: Any, conv: Any) -> Any:
        if conv.id == first:
            raise RuntimeError("cannot read")
        return await real(chats, conv)

    monkeypatch.setattr(retention, "live_state", flaky)
    await env.sweeper().run_pass()
    assert env.state_of(first) == scheduled_quiet.SURFACED
    assert "could not be judged: RuntimeError" in env.notes[0]
    assert env.state_of(second) == scheduled_quiet.OK


async def test_a_store_error_reading_one_setting_surfaces_that_row_only(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv = env.run()
    real = scheduled_quiet.get_task

    def broken(store: Any, task_id: str) -> Any:
        raise scheduled_quiet.StoreError("down")

    monkeypatch.setattr(scheduled_quiet, "get_task", broken)
    await env.sweeper().run_pass()
    monkeypatch.setattr(scheduled_quiet, "get_task", real)
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert "setting could not be read" in env.notes[0]


async def test_a_run_stuck_surfacing_gets_one_note_after_three_tries(env: Env) -> None:
    conv = env.run(status="failed")
    real = env.unarchive
    refuse = {"on": True}

    async def flaky(sid: str) -> bool:
        return False if refuse["on"] else await real(sid)

    env.unarchive = flaky  # type: ignore[method-assign]
    sweeper = env.sweeper()
    await sweeper.run_pass()
    row = scheduled_quiet.get_run(env.world.tasks, conv)
    assert row.state == scheduled_quiet.SURFACING and row.reason == "the run did not succeed"
    await sweeper.run_pass()
    assert env.notes == []  # two failed tries: still quiet
    await sweeper.run_pass()  # the third failed try posts the note
    assert len(env.notes) == 1
    assert "the run did not succeed" in env.notes[0]
    assert "It could not be unarchived; open it from the link" in env.notes[0]
    await sweeper.run_pass()
    await sweeper.run_pass()
    assert len(env.notes) == 1 and env.state_of(conv) == scheduled_quiet.SURFACING
    refuse["on"] = False
    await sweeper.run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert env.world.conversations.get_conversation(conv).archived is False
    assert len(env.notes) == 1  # unarchiving at last adds no second note


async def test_a_run_stuck_surfacing_gets_its_note_after_five_minutes(env: Env) -> None:
    conv = env.run(status="failed")

    async def refuse(_sid: str) -> bool:
        return False

    env.unarchive = refuse  # type: ignore[method-assign]
    sweeper = env.sweeper()
    await sweeper.run_pass()
    assert env.notes == []
    env.now += quiet_runs.STUCK_AFTER_S + 1
    await sweeper.run_pass()
    assert len(env.notes) == 1 and "could not be unarchived" in env.notes[0]
    assert scheduled_quiet.get_run(env.world.tasks, conv).noted_at is not None


async def test_a_note_that_fails_after_the_row_is_surfaced_keeps_the_real_reason(
    env: Env,
) -> None:
    conv = env.run(pending=1)
    real, down = env.post, {"on": True}

    async def broken(text: str, user: str | None) -> bool:
        if down["on"]:
            raise RuntimeError("chat down")
        return await real(text, user)

    env.post = broken  # type: ignore[method-assign]
    sweeper = env.sweeper()
    await sweeper.run_pass()
    row = scheduled_quiet.get_run(env.world.tasks, conv)
    assert row.state == scheduled_quiet.SURFACED and row.reason == "it is waiting on an approval"
    down["on"] = False
    await sweeper.run_pass()
    assert len(env.notes) == 1 and "waiting on an approval" in env.notes[0]
    assert "could not be judged" not in env.notes[0]


async def test_ok_rows_of_a_task_whose_setting_is_gone_go_back_to_ask(env: Env) -> None:
    convs = [env.run(), env.run()]
    for conv in convs:
        scheduled_quiet.put_run(
            env.world.tasks,
            scheduled_quiet.RunRow(conv, env.task.id, scheduled_quiet.OK, env.now - 600),
        )
    scheduled_quiet.delete_task(env.world.tasks, env.task.id)
    await env.sweeper().run_pass()
    for conv in convs:
        assert git_mode.resolve(conv, env.world.conversations).mode == "ask"
        assert scheduled_quiet.get_run(env.world.tasks, conv) is None
    assert env.notes == []


async def test_github_reads_are_made_once_per_pass_and_a_slow_one_only_stalls_its_row(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    first, second = env.run(), env.run()
    calls = {"bridge": 0}

    async def counted(_repo: str) -> bool | None:
        calls["bridge"] += 1
        return False

    env.bridge_open = counted  # type: ignore[method-assign]
    await env.sweeper().run_pass()
    assert calls["bridge"] == 1
    assert env.state_of(first) == env.state_of(second) == scheduled_quiet.OK

    slow = env.run()

    async def hang(*_a: Any) -> list[str] | None:
        await asyncio.sleep(30)
        return []

    env.open_prs = hang  # type: ignore[method-assign]
    monkeypatch.setattr(quiet_runs, "ROW_TIMEOUT_S", 0.05)
    counts = await env.sweeper().run_pass()
    assert counts["waiting"] >= 1 and env.state_of(slow) == scheduled_quiet.PENDING
    assert env.notes == []


async def test_the_row_checked_longest_ago_is_judged_first(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    older, newer = env.run(age=900), env.run(age=600)
    row = scheduled_quiet.get_run(env.world.tasks, older)
    scheduled_quiet.put_run(env.world.tasks, replace(row, checked_at=env.now - 10))
    order: list[str] = []
    sweeper = env.sweeper()
    real = sweeper._one

    async def spy(row: scheduled_quiet.RunRow) -> str:
        order.append(row.conv_id)
        return await real(row)

    monkeypatch.setattr(sweeper, "_one", spy)
    await sweeper.run_pass()
    assert order == [newer, older]


async def test_an_unreadable_store_still_posts_the_stale_heartbeat_note(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiet_runs.reset()
    posted: list[str] = []

    async def post_note(session_id: str, text: str) -> bool:
        posted.append(text)
        return True

    def broken(_chats: Any) -> Any:
        raise RuntimeError("no store")

    monkeypatch.setattr(quiet_runs.master_alerts, "post_note", post_note)
    monkeypatch.setattr(scheduled_quiet, "task_store", broken)
    start = time.time() + 40_000
    kw: dict[str, Any] = {"app": None, "identity": None, "chats": env.world.conversations}
    assert await quiet_runs.tick({"_single_user": "m"}, now=start, **kw) is None
    assert posted == []  # the sweep counts as started at the first tick
    assert await quiet_runs.tick({"_single_user": "m"}, now=start + 700, **kw) is None
    assert len(posted) == 1 and "has not run" in posted[0]


async def test_recovery_looks_only_at_runs_fired_since_the_last_clean_scan(env: Env) -> None:
    conv = env.conv(fired_ago=3 * 3600)
    setting = scheduled_quiet.get_task(env.world.tasks, env.task.id)
    scheduled_quiet.put_task(env.world.tasks, replace(setting, enabled_at=env.now - 86400))
    sweeper = env.sweeper()
    await sweeper.run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert scheduled_quiet.get_beat(env.world.tasks, scheduled_quiet.SCAN_KEY) == env.now
    scheduled_quiet.delete_run(env.world.tasks, conv)
    env.world.conversations.update_conversation(conv, archived=True)
    await sweeper.run_pass()  # fired before the stored scan time: not examined again
    assert scheduled_quiet.get_run(env.world.tasks, conv) is None


async def test_a_retried_note_carries_the_stored_reason(env: Env) -> None:
    conv = env.run(pending=1)
    env.post_ok = False
    sweeper = env.sweeper()
    await sweeper.run_pass()
    env.post_ok = True
    await sweeper.run_pass()
    assert "waiting on an approval" in env.notes[0]
    assert scheduled_quiet.get_run(env.world.tasks, conv).noted_at is not None


async def test_an_open_question_card_is_not_ok(env: Env) -> None:
    conv = env.run()
    env.cards = {conv}
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert "question waiting" in env.notes[0]


async def test_a_card_or_approval_on_a_helper_counts(env: Env) -> None:
    lead = env.run()
    store = env.world.conversations
    helper = store.create_conversation(parent_conversation_id=lead, title="helper").id
    store.set_pending_elicitation_count(helper, 1)
    await env.sweeper().run_pass()
    assert env.state_of(lead) == scheduled_quiet.SURFACED
    assert "approval" in env.notes[0]


async def test_a_run_with_no_usage_recorded_is_not_ok(env: Env) -> None:
    conv = env.run()
    env.world.conversations.set_session_usage(conv, {})
    sweeper = env.sweeper()
    assert (await sweeper.run_pass())["waiting"] == 1
    assert env.state_of(conv) == scheduled_quiet.PENDING


async def test_the_settle_clock_counts_from_the_runs_finish_time(env: Env) -> None:
    conv = env.run(finished_ago=10)
    assert (await env.sweeper().run_pass())["waiting"] == 1
    assert env.state_of(conv) == scheduled_quiet.PENDING


async def test_an_unrecorded_run_older_than_an_hour_is_found(env: Env) -> None:
    old = env.conv(fired_ago=3 * 3600)
    before = env.conv(fired_ago=3 * 86400)  # fired before quiet was turned on
    setting = scheduled_quiet.get_task(env.world.tasks, env.task.id)
    scheduled_quiet.put_task(env.world.tasks, replace(setting, enabled_at=env.now - 86400))
    await env.sweeper().run_pass()
    assert env.state_of(old) == scheduled_quiet.SURFACED
    assert scheduled_quiet.get_run(env.world.tasks, before) is None
    assert env.unarchived == [old]


async def test_an_owner_unarchive_writes_the_surfaced_label(env: Env) -> None:
    conv = env.run()
    env.world.conversations.update_conversation(conv, archived=False)
    await env.sweeper().run_pass()
    held = env.world.conversations.get_conversation(conv)
    assert held.labels[labels.QUIET_SURFACED] == "1" and env.notes == []


async def test_a_label_write_failure_keeps_the_row_in_its_retry_state(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    conv = env.run(status="failed")
    real = env.world.conversations.set_labels

    def broken(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("disk")

    monkeypatch.setattr(env.world.conversations, "set_labels", broken)
    sweeper = env.sweeper()
    await sweeper.run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACING and env.notes == []
    monkeypatch.setattr(env.world.conversations, "set_labels", real)
    await sweeper.run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED and len(env.notes) == 1


async def test_the_note_goes_to_the_rows_owner(env: Env) -> None:
    env.run(status="failed", user="alice")
    await env.sweeper().run_pass()
    assert env.note_users == ["alice"]


def test_a_note_never_falls_back_to_another_users_chat() -> None:
    assert quiet_runs._target({"bob": "m1"}, "alice") is None
    assert quiet_runs._target({"alice": "m2", "bob": "m1"}, "alice") == "m2"
    assert quiet_runs._target({"_single_user": "m3"}, "alice") == "m3"
    assert quiet_runs._target({"bob": "m1"}, None) == "m1"


async def test_the_tick_keeps_a_note_pending_when_the_owner_has_no_master_chat(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    quiet_runs.reset()
    conv = env.run(status="failed", user="alice")
    posted: list[str] = []

    async def post_note(session_id: str, text: str) -> bool:
        posted.append(session_id)
        return True

    async def unarchive(_app: Any, _identity: Any, sid: str) -> bool:
        env.world.conversations.update_conversation(sid, archived=False)
        return True

    monkeypatch.setattr(quiet_runs.master_alerts, "post_note", post_note)
    monkeypatch.setattr(quiet_runs, "unarchive_live", unarchive)
    counts = await quiet_runs.tick(
        {"bob": "m1"},
        app=None,  # type: ignore[arg-type]
        identity=None,  # type: ignore[arg-type]
        now=env.now,
        **env.stores(),
    )
    assert counts is not None and posted == []
    row = scheduled_quiet.get_run(env.world.tasks, conv)
    assert row.state == scheduled_quiet.SURFACED and row.noted_at is None


async def test_a_gone_session_keeps_its_row_until_the_note_posts(env: Env) -> None:
    conv = env.run()
    await env.world.conversations.delete_conversation(conv)
    env.post_ok = False
    sweeper = env.sweeper()
    await sweeper.run_pass()
    assert scheduled_quiet.get_run(env.world.tasks, conv) is not None
    env.post_ok = True
    await sweeper.run_pass()
    assert scheduled_quiet.get_run(env.world.tasks, conv) is None and len(env.notes) == 1


async def test_a_deleted_setting_puts_the_runs_mode_back_to_ask(env: Env) -> None:
    conv = env.run()
    scheduled_quiet.delete_task(env.world.tasks, env.task.id)
    await env.sweeper().run_pass()
    assert env.state_of(conv) == scheduled_quiet.SURFACED
    assert git_mode.resolve(conv, env.world.conversations).mode == "ask"


async def test_old_ok_rows_are_pruned(env: Env) -> None:
    conv = env.run(age=31 * 86400, fired_ago=31 * 86400)
    scheduled_quiet.put_run(
        env.world.tasks,
        scheduled_quiet.RunRow(conv, env.task.id, scheduled_quiet.OK, env.now - 31 * 86400),
    )
    fresh = env.run()
    scheduled_quiet.put_run(
        env.world.tasks,
        scheduled_quiet.RunRow(fresh, env.task.id, scheduled_quiet.OK, env.now - 86400),
    )
    await env.sweeper().run_pass()
    assert scheduled_quiet.get_run(env.world.tasks, conv) is None
    assert scheduled_quiet.get_run(env.world.tasks, fresh) is not None


async def test_the_unarchive_runs_in_the_rows_workspace(env: Env) -> None:
    with workspace_scope(7):
        other = Env(env.world)
        conv = other.run(status="failed")
    assert current_workspace_id() == 0
    await other.sweeper().run_pass()
    assert other.workspaces == [7] and other.unarchived == [conv]


async def test_unarchive_live_asks_for_the_owners_headers_in_the_current_workspace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    class Identity:
        async def headers(self, sid: str) -> dict[str, str]:
            seen["workspace"] = current_workspace_id()
            return {"authorization": "Bearer t"}

    async def call(app: Any, method: str, path: str, headers: Any, body: Any) -> Any:
        seen["call"] = (method, path, body)
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(quiet_runs.merge_watch, "_call", call)
    with workspace_scope(7):
        assert await quiet_runs.unarchive_live(None, Identity(), "conv_x") is True  # type: ignore[arg-type]
    assert seen["workspace"] == 7
    assert seen["call"] == ("PATCH", "/v1/sessions/conv_x", {"archived": False})


# ── the heartbeat ────────────────────────────────────────────────────────────


async def test_the_heartbeat_survives_a_restart(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    quiet_runs.reset()
    start = time.time() + 20_000
    kw: dict[str, Any] = {"app": None, "identity": None, **env.stores()}
    assert await quiet_runs.tick({"_single_user": "m"}, now=start, **kw) is not None
    quiet_runs.reset()  # a restart: memory gone, the table stays
    posted: list[str] = []

    async def post_note(session_id: str, text: str) -> bool:
        posted.append(text)
        return True

    monkeypatch.setattr(quiet_runs.master_alerts, "post_note", post_note)

    def broken(*_a: Any, **_k: Any) -> None:
        raise scheduled_quiet.StoreError("down")

    monkeypatch.setattr(scheduled_quiet, "list_runs", broken)
    await quiet_runs.tick({"_single_user": "m"}, now=start + 1200, **kw)
    assert quiet_runs._heartbeat == start
    assert len(posted) == 1 and "has not run for 20 minutes" in posted[0]


async def test_a_hung_pass_is_cut_off_and_the_stale_check_still_runs(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    quiet_runs.reset()
    start = time.time() + 30_000
    posted: list[str] = []

    async def post_note(session_id: str, text: str) -> bool:
        posted.append(text)
        return True

    async def hang(_self: Any) -> dict[str, int]:
        await asyncio.sleep(60)
        return {}

    monkeypatch.setattr(quiet_runs.master_alerts, "post_note", post_note)
    monkeypatch.setattr(quiet_runs.Sweeper, "run_pass", hang)
    monkeypatch.setattr(quiet_runs, "PASS_TIMEOUT_S", 0.05)
    quiet_runs._heartbeat = start - 1200
    got = await quiet_runs.tick(
        {"_single_user": "m"}, app=None, identity=None, now=start, **env.stores()
    )
    assert got is None and quiet_runs._heartbeat == start - 1200
    assert len(posted) == 1 and "has not run" in posted[0]
