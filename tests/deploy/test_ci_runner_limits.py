"""deploy/ci-runner/install.sh: --limits sets CI's share of the box and nothing else, and
registering needs --repo."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "ci-runner" / "install.sh"


def _limits(tmp_path: Path, cores: int, **stub: str) -> tuple[int, Path, Path, list[str]]:
    """Run --limits as a pretend root: exit code, slice file, hand-set folder, systemctl calls."""
    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls = tmp_path / "calls"
    for name, body in {
        "id": "echo 0",
        "nproc": f"echo {cores}",
        "systemctl": f'echo "$@" >> {calls}',
        **stub,
    }.items():
        (stubs / name).write_text(f"#!/bin/sh\n{body}\n")
        (stubs / name).chmod(0o755)
    systemd = tmp_path / "systemd"
    (systemd / "system").mkdir(parents=True)
    slice_file = systemd / "system" / "ghrunner.slice"
    slice_file.write_text("old\n")
    by_hand = systemd / "system.control" / "ghrunner.slice.d"
    by_hand.mkdir(parents=True)
    (by_hand / "50-CPUQuota.conf").write_text("[Slice]\nCPUQuota=100%\n")
    env = {
        **os.environ,
        "PATH": f"{stubs}:{os.environ['PATH']}",
        "AE_SYSTEMD_DIR": str(systemd),
        "TMPDIR": str(tmp_path),
    }
    done = subprocess.run(["bash", str(SCRIPT), "--limits"], env=env, timeout=30)
    log = calls.read_text().splitlines() if calls.exists() else []
    return done.returncode, slice_file, by_hand, log


def test_ceiling_is_three_quarters_of_the_cores(tmp_path: Path) -> None:
    code, unit, by_hand, _ = _limits(tmp_path, cores=32)
    assert code == 0
    lines = unit.read_text().splitlines()
    assert {"CPUQuota=2400%", "CPUWeight=30", "MemoryMax=32G"} <= set(lines)
    assert unit.stat().st_mode & 0o777 == 0o644
    assert not by_hand.exists(), "a value set by hand would win over the slice file"
    assert [p.name for p in unit.parent.iterdir()] == ["ghrunner.slice"]


def test_limits_never_restart_a_runner(tmp_path: Path) -> None:
    _, _, _, calls = _limits(tmp_path, cores=8)
    assert [c.split()[0] for c in calls] == ["daemon-reload", "show"]


def test_a_failed_write_keeps_the_old_limits(tmp_path: Path) -> None:
    """Dropping the hand-set weight first would leave CI at systemd's default of 100."""
    code, unit, by_hand, calls = _limits(tmp_path, cores=32, mv="exit 1")
    assert code != 0
    assert unit.read_text() == "old\n"
    assert by_hand.exists()
    assert calls == []


def _install(
    tmp_path: Path, *args: str, stubs: dict[str, str] | None = None, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the installer as a pretend root; every case here stops before it changes the box.

    ``useradd`` is stubbed to leave a mark, so a case that reached the install would show.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {
        # Root for `id -u`; every other `id` call (`id ghrunner`) fails, so a run that got
        # past the checks would call useradd, which leaves the mark.
        "id": '[ "$1" = -u ] && echo 0 || exit 1',
        "useradd": f"touch {tmp_path / 'reached-install'}; exit 1",
        **(stubs or {}),
    }.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "AE_SYSTEMD_DIR": str(tmp_path / "systemd"),
        "TMPDIR": str(tmp_path),
    }
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        cwd=cwd,
    )


def test_a_token_without_a_repo_is_refused(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("not-a-token\n")
    done = _install(tmp_path, str(token))
    assert done.returncode == 1
    assert "add --repo <owner>/<name>" in done.stderr
    assert not token.exists(), "a registration token must not be left behind"


@pytest.mark.parametrize(
    "value", ["", "name-only", "a/b/c", "https://github.com/a/b", "a/b c", "a/b\n"]
)
def test_a_malformed_repo_is_refused(tmp_path: Path, value: str) -> None:
    done = _install(tmp_path, "--repo", value)
    assert done.returncode == 1
    assert "--repo needs <owner>/<name>" in done.stderr


TOKEN_WORD = "AABBCCDDEEFFGGHHIIJJKKLLMM1"


@pytest.mark.parametrize(
    ("args", "diagnostic"),
    [
        (["{token}", "--repo", "badvalue"], "--repo needs <owner>/<name>"),
        (["--repo", "badvalue", "{token}"], "--repo needs <owner>/<name>"),
        (["--repo", "{token}"], "--repo needs <owner>/<name>"),
        (["--reop", "{other}", "{token}"], "unknown option --reop"),
        (["-r", "o/n", "{token}"], "unknown option -r"),
        (["--repo", "o/n", "--name", "box", "{token}"], "unknown option --name"),
        (["--repo", "o/n", "{token}", "--bogus"], "unknown option --bogus"),
        (["--env-file", "{other}", "--repo", "o/n", "{token}"], "unknown option --env-file"),
        (["--repo", "o/n", "{token}", "{other}"], "more than one token file"),
        (["--limits", "{token}"], "--limits goes alone"),
        (["--repo", "./token"], "--repo needs <owner>/<name>"),
        (["--bogus", "{words}", "{token}"], "unknown option --bogus"),
    ],
)
def test_a_refused_argument_deletes_the_token_and_nothing_else(
    tmp_path: Path, args: list[str], diagnostic: str
) -> None:
    """Since 2026-12-29 a bad argument is reported after the cleanup trap is set.

    It then deletes only what looks like a registration token, so a mistyped option never
    makes root delete the file named after it (a script, an env file).
    """
    token = tmp_path / "token"
    token.write_text(TOKEN_WORD + "\n")
    other = tmp_path / "other.sh"
    other.write_text("#!/bin/sh\necho keep me\n")
    words = tmp_path / "words"
    words.write_text("restart the web server then reload\n")
    done = _install(
        tmp_path, *(a.format(token=token, other=other, words=words) for a in args), cwd=tmp_path
    )
    assert done.returncode == 1
    assert diagnostic in done.stderr
    assert not token.exists(), "a registration token must not be left behind"
    assert other.exists() and words.exists(), "a file that is not a token is never deleted"
    assert not (tmp_path / "reached-install").exists()


def test_a_failed_temp_folder_still_deletes_the_token(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text(TOKEN_WORD + "\n")
    done = _install(tmp_path, "--repo", "o/n", str(token), stubs={"mktemp": "exit 1"})
    assert done.returncode != 0
    assert not token.exists()
    assert not (tmp_path / "reached-install").exists()


@pytest.mark.parametrize("repo_first", [True, False])
def test_the_repo_option_goes_before_or_after_the_token_file(
    tmp_path: Path, repo_first: bool
) -> None:
    """A missing token file stops the run right after the options are read."""
    repo = ["--repo", "some-owner/some.repo"]
    token = [str(tmp_path / "absent")]
    done = _install(tmp_path, *(repo + token if repo_first else token + repo))
    assert done.returncode == 1
    assert "token file" in done.stderr and "not found" in done.stderr
