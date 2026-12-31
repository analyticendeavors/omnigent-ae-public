#!/usr/bin/env python3
"""Whether a release changes code the host process or its session runners load.

Usage: host-code-moved.py REPO FROM_REF TO_REF

Standard library only; it runs under the box's system python3, called by
host_moved in deploy/auto-update.sh. Exit 0 means the host code moved (restart
the host, as before); exit 10 means it did not (restart only the server). Any
error, a missing commit, a file that will not parse, or any other doubt exits
0. The caller treats only exit 10 with a first stdout line that starts "host
not moved:" as "not moved" (review fix 2026-12-02: Python itself exits 1 on a
startup failure, so 1 must never mean "not moved"). One line on stdout says
why, for the auto-update log.

Added 2026-12-02. What went wrong: host_moved answered "moved" for any change
under upstream, upstream.lock or packages/ae_omni_policies. Nearly every
release bumps the upstream pointer (31 of the 35 bumps between ae-v0.18.0.400
and .441 touched only web/, omnigent/server/, docs, tests or markdown), and
every session runner is a child of the host, so each such deploy killed every
session, child session, subagent and background shell on the box for a change
the host never loads. The server runs in its own container; the host venv
holds omnigent and ae_omni_policies, and a runner imports omnigent modules.

Rules, applied to the files that changed between the two tags:

* packages/ae_omni_policies: moved, unless every changed file is under tests/
  or docs/, or is Markdown at the package root (never a SKILL.md or AGENTS.md).
* upstream.lock: moved when any line other than the pin itself changed. The
  pin is AE_BRANCH_SHA (and PATCH_COUNT in locks before 2026-12-15); they move with the upstream pointer,
  which the submodule rule below judges.
* upstream pointer: both pinned SHAs are looked up in the submodule at
  REPO/upstream (one bounded `git fetch` when either is missing; still
  missing means moved), and the files that differ between them are judged:
    - a dependency file anywhere (pyproject.toml, uv.lock, requirements*,
      setup.py, setup.cfg) is moved;
    - web/, docs/, tests/, any tests/ folder, and Markdown under those or at
      the repo root are ignored (any other .md, and any SKILL.md or
      AGENTS.md, counts: the package ships and the runtime loads them);
    - omnigent/server/ is ignored unless the file is one host-side code can
      import (below);
    - anything else is moved.
* Reachability. Every .py under omnigent/ at the TO commit except
  omnigent/server/ is parsed with ast (blobs are read with git, nothing is
  checked out). Every import of omnigent.server, absolute or relative, at any
  depth (a function body included), makes that module and each package above
  it reachable, and so does any string constant that names omnigent.server
  (a dictConfig "()" factory, an import_module("omnigent.server.x") call).
  The walk then follows the server modules' own imports the same way until no
  new module appears. A changed file in the reachable set counts as moved.
  A module a host file imports that no longer exists at TO is still reachable,
  so a deleted module that was imported counts as moved.
  The roots are the .py files under omnigent/ and, since 2026-12-03, every
  non-test .py under packages/ae_omni_policies/src/ at TO, read from the outer
  repo: the host venv installs that package, and its host-run modules (the
  agents' MCP server, the relays) import omnigent.server modules. Before, a
  server module that only policies code imports kept old code on the host
  after a server-only bump, because a policies source change was the only
  thing that counted there. A policies file that does not parse is moved.
  On the 2026-12-02 pin, 149 of 152 server modules are reachable, so nearly
  any server .py change counts as moved; the saving is web, docs and
  tests-only bumps.

Dynamic imports with a non-literal argument inside omnigent/host, runner,
inner and harnesses (checked 2026-12-02 against the v0.18.0 pin with
`grep -rn "import_module\\|__import__"`): runner/tool_dispatch.py, the
runner/native/interrupt.py spec loaders, inner/loader.py, inner/
openai_agents_sdk_harness.py, runtime/harnesses/_runner.py and the policy,
tool and plugin registries (policies/registry.py, policies/function.py,
tools/__init__.py, tools/local_callable.py, harness_plugins.py,
spec/omnigent.py, native/native_bridge_common.py). Each one resolves a module
name that comes from an agent spec, a tool or policy declaration or an entry
point, never from a name built out of "omnigent.server". Nothing in agents/,
config/ or the AE spec files names omnigent.server (the only hits are the
policies package's own imports, which are walk roots since 2026-12-03), and
the one literal use outside omnigent/server is the access-log formatter in
omnigent/cli.py, which the string-constant rule catches. If a future release
adds a spec that names a server module, the string-constant rule catches it
when the name appears in host-side source; a name that appears only in a spec
file is the one gap, and a missing dependency or an import error would show
at once as a failed session, not as a silent change.

Comments say why in the repo's dated style; keep HOST_PATHS in step with the
array of the same name in deploy/auto-update.sh (tests/deploy checks it).
"""

from __future__ import annotations

import ast
import fnmatch
import re
import subprocess
import sys

# Same paths as HOST_PATHS in deploy/auto-update.sh; tests/deploy pins the two together.
HOST_PATHS = ("upstream", "upstream.lock", "packages/ae_omni_policies")
POLICIES = "packages/ae_omni_policies"
# PATCH_COUNT stays for at least one release: a lock where only that line vanished must not read "moved" (2026-12-15).
LOCK_PIN_KEYS = {"AE_BRANCH_SHA", "PATCH_COUNT"}
NOT_MOVED_RC = 10
FETCH_TIMEOUT_S = 120
GIT_TIMEOUT_S = 120
SERVER = "omnigent/server"
SERVER_MODULE = "omnigent.server"
DEPENDENCY_NAMES = ("pyproject.toml", "uv.lock", "setup.py", "setup.cfg")
STRING_MODULE = re.compile(r"^omnigent\.server(\.\w+)*$")


class Moved(Exception):
    """Raised to answer "moved" with a reason from anywhere in the walk."""


def git(repo: str, *args: str, timeout: int = GIT_TIMEOUT_S, data: bytes | None = None) -> bytes:
    done = subprocess.run(
        ["git", "-C", repo, *args],
        input=data,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if done.returncode != 0:
        raise Moved(f"git {args[0]} failed: {done.stderr.decode(errors='replace').strip()[:160]}")
    return done.stdout


def names(repo: str, a: str, b: str, *paths: str) -> list[str]:
    out = git(repo, "diff", "--name-only", "--no-renames", "-z", a, b, "--", *paths)
    return [n for n in out.decode().split("\0") if n]


def is_dependency_file(path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    return base in DEPENDENCY_NAMES or fnmatch.fnmatch(base, "requirements*")


# Markdown the runtime loads (added 2026-12-02, review round 1): upstream packages
# examples/**/skills/**/SKILL.md, loads the onboarding agent's AGENTS.md and reads
# onboarding skills, so a .md file is not "docs" just by its suffix.
RUNTIME_MARKDOWN = ("SKILL.md", "AGENTS.md")


def md_is_docs(path: str) -> bool:
    """A .md file that cannot be runtime content: under docs/, tests/ or web/, or at the root."""
    parts = path.split("/")
    if parts[-1] in RUNTIME_MARKDOWN:
        return False
    return len(parts) == 1 or parts[0] in ("docs", "tests", "web") or "tests" in parts[:-1]


def is_test_or_doc(path: str) -> bool:
    parts = path.split("/")
    if path.endswith(".md"):
        return md_is_docs(path)
    return parts[0] in ("docs", "tests") or "tests" in parts[:-1]


def policies_moved(files: list[str]) -> str | None:
    prefix = POLICIES + "/"
    for f in files:
        rel = f[len(prefix) :]
        if rel.endswith(".md"):
            if md_is_docs(rel):
                continue
        elif rel.split("/")[0] in ("tests", "docs"):
            continue
        return f"{f} changed in the policies package"
    return None


def parse_lock(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for n, line in enumerate(text.splitlines()):
        key, sep, value = line.partition("=")
        out[key.strip() if sep else f"#line{n}:{line}"] = value.strip() if sep else ""
    return out


def lock_moved(repo: str, a: str, b: str) -> str | None:
    old = parse_lock(git(repo, "show", f"{a}:upstream.lock").decode())
    new = parse_lock(git(repo, "show", f"{b}:upstream.lock").decode())
    for key in sorted(set(old) | set(new)):
        if key not in LOCK_PIN_KEYS and old.get(key) != new.get(key):
            return f"upstream.lock changed {key}"
    return None


def gitlink(repo: str, ref: str) -> str:
    line = git(repo, "ls-tree", ref, "upstream").decode().strip()
    meta, _, _path = line.partition("\t")
    fields = meta.split()
    if len(fields) != 3 or fields[0] != "160000":
        raise Moved(f"upstream is not a submodule pointer at {ref}")
    return fields[2]


def have_commit(sub: str, sha: str) -> bool:
    return (
        subprocess.run(
            ["git", "-C", sub, "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
            timeout=GIT_TIMEOUT_S,
            check=False,
        ).returncode
        == 0
    )


def ensure_commits(sub: str, *shas: str) -> None:
    if all(have_commit(sub, s) for s in shas):
        return
    # Added 2026-12-02: one bounded fetch, because the deploy clone's submodule may not have the
    # old pin any more or the new one yet; still missing after it means "moved", the old behavior.
    subprocess.run(
        ["git", "-C", sub, "fetch", "--quiet", "--no-recurse-submodules"],
        capture_output=True,
        timeout=FETCH_TIMEOUT_S,
        check=False,
    )
    missing = [s[:12] for s in shas if not have_commit(sub, s)]
    if missing:
        raise Moved(f"upstream commit {', '.join(missing)} is not in the submodule")


def blobs(sub: str, shas: list[str]) -> dict[str, bytes]:
    """Read many blobs with one `git cat-file --batch`."""
    payload = "".join(f"{s}\n" for s in shas).encode()
    out = git(sub, "cat-file", "--batch", data=payload)
    got: dict[str, bytes] = {}
    pos = 0
    for sha in shas:
        end = out.index(b"\n", pos)
        header = out[pos:end].split()
        if len(header) != 3 or header[1] != b"blob":
            raise Moved(f"cannot read blob {sha[:12]}")
        size = int(header[2])
        got[sha] = out[end + 1 : end + 1 + size]
        pos = end + 1 + size + 1
    return got


def module_files(module: str) -> set[str]:
    """The paths that importing MODULE can execute: itself and every package above it."""
    parts = module.split(".")
    out: set[str] = set()
    for i in range(1, len(parts) + 1):
        path = "/".join(parts[:i])
        out.add(f"{path}.py")
        out.add(f"{path}/__init__.py")
    return out


def referenced(tree: ast.AST, path: str) -> set[str]:
    """Dotted omnigent.server modules the file names, by import (relative too) or string."""
    mods: set[str] = set()
    package = path.rsplit("/", 1)[0].replace("/", ".") if "/" in path else ""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
                prefix = ".".join(base)
                root = f"{prefix}.{node.module}" if node.module else prefix
            else:
                root = node.module or ""
            mods.add(root)
            mods.update(f"{root}.{a.name}" for a in node.names if a.name != "*")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if STRING_MODULE.match(node.value):
                mods.add(node.value)
            elif node.value.startswith(SERVER_MODULE + ".") and re.fullmatch(
                r"omnigent\.server(\.\w+)+:\w+", node.value
            ):
                mods.add(node.value.split(":", 1)[0])
    return {m for m in mods if m == SERVER_MODULE or m.startswith(SERVER_MODULE + ".")}


def policies_server_imports(repo: str, ref: str) -> set[str]:
    """The omnigent.server modules the policies sources at REF import or name.

    Added 2026-12-03: the host venv installs packages/ae_omni_policies, and its host-run
    modules (the agents' MCP server, the relays) import omnigent.server modules. A server
    module that only policies code imports would otherwise keep old code on the host, so every
    non-test .py under src/ is a walk root. Read from the outer repo at REF, not the submodule.
    """
    src = f"{POLICIES}/src/"
    listing = git(repo, "ls-tree", "-r", "-z", ref, src).decode().split("\0")
    entries: dict[str, str] = {}
    for item in listing:
        meta, _, path = item.partition("\t")
        fields = meta.split()
        rel = path[len(src) :]
        # The same tests/ filter as the upstream walk (Tree, reachable_server_files): a
        # whole path component named tests, at any depth, never a substring of a name.
        if len(fields) == 3 and rel.endswith(".py") and "/tests/" not in f"/{rel}":
            entries[rel] = fields[2]
    if not entries:
        # Review fix 2026-12-03: ls-tree exits 0 with no output for a missing path, so a
        # release without the package sources would walk no policies roots, silently.
        raise Moved(f"no policies sources under {src} at {ref}")
    contents = blobs(repo, sorted(set(entries.values())))
    mods: set[str] = set()
    for rel, sha in entries.items():
        try:
            tree = ast.parse(contents[sha], filename=src + rel)
        except (SyntaxError, ValueError) as exc:
            raise Moved(f"{src}{rel} does not parse ({exc.__class__.__name__})") from exc
        mods |= referenced(tree, rel)
    return mods


def reachable_server_files(sub: str, to: str, repo: str, ref: str) -> set[str]:
    listing = git(sub, "ls-tree", "-r", "-z", to, "omnigent").decode().split("\0")
    entries: dict[str, str] = {}
    for item in listing:
        meta, _, path = item.partition("\t")
        fields = meta.split()
        if len(fields) == 3 and path.endswith(".py") and "/tests/" not in f"/{path}":
            entries[path] = fields[2]
    contents = blobs(sub, sorted(set(entries.values())))
    trees: dict[str, ast.AST] = {}

    def tree_of(path: str) -> ast.AST:
        if path not in trees:
            try:
                trees[path] = ast.parse(contents[entries[path]], filename=path)
            except (SyntaxError, ValueError) as exc:
                raise Moved(f"{path} does not parse ({exc.__class__.__name__})") from exc
        return trees[path]

    reached: set[str] = set()
    queue: list[str] = []

    def reach(modules: set[str]) -> None:
        for module in modules:
            for f in module_files(module):
                if f not in reached:
                    reached.add(f)
                    if f in entries:
                        queue.append(f)

    for path in entries:
        if not path.startswith(SERVER + "/"):
            reach(referenced(tree_of(path), path))
    reach(policies_server_imports(repo, ref))
    while queue:
        path = queue.pop()
        reach(referenced(tree_of(path), path))
    return reached


def upstream_moved(repo: str, a: str, b: str) -> str | None:
    old, new = gitlink(repo, a), gitlink(repo, b)
    if old == new:
        return None
    sub = f"{repo}/upstream"
    ensure_commits(sub, old, new)
    changed = names(sub, old, new)
    candidates: list[str] = []
    for f in changed:
        if is_dependency_file(f):
            return f"{f} changed upstream (dependencies)"
        if f.startswith("web/") or is_test_or_doc(f):
            continue
        if f.startswith(SERVER + "/"):
            candidates.append(f)
            continue
        return f"{f} changed upstream"
    if candidates:
        reached = reachable_server_files(sub, new, repo, b)
        for f in candidates:
            if f in reached:
                return f"{f} changed and host-side code imports it"
    return None


def decide(repo: str, a: str, b: str) -> tuple[bool, str]:
    outer = names(repo, a, b, *HOST_PATHS)
    if not outer:
        return False, "nothing under the host paths changed"
    policies = [f for f in outer if f.startswith(POLICIES + "/")]
    if policies and (why := policies_moved(policies)):
        return True, why
    if "upstream.lock" in outer and (why := lock_moved(repo, a, b)):
        return True, why
    if "upstream" in outer and (why := upstream_moved(repo, a, b)):
        return True, why
    return False, (
        "only the server, web, docs or tests changed, and no host-side code imports a changed "
        "server module"
    )


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print("host moved: usage is host-code-moved.py REPO FROM_REF TO_REF")
        return 0
    try:
        moved, why = decide(argv[1], argv[2], argv[3])
    except Moved as exc:
        moved, why = True, str(exc)
    except Exception as exc:  # noqa: BLE001 (any doubt answers "moved", the old behavior)
        moved, why = True, f"{exc.__class__.__name__}: {exc}"
    print(f"host {'moved' if moved else 'not moved'}: {why}")
    return 0 if moved else NOT_MOVED_RC


if __name__ == "__main__":
    sys.exit(main(sys.argv))
