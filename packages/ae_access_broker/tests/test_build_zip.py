"""deploy/access-broker/build_zip.py: every refusal, and a clean build, in a throwaway git
repo with the pip download step replaced by a function that writes a tiny wheel."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "deploy" / "access-broker" / "build_zip.py"
spec = importlib.util.spec_from_file_location("build_zip", SCRIPT)
bz = importlib.util.module_from_spec(spec)
_old = sys.dont_write_bytecode
sys.dont_write_bytecode = True  # no __pycache__ under deploy/ (a boundary test scans that tree)
spec.loader.exec_module(bz)
sys.dont_write_bytecode = _old

GOOD_LOCK = (
    "# generated\n"
    "foo==1.0 \\\n"
    "    --hash=sha256:" + "a" * 64 + " \\\n"
    "    --hash=sha256:" + "b" * 64 + "\n"
    "    # via -r requirements.in\n"
    "bar-baz==2.1.0 \\\n"
    "    --hash=sha256:" + "c" * 64 + "\n"
)
RUNTIME_LOCK = "packages/ae_access_broker/requirements-runtime.lock"

BASE = {
    "packages/ae_access_broker/requirements-runtime.lock": GOOD_LOCK,
    "packages/ae_access_broker/tests/test_core.py": "def test_x():\n    assert True\n",
    "packages/ae_access_broker/pyproject.toml": "[project]\nname = 'x'\n",
    "packages/ae_access_broker/src/ae_access_broker/__init__.py": "VERSION = 1\n",
    "packages/ae_access_broker/src/ae_access_broker/core.py": "def f():\n    return 1\n",
    "deploy/access-broker/README.md": "readme\n",
}


def run_git(repo: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-C", str(repo), *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()


def write(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


@pytest.fixture(autouse=True)
def clean_git_env(monkeypatch):
    import os

    for k in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(k)


@pytest.fixture
def make_repo(tmp_path):
    n = [0]

    def make(extra: dict | None = None, *, gitattributes: str | None = None, link=False):
        n[0] += 1
        repo = tmp_path / f"repo{n[0]}"
        repo.mkdir()
        run_git(repo, "init", "-q")
        write(repo, {**BASE, **(extra or {})})
        if gitattributes:
            (repo / ".gitattributes").write_text(gitattributes)
        if link:
            (repo / "packages/ae_access_broker/src/ae_access_broker/evil").symlink_to("/etc")
        run_git(repo, "add", "-A")
        run_git(repo, "commit", "-q", "-m", "c")
        return repo, run_git(repo, "rev-parse", "HEAD")

    return make


@pytest.fixture
def fake_pip(monkeypatch):
    calls = []

    def download(lock: Path, dest: Path) -> None:
        calls.append(lock.read_text())
        with zipfile.ZipFile(dest / "foo-1.0-py3-none-any.whl", "w") as z:
            z.writestr("foo/__init__.py", "X = 1\n")
            z.writestr("foo-1.0.dist-info/METADATA", "Name: foo\n")

    monkeypatch.setattr(bz, "download_wheels", download)
    return calls


def refuse(repo, commit, out, *, match):
    with pytest.raises(bz.Refusal, match=match):
        bz.build(commit, repo, out)
    assert not list(Path(out).glob("*.zip")) if Path(out).exists() else True


# ---- a clean build --------------------------------------------------------------------------
def test_a_clean_build_zips_the_pinned_commit_and_prints_its_hash(
    make_repo, fake_pip, tmp_path, capsys
):
    repo, commit = make_repo({"deploy/access-broker/host/function_app.py": "APP = 1\n"})
    target, digest = bz.build(commit, repo, tmp_path / "out")
    names = set(zipfile.ZipFile(target).namelist())
    assert {
        "ae_access_broker/__init__.py",
        "ae_access_broker/core.py",
        "function_app.py",  # the host folder's files sit at the zip root
        ".python_packages/lib/site-packages/foo/__init__.py",
    } <= names
    assert not any(n.startswith(("packages/", "deploy/", "tests")) for n in names)
    assert digest == hashlib.sha256(target.read_bytes()).hexdigest()
    out = capsys.readouterr().out
    assert f"commit: {commit}" in out and f"sha256: {digest}" in out
    assert fake_pip == [GOOD_LOCK]
    assert not any("test_core" in n for n in names)  # the package tests never ship
    assert "locked packages:\n  bar-baz==2.1.0\n  foo==1.0" in out


def test_the_same_commit_gives_the_same_bytes(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo()
    _, d1 = bz.build(commit, repo, tmp_path / "a")
    _, d2 = bz.build(commit, repo, tmp_path / "b")
    assert d1 == d2


def test_the_pip_command_is_pinned_to_hashes_wheels_and_the_linux_platforms(monkeypatch, tmp_path):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(bz.subprocess, "run", run)
    bz.download_wheels(tmp_path / "lock", tmp_path / "w")
    cmd = seen["cmd"]
    assert "-I" in cmd and "--require-hashes" in cmd and "--no-deps" in cmd
    assert cmd[cmd.index("--only-binary") + 1] == ":all:"
    assert [cmd[i + 1] for i, a in enumerate(cmd) if a == "--platform"] == [
        "manylinux_2_28_x86_64",
        "manylinux2014_x86_64",
    ]
    assert cmd[cmd.index("--python-version") + 1] == "3.12" and "shell" not in seen["kw"]


# ---- refusals -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad", ["abc1234", "main", "HEAD", "G" * 40, "A" * 40, "a" * 39, "a" * 41, ""]
)
def test_a_commit_that_is_not_a_full_lowercase_hash_is_refused(make_repo, fake_pip, tmp_path, bad):
    repo, _ = make_repo()
    refuse(repo, bad, tmp_path / "o", match="40-character")
    assert fake_pip == []


def test_a_short_form_of_the_real_head_is_refused(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo()
    refuse(repo, commit[:12], tmp_path / "o", match="40-character")


def test_head_must_equal_the_commit(make_repo, fake_pip, tmp_path):
    repo, first = make_repo()
    write(repo, {"packages/ae_access_broker/src/ae_access_broker/core.py": "x = 2\n"})
    run_git(repo, "commit", "-qam", "second")
    refuse(repo, first, tmp_path / "o", match="HEAD is")
    assert fake_pip == []


@pytest.mark.parametrize("how", ["modified", "staged", "untracked"])
def test_a_dirty_tree_is_refused(make_repo, fake_pip, tmp_path, how):
    repo, commit = make_repo()
    path = "packages/ae_access_broker/src/ae_access_broker/core.py"
    if how == "untracked":
        write(repo, {"packages/ae_access_broker/src/ae_access_broker/new.py": "x = 1\n"})
    else:
        write(repo, {path: "x = 'changed'\n"})
        if how == "staged":
            run_git(repo, "add", path)
    refuse(repo, commit, tmp_path / "o", match="not clean")
    assert fake_pip == []


def test_a_symlink_in_the_commit_is_refused(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo(link=True)
    refuse(repo, commit, tmp_path / "o", match="symlink")


@pytest.mark.parametrize("name", ["evil.pth", "sitecustomize.py", "usercustomize.py"])
def test_startup_code_files_are_refused(make_repo, fake_pip, tmp_path, name):
    repo, commit = make_repo(
        {f"packages/ae_access_broker/src/ae_access_broker/{name}": "import os\n"}
    )
    refuse(repo, commit, tmp_path / "o", match=r"runs code at interpreter start")
    assert fake_pip == []


def test_a_bidi_control_is_refused_and_listed_with_its_place(make_repo, fake_pip, tmp_path):
    src = "# ok\nx = 1  # \u202e hidden\n"
    repo, commit = make_repo({"packages/ae_access_broker/src/ae_access_broker/core.py": src})
    with pytest.raises(bz.Refusal) as e:
        bz.build(commit, repo, tmp_path / "o")
    msg = str(e.value)
    assert "core.py:2:" in msg and "U+202E" in msg and "RIGHT-TO-LEFT OVERRIDE" in msg
    assert fake_pip == []


def test_other_non_ascii_and_control_characters_are_listed_too(make_repo, fake_pip, tmp_path):
    files = {
        "packages/ae_access_broker/src/ae_access_broker/core.py": "s = 'caf\u00e9'\n",
        "packages/ae_access_broker/src/ae_access_broker/ctl.py": "s = 1\x1b[0m\n",
        "deploy/access-broker/na\u00efve.txt": "x\n",
    }
    repo, commit = make_repo(files)
    with pytest.raises(bz.Refusal) as e:
        bz.build(commit, repo, tmp_path / "o")
    msg = str(e.value)
    assert "U+00E9" in msg and "U+001B" in msg and "U+00EF" in msg


@pytest.mark.parametrize(
    "ch", ["\u2028", "\u2029", "\u0085", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x7f", "\u00e9"]
)
def test_every_line_break_lookalike_is_refused_with_line_and_column(
    make_repo, fake_pip, tmp_path, ch
):
    src = f"a = 1\nb = 2 {ch} c = 3\n"
    repo, commit = make_repo({"packages/ae_access_broker/src/ae_access_broker/core.py": src})
    with pytest.raises(bz.Refusal) as e:
        bz.build(commit, repo, tmp_path / "o")
    assert f"core.py:2:7: U+{ord(ch):04X}" in str(e.value)
    assert fake_pip == []


def test_scan_text_counts_lines_at_lf_only():
    assert bz.scan_text("t", "a\r\nb\tc\n") == []
    assert bz.scan_text("t", "ab\n\n \u2028") == ["t:3:2: U+2028 LINE SEPARATOR"]


def test_a_binary_file_is_refused(make_repo, fake_pip, tmp_path):
    repo, _ = make_repo()
    (repo / "deploy/access-broker/blob.bin").write_bytes(b"\xff\xfe\x00")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", "bin")
    refuse(repo, run_git(repo, "rev-parse", "HEAD"), tmp_path / "o", match="not valid UTF-8")


def test_attributes_that_change_the_export_are_refused(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo(gitattributes="packages/ae_access_broker/src/** export-ignore\n")
    refuse(repo, commit, tmp_path / "o", match="differs from the commit")
    repo, commit = make_repo(
        {"deploy/access-broker/README.md": "$Format:%H$\n"},
        gitattributes="deploy/access-broker/README.md export-subst\n",
    )
    refuse(repo, commit, tmp_path / "o", match="differs from the commit")
    assert fake_pip == []


def test_out_inside_the_clone_is_refused(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo()
    refuse(repo, commit, repo / "out", match="outside the clone")


def test_an_existing_zip_is_not_overwritten(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo()
    target, _ = bz.build(commit, repo, tmp_path / "o")
    before = target.read_bytes()
    with pytest.raises(bz.Refusal, match="already exists"):
        bz.build(commit, repo, tmp_path / "o")
    assert target.read_bytes() == before


def test_a_failed_pip_download_writes_no_zip(make_repo, tmp_path, monkeypatch):
    repo, commit = make_repo()
    monkeypatch.setattr(
        bz,
        "download_wheels",
        lambda lock, dest: (_ for _ in ()).throw(bz.Refusal("pip download failed")),
    )
    refuse(repo, commit, tmp_path / "o", match="pip download failed")


def test_an_unsafe_wheel_member_is_refused(make_repo, tmp_path, monkeypatch):
    repo, commit = make_repo()

    def download(lock, dest):
        with zipfile.ZipFile(dest / "bad-1.0-py3-none-any.whl", "w") as z:
            z.writestr("../escape.py", "x\n")

    monkeypatch.setattr(bz, "download_wheels", download)
    refuse(repo, commit, tmp_path / "o", match="unsafe path")


def test_main_prints_the_refusal_and_exits_2(make_repo, tmp_path, capsys):
    repo, _ = make_repo()
    exp = tmp_path / "e.txt"
    exp.write_text("")
    args = ["--commit", "abc", "--repo", str(repo), "--out", str(tmp_path / "o")]
    rc = bz.main([*args, "--expected", str(exp)])
    assert rc == 2 and "refused:" in capsys.readouterr().err


def test_main_requires_the_expected_list(make_repo, tmp_path):
    repo, commit = make_repo()
    with pytest.raises(SystemExit) as e:
        bz.main(["--commit", commit, "--repo", str(repo), "--out", str(tmp_path / "o")])
    assert e.value.code == 2
    assert not (tmp_path / "o").exists()


def test_an_empty_expected_list_refuses_until_the_changes_are_accepted(
    make_repo, fake_pip, tmp_path
):
    repo, commit = make_repo()
    exp = tmp_path / "e.txt"
    exp.write_text("")
    args = ["--commit", commit, "--repo", str(repo), "--out", str(tmp_path / "o")]
    assert bz.main([*args, "--expected", str(exp)]) == 2
    assert bz.main([*args, "--expected", str(exp), "--accept-changes"]) == 0


def test_the_script_itself_is_ascii_standard_library_and_never_uses_a_shell():
    text = SCRIPT.read_text(encoding="utf-8")
    assert text.isascii() and "shell=True" not in text and "os.system" not in text
    import ast

    mods = {
        n.names[0].name.split(".")[0]
        if isinstance(n, ast.Import)
        else (n.module or "").split(".")[0]
        for n in ast.walk(ast.parse(text))
        if isinstance(n, ast.Import | ast.ImportFrom)
    }
    assert mods <= set(__import__("sys").stdlib_module_names)


# ---- review round 1: the lock -----------------------------------------------------------------
H = "    --hash=sha256:" + "d" * 64


@pytest.mark.parametrize(
    "line",
    [
        "--index-url https://evil.example/simple",
        "--extra-index-url https://evil.example/simple \\",
        "--find-links /tmp/wheels",
        "-e .",
        "-r other.txt",
        "-c constraints.txt",
        "--trusted-host evil.example",
        "evil @ https://evil.example/e.whl \\",
        "evil==1.0 ; python_version > '3'  \\",
        "Evil==1.0 \\",
        "evil>=1.0 \\",
        "evil===1.0 \\",
        "evil[extra]==1.0 \\",
        "evil==1.0",
    ],
)
def test_a_lock_with_an_option_url_marker_or_loose_pin_is_refused(line):
    lock = f"foo==1.0 \\\n{H}\n{line}\n{H}\n"
    with pytest.raises(bz.Refusal, match="lock line"):
        bz.parse_lock(lock)


@pytest.mark.parametrize(
    "lock",
    [
        "foo==1.0 \\\n    --hash=sha1:abc\n",
        "foo==1.0 \\\n    --hash=sha256:" + "g" * 64 + "\n",
        "foo==1.0 \\\n    --hash=sha256:" + "a" * 63 + "\n",
        "foo==1.0 \\\n    --hash=sha256:" + "a" * 64 + " --hash=sha256:" + "b" * 64 + "\n",
        "    --hash=sha256:" + "a" * 64 + "\n",  # a hash with no pin
        "foo==1.0 \\\n    --hash=sha256:" + "a" * 64 + " \\\nbar==1.0 \\\n" + H + "\n",
        "foo==1.0 \\\n    --hash=sha256:" + "a" * 64 + " \\\n",  # ends mid-continuation
        "foo==1.0 \\\n" + H + "\nfoo==1.0 \\\n" + H + "\n",  # pinned twice
        "foo==1.0 \\\r\n" + H + "\n",
        "# only comments\n",
    ],
)
def test_other_malformed_locks_are_refused(lock):
    with pytest.raises(bz.Refusal):
        bz.parse_lock(lock)


def test_a_good_lock_parses_to_its_pins():
    assert bz.parse_lock(GOOD_LOCK) == {"foo": "1.0", "bar-baz": "2.1.0"}


def test_a_bad_lock_in_the_commit_refuses_before_any_download(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo({RUNTIME_LOCK: f"--index-url https://x.example\nfoo==1.0 \\\n{H}\n"})
    refuse(repo, commit, tmp_path / "o", match="lock line 1")
    assert fake_pip == []


def test_the_expected_list_prints_the_diff_and_refuses_unless_accepted(
    make_repo, fake_pip, tmp_path, capsys
):
    repo, commit = make_repo()
    exp = tmp_path / "expected.txt"
    exp.write_text("# mine\nFoo==1.0\nbar_baz==2.1.0\n")
    bz.build(commit, repo, tmp_path / "ok", exp)  # same list: builds
    exp.write_text("foo==0.9\ngone==3.0\n")  # foo changed, bar-baz added, gone removed
    with pytest.raises(bz.Refusal, match="accept-changes"):
        bz.build(commit, repo, tmp_path / "no", exp)
    out = capsys.readouterr().out
    assert "added:   bar-baz==2.1.0" in out and "removed: gone==3.0" in out
    assert "changed: foo 0.9 -> 1.0" in out
    assert not (tmp_path / "no").exists()
    bz.build(commit, repo, tmp_path / "yes", exp, accept_changes=True)
    assert list((tmp_path / "yes").glob("*.zip"))


def test_the_expected_file_must_be_outside_the_clone(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo({"expected.txt": "foo==1.0\nbar-baz==2.1.0\n"})
    with pytest.raises(bz.Refusal, match="outside the clone"):
        bz.build(commit, repo, tmp_path / "o", repo / "expected.txt")


def test_main_takes_expected_and_accept_changes(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo()
    exp = tmp_path / "e.txt"
    exp.write_text("foo==0.1\n")
    args = ["--commit", commit, "--repo", str(repo), "--out", str(tmp_path / "o")]
    assert bz.main([*args, "--expected", str(exp)]) == 2
    assert bz.main([*args, "--expected", str(exp), "--accept-changes"]) == 0


# ---- review round 1: the runtime lock and the zip's contents ---------------------------------
def _pins(path):
    import re

    return dict(re.findall(r"^([a-z0-9._-]+)==(\S+)", path.read_text(), re.M))


def test_every_runtime_pin_equals_the_same_pin_in_the_test_lock():
    pkg = SCRIPT.parents[2] / "packages" / "ae_access_broker"
    runtime, tests = _pins(pkg / "requirements-runtime.lock"), _pins(pkg / "requirements.lock")
    assert runtime and not {n: v for n, v in runtime.items() if tests.get(n) != v}
    assert not {"pytest", "pip-audit", "pip", "setuptools"} & set(runtime)
    assert bz.parse_lock((pkg / "requirements-runtime.lock").read_text()) == runtime


@pytest.mark.parametrize(
    "member",
    [
        "evil.pth",
        "sitecustomize.py",
        "x/usercustomize.py",
        "sitecustomize/__init__.py",  # a package folder is imported at start like the file
        "lib/UserCustomize/x.py",
    ],
)
def test_a_wheel_with_startup_code_refuses_the_build(make_repo, tmp_path, monkeypatch, member):
    repo, commit = make_repo()

    def download(lock, dest):
        with zipfile.ZipFile(dest / "bad-1.0-py3-none-any.whl", "w") as z:
            z.writestr(member, "import os\n")

    monkeypatch.setattr(bz, "download_wheels", download)
    refuse(repo, commit, tmp_path / "o", match="runs code at interpreter start")


@pytest.mark.parametrize(
    "host_file",
    [
        ".python_packages/lib/site-packages/x.py",
        ".Python_Packages/x.py",
        "requirements.txt",
        ".funcignore",
        "Requirements.TXT",
    ],
)
def test_host_files_that_would_enable_a_remote_build_or_shadow_packages_are_refused(
    make_repo, fake_pip, tmp_path, host_file
):
    repo, commit = make_repo({f"deploy/access-broker/host/{host_file}": "x\n"})
    refuse(repo, commit, tmp_path / "o", match="python_packages|remote build")


def test_a_nested_requirements_file_in_the_host_folder_is_fine(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo({"deploy/access-broker/host/sub/requirements.txt": "x\n"})
    target, _ = bz.build(commit, repo, tmp_path / "o")
    assert "sub/requirements.txt" in zipfile.ZipFile(target).namelist()


# ---- review round 1: finding git and the current folder -------------------------------------
def test_git_is_found_by_absolute_path_and_never_in_the_current_folder(tmp_path, monkeypatch):
    bin_ok, planted = tmp_path / "bin", tmp_path / "work"
    bin_ok.mkdir()
    planted.mkdir()
    for d in (bin_ok, planted):
        (d / "git").write_text("#!/bin/sh\n")
        (d / "git").chmod(0o755)
    monkeypatch.chdir(planted)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "relative", str(planted), str(bin_ok)]))
    bz._git_path.cache_clear()
    try:
        assert bz._git_path() == str(bin_ok / "git")
        assert bz._git_path() is bz._git_path()  # resolved once
        monkeypatch.setenv("PATH", os.pathsep.join(["", ".", str(planted)]))
        bz._git_path.cache_clear()
        with pytest.raises(bz.Refusal, match="git was not found"):
            bz._git_path()
    finally:
        bz._git_path.cache_clear()


def test_child_processes_never_search_the_current_folder_on_windows(monkeypatch):
    assert bz._git_env()["NoDefaultCurrentDirectoryInExePath"] == "1"
    assert bz._child_env()["NoDefaultCurrentDirectoryInExePath"] == "1"
    seen = {}

    def run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(bz.subprocess, "run", run)
    bz.download_wheels(Path("l"), Path("w"))
    assert seen["env"]["NoDefaultCurrentDirectoryInExePath"] == "1"


def test_running_from_inside_the_clone_is_refused(make_repo, fake_pip, tmp_path, monkeypatch):
    repo, commit = make_repo()
    monkeypatch.chdir(repo / "deploy")
    refuse(repo, commit, tmp_path / "o", match="outside the clone")
    monkeypatch.chdir(repo)
    refuse(repo, commit, tmp_path / "o", match="outside the clone")
    assert fake_pip == []


# ---- Stage 3b: nits N3, N4 (above), N5 ------------------------------------------------------
@pytest.mark.parametrize(
    "host_file",
    ["ae_access_broker/x.py", "ae_access_broker.py", "Ae_Access_Broker/sub/y.py"],
)
def test_a_host_file_beside_or_inside_the_package_folder_is_refused(
    make_repo, fake_pip, tmp_path, host_file
):
    repo, commit = make_repo({f"deploy/access-broker/host/{host_file}": "x\n"})
    refuse(repo, commit, tmp_path / "o", match="collides with the ae_access_broker package")


def test_a_source_folder_named_like_startup_code_is_refused(make_repo, fake_pip, tmp_path):
    repo, commit = make_repo(
        {"packages/ae_access_broker/src/ae_access_broker/sitecustomize/a.py": "x = 1\n"}
    )
    refuse(repo, commit, tmp_path / "o", match="runs code at interpreter start")


def test_a_quoted_path_entry_fails_loud_instead_of_being_skipped(tmp_path, monkeypatch):
    good = tmp_path / "bin"
    good.mkdir()
    (good / "git").write_text("#!/bin/sh\n")
    (good / "git").chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([f'"{good}"', str(good)]))
    bz._git_path.cache_clear()
    try:
        with pytest.raises(bz.Refusal, match="double quote"):
            bz._git_path()
    finally:
        bz._git_path.cache_clear()


def test_every_exported_file_in_the_tree_passes_the_content_check():
    """build_zip.py scans every exported file, tests and fixtures included, before it builds the
    zip. Run the same check here so a file it would refuse (non-ASCII text in a fixture stopped
    the Stage 5 Run 2b deploy on 2026-12-21) fails CI instead of the owner's deploy."""
    root = Path(__file__).resolve().parents[3]
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--", *bz.EXPORT_PATHS],
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout.split(b"\0")
    files = {n.decode(): (root / n.decode()).read_bytes() for n in listed if n}
    assert files
    bz.check_files(files)
