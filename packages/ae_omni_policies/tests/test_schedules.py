"""The two scheduled tasks: seeded by name, listed by the API, fired by hand.

The app here carries a scheduled-task store and enters its lifespan (the
scheduler and the run-now trigger live on ``app.state``), with the two agents
registered through ``OMNIGENT_BUILTIN_AGENT_DIRS`` exactly as the deployment
registers them. No host is connected, so a manual run records the failed run
upstream promises for that case; a real fire needs the box host.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from omnigent.server import app as server_app
from omnigent.server.scheduled import fire

from ae_omni_policies import schedules
from ae_omni_policies.omni import Settings, http_client

AGENTS = Path(__file__).resolve().parents[3] / "agents"
BOX_TZ = "America/Los_Angeles"


@pytest.fixture(autouse=True)
def _server_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    """The box's zone on the in-process server; seed and the check-in read it from
    ``GET /v1/ae/capacity`` (2026-10-22), so every row below lands in it."""
    monkeypatch.setenv("AE_TASK_STORE_TZ", BOX_TZ)


@pytest.fixture()
def sched_app(ae_stores: dict[str, Any], db_uri: str) -> FastAPI:
    """The AE app plus a scheduled-task store; agents seed at lifespan from the env."""
    from omnigent.server.app import create_app
    from omnigent.stores.scheduled_task_store.sqlalchemy_store import (
        SqlAlchemyScheduledTaskStore,
    )

    return create_app(**ae_stores, scheduled_task_store=SqlAlchemyScheduledTaskStore(db_uri))


@asynccontextmanager
async def _lifespan_client(app: FastAPI, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Upstream's ``auth_client`` pattern: lifespan entered so the scheduler exists."""
    from omnigent.runtime import set_harness_process_manager
    from omnigent.runtime.harnesses.process_manager import HarnessProcessManager

    pm = HarnessProcessManager(tmp_parent=tmp_path / "harness_pm")
    await pm.start()
    set_harness_process_manager(pm)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                yield c
    finally:
        set_harness_process_manager(None)
        await pm.shutdown()


@pytest_asyncio.fixture()
async def sched_client(
    sched_app: FastAPI, mock_llm: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    """The lifespan client with steward and shutdown registered the deployment's way."""
    monkeypatch.setenv(
        server_app._EXTRA_BUILTIN_AGENTS_ENV,
        os.pathsep.join(str(AGENTS / name) for name in ("steward", "shutdown")),
    )
    async with _lifespan_client(sched_app, tmp_path) as c:
        yield c
    mock_llm.release_all()


@pytest_asyncio.fixture()
async def bare_sched_client(
    sched_app: FastAPI, mock_llm: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    """The same app with no extra agents registered."""
    monkeypatch.delenv(server_app._EXTRA_BUILTIN_AGENTS_ENV, raising=False)
    async with _lifespan_client(sched_app, tmp_path) as c:
        yield c
    mock_llm.release_all()


async def _listed(client: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
    response = await client.get("/v1/scheduled-tasks")
    assert response.status_code == 200, response.text
    return {row["name"]: row for row in response.json()["scheduled_tasks"]}


def test_the_decided_times() -> None:
    assert schedules.SHUTDOWN.rrule == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=17;BYMINUTE=30"
    # The shipped rows carry the fallback; seed() puts the server's zone on them.
    assert {s.timezone for s in schedules.SCHEDULES} == {"UTC"} == {schedules.TIMEZONE}
    assert [s.agent for s in schedules.SCHEDULES] == ["shutdown"]
    assert schedules.RETIRED == ("AE steward",)
    assert all(s.max_cost_usd > 0 for s in schedules.SCHEDULES)


async def test_seed_creates_the_note_then_changes_nothing(
    sched_client: httpx.AsyncClient,
) -> None:
    first = await schedules.seed(sched_client)
    assert [(row["name"], row["action"]) for row in first] == [("AE shutdown note", "created")]
    listed = await _listed(sched_client)
    assert set(listed) == {"AE shutdown note"}
    agents = await schedules.agents_by_name(sched_client)
    for schedule in schedules.SCHEDULES:
        row = listed[schedule.name]
        assert row["agent_id"] == agents[schedule.agent]
        assert row["rrule"] == schedule.rrule
        assert row["timezone"] == BOX_TZ
        assert row["prompt"] == schedule.prompt
        assert row["max_cost_usd"] == schedule.max_cost_usd
        assert row["state"] == "active"
        assert row["host_id"] is None and row["workspace"] is None
        assert row["next_run_at"], "the live scheduler armed it"

    second = await schedules.seed(sched_client)
    assert [row["action"] for row in second] == ["unchanged"]
    assert [row["id"] for row in second] == [row["id"] for row in first]
    assert await _listed(sched_client) == listed


async def test_seed_finds_a_row_the_server_would_call_a_duplicate(
    sched_client: httpx.AsyncClient,
) -> None:
    agent_id = (await schedules.agents_by_name(sched_client))["shutdown"]
    body = schedules.SHUTDOWN.body(agent_id) | {"name": "ae shutdown note "}
    made = await sched_client.post("/v1/scheduled-tasks", json=body)
    assert made.status_code == 200, made.text
    # The server would answer 409 to a create of "AE shutdown note"; the seeder must not try.
    (row,) = await schedules.seed(sched_client)
    assert row["action"] in ("unchanged", "updated") and row["id"] == made.json()["id"]
    listed = (await sched_client.get("/v1/scheduled-tasks")).json()["scheduled_tasks"]
    assert len(listed) == 1


async def test_seed_patches_drift_and_leaves_a_pause_alone(
    sched_client: httpx.AsyncClient,
) -> None:
    (note,) = await schedules.seed(sched_client)
    paused = await sched_client.patch(
        f"/v1/scheduled-tasks/{note['id']}",
        json={"state": "paused", "prompt": "an old prompt", "max_cost_usd": 9.5},
    )
    assert paused.status_code == 200, paused.text
    result = await schedules.seed(sched_client)
    assert result[0]["action"] == "updated"
    assert result[0]["changed"] == ["max_cost_usd", "prompt"]
    row = (await _listed(sched_client))["AE shutdown note"]
    assert row["prompt"] == schedules.SHUTDOWN_PROMPT
    assert row["max_cost_usd"] == schedules.MAX_COST_USD
    assert row["state"] == "paused", "a pause is the person's; the seed never sends state"


async def test_seed_names_a_missing_agent(bare_sched_client: httpx.AsyncClient) -> None:
    """With the agents not registered the error says what to set."""
    with pytest.raises(schedules.SeedError, match="OMNIGENT_BUILTIN_AGENT_DIRS"):
        await schedules.seed(bare_sched_client)
    assert await _listed(bare_sched_client) == {}


async def test_manual_run_records_a_failed_run_without_a_host(
    sched_client: httpx.AsyncClient,
) -> None:
    (note,) = await schedules.seed(sched_client)
    response = await sched_client.post(f"/v1/scheduled-tasks/{note['id']}/run")
    assert response.status_code == 202, response.text
    assert response.json() == {"triggered": True, "id": note["id"]}
    # The fire is fire-and-forget; wait for it before reading the run rows.
    pending = list(fire._PENDING_FIRES)
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    runs = await sched_client.get(f"/v1/scheduled-tasks/{note['id']}/runs")
    assert runs.status_code == 200, runs.text
    (run,) = runs.json()["runs"]
    assert run["scheduled_task_id"] == note["id"]
    assert run["status"] == "failed"
    assert run["error_code"] in {"host_registry_unavailable", "no_online_host"}
    assert run["conversation_id"] is None
    assert set(run) >= {"id", "status", "scheduled_at", "fired_at", "finished_at", "error_code"}
    listed = (await _listed(sched_client))["AE shutdown note"]
    assert listed["last_run_status"] == "failed"


async def test_main_prints_one_line_per_schedule(
    sched_client: httpx.AsyncClient,
    sched_app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The script's path: URL from the command line, the client from ``omni.http_client``."""

    def _asgi(settings: Settings) -> httpx.AsyncClient:
        assert settings.server_url == "http://test"
        assert settings.token == "tok-1"
        return http_client(settings, transport=httpx.ASGITransport(app=sched_app))

    monkeypatch.setattr(schedules, "http_client", _asgi)
    monkeypatch.setenv("OMNIGENT_TOKEN", "tok-1")
    assert await schedules.amain(["http://test/"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("created   AE shutdown note  id=")
    assert await schedules.amain(["http://test", "--json"]) == 0
    assert '"action": "unchanged"' in capsys.readouterr().out


def test_main_needs_a_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OMNIGENT_SERVER_URL", raising=False)
    assert schedules.main([]) == 2
    assert "OMNIGENT_SERVER_URL" in capsys.readouterr().err


# ── 2026-09-25: the orchestrator's check-in row ──


def test_checkin_rule_is_hourly_or_slower_and_passes_upstreams_validator() -> None:
    from datetime import date
    from zoneinfo import ZoneInfo

    from omnigent.server.scheduled.rrule import validate_rrule

    assert schedules.checkin_rrule(1) == "FREQ=HOURLY;INTERVAL=1"
    until = schedules.checkin_rrule(2, date(2026, 10, 16), tz=BOX_TZ)
    # 23:59:59 on 2026-10-16 in Los Angeles (PDT, UTC-7) is 06:59:59Z the next day.
    assert until == "FREQ=HOURLY;INTERVAL=2;UNTIL=20261017T065959Z"
    assert schedules.checkin_rrule(2, date(2026, 10, 16)).endswith("UNTIL=20261016T235959Z")
    for rule in (schedules.checkin_rrule(1), schedules.checkin_rrule(24), until):
        validate_rrule(rule, ZoneInfo(BOX_TZ))
    for bad in (0, 25):
        with pytest.raises(ValueError, match="every_hours"):
            schedules.checkin_rrule(bad)


def test_is_checkin_name_takes_the_bare_and_labelled_forms_only() -> None:
    assert schedules.is_checkin_name("AE orchestrator check-in")
    assert schedules.is_checkin_name("AE orchestrator check-in: Fix the build")
    for other in ("AE orchestrator check-inX", "AE orchestrator check-in2", "Other", "", None):
        assert not schedules.is_checkin_name(other)


def test_checkin_name_strips_glyphs_and_cuts_at_a_word() -> None:
    assert schedules.checkin_name("\U0001f7e1 Fix   the build") == (
        "AE orchestrator check-in: Fix the build"
    )
    assert schedules.checkin_name("\u2705\ufe0f Done") == "AE orchestrator check-in: Done"
    assert schedules.checkin_name("") == schedules.CHECKIN_NAME
    assert schedules.checkin_name(None) == schedules.CHECKIN_NAME
    assert schedules.checkin_name("\U0001f7e1 ") == schedules.CHECKIN_NAME
    long = "alpha beta gamma delta epsilon zeta eta theta iota kappa"
    label = schedules.checkin_label(long)
    assert label == "alpha beta gamma delta epsilon zeta eta"
    assert len(label) <= 40
    assert schedules.checkin_label("x" * 60) == "x" * 40
    assert schedules.checkin_label("a" * 39 + " bcd") == "a" * 39


def test_unique_checkin_name_numbers_a_taken_name() -> None:
    base = schedules.checkin_name("Same")
    assert schedules.unique_checkin_name(base, []) == base
    assert schedules.unique_checkin_name(base, [base]) == f"{base} (2)"
    bare = schedules.CHECKIN_NAME
    assert schedules.unique_checkin_name(bare, [bare]) == f"{bare}: (2)"
    assert schedules.is_checkin_name(f"{bare}: (2)")
    assert schedules.unique_checkin_name(base, [base.upper(), f"{base} (2)", None]) == (
        f"{base} (3)"
    )


def test_checkin_prompt_hands_off_to_the_named_session() -> None:
    row = schedules.checkin_schedule(1, session_id="conv_orch", note="  omnigent-ae PR 42  ")
    assert row.name == schedules.CHECKIN_NAME == "AE orchestrator check-in"
    assert row.agent == "orchestrator"
    assert row.prompt.startswith("Scheduled orchestrator check-in. Focus: omnigent-ae PR 42 ")
    assert "post_message once with session_id conv_orch" in row.prompt
    assert "Check-in: run your check-in now." in row.prompt
    with pytest.raises(ValueError, match="session id"):
        schedules.checkin_prompt("", None)
    assert schedules.checkin_owner({"prompt": row.prompt}) == "conv_orch"
    assert (
        schedules.checkin_owner({"prompt": "Run the check-in your instructions describe."}) is None
    )
    old = (
        "Scheduled orchestrator check-in. Run the check-in your instructions describe, then stop."
    )
    assert schedules.checkin_owner({"prompt": old}) is None
    assert row.body("ag_1")["max_cost_usd"] == schedules.MAX_COST_USD


@pytest_asyncio.fixture()
async def orch_sched_client(
    sched_app: FastAPI, mock_llm: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    """The lifespan client with the orchestrator registered."""
    monkeypatch.setenv(server_app._EXTRA_BUILTIN_AGENTS_ENV, str(AGENTS / "orchestrator"))
    async with _lifespan_client(sched_app, tmp_path) as c:
        yield c
    mock_llm.release_all()


async def test_schedule_checkin_creates_updates_pauses_and_resumes(
    orch_sched_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies.mcp import OmniClient, schedule_checkin

    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_orch")
    omni = OmniClient(Settings(server_url="http://test"), http=orch_sched_client)
    args = {"note": "omnigent-ae orchestrator PR"}
    created = await schedule_checkin(omni, args)
    assert created["action"] == "created", created
    assert created["rrule"] == "FREQ=HOURLY;INTERVAL=1"
    assert created["state"] == "active"
    assert created["next_run_at"], "the live scheduler armed it"
    (row,) = await schedules.list_checkins(orch_sched_client)
    agents = await schedules.agents_by_name(orch_sched_client)
    assert row["agent_id"] == agents["orchestrator"]
    assert "session_id conv_orch" in row["prompt"]
    assert schedules.checkin_owner(row) == "conv_orch"

    assert (await schedule_checkin(omni, args))["action"] == "unchanged"
    slower = await schedule_checkin(omni, args | {"every_hours": 3, "until": "2026-10-16"})
    assert slower["action"] == "updated"
    assert slower["rrule"] == "FREQ=HOURLY;INTERVAL=3;UNTIL=20261017T065959Z"
    assert slower["id"] == created["id"]

    stopped = await schedule_checkin(omni, {"stop": True})
    assert stopped == {
        "name": "AE orchestrator check-in: omnigent-ae orchestrator PR",
        "id": created["id"],
        "action": "deleted",
    }
    assert created["name"] == stopped["name"]
    assert await schedules.list_checkins(orch_sched_client) == []
    again = await schedule_checkin(omni, args | {"every_hours": 3, "until": "2026-10-16"})
    assert (again["action"], again["state"]) == ("created", "active")

    bad = await schedule_checkin(omni, {"every_hours": 30})
    assert bad["error"].startswith("Nothing was scheduled: every_hours must be 1 to 24")
    bad_date = await schedule_checkin(omni, {"until": "next friday"})
    assert bad_date["error"].startswith("Nothing was scheduled:")


async def test_each_chat_owns_its_own_checkin_row(
    orch_sched_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies.mcp import OmniClient, schedule_checkin

    omni = OmniClient(Settings(server_url="http://test"), http=orch_sched_client)
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    a = await schedule_checkin(omni, {"every_hours": 2})
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_b")
    b = await schedule_checkin(omni, {"every_hours": 3})
    assert a["id"] != b["id"] and a["action"] == b["action"] == "created"
    # b changes and deletes only its own row.
    stopped_b = await schedule_checkin(omni, {"stop": True})
    assert stopped_b.get("id") == b["id"], (stopped_b, a, b)
    rows = {
        schedules.checkin_owner(r): r for r in await schedules.list_checkins(orch_sched_client)
    }
    assert set(rows) == {"conv_a"} and rows["conv_a"]["state"] == "active"
    assert rows["conv_a"]["rrule"] == "FREQ=HOURLY;INTERVAL=2"
    # b may not name chat a, and a chat with no id of its own cannot own one.
    refused = await schedule_checkin(omni, {"session_id": "conv_a"})
    assert "is not this chat" in refused["error"]
    monkeypatch.delenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID")
    monkeypatch.delenv("OMNIGENT_TERMINAL_LAUNCH_SESSION_ID", raising=False)
    nobody = await schedule_checkin(omni, {})
    assert "cannot own a check-in" in nobody["error"]
    assert len(await schedules.list_checkins(orch_sched_client)) == 1


async def test_checkin_names_follow_the_chat_title_and_stay_distinct(
    orch_sched_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import mcp as mcp_module
    from ae_omni_policies.mcp import OmniClient, schedule_checkin

    omni = OmniClient(Settings(server_url="http://test"), http=orch_sched_client)

    async def title(_client: Any, _sid: str) -> dict[str, Any]:
        return {"title": "\U0001f7e1 Same title"}

    monkeypatch.setattr(mcp_module, "_read_session", title)
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    a = await schedule_checkin(omni, {})
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_b")
    b = await schedule_checkin(omni, {})
    assert a["name"] == "AE orchestrator check-in: Same title"
    assert b["name"] == "AE orchestrator check-in: Same title (2)"

    # Retitling chat b renames its own row on the next call.
    async def retitled(_client: Any, _sid: str) -> dict[str, Any]:
        return {"title": "Other work"}

    monkeypatch.setattr(mcp_module, "_read_session", retitled)
    again = await schedule_checkin(omni, {})
    assert (again["action"], again["name"]) == ("updated", "AE orchestrator check-in: Other work")


async def test_checkin_numbering_skips_a_case_variant_and_any_task_name(
    orch_sched_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import mcp as mcp_module
    from ae_omni_policies.mcp import OmniClient, schedule_checkin

    omni = OmniClient(Settings(server_url="http://test"), http=orch_sched_client)
    agent_id = (await schedules.agents_by_name(orch_sched_client))["orchestrator"]
    other = schedules.checkin_schedule(1, session_id="conv_other")
    body = other.body(agent_id) | {"name": "ae orchestrator check-in: same title "}
    assert (await orch_sched_client.post("/v1/scheduled-tasks", json=body)).status_code == 200

    async def title(_client: Any, _sid: str) -> dict[str, Any]:
        return {"title": "Same title"}

    monkeypatch.setattr(mcp_module, "_read_session", title)
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    answer = await schedule_checkin(omni, {})
    assert answer["action"] == "created", answer
    assert answer["name"] == "AE orchestrator check-in: Same title (2)"


async def test_checkin_keeps_a_labelled_name_when_the_title_is_unreadable_or_empty(
    orch_sched_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import mcp as mcp_module
    from ae_omni_policies.mcp import OmniClient, schedule_checkin

    omni = OmniClient(Settings(server_url="http://test"), http=orch_sched_client)
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")

    async def title(_client: Any, _sid: str) -> dict[str, Any]:
        return {"title": "Real title"}

    monkeypatch.setattr(mcp_module, "_read_session", title)
    first = await schedule_checkin(omni, {})
    assert first["name"] == "AE orchestrator check-in: Real title"

    reads: list[int] = []

    async def unreadable(_client: Any, _sid: str) -> dict[str, Any] | None:
        # The ownership check reads the chat first; the title read after it fails.
        reads.append(1)
        return {} if len(reads) % 2 else None

    async def glyph_only(_client: Any, _sid: str) -> dict[str, Any]:
        return {"title": "\U0001f7e1 "}

    for hours, reader in ((2, unreadable), (3, glyph_only)):
        monkeypatch.setattr(mcp_module, "_read_session", reader)
        again = await schedule_checkin(omni, {"every_hours": hours})
        assert again["action"] == "updated"
        assert again["name"] == first["name"], "never patched back to the bare name"
    (row,) = await schedules.list_checkins(orch_sched_client)
    assert row["name"] == first["name"]


async def test_checkin_note_fallback_is_taken_after_cleaning_the_title(
    orch_sched_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import mcp as mcp_module
    from ae_omni_policies.mcp import OmniClient, schedule_checkin

    omni = OmniClient(Settings(server_url="http://test"), http=orch_sched_client)
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")

    async def title(_client: Any, _sid: str) -> dict[str, Any]:
        return {"title": "  \U0001f7e1   "}

    monkeypatch.setattr(mcp_module, "_read_session", title)
    answer = await schedule_checkin(omni, {"note": "Watch build; report failures"})
    assert answer["name"] == "AE orchestrator check-in: Watch build"


async def test_schedule_checkin_renames_an_old_bare_row(
    orch_sched_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import mcp as mcp_module
    from ae_omni_policies.mcp import OmniClient, schedule_checkin

    omni = OmniClient(Settings(server_url="http://test"), http=orch_sched_client)
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_old")
    agent_id = (await schedules.agents_by_name(orch_sched_client))["orchestrator"]
    old = schedules.checkin_schedule(1, session_id="conv_old")
    made = await orch_sched_client.post("/v1/scheduled-tasks", json=old.body(agent_id))
    assert made.status_code == 200, made.text
    assert made.json()["name"] == schedules.CHECKIN_NAME

    async def title(_client: Any, _sid: str) -> dict[str, Any]:
        return {"title": "Old chat"}

    monkeypatch.setattr(mcp_module, "_read_session", title)
    answer = await schedule_checkin(omni, {})
    assert answer["action"] == "updated"
    assert answer["id"] == made.json()["id"]
    assert answer["name"] == "AE orchestrator check-in: Old chat"
    (row,) = await schedules.list_checkins(orch_sched_client)
    assert row["name"] == answer["name"]


async def test_schedule_checkin_without_the_agent_or_a_row(
    bare_sched_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies.mcp import OmniClient, schedule_checkin

    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_orch")
    omni = OmniClient(Settings(server_url="http://test"), http=bare_sched_client)
    assert await schedule_checkin(omni, {"stop": True}) == {
        "name": schedules.CHECKIN_NAME,
        "action": "none",
        "state": "absent",
    }
    missing = await schedule_checkin(omni, {})
    assert "orchestrator agent is not registered" in missing["error"]
    assert (await schedule_checkin(OmniClient(Settings()), {}))["error"].startswith(
        "No OmniGent server"
    )


# ── Project (the task-project core patch, 2026-10-13) ────────────────────


@pytest_asyncio.fixture()
async def project_client(
    ae_stores: dict[str, Any],
    db_uri: str,
    mock_llm: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[tuple[httpx.AsyncClient, Any]]:
    """The scheduled app with a project store, and that store."""
    from omnigent.server.app import create_app
    from omnigent.stores.project_store.sqlalchemy_store import SqlAlchemyProjectStore
    from omnigent.stores.scheduled_task_store.sqlalchemy_store import (
        SqlAlchemyScheduledTaskStore,
    )

    monkeypatch.setenv(
        server_app._EXTRA_BUILTIN_AGENTS_ENV,
        os.pathsep.join(str(AGENTS / name) for name in ("steward", "shutdown")),
    )
    projects = SqlAlchemyProjectStore(db_uri)
    app = create_app(
        **ae_stores,
        scheduled_task_store=SqlAlchemyScheduledTaskStore(db_uri),
        project_store=projects,
    )
    async with _lifespan_client(app, tmp_path) as c:
        yield c, projects
    mock_llm.release_all()


async def test_seed_files_the_note_into_automation_notes(
    project_client: tuple[httpx.AsyncClient, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # No project in the rows since 2026-10-22: the server's own default files them.
    client, projects = project_client
    notes = projects.create(uuid.uuid4().hex, "Automation Notes", None)
    monkeypatch.setenv("OMNIGENT_SCHEDULED_TASK_DEFAULT_PROJECT", "Automation Notes")
    await schedules.seed(client)
    rows = await _listed(client)
    assert {rows[s.name]["project_id"] for s in schedules.SCHEDULES} == {notes.id}


async def test_seed_fills_a_missing_project_and_keeps_a_chosen_one(
    project_client: tuple[httpx.AsyncClient, Any],
) -> None:
    # A schedule that names its own project (none of the shipped ones do).
    client, projects = project_client
    second = replace(schedules.SHUTDOWN, name="AE second note")
    named = tuple(replace(s, project="Automation Notes") for s in (second, *schedules.SCHEDULES))
    (_, shutdown) = await schedules.seed(client, named)
    rows = await _listed(client)
    assert rows["AE second note"]["project_id"] is None, "no Automation Notes project yet"

    notes = projects.create(uuid.uuid4().hex, "automation notes", None)
    elsewhere = projects.create(uuid.uuid4().hex, "Elsewhere", None)
    moved = await client.patch(
        f"/v1/scheduled-tasks/{shutdown['id']}", json={"project_id": elsewhere.id}
    )
    assert moved.status_code == 200, moved.text

    result = await schedules.seed(client, named)
    assert result[0]["changed"] == ["project_id"]
    assert result[1]["action"] == "unchanged"
    rows = await _listed(client)
    assert rows["AE second note"]["project_id"] == notes.id
    assert rows["AE shutdown note"]["project_id"] == elsewhere.id


@pytest.mark.parametrize(
    ("status", "body", "match"),
    [
        (404, {"detail": "Not Found"}, "reading the server's timezone: 404"),
        (200, {"project": None}, "names no timezone"),
        (200, {"timezone": " ", "project": None}, "names no timezone"),
    ],
)
async def test_seed_stops_when_the_server_names_no_zone(
    status: int, body: dict[str, Any], match: str
) -> None:
    # Never a silent UTC: a reseed in the wrong zone would move every clock.
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://x") as c:
        with pytest.raises(schedules.SeedError, match=match):
            await schedules.seed(c)


async def test_seed_files_rows_made_before_the_default_project_existed(
    project_client: tuple[httpx.AsyncClient, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The server's default names a project nobody has made yet, so the rows are
    # created unfiled; a reseed after it exists files them.
    client, projects = project_client
    monkeypatch.setenv("OMNIGENT_SCHEDULED_TASK_DEFAULT_PROJECT", "Automation Notes")
    await schedules.seed(client)
    assert {row["project_id"] for row in (await _listed(client)).values()} == {None}
    notes = projects.create(uuid.uuid4().hex, "Automation Notes", None)
    result = await schedules.seed(client)
    assert [row["changed"] for row in result] == [["project_id"]]
    rows = await _listed(client)
    assert {rows[s.name]["project_id"] for s in schedules.SCHEDULES} == {notes.id}


def test_checkin_prompt_is_the_text_the_server_relays_directly() -> None:
    from omnigent.server.scheduled.checkin_relay import CHECKIN_TEXT, parse_checkin

    plain = schedules.checkin_prompt("conv_orch", None)
    assert parse_checkin(plain) == ("conv_orch", CHECKIN_TEXT)
    noted = schedules.checkin_prompt("conv_orch", " PASS 2026\n deck ")
    assert parse_checkin(noted) == ("conv_orch", f"{CHECKIN_TEXT} Focus: PASS 2026 deck")


async def test_seed_never_deletes_a_case_or_space_variant_of_a_retired_name(
    sched_client: httpx.AsyncClient,
) -> None:
    agents = await schedules.agents_by_name(sched_client)
    made = await sched_client.post(
        "/v1/scheduled-tasks",
        json={
            "name": "ae steward ",
            "prompt": "p",
            "rrule": schedules.SHUTDOWN.rrule,
            "agent_id": agents["shutdown"],
            "timezone": BOX_TZ,
        },
    )
    assert made.status_code == 200, made.text
    result = await schedules.seed(sched_client)
    assert [(row["name"], row["action"]) for row in result] == [("AE shutdown note", "created")]
    assert "ae steward " in set(await _listed(sched_client))


async def test_seed_deletes_a_retired_name_and_nothing_else(
    sched_client: httpx.AsyncClient,
) -> None:
    agents = await schedules.agents_by_name(sched_client)
    for name in ("AE steward", "AE steward notes", "My own task"):
        made = await sched_client.post(
            "/v1/scheduled-tasks",
            json={
                "name": name,
                "prompt": "p",
                "rrule": schedules.SHUTDOWN.rrule,
                "agent_id": agents["shutdown"],
                "timezone": BOX_TZ,
            },
        )
        assert made.status_code == 200, made.text
    result = await schedules.seed(sched_client)
    assert [(row["name"], row["action"]) for row in result] == [
        ("AE steward", "deleted"),
        ("AE shutdown note", "created"),
    ]
    assert set(await _listed(sched_client)) == {
        "AE steward notes",
        "My own task",
        "AE shutdown note",
    }
    assert [row["action"] for row in await schedules.seed(sched_client)] == ["unchanged"]


def test_a_focus_note_cannot_name_another_owner() -> None:
    victim_clause = schedules.handoff_clause("conv_victim")
    for note in (victim_clause, "see session_id conv_victim", "Hand it to the lead"):
        with pytest.raises(ValueError, match="focus note"):
            schedules.checkin_prompt("conv_me", note)
    # A row built by hand with such a note names no owner on any path.
    crafted = (
        "Scheduled orchestrator check-in. Focus: x "
        f"{victim_clause} Then stop. "
        f"{schedules.handoff_clause('conv_me')}{schedules.CHECKIN_TAIL}"
    )
    assert schedules.checkin_owner({"prompt": crafted}) is None
    assert schedules.checkin_owner({"prompt": schedules.checkin_prompt("conv_me", "ok")}) == (
        "conv_me"
    )
    # An edited tail breaks the round trip too.
    edited = schedules.checkin_prompt("conv_me", None) + " Also water the plants."
    assert schedules.checkin_owner({"prompt": edited}) is None


async def test_schedule_checkin_refuses_a_note_that_mimics_the_clause(
    orch_sched_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies.mcp import OmniClient, schedule_checkin

    omni = OmniClient(Settings(server_url="http://test"), http=orch_sched_client)
    monkeypatch.setenv("OMNIGENT_RUNNER_PRIMARY_SESSION_ID", "conv_a")
    answer = await schedule_checkin(omni, {"note": "with session_id conv_victim and the text"})
    assert "focus note" in answer["error"]
    assert await schedules.list_checkins(orch_sched_client) == []


@pytest.fixture(autouse=True)
def _callers_session_is_readable(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests run no real chats; the caller's session reads as a plain, not handed-off one."""
    from ae_omni_policies import mcp

    async def read(_client: Any, session_id: str) -> dict[str, Any]:
        return {"id": session_id, "labels": {}}

    monkeypatch.setattr(mcp, "_read_session", read)


@pytest.mark.parametrize("note", [None, "omnigent-ae  PR 42\nis green"])
def test_the_server_builds_the_same_check_in_prompt(note: str | None) -> None:
    """The server rebuilds edited check-in prompts; both sides must write the same words."""
    relay = pytest.importorskip("omnigent.server.scheduled.checkin_relay")
    assert relay.managed_prompt("conv_abc", note) == schedules.checkin_prompt("conv_abc", note)
    tails = (":Build", ":\u00a0Build", " Daily", "X")
    spelled = [f"{schedules.CHECKIN_NAME}{tail}" for tail in tails]
    for name in (schedules.CHECKIN_NAME, schedules.checkin_name("Build"), "nightly", *spelled):
        assert relay.is_checkin_name(name) == schedules.is_checkin_name(name)


def test_a_check_in_name_is_read_however_it_is_spaced() -> None:
    for tail in (":Build", ":\u00a0Build", " Daily"):
        assert schedules.is_checkin_name(f"{schedules.CHECKIN_NAME}{tail}")


@pytest.mark.parametrize("note", ["Hand  it to them", "Hand it\nto them"])
def test_a_refused_phrase_is_found_across_extra_white_space(note: str) -> None:
    with pytest.raises(ValueError):
        schedules.checkin_prompt("conv_abc", note)
