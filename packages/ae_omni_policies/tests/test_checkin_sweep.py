"""The check-in sweep (2026-12-09): which "AE orchestrator check-in" rows it deletes."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ae_omni_policies import auto_archive, checkin_sweep, schedules
from ae_omni_policies.checkin_sweep import Sweeper

NOW = 2_000_000_000.0
HOUR = 3600
DAY = 24 * HOUR


@dataclass(frozen=True)
class Row:
    id: str
    prompt: str
    name: str = schedules.CHECKIN_NAME
    state: str = "active"
    rrule: str = "FREQ=HOURLY;INTERVAL=1"
    user_id: str | None = "owner@example.com"
    timezone: str = "America/Los_Angeles"
    updated_at: int | None = int(NOW - 2 * DAY)
    last_run_at: int | None = None
    created_at: int = int(NOW - 30 * DAY)


@dataclass
class Conv:
    id: str
    archived: bool = False
    labels: dict[str, str] = field(default_factory=dict)
    updated_at: int = int(NOW - 2 * DAY)


def prompt(session_id: str, note: str | None = None) -> str:
    return schedules.checkin_prompt(session_id, note)


class Rig:
    def __init__(self) -> None:
        self.rows: dict[str, Row] = {}
        self.convs: dict[str, Conv] = {}
        self.deleted: list[str] = []
        self.status: int | None = 200
        self.reads = 0
        self.workspace = 0
        self.before_delete: Any = None
        self.sweeper = Sweeper(
            tasks=self,
            chats=self,
            delete=self._delete,
            clock=lambda: NOW,
            workspace=lambda: self.workspace,
        )

    def add(self, row: Row) -> Row:
        self.rows[row.id] = row
        return row

    def chat(self, conv: Conv) -> Conv:
        self.convs[conv.id] = conv
        return conv

    # tasks store
    def list(self) -> list[Row]:
        return list(self.rows.values())

    def get(self, row_id: str) -> Row | None:
        return self.rows.get(row_id)

    # conversation store
    def get_conversation(self, session_id: str) -> Conv | None:
        self.reads += 1
        return self.convs.get(session_id)

    async def _delete(self, row: Row) -> int | None:
        if self.before_delete is not None:
            self.before_delete()
        if self.status == 200:
            self.rows.pop(row.id, None)
            self.deleted.append(row.id)
        return self.status

    async def sweep(self) -> list[str]:
        return await self.sweeper.sweep()


# ---------- wiring ----------


def test_enabled_parse() -> None:
    assert checkin_sweep.enabled({})
    for off in ("0", "false", "OFF", " no "):
        assert not checkin_sweep.enabled({"AE_CHECKIN_SWEEP": off})
    assert checkin_sweep.enabled({"AE_CHECKIN_SWEEP": "1"})


async def test_off_switch_starts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import FastAPI

    monkeypatch.setenv("AE_CHECKIN_SWEEP", "0")
    assert checkin_sweep.start(FastAPI()) is None


async def test_mounted_in_debug_routers_and_lifespan_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from fastapi import FastAPI

    from ae_omni_policies.router import DEBUG_ROUTERS

    assert any(entry[0] is checkin_sweep.lifespan_router for entry in DEBUG_ROUTERS)
    events: list[str] = []

    async def run(self: Sweeper) -> None:
        events.append("started")
        try:
            await asyncio.Event().wait()
        finally:
            events.append("stopped")

    class Store:
        storage_location = f"sqlite:///{tmp_path / 'chat.db'}"

    monkeypatch.setattr(Sweeper, "run", run)
    monkeypatch.setenv("AE_CHECKIN_SWEEP", "1")
    monkeypatch.setattr("omnigent.runtime.get_conversation_store", lambda: Store())
    app = FastAPI()
    app.include_router(checkin_sweep.lifespan_router)
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0)
        assert events == ["started"]
    assert events == ["started", "stopped"]


async def test_start_never_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import FastAPI

    def broken() -> Any:
        raise RuntimeError("no store")

    monkeypatch.setenv("AE_CHECKIN_SWEEP", "1")
    monkeypatch.setattr("omnigent.runtime.get_conversation_store", broken)
    assert checkin_sweep.start(FastAPI()) is None


async def test_the_lock_gates_the_sweep(tmp_path: Path) -> None:
    rig = Rig()
    rig.add(Row("r", prompt("gone")))
    held = auto_archive.SweepLock(tmp_path / "l.lock")
    assert held.acquire()
    rig.sweeper._lock = auto_archive.SweepLock(tmp_path / "l.lock")
    assert await rig.sweep() == []
    held.release()
    assert await rig.sweep() == ["r"]
    rig.sweeper._lock.release()


# ---------- the pass ----------


async def test_one_bad_row_does_not_stop_the_pass() -> None:
    rig = Rig()
    rig.add(Row("bad", prompt("boom")))
    rig.add(Row("good", prompt("gone")))
    real = rig.get_conversation

    def get_conversation(session_id: str) -> Conv | None:
        if session_id == "boom":
            raise RuntimeError("store down")
        return real(session_id)

    rig.get_conversation = get_conversation  # type: ignore[method-assign]
    assert await rig.sweep() == ["good"]
    assert "bad" in rig.rows


async def test_labelled_rows_are_swept_and_lookalike_names_are_not() -> None:
    rig = Rig()
    labelled = f"{schedules.CHECKIN_NAME}: Fix the build"
    rig.add(Row("old", prompt("gone-1")))
    rig.add(Row("new", prompt("gone-2"), name=labelled))
    rig.add(Row("lookalike", prompt("gone-3"), name=f"{schedules.CHECKIN_NAME}X"))
    rig.add(Row("numbered", prompt("gone-4"), name=f"{schedules.CHECKIN_NAME}2"))
    assert sorted(await rig.sweep()) == ["new", "old"]
    assert set(rig.rows) == {"lookalike", "numbered"}


@pytest.mark.parametrize("status", [404, 403])
async def test_a_refused_delete_stops_after_three_tries(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    rig = Rig()
    rig.add(Row("r", prompt("gone")))
    rig.status = status
    attempts = 0
    real = rig._delete

    async def counting(row: Row) -> int | None:
        nonlocal attempts
        attempts += 1
        return await real(row)

    rig.sweeper._delete = counting
    with caplog.at_level(logging.WARNING):
        for _ in range(6):
            assert await rig.sweep() == []
    assert attempts == 3
    assert sum("giving up" in r.message for r in caplog.records) == 1


async def test_at_most_twenty_deletes_per_pass() -> None:
    rig = Rig()
    for i in range(25):
        rig.add(Row(f"r{i:02d}", prompt(f"gone{i}")))
    assert len(await rig.sweep()) == 20
    assert len(await rig.sweep()) == 5


async def test_the_cap_counts_delete_calls_not_successes() -> None:
    rig = Rig()
    for i in range(25):
        rig.add(Row(f"r{i:02d}", prompt(f"gone{i}")))
    rig.status = 403
    calls = 0
    real = rig._delete

    async def counting(row: Row) -> int | None:
        nonlocal calls
        calls += 1
        return await real(row)

    rig.sweeper._delete = counting
    await rig.sweep()
    assert calls == 20


async def test_a_404_for_a_row_already_gone_is_not_a_failure() -> None:
    rig = Rig()
    rig.add(Row("r", prompt("gone")))
    rig.status = 404
    rig.before_delete = lambda: rig.rows.pop("r")  # a stop deleted it first
    assert await rig.sweep() == []
    assert rig.sweeper._failures == {}


async def test_a_row_that_changed_before_the_delete_is_kept() -> None:
    rig = Rig()
    rig.add(Row("r", prompt("gone")))
    original = rig.sweeper._fresh

    async def edit_then_check(row: Row, rule: str, target: str) -> bool:
        rig.rows["r"] = replace(row, updated_at=int(NOW))  # someone just wrote it
        return await original(row, rule, target)

    rig.sweeper._fresh = edit_then_check
    assert await rig.sweep() == []
    assert "r" in rig.rows


async def test_a_row_that_just_ran_before_the_delete_is_kept() -> None:
    rig = Rig()
    rig.add(Row("r", prompt("gone")))
    original = rig.sweeper._fresh

    async def run_then_check(row: Row, rule: str, target: str) -> bool:
        rig.rows["r"] = replace(row, last_run_at=int(NOW))  # a fire just recorded a run
        return await original(row, rule, target)

    rig.sweeper._fresh = run_then_check
    assert await rig.sweep() == []
    assert "r" in rig.rows


async def test_a_failed_re_read_after_a_404_does_not_stop_the_pass() -> None:
    rig = Rig()
    rig.add(Row("a", prompt("gone1")))
    rig.add(Row("b", prompt("gone2")))
    real_get = rig.get
    statuses = {"a": 404, "b": 200}

    async def delete(row: Row) -> int | None:
        rig.status = statuses[row.id]
        return await Rig._delete(rig, row)

    def get(row_id: str) -> Row | None:
        if row_id == "a" and rig.status == 404:
            raise RuntimeError("store down")
        return real_get(row_id)

    rig.sweeper._delete = delete
    rig.get = get  # type: ignore[method-assign]
    assert await rig.sweep() == ["b"]
    assert rig.sweeper._failures == {"a": 1}


async def test_a_chat_that_came_back_before_the_delete_is_kept() -> None:
    rig = Rig()
    rig.add(Row("r", prompt("old")))
    rig.chat(Conv("old", archived=True))
    rig.add(Row("p", prompt("old"), state="paused"))
    original = rig.sweeper._fresh

    async def unarchive_then_check(row: Row, rule: str, target: str) -> bool:
        rig.convs["old"].archived = False  # the owner unarchived the chat meanwhile
        return await original(row, rule, target)

    rig.sweeper._fresh = unarchive_then_check
    assert await rig.sweep() == []


async def test_workspace_not_zero_skips_the_pass(caplog: pytest.LogCaptureFixture) -> None:
    rig = Rig()
    rig.add(Row("r", prompt("gone")))
    rig.workspace = 3
    with caplog.at_level(logging.INFO):
        assert await rig.sweep() == []
    assert any("workspace is not 0" in r.message for r in caplog.records)
    assert rig.reads == 0


async def test_one_info_line_per_delete(caplog: pytest.LogCaptureFixture) -> None:
    rig = Rig()
    rig.add(Row("r", prompt("gone")))
    with caplog.at_level(logging.INFO):
        await rig.sweep()
    assert "checkin-sweep: deleted r (R2) owner=owner@example.com target=gone" in [
        r.message for r in caplog.records
    ]


async def test_the_hop_limit_skips_the_row() -> None:
    rig = Rig()
    for i in range(7):
        rig.chat(Conv(f"c{i}", archived=True, labels={"ae.handoff_to": f"c{i + 1}"}))
    rig.add(Row("r", prompt("c0"), state="paused", updated_at=int(NOW - 9 * DAY)))
    assert await rig.sweep() == []
    assert checkin_sweep.walk(rig, "c0")[0] == "hops"


# ---------- rules ----------

UNTIL_PAST = "FREQ=HOURLY;INTERVAL=1;UNTIL=20330517T000000Z"  # NOW is 2033-05-18T03:33Z


async def test_r1_expired_active_row_is_deleted_and_the_rest_stay() -> None:
    rig = Rig()
    rig.chat(Conv("live"))
    rig.add(Row("exp", prompt("live"), rrule=UNTIL_PAST))
    rig.add(Row("paused", prompt("live"), rrule=UNTIL_PAST, state="paused"))
    rig.add(Row("recent", prompt("live"), rrule="FREQ=HOURLY;UNTIL=20330518T033000Z"))
    rig.add(Row("future", prompt("live"), rrule="FREQ=HOURLY;UNTIL=20330601T000000Z"))
    assert await rig.sweep() == ["exp"]


async def test_r2_deleted_chat() -> None:
    rig = Rig()
    rig.add(Row("fresh", prompt("gone1"), updated_at=int(NOW - 5 * 60)))
    rig.add(Row("old", prompt("gone2"), state="paused"))
    rig.add(Row("ran", prompt("gone3"), last_run_at=int(NOW - 60)))
    assert await rig.sweep() == ["old"]


async def test_r3_archived_without_a_live_hand_off() -> None:
    rig = Rig()
    rig.chat(Conv("arch", archived=True))
    rig.chat(Conv("recent", archived=True, updated_at=int(NOW - HOUR)))
    rig.add(Row("keep_active", prompt("arch")))
    rig.add(Row("keep_row_recent", prompt("arch"), state="paused", updated_at=int(NOW - HOUR)))
    rig.add(Row("keep_chat_recent", prompt("recent"), state="paused"))
    rig.add(Row("gone", prompt("arch"), state="paused", updated_at=int(NOW - 2 * DAY)))
    assert await rig.sweep() == ["gone"]


async def test_r3_keeps_a_live_chat_with_a_stale_hand_off() -> None:
    rig = Rig()
    rig.chat(Conv("live", labels={"ae.handoff_to": "old_lead"}))
    rig.chat(Conv("old_lead", archived=True))
    rig.add(Row("hand_paused", prompt("live"), state="paused"))
    assert await rig.sweep() == []


async def test_r1_reads_until_after_an_rrule_prefix() -> None:
    rig = Rig()
    rig.chat(Conv("live"))
    rig.add(
        Row("exp", prompt("live"), rrule="RRULE:UNTIL=20330517T000000Z;FREQ=HOURLY;INTERVAL=1")
    )
    assert await rig.sweep() == ["exp"]


async def test_r4_duplicate_after_hand_off() -> None:
    rig = Rig()
    rig.chat(Conv("old", archived=True, labels={"ae.handoff_to": "new"}))
    rig.chat(Conv("new"))
    rig.add(Row("fwd", prompt("old")))
    assert await rig.sweep() == []  # no row of its own for the new lead: the relay forwards
    rig.add(Row("other_user", prompt("new"), user_id="someone@else"))
    assert await rig.sweep() == []
    rig.add(Row("paused_dup", prompt("new"), state="paused"))
    assert await rig.sweep() == []
    rig.add(Row("dup", prompt("new")))
    assert await rig.sweep() == ["fwd"]


async def test_r4_keeps_the_forward_when_the_replacement_just_ran_out() -> None:
    rig = Rig()
    rig.chat(Conv("old", archived=True, labels={"ae.handoff_to": "new"}))
    rig.chat(Conv("new"))
    rig.add(Row("fwd", prompt("old")))
    # UNTIL five minutes ago: inside R1's grace, but the row can never fire again.
    rig.add(Row("spent", prompt("new"), rrule="FREQ=HOURLY;UNTIL=20330518T032800Z"))
    assert await rig.sweep() == []
    assert "fwd" in rig.rows


async def test_r5_malformed_check_in() -> None:
    rig = Rig()
    two = prompt("a").replace(" Then stop.", f" {schedules.handoff_clause('b')} Then stop.")
    nosession = "Scheduled orchestrator check-in. Run the check-in your instructions describe."
    rig.add(Row("two_active", two))
    rig.add(Row("two_recent", two, state="paused", updated_at=int(NOW - HOUR)))
    rig.add(Row("none", nosession, state="paused"))
    assert await rig.sweep() == ["none"]


async def test_r6_other_prompts_and_names_are_left() -> None:
    rig = Rig()
    rig.add(Row("notshaped", "Run the weekly report.", state="paused", rrule=UNTIL_PAST))
    rig.add(Row("othername", prompt("gone"), name="AE steward"))
    assert await rig.sweep() == []


async def test_r7_a_live_chat_keeps_its_row_in_any_state() -> None:
    rig = Rig()
    rig.chat(Conv("live"))
    rig.add(Row("a", prompt("live")))
    rig.add(Row("p", prompt("live"), state="paused", updated_at=int(NOW - 9 * DAY)))
    assert await rig.sweep() == []


# ---------- parity with the relay ----------


def test_parse_parity_with_checkin_prompt() -> None:
    from omnigent.server.scheduled.checkin_relay import parse_checkin

    for note in (None, "watch the PR"):
        parsed = parse_checkin(prompt("conv_x", note))
        assert parsed is not None and parsed[0] == "conv_x"


async def test_walk_matches_the_relays_live_target() -> None:
    from omnigent.server.scheduled.checkin_relay import _live_target

    convs = {
        "live": Conv("live"),
        "arch": Conv("arch", archived=True),
        "hand": Conv("hand", archived=True, labels={"ae.handoff_to": "live"}),
        "dead_end": Conv("dead_end", labels={"ae.handoff_to": "nowhere"}),
        "loop_a": Conv("loop_a", labels={"ae.handoff_to": "loop_b"}),
        "loop_b": Conv("loop_b", labels={"ae.handoff_to": "loop_a"}),
    }
    for i in range(7):
        convs[f"h{i}"] = Conv(f"h{i}", labels={"ae.handoff_to": f"h{i + 1}"})
    store = SimpleNamespace(get_conversation=convs.get)
    deps = SimpleNamespace(conversation_store=store)
    for start in [*convs, "missing"]:
        target, conv = await _live_target(deps, start)
        kind, last, _visited = checkin_sweep.walk(store, start)
        # Past the hop limit the relay names no target: the end was never read.
        assert target == (None if kind == "hops" else last), start
        assert (kind == "live") == (conv is not None), start
        if conv is not None:
            assert conv is convs[last]
