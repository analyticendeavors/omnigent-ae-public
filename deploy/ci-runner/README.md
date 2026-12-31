# CI box runners

Five GitHub Actions self-hosted runners on the owner's Linux box, so the test jobs of
`.github/workflows/ci.yml` stop costing billed minutes. CI is the organisation's biggest
Actions cost (about 60 runs a day, 27 billed minutes each, all on `ubuntu-latest`).
When the box is off or a job loses its runner, the run is rerun on GitHub-hosted runners
by itself, so a power outage costs time, never a red merge gate.

Nothing here changes CI until the repository variable `CI_BOX_RUNNER` is `on`. Unset
(the state when this was written), every job runs on `ubuntu-latest` exactly as before.

## How a run is routed

- Box-eligible jobs: `upstream-smoke`, `python`, `web`. Their
  `runs-on` is `["self-hosted","ae-box"]` when the routing expression in `ci.yml` is true
  and `ubuntu-latest` otherwise. `image` (needs docker) and `leaks` always stay hosted, and
  so does `patches` since 2026-12-11 (with the `rules` check, a step of it since 2026-12-23): it finishes in under a minute on GitHub but
  waited about 7 minutes on average for a box runner behind the 10-minute suites (23 and 29
  minutes at worst), and one of them still queued at 30 minutes made the watchdog send the
  whole run to GitHub.
- The expression is true only on the first attempt of a run (`github.run_attempt == '1'`)
  or on a later attempt started by a login in `CI_BOX_AUTHORS` (`github.triggering_actor`,
  2026-12-24: hosted reruns took 35 to 55 minutes), and only when the author's login (PR author, else the actor) is in the repository variable
  `CI_BOX_AUTHORS` (the owner's two GitHub logins, comma separated, no spaces), and either
  the dispatch input `runner` is `box`, or `CI_BOX_RUNNER` is `on`, the input is not
  `hosted`, and the branch is not `dependabot/*`. The logins live in a variable because the
  leak scanner's denylist blocks them in committed text. Unset, nobody qualifies, so it
  fails safe to hosted; setting `CI_BOX_AUTHORS` alone changes nothing while
  `CI_BOX_RUNNER` is unset. Anyone else's code never reaches the box, not even by a forced dispatch
  or when an allowed person reruns their run. A rerun started with the workflow token
  (`github-actions[bot]`: the fallback and the hourly sweep) goes to GitHub.
- The runner user has no docker access on purpose. Tests marked `docker`
  (`tests/deploy/conftest.py`) are deselected in the `python` job on the box and run instead
  as extra steps of the `image` job (always hosted, and already a required check, so a red
  docker test still blocks a merge). Those steps run for every run by a `CI_BOX_AUTHORS`
  login except on `dependabot/*` branches, on every attempt and with routing on or off (off, the
  docker tests run twice, a few minutes), so a rerun that moves only the `python` job back to
  the box cannot skip them.
- Job "Box watchdog" (hosted, skipped when routing is off) polls every 30 s. If the box
  jobs are queued and no job in the repository is running on an `ae-box-*` runner (the box
  looks off), its step "Cancel: box jobs never started" cancels the run after 2 minutes. Once
  one box job of the run has started, the box is alive and the watchdog ends (2026-12-23; it
  used to stay on a paid runner until all three had started). While the box is busy with other
  runs and none of ours has started, it waits up to 30 minutes. API errors are retried and never fail
  the job; status unknown for 2 minutes also cancels. Without it, a job queued for a dead
  box waits 24 hours.
- `.github/workflows/ci-box-fallback.yml` fires when a CI run ends cancelled or failed, on
  its first attempt or on a later one started by a login in `CI_BOX_AUTHORS`. It reruns
  once, only when the watchdog cancelled the run, a failed box job shows a lost-runner
  annotation, or a failed job on an `ae-box-*` runner has "The runner has received a
  shutdown signal" in its log (a memory kill stops the whole runner unit and leaves only
  "exit code 143" in the annotations, 2026-12-24). It never reruns an ordinary test
  failure, and only while the run's commit is still the latest on its PR or on `main`. Its
  own rerun goes to GitHub and is not acted on again, so it cannot loop. Since 2026-12-11 it
  reruns only the failed and cancelled jobs, so jobs that passed on the box keep their
  result; before, every job reran and each fallback cost 30 to 40 minutes. It still reruns
  the whole run when a box job is missing from the attempt (a job never created cannot be
  rerun) or the `image` job did not pass (a run keeps the workflow file it started with, and an
  older `ci.yml` skips the docker tests on a later attempt). Right before the rerun it reads the
  run again and does nothing if a newer attempt exists or the read fails. Its
  decision and reason are in the job summary either way.
- `scripts/ci-stuck-sweep.sh`, a step of the hourly `fork-backstop.yml`, covers a box that
  dies after the watchdog has left, or a rerun the watchdog is not part of: it cancels a CI
  run, on any attempt, with a job queued for the box over 45 minutes and starts it again on
  GitHub, whether or not routing is still on (the workflow token starts it, so it cannot go
  back to the box and loop).
  A run a person cancels is left alone. A restart that does not finish is kept in the Actions
  cache and tried again by the next sweep, for up to 24 hours. A pull request run whose head
  moved or whose pull request closed is not restarted. A dropped or late hourly run makes that wait longer;
  it never turns a gate green.
- "Re-run failed jobs" keeps a watchdog that passed, so with the box down those jobs wait for
  the hourly sweep. To go sooner, cancel the run and dispatch `ci.yml` with `runner=hosted`.
- On a push to `main` none of this starts when the pull request already proved the same tree
  (`ci.yml`, header, "Pushes to main").
- A manual dispatch gets its own concurrency group (`github.run_id`), so several dispatches
  of one commit no longer cancel each other (the drills need this).

## Kill switch

Set repository variable `CI_BOX_RUNNER` to `off`, or delete it (Settings, Secrets and
variables, Actions, Variables; or `gh variable set CI_BOX_RUNNER -R analyticendeavors/omnigent-ae --body off`).
The next run starts on GitHub. A run already queued for the box: cancel it and rerun.
The switch does not reach a dispatch started with `runner=box`: rerunning it goes to the box
again, so dispatch again with `runner=hosted`.
For a long box outage, switch it off: while it is `on` and the box is down, every run first
waits about 2 minutes for the watchdog before the hosted rerun.

## Install

Run once from the owner's Windows PowerShell (needs `gh` signed in as an admin of the
repository on the box, and this repository cloned at `~/repos/omnigent-ae` on it). Replace
`<user>` and `<box>` with the box login and its address. The token goes through a mode-600
file, not the command line: the script reads it, deletes it, and `rm` removes it if the
script never ran. Since 2026-12-29 `install.sh` requires `--repo <owner>/<repo>` whenever a
runner still has to be registered; `--limits`, and a re-run with every runner registered, do not.

```powershell
ssh -t <user>@<box> "umask 077 && gh api -X POST repos/<owner>/<repo>/actions/runners/registration-token --jq .token > ~/ci-runner-token && sudo bash ~/repos/omnigent-ae/deploy/ci-runner/install.sh --repo <owner>/<repo> ~/ci-runner-token; rm -f ~/ci-runner-token"
```

(`config.sh --token` still shows the token in the process list for a few seconds. It is a
registration-only token that expires in about an hour.)

`install.sh` creates the `ghrunner` user (no sudo, not in `docker`, not in the owner's
group) and refuses to continue if another directory under `/home` can be read or searched
by others (fix with `chmod o-rwx`). It apt-installs `shellcheck` and `webp`, downloads
actions/runner 2.338.2 (sha256 checked), registers `ae-box-1` to `ae-box-5` with labels
`self-hosted,ae-box`, writes a job-started hook, and installs `ghrunner.slice` (the limits
below) and `ghrunner@.service`, enabled for 1 to 5 so they start at boot.
Each runner has its own `HOME` (`home-N`), so one job's cleanup hook never touches a
neighbour's tools; the hook empties that `~/.local/bin` and runner temp files older than a
minute. The unit also sets `ProtectHome=tmpfs` with only the `ghrunner` user's home bound back,
`ProtectSystem=full`, `PrivateTmp` and `NoNewPrivileges`, so a job sees that home,
`/usr`, `/opt` and its own `/tmp`, not the owner's home. That `/tmp` is memory and outlives a
job until the unit restarts, so each box job in `ci.yml` first removes the runner user's
`pytest-of-*` and `omnigent-*` entries left by earlier jobs (2026-12-24).

Each runner also has its own tool cache, `toolcache-N` in the `ghrunner` home, which its unit
mounts at `/opt/hostedtoolcache` (set as `RUNNER_TOOL_CACHE` and `AGENT_TOOLSDIRECTORY` in
that runner's `.env`). That is the path actions/setup-python's prebuilt Pythons are linked
against: unpacked in a runner's own `_work/_tool`, they load `libpython` only through
`LD_LIBRARY_PATH`, so every test that starts Python with a clean environment failed (the
first parity drill, 2026-11-07). One cache per runner, not one shared cache, because setup
actions replace a version directory without a lock: two runners filling a shared cache at
once could leave a complete marker beside a half-copied tree. On the host,
`/opt/hostedtoolcache` stays an empty, root-owned mount point.

Run it again any time: it checks each runner's version and registration, reconfigures or
upgrades only the ones that are missing or out of date, and restarts only the units it
changed; a unit running a job, unchanged, is left alone. A rerun needs no token file unless
a runner must be registered. A runner it does change is restarted even mid-job (that job
turns red, and its rerun goes to GitHub), so run it while no box job is running. The first
rerun after the tool cache change (2026-11-07) changes the unit and every runner's `.env`,
so it restarts all five.

Then set the allowed authors (once; a comma list of the two logins, no spaces). The drills
need this first; on its own it changes nothing while `CI_BOX_RUNNER` is unset:
`gh variable set CI_BOX_AUTHORS -R analyticendeavors/omnigent-ae --body "<login1>,<login2>"`.

Check: `ssh <user>@<box> "systemctl list-units 'ghrunner@*'"`, and
`gh api repos/analyticendeavors/omnigent-ae/actions/runners --jq '.runners[] | [.name,.status]'`
shows five `online`.

Remove: `ssh -t <user>@<box> "umask 077 && gh api -X POST repos/<owner>/<repo>/actions/runners/remove-token --jq .token > ~/ci-runner-token && sudo bash ~/repos/omnigent-ae/deploy/ci-runner/uninstall.sh ~/ci-runner-token; rm -f ~/ci-runner-token"`
(stops the units, deregisters the runners, removes the units; keeps the user and packages).

## CI's share of the box

The five runners share one slice. The kernel scales its CPU as demand changes, within
milliseconds, so there is no scaler program to run or to break:

| Limit | Value | What it does |
|---|---|---|
| `CPUWeight` | 30 | CI's part when others want the CPU too. `user.slice` (chats and renders) and `system.slice` (the server's containers) weigh 100 each. On 32 cores CI gets about 7 when only one of them wants everything (30 of 130), about 4 when both do (30 of 230). |
| `CPUQuota` | 75% of the cores (2400% on 32) | The ceiling, as an average over each 100 ms. CI bursts this far into idle time. It reserves no cores: CI can run on all 32 for part of a period, then waits. |
| `MemoryMax` | 32G | CI's memory, page cache included. |

Each box job runs the policies and deploy suites with 8 pytest workers (`xdist_workers` in
the `justfile`, 2026-12-24). `-n auto` started 16, and one policies suite then held 6.7 GB
(5.3 GB with 12, 4.1 GB with 8); five jobs share the 32G, and the kernel killed test
processes at 7 moments from 2026-12-22 to 24.

Set them, live, with no runner restart: `sudo bash ~/repos/omnigent-ae/deploy/ci-runner/install.sh --limits`.
It also removes values set by hand with `systemctl set-property`, which would win over the file.

The ceiling was 1200% until 2026-12-16. With three box jobs running, CI then used exactly 12.0
cores and was stopped in 100% of its time slices while about 6 cores were idle; its web tests
timed out. To see whether the ceiling binds, compare `nr_throttled` with `nr_periods` in
`/sys/fs/cgroup/ghrunner.slice/cpu.stat` a minute apart.

## Stall watchdog

Added 2026-12-11. Box jobs stalled for 30 to 60+ minutes in "Run the AE package suites"
with pytest long finished. Runner 2's worker log showed the step's output fully read
(`STDOUT/STDERR stream read finished` at 18:56:40 UTC, a healthy 7.7 minute suite), then
the worker waiting for the step process to exit although it was already gone: on cancel,
SIGINT and SIGTERM both failed with "no such process". One worker thread spun meanwhile.
A job cancel freed only two of five stuck runners; `systemctl restart ghrunner@N` freed
the rest. Why the worker misses the exit is not known yet.

`stall-watchdog.sh` runs as root every 2 minutes (`ghrunner-stall-watchdog.timer`). A
worker with no child process is usually between steps, for seconds, though it can also wait
idle (an action download retrying after HTTP 429 waits up to 10 minutes); a stalled worker
spins instead (30 to 80 percent of a core on 2026-12-11). When the same worker has had no
child at two checks 5 minutes or more apart and used at least 20 percent of a core in
between, the script saves its
threads, the busiest thread's kernel stack, a 5 second `strace -c` of that thread and the
last 80 lines of its worker log (lines mentioning a token, authorization, bearer or a
secret dropped; read as the `ghrunner` user, only a regular file and not a symlink, at most
2 MB in 10 s, because CI jobs can write that folder) under `/var/log/ghrunner-stall/<UTC time>-runner-<n>/` (root and the
`adm` group can read it; the newest 30 are kept), checks once more that the worker still has no child, then restarts `ghrunner@<n>`. That
job turns red; its log says the runner got a shutdown signal, so the fallback reruns it on
GitHub. A rerun of the job by a login in `CI_BOX_AUTHORS` goes to the box again. The first saved stack and strace should show the root cause.

Install or update, on the box: `sudo bash ~/repos/omnigent-ae/deploy/ci-runner/install-stall-watchdog.sh`
(installs `strace` if missing; changes no runner unit). Remove: the same with `remove`.
Watch: `journalctl -u ghrunner-stall-watchdog.service`. To save evidence without
restarting, add `Environment=STALL_RESTART=0` to the service with `systemctl edit`.

## Drills (Friday, in order; all with the box installed and `CI_BOX_RUNNER` still unset)

Dispatches use `-f runner=box`, which routes to the box without `CI_BOX_RUNNER` (but only for a login in `CI_BOX_AUTHORS`). Use
`--ref main` once this is merged. Watch a run with `gh run watch <id> -R analyticendeavors/omnigent-ae`;
see where its jobs ran with
`gh run view <id> -R analyticendeavors/omnigent-ae --json jobs --jq '.jobs[] | [.name,.runnerName,.conclusion]'`.

1. **Parity.** Ten box runs, three of them at once, all green.
   ```bash
   for i in 1 2 3; do gh workflow run ci.yml -R analyticendeavors/omnigent-ae --ref main -f runner=box; done
   # when those finish, seven more, one after another:
   for i in 1 2 3 4 5 6 7; do gh workflow run ci.yml -R analyticendeavors/omnigent-ae --ref main -f runner=box; sleep 600; done
   gh run list -R analyticendeavors/omnigent-ae --workflow ci.yml --limit 10 --json conclusion --jq 'map(.conclusion) | unique'
   ```
   Pass: `["success"]`, the three eligible jobs show `ae-box-N` runner names, and the
   "Docker-backed deploy tests" steps of the image job ran and passed in each.
2. **Box off.** The box is down, a run still ends green on GitHub.
   ```bash
   ssh -t <user>@<box> "sudo systemctl stop 'ghrunner@*'"
   gh workflow run ci.yml -R analyticendeavors/omnigent-ae --ref main -f runner=box
   ```
   Pass: the watchdog cancels attempt 1 after about 2 minutes, "CI box fallback" reruns it, attempt 2
   passes on `ubuntu-latest` (`gh run view <id> --json attempt,conclusion`). For a run that
   lands on GitHub at once, dispatch with `-f runner=hosted`.
3. **Race.** Same as drill 2 but read the evidence: units stopped before the jobs start.
   Pass: the box jobs sit `queued`, the watchdog job's step "Cancel: box jobs never
   started" runs after about 2 minutes and its summary says the fallback will rerun on GitHub,
   the run ends `cancelled`, then `gh run list -R analyticendeavors/omnigent-ae --workflow ci-box-fallback.yml --limit 1`
   shows a job whose summary says "Rerunning the failed and cancelled jobs", and attempt 2 passes.
   Start the box again afterwards: `ssh -t <user>@<box> "sudo systemctl start 'ghrunner@*'"`.
4. **Mid-job, and a real failure is not rerun.**
   ```bash
   gh workflow run ci.yml -R analyticendeavors/omnigent-ae --ref main -f runner=box
   # when "AE package lint and tests" shows in_progress:
   ssh -t <user>@<box> "sudo systemctl stop 'ghrunner@*'"
   ```
   Pass: the job fails, the fallback reruns the run, attempt 2 passes. A clean stop like this
   one (or a reboot) leaves only "The operation was canceled." on a job that concludes
   failure; a power cut leaves "lost communication with the server" once GitHub gives up on
   the runner. The fallback reruns on either (2026-11-07: before it knew the first, drill 4
   stayed red). Start the units again, then prove the negative on a throwaway branch:
   ```bash
   git switch -c drill/failing-test origin/main
   printf 'def test_drill_fails():\n    assert False\n' > tests/deploy/test_drill_fail.py
   git add tests/deploy/test_drill_fail.py && git commit -m "drill: a failing test" && git push -u origin drill/failing-test
   gh workflow run ci.yml -R analyticendeavors/omnigent-ae --ref drill/failing-test -f runner=box
   ```
   Pass: the run is red, the fallback job's summary says "No rerun", and the run has one
   attempt. Delete the branch (`git push origin --delete drill/failing-test`).
5. **Reboot** (only when the owner is physically home, in case the box does not come back).
   `ssh -t <user>@<box> "sudo reboot"`, wait a few minutes, then run the
   `gh api .../actions/runners` check from Install. Pass: all five `online` with no manual step.
6. **Seven-day watch.** With `CI_BOX_AUTHORS` set, `gh variable set CI_BOX_RUNNER -R analyticendeavors/omnigent-ae --body on`.
   Each day: `gh run list -R analyticendeavors/omnigent-ae --workflow ci.yml --limit 100 --json conclusion,attempt,createdAt`
   and `gh run list -R analyticendeavors/omnigent-ae --workflow ci-box-fallback.yml --limit 20`.
   Pass after seven days: no failure caused by the box, every fallback explained by a real box
   outage, and the Actions billed minutes (Settings, Billing) well below the old 60 x 27 a day.
   Any doubt: kill switch.
7. **Release after a rerun.** A rerun started with the workflow token may not fire
   `workflow_run`, so a push to `main` whose attempt 1 was rerun might never reach Release.
   Stop the box (`sudo systemctl stop 'ghrunner@*'`), push a trivial commit to `main` with
   `CI_BOX_RUNNER` on, wait for attempt 2 to pass, and confirm the Release workflow starts.
   If it does not, run it by dispatch: `gh workflow run release.yml -R analyticendeavors/omnigent-ae --ref main`.
   The fallback's job summary says this whenever it reruns a push run.
