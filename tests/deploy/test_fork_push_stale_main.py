"""scripts/fork-push.sh refuses a stale branch (issue 527, 2026-12-14).

https://github.com/analyticendeavors/omnigent-ae/issues/527: a fork topic branch pushed after main
gained patches opens a CONFLICTING PR, and GitHub runs no CI on it. The script compares
AE_BRANCH_SHA in upstream.lock at the outer repo's origin/main with the values at
the merge base. The fixture is a throwaway outer repo with a real submodule; every remote is a
local bare repository under tmp_path, so nothing leaves the machine.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "fork-push.sh"
ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "AE_LEAK_ALLOW_NO_DENYLIST": "1",
}


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "protocol.file.allow=always", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=ENV,
        check=True,
    )
    return proc.stdout.strip()


def lock(count: int) -> str:
    return f"AE_BRANCH_SHA={'a' * 39}{count % 10}\n"


def fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Return (outer checkout, its upstream/ submodule, the outer repo's bare origin)."""
    fork = tmp_path / "fork.git"
    outer_origin = tmp_path / "outer.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(fork))
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(outer_origin))
    seed = tmp_path / "seed"
    git(tmp_path, "init", "-q", "-b", "main", str(seed))
    (seed / "a.txt").write_text("x\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(seed, "push", "-q", str(fork), "main")
    outer = tmp_path / "outer"
    git(tmp_path, "init", "-q", "-b", "main", str(outer))
    (outer / "upstream.lock").write_text(lock(1))
    git(outer, "add", "-A")
    git(outer, "commit", "-q", "-m", "base")
    git(outer, "submodule", "add", "-q", str(fork), "upstream")
    git(outer, "commit", "-q", "-m", "submodule")
    git(outer, "remote", "add", "origin", str(outer_origin))
    git(outer, "push", "-q", "origin", "main")
    return outer, outer / "upstream", outer_origin


def move_main(tmp_path: Path, outer_origin: Path, count: int) -> None:
    """Another PR lands on main: the lock moves, the branch under test does not know."""
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(outer_origin), str(other))
    (other / "upstream.lock").write_text(lock(count))
    git(other, "commit", "-q", "-am", "another patch")
    git(other, "push", "-q", "origin", "main")


def topic(outer: Path, upstream: Path) -> None:
    git(outer, "switch", "-q", "-c", "topic")
    git(upstream, "switch", "-q", "-c", "ae/topic")
    (upstream / "b.txt").write_text("y\n")
    git(upstream, "add", "-A")
    git(upstream, "commit", "-q", "-m", "[ae-patch] topic")


def run(upstream: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT), "ae/topic", *extra],
        cwd=upstream,
        capture_output=True,
        text=True,
        env=ENV,
        check=False,
    )


def pushed(tmp_path: Path) -> str:
    return git(tmp_path / "fork.git", "branch", "--list", "ae/topic")


def test_a_branch_on_the_current_base_pushes(tmp_path: Path) -> None:
    outer, upstream, _ = fixture(tmp_path)
    topic(outer, upstream)
    proc = run(upstream)
    assert proc.returncode == 0, proc.stderr
    assert "ae/topic" in pushed(tmp_path)


def test_main_moving_without_a_lock_change_is_not_stale(tmp_path: Path) -> None:
    outer, upstream, origin = fixture(tmp_path)
    topic(outer, upstream)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(origin), str(other))
    (other / "notes.txt").write_text("docs\n")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "docs only")
    git(other, "push", "-q", "origin", "main")
    assert run(upstream).returncode == 0


def test_a_stale_branch_is_refused_with_the_rebuild_steps(tmp_path: Path) -> None:
    outer, upstream, origin = fixture(tmp_path)
    topic(outer, upstream)
    move_main(tmp_path, origin, 2)
    proc = run(upstream)
    assert proc.returncode == 1
    assert "AE_BRANCH_SHA:" in proc.stderr and "at the branch base" in proc.stderr
    assert "PATCH_COUNT" not in proc.stderr
    assert "cherry-pick" in proc.stderr.lower() and "just patches-export" in proc.stderr
    assert "--allow-stale-main" in proc.stderr
    assert pushed(tmp_path) == "", "nothing reached the fork"


def test_the_override_warns_and_pushes(tmp_path: Path) -> None:
    outer, upstream, origin = fixture(tmp_path)
    topic(outer, upstream)
    move_main(tmp_path, origin, 2)
    proc = run(upstream, "--allow-stale-main")
    assert proc.returncode == 0, proc.stderr
    assert "WARNING" in proc.stderr and "AE_BRANCH_SHA" in proc.stderr
    assert "ae/topic" in pushed(tmp_path)
