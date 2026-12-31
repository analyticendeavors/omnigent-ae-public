"""The limit decision log (2026-12-17) and the one count it shares with the routes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_slot_cap import NOW, OWN, _conv, _Store, _working

from ae_omni_policies import labels, limit_log, master_chat, sessions
from ae_omni_policies import slot_cap as slot_cap_module
from ae_omni_policies.slot_cap import slot_cap

SECRET = "please-never-store-these-words"


@pytest.fixture()
def path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    target = tmp_path / "limit.jsonl"
    monkeypatch.setenv(limit_log.FILE_ENV, str(target))
    monkeypatch.setattr(limit_log, "_now", lambda: float(NOW))
    monkeypatch.setattr(limit_log, "_warned", False)
    return target


@pytest.fixture()
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    stub = _Store([])
    stub.own[OWN] = _conv(OWN, "A secret title")
    monkeypatch.setattr(sessions, "get_conversation_store", lambda: stub)
    monkeypatch.setattr(sessions, "current_session_id", lambda: OWN)
    monkeypatch.setattr(slot_cap_module, "_now", lambda: float(NOW))
    slot_cap_module.reset_pending_claims()
    return stub


def _event(text: str = SECRET) -> dict[str, Any]:
    return {"type": "request", "data": text, "context": {"conversation_id": OWN}}


def _records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_slot_count_matches_the_old_sums(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        _working("lead", "a", 1),
        _working("helper", "b", 2, **{labels.ORCH: "lead"}),
        _working("orphan_helper", "c", 3, **{labels.ORCH: "gone"}),
        _conv("blocked", labels_={labels.STATUS: "working"}, pending=1),
        _working("failed", "d", 4),
        _working("master", "e", 5),
        _conv("parked", labels_={labels.STATUS: "parked"}),
    ]
    rows[4].live_status = "failed"
    monkeypatch.setattr(master_chat, "is_master", lambda cid: cid == "master")
    by_id = {row.id: row for row in rows}
    for helpers in (False, True):
        working = sessions.working_sessions(rows)
        count = sessions.slot_count(rows, helpers_count=helpers)
        assert count.working == working
        assert count.held == sessions.held_keys(working, helpers_count=helpers, by_id=by_id)
        assert count.used == (3 if helpers else 1)


def test_records_both_decisions_and_no_text(
    path: Path, store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sessions, "_STARTED_AT", 0.0)
    monkeypatch.setattr(sessions.time, "time", lambda: float(NOW))
    store.list_child_conversation_ids_by_parent = lambda ids, **_: {}  # type: ignore[attr-defined]
    stale = _working("a", "Secret A", 1)
    stale.updated_at = NOW - 7200
    fresh = _working("b", "Secret B", 2)
    fresh.updated_at = NOW - 60
    store.rows = [stale, fresh]
    evaluate = slot_cap(limit=2)

    response = evaluate(_event())

    # The quiet one rests, so the cap itself no longer counts it (the two rules agree).
    assert response is not None and response["result"] == "ALLOW"
    assert _records(path) == [
        {
            "at": NOW,
            "session": OWN,
            "status": None,
            "kind": "first",
            "decision": "ALLOW",
            "planned": "ALLOW",  # only one of the two moved in the last hour
            "used": 1,
            "used_active": 1,
            "limit": 2,
        }
    ]
    assert SECRET not in path.read_text() and "Secret" not in path.read_text()


def test_open_chat_passes_in_the_plan_and_working_is_not_counted(
    path: Path, store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The old rule, also once the slot cap lets open chats through by default.
    monkeypatch.setenv("AE_LIMIT_OPEN_CHATS", "0")
    store.rows = [_working("a", "A", 1)]
    store.rows[0].updated_at = NOW
    evaluate = slot_cap(limit=1)
    store.own[OWN] = _conv(OWN, labels_={labels.STATUS: "review"})
    evaluate(_event("ride along"))
    store.own[OWN] = _conv(OWN, labels_={labels.STATUS: "working"})
    store.calls.clear()
    evaluate(_event())

    review, working = _records(path)
    assert (review["decision"], review["planned"], review["kind"]) == ("ASK", "ALLOW", "typed")
    assert (working["decision"], working["used"]) == ("ALLOW", None)
    assert store.calls == []  # no list read on the common path


def test_broken_lines_are_skipped_and_a_read_applies_both_caps(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path.write_text('not json\n{"no": "at"}\n[1]\n{"at": 1, "cut')
    monkeypatch.setattr(limit_log, "MAX_RECORDS", 3)
    limit_log.append({"at": NOW - limit_log.MAX_DAYS * 86400 - 1, "n": "old"})
    for n in range(5):
        limit_log.append({"at": NOW, "n": n})
    assert [row["n"] for row in limit_log.report(60)["records"]] == [4, 3, 2]
    assert path.with_name(path.name + ".lock").stat().st_mode & 0o777 == 0o600


def test_an_append_at_the_cap_does_not_parse_the_file(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for n in range(limit_log.MAX_RECORDS):
        with path.open("a") as handle:
            handle.write(json.dumps({"at": NOW, "n": n}) + "\n")

    def parsed(*_args: Any) -> None:
        raise AssertionError("the whole file was read")

    monkeypatch.setattr(limit_log, "_load", parsed)
    limit_log.append({"at": NOW, "n": "last"})
    assert len(_records(path)) == limit_log.MAX_RECORDS + 1


@pytest.mark.parametrize("why", ["size", "age"])
def test_a_trim_keeps_the_newest(path: Path, monkeypatch: pytest.MonkeyPatch, why: str) -> None:
    monkeypatch.setattr(limit_log, "MAX_RECORDS", 3)
    if why == "size":
        monkeypatch.setattr(limit_log, "RECORD_BYTES", 40)  # 120 bytes, about five records
        for n in range(20):
            limit_log.append({"at": NOW, "n": n})
        kept = [row["n"] for row in _records(path)]
        assert kept == list(range(20 - len(kept), 20)) and len(kept) <= 6
    else:
        path.write_text(json.dumps({"at": NOW - 62 * 86400, "n": "old"}) + "\n")
        limit_log.append({"at": NOW, "n": "new"})
        assert [row["n"] for row in _records(path)] == ["new"]
    assert path.stat().st_mode & 0o777 == 0o600
    assert not list(path.parent.glob("*.tmp"))


def test_two_processes_appending_lose_nothing(path: Path) -> None:
    code = (
        "import sys\n"
        "from ae_omni_policies import limit_log\n"
        "limit_log.LOCK_WAIT_S = 30\n"
        "print(flush=True)\n"
        "sys.stdin.readline()\n"
        "for n in range(300):\n"
        "    limit_log.append({'at': limit_log._now(), 'who': sys.argv[1], 'n': n})\n"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    workers = [
        subprocess.Popen(
            [sys.executable, "-c", code, who],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        for who in ("a", "b")
    ]
    for worker in workers:  # both imported before either starts writing
        assert worker.stdout is not None
        worker.stdout.readline()
    for worker in workers:
        assert worker.stdin is not None
        worker.stdin.write(b"\n")
        worker.stdin.flush()
    for worker in workers:
        worker.communicate(timeout=60)
        assert worker.returncode == 0
    seen = sorted((row["who"], row["n"]) for row in _records(path))
    assert seen == [(who, n) for who in ("a", "b") for n in range(300)]


def test_a_held_lock_drops_the_record(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limit_log, "LOCK_WAIT_S", 0.02)
    with limit_log._locked(path), pytest.raises(TimeoutError):
        limit_log.append({"at": NOW})
    assert not path.exists()


def test_a_claim_made_a_moment_ago_is_counted(path: Path, store: _Store) -> None:
    store.rows = [_working(cid, cid, 1) for cid in ("a", "b", "c")]
    for row in store.rows:
        row.updated_at = NOW
    store.own["second"] = _conv("second")
    evaluate = slot_cap(limit=4)
    evaluate(_event())
    evaluate({"type": "request", "data": "hi", "context": {"conversation_id": "second"}})

    first, second = _records(path)
    assert (first["decision"], first["planned"], first["used"]) == ("ALLOW", "ALLOW", 3)
    assert (second["decision"], second["planned"]) == ("ASK", "ASK")
    assert (second["used"], second["used_active"]) == (4, 4)


@pytest.mark.parametrize("broken", ["append", "_observe"])
def test_a_failing_log_leaves_the_decision_alone(
    path: Path, store: _Store, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    def fail(*_args: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(limit_log, broken, fail)
    decision = {"result": "ALLOW"}
    wrapped = limit_log.observed(lambda _event: decision, limit=1, helpers_count=False)
    assert wrapped(_event()) is decision


def test_off_switch(path: Path, store: _Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(limit_log.SWITCH_ENV, "0")
    slot_cap(limit=1)(_event())
    assert not path.exists()


async def test_route_is_admin_only(
    client: httpx.AsyncClient, path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit_log.append({"at": NOW, "decision": "ASK", "planned": "ALLOW"})
    ok = await client.get("/v1/ae/limit-log?days=1")
    assert ok.status_code == 200, ok.text
    assert ok.json()["totals"] == [{"decision": "ASK", "planned": "ALLOW", "n": 1}]

    from ae_omni_policies import shared_accounts_routes

    async def not_admin(*_args: Any) -> bool:
        return False

    monkeypatch.setattr(shared_accounts_routes, "admin_state", not_admin)
    refused = await client.get("/v1/ae/limit-log")
    assert refused.status_code == 403, refused.text
