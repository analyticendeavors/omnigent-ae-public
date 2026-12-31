#!/usr/bin/env bash
# Restart a CI box runner whose Runner.Worker lost track of its step (2026-12-11).
#
# On 2026-12-11 box jobs stalled in "Run the AE package suites" for 30 to 60+ minutes.
# Runner 2's worker log showed why: the step's output was fully read (18:56:40 UTC,
# a healthy 7.7 minute suite), then the worker waited for the step process to exit,
# though that process was already gone (the cancel at 19:05 got "no such process"
# for SIGINT and SIGTERM). One worker thread spun the whole time; a job cancel did not
# free three of five such runners, a `systemctl restart` did. Why the worker misses the
# exit is not known yet; this script saves the evidence each time and frees the runner.
#
# A worker with no child process is between steps, which usually lasts seconds, but it
# can also wait idle (an action download retrying after HTTP 429 waits up to 10 minutes).
# A stalled worker spins instead. So a runner counts as stalled only when the same worker
# pid has had no child at two checks GRACE seconds or more apart AND used at least
# MIN_CPU_PCT of one core in between. Then this script saves its threads, the busiest thread's kernel stack and a 5 second strace
# summary, plus the tail of its worker log (token-like lines dropped), under
# LOG_DIR/<UTC time>-runner-<n>/, checks once more that the same worker still has no
# child, then restarts ghrunner@<n>. The job turns red and
# its PR needs a fresh run; ci-box-fallback.yml reruns a lost run on GitHub.
#
# Run as root by ghrunner-stall-watchdog.timer every 2 minutes (install with
# install-stall-watchdog.sh). STALL_RESTART=0 saves the evidence and restarts
# nothing. The STALL_* paths exist for tests/deploy/test_ci_runner_stall_watchdog.py.
set -euo pipefail

PROC="${STALL_PROC_ROOT:-/proc}"
SLICE="${STALL_CGROUP_ROOT:-/sys/fs/cgroup/ghrunner.slice}"
STATE_DIR="${STALL_STATE_DIR:-/run/ghrunner-stall}"
LOG_DIR="${STALL_LOG_DIR:-/var/log/ghrunner-stall}"
RUNNER_USER="ghrunner"
RUNNER_HOME="${STALL_RUNNER_HOME:-/home/${RUNNER_USER}}"
SYSTEMCTL="${STALL_SYSTEMCTL:-systemctl}"
GRACE="${STALL_GRACE_S:-300}"
MIN_CPU_PCT="${STALL_MIN_CPU_PCT:-20}"
CLK_TCK="${STALL_CLK_TCK:-$(getconf CLK_TCK)}"
RESTART="${STALL_RESTART:-1}"
NOW="${STALL_NOW:-$(date +%s)}"
# The worker log sits in a folder the runner user, and so any CI job, can write. Root never
# opens it: the read runs as that user (a planted symlink to a root-only file is refused)
# and is capped in time and size (a FIFO or a device cannot hang the run). Tests set it empty.
READ_AS="${STALL_READ_AS-runuser -u ${RUNNER_USER} --}"
COUNT=5
KEEP=30

# /proc/<pid>/stat: the command name (field 2) may hold spaces or parentheses, so split
# what follows its last ") ". In that rest, field 2 is the parent pid and fields 12 and
# 13 are the user and system CPU time in clock ticks.
ppid_of() {
  local line
  line="$(cat "${PROC}/$1/stat" 2>/dev/null)" || return 1
  line="${line##*) }"
  # shellcheck disable=SC2086  # split the stat fields on purpose
  set -- $line
  echo "$2"
}

cpu_ticks() {
  local line
  line="$(cat "${PROC}/$1/stat" 2>/dev/null)" || { echo 0; return 0; }
  line="${line##*) }"
  # shellcheck disable=SC2086  # split the stat fields on purpose
  set -- $line
  echo $(("${12:-0}" + "${13:-0}"))
}

# Pids in one runner unit's cgroup (the runner does not make sub-cgroups).
unit_pids() {
  cat "${SLICE}/ghrunner@$1.service/cgroup.procs" 2>/dev/null || true
}

worker_of() {
  local p
  for p in $(unit_pids "$1"); do
    if [ "$(cat "${PROC}/${p}/comm" 2>/dev/null)" = "Runner.Worker" ]; then
      echo "$p"
      return 0
    fi
  done
}

has_child() {
  local p
  for p in $(unit_pids "$1"); do
    [ "$(ppid_of "$p" || true)" = "$2" ] && return 0
  done
  return 1
}

capture() {
  local n="$1" worker="$2" out busy
  out="${LOG_DIR}/$(date -u -d "@${NOW}" +%Y%m%dT%H%M%SZ)-runner-${n}"
  mkdir -p "$out"
  ps -L -o tid,pcpu,stat,wchan:32,comm -p "$worker" >"${out}/threads.txt" 2>&1 || true
  busy="$(ps -L -o tid=,pcpu= -p "$worker" 2>/dev/null | sort -k2 -rn | awk 'NR==1{print $1}')"
  if [ -n "$busy" ]; then
    cat "${PROC}/${worker}/task/${busy}/stack" >"${out}/busy-thread-stack.txt" 2>&1 || true
    if command -v strace >/dev/null 2>&1; then
      timeout -k 2 5 strace -c -p "$busy" >"${out}/busy-thread-strace.txt" 2>&1 || true
    fi
  fi
  # Newest Worker_*.log, only a regular file and not a symlink, last 2 MB, as the runner user.
  # shellcheck disable=SC2086,SC2016  # READ_AS is a command prefix; $1 is for the inner sh
  $READ_AS timeout -k 2 10 sh -c \
    'f="$(ls -t "$1"/Worker_*.log 2>/dev/null | head -1)"; [ -f "$f" ] && [ ! -L "$f" ] && tail -c 2000000 -- "$f"' \
    sh "${RUNNER_HOME}/runner-${n}/_diag" 2>/dev/null \
    | grep -v "Well known directory" | grep -viE "token|authorization|bearer|secret" \
    | tail -n 80 | cut -c1-300 >"${out}/worker-log-tail.txt" || true
  echo "$out"
}

mkdir -p "$STATE_DIR"
for n in $(seq 1 "$COUNT"); do
  state="${STATE_DIR}/runner-${n}"
  worker="$(worker_of "$n")"
  if [ -z "$worker" ] || has_child "$n" "$worker"; then
    rm -f "$state"
    continue
  fi
  ticks="$(cpu_ticks "$worker")"
  seen_pid=""
  seen_at=0
  seen_ticks=0
  [ ! -f "$state" ] || read -r seen_pid seen_at seen_ticks <"$state" || true
  case "${seen_at}:${seen_ticks}" in *[!0-9:]* | :* | *:) seen_pid="" ;; esac # damaged: start over
  if [ "$seen_pid" != "$worker" ]; then
    echo "$worker $NOW $ticks" >"$state"
    continue
  fi
  waited=$((NOW - 10#$seen_at))
  [ "$waited" -ge "$GRACE" ] || continue
  # CPU used since the first sighting, in percent of one core.
  used_pct=$(((ticks - 10#$seen_ticks) * 100 / (CLK_TCK * (waited > 0 ? waited : 1))))
  if [ "$used_pct" -lt "$MIN_CPU_PCT" ]; then
    # Idle without a child (a download retry, say): not the stall. Measure afresh.
    echo "$worker $NOW $ticks" >"$state"
    continue
  fi
  # Readable by root and the adm group (the owner's login is in adm), nobody else.
  mkdir -p "$LOG_DIR"
  chmod 0750 "$LOG_DIR"
  chgrp adm "$LOG_DIR" 2>/dev/null || true
  out="$(capture "$n" "$worker")"
  rm -f "$state"
  # The capture takes several seconds; the worker may have moved on meanwhile.
  if [ "$(worker_of "$n")" != "$worker" ] || has_child "$n" "$worker"; then
    echo "runner-${n}: Runner.Worker ${worker} started a child or exited during the capture; evidence in ${out}; not restarting"
    continue
  fi
  if [ "$RESTART" = "1" ]; then
    echo "runner-${n}: Runner.Worker ${worker} has had no child process for ${waited} s at ${used_pct}% of a core; evidence in ${out}; restarting ghrunner@${n}"
    "$SYSTEMCTL" restart "ghrunner@${n}.service" || echo "runner-${n}: restart failed; it is tried again after another full window" >&2
  else
    echo "runner-${n}: Runner.Worker ${worker} has had no child process for ${waited} s at ${used_pct}% of a core; evidence in ${out}; STALL_RESTART=0, not restarting"
  fi
done

# Keep the newest KEEP evidence folders.
if [ -d "$LOG_DIR" ]; then
  # shellcheck disable=SC2012  # the folder names are <UTC time>-runner-<n>
  ls -1d "${LOG_DIR}"/*-runner-* 2>/dev/null | sort | head -n -"$KEEP" | xargs -r rm -rf || true
fi
