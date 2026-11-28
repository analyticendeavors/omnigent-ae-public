"""The wrap-up call before a deploy: the CLI, the tool-result note, the wake and the read."""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from omnigent.server.ae_turn_edges import TurnEdge

from ae_omni_policies import compact_queue, deploy_wrapup, labels
from ae_omni_policies.continuation import (
    WRAPUP_DONE_TEXT,
    WRAPUP_FAILED_TEXT,
    WRAPUP_POSTPONED_TEXT,
    is_system_continuation,
)

NOW = 1_800_000_000
KEY = "ae-v0.18.0.1"


@pytest.fixture()
def files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(deploy_wrapup.CONTROL_FILE_ENV, str(tmp_path / "control.json"))
    monkeypatch.setenv(deploy_wrapup.TOLD_FILE_ENV, str(tmp_path / "told.json"))
    monkeypatch.setenv(deploy_wrapup.READY_FILE_ENV, str(tmp_path / "ready.json"))
    _ready(tmp_path, True)
    deploy_wrapup.reset_cache()
    deploy_wrapup.reset_told()
    yield tmp_path
    deploy_wrapup.reset_cache()
    deploy_wrapup.reset_told()


def _ready(folder: Path, ready: bool, at: int = NOW) -> None:
    (folder / "ready.json").write_text(json.dumps({"version": 1, "at": at, "ready": ready}))


def _cli(*args: str, now: int = NOW) -> tuple[int, str]:
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = deploy_wrapup.main(list(args), now=now)
    return rc, out.getvalue().strip()


def _start(since: int | None = None, deadline: int | None = None) -> None:
    t = int(time.time())
    since = t if since is None else since
    deadline = since + 1200 if deadline is None else deadline
    assert _cli("start", KEY, str(since), str(deadline)) == (0, "ok")
    deploy_wrapup.reset_cache()


def _event(harness: str = "claude-native", session: str = "conv_a") -> dict[str, Any]:
    return {
        "type": "tool_result",
        "context": {"harness": harness, "conversation_id": session},
        "data": {},
    }


# ── the CLI ────────────────────────────────────────────────────────────────


def test_start_twice_with_the_same_key_is_ok_already(files: Path) -> None:
    assert _cli("start", KEY, "1000", "2200") == (0, "ok")
    assert _cli("start", KEY, "1000", "2200") == (0, "ok already")
    # A wait for another key or start time replaces it.
    assert _cli("start", "ae-v0.18.0.2", "1000", "2200") == (0, "ok")
    assert _cli("status") == (0, "waiting ae-v0.18.0.2 1000 2200")


class _Row:
    def __init__(self, handler: str, enabled: bool) -> None:
        self.handler = handler
        self.enabled = enabled


def test_start_prints_off_without_an_enabled_policy_row(
    files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import slot_limit

    class _Store:
        def __init__(self, rows: list[_Row]) -> None:
            self.rows = rows

        def list_defaults(self) -> list[_Row]:
            return self.rows

    mine = deploy_wrapup.HANDLER
    cases = ([], [_Row(mine, False)], [_Row("other.handler", True)])  # none, disabled, other
    for rows in cases:
        monkeypatch.setattr(slot_limit, "current_store", lambda rows=rows: _Store(rows))
        deploy_wrapup.publish_ready(NOW)
        assert _cli("start", KEY, "1000", "2200") == (0, "off")
        assert not (files / "control.json").exists(), "off writes no waiting record"
    monkeypatch.setattr(slot_limit, "current_store", lambda: _Store([_Row(mine, True)]))
    deploy_wrapup.publish_ready(NOW)
    assert _cli("start", KEY, "1000", "2200") == (0, "ok")


def test_start_prints_off_when_the_ready_file_is_missing_stale_or_broken(files: Path) -> None:
    (files / "ready.json").unlink()
    assert _cli("start", KEY, "1000", "2200") == (0, "off")
    _ready(files, True, at=NOW - deploy_wrapup.READY_FRESH_S - 1)
    assert _cli("start", KEY, "1000", "2200") == (0, "off"), "a loop that stopped is not ready"
    (files / "ready.json").write_text("{nope")
    assert _cli("start", KEY, "1000", "2200") == (0, "off")
    _ready(files, True)
    assert _cli("start", KEY, "1000", "2200") == (0, "ok")


def test_the_policy_row_must_exist_be_enabled_and_name_this_handler() -> None:
    mine = deploy_wrapup.HANDLER
    assert deploy_wrapup.policy_enabled([_Row("other.handler", True), _Row(mine, True)])
    assert not deploy_wrapup.policy_enabled([])
    assert not deploy_wrapup.policy_enabled([_Row(mine, False)])
    assert not deploy_wrapup.policy_enabled([_Row("other.handler", True)])


def test_publish_ready_reads_the_store_and_writes_the_ready_file(
    files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ae_omni_policies import slot_limit

    class _Store:
        def __init__(self, rows: list[_Row]) -> None:
            self.rows = rows

        def list_defaults(self) -> list[_Row]:
            return self.rows

    def written() -> bool:
        return json.loads((files / "ready.json").read_text())["ready"]

    mine = deploy_wrapup.HANDLER
    for rows, expect in (([_Row(mine, True)], True), ([_Row(mine, False)], False), ([], False)):
        monkeypatch.setattr(slot_limit, "current_store", lambda rows=rows: _Store(rows))
        assert deploy_wrapup.publish_ready(NOW) is expect
        assert written() is expect
        assert deploy_wrapup.is_ready(NOW) is expect
    monkeypatch.setattr(slot_limit, "current_store", lambda: None)
    assert deploy_wrapup.publish_ready(NOW) is False
    assert written() is False


def test_status_is_none_without_a_file(files: Path) -> None:
    assert _cli("status") == (0, "none")


def test_done_records_the_result_and_only_ends_an_open_wait(files: Path) -> None:
    assert _cli("done", "ok") == (0, "none"), "nothing open to end"
    _cli("start", KEY, "1000", "2200")
    assert _cli("done", "failed", now=3000) == (0, "ok")
    record = json.loads((files / "control.json").read_text())
    assert (record["state"], record["result"], record["done_at"]) == ("done", "failed", 3000)
    assert _cli("status") == (0, f"done failed {KEY} 3000")
    assert _cli("done", "ok") == (0, "none"), "an ended wait stays as it ended"
    assert json.loads((files / "control.json").read_text())["result"] == "failed"


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("nope",),
        ("start",),
        ("start", KEY, "x", "2"),
        ("start", "bad key", "1", "2"),
        ("done",),
        ("done", "maybe"),
        ("status", "extra"),
    ],
)
def test_bad_calls_exit_2_with_nothing_on_stdout(files: Path, args: tuple[str, ...]) -> None:
    assert _cli(*args) == (2, "")


def test_a_broken_control_file_is_exit_2_for_status_and_replaced_by_start(files: Path) -> None:
    (files / "control.json").write_text("{not json")
    assert _cli("status") == (2, "")
    assert _cli("start", KEY, "1000", "2200") == (0, "ok")


def test_without_a_file_the_cli_exits_2(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv(deploy_wrapup.CONTROL_FILE_ENV, raising=False)
    monkeypatch.setattr(deploy_wrapup, "DATA_DIR", tmp_path / "missing")
    assert _cli("start", KEY, "1", "2") == (2, "")


# ── the call ───────────────────────────────────────────────────────────────


def test_the_note_goes_to_native_harnesses_only(files: Path) -> None:
    _start()
    for harness in ("claude-sdk", "codex-sdk", "", "openai"):
        assert deploy_wrapup.wrapup_note(_event(harness)) == {"result": "ALLOW"}
    for n, harness in enumerate(("claude-native", "codex-native")):
        answer = deploy_wrapup.wrapup_note(_event(harness, f"conv_{n}"))
        assert answer is not None and answer["result"] == "ALLOW"
        assert "restarts for a release at about" in answer["data"]["ae_note"]


def test_the_note_names_the_deadline_as_a_clock_time(files: Path) -> None:
    t = int(time.time())
    _start(since=t, deadline=t + 1200)
    answer = deploy_wrapup.wrapup_note(_event())
    assert answer is not None
    assert deploy_wrapup._clock(t + 1200) + " UTC" in answer["data"]["ae_note"]


def test_once_per_session_per_turn_and_again_in_the_next_turn(files: Path) -> None:
    _start()
    assert "data" in (deploy_wrapup.wrapup_note(_event()) or {})
    assert deploy_wrapup.wrapup_note(_event()) == {"result": "ALLOW"}, "same turn"
    assert "data" in (deploy_wrapup.wrapup_note(_event(session="conv_b")) or {})
    # A turn edge for conv_a re-arms it; a running edge or another session's does not.
    deploy_wrapup.on_edge(TurnEdge("conv_b", "running", None, False, None))
    assert deploy_wrapup.wrapup_note(_event()) == {"result": "ALLOW"}
    deploy_wrapup.on_edge(TurnEdge("conv_a", "idle", None, True, None))
    assert "data" in (deploy_wrapup.wrapup_note(_event()) or {}), "next turn, told again"
    assert deploy_wrapup.wrapup_note(_event(session="conv_b")) == {"result": "ALLOW"}


def test_nothing_is_sent_when_not_waiting_or_after_the_deadline(files: Path) -> None:
    assert deploy_wrapup.wrapup_note(_event()) == {"result": "ALLOW"}, "no file"
    t = int(time.time())
    _start(since=t - 1300, deadline=t - 100)
    assert deploy_wrapup.wrapup_note(_event()) == {"result": "ALLOW"}, "deadline passed"
    _start(since=t, deadline=t + 1200)
    assert "data" in (deploy_wrapup.wrapup_note(_event()) or {})
    _cli("done", "ok")
    deploy_wrapup.reset_cache()
    assert deploy_wrapup.wrapup_note(_event(session="conv_z")) == {"result": "ALLOW"}, "done"


def test_the_policy_only_acts_on_tool_results(files: Path) -> None:
    _start()
    assert deploy_wrapup.wrapup_note({"type": "request", "context": {}}) == {"result": "ALLOW"}
    assert deploy_wrapup.wrapup_note({"type": "tool_result"}) == {"result": "ALLOW"}
    assert deploy_wrapup.wrapup_note(_event(session="")) == {"result": "ALLOW"}


@pytest.mark.parametrize("body", ["{not json", "[]", '{"version": 2}', ""])
def test_a_broken_control_file_is_a_plain_allow(files: Path, body: str) -> None:
    (files / "control.json").write_text(body)
    assert deploy_wrapup.wrapup_note(_event()) == {"result": "ALLOW"}


def test_an_error_inside_the_policy_is_a_plain_allow(
    files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start()

    def boom(*_args: Any) -> None:
        raise RuntimeError("disk gone")

    monkeypatch.setattr(deploy_wrapup, "cached_control", boom)
    assert deploy_wrapup.wrapup_note(_event()) == {"result": "ALLOW"}
    assert deploy_wrapup.wrapup_note({"type": "tool_result", "context": 7}) == {"result": "ALLOW"}


def test_an_unwritable_told_file_sends_no_note_and_the_next_tool_result_tries_again(
    files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session that cannot be recorded cannot be woken, so it must not be told."""
    _start()
    good = os.environ[deploy_wrapup.TOLD_FILE_ENV]
    monkeypatch.setenv(deploy_wrapup.TOLD_FILE_ENV, str(files / "no" / "such" / "told.json"))
    os.chmod(files, 0o500)
    try:
        assert deploy_wrapup.wrapup_note(_event()) == {"result": "ALLOW"}
    finally:
        os.chmod(files, 0o700)
    monkeypatch.setenv(deploy_wrapup.TOLD_FILE_ENV, good)
    answer = deploy_wrapup.wrapup_note(_event())
    assert answer is not None and "data" in answer, "the turn marker was dropped with the failure"


def test_the_cache_sees_a_rewrite_of_equal_size_and_the_same_mtime(files: Path) -> None:
    path = files / "control.json"

    def write(key: str) -> None:
        body = {
            "version": 1,
            "key": key,
            "since": 1000,
            "deadline": 2200,
            "state": "waiting",
            "result": None,
            "done_at": None,
        }
        tmp = files / "tmp.json"
        tmp.write_text(json.dumps(body))
        os.utime(tmp, ns=(10**18, 10**18))
        os.replace(tmp, path)  # a new inode each time, as the CLI's atomic write makes

    write("ae-v1")
    first = deploy_wrapup.cached_control()
    assert first is not None and first["key"] == "ae-v1"
    size, mtime = path.stat().st_size, path.stat().st_mtime_ns
    write("ae-v2")
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (size, mtime)
    second = deploy_wrapup.cached_control()
    assert second is not None and second["key"] == "ae-v2"


def test_the_control_file_is_read_only_when_its_mtime_changes(
    files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _start()
    reads: list[Path | None] = []
    real = deploy_wrapup.read_control

    def counting(path: Path | None = None) -> Any:
        reads.append(path)
        return real(path)

    monkeypatch.setattr(deploy_wrapup, "read_control", counting)
    for n in range(5):
        deploy_wrapup.wrapup_note(_event(session=f"conv_{n}"))
    assert len(reads) == 1
    t = int(time.time())
    _cli("start", KEY, str(t + 5), str(t + 1205))  # a new file: new mtime and size
    after_cli = len(reads)  # the CLI's own read of the old file
    deploy_wrapup.wrapup_note(_event(session="conv_x"))
    deploy_wrapup.wrapup_note(_event(session="conv_y"))
    assert len(reads) == after_cli + 1


def test_the_told_file_belongs_to_one_release_and_survives_a_second_start(files: Path) -> None:
    t = int(time.time())
    _start(since=t, deadline=t + 1200)
    deploy_wrapup.wrapup_note(_event())
    control = deploy_wrapup.read_control()
    assert control is not None
    assert set(deploy_wrapup.read_told(control)) == {"conv_a"}
    again = {**control, "since": control["since"] + 1}
    assert set(deploy_wrapup.read_told(again)) == {"conv_a"}, "a new since keeps who was told"
    assert deploy_wrapup.read_told({**control, "key": "ae-v9"}) == {}, (
        "another release starts afresh"
    )


def test_a_second_start_with_a_new_since_keeps_the_sessions_told(files: Path) -> None:
    t = int(time.time())
    _start(since=t, deadline=t + 1200)
    deploy_wrapup.wrapup_note(_event())
    assert _cli("start", KEY, str(t + 60), str(t + 1260)) == (0, "ok")
    control = deploy_wrapup.read_control()
    assert control is not None and control["since"] == t + 60
    assert set(deploy_wrapup.read_told(control)) == {"conv_a"}


# ── the wake ───────────────────────────────────────────────────────────────


class Rig:
    def __init__(self, store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        self.store = store
        self.posts: list[tuple[str, str]] = []
        self.states: dict[str, str] = {}
        self.status = 202
        self.body = ""

        async def _post(_app: Any, _identity: Any, sid: str, body: dict[str, Any]) -> Any:
            self.posts.append((sid, body["data"]["content"][0]["text"]))
            return self.status, self.body

        monkeypatch.setattr(compact_queue, "post_event", _post)
        monkeypatch.setattr(deploy_wrapup, "_app", object())
        monkeypatch.setattr(deploy_wrapup, "_identity", object())
        monkeypatch.setattr(deploy_wrapup, "_store", lambda: store)
        monkeypatch.setattr(deploy_wrapup, "RETRY_WAIT_S", 0.0)
        monkeypatch.setattr(
            deploy_wrapup, "session_state", lambda conv: self.states.get(conv.id, "idle")
        )

    def session(self, session_labels: dict[str, str] | None = None) -> str:
        conv = self.store.create_conversation(
            title="planner", agent_id=uuid.uuid4().hex, labels=session_labels or {}
        )
        return conv.id

    def tell(self, sid: str) -> None:
        deploy_wrapup.wrapup_note(_event(session=sid))


@pytest.fixture()
def rig(files: Path, ae_stores: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Rig:
    return Rig(ae_stores["conversation_store"], monkeypatch)


async def test_a_done_wrapup_wakes_each_stopped_session_once(rig: Rig) -> None:
    a, b = rig.session(), rig.session()
    _start()
    rig.tell(a)
    rig.tell(b)
    assert await deploy_wrapup.tick() == 0, "still waiting: nobody is woken"
    _cli("done", "ok")
    assert await deploy_wrapup.tick() == 2
    assert sorted(rig.posts) == sorted([(a, WRAPUP_DONE_TEXT), (b, WRAPUP_DONE_TEXT)])
    assert await deploy_wrapup.tick() == 0, "never twice"
    assert len(rig.posts) == 2


async def test_a_session_that_was_never_told_is_not_woken(rig: Rig) -> None:
    told, bystander = rig.session(), rig.session()
    _start()
    rig.tell(told)
    _cli("done", "ok")
    await deploy_wrapup.tick()
    assert [sid for sid, _ in rig.posts] == [told]
    assert bystander not in [sid for sid, _ in rig.posts]


async def test_a_session_busy_when_the_result_arrives_is_never_woken(rig: Rig) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    rig.states[sid] = "busy"
    assert await deploy_wrapup.tick() == 0
    rig.states[sid] = "idle"
    assert await deploy_wrapup.tick() == 0, "it never stopped for the call"
    assert rig.posts == []
    control = deploy_wrapup.read_control()
    assert control is not None
    assert deploy_wrapup.read_told(control)[sid]["skipped"] == "busy at done"


async def test_an_archived_or_failed_session_is_not_woken(rig: Rig) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    rig.states[sid] = "skip"
    assert await deploy_wrapup.tick() == 0
    rig.states[sid] = "idle"
    assert await deploy_wrapup.tick() == 0


async def test_woken_at_is_written_before_the_post(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restart in the middle of the post must never post a second time."""
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    seen: list[Any] = []

    async def crash(_app: Any, _identity: Any, session: str, _body: Any) -> Any:
        control = deploy_wrapup.read_control()
        assert control is not None
        seen.append(deploy_wrapup.read_told(control)[session].get("woken_at"))
        raise RuntimeError("the server restarted")

    monkeypatch.setattr(compact_queue, "post_event", crash)
    with pytest.raises(RuntimeError):
        await deploy_wrapup.tick()
    assert seen and seen[0], "woken_at was on disk when the post started"
    # After the restart the loop runs again and posts nothing.
    rig_after = Rig(rig.store, monkeypatch)
    assert await deploy_wrapup.tick() == 0
    assert rig_after.posts == []


async def test_a_session_auto_resume_revived_after_it_was_told_is_skipped(rig: Rig) -> None:
    revived = rig.session({labels.AUTORESUME: "runner_1"})
    plain = rig.session()
    _start()
    rig.tell(revived)
    rig.tell(plain)
    rig.store.set_labels(revived, {labels.AUTORESUME: "runner_2"})  # this restart
    _cli("done", "ok")
    assert await deploy_wrapup.tick() == 1
    assert rig.posts == [(plain, WRAPUP_DONE_TEXT)]
    assert await deploy_wrapup.tick() == 0, "the skipped session is not looked at again"


async def test_an_old_autoresume_label_that_did_not_change_does_not_block_the_wake(
    rig: Rig,
) -> None:
    sid = rig.session({labels.AUTORESUME: "runner_1"})
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    assert await deploy_wrapup.tick() == 1
    assert rig.posts == [(sid, WRAPUP_DONE_TEXT)]


async def test_a_label_set_after_a_session_without_one_was_told_is_skipped(rig: Rig) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    rig.store.set_labels(sid, {labels.AUTORESUME: "runner_1"})
    _cli("done", "failed")
    assert await deploy_wrapup.tick() == 0


async def test_a_postponed_wrapup_does_not_skip_on_a_stale_autoresume_label(rig: Rig) -> None:
    sid = rig.session({labels.AUTORESUME: "runner_1"})
    _start()
    rig.tell(sid)
    _cli("done", "held")
    assert await deploy_wrapup.tick() == 1, "no restart happened, so the label is old"
    assert rig.posts == [(sid, WRAPUP_POSTPONED_TEXT)]


@pytest.mark.parametrize(
    ("result", "text"),
    [("ok", WRAPUP_DONE_TEXT), ("failed", WRAPUP_FAILED_TEXT), ("held", WRAPUP_POSTPONED_TEXT)],
)
async def test_each_result_sends_its_own_text(rig: Rig, result: str, text: str) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", result)
    await deploy_wrapup.tick()
    assert rig.posts == [(sid, text)]


async def test_a_wait_still_open_long_after_the_deadline_is_postponed(rig: Rig) -> None:
    sid = rig.session()
    t = int(time.time())
    expiry = deploy_wrapup.EXPIRY_S
    _start(since=t - 4000 - expiry, deadline=t - expiry)
    # The call stopped at the deadline, so tell the session as if it had been told then.
    control = deploy_wrapup.read_control()
    assert control is not None
    deploy_wrapup.record_told(control, sid, t - expiry - 100)
    assert await deploy_wrapup.tick(now=t - 1) == 0, "just short of the expiry"
    assert await deploy_wrapup.tick(now=t) == 1
    assert rig.posts == [(sid, WRAPUP_POSTPONED_TEXT)]
    # The timer coming back late with a result changes nothing for a woken session.
    _cli("done", "ok")
    assert await deploy_wrapup.tick(now=t + 5) == 0


def test_the_expiry_outlasts_the_longest_pass_the_unit_allows() -> None:
    unit = (
        Path(__file__).resolve().parents[3] / "deploy/systemd/user/ae-omnigent-auto-update.service"
    )
    text = unit.read_text()
    match = re.search(r"^TimeoutStartSec=(\d+)min", text, re.M)
    assert match, "the unit's TimeoutStartSec changed shape; update this test"
    assert int(match.group(1)) * 60 < deploy_wrapup.EXPIRY_S


async def test_a_refused_wake_is_tried_again_on_three_passes_then_dropped(rig: Rig) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    rig.status = 403  # a full slot cap refuses the post outright
    for _ in range(5):
        assert await deploy_wrapup.tick() == 0
    assert len(rig.posts) == deploy_wrapup.WAKE_TRIES
    control = deploy_wrapup.read_control()
    assert control is not None
    row = deploy_wrapup.read_told(control)[sid]
    assert row["woken_at"] and row["skipped"] == "refused 3 times"


async def test_a_refused_wake_that_is_accepted_later_posts_once(rig: Rig) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    rig.status = 403
    assert await deploy_wrapup.tick() == 0
    rig.status = 202
    assert await deploy_wrapup.tick() == 1
    assert await deploy_wrapup.tick() == 0
    assert len(rig.posts) == 2


async def test_a_wake_with_no_answer_is_not_repeated(rig: Rig) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    rig.status = 503  # no answer after the retries: woken_at stays, so it never repeats
    assert await deploy_wrapup.tick() == 0
    rig.status = 202
    assert await deploy_wrapup.tick() == 0
    assert len(rig.posts) == deploy_wrapup.POST_TRIES


async def test_a_broken_control_file_wakes_nobody(rig: Rig, files: Path) -> None:
    rig.tell(rig.session())
    (files / "control.json").write_text("{nope")
    assert await deploy_wrapup.tick() == 0


# ── the three texts ────────────────────────────────────────────────────────


@pytest.mark.parametrize("text", [WRAPUP_DONE_TEXT, WRAPUP_FAILED_TEXT, WRAPUP_POSTPONED_TEXT])
def test_the_wake_texts_pass_the_continuation_gates_only_whole(text: str) -> None:
    assert is_system_continuation(text)
    assert is_system_continuation(f"  {text}\n")
    assert not is_system_continuation(f"{text} Also, one more thing.")
    assert not is_system_continuation(f"Please {text}")
    assert not is_system_continuation(text.replace("Carry on", "Carry on now"))


# The slot cap and the long-session check are run with these texts in test_slot_cap.py and
# test_rabbit_hole.py (the compact-note tests), each at its blocking threshold.


# ── the read for the master chat ───────────────────────────────────────────


def test_the_view_lists_who_was_told_and_who_has_stopped(files: Path) -> None:
    t = int(time.time())
    _start(since=t, deadline=t + 1200)
    control = deploy_wrapup.read_control()
    assert control is not None
    told = {
        "a": {"told_at": t + 1},
        "b": {"told_at": t + 2, "woken_at": t + 3},
        "hidden": {"told_at": t + 2},
    }
    answer = deploy_wrapup.view(
        control, told, {"a": ("Alpha", False), "b": ("Beta", True)}, now=t + 10
    )
    assert answer["state"] == "waiting"
    assert answer["recent"] is True
    assert answer["seconds_left"] == 1190
    assert [(r["title"], r["stopped"], r["woken"]) for r in answer["sessions"]] == [
        ("Alpha", False, False),
        ("Beta", True, True),
    ]
    assert deploy_wrapup.view(None, {}, {}) == {"state": "none", "recent": False, "sessions": []}


def test_recent_covers_a_waiting_wrapup_and_the_hour_after_it_ended(files: Path) -> None:
    t = 10_000
    waiting = {"state": "waiting"}
    done = {"state": "done", "done_at": t}
    assert deploy_wrapup.recent(waiting, now=t + 99999)
    assert deploy_wrapup.recent(done, now=t + 3600)
    assert not deploy_wrapup.recent(done, now=t + 3601)
    assert not deploy_wrapup.recent(None)


_DENIED = '{"queued": false, "denied": true, "reason": "slot cap: 3 of 3 slots are taken"}'


async def test_a_wake_a_policy_refuses_with_a_200_is_not_marked_done(rig: Rig) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    rig.status, rig.body = 200, _DENIED
    assert await deploy_wrapup.tick() == 0
    control = deploy_wrapup.read_control()
    assert control is not None
    row = deploy_wrapup.read_told(control)[sid]
    assert not row.get("woken_at"), "a refused wake stays open for the next tick"
    assert row["tries"] == 1


async def test_a_denied_wake_stops_after_three_refusals(rig: Rig) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    rig.status, rig.body = 200, _DENIED
    for _ in range(6):
        assert await deploy_wrapup.tick() == 0
    assert len(rig.posts) == deploy_wrapup.WAKE_TRIES
    control = deploy_wrapup.read_control()
    assert control is not None
    row = deploy_wrapup.read_told(control)[sid]
    assert row["woken_at"] and row["skipped"] == "refused 3 times"


async def test_a_denied_wake_that_is_accepted_later_posts_once_more_and_stops(rig: Rig) -> None:
    sid = rig.session()
    _start()
    rig.tell(sid)
    _cli("done", "ok")
    rig.status, rig.body = 200, _DENIED
    assert await deploy_wrapup.tick() == 0
    rig.body = '{"queued": true}'
    assert await deploy_wrapup.tick() == 1
    assert await deploy_wrapup.tick() == 0
    assert len(rig.posts) == 2


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('{"queued": true}', None),
        ("", None),
        ("not json", None),
        ("[1]", None),
        ('{"denied": false}', None),
        ('{"denied": "yes"}', None),
        ('{"denied": true, "reason": "a\\nb   c"}', "a b c"),
        ('{"denied": true}', "no reason given"),
        ('{"denied": true, "reason": "cut off mid-sent', "no reason given"),  # a truncated body
    ],
)
def test_denied_reason_reads_only_a_true_denied_flag(body: str, expected: str | None) -> None:
    assert compact_queue.denied_reason(body) == expected
