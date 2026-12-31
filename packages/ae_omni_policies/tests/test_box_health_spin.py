"""The runner spin detector (2026-12-30): a fake ``/proc`` and a fake runner, no processes."""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ae_omni_policies import box_health, box_health_spin
from ae_omni_policies import box_health_relay as relay

HZ = 100
T0 = 1_700_000_000.0
SESSION = "0123456789abcdef0123456789abcdef"
ZYGOTE = "python\0-P\0-m\0omnigent.runner._zygote\0"


class Tools:
    """Answers ``top`` and ``py-spy`` from a table and records what was asked."""

    def __init__(self, **answers: relay.RunResult) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []

    def run(self, argv: Sequence[str], timeout: float, env: Any = None) -> relay.RunResult:
        self.calls.append(list(argv))
        done = relay.RunResult(0, f"{argv[0]} output\n")
        return self.answers.get(argv[0].replace("-", ""), done)


def stat_line(pid: int, ppid: int, ticks: int, reaped: int = 0, start: int = 500) -> str:
    fields = ["S", ppid, 0, 0, 0, 0, 0, 0, 0, 0, 0, ticks, 0, reaped, 0, 20, 0, 1, 0, start]
    return f"{pid} (py (x) y) " + " ".join(str(f) for f in fields) + "\n"


def process(
    proc: Path,
    pid: int,
    *,
    ppid: int = 1,
    ticks: int = 0,
    reaped: int = 0,
    cmdline: str = ZYGOTE,
    session: str | None = SESSION,
    start: int = 500,
) -> None:
    folder = proc / str(pid)
    (folder / "task" / str(pid + 1)).mkdir(parents=True, exist_ok=True)
    (folder / "fd").mkdir(exist_ok=True)
    (folder / "stat").write_text(stat_line(pid, ppid, ticks, reaped, start))
    (folder / "task" / str(pid + 1) / "stat").write_text(stat_line(pid + 1, ppid, ticks))
    (folder / "cmdline").write_text(cmdline)
    link = folder / "fd" / "1"
    if session and not link.is_symlink():
        link.symlink_to(f"/x/logs/runner/runner-{session}-20261230-135030-629168.log")


class Box:
    """One runner stepped through relay passes five minutes apart."""

    def __init__(self, tmp_path: Path, **tools: relay.RunResult) -> None:
        self.proc = tmp_path / "proc"
        self.dumps = tmp_path / "dumps"
        self.tools = Tools(**tools)
        self.state: dict[str, Any] = {}
        self.ticks = 0
        self.kid_ticks = 0
        self.stamp = T0

    def step(
        self, core: float = 1.0, kids: float = 0.0, *, write: bool = True
    ) -> list[box_health.Spinner]:
        self.ticks += int(core * 300 * HZ)
        self.kid_ticks += int(kids * 300 * HZ)
        self.stamp += 300
        process(self.proc, 100, ticks=self.ticks)
        process(self.proc, 200, ppid=100, ticks=self.kid_ticks, cmdline="claude\0", session=None)
        found, self.state = box_health_spin.check(
            self.proc,
            self.state,
            stamp=self.stamp,
            pct=80,
            minutes=30,
            dump_dir=str(self.dumps) if write else "",
            runner=self.tools,
            ticks_per_s=HZ,
        )
        return found

    def run(self, passes: int, **kw: Any) -> list[box_health.Spinner]:
        found: list[box_health.Spinner] = []
        for _ in range(passes):
            found = self.step(**kw)
        return found


def test_a_runner_is_flagged_only_once_the_whole_window_was_sampled(tmp_path: Path) -> None:
    box = Box(tmp_path)
    # Six passes span 25 minutes: a young process, or one just under the window, is ignored.
    assert box.run(6) == []
    assert box.tools.calls == []
    [spin] = box.step()
    assert (spin.pid, spin.session_id, spin.minutes, spin.hot_tid) == (100, SESSION, 30, 101)
    [later] = box.step()
    assert later.minutes == 35


@pytest.mark.parametrize(("core", "kids"), [(0.79, 0.0), (0.0, 0.0), (1.0, 0.06), (1.0, 1.0)])
def test_a_quiet_runner_or_one_with_busy_children_is_not_flagged(
    tmp_path: Path, core: float, kids: float
) -> None:
    assert Box(tmp_path).run(9, core=core, kids=kids) == []


def test_a_child_that_was_waited_for_still_counts_as_busy(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    state: dict[str, Any] = {}
    for n in range(8):
        process(proc, 100, ticks=n * 300 * HZ, reaped=n * 100 * HZ)
        found, state = box_health_spin.check(
            proc,
            state,
            stamp=T0 + n * 300,
            pct=80,
            minutes=30,
            dump_dir="",
            runner=Tools(),
            ticks_per_s=HZ,
        )
        assert found == []


def test_a_reused_pid_starts_over_and_other_processes_are_ignored(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.run(7)
    process(box.proc, 300, ticks=10**9, cmdline="grep\0omnigent.runner._zygote-notes\0")
    assert [s.pid for s in box.step()] == [100]
    process(box.proc, 100, ticks=10**9, start=999)
    found, state = box_health_spin.check(
        box.proc,
        box.state,
        stamp=box.stamp + 300,
        pct=80,
        minutes=30,
        dump_dir="",
        runner=box.tools,
        ticks_per_s=HZ,
    )
    assert found == [] and list(state) == ["100:999"]


def test_a_runner_with_no_session_log_is_named_by_pid(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    process(proc, 100, session=None)
    assert box_health_spin.session_of(proc, 100) is None


def test_the_dump_holds_all_three_parts_and_is_private(tmp_path: Path) -> None:
    box = Box(tmp_path)
    [spin] = box.run(7)
    assert spin.dump and spin.dump.startswith(SESSION)
    path = box.dumps / spin.dump
    text = path.read_text()
    assert "top output" in text and "py-spy output" in text and "101" in text
    assert path.stat().st_mode & 0o777 == 0o600
    assert box.tools.calls == [
        ["top", "-H", "-b", "-n1", "-p", "100"],
        ["py-spy", "dump", "--nonblocking", "--pid", "100"],
    ]


@pytest.mark.parametrize(
    ("result", "words"),
    [
        (relay.RunResult(127), "not found or not runnable (exit 127)"),
        (relay.RunResult(1, "", "Permission Denied"), "Permission Denied"),
        (relay.RunResult(124), "timed out (exit 124)"),
    ],
)
def test_a_failing_py_spy_leaves_the_rest_of_the_dump(
    tmp_path: Path, result: relay.RunResult, words: str
) -> None:
    box = Box(tmp_path, pyspy=result)
    [spin] = box.run(7)
    assert spin.dump
    text = (box.dumps / spin.dump).read_text()
    assert words in text and "top output" in text and "threads by CPU time" in text


def test_tools_that_raise_or_run_out_of_time_never_raise(tmp_path: Path) -> None:
    class Broken:
        def run(self, argv: Sequence[str], timeout: float, env: Any = None) -> relay.RunResult:
            raise RuntimeError("boom")

    proc = tmp_path / "proc"
    process(proc, 100)
    when = datetime.fromtimestamp(T0, UTC)
    text, status = box_health_spin.dump_text(
        proc, 100, None, runner=Broken(), when=when, ticks_per_s=HZ, deadline=10, clock=lambda: 0
    )
    assert "failed to run: RuntimeError" in text and status is None
    late, _ = box_health_spin.dump_text(
        proc, 100, None, runner=Broken(), when=when, ticks_per_s=HZ, deadline=10, clock=lambda: 11
    )
    assert late.count("ran out of time") == 2


def test_one_dump_per_process_per_day(tmp_path: Path) -> None:
    box = Box(tmp_path)
    [first] = box.run(7)
    [again] = box.run(280)
    assert again.dump == first.dump and len(box.tools.calls) == 2
    box.run(8)
    assert len(box.tools.calls) == 4 and len(list(box.dumps.iterdir())) == 2


@pytest.mark.parametrize(
    ("status", "tries", "stacks"), [(0, 1, True), (1, 1, False), (124, 3, False)]
)
def test_only_a_timed_out_py_spy_is_tried_again_into_one_file(
    tmp_path: Path, status: int, tries: int, stacks: bool
) -> None:
    box = Box(tmp_path, pyspy=relay.RunResult(status))
    assert box.run(7)[0].retrying is (status == 124)
    [spin] = box.run(5)
    assert len(box.tools.calls) == 2 * tries and spin.stacks is stacks and not spin.retrying
    assert [p.name for p in box.dumps.iterdir()] == [spin.dump]


def test_a_dump_that_cannot_be_written_stops_after_three_tries(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.dumps.write_text("a file where the folder should be")
    [spin] = box.run(20)
    assert len(box.tools.calls) == 6 and spin.dump is None and not spin.retrying


def test_the_pass_stops_at_its_deadline_and_keeps_its_state(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.run(7)
    ticks = iter(range(0, 10_000, 4))
    found, state = box_health_spin.check(
        box.proc,
        box.state,
        stamp=box.stamp + 300,
        pct=80,
        minutes=30,
        dump_dir=str(box.dumps),
        runner=box.tools,
        ticks_per_s=HZ,
        clock=lambda: next(ticks),
    )
    assert found == [] and state == box.state


def test_an_unreadable_command_line_keeps_the_entry(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.run(7)
    (box.proc / "100" / "cmdline").write_text("")
    found, state = box_health_spin.check(
        box.proc,
        box.state,
        stamp=box.stamp + 300,
        pct=80,
        minutes=30,
        dump_dir=str(box.dumps),
        runner=box.tools,
        ticks_per_s=HZ,
    )
    assert found == [] and state == box.state
    box.stamp += 300
    assert box.step()[0].dump and len(box.tools.calls) == 2


def test_bad_saved_state_heals(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.run(2)
    box.state["100:500"] = {
        "samples": [None, [1], ["a", 1, 2, {}], [T0, 0, 0]],
        "dump": "../x.txt",
    }
    assert box.run(7)[0].dump


def test_the_hot_thread_is_the_busiest_in_the_window(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    state: dict[str, Any] = {}
    for n in range(8):
        process(proc, 100, ticks=n * 300 * HZ)
        for tid, ticks in ((101, 10**9), (150, n * 300 * HZ)):
            (proc / "100" / "task" / str(tid)).mkdir(exist_ok=True)
            (proc / "100" / "task" / str(tid) / "stat").write_text(stat_line(tid, 1, ticks))
        found, state = box_health_spin.check(
            proc,
            state,
            stamp=T0 + n * 300,
            pct=80,
            minutes=30,
            dump_dir="",
            runner=Tools(),
            ticks_per_s=HZ,
        )
    assert [s.hot_tid for s in found] == [150]


def test_another_users_process_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = Box(tmp_path)
    monkeypatch.setattr(box_health_spin.os, "getuid", lambda: -1)
    assert box.run(8) == [] and box.state == {}


def harness_passes(proc: Path, harness: Any) -> list[int]:
    """Eight passes of a spinning runner 100 while *harness(n)* lays out what is beside it."""
    state: dict[str, Any] = {}
    for n in range(8):
        process(proc, 100, ppid=50, ticks=n * 300 * HZ)
        harness(n)
        found, state = box_health_spin.check(
            proc,
            state,
            stamp=T0 + n * 300,
            pct=80,
            minutes=30,
            dump_dir="",
            runner=Tools(),
            ticks_per_s=HZ,
        )
    return [s.pid for s in found]


def test_a_harness_that_exited_stays_counted(tmp_path: Path) -> None:
    proc = tmp_path / "proc"

    def harness(n: int) -> None:
        if n <= 5:
            process(proc, 90, ppid=50, ticks=n * 150 * HZ, start=600)
        elif n == 6:
            shutil.rmtree(proc / "90")

    assert harness_passes(proc, harness) == []


def test_a_child_of_a_harness_is_counted_once(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    state: dict[str, Any] = {}
    process(proc, 100, ppid=50)
    process(proc, 90, ppid=50, ticks=7, start=600)
    process(proc, 91, ppid=90, ticks=5, start=700)
    _, state = box_health_spin.check(
        proc, state, stamp=T0, pct=80, minutes=30, dump_dir="", runner=Tools(), ticks_per_s=HZ
    )
    assert state["100:500"]["samples"][-1][2] == 12


def test_a_detector_failure_still_posts_the_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: Any, **kw: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(box_health_spin, "check", boom)
    roots = relay.Roots()
    roots.proc, roots.sys = tmp_path / "proc", tmp_path / "sys"
    roots.mounts = tmp_path / "mounts"
    roots.proc.mkdir()
    fast = relay.collect_fast(
        relay.settings_from_env({}, home=str(tmp_path)),
        runner=Tools(),
        roots=roots,
        state={},
        stamp=T0,
        sleep=lambda _s: None,
    )
    assert "runners" in relay.assemble(fast, None).failed


def test_a_second_spinner_waits_until_there_is_time_for_both_tools(tmp_path: Path) -> None:
    proc, dumps = tmp_path / "proc", tmp_path / "dumps"
    now = [0.0]

    class Slow(Tools):
        def run(self, argv: Sequence[str], timeout: float, env: Any = None) -> relay.RunResult:
            now[0] += 3
            return super().run(argv, timeout, env)

    state: dict[str, Any] = {}
    for n in range(8):
        for pid in (100, 200):
            process(proc, pid, ticks=n * 300 * HZ, session=f"s{pid}")
        found, state = box_health_spin.check(
            proc,
            state,
            stamp=T0 + n * 300,
            pct=80,
            minutes=30,
            dump_dir=str(dumps),
            runner=Slow(),
            ticks_per_s=HZ,
            clock=lambda: now[0],
        )
        if n == 6:
            assert [bool(s.dump) for s in found] == [True, False]
    assert [bool(s.dump) for s in found] == [True, True]


def test_a_harness_forked_beside_a_runner_counts_as_its_child(tmp_path: Path) -> None:
    proc = tmp_path / "proc"

    def flagged(runner: float, harness: float) -> list[int]:
        state: dict[str, Any] = {}
        for n in range(8):
            process(proc, 100, ppid=50, ticks=int(n * 300 * HZ * runner), start=500)
            process(proc, 90, ppid=50, ticks=int(n * 300 * HZ * harness), start=600)
            found, state = box_health_spin.check(
                proc,
                state,
                stamp=T0 + n * 300,
                pct=80,
                minutes=30,
                dump_dir="",
                runner=Tools(),
                ticks_per_s=HZ,
            )
        return [s.pid for s in found]

    assert flagged(1.0, 0.5) == []
    assert flagged(1.0, 0.0) == [100]
    assert flagged(0.0, 1.0) == [90]


def test_the_line_says_when_the_stack_is_still_coming() -> None:
    pending = box_health.Spinner(pid=7, minutes=31, dump="b.txt", retrying=True)
    assert "has no stack yet, retrying" in view_of(post(pending)).needs[0].detail


def test_a_dry_run_writes_no_dump(tmp_path: Path) -> None:
    box = Box(tmp_path)
    [spin] = box.run(7, write=False)
    assert spin.dump is None and box.tools.calls == [] and not box.dumps.exists()


def test_dumps_older_than_fourteen_days_go_and_nothing_else(tmp_path: Path) -> None:
    old = T0 - 15 * 86400
    names = {
        f"{SESSION}-20261201T000000Z.txt": old,
        "pid7-20261201T000000Z-7.txt": old,
        f"{SESSION}-20261229T000000Z.txt": T0 - 86400,
        "notes.txt": old,
    }
    for name, mtime in names.items():
        (tmp_path / name).write_text("x")
        os.utime(tmp_path / name, (mtime, mtime))
    box_health_spin.prune_dumps(tmp_path, T0)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [f"{SESSION}-20261229T000000Z.txt", "notes.txt"]
    )


def post(*spinners: box_health.Spinner) -> box_health.BoxHealthPost:
    return box_health.BoxHealthPost(
        read_at=datetime.fromtimestamp(T0, UTC), spinners=list(spinners)
    )


def view_of(body: box_health.BoxHealthPost) -> box_health.BoxHealthView:
    stored = box_health.Stored(received_at=body.read_at, reading=body, history=[])
    return box_health.view(stored, body.read_at, box_health.config({}))


def test_each_spinner_is_one_amber_needs_you_line() -> None:
    view = view_of(
        post(
            box_health.Spinner(
                pid=100, session_id=SESSION, minutes=42, hot_tid=101, dump="a-1.txt", stacks=True
            ),
            box_health.Spinner(pid=300, minutes=31),
        )
    )
    first, second = [n for n in view.needs if n.key.startswith("heat:runner-spin:")]
    assert (first.key, first.area, first.tone) == ("heat:runner-spin:100", "heat", "amber")
    assert first.text == f"Runner for session {SESSION} is spinning"
    assert "42 minutes with idle children" in first.detail
    assert "~/.omnigent/spin-dumps/a-1.txt" in first.detail
    assert "Nothing was killed." in first.detail
    assert second.text == "Runner for pid 300 is spinning"
    assert "No dump was written." in second.detail
    bare = view_of(post(box_health.Spinner(pid=7, minutes=31, dump="b.txt")))
    assert "has no Python stack" in bare.needs[0].detail
    assert next(a for a in view.areas if a.id == "heat").tone == "amber"


def test_a_post_without_spinners_still_validates() -> None:
    old = post().model_dump(mode="json")
    del old["spinners"]
    assert box_health.BoxHealthPost.model_validate(old).spinners == []
    assert not [n for n in view_of(post()).needs if n.key.startswith("heat:runner-spin")]


def test_the_settings_are_range_checked(tmp_path: Path) -> None:
    good = relay.settings_from_env(
        {
            "AE_BOX_HEALTH_RUNNER_SPIN_PCT": "50",
            "AE_BOX_HEALTH_RUNNER_SPIN_MINUTES": "10",
        },
        home=str(tmp_path),
    )
    assert (good.spin_pct, good.spin_minutes) == (50, 10)
    assert good.spin_dump_dir == str(tmp_path / ".omnigent" / "spin-dumps")
    bad = relay.settings_from_env(
        {
            "AE_BOX_HEALTH_RUNNER_SPIN_PCT": "500",
            "AE_BOX_HEALTH_RUNNER_SPIN_MINUTES": "no",
        },
        home=str(tmp_path),
    )
    assert (bad.spin_pct, bad.spin_minutes) == (80, 30)


def test_the_relay_posts_spinners_and_keeps_its_counters(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    settings = relay.settings_from_env(
        {
            "AE_BOX_HEALTH_STATE_FILE": str(tmp_path / "state.json"),
            "AE_BOX_HEALTH_RUNNER_SPIN_MINUTES": "5",
        },
        home=str(tmp_path),
    )
    roots = relay.Roots()
    roots.proc, roots.sys = proc, tmp_path / "sys"
    roots.mounts = tmp_path / "mounts"
    hz = os.sysconf("SC_CLK_TCK")
    state: dict[str, Any] = {}
    for n in range(2):
        process(proc, 100, ticks=n * 300 * hz)
        fast = relay.collect_fast(
            settings,
            runner=Tools(),
            roots=roots,
            state=state,
            stamp=T0 + n * 300,
            sleep=lambda _s: None,
        )
        state = relay.new_state_of(fast, None, {}, state)
    assert [s.pid for s in relay.assemble(fast, None).spinners] == [100]
    assert state["spin"]["100:500"]["dump"] == fast.spinners[0].dump
