"""The parts of CI that decide whether a billed job runs at all (2026-12-23).

ci.yml skips its jobs on a push to main whose tree a pull request already proved, its
watchdog leaves once the box has started a job, and scripts/ci-stuck-sweep.sh restarts runs
whose box jobs never got a runner. Each of them must fail towards running the tests. gh is a
stand-in that answers from files and logs its calls.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
SWEEP = ROOT / "scripts" / "ci-stuck-sweep.sh"
BOX_JOBS = [
    "Upstream policy and extension suites",
    "AE package lint and tests",
    "Web workspace lint, type-check, extension bundle",
]
GATED = ("patches", "upstream-smoke", "python", "web")
_LIST = "format(',{0},', vars.CI_BOX_AUTHORS)"
AUTHOR_CHECK = (
    f"contains({_LIST}, format(',{{0}},', github.event.pull_request.user.login || github.actor))"
)
NEW_ATTEMPT = (
    f"(github.run_attempt == '1' || contains({_LIST}, format(',{{0}},', github.triggering_actor)))"
)

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, subprocess, sys
d = os.environ["FAKE_GH_DIR"]
args = sys.argv[1:]
with open(os.path.join(d, "calls.log"), "a") as log:
    log.write(" ".join(args) + "\n")
if "POST" in args:
    sys.exit(0)
path = next(a for a in args[1:] if a.startswith("repos/"))
with open(os.path.join(d, "calls.log")) as log:
    seen = sum(path in line.split() for line in log if "POST" not in line)
for key, name in json.load(open(os.path.join(d, "routes.json"))):
    if key in path:
        break
else:
    sys.exit("fake gh: unexpected call " + path)
if name == "fail":
    sys.exit("fake gh: lookup failed")
data = open(os.path.join(d, name)).read()
body = json.loads(data)
if isinstance(body, dict) and "seq" in body:  # one answer per look, the last one repeats
    data = json.dumps(body["seq"][min(seen, len(body["seq"])) - 1])
if "--jq" not in args:
    print(data)
    sys.exit(0)
jq = ["jq", "-r", args[args.index("--jq") + 1]]
done = subprocess.run(jq, input=data.encode(), stdout=subprocess.PIPE)
sys.stdout.buffer.write(done.stdout.replace(b"\r\n", b"\n"))  # gh never prints CRLF; jq.exe does
sys.exit(done.returncode)
"""


def _wf(name: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _ago(seconds: int) -> str:
    return (datetime.now(UTC) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _job(name: str, status: str, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "status": status,
        "conclusion": None,
        "runner_name": None,
        "created_at": _ago(10),
        "completed_at": None,
        "check_run_url": "https://api.github.com/repos/o/r/check-runs/1",
        "steps": [],
        **extra,
    }


class Gh:
    def __init__(self, tmp_path: Path) -> None:
        for tool in ("bash", "jq"):
            if shutil.which(tool) is None:
                pytest.skip(f"{tool} is not on PATH")
        self.dir = tmp_path / "gh"
        self.dir.mkdir()
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(FAKE_GH, encoding="utf-8", newline="\n")
        (bin_dir / "gh").chmod(0o755)
        self.out = tmp_path / "output"
        self.out.write_text("")
        self.routes: list[tuple[str, str]] = []
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_GH_DIR": str(self.dir),
            "GH_REPO": "o/r",
            "REPO": "o/r",
            "GITHUB_OUTPUT": str(self.out),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        }

    def answer(self, path_part: str, body: Any) -> None:
        name = "fail" if body is None else f"r{len(self.routes)}.json"
        if body is not None:
            (self.dir / name).write_text(json.dumps(body))
        self.routes.append((path_part, name))
        (self.dir / "routes.json").write_text(json.dumps(self.routes))

    def run(self, *cmd: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            cmd,
            env={**self.env, **env},
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def posts(self) -> list[str]:
        log = self.dir / "calls.log"
        return [ln for ln in log.read_text().splitlines() if "POST" in ln] if log.exists() else []


@pytest.fixture
def gh(tmp_path: Path) -> Gh:
    return Gh(tmp_path)


# --- a push to main that a pull request already proved ------------------------------------------


def _holds(
    expression: str, result: str, proven: str, base_changed: str = "", cancelled: bool = False
) -> bool:
    """Evaluate a job's `if:` for the operators it uses; anything else is a syntax error here."""
    body = expression.strip().removeprefix("${{").removesuffix("}}")
    for name, value in (
        ("needs.leaks.result", result),
        ("needs.leaks.outputs.proven", proven),
        ("needs.leaks.outputs.base_changed", base_changed),
    ):
        body = body.replace(name, repr(value))
    body = (
        body.replace("cancelled()", repr(cancelled)).replace("&&", " and ").replace("||", " or ")
    )
    body = re.sub(r"!(?!=)", " not ", body)
    return bool(eval(body, {"__builtins__": {}}))  # our own workflow file


@pytest.mark.parametrize("job", GATED)
def test_a_job_is_skipped_only_when_leaks_passed_and_said_proven(job: str) -> None:
    spec = _wf("ci.yml")["jobs"][job]
    assert spec["needs"] == "leaks"
    for result in ("success", "failure", "cancelled", "skipped"):
        for proven in ("true", "false", ""):
            want = not (result == "success" and proven == "true")
            assert _holds(spec["if"], result, proven) is want, (result, proven)
    assert _holds(spec["if"], "skipped", "", cancelled=True) is False


def test_the_image_job_also_builds_when_the_base_moved() -> None:
    spec = _wf("ci.yml")["jobs"]["image"]
    assert spec["needs"] == "leaks"
    assert _holds(spec["if"], "success", "true", "false") is False
    for result, proven, base in (
        ("success", "true", "true"),
        ("success", "true", ""),
        ("success", "false", "false"),
        ("failure", "true", "false"),
        ("skipped", "", ""),
    ):
        assert _holds(spec["if"], result, proven, base) is True, (result, proven, base)


def test_the_watchdog_does_not_start_when_the_box_jobs_are_skipped() -> None:
    spec = _wf("ci.yml")["jobs"]["box-watchdog"]
    gate = _wf("ci.yml")["jobs"]["python"]["if"].removeprefix("${{ ").removesuffix(" }}")
    assert spec["needs"] == "leaks"
    assert spec["if"].startswith("${{ " + gate + " && " + NEW_ATTEMPT + " && ")


@pytest.mark.parametrize(
    ("answer", "code", "path", "proven", "base_changed"),
    [
        ("fast=true\nreason=same tree", 0, "docs/a.md", "true", "false"),
        ("fast=true\nreason=same tree", 0, "patches/0001-a.patch", "true", "true"),
        ("fast=true\nreason=same tree", 0, "upstream.lock", "true", "true"),
        ("fast=false\nreason=fast=true is not the answer", 0, "docs/a.md", "false", "false"),
        ("fast=true", 2, "docs/a.md", "false", "false"),
        ("", 0, "docs/a.md", "false", "false"),
    ],
)
def test_the_proven_step(
    gh: Gh, tmp_path: Path, answer: str, code: int, path: str, proven: str, base_changed: str
) -> None:
    steps = {s.get("id"): s for s in _wf("ci.yml")["jobs"]["leaks"]["steps"]}
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    fake = repo / "scripts" / "tree-match-release.sh"
    fake.write_text(f"#!/usr/bin/env bash\nprintf '%s\\n' '{answer}'\nexit {code}\n", newline="\n")
    fake.chmod(0o755)

    def git(*args: str) -> str:
        ident = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
        return subprocess.run(
            ["git", *ident, *args], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()

    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "Base")
    before = git("rev-parse", "HEAD")
    (repo / path).parent.mkdir(exist_ok=True)
    (repo / path).write_text("x\n")
    git("add", ".")
    git("commit", "-qm", "Change")
    body = steps["proven"]["run"]
    for start, moved in ((before, base_changed), ("0" * 40, "true")):
        gh.out.write_text("")
        env = {**gh.env, "BEFORE_SHA": start, "GITHUB_SHA": git("rev-parse", "HEAD")}
        done = subprocess.run(
            ["bash", "-c", body], cwd=repo, env=env, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stderr
        assert gh.out.read_text().split() == [f"proven={proven}", f"base_changed={moved}"]


def test_the_proven_step_asks_for_a_full_first_attempt() -> None:
    steps = {s.get("id"): s for s in _wf("ci.yml")["jobs"]["leaks"]["steps"]}
    env = steps["proven"]["env"]
    assert env["TREE_MATCH_FIRST_ATTEMPT"] == "1"
    assert "&& '1'" in env["TREE_MATCH_RULES_COMPARED"]


def test_the_rules_check_says_when_it_compared() -> None:
    steps = {s["name"]: s for s in _wf("ci.yml")["jobs"]["patches"]["steps"]}
    run = steps["Branch-discipline block matches its source in ae-claude-skills"]["run"]
    skipped, compared = run.split("exit 0")
    assert "title=rules-compared" not in skipped
    assert compared.index("--check") < compared.index("title=rules-compared")


def test_the_rules_check_comes_before_any_pull_request_code() -> None:
    steps = [s["name"] for s in _wf("ci.yml")["jobs"]["patches"]["steps"]]
    rules = steps.index("Branch-discipline block matches its source in ae-claude-skills")
    assert rules == steps.index("Record the tested tree") + 1
    body = _wf("ci.yml")["jobs"]["patches"]["steps"][rules]
    assert body["if"] == "github.repository == 'analyticendeavors/omnigent-ae'"
    assert "trap 'rm -rf \"$src\"' EXIT" in body["run"], "the clone's config holds the token"


# --- the watchdog ---------------------------------------------------------------------------------


def _watch(
    gh: Gh,
    jobs: list[dict[str, Any]],
    run: dict[str, Any] | None = None,
    sleep: str = "echo KEPT-WAITING; exit 9",
) -> subprocess.CompletedProcess[str]:
    gh.answer("/attempts/1/jobs", {"jobs": jobs})
    gh.answer("status=in_progress", {"workflow_runs": []})
    gh.answer("actions/runs/5", run)
    step = next(s for s in _wf("ci.yml")["jobs"]["box-watchdog"]["steps"] if s.get("id") == "wait")
    # A state that keeps waiting sleeps; ending there proves it did not leave early.
    body = step["run"].replace("sleep 30", sleep).replace("sleep $((n * 3))", ":")
    return gh.run("bash", "-c", body, RUN_ID="5", ATTEMPT="1")


# The run's run_started_at is _ago(600) in these.
def _attempt() -> dict[str, Any]:
    return {"run_started_at": _ago(600)}


def _running(name: str) -> dict[str, Any]:
    return _job(name, "in_progress", runner_name="ae-box-2", started_at=_ago(60))


def test_the_watchdog_leaves_once_one_box_job_has_started(gh: Gh) -> None:
    first = _running(BOX_JOBS[0])
    done = _watch(gh, [first, *(_job(n, "queued") for n in BOX_JOBS[1:])], _attempt())
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.out.read_text() == "stuck=false\n"


def test_the_watchdog_keeps_waiting_while_none_has_started(gh: Gh) -> None:
    done = _watch(gh, [_job(n, "queued") for n in BOX_JOBS], _attempt())
    assert done.returncode == 9 and "KEPT-WAITING" in done.stdout
    assert gh.out.read_text() == ""


def test_the_watchdog_keeps_watching_when_a_box_job_is_missing(gh: Gh) -> None:
    first = _running(BOX_JOBS[0])
    done = _watch(gh, [first, _job(BOX_JOBS[1], "queued")], _attempt())
    assert done.returncode == 9, "a job GitHub left out still has to be noticed"


@pytest.mark.parametrize("readable", [True, False])
def test_the_watchdog_does_not_take_a_kept_job_for_a_live_box(gh: Gh, readable: bool) -> None:
    kept = _job(
        BOX_JOBS[0],
        "completed",
        conclusion="success",
        runner_name="ae-box-1",
        started_at=_ago(5000),
    )
    queued = [_job(n, "queued") for n in BOX_JOBS[1:]]
    # Sleeping moves the script's clock on, so the two minutes pass at once.
    done = _watch(gh, [kept, *queued], _attempt() if readable else None, "SECONDS=$((SECONDS+30))")
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.out.read_text() == "stuck=true\n" and "the box looks off" in done.stdout


def test_the_watchdog_trusts_a_running_job_when_the_start_time_cannot_be_read(gh: Gh) -> None:
    jobs = [_running(BOX_JOBS[0]), *(_job(n, "queued") for n in BOX_JOBS[1:])]
    done = _watch(gh, jobs)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.out.read_text() == "stuck=false\n"


# --- the hourly sweep -----------------------------------------------------------------------------


def _runs(*runs: tuple[int, int], event: str = "pull_request") -> dict[str, Any]:
    return {
        "workflow_runs": [
            {"id": i, "run_attempt": a, "event": event, "head_sha": "a" * 40} for i, a in runs
        ]
    }


def _boxed(name: str, status: str, waited: int, label: str = "ae-box") -> dict[str, Any]:
    return _job(name, status, created_at=_ago(waited), labels=["self-hosted", label])


def _sweep(gh: Gh, **env: str) -> subprocess.CompletedProcess[str]:
    env = {"CI_STUCK_STATE": str(gh.dir / "pending.txt"), "CI_STUCK_RESTART_SECONDS": "0", **env}
    return gh.run("bash", "scripts/ci-stuck-sweep.sh", CI_STUCK_POLL="0", **env)


def _pr(state: str = "open", head: str = "a") -> list[dict[str, Any]]:
    return [{"state": state, "head": {"sha": head * 40}}]


def _one_stuck(gh: Gh, run: int = 1) -> None:
    gh.answer("runs?status=queued", _runs((run, 1)))
    gh.answer("runs?status=in_progress", _runs())
    gh.answer(f"/runs/{run}/", {"jobs": [_boxed(BOX_JOBS[0], "queued", 2800)]})


def _moved(run: int) -> list[str]:
    return [f"api -X POST repos/o/r/actions/runs/{run}/{verb}" for verb in ("cancel", "rerun")]


STOPPED = {"status": "completed", "run_attempt": 1, "conclusion": "cancelled"}
STOPPING = {"status": "in_progress", "run_attempt": 1}


def test_the_sweep_restarts_only_a_run_whose_box_job_waited_too_long(gh: Gh) -> None:
    gh.answer("runs?status=queued", _runs((1, 1), (2, 1), (6, 1)))
    gh.answer("runs?status=in_progress", _runs((2, 1), (3, 1), (4, 2), (5, 1)))
    gh.answer("/runs/1/", {"jobs": [_boxed(BOX_JOBS[0], "queued", 2800)]})
    gh.answer("/runs/2/", {"jobs": [_boxed(BOX_JOBS[0], "queued", 2500)]})
    gh.answer("/runs/3/", {"jobs": [_boxed(BOX_JOBS[0], "in_progress", 9000)]})
    gh.answer("/runs/4/", {"jobs": [_boxed(BOX_JOBS[0], "completed", 9000)]})
    gh.answer("/runs/5/", {"jobs": [_boxed("Some other job", "queued", 9000)]})
    gh.answer("/runs/6/", {"jobs": [_boxed(BOX_JOBS[0], "queued", 9000, "ubuntu-latest")]})
    gh.answer("/runs/1", STOPPED)
    gh.answer("/pulls", _pr())
    done = _sweep(gh)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == _moved(1), "run 6 waits for a hosted runner, not for the box"


def test_the_sweep_reports_a_failed_lookup_and_goes_on(gh: Gh) -> None:
    gh.answer("runs?status=queued", None)
    gh.answer("runs?status=in_progress", _runs((1, 1), (2, 1)))
    gh.answer("/runs/1/", None)
    gh.answer("/runs/2/", {"jobs": [_boxed(BOX_JOBS[2], "queued", 4000)]})
    gh.answer("/runs/2", STOPPED)
    gh.answer("/pulls", _pr())
    done = _sweep(gh)
    assert done.returncode == 1
    assert gh.posts() == _moved(2)


def test_the_sweep_leaves_a_run_something_else_already_restarted(gh: Gh) -> None:
    gh.answer("runs?status=queued", _runs((1, 1)))
    gh.answer("runs?status=in_progress", _runs())
    gh.answer("/runs/1/", {"jobs": [_boxed(BOX_JOBS[0], "queued", 2800)]})
    gh.answer("/runs/1", {"status": "queued", "run_attempt": 2})
    done = _sweep(gh)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == _moved(1)[:1]


def test_the_sweep_does_not_restart_a_run_that_finished_on_its_own(gh: Gh) -> None:
    gh.answer("runs?status=queued", _runs((1, 1)))
    gh.answer("runs?status=in_progress", _runs())
    gh.answer("/runs/1/", {"jobs": [_boxed(BOX_JOBS[0], "queued", 2800)]})
    gh.answer("/runs/1", {"status": "completed", "run_attempt": 1, "conclusion": "success"})
    gh.answer("/pulls", _pr())
    done = _sweep(gh)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == _moved(1)[:1], "the cancel was accepted late; the run had ended anyway"


@pytest.mark.parametrize(("main", "posts"), [("a", 2), ("b", 1), (None, 2)])
def test_the_sweep_restarts_a_push_unless_main_moved_on(
    gh: Gh, main: str | None, posts: int
) -> None:
    gh.answer("runs?status=queued", _runs((1, 1), event="push"))
    gh.answer("runs?status=in_progress", _runs())
    gh.answer("/runs/1/", {"jobs": [_boxed(BOX_JOBS[0], "queued", 2800)]})
    gh.answer("/runs/1", STOPPED)
    gh.answer("/commits/main", {"sha": main * 40} if main else None)
    done = _sweep(gh)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == _moved(1)[:posts]


def test_the_sweep_restarts_a_stuck_later_attempt_once(gh: Gh) -> None:
    gh.answer("runs?status=queued", _runs((1, 2)))
    gh.answer("runs?status=in_progress", _runs())
    # Jobs kept from attempt 1 are completed and old; only the queued one counts.
    kept = _job(BOX_JOBS[1], "completed", created_at=_ago(9000), labels=["ae-box"])
    queued = _boxed(BOX_JOBS[0], "queued", 2800)
    gh.answer("/runs/1/attempts/2/jobs", {"jobs": [kept, queued]})
    gh.answer("/runs/1", {**STOPPED, "run_attempt": 2})
    gh.answer("/pulls", _pr())
    done = _sweep(gh)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == _moved(1)

    # Attempt 3, started by the workflow token, asks for a hosted runner.
    gh.routes.clear()
    gh.answer("runs?status=queued", _runs((1, 3)))
    gh.answer("runs?status=in_progress", _runs())
    hosted = _boxed(BOX_JOBS[0], "queued", 2800, "ubuntu-latest")
    gh.answer("/runs/1/attempts/3/jobs", {"jobs": [kept, hosted]})
    again = _sweep(gh)
    assert again.returncode == 0, again.stdout + again.stderr
    assert gh.posts() == _moved(1), "no second restart"


def test_the_sweep_remembers_which_attempt_it_cancelled(gh: Gh) -> None:
    gh.answer("runs?status=queued", _runs((1, 2)))
    gh.answer("runs?status=in_progress", _runs())
    gh.answer("/runs/1/attempts/2/jobs", {"jobs": [_boxed(BOX_JOBS[0], "queued", 2800)]})
    gh.answer("/runs/1", {"seq": [{**STOPPING, "run_attempt": 2}, {**STOPPED, "run_attempt": 2}]})
    gh.answer("/pulls", _pr())
    first = _sweep(gh)
    assert first.returncode == 1 and gh.posts() == _moved(1)[:1], first.stdout + first.stderr
    gh.routes.clear()
    gh.answer("runs?status=", _runs())
    gh.answer("/runs/1", {**STOPPED, "run_attempt": 2})
    gh.answer("/pulls", _pr())
    second = _sweep(gh)
    assert second.returncode == 0, second.stdout + second.stderr
    assert gh.posts() == _moved(1)


def test_the_sweep_reads_a_pending_line_without_an_attempt_as_the_first(gh: Gh) -> None:
    (gh.dir / "pending.txt").write_text(f"1 pull_request {'a' * 40} {int(time.time())}\n")
    gh.answer("runs?status=", _runs())
    gh.answer("/runs/1", STOPPED)
    gh.answer("/pulls", _pr())
    done = _sweep(gh)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == _moved(1)[1:]


def test_each_cancelled_run_gets_its_own_time_to_stop(gh: Gh) -> None:
    gh.answer("runs?status=queued", _runs((1, 1), (2, 1)))
    gh.answer("runs?status=in_progress", _runs())
    for run in (1, 2):
        gh.answer(f"/runs/{run}/", {"jobs": [_boxed(BOX_JOBS[0], "queued", 2800)]})
    gh.answer("/runs/1", STOPPING)
    gh.answer("/runs/2", {"seq": [STOPPING, STOPPING, STOPPED]})
    gh.answer("/pulls", _pr())
    done = _sweep(gh, CI_STUCK_RESTART_SECONDS="3")
    assert done.returncode == 1, done.stdout + done.stderr
    assert gh.posts() == [_moved(1)[0], *_moved(2)], "run 1 never stopping must not cost run 2"


def test_a_later_sweep_restarts_what_an_earlier_one_could_not(gh: Gh) -> None:
    _one_stuck(gh)
    gh.answer("/runs/1", {"seq": [STOPPING, STOPPED]})
    gh.answer("/pulls", _pr())
    first = _sweep(gh)
    assert first.returncode == 1 and gh.posts() == _moved(1)[:1], first.stdout + first.stderr
    # A cancelled run is in neither list any more: only the pending file names it.
    gh.routes.clear()
    gh.answer("runs?status=", _runs())
    gh.answer("/runs/1", STOPPED)
    gh.answer("/pulls", _pr())
    second = _sweep(gh)
    assert second.returncode == 0, second.stdout + second.stderr
    assert gh.posts() == _moved(1)
    third = _sweep(gh)
    assert third.returncode == 0 and gh.posts() == _moved(1), "it is off the file"


def test_a_pending_run_is_not_cancelled_again_and_expires(gh: Gh) -> None:
    _one_stuck(gh)
    gh.answer("/runs/1", STOPPING)
    (gh.dir / "pending.txt").write_text(f"1 pull_request {'a' * 40} {int(time.time())}\n")
    done = _sweep(gh)
    assert done.returncode == 1 and gh.posts() == [], done.stdout + done.stderr
    (gh.dir / "pending.txt").write_text(f"1 pull_request {'a' * 40} 1\n")
    gh.routes.clear()
    gh.answer("runs?status=", _runs())
    old = _sweep(gh)
    assert old.returncode == 1 and "giving up" in old.stdout
    assert (gh.dir / "pending.txt").read_text() == ""


def test_giving_up_on_one_run_keeps_the_others_on_file(gh: Gh) -> None:
    gh.answer("runs?status=", _runs())
    gh.answer("/runs/", STOPPING)
    fresh = f"2 pull_request {'a' * 40} {int(time.time())} 1"
    (gh.dir / "pending.txt").write_text(f"1 pull_request {'a' * 40} 1\n{fresh}\n")
    assert _sweep(gh).returncode == 1
    assert (gh.dir / "pending.txt").read_text() == fresh + "\n"


@pytest.mark.parametrize("pulls", [_pr(head="b"), _pr(state="closed"), []])
def test_the_sweep_does_not_restart_a_pull_request_run_that_is_out_of_date(
    gh: Gh, pulls: list[dict[str, Any]]
) -> None:
    _one_stuck(gh)
    gh.answer("/runs/1", STOPPED)
    gh.answer("/pulls", pulls)
    done = _sweep(gh)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == _moved(1)[:1] and "not restarting it" in done.stdout
    assert (gh.dir / "pending.txt").read_text() == ""


def test_the_sweep_waits_when_the_pull_request_cannot_be_read(gh: Gh) -> None:
    _one_stuck(gh)
    gh.answer("/runs/1", STOPPED)
    gh.answer("/pulls", None)
    done = _sweep(gh)
    assert done.returncode == 1 and gh.posts() == _moved(1)[:1], done.stdout + done.stderr
    assert (gh.dir / "pending.txt").read_text().startswith("1 pull_request ")


def test_the_pending_file_is_carried_between_sweeps() -> None:
    steps = _wf("fork-backstop.yml")["jobs"]["scan"]["steps"]
    restore, sweep, save = steps[1:4]
    assert restore["uses"].startswith("actions/cache/restore@")
    assert save["uses"].startswith("actions/cache/save@") and "always()" in save["if"]
    assert restore["with"]["path"] == save["with"]["path"] == "ci-stuck-sweep/pending.txt"
    assert save["with"]["key"].startswith(restore["with"]["restore-keys"])
    assert restore["continue-on-error"] is True and save["continue-on-error"] is True
    assert "scripts/ci-stuck-sweep.sh" in sweep["run"]


def test_the_sweep_does_not_depend_on_the_routing_switch() -> None:
    step = _wf("fork-backstop.yml")["jobs"]["scan"]["steps"][2]
    assert "if" not in step and "CI_BOX_RUNNER" not in json.dumps(step)


def test_the_sweep_can_neither_fail_nor_skip_the_leak_scan() -> None:
    job = _wf("fork-backstop.yml")["jobs"]["scan"]
    names = [s.get("name") for s in job["steps"]]
    sweep = job["steps"][2]
    assert names[:3:2] == ["Checkout", "Restart CI runs whose box jobs never started"]
    assert job["steps"][0]["with"]["persist-credentials"] is False
    assert sweep["continue-on-error"] is True and sweep["timeout-minutes"] <= 5
    assert set(sweep["env"]) == {"GH_TOKEN", "GH_REPO"}, "no denylist secret reaches it"
    assert job["permissions"] == {"contents": "read", "actions": "write", "pull-requests": "read"}


# --- the fallback ---------------------------------------------------------------------------------


def _fallback(gh: Gh, waited: int, runner: str | None = None) -> subprocess.CompletedProcess[str]:
    ran = _job(BOX_JOBS[0], "completed", conclusion="success", runner_name="ae-box-1")
    lost = _job(
        BOX_JOBS[1],
        "completed",
        conclusion="cancelled",
        runner_name=runner,
        created_at=_ago(waited),
        completed_at=_ago(0),
    )
    web = _job(BOX_JOBS[2], "completed", conclusion="success", runner_name="ae-box-3")
    image = _job("Two-stage image runs the pinned version", "completed", conclusion="success")
    gh.answer("/attempts/1/jobs", {"jobs": [ran, lost, web, image]})
    gh.answer("/annotations", [])
    gh.answer("/pulls/7", {"head": {"sha": "a" * 40}})
    gh.answer("actions/runs/5", {"run_attempt": 1, "status": "completed"})
    step = _wf("ci-box-fallback.yml")["jobs"]["rerun"]["steps"][0]
    return gh.run(
        "bash",
        "-c",
        step["run"],
        RUN_ID="5",
        RUN_EVENT="pull_request",
        RUN_CONCLUSION="cancelled",
        HEAD_SHA="a" * 40,
        HEAD_BRANCH="topic",
        PR_NUMBER="7",
        RUN_ATTEMPT="1",
        RUN_STARTED_AT=_ago(4000),
    )


@pytest.mark.parametrize(("waited", "runner"), [(600, None), (2800, None), (2800, "ae-box-2")])
def test_the_fallback_leaves_a_plain_cancel_alone_however_long_the_wait(
    gh: Gh, waited: int, runner: str | None
) -> None:
    done = _fallback(gh, waited, runner)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == [] and "No rerun" in done.stdout


# --- a box job the kernel killed ------------------------------------------------------------------

SHUTDOWN = (
    "2026-12-24T08:31:44.413Z ##[error]The runner has received a shutdown signal. This can\n"
)
ORDINARY = "2026-12-24T08:31:44.397Z ##[error]Process completed with exit code 1.\n"
# A test that prints the sentence is not the runner saying it.
QUOTED = "2026-12-24T08:31:44.397Z E   'The runner has received a shutdown signal'\n"

FAKE_CURL = r"""#!/usr/bin/env bash
out=""
while [ $# -gt 0 ]; do
  if [ "$1" = -o ]; then out="$2"; shift; fi
  shift
done
echo curl >> "$FAKE_GH_DIR/curl.log"
[ -f "$FAKE_GH_DIR/job.log" ] || exit 22
cp "$FAKE_GH_DIR/job.log" "$out"
"""


def _killed(
    gh: Gh,
    tmp_path: Path,
    log: str | None,
    note: str = "Process completed with exit code 143.",
    attempt: str = "1",
    started_at: str | None = None,
    image: str | None = "success",
    now: dict[str, Any] | str | None = "unchanged",
) -> subprocess.CompletedProcess[str]:
    curl = tmp_path / "bin" / "curl"
    curl.write_text(FAKE_CURL, encoding="utf-8", newline="\n")
    curl.chmod(0o755)
    if log is not None:
        (gh.dir / "job.log").write_text(log)
    ok = [_job(n, "completed", conclusion="success", runner_name="ae-box-1") for n in BOX_JOBS[1:]]
    dead = _job(
        BOX_JOBS[0],
        "completed",
        conclusion="failure",
        runner_name="ae-box-2",
        started_at=started_at or _ago(100),
        steps=[{"conclusion": "failure"}],
    )
    built = (
        [_job("Two-stage image runs the pinned version", "completed", conclusion=image)]
        if image
        else []
    )
    gh.answer(f"/attempts/{attempt}/jobs", {"jobs": [dead, *ok, *built]})
    gh.answer("/annotations", [{"message": note}])
    gh.answer("/pulls/7", {"head": {"sha": "a" * 40}})
    if now == "unchanged":
        now = {"run_attempt": int(attempt), "status": "completed"}
    gh.answer("actions/runs/5", now)
    step = _wf("ci-box-fallback.yml")["jobs"]["rerun"]["steps"][0]
    return gh.run(
        "bash",
        "-c",
        step["run"],
        RUN_ID="5",
        RUN_EVENT="pull_request",
        RUN_CONCLUSION="failure",
        HEAD_SHA="a" * 40,
        HEAD_BRANCH="topic",
        PR_NUMBER="7",
        RUN_ATTEMPT=attempt,
        RUN_STARTED_AT=_ago(600),
        GH_TOKEN="t",
        RUNNER_TEMP=str(tmp_path),
    )


@pytest.mark.parametrize("attempt", ["1", "3"])
def test_the_fallback_reruns_a_box_job_whose_log_shows_the_shutdown(
    gh: Gh, tmp_path: Path, attempt: str
) -> None:
    done = _killed(gh, tmp_path, ORDINARY + SHUTDOWN, attempt=attempt)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == ["api -X POST repos/o/r/actions/runs/5/rerun-failed-jobs"]


@pytest.mark.parametrize("log", [ORDINARY, QUOTED])
def test_the_fallback_leaves_an_ordinary_test_failure(gh: Gh, tmp_path: Path, log: str) -> None:
    done = _killed(gh, tmp_path, log)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == [] and "No rerun" in done.stdout


def test_the_fallback_warns_when_the_log_cannot_be_read(gh: Gh, tmp_path: Path) -> None:
    done = _killed(gh, tmp_path, None)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == [] and "Warning: could not read the log" in done.stdout


def test_the_fallback_does_not_rerun_a_job_past_its_time_limit(gh: Gh, tmp_path: Path) -> None:
    note = "The job has exceeded the maximum execution time of 1h0m0s"
    done = _killed(gh, tmp_path, SHUTDOWN, note=note)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == [] and not (gh.dir / "curl.log").exists()


def test_the_fallback_ignores_a_job_kept_from_an_earlier_attempt(gh: Gh, tmp_path: Path) -> None:
    done = _killed(gh, tmp_path, SHUTDOWN, attempt="2", started_at=_ago(5000))
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == [] and not (gh.dir / "curl.log").exists()


@pytest.mark.parametrize(
    ("attempt", "actor", "want"),
    [
        (1, "github-actions[bot]", True),
        (1, "someone", True),
        (2, "owner", True),
        (2, "github-actions[bot]", False),
        (3, "someone", False),
    ],
)
def test_the_fallback_never_acts_on_its_own_rerun(attempt: int, actor: str, want: bool) -> None:
    body = _wf("ci-box-fallback.yml")["jobs"]["rerun"]["if"]
    listed = (
        f"contains({_LIST}, format(',{{0}},', github.event.workflow_run.triggering_actor.login))"
    )
    assert listed in body
    body = body.replace(listed, repr(f",{actor}," in ",owner,other,"))
    for name, value in (
        ("github.repository", "analyticendeavors/omnigent-ae"),
        ("github.event.workflow_run.run_attempt", attempt),
        ("github.event.workflow_run.conclusion", "failure"),
        ("github.event.workflow_run.event", "pull_request"),
        ("vars.CI_BOX_RUNNER", "on"),
    ):
        body = body.replace(name, repr(value))
    body = body.replace("&&", " and ").replace("||", " or ")
    assert bool(eval(body, {"__builtins__": {}})) is want  # our own workflow file


# --- what has to stay in step ---------------------------------------------------------------------


def _strings(node: Any) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        node = list(node.values())
    return [s for child in node for s in _strings(child)] if isinstance(node, list) else []


def test_every_routing_expression_checks_the_author_and_the_attempt() -> None:
    ci = _wf("ci.yml")
    routing = [s for s in _strings(ci) if "vars.CI_BOX_RUNNER" in s and "${{" in s]
    # runs-on of three jobs, DEPLOY_MARKER, the watchdog.
    assert len(routing) == 5
    for expression in routing:
        assert f"{NEW_ATTEMPT} && {AUTHOR_CHECK} && (inputs.runner == 'box'" in expression
        assert "!startsWith(github.head_ref, 'dependabot/')" in expression
        assert expression.count("github.run_attempt") == 1
    # The docker tests run whatever the attempt and the switch say: a later attempt may move
    # only the python job back to the box.
    docker = [
        step["if"]
        for step in ci["jobs"]["image"]["steps"]
        if "docker-backed deploy tests" in step.get("name", "").lower()
    ]
    assert len(docker) == 5
    assert set(docker) == {
        f"${{{{ !cancelled() && {AUTHOR_CHECK} && !startsWith(github.head_ref, 'dependabot/') }}}}"
    }


@pytest.mark.parametrize(
    ("image", "verb"),
    [
        ("success", "rerun-failed-jobs"),
        ("failure", "rerun"),
        ("cancelled", "rerun"),
        ("skipped", "rerun"),
        (None, "rerun"),
    ],
)
def test_the_fallback_reruns_everything_unless_the_image_job_passed(
    gh: Gh, tmp_path: Path, image: str | None, verb: str
) -> None:
    done = _killed(gh, tmp_path, SHUTDOWN, image=image)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == [f"api -X POST repos/o/r/actions/runs/5/{verb}"]


@pytest.mark.parametrize("image", ["success", "failure"])  # the partial and the full rerun
@pytest.mark.parametrize(
    "now",
    [{"run_attempt": 2, "status": "completed"}, {"run_attempt": 1, "status": "in_progress"}],
)
def test_the_fallback_leaves_a_run_that_moved_on(
    gh: Gh, tmp_path: Path, image: str, now: dict[str, Any]
) -> None:
    done = _killed(gh, tmp_path, SHUTDOWN, image=image, now=now)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == [] and "moved on from attempt 1" in done.stdout


@pytest.mark.parametrize("image", ["success", "failure"])
def test_the_fallback_does_not_rerun_when_the_run_cannot_be_read_again(
    gh: Gh, tmp_path: Path, image: str
) -> None:
    done = _killed(gh, tmp_path, SHUTDOWN, image=image, now=None)
    assert done.returncode == 0, done.stdout + done.stderr
    assert gh.posts() == [] and "Warning: could not read run 5 again" in done.stdout


@pytest.mark.parametrize(
    ("environment", "workers"), [("self-hosted", "8"), ("github-hosted", "2"), (None, "auto")]
)
def test_the_test_workers_per_runner(environment: str | None, workers: str) -> None:
    if shutil.which("just") is None:
        pytest.skip("just is not on PATH")
    env = {k: v for k, v in os.environ.items() if k != "RUNNER_ENVIRONMENT"}
    if environment:
        env["RUNNER_ENVIRONMENT"] = environment
    done = subprocess.run(
        ["just", "--evaluate", "xdist_workers"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip() == workers


def test_every_copy_of_the_box_job_names_and_the_wait_agree() -> None:
    ci = _wf("ci.yml")["jobs"]
    assert [ci[j]["name"] for j in ("upstream-smoke", "python", "web")] == BOX_JOBS
    copies = [
        json.loads(found)
        for path in (WORKFLOWS / "ci.yml", WORKFLOWS / "ci-box-fallback.yml", SWEEP)
        for found in re.findall(r"names='(\[.*?\])'", path.read_text(encoding="utf-8"))
    ]
    assert copies == [BOX_JOBS] * 3
    assert "CI_STUCK_SECONDS:-2700" in SWEEP.read_text(encoding="utf-8")


def test_the_per_merge_jobs_that_did_nothing_stay_off() -> None:
    scorecard = _wf("scorecard.yml")
    on = scorecard.get("on", scorecard.get(True))
    assert set(on) == {"schedule", "workflow_dispatch"}, "a private repository paid per merge"


def test_every_box_job_clears_its_leftover_test_files_first(tmp_path: Path) -> None:
    ci = _wf("ci.yml")["jobs"]
    steps = [
        next(s for s in ci[job]["steps"] if "left in /tmp" in s.get("name", ""))
        for job in ("upstream-smoke", "python", "web")
    ]
    assert steps == [steps[0]] * 3
    assert steps[0]["if"] == "runner.environment == 'self-hosted'"
    body = steps[0]["run"]
    assert body.startswith("set -euo pipefail\n") and "${{" not in body
    # Run it against a stand-in folder, never the real /tmp.
    gone = ["pytest-of-ghrunner", "omnigent-abc"]
    kept = ["other", "my-omnigent-notes", "other/pytest-of-nested"]
    for name in gone + kept:
        (tmp_path / name).mkdir()
    subprocess.run(
        ["bash", "-c", body.replace("/tmp", shlex.quote(str(tmp_path)))], check=True, timeout=60
    )
    assert not [name for name in gone if (tmp_path / name).exists()]
    assert all((tmp_path / name).exists() for name in kept)
