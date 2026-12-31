#!/usr/bin/env bash
# Move CI runs whose box jobs never got a runner to GitHub-hosted runners. Added
# 2026-12-23, run hourly as a step of .github/workflows/fork-backstop.yml.
#
# Why: ci.yml's "Box watchdog" leaves as soon as one box job of the run has started. If the
# box dies after that, the run's other box jobs stay queued for up to 24 hours. This cancels
# such a run and starts it again. Any attempt counts (2026-12-24): an allowed person's rerun
# goes to the box too. The restart does not: the workflow token starts it, and ci.yml sends
# a later attempt to the box only for a login in CI_BOX_AUTHORS, so this cannot loop.
#
# It restarts only what it cancelled itself, so a run a person cancels stays cancelled. Each
# run is written to a pending file once its cancel is accepted and leaves it once restarted (or no
# longer wanted), so a restart that did not finish is tried again by the next sweep;
# fork-backstop.yml carries the file between runs in the Actions cache. It does not ask whether routing is on now: a run that asked for the box still waits for
# it after CI_BOX_RUNNER is turned off. .github/workflows/ci-box-fallback.yml also sees the
# cancelled run and leaves it alone, since none of its own reasons hold.
#
# Only the three box-eligible jobs count, and only while they are queued and ask for the
# `ae-box` label: the same jobs keep their names on hosted runners, and the jobs a later
# attempt kept from an earlier one are completed, not queued.
# A push to main that a newer push has overtaken is cancelled and not restarted, and neither
# is a pull request run whose head moved or whose pull request is no longer open: its rerun
# would share the newer run's concurrency group and cancel it.
#
# Usage: scripts/ci-stuck-sweep.sh
#   GH_REPO (owner/name) and GH_TOKEN (actions: write) must be set; gh and jq on PATH.
#   CI_STUCK_SECONDS overrides the 2700 s (45 minutes) a job may wait.
#   CI_STUCK_POLL overrides the 10 s between looks at a run that is still stopping.
#   CI_STUCK_RESTART_SECONDS overrides the 240 s each cancelled run gets to stop (the step's
#   limit is five minutes; the runs are polled together, so their windows do not add up).
#   CI_STUCK_STATE names the pending file (default ci-stuck-sweep/pending.txt). A run stays
#   on it for at most 24 hours.
# Exit 0 when every run was read and every stuck run handled, 1 when one was not.
set -euo pipefail

[[ "${GH_REPO:-}" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || {
  echo "ci-stuck-sweep: GH_REPO must be set to owner/name, got '${GH_REPO:-}'" >&2
  exit 2
}
limit="${CI_STUCK_SECONDS:-2700}"
[[ "$limit" =~ ^[0-9]+$ ]] || { echo "ci-stuck-sweep: CI_STUCK_SECONDS must be a number" >&2; exit 2; }

# Display names of the jobs that run on the box; keep in step with ci.yml.
names='["Upstream policy and extension suites","AE package lint and tests","Web workspace lint, type-check, extension bundle"]'
window="${CI_STUCK_RESTART_SECONDS:-240}"
[[ "$window" =~ ^[0-9]+$ ]] || { echo "ci-stuck-sweep: CI_STUCK_RESTART_SECONDS must be a number" >&2; exit 2; }
state="${CI_STUCK_STATE:-ci-stuck-sweep/pending.txt}"
rc=0
runs=""

declare -A pending=()   # run id -> "event head-sha cancelled-at attempt"
declare -A deadline=()  # run id -> $SECONDS at which this sweep stops waiting for it

save() {
  local id
  mkdir -p "$(dirname "$state")"
  for id in "${!pending[@]}"; do echo "$id ${pending[$id]}"; done >"${state}.tmp"
  mv "${state}.tmp" "$state"
}

forget() {
  unset "pending[$1]" "deadline[$1]"
  save
}

# What an earlier sweep cancelled and did not get started again.
if [ -f "$state" ]; then
  while read -r id event head since was; do
    was="${was:-1}" # a file written before 2026-12-24 named first attempts only
    [[ "$id" =~ ^[0-9]+$ && "$head" =~ ^[0-9a-f]{40}$ && "$since" =~ ^[0-9]+$ && "$was" =~ ^[0-9]+$ ]] || continue
    pending[$id]="$event $head $since $was"
  done <"$state"
fi
# Only once all are read: forget() rewrites the file from what is loaded.
for id in "${!pending[@]}"; do
  read -r event head since _ <<<"${pending[$id]}"
  if [ $(($(date +%s) - since)) -ge 86400 ]; then
    echo "::error::CI run ${id} was cancelled over 24 hours ago and never started again; giving up. Run: gh run rerun ${id}"
    rc=1
    forget "$id"
  else
    deadline[$id]=$((SECONDS + window))
  fi
done
for status in queued in_progress; do
  if ! found="$(gh api "repos/${GH_REPO}/actions/workflows/ci.yml/runs?status=${status}&per_page=100" \
      --jq '.workflow_runs[] | "\(.id) \(.event) \(.head_sha) \(.run_attempt)"')"; then
    echo "::warning::could not list the ${status} CI runs"
    rc=1
    continue
  fi
  runs="${runs}${found}"$'\n'
done

cancelled=0
mapfile -t lines < <(sort -u <<<"$runs")
for line in "${lines[@]}"; do
  read -r id event head was <<<"$line"
  [[ "$id" =~ ^[0-9]+$ && "$was" =~ ^[0-9]+$ ]] || continue
  [ -z "${pending[$id]:-}" ] || continue
  if ! jobs="$(gh api "repos/${GH_REPO}/actions/runs/${id}/attempts/${was}/jobs?per_page=100")"; then
    echo "::warning::could not read the jobs of CI run ${id}"
    rc=1
    continue
  fi
  stuck="$(jq -r --argjson names "$names" --argjson limit "$limit" \
    '[.jobs[] | select(.name as $n | $names | index($n)) | select((.labels // []) | index("ae-box")) | select(.status == "queued" and .created_at != null) | select(now - (.created_at | fromdateiso8601) >= $limit) | .name] | join("; ")' <<<"$jobs")"
  [ -n "$stuck" ] || continue
  echo "CI run ${id}: waited ${limit}s or more for the box: ${stuck}"
  if gh api -X POST "repos/${GH_REPO}/actions/runs/${id}/cancel" >/dev/null; then
    cancelled=$((cancelled + 1))
    # On file only once GitHub took the cancel, so the file never names a run someone else stopped.
    pending[$id]="$event $head $(date +%s) $was"
    save
    deadline[$id]=$((SECONDS + window))
  else
    echo "::warning::could not cancel CI run ${id}"
    rc=1
  fi
done

# Whether a cancelled run should still be started again: 0 yes, 1 no (something newer covers
# it, and a line says what), 2 not known yet. Asked right before the rerun.
wanted() {
  local id="$1" event="$2" head="$3" main open
  if [ "$event" = push ]; then
    # Unknown means restart: a second run costs minutes, a missing one leaves main untested.
    main="$(gh api "repos/${GH_REPO}/commits/main" --jq .sha)" || return 0
    [ "$main" = "$head" ] && return 0
    echo "CI run ${id}: main has moved on to ${main:0:12}; the newer run covers it."
    return 1
  fi
  [ "$event" = pull_request ] || return 0
  # Unknown waits: a stale rerun would cancel the newer run. head is checked to be a sha.
  open="$(gh api "repos/${GH_REPO}/commits/${head}/pulls" \
    --jq "[.[] | select(.state == \"open\" and .head.sha == \"${head}\")] | length")" || return 2
  [[ "$open" =~ ^[0-9]+$ ]] || return 2
  [ "$open" = 0 ] || return 0
  echo "CI run ${id}: no open pull request has ${head:0:12} as its head any more; not restarting it."
  return 1
}

# Start again what was cancelled. GitHub refuses a rerun until the run has stopped, so this
# looks at every pending run in turn until each has, or has used up its own window.
restarted=0
while [ "${#deadline[@]}" -gt 0 ]; do
  for id in $(printf '%s\n' "${!deadline[@]}" | sort -n); do
    read -r event head since was <<<"${pending[$id]}"
    if read -r status attempt conclusion < <(gh api "repos/${GH_REPO}/actions/runs/${id}" --jq '"\(.status) \(.run_attempt) \(.conclusion)"'); then
      if [ "$attempt" != "$was" ]; then # something else already started it again
        forget "$id"
        continue
      fi
      if [ "$status" = completed ] && [ "$conclusion" != cancelled ]; then
        # The cancel was accepted but the run finished on its own; nothing to start again.
        forget "$id"
        continue
      fi
      if [ "$status" = completed ]; then
        answer=0
        wanted "$id" "$event" "$head" || answer=$?
        if [ "$answer" = 1 ]; then
          forget "$id"
          continue
        fi
        if [ "$answer" = 0 ] && gh api -X POST "repos/${GH_REPO}/actions/runs/${id}/rerun" >/dev/null; then
          restarted=$((restarted + 1))
          forget "$id"
          continue
        fi
      fi
    fi
    if [ "$SECONDS" -ge "${deadline[$id]}" ]; then
      echo "::error::CI run ${id} was cancelled and could not be started again; the next sweep tries again. By hand: gh run rerun ${id}"
      rc=1
      unset "deadline[$id]"
    fi
  done
  [ "${#deadline[@]}" -eq 0 ] || sleep "${CI_STUCK_POLL:-10}"
done
echo "ci-stuck-sweep: cancelled ${cancelled} run(s), restarted ${restarted}, ${#pending[@]} still pending"
exit "$rc"
