"""deploy/auto-update.sh and its user timer, without a box (2026-09-24).

The script runs against a real git repository (a bare "origin" and a clone
standing in for ~/deploy/omnigent-ae) and fakes for docker, curl and systemctl
on PATH, so each test drives one pass and reads back what the box would see:
config/server.env, the state directory and the calls made. deploy/compose.sh
is the real one; its `docker compose` lands in the fake.
"""

from __future__ import annotations

import configparser
import fcntl
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "auto-update.sh"
HELPER = ROOT / "deploy" / "host-code-moved.py"
USER_UNITS = ROOT / "deploy" / "systemd" / "user"
IMAGE = "ghcr.io/analyticendeavors/omnigent-ae"
# Session ids in the default busy query's answer (bare 32-char hex, as psql prints a bytea
# after its \x), built here so no literal id sits in the file.
ID_A, ID_B = "a" * 32, "b" * 32

# `compose ... exec -T postgres` is the pre-upgrade pg_dump (run_dump);
# $FAKE_DOCKER_EXEC picks what it prints: ok (a dump), empty, or fail. The
# same exec running psql is the default busy_count, and prints $FAKE_PSQL.
# `exec -T omnigent` is the default deploy hold read, and prints $FAKE_HOLD_EXEC; the same exec
# running ae_omni_policies.deploy_wrapup is the wrap-up CLI, and prints $FAKE_WRAPUP_OUT and
# exits $FAKE_WRAPUP_RC.
FAKE_DOCKER = """#!/usr/bin/env bash
# The request CLI's answer: $FAKE_REQUEST_PEEK for `peek`, $FAKE_REQUEST_TAKE for `take`.
request_answer() {
  case "$1" in
    *" peek "*) printf '%s' "${FAKE_REQUEST_PEEK:-none}" ;;
    *) printf '%s' "${FAKE_REQUEST_TAKE:-none}" ;;
  esac
}
printf 'docker %s\\n' "$*" >>"$FAKE_CALLS"
case " $* " in
  *" exec -T omnigent python -m ae_omni_policies.deploy_request "*)
    [ -z "${FAKE_REQUEST_HANG:-}" ] || /bin/sleep 30
    printf 'import noise\\n%s\\n' "$(request_answer " $* ")"
    exit "${FAKE_REQUEST_RC:-0}"
    ;;
  *" exec -T omnigent python -m ae_omni_policies.deploy_wrapup "*)
    printf 'import noise\\n%s\\n' "${FAKE_WRAPUP_OUT:-ok}"
    exit "${FAKE_WRAPUP_RC:-0}"
    ;;
  *" exec -T omnigent "*)
    printf 'import noise\\n%s\\n' "${FAKE_HOLD_EXEC:-none}"
    exit 0
    ;;
  *" exec -T postgres "*"psql"*)
    printf '%s\\n' "${FAKE_PSQL:-0}"
    exit 0
    ;;
  *" exec -T postgres "*)
    case "${FAKE_DOCKER_EXEC:-ok}" in
      ok) printf 'CREATE TABLE fake_dump (id int);\\n'; exit 0 ;;
      empty) exit 0 ;;
      *) echo "service postgres is not running" >&2; exit 1 ;;
    esac
    ;;
esac
# `ps ... status=running` is heal_if_down's running-container check; it prints $FAKE_DOCKER_PS
# and exits $FAKE_DOCKER_PS_RC.
if [ "$1" = ps ]; then
  case " $* " in *" status=running "*) printf '%s\\n' "${FAKE_DOCKER_PS:-}"; exit "${FAKE_DOCKER_PS_RC:-0}" ;; esac
  exit 0
fi
if [ "$1" = pull ]; then
  case "${FAKE_DOCKER_PULL:-ok}" in
    ok) echo "$3"; exit 0 ;;
    missing) echo "Error response from daemon: manifest unknown" >&2; exit 1 ;;
    *) echo "Error response from daemon: denied" >&2; exit 1 ;;
  esac
fi
exit 0
"""

# Exit codes for successive curl calls, one per line in $FAKE_CURL_PLAN;
# 0 once the plan runs out.
FAKE_CURL = """#!/usr/bin/env bash
printf 'curl %s\\n' "$*" >>"$FAKE_CALLS"
code=0
if [ -s "$FAKE_CURL_PLAN" ]; then
  code="$(head -n 1 "$FAKE_CURL_PLAN")"
  sed -i 1d "$FAKE_CURL_PLAN"
fi
exit "$code"
"""

FAKE_LOGGER = """#!/usr/bin/env bash
printf '%s %s\\n' "$(basename "$0")" "$*" >>"$FAKE_CALLS"
"""

# systemctl: logged like FAKE_LOGGER; `is-active` prints $FAKE_UNIT_STATE (active when unset).
FAKE_SYSTEMCTL = """#!/usr/bin/env bash
printf 'systemctl %s\\n' "$*" >>"$FAKE_CALLS"
[ "$1" != is-active ] || printf '%s\\n' "${FAKE_UNIT_STATE:-active}"
"""

FAILING = """#!/usr/bin/env bash
printf '%s %s\\n' "$(basename "$0")" "$*" >>"$FAKE_CALLS"
exit 1
"""

# The busy count the tests use (AE_AUTO_UPDATE_BUSY): the next line of
# $FAKE_BUSY_PLAN while it has one, else $FAKE_BUSY, 0 when unset. It records
# nothing, so the call lists stay as they were.
FAKE_BUSY = """#!/usr/bin/env bash
if [ -n "${FAKE_BUSY_PLAN:-}" ] && [ -s "$FAKE_BUSY_PLAN" ]; then
  head -n 1 "$FAKE_BUSY_PLAN"
  sed -i 1d "$FAKE_BUSY_PLAN"
  exit 0
fi
printf '%s\\n' "${FAKE_BUSY:-0}"
"""

# The deploy hold the tests use (AE_AUTO_UPDATE_DEPLOY_HOLD): the next line of
# $FAKE_HOLD_PLAN while it has one, else $FAKE_HOLD, `none` when unset, so a
# test can make the hold appear between the pass's two checks. A line
# `exit:N` exits N with nothing on stdout, as the CLI does for a corrupt
# file. It records nothing, so the call lists stay as they were.
# The deploy request reader the tests use (AE_AUTO_UPDATE_DEPLOY_REQUEST): `peek` prints
# $FAKE_REQUEST_PEEK and `take TAG` prints $FAKE_REQUEST_TAKE, `none` when unset. It records
# the verb in $FAKE_REQUEST_LOG when set, and nothing in the call list, so the call lists stay.
FAKE_REQUEST = """#!/usr/bin/env bash
[ -z "${FAKE_REQUEST_LOG:-}" ] || printf '%s\\n' "$*" >>"$FAKE_REQUEST_LOG"
case "$1" in
  peek)
    # $FAKE_REQUEST_AT: the epoch the request was written; like the real CLI, `peek <epoch>`
    # prints pending only for a request written after <epoch>.
    if [ -n "${FAKE_REQUEST_AT:-}" ]; then
      if [ "$FAKE_REQUEST_AT" -gt "${2:-0}" ]; then echo pending; else echo none; fi
    else
      printf '%s\\n' "${FAKE_REQUEST_PEEK:-none}"
    fi
    ;;
  *) printf '%s\\n' "${FAKE_REQUEST_TAKE:-none}" ;;
esac
exit "${FAKE_REQUEST_RC:-0}"
"""

FAKE_HOLD = """#!/usr/bin/env bash
[ -z "${FAKE_HOLD_LOG:-}" ] || echo read >>"$FAKE_HOLD_LOG"
if [ -n "${FAKE_HOLD_PLAN:-}" ] && [ -s "$FAKE_HOLD_PLAN" ]; then
  line="$(head -n 1 "$FAKE_HOLD_PLAN")"
  sed -i 1d "$FAKE_HOLD_PLAN"
else
  line="${FAKE_HOLD:-none}"
fi
case "$line" in
  exit:*) echo "ae deploy hold: the hold file is broken" >&2; exit "${line#exit:}" ;;
esac
printf '%s\\n' "$line"
"""

# A host rebuild that records which commit the checkout was on when it ran.
REBUILD_AT_HEAD = """#!/usr/bin/env bash
printf 'rebuild-host HEAD=%s\\n' "$(git -C "$AE_AUTO_UPDATE_REPO" rev-parse HEAD)" >>"$FAKE_CALLS"
"""

# The script sleeps only between git retries. The fake records the call and,
# when $FAKE_SLEEP_CLEARS names a file, removes it: the other git process
# finishing while the pass waits.
FAKE_SLEEP = """#!/usr/bin/env bash
printf 'sleep %s\\n' "$*" >>"$FAKE_CALLS"
[ -z "${FAKE_SLEEP_CLEARS:-}" ] || rm -f "$FAKE_SLEEP_CLEARS"
"""

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}


class Box:
    """A throwaway origin, a developer clone that tags releases and a box clone."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.origin = tmp / "origin.git"
        self.dev = tmp / "dev"
        self.box = tmp / "box"
        self.state = tmp / "state"
        self.settings = tmp / "server.env"
        self.calls_log = tmp / "calls.log"
        self.curl_plan = tmp / "curl-plan"
        self.bin = bin_dir = tmp / "bin"
        bin_dir.mkdir()
        for name, body in {
            "docker": FAKE_DOCKER,
            "curl": FAKE_CURL,
            "systemctl": FAKE_SYSTEMCTL,
            "rebuild-host": FAKE_LOGGER,
            "rebuild-host-broken": FAILING,
            "rebuild-host-at-head": REBUILD_AT_HEAD,
            "dump-broken": FAILING,
            "sleep": FAKE_SLEEP,
            "busy": FAKE_BUSY,
            "hold": FAKE_HOLD,
            "request": FAKE_REQUEST,
        }.items():
            path = bin_dir / name
            path.write_text(body)
            path.chmod(0o755)
        secrets = tmp / "omnigent-ae.env"
        secrets.write_text("POSTGRES_PASSWORD=test-only\n")
        self.settings.write_text(
            f"OMNIGENT_IMAGE_TAG=ae-v0.13.0.1\nAE_IMAGE={IMAGE}\n"
            "OMNIGENT_PORT=8010\nOMNIGENT_AUTH_ENABLED=1\n"
        )
        self.env = {
            **os.environ,
            **GIT_ENV,
            "HOME": str(tmp),
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "AE_SERVER_SETTINGS": str(self.settings),
            "AE_SERVER_SECRETS": str(secrets),
            "AE_AUTO_UPDATE_STATE": str(self.state),
            "AE_AUTO_UPDATE_REPO": str(self.box),
            "AE_AUTO_UPDATE_HOST_REBUILD": str(bin_dir / "rebuild-host"),
            "AE_AUTO_UPDATE_BUSY": str(bin_dir / "busy"),
            "AE_AUTO_UPDATE_DEPLOY_HOLD": str(bin_dir / "hold"),
            "AE_AUTO_UPDATE_DEPLOY_REQUEST": str(bin_dir / "request"),
            # The wrap-up call has its own tests; every other test keeps the plain wait.
            "AE_AUTO_UPDATE_WRAPUP_S": "0",
            # Tests run failing passes back to back; the backoff has its own tests.
            "AE_AUTO_UPDATE_FAIL_BACKOFF": "0",
            # The drafter context check has its own tests; every other test skips it.
            "AE_AUTO_UPDATE_DRAFTER_SCRIPT": "",
            # Restarting a dead server has its own tests; every other test keeps it off.
            "AE_AUTO_UPDATE_SERVER_UNIT": "",
            "FAKE_CALLS": str(self.calls_log),
            "FAKE_CURL_PLAN": str(self.curl_plan),
        }
        self.git(tmp, "init", "--quiet", "--bare", "--initial-branch=main", str(self.origin))
        self.git(tmp, "clone", "--quiet", str(self.origin), str(self.dev))
        self.git(self.dev, "checkout", "--quiet", "-b", "main")
        self.release("ae-v0.13.0.1")
        self.git(tmp, "clone", "--quiet", str(self.origin), str(self.box))

    def git(self, cwd: Path, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, name: str = "change", content: str | None = None) -> None:
        (self.dev / name).write_text(content if content is not None else os.urandom(8).hex())
        self.git(self.dev, "add", name)
        self.git(self.dev, "commit", "--quiet", "-m", f"Change {name}.")

    def release(self, tag: str, *, branch: str = "main") -> None:
        """Commit on BRANCH, tag it and push both, as a release would."""
        if branch != "main":
            self.git(self.dev, "checkout", "--quiet", "-B", branch)
        self.commit()
        self.git(self.dev, "tag", tag)
        self.git(self.dev, "push", "--quiet", "origin", branch, tag)
        if branch != "main":
            self.git(self.dev, "checkout", "--quiet", "main")

    def run(self, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT)],
            env={**self.env, **env},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def tag(self) -> str:
        for line in self.settings.read_text().splitlines():
            if line.startswith("OMNIGENT_IMAGE_TAG="):
                return line.split("=", 1)[1]
        raise AssertionError("no OMNIGENT_IMAGE_TAG line")

    def last(self) -> str:
        return (self.state / "last").read_text()

    def calls(self) -> list[str]:
        return self.calls_log.read_text().splitlines() if self.calls_log.exists() else []

    def compose_ups(self) -> list[str]:
        return [c for c in self.calls() if c.startswith("docker compose") and " up -d" in c]


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


def test_no_new_tag_is_a_quiet_noop(box: Box) -> None:
    result = box.run()
    assert result.returncode == 0, result.stderr
    assert "from=ae-v0.13.0.1 to=ae-v0.13.0.1 result=noop" in box.last()
    assert not any(c.startswith("docker") for c in box.calls())
    assert not (box.state / "log").exists(), "a no-op does not grow the log"


def test_the_image_name_comes_from_the_settings_file(box: Box) -> None:
    # 2026-10-21, https://github.com/analyticendeavors/omnigent-ae-public/issues/13:
    # AE_IMAGE in config/server.env names the package, so a fork's box pulls its
    # own image without editing the script.
    box.settings.write_text(box.settings.read_text().replace(IMAGE, "ghcr.io/someone/fork"))
    box.release("ae-v0.13.0.2")
    result = box.run()
    assert result.returncode == 0, result.stderr
    assert "docker pull --quiet ghcr.io/someone/fork:ae-v0.13.0.2" in box.calls()


def test_missing_image_name_stops_before_anything_changes(box: Box) -> None:
    box.settings.write_text(
        "".join(
            line
            for line in box.settings.read_text().splitlines(keepends=True)
            if not line.startswith("AE_IMAGE=")
        )
    )
    box.release("ae-v0.13.0.2")
    result = box.run()
    assert result.returncode != 0
    assert "has no AE_IMAGE line" in result.stderr
    assert box.tag() == "ae-v0.13.0.1"
    assert not any(c.startswith("docker") for c in box.calls())


def test_tag_not_yet_published_waits_and_changes_nothing(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_DOCKER_PULL="missing")
    assert result.returncode == 0, result.stderr
    assert "result=waiting" in box.last()
    assert box.tag() == "ae-v0.13.0.1"
    assert box.compose_ups() == []
    assert not (box.state / "previous").exists()


def test_new_tag_deploys_and_passes_health(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run()
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "from=ae-v0.13.0.1 to=ae-v0.13.0.2 result=ok" in box.last()
    assert (box.state / "log").read_text() == box.last()
    assert (box.state / "previous").read_text().strip() == "ae-v0.13.0.1"
    # last-ok is the newest deploy that finished: the server's fleet snapshot reads its time.
    assert (box.state / "last-ok").read_text().strip().endswith("result=ok")
    assert f"docker pull --quiet {IMAGE}:ae-v0.13.0.2" in box.calls()
    assert len(box.compose_ups()) == 1
    # compose.sh hands both env files and both compose files to docker compose.
    up = box.compose_ups()[0]
    assert f"--env-file {box.settings}" in up and "docker-compose.override.yml" in up
    health = [c for c in box.calls() if c.startswith("curl")]
    assert len(health) == 1
    for flag in ("--retry 12", "--retry-delay 5", "--retry-all-errors", "--fail", "--max-time 10"):
        assert flag in health[0]
    assert health[0].endswith("http://127.0.0.1:8010/health")
    # The checkout followed main to the release.
    assert box.git(box.box, "rev-parse", "HEAD") == box.git(box.dev, "rev-parse", "main")
    # No upstream pin moved, so the host is left alone.
    assert not any(c.startswith(("rebuild-host", "systemctl")) for c in box.calls())
    # The next pass sees nothing to do.
    assert box.run().returncode == 0
    assert "result=noop" in box.last()


def test_highest_tag_wins_by_version_sort(box: Box) -> None:
    box.release("ae-v0.13.0.9")
    box.release("ae-v0.13.0.10")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.10"


def test_health_failure_rolls_back_and_is_not_retried(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    box.curl_plan.write_text("22\n0\n")
    result = box.run()
    assert result.returncode == 1
    assert "AUTO-UPDATE rolled-back" in result.stderr
    assert box.tag() == "ae-v0.13.0.1"
    assert "to=ae-v0.13.0.2 result=rolled-back" in box.last()
    assert "result=rolled-back" in (box.state / "log").read_text()
    assert (box.state / "failed").read_text().strip() == "ae-v0.13.0.2"
    assert not (box.state / "last-ok").exists(), "a rolled-back deploy is not a release"
    assert len(box.compose_ups()) == 2

    box.calls_log.unlink()
    again = box.run()
    assert again.returncode == 0, again.stderr
    assert "result=skipped" in box.last()
    assert box.calls() == [], "a rolled-back tag is not pulled or deployed again"

    # A newer tag moves on, and success clears the marker.
    box.release("ae-v0.13.0.3")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.3"
    assert not (box.state / "failed").exists()


def test_failed_rollback_says_the_server_is_down(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    box.curl_plan.write_text("22\n22\n")
    result = box.run()
    assert result.returncode == 1
    assert "result=rollback-failed" in box.last()
    assert "DOWN" in result.stderr
    assert box.tag() == "ae-v0.13.0.1"


def test_tag_not_on_main_is_refused(box: Box) -> None:
    box.release("ae-v0.13.0.2", branch="side")
    result = box.run()
    assert result.returncode == 1
    assert "result=refused" in box.last() and "not on origin/main" in box.last()
    assert box.tag() == "ae-v0.13.0.1"
    assert not any(c.startswith("docker") for c in box.calls())


def test_pull_error_other_than_missing_fails_loudly(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_DOCKER_PULL="denied")
    assert result.returncode == 1
    assert "result=pull-failed" in box.last() and "docker login ghcr.io" in box.last()
    assert box.tag() == "ae-v0.13.0.1"
    assert box.compose_ups() == []


def test_pin_holds_an_older_tag(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.2"
    box.state.joinpath("pin").write_text("ae-v0.13.0.1\n")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.1"
    box.release("ae-v0.13.0.3")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.1", "a pin wins over a newer tag"
    assert "result=noop" in box.last()


def _release_touching(box: Box, path: str, tag: str) -> None:
    (box.dev / path).parent.mkdir(parents=True, exist_ok=True)
    box.commit(path)
    box.git(box.dev, "tag", tag)
    box.git(box.dev, "push", "--quiet", "origin", "main", tag)


def test_upstream_pin_move_rebuilds_the_host(box: Box) -> None:
    box.commit("upstream.lock", "UPSTREAM_TAG=v0.14.0\n")
    box.git(box.dev, "tag", "ae-v0.14.0.1")
    box.git(box.dev, "push", "--quiet", "origin", "main", "ae-v0.14.0.1")
    result = box.run()
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.14.0.1"
    calls = box.calls()
    assert "rebuild-host " in calls
    assert "systemctl --user restart ae-omnigent-host.service" in calls


# ── the host stays up for a release it does not load (2026-12-02) ──────────
#
# deploy/host-code-moved.py reads the two pinned submodule commits. These tests
# give the box a real submodule (a local repository named in .gitmodules) so
# the pass runs the same git commands as on the box.

UPSTREAM_TREE = {
    "omnigent/__init__.py": "",
    "omnigent/host/__init__.py": "",
    "omnigent/host/runner.py": "def go():\n    from omnigent.server.routes import used_by_host\n",
    "omnigent/server/__init__.py": "",
    "omnigent/server/routes/__init__.py": "",
    "omnigent/server/routes/used_by_host.py": "from . import helper_of_used\nX = 1\n",
    "omnigent/server/routes/helper_of_used.py": "Y = 1\n",
    "omnigent/server/routes/lonely.py": "Z = 1\n",
    "web/src/app.ts": "export const a = 1;\n",
    "docs/guide.md": "one\n",
}
LOCK = (
    "UPSTREAM_REPO=https://example.invalid/up.git\nUPSTREAM_TAG=v0.18.0\n"
    "UPSTREAM_SHA=aaaa\nAE_FORK=https://example.invalid/fork.git\nAE_BRANCH=ae/v0.18.0\n"
    "AE_BRANCH_SHA=bbbb\nPATCH_COUNT=1\n"
)


POLICIES_INIT = "packages/ae_omni_policies/src/ae_omni_policies/__init__.py"


class Pinned:
    """A Box whose repository pins a local submodule at upstream/, deployed once."""

    def __init__(self, box: Box) -> None:
        self.box = box
        self.up = box.tmp / "up"
        self.n = 2
        box.env["GIT_ALLOW_PROTOCOL"] = "file"
        box.git(box.tmp, "init", "--quiet", "--initial-branch=main", str(self.up))
        self.up_commit(UPSTREAM_TREE)
        (box.dev / ".gitmodules").write_text(
            f'[submodule "upstream"]\n\tpath = upstream\n\turl = {self.up}\n'
        )
        (box.dev / "upstream.lock").write_text(LOCK)
        box.git(box.dev, "add", ".gitmodules", "upstream.lock")
        # The helper walks the policies sources too and answers moved without any (2026-12-03).
        self.release(None, **{POLICIES_INIT: ""})
        assert box.run().returncode == 0
        box.calls_log.unlink(missing_ok=True)

    def up_commit(self, files: dict[str, str | None]) -> str:
        """A commit in the submodule repository; None deletes a file."""
        for name, body in files.items():
            path = self.up / name
            if body is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        self.box.git(self.up, "add", "-A")
        self.box.git(self.up, "commit", "--quiet", "--allow-empty", "-m", "up change")
        return self.box.git(self.up, "rev-parse", "HEAD")

    def release(self, sha: str | None, **outer: str) -> str:
        """Tag a release that pins SHA (None: the submodule's head)."""
        box = self.box
        sha = sha or box.git(self.up, "rev-parse", "HEAD")
        box.git(box.dev, "update-index", "--add", "--cacheinfo", f"160000,{sha},upstream")
        for name, body in outer.items():
            (box.dev / name).parent.mkdir(parents=True, exist_ok=True)
            (box.dev / name).write_text(body)
            box.git(box.dev, "add", name)
        tag = f"ae-v0.13.0.{self.n}"
        self.n += 1
        box.commit("release-note")
        box.git(box.dev, "tag", tag)
        box.git(box.dev, "push", "--quiet", "origin", "main", tag)
        return tag

    def deploy(
        self, files: dict[str, str | None], **outer: str
    ) -> subprocess.CompletedProcess[str]:
        self.release(self.up_commit(files), **outer)
        return self.box.run()


@pytest.fixture
def pinned(box: Box) -> Pinned:
    return Pinned(box)


def _host_calls(box: Box) -> list[str]:
    return [c for c in box.calls() if c.startswith(("rebuild-host", "systemctl"))]


def _helper(
    args: list[str], env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["python3", str(HELPER), *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_a_lock_that_only_lost_patch_count_leaves_the_host_up(pinned: Pinned) -> None:
    # PATCH_COUNT left upstream.lock on 2026-12-15; the first deploy after that
    # must not read the missing line as a lock change (it would restart the host).
    lock = LOCK.replace("PATCH_COUNT=1\n", "")
    assert "PATCH_COUNT" not in lock
    result = pinned.deploy({"docs/guide.md": "two\n"}, **{"upstream.lock": lock})
    assert result.returncode == 0, result.stderr
    assert pinned.box.tag() == "ae-v0.13.0.3"
    assert _host_calls(pinned.box) == []


def test_a_web_only_upstream_bump_leaves_the_host_up(pinned: Pinned) -> None:
    # The pin lines of upstream.lock move with the pointer and do not count.
    lock = LOCK.replace("AE_BRANCH_SHA=bbbb", "AE_BRANCH_SHA=cccc").replace(
        "PATCH_COUNT=1", "PATCH_COUNT=2"
    )
    result = pinned.deploy(
        {"web/src/app.ts": "export const a = 2;\n", "docs/guide.md": "two\n"},
        **{"upstream.lock": lock},
    )
    assert result.returncode == 0, result.stderr
    assert pinned.box.tag() == "ae-v0.13.0.3"
    assert _host_calls(pinned.box) == []
    assert "the host stays up for ae-v0.13.0.3: host not moved" in result.stdout
    assert len(pinned.box.compose_ups()) == 1, "the server container is still redeployed"


def test_a_server_module_no_host_code_imports_leaves_the_host_up(pinned: Pinned) -> None:
    result = pinned.deploy(
        {
            "omnigent/server/routes/lonely.py": "Z = 2\n",
            "omnigent/server/tests/test_x.py": "pass\n",
        }
    )
    assert result.returncode == 0, result.stderr
    assert _host_calls(pinned.box) == []


def test_a_server_module_a_runner_imports_rebuilds_the_host(pinned: Pinned) -> None:
    result = pinned.deploy(
        {"omnigent/server/routes/used_by_host.py": "from . import helper_of_used\nX = 2\n"}
    )
    assert result.returncode == 0, result.stderr
    assert "rebuild-host " in pinned.box.calls()
    assert "systemctl --user restart ae-omnigent-host.service" in pinned.box.calls()


def test_a_server_module_reached_through_another_server_module_rebuilds_the_host(
    pinned: Pinned,
) -> None:
    result = pinned.deploy({"omnigent/server/routes/helper_of_used.py": "Y = 2\n"})
    assert result.returncode == 0, result.stderr
    assert "rebuild-host " in pinned.box.calls()


def test_a_non_server_upstream_file_rebuilds_the_host(pinned: Pinned) -> None:
    pinned.deploy({"omnigent/host/runner.py": "def go():\n    pass\n"})
    assert "rebuild-host " in pinned.box.calls()


def test_a_dependency_file_change_rebuilds_the_host(pinned: Pinned) -> None:
    pinned.deploy({"web/pyproject.toml": "[project]\nname = 'x'\n"})
    assert "rebuild-host " in pinned.box.calls()


def test_an_upstream_lock_change_beyond_the_pin_rebuilds_the_host(pinned: Pinned) -> None:
    pinned.deploy(
        {"web/src/app.ts": "export const a = 3;\n"},
        **{"upstream.lock": LOCK.replace("v0.18.0\n", "v0.19.0\n", 1)},
    )
    assert "rebuild-host " in pinned.box.calls()


def test_a_policies_tests_only_change_leaves_the_host_up(pinned: Pinned) -> None:
    # 2026-12-02: ae-v0.18.0.438 to .439 restarted the host for a change under tests/.
    tag = pinned.release(
        None,
        **{
            "packages/ae_omni_policies/tests/test_x.py": "pass\n",
            "packages/ae_omni_policies/README.md": "words\n",
        },
    )
    assert pinned.box.run().returncode == 0
    assert pinned.box.tag() == tag
    assert _host_calls(pinned.box) == []


def test_a_policies_source_change_still_rebuilds_the_host(pinned: Pinned) -> None:
    pinned.release(None, **{"packages/ae_omni_policies/src/ae_omni_policies/x.py": "X = 1\n"})
    assert pinned.box.run().returncode == 0
    assert "rebuild-host " in pinned.box.calls()


def test_a_missing_submodule_commit_fails_safe_to_moved(pinned: Pinned) -> None:
    # The new pin names a commit the submodule does not have (and cannot fetch): moved.
    box = pinned.box
    old = box.git(box.dev, "rev-parse", "HEAD")
    box.git(box.dev, "update-index", "--cacheinfo", f"160000,{'1' * 40},upstream")
    box.commit("note-2")
    box.git(box.dev, "push", "--quiet", "origin", "main")
    box.git(box.box, "fetch", "--quiet", "--no-recurse-submodules", "origin")
    done = _helper([str(box.box), old, "origin/main"], box.env)
    assert done.returncode == 0, done.stdout
    assert f"upstream commit {'1' * 12} is not in the submodule" in done.stdout


def test_runtime_markdown_in_upstream_rebuilds_the_host(pinned: Pinned) -> None:
    # Review round 1, 2026-12-02: the package ships SKILL.md and AGENTS.md and the runtime
    # loads them, so Markdown is docs only under docs/, tests/, web/ or at the root.
    pinned.deploy({"examples/x/skills/y/SKILL.md": "skill\n"})
    assert "rebuild-host " in pinned.box.calls()
    pinned.box.calls_log.unlink()
    pinned.deploy({"omnigent/onboarding/agent/AGENTS.md": "agent\n"})
    assert "rebuild-host " in pinned.box.calls()


def test_docs_markdown_in_upstream_leaves_the_host_up(pinned: Pinned) -> None:
    result = pinned.deploy({"README.md": "root\n", "docs/a/b.md": "doc\n", "web/notes.md": "w\n"})
    assert result.returncode == 0, result.stderr
    assert _host_calls(pinned.box) == []


def test_a_root_pyproject_change_rebuilds_the_host(pinned: Pinned) -> None:
    pinned.deploy({"pyproject.toml": "[project]\nname = 'x'\n"})
    assert "rebuild-host " in pinned.box.calls()


# 2026-12-03: the host venv installs packages/ae_omni_policies, so a server module that only
# policies code imports is host code too. A release first adds the policies module, then a
# server-only bump changes the server module it imports.
POLICIES_SRC = "packages/ae_omni_policies/src/ae_omni_policies"


# Server modules only policies code reaches: solo (imported as `from omnigent.server import
# solo`, the form the real policies modules use) and chain_a, which imports chain_b.
POLICIES_ONLY_SERVER = {
    "omnigent/server/solo.py": "S = 1\n",
    "omnigent/server/routes/chain_a.py": "from . import chain_b\n",
    "omnigent/server/routes/chain_b.py": "B = 1\n",
}


@pytest.mark.parametrize(
    ("body", "changed"),
    [
        ("from omnigent.server.routes import lonely\n", "omnigent/server/routes/lonely.py"),
        (
            "def go():\n    from omnigent.server.routes.lonely import Z\n    return Z\n",
            "omnigent/server/routes/lonely.py",
        ),
        ("from omnigent.server import solo\n", "omnigent/server/solo.py"),
        ('HANDLER = "omnigent.server.routes.lonely:Z"\n', "omnigent/server/routes/lonely.py"),
        ("from omnigent.server.routes import chain_a\n", "omnigent/server/routes/chain_b.py"),
    ],
    ids=["top-level", "inside-a-function", "from-server-import", "module-attr-string", "two-hops"],
)
def test_a_server_module_only_policies_code_imports_rebuilds_the_host(
    pinned: Pinned, body: str, changed: str
) -> None:
    pinned.release(
        pinned.up_commit(POLICIES_ONLY_SERVER), **{f"{POLICIES_SRC}/uses_server.py": body}
    )
    assert pinned.box.run().returncode == 0
    pinned.box.calls_log.unlink(missing_ok=True)
    result = pinned.deploy({changed: "# changed\n"})
    assert result.returncode == 0, result.stderr
    assert "rebuild-host " in pinned.box.calls()
    assert "systemctl --user restart ae-omnigent-host.service" in pinned.box.calls()


def test_policies_code_that_imports_another_server_module_still_leaves_the_host_up(
    pinned: Pinned,
) -> None:
    pinned.release(
        None,
        **{f"{POLICIES_SRC}/uses_server.py": "from omnigent.server.routes import used_by_host\n"},
    )
    assert pinned.box.run().returncode == 0
    pinned.box.calls_log.unlink(missing_ok=True)
    result = pinned.deploy({"omnigent/server/routes/lonely.py": "Z = 3\n"})
    assert result.returncode == 0, result.stderr
    assert _host_calls(pinned.box) == []


def test_a_release_without_policies_sources_fails_safe_to_moved(pinned: Pinned) -> None:
    # Review fix 2026-12-03: git ls-tree answers nothing for a missing path, so without this
    # check a release with no package sources would walk no policies roots at all.
    box = pinned.box
    box.git(box.dev, "rm", "--quiet", "-r", "packages")
    pinned.release(None)
    assert box.run().returncode == 0
    box.calls_log.unlink(missing_ok=True)
    pinned.deploy({"omnigent/server/routes/lonely.py": "Z = 5\n"})
    assert "rebuild-host " in box.calls()


def test_a_policies_file_that_does_not_parse_fails_safe_to_moved(pinned: Pinned) -> None:
    pinned.release(None, **{f"{POLICIES_SRC}/broken.py": "def (:\n"})
    assert pinned.box.run().returncode == 0
    pinned.box.calls_log.unlink(missing_ok=True)
    pinned.deploy({"omnigent/server/routes/lonely.py": "Z = 4\n"})
    assert "rebuild-host " in pinned.box.calls()


# The helper's answer is trusted only as exit 10 plus a first line "host not moved:"
# (review round 1, 2026-12-02: Python exits 1 on a startup failure).
STUBS = {
    "stay-up": "#!/usr/bin/env bash\necho 'host not moved: stub'\nexit 10\n",
    "crash-1": "#!/usr/bin/env bash\necho 'Traceback (most recent call last):'\nexit 1\n",
    "crash-1-marker": "#!/usr/bin/env bash\necho 'host not moved: stub'\nexit 1\n",
    "exit-2": "#!/usr/bin/env bash\necho 'host not moved: stub'\nexit 2\n",
    "exit-0": "#!/usr/bin/env bash\necho 'host not moved: stub'\nexit 0\n",
    "no-marker": "#!/usr/bin/env bash\necho 'all is well'\nexit 10\n",
    "silent": "#!/usr/bin/env bash\nexit 10\n",
    "late-marker": "#!/usr/bin/env bash\necho 'noise'\necho 'host not moved: stub'\nexit 10\n",
}


def _stubbed_pass(box: Box, stub: str | None) -> subprocess.CompletedProcess[str]:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    if stub is None:
        path = str(box.tmp / "no-such-helper")  # exit 127 from timeout
    else:
        file = box.bin / f"helper-{stub}"
        file.write_text(STUBS[stub])
        file.chmod(0o755)
        path = str(file)
    return box.run(AE_AUTO_UPDATE_HOST_CODE_MOVED=path)


def test_a_helper_that_answers_exit_10_with_the_marker_leaves_the_host_up(box: Box) -> None:
    result = _stubbed_pass(box, "stay-up")
    assert result.returncode == 0, result.stderr
    assert _host_calls(box) == []
    assert "the host stays up for ae-v0.13.0.2: host not moved: stub" in result.stdout


@pytest.mark.parametrize(
    "stub",
    ["crash-1", "crash-1-marker", "exit-2", "exit-0", "no-marker", "silent", "late-marker", None],
)
def test_any_other_helper_result_rebuilds_the_host(box: Box, stub: str | None) -> None:
    result = _stubbed_pass(box, stub)
    assert result.returncode == 0, result.stderr
    assert "rebuild-host " in box.calls()
    assert "the host stays up" not in result.stdout


def test_a_second_host_answer_never_restarts_the_host_the_wait_judged_up(box: Box) -> None:
    # Review fix 2026-12-04: the helper is asked once per pass. A second call that timed out or
    # answered moved would restart the host over the running turns the wait let through.
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    count = box.tmp / "helper-count"
    helper = box.bin / "helper-once"
    helper.write_text(
        "#!/usr/bin/env bash\n"
        f"echo x >>{count}\n"
        f'if [ "$(wc -l <{count})" -gt 1 ]; then exit 1; fi\n'
        "echo 'host not moved: stub'\nexit 10\n"
    )
    helper.chmod(0o755)
    result = box.run(AE_AUTO_UPDATE_HOST_CODE_MOVED=str(helper), FAKE_BUSY=_rows((2, ID_A)))
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2", box.last()
    assert _host_calls(box) == []
    assert count.read_text().count("x") == 1, "asked once per pass"
    assert (box.state / "host-verdict").read_text().split()[2] == "stays"


def test_the_helper_fails_safe_on_bad_arguments_and_refs(tmp_path: Path) -> None:
    for args in ([], [str(tmp_path), "nope", "nada"]):
        done = _helper(args)
        assert done.returncode == 0, done.stdout
        assert done.stdout.startswith("host moved:")


def test_the_helper_and_the_script_agree_on_the_host_paths() -> None:
    script = re.search(r"^HOST_PATHS=\((.*)\)$", SCRIPT.read_text(), re.MULTILINE)
    assert script is not None
    spec = importlib.util.spec_from_file_location("host_code_moved", HELPER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert tuple(script.group(1).split()) == module.HOST_PATHS


def test_host_rebuild_survives_a_waiting_pass(box: Box) -> None:
    # 2026-09-24, ae-v0.13.0.8 (https://github.com/analyticendeavors/omnigent-ae/pull/26):
    # the first pass found the image unpublished and fast-forwarded the
    # checkout anyway; the pass that deployed then saw no checkout movement
    # and skipped the rebuild, so the host venv lacked the limits relay.
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    waiting = box.run(FAKE_DOCKER_PULL="missing")
    assert waiting.returncode == 0, waiting.stderr
    assert "result=waiting" in box.last()
    assert box.git(box.box, "rev-parse", "HEAD") == box.git(box.dev, "rev-parse", "main")
    deployed = box.run()
    assert deployed.returncode == 0, deployed.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "rebuild-host " in box.calls()
    assert "systemctl --user restart ae-omnigent-host.service" in box.calls()


def test_a_policies_change_rebuilds_the_host(box: Box) -> None:
    # The relay and the agents' MCP server run from the host venv, which
    # installs packages/ae_omni_policies, so a change there rebuilds it too.
    _release_touching(box, "packages/ae_omni_policies/src/limits_relay.py", "ae-v0.13.0.2")
    assert box.run().returncode == 0
    assert "rebuild-host " in box.calls()


def test_a_release_that_leaves_the_host_alone_does_not_rebuild(box: Box) -> None:
    _release_touching(box, "packages/ae_omni_extension/web/src/main.ts", "ae-v0.13.0.2")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.2"
    assert not any(c.startswith(("rebuild-host", "systemctl")) for c in box.calls())


def test_an_unknown_running_tag_rebuilds_the_host(box: Box) -> None:
    box.settings.write_text(box.settings.read_text().replace("ae-v0.13.0.1", "ae-v0.12.9.9"))
    box.release("ae-v0.13.0.2")
    assert box.run().returncode == 0
    assert "rebuild-host " in box.calls(), "no tag to compare against: rebuild to be safe"


def test_host_rebuild_has_uv_on_path(box: Box) -> None:
    # uv lives in ~/.local/bin (deploy/install-host.sh); a pass started by
    # hand, not by the unit that spells PATH out, must still find it.
    recorder = box.tmp / "bin" / "rebuild-host"
    recorder.write_text(
        '#!/usr/bin/env bash\nprintf \'rebuild-host PATH=%s\\n\' "$PATH" >>"$FAKE_CALLS"\n'
    )
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    assert box.run().returncode == 0
    rebuilds = [c for c in box.calls() if c.startswith("rebuild-host")]
    assert len(rebuilds) == 1
    assert f"{box.tmp}/.local/bin" in rebuilds[0].split("PATH=", 1)[1].split(":")


# ── trip hardening (2026-09-24) ────────────────────────────────────────────


def test_a_held_index_lock_is_retried_until_it_clears(box: Box) -> None:
    # 2026-09-24 19:00 PDT on the box: a session's `git status` held
    # .git/index.lock when the merge ran, and the pass failed with a record
    # blaming local commits that did not exist.
    box.release("ae-v0.13.0.2")
    lock = box.box / ".git" / "index.lock"
    lock.touch()
    result = box.run(FAKE_SLEEP_CLEARS=str(lock))
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "result=ok" in box.last()
    assert [c for c in box.calls() if c.startswith("sleep")] == ["sleep 2"]
    assert box.git(box.box, "rev-parse", "HEAD") == box.git(box.dev, "rev-parse", "main")


def test_a_lock_that_never_clears_records_gits_own_error(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    lock = box.box / ".git" / "index.lock"
    lock.touch()
    result = box.run(AE_AUTO_UPDATE_GIT_TRIES="3")
    assert result.returncode == 1
    last = box.last()
    assert "result=git-failed" in last
    # git says "fatal:" or "error:" depending on the step and the version.
    assert f": Unable to create '{lock}': File exists." in last
    assert re.search(r"failed in \S+: (fatal|error): Unable to create", last)
    assert "still held after 3 tries" in last
    assert "local commits" not in last, "the record quotes git instead of guessing"
    assert "\n" not in last.rstrip("\n"), "the record stays one line"
    assert len([c for c in box.calls() if c.startswith("sleep")]) == 2
    assert lock.exists(), "a lock file is never deleted"
    assert box.tag() == "ae-v0.13.0.1"
    assert box.compose_ups() == []


def test_a_git_failure_that_is_not_a_lock_fails_at_once_with_gits_line(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    # A local commit in the box checkout makes the fast-forward impossible.
    (box.box / "local").write_text("x")
    box.git(box.box, "add", "local")
    box.git(box.box, "commit", "--quiet", "-m", "Local change.")
    result = box.run()
    assert result.returncode == 1
    assert "result=git-failed" in box.last()
    assert "detail=git merge --ff-only origin/main failed" in box.last()
    assert "fatal:" in box.last()
    assert not any(c.startswith("sleep") for c in box.calls()), "only a held lock is retried"


def test_a_failed_host_rebuild_is_retried_by_a_noop_pass(box: Box) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    broken = box.run(AE_AUTO_UPDATE_HOST_REBUILD=str(box.bin / "rebuild-host-broken"))
    assert broken.returncode == 1
    assert "result=host-failed" in box.last()
    assert box.tag() == "ae-v0.13.0.2", "the server stays on the healthy new tag"
    pending = box.state / "host-pending"
    assert pending.read_text().strip() == "ae-v0.13.0.2"

    # Still broken on the next pass: the unit fails again, the marker stays.
    box.calls_log.unlink()
    again = box.run(AE_AUTO_UPDATE_HOST_REBUILD=str(box.bin / "rebuild-host-broken"))
    assert again.returncode == 1
    assert "result=host-failed" in box.last() and "failed again" in box.last()
    assert pending.exists()
    assert box.compose_ups() == [], "the retry deploys nothing"

    # Fixed: the noop pass rebuilds, restarts the host and clears the marker.
    box.calls_log.unlink()
    fixed = box.run()
    assert fixed.returncode == 0, fixed.stderr
    assert "rebuild-host " in box.calls()
    assert "systemctl --user restart ae-omnigent-host.service" in box.calls()
    assert not pending.exists()
    assert "result=host-ok" in (box.state / "log").read_text()
    assert "result=noop" in box.last()
    assert box.compose_ups() == []

    # And the pass after that has nothing left to retry.
    box.calls_log.unlink()
    assert box.run().returncode == 0
    assert box.calls() == []


def _last_failure(box: Box, *, ago: int, result: str = "pull-failed") -> str:
    box.state.mkdir(parents=True, exist_ok=True)
    when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))
    line = f"{when} from=ae-v0.13.0.1 to=ae-v0.13.0.2 result={result} detail=x\n"
    (box.state / "last").write_text(line)
    return line


def test_a_pass_soon_after_a_failure_backs_off_and_keeps_the_record(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    line = _last_failure(box, ago=60)
    result = box.run(AE_AUTO_UPDATE_FAIL_BACKOFF="600")
    assert result.returncode == 1, "the unit stays failed while it backs off"
    assert "backing off" in result.stderr and "pull-failed" in result.stderr
    assert box.last() == line, "the failure stays in last"
    assert box.calls() == [], "nothing is fetched, pulled or deployed"
    assert box.tag() == "ae-v0.13.0.1"
    assert (box.state / "last-pass").exists(), "the heartbeat still beats"


def test_a_pass_after_the_backoff_retries(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=601)
    result = box.run(AE_AUTO_UPDATE_FAIL_BACKOFF="600")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"


@pytest.mark.parametrize(
    "result", ["refused", "busy", "git-failed", "pull-failed", "dump-failed", "host-failed"]
)
def test_every_repeating_failure_backs_off(box: Box, result: str) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=30, result=result)
    run = box.run(AE_AUTO_UPDATE_FAIL_BACKOFF="600")
    assert run.returncode == 1 and "backing off" in run.stderr
    assert box.tag() == "ae-v0.13.0.1"


# fetch-failed is usually a blip; after rolled-back or rollback-failed a hotfix
# tag must deploy at once, so none of them hold the next pass back.
@pytest.mark.parametrize(
    "result",
    ["noop", "waiting", "deferred", "ok", "fetch-failed", "rolled-back", "rollback-failed"],
)
def test_other_results_do_not_back_off(box: Box, result: str) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=30, result=result)
    assert box.run(AE_AUTO_UPDATE_FAIL_BACKOFF="600").returncode == 0
    assert box.tag() == "ae-v0.13.0.2"


@pytest.mark.parametrize(
    "record",
    ["", "garbage\n", "not-a-time from=x to=y result=busy\n"],
    ids=["empty", "one-word", "bad-time"],
)
def test_a_malformed_last_record_never_backs_off(box: Box, record: str) -> None:
    box.release("ae-v0.13.0.2")
    box.state.mkdir(parents=True, exist_ok=True)
    (box.state / "last").write_text(record)
    run = box.run(AE_AUTO_UPDATE_FAIL_BACKOFF="600")
    assert run.returncode == 0, run.stderr
    assert box.tag() == "ae-v0.13.0.2"


def test_a_failure_stamped_in_the_future_does_not_back_off(box: Box) -> None:
    # The clock was stepped back after the failure was recorded.
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=-300, result="dump-failed")
    assert box.run(AE_AUTO_UPDATE_FAIL_BACKOFF="600").returncode == 0
    assert box.tag() == "ae-v0.13.0.2"


def test_a_zero_backoff_retries_at_once(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=10, result="dump-failed")
    assert box.run(AE_AUTO_UPDATE_FAIL_BACKOFF="0").returncode == 0
    assert box.tag() == "ae-v0.13.0.2"


# ── waiting for quiet (2026-10-17) ─────────────────────────────────────────


def test_a_session_mid_turn_defers_the_deploy_until_quiet(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    head = box.git(box.box, "rev-parse", "HEAD")
    busy = box.run(FAKE_BUSY="2")
    assert busy.returncode == 0, busy.stderr
    assert "to=ae-v0.13.0.2 result=deferred" in box.last()
    assert "2 session(s) mid-turn" in box.last() and "goes ahead anyway at" in box.last()
    assert box.tag() == "ae-v0.13.0.1"
    assert box.git(box.box, "rev-parse", "HEAD") == head, "nothing moves, the checkout included"
    assert not any(c.startswith("docker") for c in box.calls())
    # The clock runs from the running tag, so a newer merge cannot reset it.
    assert (box.state / "deferred").read_text().split()[0] == "ae-v0.13.0.1"
    assert not (box.state / "log").exists(), "a deferral does not grow the log"
    assert "No such file" not in busy.stderr

    quiet = box.run()
    assert quiet.returncode == 0, quiet.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "result=ok" in box.last()
    assert not (box.state / "deferred").exists()


def _claude_status(
    box: Box,
    pid: int,
    status: str,
    *,
    runner: bool = True,
    recorded_start: int | None = 5000,
    actual_start: int = 5000,
    json_pid: int | None = None,
    env_pad: int = 0,
    launch: str = "conv1",
) -> dict[str, str]:
    """Write a Claude status file for PID and its /proc entries; returns the env pointing at them.

    ``recorded_start`` is the file's ``procStart`` (``None`` leaves it out), ``actual_start``
    field 22 of the fake ``/proc/<pid>/stat``, ``json_pid`` the file's ``pid`` (PID by
    default), ``env_pad`` bytes of padding after the launch variable in the environ and
    ``launch`` the launch variable's value (the OmniGent session the runner started).
    """
    sessions, proc = box.tmp / "claude-sessions", box.tmp / "proc"
    sessions.mkdir(exist_ok=True)
    started = "" if recorded_start is None else f',"procStart":"{recorded_start}"'
    (sessions / f"{pid}.json").write_text(
        f'{{"pid":{pid if json_pid is None else json_pid}{started},'
        f'"pidDomain":"linux:x","kind":"interactive","status":"{status}"}}'
    )
    (proc / str(pid)).mkdir(parents=True, exist_ok=True)
    var = f"OMNIGENT_TERMINAL_LAUNCH_SESSION_ID={launch}\0" if runner else ""
    pad = f"PAD={'x' * env_pad}\0" if env_pad else ""
    (proc / str(pid) / "environ").write_text(f"{var}{pad}HOME=/home/x\0TERM=xterm\0")
    fields = " ".join(["0"] * 18)
    (proc / str(pid) / "stat").write_text(f"{pid} (claude (x)) S {fields} {actual_start} 0 0\n")
    (proc / "stat").write_text(f"cpu 1 2 3\nbtime {int(time.time()) - 600}\n")
    return {"AE_AUTO_UPDATE_CLAUDE_SESSIONS": str(sessions), "AE_AUTO_UPDATE_PROC": str(proc)}


def test_a_background_shell_defers_a_deploy_that_restarts_the_host(box: Box) -> None:
    # 2026-11-23: a planner ended its turn waiting on a run_in_background render,
    # read idle, and the 00:57Z host restart killed the render.
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    env = _claude_status(box, 4242, "shell")
    result = box.run(**env)
    assert result.returncode == 0, result.stderr
    assert "to=ae-v0.13.0.2 result=deferred" in box.last()
    assert "1 session(s) mid-turn (1 of them waiting on a background shell" in box.last()
    assert box.tag() == "ae-v0.13.0.1"

    (box.tmp / "claude-sessions" / "4242.json").write_text('{"pid":4242,"status":"idle"}')
    quiet = box.run(**env)
    assert quiet.returncode == 0, quiet.stderr
    assert box.tag() == "ae-v0.13.0.2"


@pytest.mark.parametrize("case", ["server-only", "server-only-busy", "not-runner", "dead"])
def test_a_background_shell_does_not_count_when_it_would_survive(box: Box, case: str) -> None:
    # A server-only deploy leaves runners, their shells and their subagents alone; a Claude
    # started by hand does not die with the host; a dead pid's file is stale.
    if case.startswith("server-only"):
        box.release("ae-v0.13.0.2")
    else:
        _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    env = _claude_status(
        box, 4242, "busy" if case == "server-only-busy" else "shell", runner=case != "not-runner"
    )
    if case == "dead":
        shutil.rmtree(box.tmp / "proc" / "4242")
    result = box.run(**env)
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2", box.last()


@pytest.mark.parametrize("case", ["other-start", "other-pid", "written-before-start"])
def test_a_stale_status_file_on_a_reused_pid_does_not_count(box: Box, case: str) -> None:
    # A Claude that died left "shell" in its file; a newer process got the same pid.
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    if case == "other-start":
        env = _claude_status(box, 4242, "shell", recorded_start=5000, actual_start=9000)
    elif case == "other-pid":
        env = _claude_status(box, 4242, "shell", json_pid=4243)
    else:
        # No procStart: the file is older than the process (btime is 600 s ago, start 590 s).
        env = _claude_status(box, 4242, "shell", recorded_start=None, actual_start=1000)
        old = time.time() - 3600
        os.utime(box.tmp / "claude-sessions" / "4242.json", (old, old))
    result = box.run(**env)
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2", box.last()


@pytest.mark.parametrize("case", ["no-proc-start", "large-environ"])
def test_a_live_background_shell_still_counts(box: Box, case: str) -> None:
    # A file without procStart written after its process started; an environ far past a
    # pipe buffer, where a reader that stops at the first match must not lose the count.
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    if case == "no-proc-start":
        env = _claude_status(box, 4242, "shell", recorded_start=None, actual_start=1000)
    else:
        env = _claude_status(box, 4242, "shell", env_pad=300_000)
    result = box.run(**env)
    assert result.returncode == 0, result.stderr
    assert "result=deferred" in box.last()
    assert box.tag() == "ae-v0.13.0.1"


# ── server-only passes and background subagents (2026-12-04) ──────────────


def _rows(*rows: tuple[int, str]) -> str:
    """The default busy query's answer: one ``STATUS|\\xID`` line per session mid-turn."""
    return "\n".join(f"{state}|\\x{sid}" for state, sid in rows)


def test_a_server_only_pass_goes_ahead_over_running_turns(box: Box) -> None:
    # 2026-12-04: ae-v0.18.0.454 restarted only the server over a running turn, which kept going.
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY=_rows((2, ID_A), (2, ID_B)))
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2", box.last()
    assert (box.state / "host-verdict").read_text() == "ae-v0.13.0.1 ae-v0.13.0.2 stays\n"


def test_a_server_only_pass_waits_for_a_session_on_an_approval(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY=_rows((2, ID_A), (3, ID_B)))
    assert result.returncode == 0, result.stderr
    assert "result=deferred" in box.last()
    assert (
        "1 session(s) waiting on an approval; running turns do not hold a server-only deploy"
        in box.last()
    )
    assert box.tag() == "ae-v0.13.0.1"


def test_a_host_pass_still_waits_for_running_turns(box: Box) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    result = box.run(FAKE_BUSY=_rows((2, ID_A)))
    assert result.returncode == 0, result.stderr
    assert "result=deferred" in box.last() and "1 session(s) mid-turn;" in box.last()
    assert box.tag() == "ae-v0.13.0.1"
    assert (box.state / "host-verdict").read_text() == "ae-v0.13.0.1 ae-v0.13.0.2 restart\n"


def test_a_bare_count_still_holds_a_server_only_pass(box: Box) -> None:
    # The root gate's `omnigent busy` verb answers a bare count, which names no statuses.
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY="1")
    assert result.returncode == 0, result.stderr
    assert "result=deferred" in box.last() and "1 session(s) mid-turn;" in box.last()


@pytest.mark.parametrize("busy", ["0", ""])
def test_a_background_subagent_defers_a_host_pass(box: Box, busy: str) -> None:
    # A turn ended with a run_in_background subagent still running: the status file stays
    # "busy" while the server row reads idle, and a host restart kills the subagent.
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    env = _claude_status(box, 4242, "busy", launch=f"conv_{ID_A}")
    result = box.run(FAKE_BUSY=busy, **env)
    assert result.returncode == 0, result.stderr
    assert "result=deferred" in box.last()
    assert "1 of them waiting on a background shell or subagent" in box.last()
    assert box.tag() == "ae-v0.13.0.1"


@pytest.mark.parametrize("launch", [f"conv_{ID_A}", ID_A.upper(), "-".join([ID_A[:8], ID_A[8:]])])
def test_a_busy_status_file_is_not_counted_twice(box: Box, launch: str) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    env = _claude_status(box, 4242, "busy", launch=launch)
    result = box.run(FAKE_BUSY=_rows((2, ID_A)), **env)
    assert result.returncode == 0, result.stderr
    assert "1 session(s) mid-turn;" in box.last(), box.last()
    assert "of them waiting" not in box.last()


def test_a_busy_status_file_of_another_session_counts_beside_the_rows(box: Box) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    env = _claude_status(box, 4242, "busy", launch=f"conv_{ID_B}")
    result = box.run(FAKE_BUSY=_rows((2, ID_A)), **env)
    assert result.returncode == 0, result.stderr
    assert "2 session(s) mid-turn (1 of them waiting on a background shell" in box.last()


def test_a_background_shell_defers_the_pending_host_retry(box: Box) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    broken = box.run(AE_AUTO_UPDATE_HOST_REBUILD=str(box.bin / "rebuild-host-broken"))
    assert "result=host-failed" in box.last(), broken.stderr
    box.calls_log.unlink()
    result = box.run(**_claude_status(box, 4242, "shell"))
    assert result.returncode == 0, result.stderr
    out = result.stdout + result.stderr
    assert "result=deferred" in out and "waiting on a background shell" in out
    assert not any(c.startswith("rebuild-host") for c in box.calls())


def test_a_tag_that_waited_past_the_limit_deploys_anyway(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    started = int(time.time()) - 7201
    (box.state).mkdir(exist_ok=True)
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {started}\n")
    result = box.run(FAKE_BUSY="1")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "going ahead anyway" in result.stdout + result.stderr
    assert not (box.state / "deferred").exists(), "a deploy that lands clears the clock"


def test_a_newer_tag_keeps_the_clock_and_the_limit_can_be_set(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    since = int(time.time()) - 600
    (box.state).mkdir(exist_ok=True)
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {since}\n")
    waiting = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_MAX_DEFER="900")
    assert waiting.returncode == 0, waiting.stderr
    assert "to=ae-v0.13.0.2 result=deferred" in box.last()

    # A merge lands while the sessions stay busy: the wait it inherits is the
    # same ten minutes, not a fresh start.
    box.release("ae-v0.13.0.3")
    still = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_MAX_DEFER="900")
    assert "to=ae-v0.13.0.3 result=deferred" in box.last(), still.stderr
    assert (box.state / "deferred").read_text().split() == ["ae-v0.13.0.1", str(since)]

    done = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_MAX_DEFER="300")
    assert done.returncode == 0, done.stderr
    assert box.tag() == "ae-v0.13.0.3"


def _wait_state(box: Box, *, since_ago: int, last_pass_ago: int | None, name: str = "deferred"):
    now = int(time.time())
    box.state.mkdir(exist_ok=True)
    (box.state / name).write_text(f"ae-v0.13.0.1 {now - since_ago}\n")
    if last_pass_ago is not None:
        (box.state / "last-pass").write_text(f"{now - last_pass_ago}\n")
    return now


def test_no_heartbeat_never_restarts_the_wait(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    _wait_state(box, since_ago=7300, last_pass_ago=None)
    result = box.run(FAKE_BUSY="1")
    assert box.tag() == "ae-v0.13.0.2", result.stderr
    assert "starts again" not in result.stdout + result.stderr
    assert (box.state / "last-pass").read_text().strip().isdigit()


def test_a_pause_longer_than_the_gap_starts_the_wait_again(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    now = _wait_state(box, since_ago=3 * 3600, last_pass_ago=40 * 60)
    result = box.run(FAKE_BUSY="1")
    assert result.returncode == 0, result.stderr
    assert "to=ae-v0.13.0.2 result=deferred" in box.last()
    assert "no pass for 40 minutes" in result.stdout + result.stderr
    assert "starts again" in result.stdout + result.stderr
    assert box.tag() == "ae-v0.13.0.1"
    key, new_since = (box.state / "deferred").read_text().split()
    assert key == "ae-v0.13.0.1" and abs(int(new_since) - now) < 60
    assert abs(int((box.state / "last-pass").read_text()) - now) < 60


def test_regular_passes_keep_the_clock_past_the_limit(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    _wait_state(box, since_ago=7300, last_pass_ago=5 * 60)
    result = box.run(FAKE_BUSY="1")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "going ahead anyway" in result.stdout + result.stderr


def test_a_failing_pass_still_beats_the_heartbeat(box: Box) -> None:
    box.state.mkdir()
    box.git(box.box, "remote", "set-url", "origin", str(box.tmp / "gone.git"))
    old = int(time.time()) - 40 * 60
    (box.state / "last-pass").write_text(f"{old}\n")
    failed = box.run()
    assert "result=fetch-failed" in box.last(), failed.stderr
    assert int((box.state / "last-pass").read_text()) > old + 39 * 60

    # The next pass sees a short gap, so a long wait is not restarted.
    box.git(box.box, "remote", "set-url", "origin", str(box.tmp / "origin.git"))
    box.release("ae-v0.13.0.2")
    _wait_state(box, since_ago=7300, last_pass_ago=None)
    (box.state / "last-pass").write_text(f"{int(time.time()) - 5 * 60}\n")
    result = box.run(FAKE_BUSY="1")
    assert "starts again" not in result.stdout + result.stderr


def test_the_host_retry_wait_restarts_after_a_pause_too(box: Box) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    broken = box.run(AE_AUTO_UPDATE_HOST_REBUILD=str(box.bin / "rebuild-host-broken"))
    assert broken.returncode == 1
    now = int(time.time())
    (box.state / "deferred-host").write_text(f"ae-v0.13.0.2 {now - 3 * 3600}\n")
    (box.state / "last-pass").write_text(f"{now - 40 * 60}\n")
    busy = box.run(FAKE_BUSY="1")
    assert "starts again" in busy.stdout + busy.stderr
    key, new_since = (box.state / "deferred-host").read_text().split()
    assert key == "ae-v0.13.0.2" and abs(int(new_since) - now) < 60
    assert (box.state / "host-pending").exists()


@pytest.mark.parametrize("value", ["abc", "600"])
def test_a_bad_pause_gap_falls_back_to_thirty_minutes(box: Box, value: str) -> None:
    box.release("ae-v0.13.0.2")
    _wait_state(box, since_ago=3 * 3600, last_pass_ago=40 * 60)
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_PAUSE_GAP=value)
    out = result.stdout + result.stderr
    assert "using 1800" in out
    assert "starts again" in out, "the 40 minute gap still counts against 1800"


def test_a_pass_that_fails_after_the_limit_keeps_the_clock(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    since = int(time.time()) - 7300
    (box.state).mkdir(exist_ok=True)
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {since}\n")
    unpublished = box.run(FAKE_BUSY="1", FAKE_DOCKER_PULL="missing")
    assert unpublished.returncode == 0, unpublished.stderr
    assert "result=waiting" in box.last()
    assert (box.state / "deferred").read_text().split() == ["ae-v0.13.0.1", str(since)]

    published = box.run(FAKE_BUSY="1")
    assert published.returncode == 0, published.stderr
    assert box.tag() == "ae-v0.13.0.2", "no second two-hour wait"


def test_a_turn_started_during_the_pull_defers_before_the_tag_is_written(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    plan = box.tmp / "busy-plan"
    plan.write_text("0\n2\n")
    result = box.run(FAKE_BUSY_PLAN=str(plan))
    assert result.returncode == 0, result.stderr
    assert "result=deferred" in box.last()
    assert f"docker pull --quiet {IMAGE}:ae-v0.13.0.2" in box.calls()
    assert box.compose_ups() == []
    assert box.tag() == "ae-v0.13.0.1"
    assert not (box.state / "previous").exists()


def test_a_busy_clone_still_fails_loudly_while_sessions_are_mid_turn(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    box.git(box.box, "checkout", "--quiet", "-b", "someone-else")
    result = box.run(FAKE_BUSY="2")
    assert result.returncode == 1
    assert "result=busy" in box.last()


def test_a_count_that_hangs_times_out_and_deploys_as_before(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    real_sleep = shutil.which("sleep")
    assert real_sleep
    hang = box.bin / "busy-hangs"
    hang.write_text(f"#!/usr/bin/env bash\nexec {real_sleep} 30\n")
    hang.chmod(0o755)
    started = time.monotonic()
    result = box.run(AE_AUTO_UPDATE_BUSY=str(hang), AE_AUTO_UPDATE_BUSY_TIMEOUT="1")
    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 20
    assert box.tag() == "ae-v0.13.0.2"
    assert "could not count the sessions mid-turn" in result.stdout + result.stderr


def test_a_zero_limit_deploys_at_once_with_sessions_mid_turn(box: Box) -> None:
    # deploy/README.md, Day to day: the by-hand pass that does not wait.
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY="3", AE_AUTO_UPDATE_MAX_DEFER="0")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert not (box.state / "deferred").exists()


@pytest.mark.parametrize("busy", ["not a number", "-1", "2|zz", f"4|\\x{ID_A}"])
def test_a_count_that_is_not_a_number_deploys_as_before(box: Box, busy: str) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY=busy)
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "could not count the sessions mid-turn" in result.stdout + result.stderr


def test_a_failing_count_deploys_as_before(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(AE_AUTO_UPDATE_BUSY=str(box.bin / "dump-broken"))
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "could not count the sessions mid-turn" in result.stdout + result.stderr


def test_the_default_count_asks_postgres_for_running_sessions(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    rows = f"3|\\x{ID_A}\n2|\\x{ID_B}"
    result = box.run(AE_AUTO_UPDATE_BUSY="", FAKE_PSQL=rows)
    assert result.returncode == 0, result.stderr
    assert "1 session(s) waiting on an approval" in box.last()
    (query,) = [c for c in box.calls() if "psql" in c]
    assert " exec -T postgres " in query
    assert "SELECT live_status, id FROM" in query
    assert "live_status IN (2, 3)" in query and "runner_last_seen >=" in query
    assert "- 300" in query
    assert box.tag() == "ae-v0.13.0.1"


def test_a_pending_host_rebuild_waits_for_quiet_too(box: Box) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    broken = box.run(AE_AUTO_UPDATE_HOST_REBUILD=str(box.bin / "rebuild-host-broken"))
    assert broken.returncode == 1
    pending = box.state / "host-pending"
    assert pending.exists()

    box.calls_log.unlink()
    log_before = (box.state / "log").read_text()
    busy = box.run(FAKE_BUSY="1")
    assert busy.returncode == 0, busy.stderr
    out = busy.stdout + busy.stderr
    assert "result=deferred" in out and "host rebuild pending" in out
    assert (box.state / "log").read_text() == log_before, "a deferral does not grow the log"
    assert not any(c.startswith(("rebuild-host", "systemctl")) for c in box.calls())
    assert pending.exists()
    assert (box.state / "deferred-host").read_text().split()[0] == "ae-v0.13.0.2"

    box.calls_log.unlink(missing_ok=True)
    quiet = box.run()
    assert quiet.returncode == 0, quiet.stderr
    assert "systemctl --user restart ae-omnigent-host.service" in box.calls()
    assert not pending.exists()
    assert not (box.state / "deferred-host").exists()


def _rebuild_heads(box: Box) -> list[str]:
    return [c.split("HEAD=", 1)[1] for c in box.calls() if c.startswith("rebuild-host HEAD=")]


def test_a_pending_rebuild_never_builds_from_a_newer_checkout(box: Box) -> None:
    # Review of 2026-09-24: the retry ran at the end of the pass, after the
    # fast-forward, so a pass waiting for tag B's image rebuilt the host from
    # B's code while the server still ran A, and cleared host-pending.
    broken = {"AE_AUTO_UPDATE_HOST_REBUILD": str(box.bin / "rebuild-host-broken")}
    at_head = {"AE_AUTO_UPDATE_HOST_REBUILD": str(box.bin / "rebuild-host-at-head")}
    pending = box.state / "host-pending"
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    assert box.run(**broken).returncode == 1
    assert pending.read_text().strip() == "ae-v0.13.0.2"

    # B is merged, its image not built yet. The retry still fails, and the
    # pass fast-forwards to B after it.
    _release_touching(box, "upstream.lock", "ae-v0.13.0.3")
    b = box.git(box.dev, "rev-parse", "ae-v0.13.0.3^{commit}")
    waiting = box.run(FAKE_DOCKER_PULL="missing", **broken)
    assert waiting.returncode == 1, "a failed retry fails a pass that deploys nothing"
    assert "result=host-failed" in box.last()
    assert box.git(box.box, "rev-parse", "HEAD") == b
    assert box.tag() == "ae-v0.13.0.2"

    # The rebuild works again, but the checkout now carries B's host code
    # and the server runs A: no rebuild, host-pending stays, the log says why.
    box.calls_log.unlink()
    deferred = box.run(FAKE_DOCKER_PULL="missing", **at_head)
    assert deferred.returncode == 0, deferred.stderr
    assert _rebuild_heads(box) == [], "never built from B while A runs"
    assert pending.exists()
    log = (box.state / "log").read_text()
    assert "result=host-deferred" in log and "not the running tag ae-v0.13.0.2" in log
    assert "result=waiting" in box.last()

    # B's image lands: the deploy rebuilds from B and clears the marker.
    box.calls_log.unlink()
    assert box.run(**at_head).returncode == 0
    assert box.tag() == "ae-v0.13.0.3"
    assert _rebuild_heads(box) == [b]
    assert not pending.exists()


def test_a_pending_rebuild_runs_before_the_fast_forward(box: Box) -> None:
    at_head = {"AE_AUTO_UPDATE_HOST_REBUILD": str(box.bin / "rebuild-host-at-head")}
    box.state.mkdir()
    (box.state / "host-pending").write_text("ae-v0.13.0.1\n")
    a = box.git(box.box, "rev-parse", "HEAD")
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    result = box.run(FAKE_DOCKER_PULL="missing", **at_head)
    assert result.returncode == 0, result.stderr
    assert _rebuild_heads(box) == [a], "built from the running tag's checkout, not B's"
    assert not (box.state / "host-pending").exists()
    assert "result=host-ok" in (box.state / "log").read_text()
    assert box.git(box.box, "rev-parse", "HEAD") != a, "then the pass moves on to B"


def test_a_fetch_failure_does_not_block_a_pending_rebuild(box: Box) -> None:
    box.state.mkdir()
    (box.state / "host-pending").write_text("ae-v0.13.0.1\n")
    box.git(box.box, "remote", "set-url", "origin", str(box.tmp / "gone.git"))
    result = box.run()
    assert result.returncode == 1
    assert "result=fetch-failed" in box.last()
    assert "rebuild-host " in box.calls()
    assert "systemctl --user restart ae-omnigent-host.service" in box.calls()
    assert not (box.state / "host-pending").exists()
    assert "result=host-ok" in (box.state / "log").read_text()


def test_a_failed_host_restart_is_pending_too(box: Box) -> None:
    (box.bin / "systemctl").write_text(FAILING)
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    assert box.run().returncode == 1
    assert (box.state / "host-pending").read_text().strip() == "ae-v0.13.0.2"


def _dumps(box: Box) -> list[Path]:
    return sorted((box.state / "dumps").glob("omnigent-*.sql.gz"))


def test_an_upstream_move_dumps_the_database_before_up(box: Box) -> None:
    dumps = box.state / "dumps"
    dumps.mkdir(parents=True)
    for day in ("01", "02", "03"):
        (dumps / f"omnigent-2026-01-{day}T000000Z-ae-v0.12.0.1.sql.gz").write_text("old")
    _release_touching(box, "upstream.lock", "ae-v0.14.0.1")
    result = box.run()
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.14.0.1"
    calls = box.calls()
    dump_at = next(i for i, c in enumerate(calls) if " exec -T postgres " in c)
    up_at = next(i for i, c in enumerate(calls) if " up -d" in c)
    assert dump_at < up_at, "the dump comes before the new image starts"
    # The same command shape as deploy/backup-omnigent.sh, through compose.sh.
    assert f"--env-file {box.settings}" in calls[dump_at]
    assert "pg_dump --no-owner --no-privileges" in calls[dump_at]
    names = [p.name for p in _dumps(box)]
    assert len(names) == 3, "the newest three are kept"
    assert "omnigent-2026-01-01T000000Z-ae-v0.12.0.1.sql.gz" not in names
    newest = _dumps(box)[-1]
    assert newest.name.endswith("-ae-v0.13.0.1.sql.gz"), "named for the tag it belongs to"
    assert subprocess.run(
        ["gzip", "-dc", str(newest)], capture_output=True, text=True, check=True
    ).stdout.startswith("CREATE TABLE fake_dump")
    assert newest.stat().st_mode & 0o777 == 0o600
    assert dumps.stat().st_mode & 0o777 == 0o700
    assert not list(dumps.glob("*.tmp"))


def test_an_ae_only_release_takes_no_dump(box: Box) -> None:
    _release_touching(box, "packages/ae_omni_extension/web/src/main.ts", "ae-v0.13.0.2")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.2"
    assert not any(" exec " in c for c in box.calls())
    assert not (box.state / "dumps").exists()


@pytest.mark.parametrize(
    ("env", "reason"),
    [
        ({"FAKE_DOCKER_EXEC": "fail"}, "exited non-zero"),
        ({"FAKE_DOCKER_EXEC": "empty"}, "is empty"),
        ({"AE_AUTO_UPDATE_DUMP": "dump-broken"}, "exited non-zero"),
    ],
    ids=["compose-exec-fails", "empty-dump", "override-fails"],
)
def test_a_failed_dump_blocks_the_deploy(box: Box, env: dict[str, str], reason: str) -> None:
    env = {k: str(box.bin / v) if k == "AE_AUTO_UPDATE_DUMP" else v for k, v in env.items()}
    _release_touching(box, "upstream.lock", "ae-v0.14.0.1")
    result = box.run(**env)
    assert result.returncode == 1
    assert "AUTO-UPDATE dump-failed" in result.stderr
    last = box.last()
    assert "result=dump-failed" in last and reason in last and "nothing was deployed" in last
    assert "result=dump-failed" in (box.state / "log").read_text()
    assert box.tag() == "ae-v0.13.0.1"
    assert box.compose_ups() == []
    assert not (box.state / "previous").exists()
    assert not (box.state / "failed").exists(), "the tag is tried again on the next pass"
    assert _dumps(box) == [] and not list((box.state / "dumps").glob("*.tmp"))
    if "AE_AUTO_UPDATE_DUMP" in env:
        assert "dump-broken " in box.calls()


def test_hold_upstream_holds_an_upstream_move_and_lets_ae_only_tags_through(box: Box) -> None:
    box.state.mkdir()
    hold = box.state / "hold-upstream"
    hold.touch()

    # Same upstream part (0.13.0): deploys as usual.
    box.release("ae-v0.13.0.2")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.2"

    # The upstream part moves (0.13.0 to 0.14.0): held, nothing touched.
    box.calls_log.unlink()
    head_before = box.git(box.box, "rev-parse", "HEAD")
    _release_touching(box, "upstream.lock", "ae-v0.14.0.1")
    held = box.run()
    assert held.returncode == 0, held.stderr
    assert box.tag() == "ae-v0.13.0.2"
    last = box.last()
    assert "to=ae-v0.14.0.1 result=held" in last
    assert "from 0.13.0 to 0.14.0" in last and f"rm {hold}" in last
    assert box.calls() == [], "no pull, no dump, no deploy"
    assert box.git(box.box, "rev-parse", "HEAD") == head_before, "the checkout stays put"
    assert not (box.state / "failed").exists()
    assert "result=held" not in (box.state / "log").read_text(), "a hold does not grow the log"

    # Lifted: the held tag deploys on the next pass, dump first.
    hold.unlink()
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.14.0.1"
    assert len(_dumps(box)) == 1


def test_a_held_pass_still_retries_a_pending_host_rebuild(box: Box) -> None:
    box.state.mkdir()
    (box.state / "hold-upstream").touch()
    (box.state / "host-pending").write_text("ae-v0.13.0.1\n")
    _release_touching(box, "upstream.lock", "ae-v0.14.0.1")
    assert box.run().returncode == 0
    assert "rebuild-host " in box.calls()
    assert not (box.state / "host-pending").exists()
    assert "result=held" in box.last()


def test_runbook_documents_the_hold_and_the_dump_restore() -> None:
    text = (ROOT / "deploy" / "README.md").read_text()
    assert "~/.omnigent-ae-auto-update/hold-upstream" in text
    assert "~/.omnigent-ae-auto-update/dumps" in text
    assert "host-pending" in text


def test_overlapping_pass_exits_at_once(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    box.state.mkdir()
    with (box.state / "lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = box.run()
    assert result.returncode == 0
    assert "another auto-update pass is running" in result.stdout
    assert box.tag() == "ae-v0.13.0.1"
    assert box.calls() == []


def test_script_never_uses_sudo_or_reads_the_secrets_itself() -> None:
    code = [line for line in SCRIPT.read_text().splitlines() if not line.lstrip().startswith("#")]
    body = "\n".join(code)
    # The one sudo is the root hardening gate, called as `sudo -n "$AE_GATE" VERB` and only when
    # /usr/local/sbin/ae-gate is installed.
    assert all('sudo -n "$AE_GATE"' in line for line in code if "sudo" in line)
    assert "/secure/env" not in body
    assert "flock -n" in body


# ── the deploy hold (2026-10-19) ───────────────────────────────────────────


def _held(seconds: int = 3600, by: str = "owner") -> tuple[str, str]:
    until = int(time.time()) + seconds
    return f"held {until} {by}", time.strftime("%H:%MZ", time.gmtime(until))


def test_a_new_tag_while_held_records_on_hold_and_moves_nothing(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    head = box.git(box.box, "rev-parse", "HEAD")
    box.state.mkdir()
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {int(time.time()) - 600}\n")
    line, ends = _held()
    result = box.run(FAKE_HOLD=line)
    assert result.returncode == 0, result.stderr
    last = box.last()
    assert "from=ae-v0.13.0.1 to=none result=on-hold" in last
    assert f"held until {ends} by owner" in last
    assert box.tag() == "ae-v0.13.0.1"
    assert box.calls() == [], "no pull, no compose, no rebuild"
    assert box.git(box.box, "rev-parse", "HEAD") == head, "the checkout stays put"
    assert box.git(box.box, "tag", "--list", "ae-v0.13.0.2") == "", "not even fetched"
    assert not (box.state / "deferred").exists(), "the busy wait starts fresh after"
    assert not (box.state / "previous").exists()
    assert not (box.state / "log").exists(), "a hold does not grow the log"


def test_a_held_pass_leaves_a_pending_host_rebuild_alone(box: Box) -> None:
    box.state.mkdir()
    (box.state / "host-pending").write_text("ae-v0.13.0.1\n")
    (box.state / "deferred-host").write_text(f"ae-v0.13.0.1 {int(time.time()) - 600}\n")
    result = box.run(FAKE_HOLD=_held()[0])
    assert result.returncode == 0, result.stderr
    assert "result=on-hold" in box.last()
    assert not any(c.startswith(("rebuild-host", "systemctl")) for c in box.calls())
    assert (box.state / "host-pending").exists()
    assert not (box.state / "deferred-host").exists()

    # Lifted: the next pass rebuilds as before.
    assert box.run().returncode == 0
    assert "rebuild-host " in box.calls()
    assert not (box.state / "host-pending").exists()


# ── chat holds (2026-12-11): a chat holds for itself, a server-only release goes ahead ──


def _chat_held(session: str = "conv_1") -> tuple[str, str]:
    line, ends = _held(3600, "owner")
    return f"chat {session}\n{line}", ends


def test_a_chat_hold_lets_a_server_only_release_through(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_HOLD=_chat_held()[0])
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2", box.last()
    assert "chat conv_1 holds deploys until" in result.stdout + result.stderr
    assert "chat hold conv_1 skipped: ae-v0.13.0.2 is a server-only release" in (
        result.stdout + result.stderr
    )


def test_a_chat_hold_stops_a_host_moving_release_and_names_the_chat(box: Box) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    box.state.mkdir()
    (box.state / "deferred-host").write_text(f"ae-v0.13.0.1 {int(time.time()) - 600}\n")
    line, ends = _chat_held()
    result = box.run(FAKE_HOLD=line)
    assert result.returncode == 0, result.stderr
    last = box.last()
    assert "to=ae-v0.13.0.2 result=on-hold" in last
    assert f"chat conv_1 holds deploys until {ends}" in last
    assert "Admin Center" not in last
    assert box.tag() == "ae-v0.13.0.1"
    assert (box.state / "host-verdict").read_text() == "ae-v0.13.0.1 ae-v0.13.0.2 restart\n"
    assert not (box.state / "deferred-host").exists()
    assert not any(c.startswith("rebuild-host") for c in box.calls()), "no host restart"

    # Lifted (the chat went idle): the next pass deploys it.
    done = box.run()
    assert done.returncode == 0, done.stderr
    assert box.tag() == "ae-v0.13.0.2"


def test_a_chat_hold_skips_the_pending_host_retry(box: Box) -> None:
    box.state.mkdir()
    (box.state / "host-pending").write_text("ae-v0.13.0.1\n")
    result = box.run(FAKE_HOLD=_chat_held()[0])
    assert result.returncode == 0, result.stderr
    assert not any(c.startswith(("rebuild-host", "systemctl")) for c in box.calls())
    assert (box.state / "host-pending").exists()


def test_an_owner_hold_still_ends_the_pass_for_a_server_only_release(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_HOLD=_held()[0])
    assert result.returncode == 0, result.stderr
    assert "result=on-hold" in box.last() and "(Admin Center, Deploys)" in box.last()
    assert box.tag() == "ae-v0.13.0.1" and box.calls() == []


def test_noise_before_an_owner_hold_is_not_a_chat_hold(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_HOLD="chat is not an id line\n" + _held()[0])
    assert result.returncode == 0, result.stderr
    assert "result=on-hold" in box.last() and box.tag() == "ae-v0.13.0.1"


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        ("exit:2", "(exit 2)"),
        ("garbage", "(got: garbage)"),
        ("held soon owner", "(got: held soon owner)"),
        ("held 123", "(got: held 123)"),
    ],
)
def test_a_hold_that_cannot_be_read_deploys_with_a_note(box: Box, answer: str, says: str) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_HOLD=answer)
    assert result.returncode == 0, result.stderr
    out = result.stdout + result.stderr
    assert f"could not read the deploy hold {says}; going ahead as if there were none" in out
    assert box.tag() == "ae-v0.13.0.2"
    assert "result=ok" in box.last()


def test_a_hold_read_that_hangs_times_out_and_deploys(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    real_sleep = shutil.which("sleep")
    assert real_sleep
    hang = box.bin / "hold-hangs"
    hang.write_text(f"#!/usr/bin/env bash\nexec {real_sleep} 30\n")
    hang.chmod(0o755)
    started = time.monotonic()
    result = box.run(AE_AUTO_UPDATE_DEPLOY_HOLD=str(hang), AE_AUTO_UPDATE_BUSY_TIMEOUT="1")
    assert result.returncode == 0, result.stderr
    assert time.monotonic() - started < 20
    assert "could not read the deploy hold (no answer in 1s)" in result.stdout + result.stderr
    assert box.tag() == "ae-v0.13.0.2"


@pytest.mark.parametrize("answer", ["none", "expired"])
def test_no_hold_or_an_expired_one_deploys_as_before(box: Box, answer: str) -> None:
    box.release("ae-v0.13.0.2")
    line = _held(-60)[0] if answer == "expired" else answer
    result = box.run(FAKE_HOLD=line)
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "result=ok" in box.last()
    assert "deploy hold" not in result.stdout + result.stderr


def test_a_hold_set_during_the_pull_stops_before_the_tag_is_written(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    box.state.mkdir()
    # Sessions busy past the limit: the second wait goes ahead, and the hold
    # still stops the pass, taking the old clock with it.
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {int(time.time()) - 7300}\n")
    (box.state / "deferred-host").write_text(f"ae-v0.13.0.1 {int(time.time()) - 600}\n")
    line, ends = _held(7200, "member")
    plan = box.tmp / "hold-plan"
    plan.write_text(f"none\n{line}\n")
    result = box.run(FAKE_HOLD_PLAN=str(plan), FAKE_BUSY="1")
    assert result.returncode == 0, result.stderr
    last = box.last()
    assert "to=ae-v0.13.0.2 result=on-hold" in last
    assert f"ae-v0.13.0.2 deploys after the hold set by member ends at {ends}" in last
    assert f"docker pull --quiet {IMAGE}:ae-v0.13.0.2" in box.calls()
    assert box.compose_ups() == []
    assert box.tag() == "ae-v0.13.0.1"
    assert not (box.state / "previous").exists()
    assert not (box.state / "deferred").exists()
    assert not (box.state / "deferred-host").exists(), "the second check clears both clocks"

    # Lifted: the next pass deploys the tag it already pulled.
    done = box.run()
    assert done.returncode == 0, done.stderr
    assert box.tag() == "ae-v0.13.0.2"


def test_after_a_hold_busy_sessions_get_a_fresh_two_hours(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    box.state.mkdir()
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {int(time.time()) - 7300}\n")
    assert box.run(FAKE_HOLD=_held()[0], FAKE_BUSY="1").returncode == 0
    assert "result=on-hold" in box.last()

    now = int(time.time())
    result = box.run(FAKE_BUSY="1")
    assert result.returncode == 0, result.stderr
    assert "to=ae-v0.13.0.2 result=deferred" in box.last()
    assert "going ahead anyway" not in result.stdout + result.stderr
    key, since = (box.state / "deferred").read_text().split()
    assert key == "ae-v0.13.0.1" and abs(int(since) - now) < 60
    assert box.tag() == "ae-v0.13.0.1"


def test_the_default_hold_read_asks_the_server_through_compose(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    line, ends = _held()
    result = box.run(AE_AUTO_UPDATE_DEPLOY_HOLD="", FAKE_HOLD_EXEC=line)
    assert result.returncode == 0, result.stderr
    assert f"held until {ends} by owner" in box.last(), "the last stdout line counts"
    (read,) = [c for c in box.calls() if "deploy_hold" in c]
    assert " exec -T omnigent python -m ae_omni_policies.deploy_hold" in read
    assert box.tag() == "ae-v0.13.0.1"


# ── the user units ─────────────────────────────────────────────────────────


def _unit(path: Path) -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(strict=True, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    parser.read_string(path.read_text())
    return parser


def test_user_units_are_the_expected_set() -> None:
    assert sorted(p.name for p in USER_UNITS.iterdir()) == [
        "ae-approval-summary.service",
        "ae-host-config-sync@.service",
        "ae-host-config-sync@.timer",
        "ae-limits-refresh.service",
        "ae-omnigent-auto-update.service",
        "ae-omnigent-auto-update.timer",
        "ae-omnigent-box-health.service",
        "ae-omnigent-box-health.timer",
        "ae-omnigent-host-container@.service",
        "ae-omnigent-host-relink.service",
        "ae-omnigent-limits.service",
        "ae-omnigent-limits.timer",
        "ae-omnigent-model-watch.service",
        "ae-omnigent-model-watch.timer",
        "ae-omnigent-secrets-meta.service",
        "ae-omnigent-secrets-meta.timer",
        "ae-omnigent-social.service",
        "ae-omnigent-social.timer",
        "ae-rocky-tts.service",
        "ae-secret-store.service",
        "ae-tmp-litter-sweep.service",
        "ae-tmp-litter-sweep.timer",
    ]


def test_secret_store_unit_serves_a_private_socket_and_loads_the_vault_name() -> None:
    service = _unit(USER_UNITS / "ae-secret-store.service")["Service"]
    assert service["UMask"] == "0077"
    assert service["EnvironmentFile"] == "-%h/deploy/omnigent-ae/config/host.env"
    assert "%h/.local/bin" in service["Environment"]
    assert service["ExecStart"].endswith(
        "-m ae_omni_policies.secret_store_bridge "
        "--socket %h/.local/state/ae-secret-store/store.sock"
    )


def test_limits_refresh_unit_serves_a_private_socket_and_loads_the_relays_env() -> None:
    service = _unit(USER_UNITS / "ae-limits-refresh.service")["Service"]
    assert service["Type"] == "simple"
    assert service["UMask"] == "0077"
    assert service["EnvironmentFile"] == "-%h/deploy/omnigent-ae/config/host.env"
    assert "%h/.local/node/bin" in service["Environment"]
    assert service["ExecStart"].endswith(
        "-m ae_omni_policies.limits_refresh_bridge "
        "--socket %h/.local/state/ae-limits-refresh/refresh.sock"
    )
    assert (
        _unit(USER_UNITS / "ae-limits-refresh.service")["Install"]["WantedBy"] == "default.target"
    )


def test_tmp_litter_sweep_units_run_only_the_sweep_every_six_hours() -> None:
    # The /tmp leftover sweep (deploy/README.md "/tmp leftover sweep", 2026-11-05): the
    # unit runs the one fixed --sweep mode and nothing else, as the user, never root.
    s = _unit(USER_UNITS / "ae-tmp-litter-sweep.service")
    assert s.get("Service", "Type") == "oneshot"
    assert s.get("Service", "ExecStart") == (
        "%h/.omnigent-host/venv/bin/python -m ae_omni_policies.box_cleanup --sweep"
    )
    assert s.get("Service", "EnvironmentFile") == "-%h/deploy/omnigent-ae/config/host.env"
    assert not s.has_option("Service", "User"), "a user unit names no User="
    assert not s.has_section("Install"), "the timer starts it"
    path = USER_UNITS / "ae-tmp-litter-sweep.timer"
    t = _unit(path)
    assert t.get("Timer", "OnCalendar") == "00/6:15"
    assert t.get("Timer", "Persistent") == "true"
    assert t.get("Install", "WantedBy") == "timers.target"
    assert "local time" in path.read_text()


def test_limits_relay_units_run_the_module_every_five_minutes() -> None:
    # The plan limits relay (docs/PLAN-LIMITS.md, 2026-09-24).
    s = _unit(USER_UNITS / "ae-omnigent-limits.service")
    assert s.get("Service", "Type") == "oneshot"
    assert s.get("Service", "ExecStart") == (
        "%h/.omnigent-host/venv/bin/python -m ae_omni_policies.limits_relay"
    )
    assert s.get("Service", "Environment").startswith(
        "PATH=%h/.omnigent-host/venv/bin:%h/.local/node/bin:"
    )
    assert s.get("Service", "EnvironmentFile") == "-%h/deploy/omnigent-ae/config/host.env"
    assert not s.has_option("Service", "User"), "a user unit names no User="
    assert not s.has_section("Install"), "the timer starts it"
    path = USER_UNITS / "ae-omnigent-limits.timer"
    t = _unit(path)
    assert t.get("Timer", "OnCalendar") == "*:0/5"
    assert t.get("Install", "WantedBy") == "timers.target"
    assert "local time" in path.read_text()


def test_box_health_relay_units_run_the_module_every_five_minutes() -> None:
    # The box health monitor (deploy/README.md "Box health relay", 2026-10-28).
    s = _unit(USER_UNITS / "ae-omnigent-box-health.service")
    assert s.get("Service", "Type") == "oneshot"
    assert s.get("Service", "ExecStart") == (
        "%h/.omnigent-host/venv/bin/python -m ae_omni_policies.box_health_relay"
    )
    assert s.get("Service", "EnvironmentFile") == "-%h/deploy/omnigent-ae/config/host.env"
    assert "/usr/bin" in s.get("Service", "Environment")
    assert (s.get("Service", "Nice"), s.get("Service", "IOSchedulingClass")) == ("10", "idle")
    assert s.get("Service", "TimeoutStartSec") == "4min"
    assert not s.has_option("Service", "User"), "a user unit names no User="
    assert not s.has_section("Install"), "the timer starts it"
    path = USER_UNITS / "ae-omnigent-box-health.timer"
    t = _unit(path)
    assert t.get("Timer", "OnCalendar") == "*:0/5"
    assert t.get("Timer", "RandomizedDelaySec") == "30"
    assert t.get("Timer", "OnBootSec") == "2min"
    assert t.get("Install", "WantedBy") == "timers.target"
    assert "local time" in path.read_text()


def test_model_watch_relay_units_run_the_module_every_six_hours() -> None:
    # The new-model watch (deploy/README.md "New-model watch", 2026-11-10).
    s = _unit(USER_UNITS / "ae-omnigent-model-watch.service")
    assert s.get("Service", "Type") == "oneshot"
    assert s.get("Service", "ExecStart") == (
        "%h/.omnigent-host/venv/bin/python -m ae_omni_policies.model_watch_relay"
    )
    assert s.get("Service", "Environment").startswith(
        "PATH=%h/.omnigent-host/venv/bin:%h/.local/node/bin:"
    )
    assert s.get("Service", "EnvironmentFile") == "-%h/deploy/omnigent-ae/config/host.env"
    assert not s.has_option("Service", "User"), "a user unit names no User="
    assert not s.has_section("Install"), "the timer starts it"
    path = USER_UNITS / "ae-omnigent-model-watch.timer"
    t = _unit(path)
    assert t.get("Timer", "OnCalendar") == "00/6:17"
    assert t.get("Timer", "RandomizedDelaySec") == "10min"
    assert t.get("Timer", "Persistent") == "true"
    assert t.get("Install", "WantedBy") == "timers.target"
    assert "local time" in path.read_text()


def test_secrets_meta_relay_units_run_the_module_daily() -> None:
    # The Server secrets list's expiry dates (deploy/README.md, 2026-10-23).
    s = _unit(USER_UNITS / "ae-omnigent-secrets-meta.service")
    assert s.get("Service", "Type") == "oneshot"
    assert s.get("Service", "ExecStart") == (
        "%h/.omnigent-host/venv/bin/python -m ae_omni_policies.secrets_relay"
    )
    # az lives in ~/.local/bin, which a systemd user session does not have.
    assert "%h/.local/bin" in s.get("Service", "Environment")
    assert s.get("Service", "EnvironmentFile") == "-%h/deploy/omnigent-ae/config/host.env"
    assert not s.has_option("Service", "User"), "a user unit names no User="
    assert not s.has_section("Install"), "the timer starts it"
    path = USER_UNITS / "ae-omnigent-secrets-meta.timer"
    t = _unit(path)
    assert t.get("Timer", "OnCalendar") == "*-*-* 06:15:00"
    assert t.get("Timer", "Persistent") == "true"
    assert t.get("Install", "WantedBy") == "timers.target"
    assert "local time" in path.read_text()


def test_social_relay_units_run_the_module_every_two_hours() -> None:
    # The Admin Center's Social card (deploy/README.md "Social card", 2026-11-06).
    s = _unit(USER_UNITS / "ae-omnigent-social.service")
    assert s.get("Service", "Type") == "oneshot"
    assert s.get("Service", "ExecStart") == (
        "%h/.omnigent-host/venv/bin/python -m ae_omni_policies.social_relay"
    )
    # node lives in ~/.local/node/bin, which a systemd user session does not have.
    assert "%h/.local/node/bin" in s.get("Service", "Environment")
    assert s.get("Service", "EnvironmentFile") == "-%h/deploy/omnigent-ae/config/host.env"
    assert not s.has_option("Service", "User"), "a user unit names no User="
    assert not s.has_section("Install"), "the timer starts it"
    path = USER_UNITS / "ae-omnigent-social.timer"
    t = _unit(path)
    assert t.get("Timer", "OnCalendar") == "*-*-* 00/2:05:00"
    assert t.get("Timer", "RandomizedDelaySec") == "5min"
    assert t.get("Timer", "Persistent") == "true"
    assert t.get("Install", "WantedBy") == "timers.target"
    assert "local time" in path.read_text()


def test_auto_update_service_is_a_user_oneshot_running_the_script() -> None:
    s = _unit(USER_UNITS / "ae-omnigent-auto-update.service")
    assert s.get("Unit", "Description")
    assert s.get("Service", "Type") == "oneshot"
    assert s.get("Service", "ExecStart") == "%h/deploy/omnigent-ae/deploy/auto-update.sh"
    assert s.get("Service", "Environment").startswith("PATH=%h/.local/bin:")
    assert s.has_option("Service", "TimeoutStartSec")
    assert not s.has_option("Service", "User"), "a user unit names no User="
    assert not s.has_section("Install"), "the timer starts it"


def test_auto_update_timer_every_minute_off_the_minute() -> None:
    path = USER_UNITS / "ae-omnigent-auto-update.timer"
    t = _unit(path)
    assert t.get("Timer", "OnCalendar") == "*-*-* *:*:30"
    # The systemd default AccuracySec (1min) would let one-minute passes merge.
    assert t.get("Timer", "AccuracySec") == "5s"
    assert not t.has_option("Timer", "RandomizedDelaySec")
    assert t.get("Install", "WantedBy") == "timers.target"
    assert "local time" in path.read_text(), "the schedule comment names the local time"


@pytest.mark.parametrize("unit", sorted(USER_UNITS.iterdir()), ids=lambda p: p.name)
def test_user_units_have_no_tabs_or_trailing_space(unit: Path) -> None:
    for line in unit.read_text().splitlines():
        assert "\t" not in line and not line.endswith(" "), f"{unit.name}: {line!r}"


# ── A busy checkout (2026-10-13, the move to a deploy clone) ───────────────


def test_a_checkout_on_another_branch_is_not_reset(box: Box) -> None:
    box.git(box.box, "checkout", "--quiet", "-b", "work")
    head = box.git(box.box, "rev-parse", "HEAD")
    box.release("ae-v0.13.0.2")
    result = box.run()
    assert result.returncode == 1
    assert "result=busy" in box.last()
    assert "is on work, not main" in box.last()
    assert box.git(box.box, "symbolic-ref", "--short", "HEAD") == "work"
    assert box.git(box.box, "rev-parse", "HEAD") == head
    assert box.tag() == "ae-v0.13.0.1"
    assert box.compose_ups() == []
    assert not (box.state / "failed").exists(), "a busy pass never marks the tag failed"

    box.git(box.box, "checkout", "--quiet", "main")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.2"


def test_an_edited_tracked_file_is_kept_and_blocks_the_deploy(box: Box) -> None:
    (box.box / "change").write_text("someone's work in progress")
    box.release("ae-v0.13.0.2")
    result = box.run()
    assert result.returncode == 1
    assert "result=busy" in box.last()
    assert "M change" in box.last()
    assert (box.box / "change").read_text() == "someone's work in progress"
    assert box.compose_ups() == []


def test_an_untracked_file_does_not_make_the_checkout_busy(box: Box) -> None:
    (box.box / "scratch.txt").write_text("not tracked")
    box.release("ae-v0.13.0.2")
    assert box.run().returncode == 0
    assert box.tag() == "ae-v0.13.0.2"


def test_a_busy_checkout_with_nothing_to_deploy_stays_a_noop(box: Box) -> None:
    box.git(box.box, "checkout", "--quiet", "-b", "work")
    assert box.run().returncode == 0
    assert "result=noop" in box.last()


def _gate_run(
    box: Box,
    check_tag_exit: int = 0,
    deploy_exit: int = 0,
    rollback_exit: int = 0,
    busy: int = 0,
    **extra_env: str,
) -> subprocess.CompletedProcess[str]:
    """One pass with a fake ae-gate and a sudo that drops -n; every gate call is logged."""
    gate = box.bin / "ae-gate"
    gate.write_text(
        "#!/usr/bin/env bash\n"
        'printf "gate %s\\n" "$*" >>"$FAKE_CALLS"\n'
        f'[ "$1 $2" = "omnigent busy" ] && echo {busy}\n'
        '[ "$1 $2" = "omnigent deploy-hold" ] && echo none\n'
        '[ "$1 $2 $3" = "omnigent deploy-request peek" ] && { echo "${FAKE_REQUEST_PEEK:-none}"; exit "${FAKE_REQUEST_RC:-0}"; }\n'
        '[ "$1 $2" = "omnigent deploy-request" ] && { echo "${FAKE_REQUEST_TAKE:-none}"; exit "${FAKE_REQUEST_RC:-0}"; }\n'
        '[ "$1 $2" = "omnigent deploy-wrapup" ] && echo "${FAKE_WRAPUP_OUT:-ok}" && exit "${FAKE_WRAPUP_RC:-0}"\n'
        '[ "$1 $2 $3" = "omnigent pg-dump --stdout" ] && echo "CREATE TABLE t (id int);"\n'
        f'[ "$1 $2" = "omnigent check-tag" ] && exit {check_tag_exit}\n'
        f'[ "$1 $2" = "omnigent deploy" ] && exit {deploy_exit}\n'
        f'[ "$1 $2" = "omnigent rollback" ] && exit {rollback_exit}\n'
        "exit 0\n"
    )
    gate.chmod(0o755)
    (box.bin / "sudo").write_text('#!/usr/bin/env bash\n[ "$1" = -n ] && shift\nexec "$@"\n')
    (box.bin / "sudo").chmod(0o755)
    env = {
        k: v
        for k, v in box.env.items()
        if k
        not in (
            "AE_AUTO_UPDATE_BUSY",
            "AE_AUTO_UPDATE_DEPLOY_HOLD",
            "AE_AUTO_UPDATE_DEPLOY_REQUEST",
        )
    }
    return subprocess.run(
        [str(SCRIPT)],
        env={**env, "AE_GATE": str(gate), **extra_env},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_with_the_gate_installed_busy_check_tag_and_deploy_go_through_it(box: Box) -> None:
    # Root hardening: no docker pull, no compose up; busy is `omnigent busy`, the published check
    # is `omnigent check-tag`, the pull and the up are one `omnigent deploy TAG`.
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    result = _gate_run(box)
    assert result.returncode == 0, result.stderr
    calls = box.calls()
    assert "gate omnigent busy" in calls
    assert "gate omnigent deploy-hold" in calls
    assert "gate omnigent pg-dump --stdout" in calls
    assert "gate omnigent check-tag ae-v0.13.0.2" in calls
    assert "gate omnigent deploy ae-v0.13.0.2" in calls
    assert calls.index("gate omnigent check-tag ae-v0.13.0.2") < calls.index(
        "gate omnigent deploy ae-v0.13.0.2"
    )
    assert not any(c.startswith("docker") for c in calls)


def test_with_the_gate_an_unpublished_tag_is_waiting_and_nothing_is_deployed(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = _gate_run(box, check_tag_exit=3)
    assert result.returncode == 0, result.stderr
    assert "result=waiting" in box.last()
    assert box.tag() == "ae-v0.13.0.1"
    assert not any("omnigent deploy " in c for c in box.calls())


def test_with_the_gate_a_failed_health_check_calls_rollback(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    box.curl_plan.write_text("22\n0\n")
    result = _gate_run(box)
    assert result.returncode == 1
    assert "AUTO-UPDATE rolled-back" in result.stderr
    assert "gate omnigent rollback" in box.calls()
    assert box.tag() == "ae-v0.13.0.1"
    assert not any(c.startswith("docker") for c in box.calls())


def test_with_the_gate_a_deploy_refused_before_the_stack_is_not_rolled_back(box: Box) -> None:
    # Exit 4: the gate refused before touching the stack (unsigned, lower tag, pull failure); the
    # server is still on the old tag, so rollback would only restore a stale previous pin.
    box.release("ae-v0.13.0.2")
    result = _gate_run(box, deploy_exit=4)
    assert result.returncode == 1
    assert "result=pull-failed" in box.last()
    assert box.tag() == "ae-v0.13.0.1"
    assert "gate omnigent rollback" not in box.calls()


def test_with_the_gate_no_previous_pin_reports_rollback_failed(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    box.curl_plan.write_text("22\n22\n")
    result = _gate_run(box, rollback_exit=5)
    assert result.returncode == 1
    assert "no previous pin" in result.stderr
    assert "AUTO-UPDATE rollback-failed" in result.stderr


# ── the wrap-up call (2026-11-27) ──────────────────────────────────────────


def _wrapup_calls(box: Box) -> list[str]:
    """The wrap-up CLI calls, reduced to the verb and its arguments."""
    calls = []
    for c in box.calls():
        if "deploy_wrapup " in c:
            calls.append(c.split("deploy_wrapup ", 1)[1])
        elif "omnigent deploy-wrapup " in c:
            calls.append(c.split("omnigent deploy-wrapup ", 1)[1])
    return calls


def test_an_acknowledged_wrapup_goes_ahead_at_twenty_minutes(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    first = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200")
    assert first.returncode == 0, first.stderr
    assert "result=deferred" in box.last()
    assert "wrap-up call, 20 minutes" in box.last()
    key, since, limit = (box.state / "deferred").read_text().split()
    assert (key, limit) == ("ae-v0.13.0.1", "1200")
    (start,) = _wrapup_calls(box)
    assert start == f"start ae-v0.13.0.1 {since} {int(since) + 1200}"
    # Nineteen minutes in it still waits; twenty-one minutes in it goes, well short of two hours.
    (box.state / "deferred").write_text(f"{key} {int(time.time()) - 1140} 1200\n")
    assert "result=deferred" in (
        box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200").stdout + box.last()
    )
    assert box.tag() == "ae-v0.13.0.1"
    (box.state / "deferred").write_text(f"{key} {int(time.time()) - 1260} 1200\n")
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "going ahead anyway" in result.stdout + result.stderr
    assert _wrapup_calls(box)[-1] == "done ok", "a deploy reports ok after the health check"
    assert len(_wrapup_calls(box)) == 2, "only the first deferral starts a call"


@pytest.mark.parametrize(
    ("env", "says"),
    [
        ({"FAKE_WRAPUP_RC": "1", "FAKE_WRAPUP_OUT": ""}, "got: no answer"),
        ({"FAKE_WRAPUP_OUT": "ok already"}, "got: ok already"),
        ({"FAKE_WRAPUP_OUT": "off"}, "got: off"),
        ({"FAKE_WRAPUP_OUT": "No module named deploy_wrapup", "FAKE_WRAPUP_RC": "1"}, "no answer"),
    ],
)
def test_a_wrapup_start_that_fails_keeps_the_two_hour_wait(
    box: Box, env: dict[str, str], says: str
) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200", **env)
    assert result.returncode == 0, result.stderr
    assert "result=deferred" in box.last()
    assert "wrap-up call" not in box.last()
    assert says in result.stdout + result.stderr
    assert (box.state / "deferred").read_text().split()[0] == "ae-v0.13.0.1"
    assert len((box.state / "deferred").read_text().split()) == 2
    # Twenty-one minutes in: still waiting, because only the two hour limit applies.
    since = int(time.time()) - 1260
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {since}\n")
    assert box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    assert "result=deferred" in box.last()
    assert box.tag() == "ae-v0.13.0.1"


def test_a_wrapup_start_that_hangs_times_out_and_keeps_the_wait(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    (box.bin / "docker").write_text(
        "#!/usr/bin/env bash\n"
        'case " $* " in *" deploy_wrapup "*) sleep 30 ;; esac\n'
        'case " $* " in *" pull "*) echo ok ;; esac\n'
        "exit 0\n"
    )
    result = box.run(
        FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200", AE_AUTO_UPDATE_BUSY_TIMEOUT="1"
    )
    assert result.returncode == 0, result.stderr
    assert "result=deferred" in box.last()
    assert len((box.state / "deferred").read_text().split()) == 2


def test_the_wrapup_switch_at_zero_never_calls_the_cli(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="0")
    assert result.returncode == 0, result.stderr
    assert "result=deferred" in box.last()
    assert _wrapup_calls(box) == []
    since = int(time.time()) - 1300
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {since}\n")
    assert box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="0").returncode == 0
    assert box.tag() == "ae-v0.13.0.1"
    assert _wrapup_calls(box) == []
    # A deploy that follows a quiet box reports nothing either.
    (box.state / "deferred").unlink()
    assert box.run(FAKE_BUSY="0", AE_AUTO_UPDATE_WRAPUP_S="0").returncode == 0
    assert box.tag() == "ae-v0.13.0.2"
    assert _wrapup_calls(box) == []


def test_a_wrapup_switch_that_is_not_a_number_falls_back_to_1200(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="soon")
    assert "AE_AUTO_UPDATE_WRAPUP_S=soon is not a whole number" in result.stdout + result.stderr
    assert (box.state / "deferred").read_text().split()[2] == "1200"


def test_a_quiet_box_deploys_without_any_wrapup_call(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    assert box.run(FAKE_BUSY="0", AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    assert box.tag() == "ae-v0.13.0.2"
    assert _wrapup_calls(box) == []


def test_a_wrapup_that_ends_in_quiet_still_reports_ok(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    assert box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    assert box.run(FAKE_BUSY="0", AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    assert box.tag() == "ae-v0.13.0.2"
    assert _wrapup_calls(box)[-1] == "done ok"


def test_a_hold_with_a_waiting_wrapup_reports_held(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    assert box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200", FAKE_HOLD=_held()[0])
    assert result.returncode == 0, result.stderr
    assert "result=on-hold" in box.last()
    assert _wrapup_calls(box)[-1] == "done held"
    assert not (box.state / "deferred").exists()


def test_a_hold_with_no_wrapup_makes_no_call(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    assert box.run(FAKE_HOLD=_held()[0], AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    assert _wrapup_calls(box) == []


def test_a_rollback_reports_failed(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    assert box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    box.curl_plan.write_text("22\n0\n")
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {int(time.time()) - 1300} 1200\n")
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200")
    assert result.returncode == 1
    assert "AUTO-UPDATE rolled-back" in result.stderr
    assert _wrapup_calls(box)[-1] == "done failed"
    assert "done ok" not in _wrapup_calls(box)


def test_a_failing_done_does_not_change_the_pass(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    assert box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {int(time.time()) - 1300} 1200\n")
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200", FAKE_WRAPUP_RC="1")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "result=ok" in box.last()
    assert "could not report the wrap-up as ok" in result.stdout + result.stderr


def test_with_the_gate_the_wrapup_goes_through_the_deploy_wrapup_verb(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    first = _gate_run(box, busy=1, AE_AUTO_UPDATE_WRAPUP_S="1200")
    assert first.returncode == 0, first.stderr
    assert "result=deferred" in box.last()
    (start,) = _wrapup_calls(box)
    assert start.startswith("start ae-v0.13.0.1 ")
    assert not any(c.startswith("docker") for c in box.calls())
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {int(time.time()) - 1300} 1200\n")
    done = _gate_run(box, busy=1, AE_AUTO_UPDATE_WRAPUP_S="1200")
    assert done.returncode == 0, done.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert _wrapup_calls(box)[-1] == "done ok"
    assert "gate omnigent deploy-wrapup done ok" in box.calls()


def test_the_switch_at_zero_ignores_a_limit_stored_by_an_earlier_pass(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    since = int(time.time()) - 1300
    box.state.mkdir(parents=True, exist_ok=True)
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {since} 1200\n")
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="0")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.1", "the stored 20 minute limit is ignored; two hours apply"
    assert "result=deferred" in box.last() and "wrap-up call" not in box.last()
    assert _wrapup_calls(box) == []


def test_a_wrapup_value_above_the_long_limit_is_lowered_to_it(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="99999")
    assert result.returncode == 0, result.stderr
    assert "is above AE_AUTO_UPDATE_MAX_DEFER=7200; using 7200" in result.stdout + result.stderr
    _, since, limit = (box.state / "deferred").read_text().split()
    assert limit == "7200"
    (start,) = _wrapup_calls(box)
    assert start == f"start ae-v0.13.0.1 {since} {int(since) + 7200}"


def _deploy_after_a_wrapup(box: Box, **env: str) -> subprocess.CompletedProcess[str]:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    assert box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {int(time.time()) - 1300} 1200\n")
    box.calls_log.unlink()
    return box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200", **env)


def test_done_ok_is_reported_after_the_host_restart(box: Box) -> None:
    result = _deploy_after_a_wrapup(box)
    assert result.returncode == 0, result.stderr
    calls = box.calls()
    restart = next(
        i for i, c in enumerate(calls) if "systemctl --user restart ae-omnigent-host" in c
    )
    done = next(i for i, c in enumerate(calls) if c.endswith("deploy_wrapup done ok"))
    assert restart < done, "the woken turns would be cut by a host restart that came after"


def test_a_failed_host_rebuild_still_ends_the_call_as_failed(box: Box) -> None:
    result = _deploy_after_a_wrapup(
        box, AE_AUTO_UPDATE_HOST_REBUILD=str(box.bin / "rebuild-host-broken")
    )
    assert result.returncode == 1
    assert "result=host-failed" in box.last()
    assert _wrapup_calls(box) == ["done failed"]


@pytest.mark.parametrize("switch", ["1200", "0"])
def test_a_call_that_is_out_is_ended_when_the_busy_count_fails_on_the_deploying_pass(
    box: Box, switch: str
) -> None:
    box.release("ae-v0.13.0.2")
    (box.state).mkdir(parents=True, exist_ok=True)
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {int(time.time()) - 300} 1200\n")
    result = box.run(
        AE_AUTO_UPDATE_BUSY=str(box.bin / "dump-broken"), AE_AUTO_UPDATE_WRAPUP_S=switch
    )
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "could not count the sessions mid-turn" in result.stdout + result.stderr
    assert _wrapup_calls(box) == ["done ok"], "a call that is out ends once, whatever the switch"
    assert not (box.state / "deferred").exists()


def test_a_call_that_is_out_is_ended_when_the_switch_went_to_zero_and_the_box_is_quiet(
    box: Box,
) -> None:
    # The busy count works here, so the quiet branch removes the deferred file itself: the call
    # must be known before that, whatever the switch says now.
    box.release("ae-v0.13.0.2")
    box.state.mkdir(parents=True, exist_ok=True)
    (box.state / "deferred").write_text(f"ae-v0.13.0.1 {int(time.time()) - 300} 1200\n")
    result = box.run(FAKE_BUSY="0", AE_AUTO_UPDATE_WRAPUP_S="0")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert _wrapup_calls(box) == ["done ok"], "a call that is out ends once, whatever the switch"
    assert not (box.state / "deferred").exists()


@pytest.mark.parametrize(
    "line",
    ["ae-v0.13.0.1 {since}\n", "ae-v0.13.0.1 abc nope\n"],
    ids=["two fields", "a limit that is not a number"],
)
def test_a_deferred_file_without_a_numeric_limit_is_no_call_and_does_not_stop_the_pass(
    box: Box, line: str
) -> None:
    box.release("ae-v0.13.0.2")
    box.state.mkdir(parents=True, exist_ok=True)
    (box.state / "deferred").write_text(line.format(since=int(time.time()) - 300))
    result = box.run(AE_AUTO_UPDATE_BUSY=str(box.bin / "dump-broken"))
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert _wrapup_calls(box) == []


# ── the deploy request from the master chat (2026-11-27) ───────────────────


def _request_log(box: Box) -> list[str]:
    log = box.tmp / "request.log"
    return log.read_text().splitlines() if log.exists() else []


def _asked(box: Box, **env: str) -> subprocess.CompletedProcess[str]:
    """One pass with the request fake logging every call it gets."""
    return box.run(FAKE_REQUEST_LOG=str(box.tmp / "request.log"), **env)


def test_a_request_for_this_tag_ends_the_wait_and_deploys(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = _asked(box, FAKE_BUSY="1", FAKE_REQUEST_TAKE="deploy")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "a deploy was requested from the master chat" in result.stdout + result.stderr
    # The pass's host verdict goes with the ask: this release leaves the host up.
    assert _request_log(box) == ["take ae-v0.13.0.2 stays"], "one ask for the tag, no more"


def test_a_request_for_another_tag_is_dropped_and_the_pass_defers(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = _asked(box, FAKE_BUSY="1", FAKE_REQUEST_TAKE="stale")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.1" and "result=deferred" in box.last()
    assert "named another release and was dropped" in result.stdout + result.stderr


def test_a_request_approved_for_a_server_only_restart_is_dropped_on_a_host_pass(
    box: Box,
) -> None:
    # Review fix 2026-12-04: the pop-up named only approval waits; this pass restarts the host,
    # which would cut running turns the owner was not shown. The wait rules apply as before.
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    result = _asked(box, FAKE_BUSY="1", FAKE_REQUEST_TAKE="narrower")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.1" and "result=deferred" in box.last()
    assert "approved for a server-only restart was dropped" in result.stdout + result.stderr
    assert _request_log(box) == ["take ae-v0.13.0.2 restart"]


def test_an_idle_pass_never_asks_for_a_request(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    assert _asked(box, FAKE_BUSY="0", FAKE_REQUEST_TAKE="deploy").returncode == 0
    assert box.tag() == "ae-v0.13.0.2" and _request_log(box) == []


def test_a_pass_with_no_new_tag_never_asks_for_a_request(box: Box) -> None:
    assert _asked(box, FAKE_BUSY="1").returncode == 0
    assert _request_log(box) == []


def test_a_hold_beats_a_request(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = _asked(box, FAKE_BUSY="1", FAKE_REQUEST_TAKE="deploy", FAKE_HOLD=_held()[0])
    assert result.returncode == 0, result.stderr
    assert "result=on-hold" in box.last() and box.tag() == "ae-v0.13.0.1"
    assert _request_log(box) == [], "a held pass never reaches the wait"


def test_a_request_lifts_the_failure_backoff_for_one_pass(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=60)
    written = str(int(time.time()))
    # The pull fails again, so this pass writes a newer failure record.
    result = _asked(
        box, AE_AUTO_UPDATE_FAIL_BACKOFF="600", FAKE_REQUEST_AT=written, FAKE_DOCKER_PULL="denied"
    )
    assert "backoff after pull-failed is lifted" in result.stdout + result.stderr
    assert result.returncode == 1 and "result=pull-failed" in box.last()
    assert _request_log(box)[0].startswith("peek "), "peek gets the last failure's epoch"
    # The same request, written before that new failure, lifts nothing: the next pass backs off.
    box.calls_log.unlink(missing_ok=True)
    again = _asked(box, AE_AUTO_UPDATE_FAIL_BACKOFF="600", FAKE_REQUEST_AT=written)
    assert again.returncode == 1 and "backing off" in again.stderr
    assert box.calls() == [], "nothing is pulled the second time"
    assert box.tag() == "ae-v0.13.0.1"


def test_a_request_newer_than_the_failure_deploys(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=60)
    result = _asked(box, AE_AUTO_UPDATE_FAIL_BACKOFF="600", FAKE_REQUEST_AT=str(int(time.time())))
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"


def test_a_request_older_than_the_failure_lifts_nothing(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=60)
    result = _asked(
        box, AE_AUTO_UPDATE_FAIL_BACKOFF="600", FAKE_REQUEST_AT=str(int(time.time()) - 600)
    )
    assert result.returncode == 1 and "backing off" in result.stderr
    assert box.tag() == "ae-v0.13.0.1"


def test_a_held_pass_inside_the_backoff_window_makes_one_peek_and_keeps_the_failure(
    box: Box,
) -> None:
    box.release("ae-v0.13.0.2")
    line = _last_failure(box, ago=60)
    held, _ = _held()
    result = _asked(
        box,
        AE_AUTO_UPDATE_FAIL_BACKOFF="600",
        FAKE_REQUEST_AT=str(int(time.time())),
        FAKE_HOLD=held,
    )
    assert result.returncode == 1 and "backing off" in result.stderr
    assert [c.split()[0] for c in _request_log(box)] == ["peek"], "one read-only peek, no take"
    assert box.last() == line, "no on-hold record replaces the failure"
    assert box.calls() == [], "nothing is pulled"
    # The hold ends: the backoff still applies to the next pass, and the request still lifts it.
    again = _asked(box, AE_AUTO_UPDATE_FAIL_BACKOFF="600")
    assert again.returncode == 1 and "backing off" in again.stderr


def test_a_backoff_pass_with_no_request_pending_makes_one_call_and_never_reads_the_hold(
    box: Box,
) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=60)
    reads = box.tmp / "hold.log"
    result = _asked(
        box,
        AE_AUTO_UPDATE_FAIL_BACKOFF="600",
        FAKE_REQUEST_PEEK="none",
        FAKE_HOLD_LOG=str(reads),
    )
    assert result.returncode == 1 and "backing off" in result.stderr
    assert len(_request_log(box)) == 1 and _request_log(box)[0].startswith("peek ")
    assert not reads.exists(), "the hold is read only when a request is pending"


def test_a_backoff_pass_with_the_server_down_backs_off_without_the_hold_read_line(
    box: Box,
) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=60)
    result = box.run(AE_AUTO_UPDATE_FAIL_BACKOFF="600", FAKE_REQUEST_RC="1", FAKE_HOLD="exit:1")
    assert result.returncode == 1 and "backing off" in result.stderr
    assert "could not read the deploy hold" not in result.stdout + result.stderr


@pytest.mark.parametrize("peek", ["none", "garbage", ""])
def test_a_backoff_with_no_pending_request_still_holds(box: Box, peek: str) -> None:
    box.release("ae-v0.13.0.2")
    _last_failure(box, ago=60)
    result = box.run(AE_AUTO_UPDATE_FAIL_BACKOFF="600", FAKE_REQUEST_PEEK=peek)
    assert result.returncode == 1 and "backing off" in result.stderr
    assert box.tag() == "ae-v0.13.0.1"


def test_a_failing_request_cli_changes_nothing(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY="1", FAKE_REQUEST_TAKE="deploy", FAKE_REQUEST_RC="1")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.1" and "result=deferred" in box.last()
    _last_failure(box, ago=60)
    result = box.run(
        AE_AUTO_UPDATE_FAIL_BACKOFF="600", FAKE_REQUEST_PEEK="pending", FAKE_REQUEST_RC="1"
    )
    assert result.returncode == 1 and "backing off" in result.stderr


def test_a_request_cli_that_hangs_times_out_and_changes_nothing(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    hang = box.bin / "request-hang"
    hang.write_text("#!/usr/bin/env bash\nsleep 30\necho deploy\n")
    hang.chmod(0o755)
    # The fake sleep on PATH returns at once, so use the real one by path.
    hang.write_text("#!/usr/bin/env bash\n/bin/sleep 30\necho deploy\n")
    result = box.run(
        FAKE_BUSY="1", AE_AUTO_UPDATE_DEPLOY_REQUEST=str(hang), AE_AUTO_UPDATE_BUSY_TIMEOUT="1"
    )
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.1" and "result=deferred" in box.last()


def test_a_first_busy_pass_with_a_request_starts_no_wrapup_call(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = _asked(box, FAKE_BUSY="1", FAKE_REQUEST_TAKE="deploy", AE_AUTO_UPDATE_WRAPUP_S="1200")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert _wrapup_calls(box) == [], "no start, and no call out to end"


def test_a_request_while_a_wrapup_call_is_out_deploys_and_reports_done_ok_once(
    box: Box,
) -> None:
    box.release("ae-v0.13.0.2")
    assert box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_WRAPUP_S="1200").returncode == 0
    assert len(_wrapup_calls(box)) == 1
    result = _asked(box, FAKE_BUSY="1", FAKE_REQUEST_TAKE="deploy", AE_AUTO_UPDATE_WRAPUP_S="1200")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert [c for c in _wrapup_calls(box) if c.startswith("done")] == ["done ok"]
    # Both waits of the pass (before and after the pull) share one answer: one take only.
    assert _request_log(box).count("take ae-v0.13.0.2 stays") == 1


def test_the_host_rebuild_wait_never_asks_for_a_request(box: Box) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    result = _asked(box, FAKE_BUSY="1", FAKE_REQUEST_TAKE="deploy")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert set(_request_log(box)) == {"take ae-v0.13.0.2 restart"}


def test_the_pending_host_retry_wait_never_takes_a_request(box: Box) -> None:
    _release_touching(box, "upstream.lock", "ae-v0.13.0.2")
    broken = box.run(AE_AUTO_UPDATE_HOST_REBUILD=str(box.bin / "rebuild-host-broken"))
    assert "result=host-failed" in box.last(), broken.stderr
    box.calls_log.unlink()
    result = _asked(box, FAKE_BUSY="1", FAKE_REQUEST_TAKE="deploy")
    assert result.returncode == 0, result.stderr
    out = result.stdout + result.stderr
    assert "result=deferred" in out and "host rebuild pending" in out
    assert not any(line.startswith("take") for line in _request_log(box))
    assert not any(c.startswith("rebuild-host") for c in box.calls())


def test_with_the_compose_exec_the_request_cli_is_called_by_module(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_DEPLOY_REQUEST="", FAKE_REQUEST_TAKE="deploy")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert any(
        c.endswith(
            "exec -T omnigent python -m ae_omni_policies.deploy_request take ae-v0.13.0.2 stays"
        )
        for c in box.calls()
    )


def test_with_the_gate_the_request_goes_through_the_deploy_request_verb(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = _gate_run(box, busy=1, FAKE_REQUEST_TAKE="deploy")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "gate omnigent deploy-request take ae-v0.13.0.2 stays" in box.calls()
    assert not any(c.startswith("docker") and "deploy_request" in c for c in box.calls())


def test_with_the_gate_peek_goes_through_the_verb_with_the_failure_epoch(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    line = _last_failure(box, ago=60)
    epoch = int(
        subprocess.run(
            ["date", "-u", "-d", line.split()[0], "+%s"], capture_output=True, text=True
        ).stdout
    )
    result = _gate_run(box, AE_AUTO_UPDATE_FAIL_BACKOFF="600", FAKE_REQUEST_PEEK="pending")
    assert result.returncode == 0, result.stderr
    assert f"gate omnigent deploy-request peek {epoch}" in box.calls()
    assert box.tag() == "ae-v0.13.0.2"


@pytest.mark.parametrize("branch", ["gate", "compose"])
def test_a_failing_request_cli_changes_nothing_on_a_real_branch(box: Box, branch: str) -> None:
    box.release("ae-v0.13.0.2")
    env = {"FAKE_REQUEST_TAKE": "deploy", "FAKE_REQUEST_RC": "1"}
    if branch == "gate":
        result = _gate_run(box, busy=1, **env)
    else:
        result = box.run(FAKE_BUSY="1", AE_AUTO_UPDATE_DEPLOY_REQUEST="", **env)
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.1" and "result=deferred" in box.last()


def test_a_hanging_request_cli_times_out_on_the_compose_branch(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(
        FAKE_BUSY="1",
        AE_AUTO_UPDATE_DEPLOY_REQUEST="",
        FAKE_REQUEST_HANG="1",
        AE_AUTO_UPDATE_BUSY_TIMEOUT="1",
    )
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.1" and "result=deferred" in box.last()


# ── the Draft reply launch gate's check (2026-12-11) ──────────────────────
#
# The fake stands in for deploy/drafter-context-check.py, run by bash in place of the
# host venv's python: --versions prints the pair, --check-file records what the file
# held when the check started (auto-update.sh writes stale first) and writes ok.

FAKE_DRAFTER = """#!/usr/bin/env bash
pair="${FAKE_DRAFTER_VERSIONS:-cli=2.1.341 sdk=0.2.159}"
case "$1" in
  --versions) printf '%s\\n' "$pair" ;;
  --check-file)
    printf 'drafter-check started on: %s\\n' "$(cat "$2")" >>"$FAKE_CALLS"
    printf 'ok %s at=2026-12-11T00:00:00Z\\n' "$pair" >"$2" ;;
esac
"""
STALE_RE = re.compile(r"^stale at=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


def _drafter(box: Box) -> dict[str, str]:
    fake = box.bin / "drafter-check"
    fake.write_text(FAKE_DRAFTER)
    fake.chmod(0o755)
    return {"AE_AUTO_UPDATE_DRAFTER_SCRIPT": str(fake), "AE_AUTO_UPDATE_DRAFTER_PY": "bash"}


def _drafter_runs(box: Box) -> list[str]:
    return [c.split(": ", 1)[1] for c in box.calls() if c.startswith("drafter-check started on")]


def test_the_drafter_check_runs_once_per_cli_and_sdk_pair(box: Box) -> None:
    env = _drafter(box)
    first = box.run(**env)
    assert first.returncode == 0, first.stderr
    runs = _drafter_runs(box)
    assert len(runs) == 1 and STALE_RE.match(runs[0]), runs
    check = (box.state / "drafter-check").read_text()
    assert check == "ok cli=2.1.341 sdk=0.2.159 at=2026-12-11T00:00:00Z\n"
    assert box.run(**env).returncode == 0
    assert len(_drafter_runs(box)) == 1, "the same pair is not checked again"
    moved = box.run(**env, FAKE_DRAFTER_VERSIONS="cli=2.1.342 sdk=0.2.159")
    assert moved.returncode == 0, moved.stderr
    assert len(_drafter_runs(box)) == 2, "a new CLI version is checked"
    assert "drafter check passed (cli=2.1.342 sdk=0.2.159)" in moved.stdout


def test_a_new_confined_agent_reruns_the_drafter_check(box: Box) -> None:
    """A line from before agents= (2026-12-12) names fewer agents than --versions: rerun once."""
    env = _drafter(box)
    box.state.mkdir(parents=True, exist_ok=True)
    (box.state / "drafter-check").write_text(
        "ok cli=2.1.341 sdk=0.2.159 at=2026-12-11T00:00:00Z\n"
    )
    both = "cli=2.1.341 sdk=0.2.159 agents=community-drafter,issues-reviewer"
    result = box.run(**env, FAKE_DRAFTER_VERSIONS=both)
    assert result.returncode == 0, result.stderr
    assert len(_drafter_runs(box)) == 1
    assert (box.state / "drafter-check").read_text().startswith(f"ok {both} at=")
    assert box.run(**env, FAKE_DRAFTER_VERSIONS=both).returncode == 0
    assert len(_drafter_runs(box)) == 1, "the same versions and agents are not checked again"


def test_a_tool_added_to_a_confined_agent_reruns_the_drafter_check(box: Box) -> None:
    """agents= names each agent's tools since 2026-12-18 (``a:t+t``), read whole by the sed."""
    env = _drafter(box)
    tools = "community-drafter:draft_thread+draft_ready+draft_post,issues-reviewer:review_items"
    before = f"cli=2.1.341 sdk=0.2.159 agents={tools}+review_ready"
    assert box.run(**env, FAKE_DRAFTER_VERSIONS=before).returncode == 0
    assert box.run(**env, FAKE_DRAFTER_VERSIONS=before).returncode == 0
    assert len(_drafter_runs(box)) == 1, "the same tools are not checked again"
    after = f"cli=2.1.341 sdk=0.2.159 agents={tools}+review_propose+review_ready"
    assert box.run(**env, FAKE_DRAFTER_VERSIONS=after).returncode == 0
    assert len(_drafter_runs(box)) == 2, "a new tool is checked"
    assert (box.state / "drafter-check").read_text().startswith(f"ok {after} at=")


def test_a_failed_drafter_check_does_not_rerun_or_fail_the_pass(box: Box) -> None:
    env = _drafter(box)
    (box.state).mkdir(parents=True, exist_ok=True)
    line = "fail cli=2.1.341 sdk=0.2.159 at=2026-12-11T00:00:00Z why=init has memory_paths\n"
    (box.state / "drafter-check").write_text(line)
    script = hashlib.sha256((box.bin / "drafter-check").read_bytes()).hexdigest()
    (box.state / "drafter-check.script").write_text(script + "\n")
    result = box.run(**env)
    assert result.returncode == 0, result.stderr
    assert _drafter_runs(box) == []
    assert (box.state / "drafter-check").read_text() == line


def test_a_changed_drafter_check_script_reruns_a_cached_fail(box: Box) -> None:
    """A fix to the check itself takes effect on deploy, with no version or agent change."""
    env = _drafter(box)
    box.state.mkdir(parents=True, exist_ok=True)
    (box.state / "drafter-check").write_text(
        "fail cli=2.1.341 sdk=0.2.159 at=2026-12-11T00:00:00Z why=unknown plugin\n"
    )
    assert box.run(**env).returncode == 0
    assert len(_drafter_runs(box)) == 1, "a line with no recorded script hash is stale"
    assert box.run(**env).returncode == 0
    assert len(_drafter_runs(box)) == 1, "the same script is not run again"
    (box.bin / "drafter-check").write_text(FAKE_DRAFTER + "# changed\n")
    assert box.run(**env).returncode == 0
    assert len(_drafter_runs(box)) == 2, "a changed script is run again"


def test_a_host_rebuild_reruns_the_drafter_check(box: Box) -> None:
    env = _drafter(box)
    box.state.mkdir(parents=True, exist_ok=True)
    (box.state / "drafter-check").write_text(
        "ok cli=2.1.341 sdk=0.2.159 at=2026-12-10T00:00:00Z\n"
    )
    box.commit("upstream.lock", "UPSTREAM_TAG=v0.14.0\n")
    box.git(box.dev, "tag", "ae-v0.14.0.1")
    box.git(box.dev, "push", "--quiet", "origin", "main", "ae-v0.14.0.1")
    result = box.run(**env)
    assert result.returncode == 0, result.stderr
    calls = box.calls()
    restart = calls.index("systemctl --user restart ae-omnigent-host.service")
    started = [i for i, c in enumerate(calls) if c.startswith("drafter-check started on")]
    assert started and started[-1] > restart, calls
    assert STALE_RE.match(_drafter_runs(box)[-1])


# heal_if_down (2026-12-11): after a reboot the system unit failed to start the server, and every
# pass said noop for hours because the running tag was the newest.
HEAL = {"AE_AUTO_UPDATE_SERVER_UNIT": "ae-omnigent.service"}


def test_a_dead_server_on_the_newest_tag_is_started_again(box: Box) -> None:
    box.curl_plan.write_text("7\n")  # the quick probe fails; the health check after up -d passes
    result = box.run(**HEAL, FAKE_UNIT_STATE="failed")
    assert result.returncode == 0, result.stderr
    assert "from=ae-v0.13.0.1 to=none result=restarted" in box.last(), "it runs before the fetch"
    assert "result=restarted" in (box.state / "log").read_text(), "a restart is logged"
    assert "still shows failed" in box.last()
    assert len(box.compose_ups()) == 1
    assert box.tag() == "ae-v0.13.0.1"
    assert "systemctl is-active ae-omnigent.service" in box.calls()


def test_a_healthy_server_costs_one_probe_and_no_docker_call(box: Box) -> None:
    result = box.run(**HEAL)
    assert result.returncode == 0, result.stderr
    assert "result=noop" in box.last()
    assert len([c for c in box.calls() if c.startswith("curl")]) == 1
    assert not any(c.startswith(("docker", "systemctl")) for c in box.calls())


@pytest.mark.parametrize("unit_state", ["inactive", "activating", "unknown"])
def test_a_stopped_or_starting_unit_keeps_the_server_as_it_is(box: Box, unit_state: str) -> None:
    box.curl_plan.write_text("7\n")
    result = box.run(**HEAL, FAKE_UNIT_STATE=unit_state)
    assert result.returncode == 0, result.stderr
    assert "result=noop" in box.last()
    assert box.compose_ups() == []


def test_a_running_container_is_left_alone(box: Box) -> None:
    box.curl_plan.write_text("7\n")
    result = box.run(**HEAL, FAKE_DOCKER_PS="0123456789ab")
    assert result.returncode == 0, result.stderr
    assert "result=noop" in box.last()
    assert box.compose_ups() == []


def test_a_failed_restart_fails_the_unit_and_backs_off(box: Box) -> None:
    box.curl_plan.write_text("7\n22\n")
    result = box.run(**HEAL)
    assert result.returncode == 1
    assert "result=restart-failed" in box.last()
    assert "AUTO-UPDATE restart-failed" in result.stderr
    assert len(box.compose_ups()) == 1

    box.calls_log.unlink()
    box.curl_plan.write_text("7\n")
    again = box.run(**HEAL, AE_AUTO_UPDATE_FAIL_BACKOFF="600")
    assert again.returncode == 1
    assert "backing off" in again.stderr
    assert "result=restart-failed" in box.last(), "the failure record stays"
    assert box.compose_ups() == []


def test_a_new_tag_on_a_healthy_server_deploys_as_before(box: Box) -> None:
    box.release("ae-v0.13.0.2")
    result = box.run(**HEAL)
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "result=ok" in box.last()
    assert not any(c.startswith("systemctl is-active") for c in box.calls())


def test_a_newer_tag_still_deploys_during_the_restart_backoff(box: Box) -> None:
    box.curl_plan.write_text("7\n22\n")
    assert box.run(**HEAL).returncode == 1
    box.release("ae-v0.13.0.2")
    box.curl_plan.write_text("7\n")  # still down; the deploy's health check then passes
    result = box.run(**HEAL, AE_AUTO_UPDATE_FAIL_BACKOFF="600")
    assert result.returncode == 0, result.stderr
    assert box.tag() == "ae-v0.13.0.2"
    assert "result=ok" in box.last()
    assert len(box.compose_ups()) == 2, "the failed restart, then the deploy; no second restart"


def test_a_failed_docker_ps_changes_nothing(box: Box) -> None:
    # Under the root gate the deploy user has no docker access: unknown is not "not running".
    box.curl_plan.write_text("7\n")
    result = box.run(**HEAL, FAKE_DOCKER_PS_RC="1")
    assert result.returncode == 0, result.stderr
    assert "result=noop" in box.last()
    assert box.compose_ups() == []


def test_a_checkout_ahead_of_the_running_tag_is_not_started(box: Box) -> None:
    # A rolled-back tag leaves the checkout on its compose files; the server runs the old tag.
    (box.dev / "deploy").mkdir()
    box.commit("deploy/compose.sh", "changed\n")
    box.git(box.dev, "tag", "ae-v0.13.0.2")
    box.git(box.dev, "push", "--quiet", "origin", "main", "ae-v0.13.0.2")
    box.git(box.box, "fetch", "--quiet", "--tags", "origin")
    box.git(box.box, "merge", "--quiet", "--ff-only", "origin/main")
    box.state.mkdir(parents=True, exist_ok=True)
    (box.state / "failed").write_text("ae-v0.13.0.2\n")
    box.curl_plan.write_text("7\n")
    result = box.run(**HEAL)
    assert result.returncode == 0, result.stderr
    assert "result=skipped" in box.last()
    assert box.compose_ups() == []
    assert "compose files differ" in result.stdout


def test_the_deploy_hold_never_restarts_the_server(box: Box) -> None:
    box.curl_plan.write_text("7\n")
    result = box.run(**HEAL, FAKE_HOLD=_held()[0])
    assert result.returncode == 0, result.stderr
    assert "result=on-hold" in box.last()
    assert box.compose_ups() == []
