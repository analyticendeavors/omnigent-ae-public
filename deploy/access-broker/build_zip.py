"""Build the access broker deploy zip from one pinned commit. Standard library only.

Meant for the owner's own desktop (never the agent box). Run it isolated, from a folder that holds
nothing else, so no stray module can shadow the standard library:

    python -I build_zip.py --commit <40 hex characters> --repo <path to the clone> --out <folder>

What it does, in order, and refuses (exit 2, nothing written) at the first failure:
0. It will not run with the current folder inside the clone, and it finds git once, by an absolute
   path from the PATH entries (never the current folder), with NoDefaultCurrentDirectoryInExePath
   set for every child process.
1. The commit must be a full 40-character lowercase hex hash, and the clone's HEAD must be exactly
   that commit with a clean tree (no modified, staged or untracked files).
2. It lists the commit's files under packages/ae_access_broker and deploy/access-broker
   and refuses any symlink or submodule. It exports them with ``git archive <commit>`` into a fresh
   temporary folder (never the working tree), then checks every exported file against the commit's
   own blob hashes, so an attribute such as export-ignore or export-subst cannot change what ships.
3. It refuses ``.pth`` files, ``sitecustomize`` and ``usercustomize`` modules, and refuses and
   lists every non-ASCII or control character (bidirectional controls, U+2028, U+0085, form feed
   and the rest included; the raw text is scanned, never split into lines first) in exported
   paths and files, so what you read in the diff is what runs.
4. It checks packages/ae_access_broker/requirements-runtime.lock line by line: only comments,
   pin lines (``name==version`` plus a line-continuation backslash) and ``--hash=sha256:`` lines. Any option (--index-url, --find-links,
   -e, -r, -c), URL, ``@`` or environment marker refuses. It prints the sorted name==version list
   and, with ``--expected <file>`` (a list the owner keeps outside the clone), prints what was
   added, removed or changed and refuses on any difference unless ``--accept-changes`` is given.
5. ``pip download --require-hashes --only-binary :all:`` fetches the wheels in that lock for Linux
   cp312 (manylinux_2_28 and manylinux2014), and they are written into
   ``.python_packages/lib/site-packages`` inside the zip. A wheel that carries a ``.pth``,
   ``sitecustomize`` or ``usercustomize`` file refuses the build.
6. It writes the zip (sorted, fixed timestamps) and prints the commit and the zip's SHA-256. The
   package's tests/ folder is never zipped, and the zip never holds a root requirements.txt, a
   .funcignore or host files under .python_packages (deploy is run-from-package, remote build off).
   The same commit gives the same bytes only for one zlib version: deflate output can differ
   between zlib builds, so compare hashes from the same Python build, and treat the printed hash
   as the record of THIS build.

It never calls Azure, never reads a secret and never uses a shell.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import io
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath

EXPORT_PATHS = ("packages/ae_access_broker", "deploy/access-broker")
PACKAGE_SRC = "packages/ae_access_broker/src/ae_access_broker"
LOCK = "packages/ae_access_broker/requirements-runtime.lock"
HOST_DIR = "deploy/access-broker/host"  # its files become the zip root when present
PACKAGE_NAME = "ae_access_broker"  # the zip's top-level package folder
SITE_PACKAGES = ".python_packages/lib/site-packages"
PLATFORMS = ("manylinux_2_28_x86_64", "manylinux2014_x86_64")
PYTHON_VERSION = "3.12"
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
_HASH = re.compile(r"[0-9a-f]{40}")
_ALLOWED_CONTROL = frozenset("\n\r\t")
_BAD_NAMES = ("sitecustomize", "usercustomize")
_FORBIDDEN_ROOT = ("requirements.txt", ".funcignore")  # either would turn on a remote build
_PIN = re.compile(r"([a-z0-9]+(?:-[a-z0-9]+)*)==([0-9][A-Za-z0-9.!+_]*)( \\)?")
_HASH_LINE = re.compile(r" +--hash=sha256:[0-9a-f]{64}( \\)?")


class Refusal(Exception):
    """A check failed. The message says what, and the build stops."""


# ---- git ------------------------------------------------------------------------------------
def _child_env(base: dict | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    env["NoDefaultCurrentDirectoryInExePath"] = "1"  # Windows: never run a program from the cwd
    return env


@functools.cache
def _git_path() -> str:
    """Absolute path of git, from PATH entries only. An empty, '.', relative or current-folder
    entry is skipped, so a git.exe planted in the working folder is never found."""
    cwd = Path.cwd().resolve()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if '"' in entry:
            # Windows lets a PATH entry carry quotes; they would make a real folder look relative
            # and be skipped, so git could resolve to a different folder than the owner expects.
            raise Refusal(
                "a PATH entry contains a double quote; remove the quotes from PATH and run again"
            )
        if entry in ("", ".") or not os.path.isabs(entry):
            continue
        folder = Path(entry)
        try:
            if folder.resolve() == cwd:
                continue
        except OSError:
            continue
        for name in ("git.exe", "git") if os.name == "nt" else ("git",):
            cand = folder / name
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    raise Refusal("git was not found in the PATH folders (the current folder is not searched)")


def _git_env() -> dict:
    """No GIT_* variable (GIT_DIR, GIT_WORK_TREE...) and no system or global config reaches git."""
    env = _child_env({k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")})
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def git(repo: Path, *args: str) -> bytes:
    cmd = [
        _git_path(),
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.autocrlf=false",
        "-C",
        str(repo),
        *args,
    ]
    try:
        done = subprocess.run(cmd, env=_git_env(), capture_output=True, check=False, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refusal(f"could not run git: {type(e).__name__}") from None
    if done.returncode != 0:
        raise Refusal(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def check_commit_and_tree(repo: Path, commit: str) -> None:
    if not isinstance(commit, str) or not _HASH.fullmatch(commit):
        raise Refusal("--commit must be a full 40-character lowercase hex hash, not a name")
    if not (repo / ".git").exists():
        raise Refusal(f"{repo} is not the top of a git clone")
    head = git(repo, "rev-parse", "--verify", "HEAD").decode().strip()
    if head != commit:
        raise Refusal(f"HEAD is {head}, not the pinned commit {commit}; check it out first")
    if git(repo, "cat-file", "-t", commit).decode().strip() != "commit":
        raise Refusal("the pinned hash is not a commit")
    dirty = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if dirty:
        names = [e[3:].decode("utf-8", "replace") for e in dirty.split(b"\0") if e]
        raise Refusal("the working tree is not clean: " + ", ".join(names[:10]))


def tree_entries(repo: Path, commit: str) -> dict[str, str]:
    """{path: blob sha} for every file of the commit under EXPORT_PATHS; refuses links."""
    out = git(repo, "ls-tree", "-r", "-z", "--full-tree", commit, "--", *EXPORT_PATHS)
    entries: dict[str, str] = {}
    for rec in out.split(b"\0"):
        if not rec:
            continue
        meta, _, path = rec.partition(b"\t")
        mode, kind, sha = meta.decode().split()
        name = path.decode("utf-8", "surrogateescape")
        if mode == "120000":
            raise Refusal(f"symlink in the commit: {name}")
        if kind != "blob" or mode not in ("100644", "100755"):
            raise Refusal(f"not a plain file (mode {mode}, {kind}): {name}")
        entries[name] = sha
    if not any(p.startswith(EXPORT_PATHS[0] + "/") for p in entries):
        raise Refusal(f"the commit has no files under {EXPORT_PATHS[0]}")
    return entries


def export_commit(
    repo: Path, commit: str, dest: Path, entries: dict[str, str]
) -> dict[str, bytes]:
    """git archive into ``dest``; returns {path: bytes} after checking against the commit."""
    tar_bytes = git(repo, "archive", "--format=tar", commit, "--", *EXPORT_PATHS)
    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tar:
        for m in tar.getmembers():
            if m.issym() or m.islnk():
                raise Refusal(f"symlink or hard link in the export: {m.name}")
            if m.isdir():
                continue
            if not m.isfile():
                raise Refusal(f"not a plain file in the export: {m.name}")
            p = PurePosixPath(m.name)
            if p.is_absolute() or ".." in p.parts:
                raise Refusal(f"unsafe path in the export: {m.name}")
            data = tar.extractfile(m).read()
            files[m.name] = data
    if set(files) != set(entries):
        diff = sorted(set(entries) ^ set(files))[:10]
        raise Refusal(f"the export differs from the commit (attributes?): {', '.join(diff)}")
    for name, data in files.items():
        blob = hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()
        if blob != entries[name]:
            raise Refusal(f"exported file differs from the commit's blob (attributes?): {name}")
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return files


# ---- content checks -------------------------------------------------------------------------
def _describe(ch: str) -> str:
    return f"U+{ord(ch):04X} {unicodedata.name(ch, 'unnamed')}"


def scan_text(label: str, text: str) -> list[str]:
    """Every character outside printable ASCII (tab, CR and LF allowed) with its place. Lines are
    counted at LF only and the raw text is walked, so U+2028, U+0085, VT, FF and FS/GS/RS cannot
    hide by acting as a line break the way ``str.splitlines`` treats them."""
    found, lineno, col = [], 1, 0
    for ch in text:
        if ch == "\n":
            lineno, col = lineno + 1, 0
            continue
        col += 1
        if (ord(ch) > 126) or (ord(ch) < 32 and ch not in _ALLOWED_CONTROL) or ord(ch) == 127:
            found.append(f"{label}:{lineno}:{col}: {_describe(ch)}")
    return found


def _startup_names(path: str) -> list[str]:
    """Each path part (file or package folder) that Python imports at start: sitecustomize and
    usercustomize, as a module file or as a package directory."""
    parts = PurePosixPath(path).parts
    return [p.split(".")[0].lower() for p in parts if p.split(".")[0].lower() in _BAD_NAMES]


def check_files(files: dict[str, bytes]) -> None:
    problems: list[str] = []
    for name, data in sorted(files.items()):
        if name.lower().endswith(".pth"):
            problems.append(f"{name}: .pth file (runs code at interpreter start)")
        for stem in _startup_names(name):
            problems.append(f"{name}: {stem} module (runs code at interpreter start)")
        problems += scan_text(f"path {name}", name)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            problems.append(f"{name}: not valid UTF-8 text")
            continue
        problems += scan_text(name, text)
        if "\0" in text:
            problems.append(f"{name}: contains a NUL byte")
    if problems:
        shown = problems[:40]
        extra = f"\n... and {len(problems) - 40} more" if len(problems) > 40 else ""
        raise Refusal(
            "refused content (read each one in the commit):\n  " + "\n  ".join(shown) + extra
        )


# ---- the lock ------------------------------------------------------------------------------
def parse_lock(text: str) -> dict[str, str]:
    """Validate the runtime lock line by line and return {name: version}. Only comments, pins
    (``name==version`` and a line-continuation backslash, normalized lowercase name, exact version) and indented sha256 hash lines
    pass; an option, URL, ``@``, environment marker or stray line refuses with its line number."""
    if "\r" in text:
        raise Refusal("the lock holds a carriage return; it must use LF line endings")
    pins: dict[str, str] = {}
    lines = text.split("\n")
    hashes = 0
    current = None
    prev_continues = False
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if line.lstrip().startswith("#"):
            if prev_continues:
                raise Refusal(f"lock line {n}: a comment inside a hash continuation")
            continue
        m_pin, m_hash = _PIN.fullmatch(line), _HASH_LINE.fullmatch(line)
        if m_pin:
            if current is not None and hashes == 0:
                raise Refusal(f"lock line {n}: {current} has no hash")
            name, version = m_pin.group(1), m_pin.group(2)
            if prev_continues:
                raise Refusal(f"lock line {n}: a pin inside a hash continuation")
            if name in pins:
                raise Refusal(f"lock line {n}: {name} is pinned twice")
            if not m_pin.group(3):
                raise Refusal(f"lock line {n}: a pin line must end with a backslash and hashes")
            pins[name], current, hashes = version, name, 0
            prev_continues = True
        elif m_hash:
            if not prev_continues or current is None:
                raise Refusal(f"lock line {n}: a hash line must continue a pin line")
            hashes += 1
            prev_continues = bool(m_hash.group(1))
        else:
            what = "an option" if line.lstrip().startswith("-") else "an unexpected line"
            if "://" in line or "@" in line:
                what = "a URL or @ reference"
            elif ";" in line:
                what = "an environment marker"
            raise Refusal(f"lock line {n}: {what} is not allowed: {line.strip()[:60]!r}")
    if prev_continues:
        raise Refusal("the lock ends inside a hash continuation")
    if current is not None and hashes == 0:
        raise Refusal(f"lock: {current} has no hash")
    if not pins:
        raise Refusal("the lock holds no packages")
    return pins


def _parse_expected(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for n, raw in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][A-Za-z0-9.!+_]*)", line)
        if not m:
            raise Refusal(f"--expected line {n}: need name==version")
        out[re.sub(r"[-_.]+", "-", m.group(1)).lower()] = m.group(2)
    return out


def check_lock(
    lock_text: str, expected: Path | None, accept_changes: bool, repo: Path | None = None
) -> dict[str, str]:
    pins = parse_lock(lock_text)
    print("locked packages:")
    for name in sorted(pins):
        print(f"  {name}=={pins[name]}")
    if expected is None:
        return pins
    if repo is not None:
        rp = Path(expected).resolve()
        if rp == repo or repo in rp.parents:
            raise Refusal("--expected must be a file outside the clone")
    try:
        want = _parse_expected(Path(expected))
    except OSError as e:
        raise Refusal(f"could not read --expected: {type(e).__name__}") from None
    added = sorted(set(pins) - set(want))
    removed = sorted(set(want) - set(pins))
    changed = sorted(n for n in set(pins) & set(want) if pins[n] != want[n])
    for n in added:
        print(f"added:   {n}=={pins[n]}")
    for n in removed:
        print(f"removed: {n}=={want[n]}")
    for n in changed:
        print(f"changed: {n} {want[n]} -> {pins[n]}")
    if (added or removed or changed) and not accept_changes:
        raise Refusal(
            "the lock differs from the expected list (read the changes above; "
            "rerun with --accept-changes once you accept them)"
        )
    return pins


# ---- wheels ---------------------------------------------------------------------------------
def download_wheels(lock: Path, dest: Path) -> None:
    cmd = [
        sys.executable, "-I", "-m", "pip", "download", "--isolated", "--disable-pip-version-check",
        "--no-input", "--require-hashes", "--only-binary", ":all:", "--no-deps",
        "--python-version", PYTHON_VERSION, "--implementation", "cp",
    ]  # fmt: skip
    for plat in PLATFORMS:
        cmd += ["--platform", plat]
    cmd += ["-r", str(lock), "-d", str(dest)]
    try:
        done = subprocess.run(cmd, env=_child_env(), check=False, timeout=1800)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refusal(f"pip download could not run: {type(e).__name__}") from None
    if done.returncode != 0:
        raise Refusal("pip download failed (a hash or platform mismatch refuses the build)")


def wheel_members(wheel: Path):
    """Yield (name under site-packages, bytes) for each file of a wheel; refuses unsafe ones."""
    with zipfile.ZipFile(wheel) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            p = PurePosixPath(info.filename)
            if p.is_absolute() or ".." in p.parts or "\\" in info.filename or ":" in p.parts[0]:
                raise Refusal(f"unsafe path in {wheel.name}: {info.filename}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise Refusal(f"symlink in {wheel.name}: {info.filename}")
            yield info.filename, z.read(info)


# ---- the zip --------------------------------------------------------------------------------
def build_zip_bytes(files: dict[str, bytes], wheels_dir: Path) -> bytes:
    entries: dict[str, bytes] = {}

    def add(name: str, data: bytes) -> None:
        if name in entries:
            raise Refusal(f"two files want the zip path {name}")
        entries[name] = data

    for name, data in files.items():
        if name.startswith(PACKAGE_SRC + "/"):
            rel = name[len(PACKAGE_SRC) + 1 :]
            if "tests" in PurePosixPath(rel).parts:
                continue  # test code never ships
            add(PACKAGE_NAME + "/" + rel, data)
        elif name.startswith(HOST_DIR + "/"):
            rel = name[len(HOST_DIR) + 1 :]
            first = PurePosixPath(rel).parts[0].lower()
            if first == ".python_packages":
                raise Refusal(f"host file would land under .python_packages: {rel}")
            if first.removesuffix(".py") == PACKAGE_NAME:
                raise Refusal(f"host file {rel} collides with the {PACKAGE_NAME} package")
            if rel.lower() in _FORBIDDEN_ROOT:
                raise Refusal(f"host file {rel} at the zip root would turn on a remote build")
            add(rel, data)
    if not any(n.startswith("ae_access_broker/") for n in entries):
        raise Refusal("no broker source to zip")
    wheels = sorted(wheels_dir.glob("*.whl"))
    if not wheels:
        raise Refusal("pip download produced no wheels")
    for wheel in wheels:
        for member, data in wheel_members(wheel):
            if member.lower().endswith(".pth") or _startup_names(member):
                raise Refusal(f"{wheel.name} carries {member} (runs code at interpreter start)")
            add(f"{SITE_PACKAGES}/{member}", data)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, FIXED_TIME)
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(info, entries[name])
    return buf.getvalue()


def build(
    commit: str,
    repo: str | os.PathLike,
    out: str | os.PathLike,
    expected: str | os.PathLike | None = None,
    accept_changes: bool = False,
) -> tuple[Path, str]:
    repo_path, out_path = Path(repo).resolve(), Path(out).resolve()
    cwd = Path.cwd().resolve()
    if cwd == repo_path or repo_path in cwd.parents:
        raise Refusal("run from a folder outside the clone (a file there could shadow a tool)")
    check_commit_and_tree(repo_path, commit)
    if out_path == repo_path or repo_path in out_path.parents:
        raise Refusal("--out must be outside the clone (a zip inside it would dirty the tree)")
    entries = tree_entries(repo_path, commit)
    with tempfile.TemporaryDirectory(prefix="ae-access-broker-build-") as tmp:
        export, wheels = Path(tmp) / "export", Path(tmp) / "wheels"
        export.mkdir()
        wheels.mkdir()
        files = export_commit(repo_path, commit, export, entries)
        check_files(files)
        if LOCK not in files:
            raise Refusal(f"the commit has no {LOCK}")
        check_lock(files[LOCK].decode("utf-8"), expected, accept_changes, repo_path)
        download_wheels(export / LOCK, wheels)
        data = build_zip_bytes(files, wheels)
    out_path.mkdir(parents=True, exist_ok=True)
    target = out_path / f"access-broker-{commit[:12]}.zip"
    if target.exists():
        raise Refusal(f"{target} already exists; move it first")
    target.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    print(f"commit: {commit}")
    print(f"zip:    {target}")
    print(f"sha256: {digest}")
    return target, digest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the access broker deploy zip.")
    ap.add_argument("--commit", required=True, help="full 40-character lowercase hex commit hash")
    ap.add_argument("--repo", required=True, help="path to the omnigent-ae clone")
    ap.add_argument("--out", required=True, help="folder for the zip (outside the clone)")
    ap.add_argument(
        "--expected",
        required=True,
        help="file kept outside the clone: one name==version per line (empty on the first build)",
    )
    ap.add_argument(
        "--accept-changes", action="store_true", help="go on although the lock differs from it"
    )
    args = ap.parse_args(argv)
    try:
        build(args.commit, args.repo, args.out, args.expected, args.accept_changes)
    except Refusal as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
