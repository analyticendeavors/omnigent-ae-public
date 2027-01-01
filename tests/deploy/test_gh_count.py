"""deploy/gh-count: the wrapper that counts gh commands, and its install (2026-12-23).

The rule under test is that gh behaves as if the wrapper were not there, whatever happens to the
counting. The real gh is never run: each test has a stand-in in its own folder, and HOME is a
temporary one.
"""

from __future__ import annotations

import os
import pty
import resource
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "deploy" / "gh-count"
SECRET = "ghp_madeUpSecretForThisTest"
CHAT = "conv_0123456789abcdef"


class Box:
    """A made-up home: node/bin holds a link to the program in bin, as on the box."""

    def __init__(self, root: Path) -> None:
        self.home = root / "home"
        self.links = self.home / ".local/node/bin"
        self.bin = self.home / ".local/bin"
        self.calls = self.home / ".omnigent-ae-auto-update/gh-calls"
        self.kept = self.home / ".local/share/ae-gh-count"
        for folder in (self.links, self.bin):
            folder.mkdir(parents=True)
        self.gh = self.links / "gh"
        self.real = self.bin / "gh"
        self.stand_in('for a in "$@"; do printf "[%s]" "$a"; done; exit "${RC:-0}"')
        self.gh.symlink_to(self.real)

    def stand_in(self, body: str) -> None:
        self.real.write_text(f"#!/bin/sh\n{body}\n")
        self.real.chmod(0o755)

    @property
    def env(self) -> dict[str, str]:
        return {
            "HOME": str(self.home),
            "PATH": f"{self.links}:{self.bin}:/usr/bin:/bin",
            "OMNIGENT_RUNNER_PRIMARY_SESSION_ID": CHAT,
        }

    def install(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        look = {"AE_GH_COUNT_PATH": f"{self.links}:{self.bin}"}
        return subprocess.run(
            [str(FOLDER / "install.sh"), *args],
            env=self.env | look | env,
            capture_output=True,
            text=True,
            check=False,
        )

    def run(self, *args: str, given: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["gh", *args],
            env=self.env | env,
            input=given,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def start(self, *args: str) -> subprocess.Popen[str]:
        """The wrapper with a stand-in that says ``ready`` first; returns once it did."""
        found = subprocess.Popen(
            [str(self.gh), *args],
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            text=True,
        )
        assert found.stdout is not None
        assert found.stdout.readline() == "ready\n"
        return found

    def lines(self) -> list[list[str]]:
        files = sorted(self.calls.iterdir()) if self.calls.is_dir() else []
        return [line.split("\t") for f in files for line in f.read_text().splitlines()]


@pytest.fixture
def box(tmp_path: Path) -> Box:
    made = Box(tmp_path)
    done = made.install()
    assert done.returncode == 0, done.stderr
    assert not made.gh.is_symlink()
    return made


def test_a_command_runs_as_before_and_leaves_one_line_without_its_arguments(box: Box) -> None:
    got = box.run("pr", "view", "7", "-R", "contoso/web", "", "two  words", f"--x={SECRET}")
    assert got.stdout == f"[pr][view][7][-R][contoso/web][][two  words][--x={SECRET}]"
    assert (got.returncode, got.stderr) == (0, "")
    ((at, chat, kind),) = box.lines()
    assert abs(int(at) - time.time()) < 60
    assert (chat, kind) == (CHAT, "pr view")
    (file,) = box.calls.iterdir()
    assert file.stat().st_mode & 0o777 == 0o600
    for text in (SECRET, "contoso", "words"):
        assert text not in file.read_text()


@pytest.mark.parametrize(
    ("args", "kind"),
    [
        (["pr", "checks", "7", "--watch"], "pr checks"),
        (["pr", "--repo", "contoso/web", "view"], "pr view"),
        (["pr", "merge", "7"], "pr other"),
        (["issue", "list"], "issue"),
        (["api", "repos/contoso/web/pulls"], "api rest"),
        (["api", "graphql", "-f", "query=x"], "api graphql"),
        (["api", "-X", "POST", "/graphql"], "api graphql"),
        (["co", "7"], "pr other"),
        (["repo", "view", "contoso/web"], "other graphql"),
        (["repo", "list", "contoso"], "other graphql"),
        (["repo", "edit"], "other"),
        (["project", "item-list", "1"], "other graphql"),
        (["label", "list"], "other graphql"),
        (["label", "create", "x"], "other"),
        (["status"], "other graphql"),
        (["release", "list"], "other graphql"),
        (["release", "create", "v1"], "other"),
        (["search", "prs", "x"], "other graphql"),
        (["search", "code", "x"], "local"),
        (["run", "list"], "other"),
        (["workflow", "view", "1"], "other"),
        (["auth", "status"], "other"),
        (["pr", "view", "--help"], "local"),
        (["$(touch no)`x`", "*", "a\nb"], "other"),
        ([SECRET], "other"),
        (["auth", "token"], "local"),
        (["--version"], "local"),
        ([], "local"),
    ],
)
def test_the_kind_is_one_of_the_words_the_server_reads(
    box: Box, args: list[str], kind: str
) -> None:
    box.run(*args)
    assert [line[2] for line in box.lines()] == [kind]
    reader = (ROOT / "packages/ae_omni_policies/src/ae_omni_policies/gh_calls.py").read_text()
    assert f'"{kind}"' in reader


def test_exit_code_input_output_and_environment_pass_through(box: Box) -> None:
    box.stand_in('cat; echo told >&2; env >"$HOME/env"; exit 4')
    typed = "line\n" * 50_000
    got = box.run("api", "x", given=typed)
    assert (got.returncode, got.stdout, got.stderr) == (4, typed, "told\n")
    seen = {line.partition("=")[0] for line in (box.home / "env").read_text().splitlines()}
    assert seen - {"PWD", "OLDPWD", "SHLVL", "_"} == set(box.env)


def test_strange_arguments_arrive_as_they_were(box: Box) -> None:
    strange = [
        "pr",
        "a  b",
        "",
        "'q\"",
        "one\ntwo\n",
        "$(touch no)",
        "`x`",
        "*",
        "\\n",
        "-R",
        "%s",
    ]
    got = box.run(*strange)
    assert got.stdout == "".join(f"[{arg}]" for arg in strange)
    assert [line[2] for line in box.lines()] == ["pr other"]


@pytest.mark.parametrize(
    ("runner", "terminal", "chat"),
    [
        ("conv_parent", "conv_own", "conv_own"),  # the terminal's is the more exact one
        ("conv_parent", "", "conv_parent"),
        ("", "conv_own", "conv_own"),
        ("conv_parent", "not an\tid", "conv_parent"),
        ("x" * 65, "", "-"),
        ("a\nb", "", "-"),
        ("", "", "-"),
    ],
)
def test_whose_command_it_was(box: Box, runner: str, terminal: str, chat: str) -> None:
    box.run(
        "pr",
        "view",
        OMNIGENT_RUNNER_PRIMARY_SESSION_ID=runner,
        OMNIGENT_TERMINAL_LAUNCH_SESSION_ID=terminal,
    )
    assert [line[1] for line in box.lines()] == [chat]


def test_the_wrapper_is_gh_once_the_line_is_written(box: Box) -> None:
    """No process stays between the caller and gh, so there is no signal or exit code to pass on
    and nothing of it left when gh is killed."""
    box.stand_in("echo ready; echo $$; exec sleep 60")
    running = box.start("pr", "checks")
    assert running.stdout is not None
    assert int(running.stdout.readline()) == running.pid
    assert len(box.lines()) == 1
    running.kill()
    running.communicate(timeout=10)
    assert running.returncode == -signal.SIGKILL


@pytest.mark.parametrize("name", ["TERM", "INT", "HUP"])
def test_a_signal_reaches_gh_once_and_its_end_is_the_wrappers(box: Box, name: str) -> None:
    box.stand_in(f"trap 'echo got; exit 9' {name}\necho ready\nwhile :; do sleep 0.05; done")
    running = box.start("pr", "checks")
    running.send_signal(getattr(signal, f"SIG{name}"))
    out, _ = running.communicate(timeout=30)
    assert (out, running.returncode) == ("got\n", 9)


def test_a_key_press_at_the_terminal_reaches_gh_once(box: Box) -> None:
    box.stand_in(
        "[ -t 0 ] && [ -t 1 ] || exit 3\n"
        "trap 'n=$((n+1))' INT\nn=0\necho ready\n"
        'i=0; while [ $i -lt 20 ]; do sleep 0.05; i=$((i+1)); done\necho "count $n"; exit 5'
    )
    pid, terminal = pty.fork()
    if pid == 0:
        os.execve(str(box.gh), ["gh", "pr", "view"], box.env)
    seen = b""
    while b"ready" not in seen:
        seen += os.read(terminal, 1024)
    os.write(terminal, b"\x03")
    while b"count" not in seen:
        seen += os.read(terminal, 1024)
    _, status = os.waitpid(pid, 0)
    os.close(terminal)
    assert b"count 1" in seen
    assert os.waitstatus_to_exitcode(status) == 5


def test_stopped_and_continued_like_gh_itself(box: Box) -> None:
    box.stand_in("echo ready; read -r _; sleep 0.2; exit 6")
    pid, terminal = pty.fork()
    if pid == 0:
        os.execve(str(box.gh), ["gh", "pr", "view"], box.env)
    seen = b""
    while b"ready" not in seen:
        seen += os.read(terminal, 1024)
    os.kill(pid, signal.SIGSTOP)
    _, status = os.waitpid(pid, os.WUNTRACED)
    assert os.WIFSTOPPED(status)
    os.kill(pid, signal.SIGCONT)
    os.write(terminal, b"\n")
    _, status = os.waitpid(pid, 0)
    os.close(terminal)
    assert os.waitstatus_to_exitcode(status) == 6


def test_an_ignored_signal_stays_ignored(box: Box) -> None:
    box.stand_in("kill -HUP $$; echo alive")
    got = subprocess.run(
        ["sh", "-c", "trap '' HUP; gh pr view"], env=box.env, capture_output=True, text=True
    )
    assert (got.returncode, got.stdout) == (0, "alive\n")


def test_twelve_at_once_leave_a_line_each(box: Box) -> None:
    box.stand_in("exit 0")
    box.calls.rmdir()  # they make the folder at the same time too
    many = [subprocess.Popen([str(box.gh), "pr", "view"], env=box.env) for _ in range(12)]
    assert [one.wait(timeout=60) for one in many] == [0] * 12
    assert [line[1:] for line in box.lines()] == [[CHAT, "pr view"]] * 12


def broken_folder(box: Box) -> None:
    box.calls.rmdir()
    box.calls.write_text("a file where the folder was")


def no_parent(box: Box) -> None:
    shutil.rmtree(box.calls.parent)


def not_writable(box: Box) -> None:
    box.calls.chmod(0o500)


def this_hour_and_the_next(box: Box) -> list[Path]:
    now = time.time()
    return [box.calls / time.strftime("%Y%m%d%H", time.gmtime(now + s)) for s in (0, 3600)]


def a_pipe(box: Box) -> None:
    for path in this_hour_and_the_next(box):
        os.mkfifo(path)


def a_link(box: Box) -> None:
    (box.home / "elsewhere").write_text("")
    for path in this_hour_and_the_next(box):
        path.symlink_to(box.home / "elsewhere")


def a_link_to_nothing(box: Box) -> None:
    for path in this_hour_and_the_next(box):
        path.symlink_to(box.home / "made-by-a-link")


def a_folder(box: Box) -> None:
    for path in this_hour_and_the_next(box):
        path.mkdir()


@pytest.mark.parametrize(
    "breaks",
    [broken_folder, no_parent, not_writable, a_pipe, a_link, a_link_to_nothing, a_folder],
)
def test_gh_runs_when_the_counting_cannot(box: Box, breaks: object) -> None:
    breaks(box)  # type: ignore[operator]
    got = box.run("pr", "view", "7", RC="6")
    assert (got.returncode, got.stdout, got.stderr) == (6, "[pr][view][7]", "")
    if box.calls.is_dir():
        assert not any(f.is_file() and f.stat().st_size for f in box.calls.iterdir())
    assert not (box.home / "made-by-a-link").exists()


@pytest.mark.parametrize("room", [0, 1024])
def test_a_disk_without_room_for_the_line_never_stops_gh(box: Box, room: int) -> None:
    """RLIMIT_FSIZE stands for a full disk: the write itself fails (or kills whoever writes)."""
    for path in this_hour_and_the_next(box):
        path.write_text("x" * 1023 + "\n")
    got = subprocess.run(
        ["gh", "pr", "view"],
        env=box.env | {"RC": "6"},
        capture_output=True,
        text=True,
        timeout=60,
        preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (room, room)),
    )
    assert (got.returncode, got.stdout, got.stderr) == (6, "[pr][view]", "")
    assert this_hour_and_the_next(box)[0].stat().st_size == 1024


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PERL_UNICODE", "bogus"),
        ("LC_ALL", "xx_XX.nowhere"),
        ("TZ", "/nonexistent"),
        ("IFS", "0123456789pr"),
        ("ENV", "/nonexistent"),
        ("POSIXLY_CORRECT", "1"),
        ("kind", "x"),
        ("AE_GH_COUNT", "0"),
    ],
)
def test_odd_settings_never_stop_gh(box: Box, name: str, value: str) -> None:
    got = box.run("pr", "view", RC="2", **{name: value})
    assert (got.returncode, got.stdout, got.stderr) == (2, "[pr][view]", "")
    assert [line[2] for line in box.lines()] == ([] if name == "AE_GH_COUNT" else ["pr view"])


def test_a_missing_folder_is_made_again(box: Box) -> None:
    box.calls.rmdir()
    box.run("pr", "view")
    assert len(box.lines()) == 1
    assert box.calls.stat().st_mode & 0o777 == 0o700


def test_old_hours_go_and_a_full_hour_stops_growing(box: Box) -> None:
    def hour(ago: int) -> Path:
        return box.calls / time.strftime("%Y%m%d%H", time.gmtime(time.time() - ago * 3600))

    for ago in (72, 49, 30):
        hour(ago).write_text("")
    (box.calls / "notes").write_text("")
    box.run("pr", "view")
    assert not hour(72).exists() and not hour(49).exists()
    assert hour(30).exists() and (box.calls / "notes").exists()
    for now in this_hour_and_the_next(box):
        now.write_text("x" * 1_000_001)
    got = box.run("pr", "view")
    assert (got.returncode, got.stderr) == (0, "")
    assert this_hour_and_the_next(box)[0].stat().st_size == 1_000_001


def test_a_missing_real_gh_says_so_and_never_calls_the_wrapper(box: Box, tmp_path: Path) -> None:
    box.real.unlink()
    # A copy of the wrapper on PATH is not a gh either.
    other = tmp_path / "other"
    other.mkdir()
    shutil.copy(box.gh, other / "gh")
    got = box.run("pr", "view", PATH=f"{box.links}:{other}:/nonexistent")
    assert got.returncode == 127
    assert "command not found" in got.stderr
    # One that turns up elsewhere is used.
    moved = tmp_path / "moved"
    moved.mkdir()
    (moved / "gh").write_text("#!/bin/sh\necho moved\n")
    (moved / "gh").chmod(0o755)
    got = box.run("pr", "view", PATH=f"{box.links}:{other}:{moved}:/usr/bin:/bin")
    assert (got.returncode, got.stdout) == (0, "moved\n")


def test_it_costs_little(box: Box) -> None:
    """Processor time of the best of ten runs: 5 ms on 2026-12-31, and 15 with 15 more programs started.
    Time on the clock also counts the wait for a processor, and failed at 19.4 ms on a full machine, so
    its limit is loose: it is there for a wrapper that sleeps or waits for a lock."""

    def best(command: Path) -> tuple[float, float]:
        spent, clock = [], []
        for _ in range(10):
            before, start = resource.getrusage(resource.RUSAGE_CHILDREN), time.perf_counter()
            subprocess.run([str(command), "pr", "view"], env=box.env, capture_output=True)
            clock.append(time.perf_counter() - start)
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            spent.append(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime)
        return min(spent), min(clock)

    wrapped, plain = best(box.gh), best(box.real)
    assert wrapped[0] - plain[0] < 0.012
    assert wrapped[1] - plain[1] < 0.5


def test_installing_again_changes_nothing_and_remove_puts_the_link_back(box: Box) -> None:
    before = box.gh.read_text()
    assert box.install().returncode == 0
    assert box.gh.read_text() == before
    box.run("pr", "view")
    done = box.install("--remove")
    assert done.returncode == 0, done.stderr
    assert os.readlink(box.gh) == str(box.real)
    assert list(box.calls.iterdir()) == []
    # A deploy after that leaves it out; --on puts it in again.
    assert box.install().returncode == 0
    assert box.gh.is_symlink()
    assert box.install("--on").returncode == 0
    assert not box.gh.is_symlink()


def test_a_program_that_is_first_on_path_is_never_moved(tmp_path: Path) -> None:
    box = Box(tmp_path)
    box.gh.unlink()
    held = box.real.read_text()
    assert box.install().returncode == 0
    assert box.run("pr", "view").stdout == "[pr][view]"
    assert len(box.lines()) == 1
    assert box.real.read_text() == held
    assert box.install("--remove").returncode == 0
    assert not box.gh.exists() and box.real.read_text() == held


def test_with_nowhere_to_go_or_no_gh_nothing_is_installed(tmp_path: Path) -> None:
    box = Box(tmp_path)
    only = {"AE_GH_COUNT_PATH": str(box.bin)}
    done = box.install(**only)
    assert done.returncode == 0 and "stays uncounted" in done.stderr
    assert not box.kept.exists()
    box.gh.unlink()
    box.real.unlink()
    done = box.install()
    assert done.returncode == 0 and "not installed" in done.stderr


def test_a_wrapper_that_fails_its_try_is_not_put_in(tmp_path: Path) -> None:
    box = Box(tmp_path)
    copy = tmp_path / "gh-count"
    shutil.copytree(FOLDER, copy)
    (copy / "gh.sh").write_text("#!/bin/sh\n# ae-gh-count: broken\nexit 0\n")
    done = subprocess.run(
        [str(copy / "install.sh")],
        env=box.env | {"AE_GH_COUNT_PATH": f"{box.links}:{box.bin}"},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1 and "gh is unchanged" in done.stderr
    assert os.readlink(box.gh) == str(box.real)
    assert box.run("pr", "view").stdout == "[pr][view]"


def test_a_link_somebody_put_back_is_left_alone(box: Box) -> None:
    box.gh.unlink()
    box.gh.symlink_to("/elsewhere/gh")
    done = box.install("--remove")
    assert "stays as it is" in done.stderr
    assert os.readlink(box.gh) == "/elsewhere/gh"


def test_installing_again_never_empties_what_the_way_back_needs(box: Box) -> None:
    """Written beside and moved over: whoever holds the old file still has all of it."""
    held = {}
    for name in ("place", "link", "real"):
        os.link(box.kept / name, box.home / name)
        held[name] = (box.home / name).stat().st_ino
    assert box.install().returncode == 0
    for name, inode in held.items():
        assert (box.kept / name).read_text() == (box.home / name).read_text()
        assert (box.kept / name).stat().st_ino != inode


def test_another_gh_earlier_on_path_takes_the_old_wrapper_out_first(box: Box) -> None:
    early = box.home / "early"
    early.mkdir()
    (early / "gh").symlink_to(box.gh)
    look = {"AE_GH_COUNT_PATH": f"{early}:{box.links}:{box.bin}"}
    done = box.install(**look)
    assert done.returncode == 0, done.stderr
    assert os.readlink(box.gh) == str(box.real)
    assert not (early / "gh").is_symlink()
    got = box.run("pr", "view", PATH=f"{early}:{box.links}:{box.bin}:/usr/bin:/bin")
    assert got.stdout == "[pr][view]"
    assert len(box.lines()) == 1
    assert box.install("--remove", **look).returncode == 0
    assert os.readlink(early / "gh") == str(box.gh)
    assert os.readlink(box.gh) == str(box.real)


def broken_off(box: Box, step: int, args: tuple[str, ...], look: str) -> bool:
    """Run the install and kill it before its *step*th command; whether it got that far."""
    shims = box.home / "shims"
    shims.mkdir(exist_ok=True)
    (box.home / "steps").write_text("")
    for name in ("cat", "chmod", "cp", "ln", "mkdir", "mktemp", "mv", "rm"):
        (shims / name).write_text(
            "#!/bin/sh\n"
            f'echo >>"{box.home}/steps"\n'
            f'[ "$(wc -l <"{box.home}/steps")" -ne {step} ] || kill -KILL "$PPID"\n'
            f'exec /usr/bin/{name} "$@"\n'
        )
        (shims / name).chmod(0o755)
    done = box.install(*args, PATH=f"{shims}:/usr/bin:/bin", AE_GH_COUNT_PATH=look)
    got_there = len((box.home / "steps").read_text()) >= step
    assert (done.returncode != 0) == got_there, step
    return got_there


@pytest.mark.parametrize("again", ["first", "same", "earlier", "remove"])
def test_an_install_broken_off_anywhere_can_be_undone(tmp_path: Path, again: str) -> None:
    for step in range(1, 60):
        box = Box(tmp_path / str(step))
        early = box.home / "early"
        early.mkdir()
        look = f"{early}:{box.links}:{box.bin}"
        if again != "first":
            assert box.install().returncode == 0
        if again == "earlier":
            (early / "gh").symlink_to(box.real)
        broke = broken_off(box, step, ("--remove",) if again == "remove" else (), look)
        path = f"{look}:/usr/bin:/bin"
        assert box.run("pr", "view", PATH=path).stdout == "[pr][view]", step
        done = box.install("--remove", AE_GH_COUNT_PATH=look)
        assert done.returncode == 0, (step, done.stderr)
        assert box.gh.is_symlink() and os.readlink(box.gh) == str(box.real), step
        if again == "earlier":
            assert os.readlink(early / "gh") == str(box.real), step
        if not broke:
            return
    raise AssertionError("the install never ended")


def test_a_link_to_a_copy_of_the_wrapper_is_refused(box: Box, tmp_path: Path) -> None:
    copy = tmp_path / "copy"
    shutil.copy(box.gh, copy)
    other = Box(tmp_path / "other")
    for middle in (None, tmp_path / "middle"):  # straight, and through another link
        other.gh.unlink()
        if middle is not None:
            middle.symlink_to(copy)
        target = str(middle or copy)
        other.gh.symlink_to(target)
        done = other.install()
        assert done.returncode == 1 and "not a real gh" in done.stderr
        assert os.readlink(other.gh) == target
        assert not other.kept.exists()


@pytest.mark.parametrize("ending", [0, 1])
def test_the_host_install_runs_it_and_survives_its_failure(tmp_path: Path, ending: int) -> None:
    root, home, tools = tmp_path / "root", tmp_path / "home", tmp_path / "tools"
    for name in ("deploy/install-host.sh", "scripts/_lib.sh"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, root / name)
    (root / "upstream").mkdir()
    (root / "upstream/pyproject.toml").write_text("")

    def script(path: Path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    script(root / "deploy/gh-count/install.sh", f'echo ran >>"$HOME/ran"; exit {ending}')
    script(home / "venv/bin/omnigent", "echo made up")
    script(home / "venv/bin/python", "exit 0")
    for name in ("uv", "claude", "codex"):
        script(tools / name, "exit 0")
    done = subprocess.run(
        ["bash", str(root / "deploy/install-host.sh")],
        env={
            "HOME": str(home),
            "PATH": f"{tools}:/usr/bin:/bin",
            "AE_HOST_VENV": str(home / "venv"),
        },
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert (home / "ran").read_text() == "ran\n"
    assert ("the gh counting wrapper was not installed" in done.stderr) == bool(ending)
    assert "ok. Next:" in done.stdout


def test_the_scripts_are_shellcheck_clean() -> None:
    if shutil.which("shellcheck") is None:
        pytest.skip("shellcheck is not installed")
    done = subprocess.run(
        ["shellcheck", "-x", "deploy/gh-count/install.sh", "deploy/gh-count/gh.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout
