"""deploy/ci-runner/stall-watchdog.sh restarts only a runner whose worker lost its step.

Added 2026-12-11, when box runner workers kept waiting on step processes that had
already exited. The script reads /proc and the runner cgroups; here both are fake
trees under tmp_path, and systemctl is a stub that records its arguments.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "ci-runner" / "stall-watchdog.sh"
INSTALLER = ROOT / "deploy" / "ci-runner" / "install-stall-watchdog.sh"
# Pids near the default pid_max, so ps in the capture step finds nothing real.
WORKER = 4194001
OTHER_WORKER = 4194002
CHILD = 4194010


class Box:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.proc = root / "proc"
        self.slice = root / "slice"
        self.state = root / "state"
        self.logs = root / "logs"
        self.home = root / "home"
        self.calls = root / "systemctl-calls"
        self.systemctl = root / "systemctl"
        self.systemctl.write_text(f'#!/bin/sh\necho "$@" >> {self.calls}\n')
        self.systemctl.chmod(0o755)

    def process(self, runner: int, pid: int, comm: str, ppid: int, ticks: int = 0) -> None:
        d = self.proc / str(pid)
        d.mkdir(parents=True, exist_ok=True)
        (d / "comm").write_text(comm + "\n")
        self.spin(pid, ticks, comm=comm, ppid=ppid)
        unit = self.slice / f"ghrunner@{runner}.service"
        unit.mkdir(parents=True, exist_ok=True)
        with (unit / "cgroup.procs").open("a") as f:
            f.write(f"{pid}\n")

    def spin(self, pid: int, ticks: int, *, comm: str = "Runner.Worker", ppid: int = 1) -> None:
        """Set the process's user CPU time (clock ticks; the tests use 100 a second)."""
        rest = f"S {ppid} {pid} {pid} 0 -1 4194560 0 0 0 0 {ticks} 0 0 0"
        (self.proc / str(pid) / "stat").write_text(f"{pid} ({comm}) {rest}\n")

    def stall(
        self, *workers: int, read_as: str = "", **env: str
    ) -> subprocess.CompletedProcess[str]:
        """Two checks 300 s apart, each worker spinning a full core in between."""
        self.run(1000, **env)
        for pid in workers:
            self.spin(pid, 300 * 100)
        return self.run(1300, STALL_READ_AS=read_as, **env)

    def worker_log(self, runner: int, text: str) -> None:
        d = self.home / f"runner-{runner}" / "_diag"
        d.mkdir(parents=True, exist_ok=True)
        (d / "Worker_20261211-184811-utc.log").write_text(text)

    def run(self, now: int, **env: str) -> subprocess.CompletedProcess[str]:
        full = {
            **os.environ,
            "STALL_PROC_ROOT": str(self.proc),
            "STALL_CGROUP_ROOT": str(self.slice),
            "STALL_STATE_DIR": str(self.state),
            "STALL_LOG_DIR": str(self.logs),
            "STALL_RUNNER_HOME": str(self.home),
            "STALL_SYSTEMCTL": str(self.systemctl),
            "STALL_NOW": str(now),
            "STALL_CLK_TCK": "100",
            # Tests run unprivileged; on the box the read runs as the runner user.
            "STALL_READ_AS": "",
            **env,
        }
        return subprocess.run(
            ["bash", str(SCRIPT)], env=full, capture_output=True, text=True, check=True
        )

    def restarts(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


def test_a_worker_with_a_child_is_left_alone(box: Box) -> None:
    box.process(2, WORKER, "Runner.Worker", 1)
    box.process(2, CHILD, "bash", WORKER)
    box.run(1000)
    box.run(2000)
    assert box.restarts() == []
    assert not (box.state / "runner-2").exists()


def test_a_childless_worker_is_restarted_only_after_the_grace(box: Box) -> None:
    box.process(2, WORKER, "Runner.Worker", 1)
    box.run(1000)
    assert (box.state / "runner-2").read_text().split() == [str(WORKER), "1000", "0"]
    box.spin(WORKER, 200 * 100)
    box.run(1200)
    assert box.restarts() == []
    box.spin(WORKER, 300 * 100)
    out = box.run(1300)
    assert box.restarts() == ["restart ghrunner@2.service"]
    assert "no child process for 300 s at 100% of a core" in out.stdout
    assert not (box.state / "runner-2").exists()


def test_a_child_seen_in_between_resets_the_clock(box: Box) -> None:
    box.process(3, WORKER, "Runner.Worker", 1)
    box.run(1000)
    box.process(3, CHILD, "bash", WORKER)
    box.run(1200)
    assert not (box.state / "runner-3").exists()
    assert box.restarts() == []


def test_a_new_worker_pid_starts_a_new_clock(box: Box) -> None:
    box.process(1, WORKER, "Runner.Worker", 1)
    box.run(1000)
    (box.slice / "ghrunner@1.service" / "cgroup.procs").write_text("")
    box.process(1, OTHER_WORKER, "Runner.Worker", 1)
    box.run(2000)
    assert box.restarts() == []
    assert (box.state / "runner-1").read_text().split() == [str(OTHER_WORKER), "2000", "0"]


def test_the_evidence_keeps_the_log_tail_without_token_lines(box: Box) -> None:
    box.process(4, WORKER, "Runner.Worker", 1)
    box.worker_log(
        4,
        "[INFO HostContext] Well known directory 'Bin': '/x'\n"
        "[INFO ProcessInvokerWrapper] STDOUT/STDERR stream read finished.\n"
        "[INFO JobServer] Bearer abc set for the token refresh\n",
    )
    box.stall(WORKER)
    (folder,) = box.logs.iterdir()
    assert folder.name.endswith("-runner-4")
    tail = (folder / "worker-log-tail.txt").read_text()
    assert "stream read finished" in tail
    assert "Well known directory" not in tail
    assert "Bearer" not in tail and "token" not in tail.lower()


def test_restart_off_saves_evidence_and_restarts_nothing(box: Box) -> None:
    box.process(5, WORKER, "Runner.Worker", 1)
    out = box.stall(WORKER, STALL_RESTART="0")
    assert box.restarts() == []
    assert "not restarting" in out.stdout
    assert len(list(box.logs.iterdir())) == 1


def test_a_command_name_with_spaces_and_parentheses_still_counts_as_a_child(box: Box) -> None:
    box.process(2, WORKER, "Runner.Worker", 1)
    box.process(2, CHILD, "x", WORKER)
    (box.proc / str(CHILD) / "stat").write_text(f"{CHILD} (odd ) name) S {WORKER} 1 1 0\n")
    box.run(1000)
    assert not (box.state / "runner-2").exists()


def test_no_runner_units_is_a_quiet_no_op(box: Box) -> None:
    out = box.run(1000)
    assert out.stdout == "" and box.restarts() == []


def test_a_symlinked_worker_log_is_not_followed(box: Box) -> None:
    secret = box.root / "root-only-key"
    secret.write_text("-----BEGIN KEY----- abc\n")
    box.process(2, WORKER, "Runner.Worker", 1)
    box.worker_log(2, "[INFO Worker] real line\n")
    link = box.home / "runner-2" / "_diag" / "Worker_99999999-000000-utc.log"
    link.symlink_to(secret)
    os.utime(link, (2_000_000_000, 2_000_000_000), follow_symlinks=False)
    box.stall(WORKER)
    (folder,) = box.logs.iterdir()
    assert "BEGIN KEY" not in (folder / "worker-log-tail.txt").read_text()
    assert box.restarts() == ["restart ghrunner@2.service"]


def test_a_fifo_worker_log_does_not_hang_the_run(box: Box) -> None:
    box.process(3, WORKER, "Runner.Worker", 1)
    d = box.home / "runner-3" / "_diag"
    d.mkdir(parents=True)
    os.mkfifo(d / "Worker_99999999-000000-utc.log")
    box.stall(WORKER)
    assert box.restarts() == ["restart ghrunner@3.service"]


def test_a_damaged_state_file_starts_over_and_later_runners_are_still_checked(box: Box) -> None:
    box.process(1, WORKER, "Runner.Worker", 1)
    box.process(2, OTHER_WORKER, "Runner.Worker", 1)
    box.state.mkdir()
    (box.state / "runner-1").write_text(f"{WORKER} \n")
    (box.state / "runner-2").write_text(f"{OTHER_WORKER} 1000 0\n")
    box.spin(OTHER_WORKER, 300 * 100)
    box.run(1300)
    assert (box.state / "runner-1").read_text().split() == [str(WORKER), "1300", "0"]
    assert box.restarts() == ["restart ghrunner@2.service"]


def test_a_failed_restart_does_not_stop_the_other_runners(box: Box) -> None:
    box.systemctl.write_text(f'#!/bin/sh\necho "$@" >> {box.calls}\nexit 1\n')
    box.process(1, WORKER, "Runner.Worker", 1)
    box.process(2, OTHER_WORKER, "Runner.Worker", 1)
    box.stall(WORKER, OTHER_WORKER)
    assert box.restarts() == ["restart ghrunner@1.service", "restart ghrunner@2.service"]


def test_an_idle_childless_worker_is_not_restarted(box: Box) -> None:
    """A download retry waits without a child but without spinning."""
    box.process(2, WORKER, "Runner.Worker", 1)
    box.run(1000)
    box.spin(WORKER, 300 * 100 // 10)  # 10% of a core, under the 20% bar
    box.run(1300)
    assert box.restarts() == []
    assert (box.state / "runner-2").read_text().split() == [str(WORKER), "1300", "3000"]


def test_a_worker_that_starts_a_child_during_the_capture_is_not_restarted(box: Box) -> None:
    # The log read runs through STALL_READ_AS; here that hook adds a child first.
    hook = box.root / "add-child.sh"
    child = box.proc / str(CHILD)
    procs = box.slice / "ghrunner@2.service" / "cgroup.procs"
    hook.write_text(
        "#!/bin/sh\n"
        f"mkdir -p {child}\n"
        f"echo 'bash' > {child}/comm\n"
        f"echo '{CHILD} (bash) S {WORKER} 1 1 0' > {child}/stat\n"
        f"echo {CHILD} >> {procs}\n"
        'exec "$@"\n'
    )
    hook.chmod(0o755)
    box.process(2, WORKER, "Runner.Worker", 1)
    out = box.stall(WORKER, read_as=str(hook))
    assert box.restarts() == []
    assert "started a child or exited during the capture" in out.stdout


@pytest.mark.parametrize("script", [SCRIPT, INSTALLER], ids=lambda p: p.name)
def test_the_scripts_are_shellcheck_clean(script: Path) -> None:
    if shutil.which("shellcheck") is None:
        warnings.warn("shellcheck is not installed here; CI installs it.", stacklevel=2)
        return
    result = subprocess.run(
        ["shellcheck", str(script)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout
