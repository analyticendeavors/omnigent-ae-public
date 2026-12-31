#!/usr/bin/env bash
# Deploy the newest ae-v* image tag on the box by itself, with a health check
# and a rollback. Run every minute by the user timer
# deploy/systemd/user/ae-omnigent-auto-update.timer, as the deploy user, no sudo.
# Added 2026-09-24 so that pushing a tag is the whole release: before this,
# every release ended with a sudo line typed on the box, which a three-week
# trip with only a laptop cannot rely on.
#
#   deploy/auto-update.sh             # one pass: fetch, compare, deploy or not
set -euo pipefail

# One pass, in order:
#   Before step 0, since 2026-10-19: while the deploy hold set on the Admin
#      Center page is on (deploy_held, below), the pass records on-hold and
#      stops. Nothing is fetched, deployed or rebuilt. It asks again just
#      before step 8 writes the new tag.
#   Then, since 2026-12-11: a dead server is started again on the running tag
#      and the pass ends (heal_if_down, below).
#   0. A host rebuild left pending by an earlier pass ($STATE_DIR/host-pending)
#      is retried first on every pass, before the fetch and any fast-forward,
#      and only while the checkout's host code matches the running tag.
#   1. git fetch --tags; the target is the highest ae-v* tag by version sort,
#      or the tag in $STATE_DIR/pin when that file exists (pinning).
#   2. Nothing to do when the target is the running OMNIGENT_IMAGE_TAG, sorts
#      below it, or is the tag in $STATE_DIR/failed (rolled back once).
#   3. Held: $STATE_DIR/hold-upstream exists and the target's upstream part
#      (X.Y.Z in ae-vX.Y.Z.N) differs from the running tag's. Nothing moves,
#      the checkout included; an AE-only tag still deploys.
#   4. Refuse a tag whose commit is not on origin/main.
#   5. Fail a busy checkout; else git merge --ff-only origin/main and git submodule update --init, so
#      compose.sh and the override match the release. Every git step here is
#      retried a few times while another git process holds a lock.
#   6. docker pull the tag. Not published yet (image.yml still building) is a
#      quiet no-op; the next pass tries again. Any other pull error fails.
#   7. The database may migrate (the upstream part or the upstream code moved):
#      pg_dump it into $STATE_DIR/dumps first. A failed dump deploys nothing.
#   8. Record the running tag in $STATE_DIR/previous, write the new tag into
#      config/server.env, deploy/compose.sh up -d, then GET /health with the
#      retries the runbook uses (the port resets connections while
#      migrations run).
#   9. Unhealthy: write the old tag back, up -d again, check health again,
#      record the tag in $STATE_DIR/failed and exit 1, so the unit shows
#      failed and the journal carries the reason.
#  10. Healthy and the host's code changed between the two tags: rebuild
#      the host venv and restart ae-omnigent-host (host_moved, below). A
#      failure leaves $STATE_DIR/host-pending for step 0 of the next pass.

# Every pass writes one line to $STATE_DIR/last (time, from, to, result); every
# pass that is not a no-op also appends it to $STATE_DIR/log. The journal
# (journalctl --user -u ae-omnigent-auto-update) has the full output.
#
# A pass also waits while a session is mid-turn (wait_for_quiet, below):
# after the checks of steps 4 and 5 and before the fast-forward, again just
# before step 8 writes the new tag, and before the host retry in step 0.
# A pass that leaves the host up (only the server restarts) waits only for
# sessions held on an approval; running turns survive it (2026-12-04).
# Nothing moves, it records result=deferred, the next pass asks again, and
# two hours ($MAX_DEFER seconds) after the first wait on the running tag it
# goes ahead anyway. Wall time since the wait began counts toward the two
# hours, with one exception: when $PAUSE_GAP seconds (half an hour) passed
# between two passes that held the lock (the timer was stopped or the box was
# down), the wait starts again, so ending a pause does not deploy over busy
# sessions at once. Every pass that holds the lock writes $STATE_DIR/last-pass
# as that heartbeat, including a pass that later fails. A pass that finds the
# deploy hold on removes the wait's files, so once the hold ends busy sessions
# get a fresh two hours: a hold is a pause too.
#
# What it needs: the deploy user in the docker group and logged in to ghcr.io
# (`docker login ghcr.io`, once; compose pulls with the invoking user's
# credentials, and root's login does not help a user unit), read access to
# /secure/env/omnigent-ae.env (640 root:<user>, for compose.sh), and a checkout
# the deploy user owns. It never reads a secret itself and never calls sudo.

# shellcheck source=scripts/_lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/../scripts/_lib.sh"

# Overrides, all optional (the tests set them): AE_SERVER_SETTINGS (also read
# by compose.sh), the state directory, the checkout, the branch a tag must be
# on, the command run when the upstream pin moved (empty skips it), the
# command that prints a pg_dump of the running database on stdout (empty means
# the compose exec in run_dump; there is no way to skip the dump), and how
# often and how far apart a git step is retried while a lock is held.
SETTINGS="${AE_SERVER_SETTINGS:-$ROOT/config/server.env}"
STATE_DIR="${AE_AUTO_UPDATE_STATE:-$HOME/.omnigent-ae-auto-update}"
REPO="${AE_AUTO_UPDATE_REPO:-$ROOT}"
BRANCH="${AE_AUTO_UPDATE_BRANCH:-main}"
HOST_REBUILD="${AE_AUTO_UPDATE_HOST_REBUILD-$ROOT/deploy/install-host.sh}"
DUMP_CMD="${AE_AUTO_UPDATE_DUMP:-}"
GIT_TRIES="${AE_AUTO_UPDATE_GIT_TRIES:-5}"
GIT_RETRY_DELAY="${AE_AUTO_UPDATE_GIT_RETRY_DELAY:-2}"
BUSY_CMD="${AE_AUTO_UPDATE_BUSY:-}"
# The Draft reply launch gate (2026-12-11): the host's skills: none agents refuse to start
# unless DRAFTER_CHECK reads ok for the CLI and SDK about to run (AE_SKILLS_NONE_CHECK_FILE in
# deploy/systemd/ae-omnigent-host.service). DRAFTER_SCRIPT proves the context empty and writes
# ok or fail; empty skips it. DRAFTER_PY is the host venv's python, which imports omnigent.
DRAFTER_CHECK="$STATE_DIR/drafter-check"
DRAFTER_SCRIPT="${AE_AUTO_UPDATE_DRAFTER_SCRIPT-$ROOT/deploy/drafter-context-check.py}"
DRAFTER_PY="${AE_AUTO_UPDATE_DRAFTER_PY:-${AE_HOST_VENV:-$HOME/.omnigent-host/venv}/bin/python}"
MAX_DEFER="${AE_AUTO_UPDATE_MAX_DEFER:-7200}"
# Half an hour of silence between two passes is a pause (three timer periods
# when the timer ran every ten minutes; thirty since it runs every minute,
# 2026-11-09). A value that is not a whole number, or is under 1200, would make
# an ordinary slow pass look like a pause, so it falls back to 1800.
PAUSE_GAP="${AE_AUTO_UPDATE_PAUSE_GAP:-1800}"
if ! [[ "$PAUSE_GAP" =~ ^[0-9]+$ ]] || [ "$PAUSE_GAP" -lt 1200 ]; then
  note "AE_AUTO_UPDATE_PAUSE_GAP=$PAUSE_GAP is not a whole number of at least 1200 seconds; using 1800"
  PAUSE_GAP=1800
fi
BUSY_TIMEOUT="${AE_AUTO_UPDATE_BUSY_TIMEOUT:-30}"
# The wrap-up call (2026-11-27): on the first pass that defers a release, the server tells each
# working session that a restart is coming, and the wait for quiet ends this many seconds
# later instead of after MAX_DEFER. 0 turns the call off and keeps the MAX_DEFER wait. A
# value that is not a whole number falls back to 1200.
WRAPUP_S="${AE_AUTO_UPDATE_WRAPUP_S:-1200}"
if ! [[ "$WRAPUP_S" =~ ^[0-9]+$ ]]; then
  note "AE_AUTO_UPDATE_WRAPUP_S=$WRAPUP_S is not a whole number of seconds; using 1200"
  WRAPUP_S=1200
fi
WRAPUP_S="$((10#$WRAPUP_S))"
# A value above MAX_DEFER would lengthen the wait the call exists to shorten.
if [ "$WRAPUP_S" -gt "$MAX_DEFER" ]; then
  note "AE_AUTO_UPDATE_WRAPUP_S=$WRAPUP_S is above AE_AUTO_UPDATE_MAX_DEFER=$MAX_DEFER; using $MAX_DEFER"
  WRAPUP_S="$MAX_DEFER"
fi
# Set once this pass knows a wrap-up call is out for the release it deploys or holds back.
WRAPUP_ACTIVE=""
# Where Claude Code keeps its per-process status files, and the /proc to read
# (both test overrides; background_shell_count, below).
CLAUDE_SESSIONS="${AE_AUTO_UPDATE_CLAUDE_SESSIONS:-$HOME/.claude/sessions}"
PROC_ROOT="${AE_AUTO_UPDATE_PROC:-/proc}"
# The deploy hold's reader (a test override, like BUSY_CMD; empty means the
# compose exec in read_deploy_hold). It shares BUSY_TIMEOUT.
HOLD_CMD="${AE_AUTO_UPDATE_DEPLOY_HOLD:-}"
COMPOSE="$ROOT/deploy/compose.sh"
AE_GATE="${AE_GATE:-/usr/local/sbin/ae-gate}"
# The image comes from config/server.env (AE_IMAGE, the same line the compose
# overlay interpolates), read once setting() exists.
IMAGE=""

HOST_PENDING="$STATE_DIR/host-pending"
DEFERRED="$STATE_DIR/deferred"
DEFERRED_HOST="$STATE_DIR/deferred-host"
HOLD="$STATE_DIR/hold-upstream"
DUMP_DIR="$STATE_DIR/dumps"
DUMP_KEEP=3

FROM=""
TO=""
GIT_ERROR=""
DUMP_ERROR=""

# uv, which deploy/install-host.sh needs, installs to ~/.local/bin; the unit
# spells that out, and this covers a pass started by hand or from cron.
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) PATH="$HOME/.local/bin:$PATH" ;;
esac
export PATH

# What the host venv is built from; a change to any of these between the
# running tag and the new one rebuilds it. Tag to tag, not the checkout before
# and after this pass: a pass that ends "waiting" (image not built yet) has
# already fast-forwarded the checkout, so the pass that deployed saw no
# movement and skipped the rebuild. That is how ae-v0.13.0.8 reached the box
# on 2026-09-24 without ae_omni_policies.limits_relay in the host venv
# (https://github.com/analyticendeavors/omnigent-ae/pull/26).
HOST_PATHS=(upstream upstream.lock packages/ae_omni_policies)

# code_moved PATH...: whether any PATH differs between tag FROM and tag TO.
# An unknown FROM (a tag written by hand, or pruned) counts as moved: a
# needless rebuild or dump costs a minute, a missed one leaves the host behind
# or the database without a way back.
code_moved() {
  git -C "$REPO" rev-parse --verify --quiet "refs/tags/$FROM^{commit}" >/dev/null || return 0
  ! git -C "$REPO" diff --quiet "refs/tags/$FROM^{commit}" "refs/tags/$TO^{commit}" -- "$@"
}

# host_moved: whether the host process or its runners load anything that changed
# between FROM and TO. code_moved is the cheap first check: nothing under
# HOST_PATHS differing means not moved, with no helper call. Added 2026-12-02:
# a difference there used to mean moved, and nearly every release bumps the
# upstream pointer, so nearly every deploy restarted the host and killed every
# session, child session, subagent and background shell on the box (31 of the
# 35 bumps between ae-v0.18.0.400 and .441 changed only web/, omnigent/server/,
# docs, tests or markdown). deploy/host-code-moved.py reads the two commits and
# exits 10 and prints a first line starting "host not moved:" only when it is
# sure the host loads none of the change. Review fix 2026-12-02: the first
# version trusted exit 1, but Python also exits 1 on a startup failure (a bad
# PYTHONHOME, a SyntaxError or ImportError at load, an exception before main's
# try), and that read as "the host stays up". Now every other result (0, 1, 2,
# 124 from timeout, 127 for a missing file, a signal, empty output, a wrong
# first line) counts as moved, the old behavior. The reason line goes to the log
# when the host stays up. AE_AUTO_UPDATE_HOST_CODE_MOVED swaps the helper (a
# command run with REPO FROM TO), the way AE_AUTO_UPDATE_HOST_REBUILD swaps the
# rebuild; the tests use it.
HOST_NOT_MOVED_RC=10
HOST_MOVED_HELPER="${AE_AUTO_UPDATE_HOST_CODE_MOVED-}"
host_moved() {
  code_moved "${HOST_PATHS[@]}" || return 1
  local why first rc=0
  if [ -n "$HOST_MOVED_HELPER" ]; then
    why="$(timeout 300 "$HOST_MOVED_HELPER" "$REPO" "refs/tags/$FROM^{commit}" "refs/tags/$TO^{commit}" 2>/dev/null)" || rc=$?
  else
    why="$(timeout 300 python3 "$(dirname "${BASH_SOURCE[0]}")/host-code-moved.py" "$REPO" "refs/tags/$FROM^{commit}" "refs/tags/$TO^{commit}" 2>/dev/null)" || rc=$?
  fi
  first="${why%%$'\n'*}"
  if [ "$rc" -eq "$HOST_NOT_MOVED_RC" ] && [[ "$first" == "host not moved:"* ]]; then
    note "the host stays up for $TO: $first"
    return 1
  fi
  return 0
}

# upstream_of TAG: the upstream part of ae-vX.Y.Z.N (X.Y.Z), empty for a tag
# not in that shape.
upstream_of() {
  local t="${1#ae-v}"
  if [[ "$1" =~ ^ae-v[0-9]+(\.[0-9]+)+$ ]]; then
    printf '%s' "${t%.*}"
  fi
}

# upstream_tag_moved: the upstream part differs between FROM and TO. A tag
# not in the ae-vX.Y.Z.N shape counts as moved.
upstream_tag_moved() {
  local a b
  a="$(upstream_of "$FROM")"
  b="$(upstream_of "$TO")"
  [ -z "$a" ] || [ -z "$b" ] || [ "$a" != "$b" ]
}

# db_may_migrate: the migrations ship with upstream, so a move of the upstream
# part of the tag, or of the upstream code itself (a patch can carry one
# without the version changing), may migrate the database.
db_may_migrate() {
  upstream_tag_moved || code_moved upstream upstream.lock
}

mkdir -p "$STATE_DIR"

# One pass at a time: a slow pull or a long migration can outlast the timer's
# minute, and two passes editing server.env at once would race.
exec 9>"$STATE_DIR/lock"
if ! flock -n 9; then
  note "another auto-update pass is running; skipping this one"
  exit 0
fi

# Heartbeat, added 2026-10-18: every pass that holds the lock records when it
# started, so wait_for_quiet can tell a pause (no pass for PAUSE_GAP seconds)
# from a long run of passes that merely failed.
PREV_PASS=""
[ ! -r "$STATE_DIR/last-pass" ] || read -r PREV_PASS <"$STATE_DIR/last-pass" || true
PASS_START="$(date +%s)"
PASS_GAP=0
[[ "$PREV_PASS" =~ ^[0-9]+$ ]] && PASS_GAP=$((PASS_START - PREV_PASS))
printf '%s\n' "$PASS_START" >"$STATE_DIR/last-pass.tmp" && mv "$STATE_DIR/last-pass.tmp" "$STATE_DIR/last-pass"

# read_deploy_hold: the hold as the server's CLI prints it (deploy_hold.py):
# `none`, or `held <until epoch> <set_by>`; exit 2 for a hold file it cannot
# read.
read_deploy_hold() {
  if [ -n "$HOLD_CMD" ]; then
    timeout "$BUSY_TIMEOUT" "$HOLD_CMD"
    return
  fi
  # Root hardening: under the gate this is `omnigent deploy-hold` (same output, same exit 2).
  if [ -x "$AE_GATE" ]; then
    timeout "$BUSY_TIMEOUT" sudo -n "$AE_GATE" omnigent deploy-hold
    return
  fi
  timeout "$BUSY_TIMEOUT" "$COMPOSE" exec -T omnigent python -m ae_omni_policies.deploy_hold
}

# deploy_held: added 2026-10-19 with the Admin Center's Deploys section. A
# tap there holds deploys for 1, 2 or 3 hours and the hold ends on its own;
# before, holding one meant stopping this timer by hand, which the page could
# not show and nobody remembered to undo. Returns 0 while a hold is on (its
# end in HOLD_UNTIL, who set it in HOLD_BY), else 1. The hold lives in the
# server's /data volume, under /secure/omnigent on the box, which is
# root-only, so this user unit cannot read the file directly; it asks the
# running server's own CLI through compose.sh exec instead (the deploy user is in the
# docker group, like the busy count and run_dump). Only the last line of
# stdout counts, since the import may print first. It fails open, like the
# busy count: a read that fails, times out after BUSY_TIMEOUT seconds or
# prints anything but `none` or `held <digits> <word>` goes ahead as if there
# were no hold, with a note, so a broken hold (or a server that is down, or
# an image from before the hold existed, which is the first deploy of this
# change) never blocks a release.
#
# 2026-12-11: a chat hold (a chat held deploys for itself; the server ends it when that chat
# goes idle, closes or fails) prints `chat <session id>` on the line BEFORE the last line.
# HOLD_KIND is then `chat` and HOLD_SESSION the id; otherwise `owner`. A pass that sees a chat
# hold still fetches, and lets a server-only release through (see CHAT_HOLD below). Only an
# exact `chat <id>` line counts, so stray import output never turns an owner hold into one.
HOLD_UNTIL=""
HOLD_BY=""
HOLD_KIND="owner"
HOLD_SESSION=""
deploy_held() {
  local out="" rc=0 last prev now reason held_re='^held ([0-9]{1,12}) ([^[:space:]]+)$'
  local chat_re='^chat ([^[:space:]]+)$'
  HOLD_UNTIL=""
  HOLD_BY=""
  HOLD_KIND="owner"
  HOLD_SESSION=""
  out="$(read_deploy_hold)" || rc=$?
  last="$(printf '%s\n' "$out" | tail -n 1)"
  prev="$(printf '%s\n' "$out" | tail -n 2 | head -n 1)"
  if [ "$rc" -ne 0 ]; then
    reason="exit $rc"
    [ "$rc" -ne 124 ] || reason="no answer in ${BUSY_TIMEOUT}s"
    note "could not read the deploy hold ($reason); going ahead as if there were none"
    return 1
  fi
  if [ "$last" = none ]; then
    return 1
  fi
  if ! [[ "$last" =~ $held_re ]]; then
    note "could not read the deploy hold (got: ${last:-nothing}); going ahead as if there were none"
    return 1
  fi
  now="$(date +%s)"
  if [ "$((10#${BASH_REMATCH[1]}))" -le "$now" ]; then
    return 1
  fi
  HOLD_UNTIL="$((10#${BASH_REMATCH[1]}))"
  HOLD_BY="${BASH_REMATCH[2]}"
  if [[ "$prev" =~ $chat_re ]]; then
    HOLD_KIND=chat
    HOLD_SESSION="${BASH_REMATCH[1]}"
  fi
  return 0
}

# The deploy request (2026-11-27): the owner's "deploy now" from the master chat, written by
# the server only after its own pop-up recorded the click (deploy_request.py). The script asks
# in two places and nowhere else: `peek` below, where a failure backoff would end the pass, and
# `take` in wait_for_quiet, where the pass is about to defer for sessions mid-turn. A hold still
# wins (deploy_held is checked as before). Any failure, timeout or odd answer means no request.
# REQUEST_CMD is a test override, like HOLD_CMD; empty means the gate verb or a compose exec.
REQUEST_CMD="${AE_AUTO_UPDATE_DEPLOY_REQUEST:-}"
# Set once this pass has taken a request for the tag it deploys.
REQUEST_TAKEN=""

# request_call ARGS...: the server's request CLI (deploy_request.py), reached the way
# read_deploy_hold reaches the hold. The gate verb is `omnigent deploy-request peek|take TAG`;
# since 2026-12-04 `take` also carries the pass rule (restart|stays), which the verb has to
# pass through before the cutover (a refused call reads as no request).
request_call() {
  if [ -n "$REQUEST_CMD" ]; then
    timeout "$BUSY_TIMEOUT" "$REQUEST_CMD" "$@"
    return
  fi
  if [ -x "$AE_GATE" ]; then
    timeout "$BUSY_TIMEOUT" sudo -n "$AE_GATE" omnigent deploy-request "$@"
    return
  fi
  timeout "$BUSY_TIMEOUT" "$COMPOSE" exec -T omnigent python -m ae_omni_policies.deploy_request "$@"
}

# request_last ARGS...: the CLI's last stdout line (the import may print first); nonzero when
# the call failed or timed out.
request_last() {
  local out="" rc=0
  out="$(request_call "$@" 2>/dev/null)" || rc=$?
  [ "$rc" -eq 0 ] || return "$rc"
  printf '%s\n' "$out" | tail -n 1
}

# Failure backoff, added 2026-11-09 with the one-minute timer: after a pass
# that failed in a way that repeats until someone acts (refused, busy,
# git-failed, pull-failed, dump-failed, host-failed), the passes in the next
# FAIL_BACKOFF seconds stop here, after the heartbeat, so a stuck failure
# retries its pg_dump, pull or host build and logs about as often as on the
# ten-minute timer. Left out on purpose: fetch-failed (usually a blip),
# rolled-back (the next pass skips that tag through $STATE_DIR/failed, and a
# hotfix tag should deploy within a minute) and rollback-failed (the server
# is down; any newer tag should go out at once). They exit 1 without a new record: `last`
# keeps the failure and the unit stays failed. AE_AUTO_UPDATE_FAIL_BACKOFF=0
# retries at once (a hand run after fixing the cause).
FAIL_BACKOFF="${AE_AUTO_UPDATE_FAIL_BACKOFF:-600}"
[[ "$FAIL_BACKOFF" =~ ^[0-9]+$ ]] || FAIL_BACKOFF=600
LAST_TIME="" LAST_RESULT=""
if [ "$FAIL_BACKOFF" -gt 0 ] && [ -r "$STATE_DIR/last" ]; then
  read -r LAST_TIME _ _ LAST_RESULT _ <"$STATE_DIR/last" || true
  case "${LAST_RESULT#result=}" in
    refused | busy | git-failed | pull-failed | dump-failed | host-failed)
      LAST_EPOCH="$(date -u -d "$LAST_TIME" +%s 2>/dev/null || echo 0)"
      # A clock stepped back past the failure (a negative age) is no reason to wait.
      if [ $((PASS_START - LAST_EPOCH)) -ge 0 ] && [ $((PASS_START - LAST_EPOCH)) -lt "$FAIL_BACKOFF" ]; then
        # A deploy request from the master chat lifts the backoff once: peek counts only a
        # request written after this failure. Inside the window the pass asks peek first (one
        # read-only call) and reads the hold only when a request is pending: a hold wins, so a
        # held pass never lifts the backoff, never takes a request and keeps the failure record.
        if [ "$(request_last peek "$LAST_EPOCH" 2>/dev/null || true)" = pending ] && ! deploy_held; then
          note "a deploy was requested from the master chat; the backoff after ${LAST_RESULT#result=} is lifted once"
        else
          printf 'AUTO-UPDATE backing off: the pass at %s ended %s; the next try is %ss after it (AE_AUTO_UPDATE_FAIL_BACKOFF=0 retries now)\n' \
            "$LAST_TIME" "${LAST_RESULT#result=}" "$FAIL_BACKOFF" >&2
          exit 1
        fi
      fi
      ;;
  esac
fi

# status RESULT [DETAIL]: the one-line record. noop, waiting, skipped, held,
# deferred and on-hold go to `last` only, so the log keeps the deploys and
# the failures, not 1440 lines a day.
status() {
  local line detail="${2:-}"
  line="$(date -u +%Y-%m-%dT%H:%M:%SZ) from=${FROM:-none} to=${TO:-none} result=$1"
  detail="${detail//$'\n'/ }"
  [ -z "$detail" ] || line="$line detail=$detail"
  printf '%s\n' "$line" >"$STATE_DIR/last.tmp"
  mv "$STATE_DIR/last.tmp" "$STATE_DIR/last"
  case "$1" in
    noop | waiting | skipped | held | deferred | on-hold) ;;
    *) printf '%s\n' "$line" >>"$STATE_DIR/log" ;;
  esac
  # last-ok: the newest deploy that really finished (the server's fleet snapshot reads it to
  # tell which merged pull requests no release holds; `previous` is written before the deploy
  # runs and `log` is not mounted into the server).
  if [ "$1" = ok ]; then
    printf '%s\n' "$line" >"$STATE_DIR/last-ok.tmp" && mv "$STATE_DIR/last-ok.tmp" "$STATE_DIR/last-ok"
  fi
  note "$line"
}

# fail RESULT DETAIL: record, shout into the journal, exit 1 (the unit fails,
# so `systemctl --user --failed` shows it).
fail() {
  status "$1" "$2"
  printf 'AUTO-UPDATE %s: %s\n' "$1" "$2" >&2
  exit 1
}

# first_error_line TEXT: git's own first "fatal:" or "error:" line, else its
# first non-empty line, for the record.
first_error_line() {
  local line
  line="$(printf '%s\n' "$1" | grep -m 1 -E '^(fatal|error):' || true)"
  [ -n "$line" ] || line="$(printf '%s\n' "$1" | grep -m 1 -v '^[[:space:]]*$' || true)"
  printf '%s' "${line:-git printed nothing}"
}

# run_git ARGS...: git -C $REPO ARGS, retried while another git process holds
# a lock in the checkout. Observed 2026-09-24 19:00 PDT: a session's `git
# status` in this checkout held .git/index.lock at the moment the merge ran,
# the pass failed, and the record blamed local commits that did not exist. A
# lock like that clears in milliseconds, so GIT_TRIES tries GIT_RETRY_DELAY
# seconds apart ride it out. The lock file is never deleted here: it may
# belong to a live git process. When the step finally fails, GIT_ERROR holds
# git's own first error line, which goes into the record in place of a guess.
run_git() {
  local try out
  for ((try = 1; try <= GIT_TRIES; try++)); do
    if out="$(git -C "$REPO" "$@" 2>&1)"; then
      [ -z "$out" ] || printf '%s\n' "$out"
      return 0
    fi
    printf '%s\n' "$out" >&2
    case "$out" in
      *"Unable to create '"*".lock': File exists"*)
        if [ "$try" -lt "$GIT_TRIES" ]; then
          note "git $1: another git process holds a lock in $REPO; try $((try + 1)) of $GIT_TRIES in ${GIT_RETRY_DELAY}s"
          sleep "$GIT_RETRY_DELAY"
          continue
        fi
        GIT_ERROR="$(first_error_line "$out") (still held after $GIT_TRIES tries; the lock belongs to another git process and is never deleted here)"
        return 1
        ;;
    esac
    break
  done
  GIT_ERROR="$(first_error_line "$out")"
  return 1
}

setting() {
  sed -n "s/^$1=//p" "$SETTINGS" | tail -n 1
}

# Rewrites the one line in place (sed -i writes a temp file and renames it, so
# a concurrent reader sees the old file or the new one, never half of each).
set_tag() {
  sed -i "s/^OMNIGENT_IMAGE_TAG=.*/OMNIGENT_IMAGE_TAG=$1/" "$SETTINGS"
  [ "$(setting OMNIGENT_IMAGE_TAG)" = "$1" ] || die "could not write OMNIGENT_IMAGE_TAG=$1 into $SETTINGS"
}

healthy() {
  curl --silent --show-error --output /dev/null \
    --max-time 10 --retry 12 --retry-delay 5 --retry-all-errors --fail \
    "http://127.0.0.1:$PORT/health"
}

# heal_if_down: added 2026-12-11. After a reboot the system unit failed to start
# the server (compose ran with no HOME), and every pass after it said noop for
# hours: the running tag was the newest, so nothing looked at whether the
# server answered. Every pass now checks, right after the deploy hold and before
# the host retry and the fetch, and starts a dead server again on the running
# tag, records `restarted` and ends the pass (a newer tag deploys on the next).
# It acts only when all of these hold, else it changes nothing:
#   - /health does not answer one quick request;
#   - $SERVER_UNIT is active or failed: a stopped unit (`sudo systemctl stop
#     ae-omnigent`, the way to keep the server down on purpose), one still
#     starting, or a machine without the unit is left alone;
#   - `docker ps` answers and lists no omnigent container that is running,
#     restarting or paused (such a one is starting, migrating, crash-looping or
#     stuck, and up -d would not change it). Under the root gate this user has
#     no docker access, so the check never acts there;
#   - the checkout's compose files (compose.sh, the overlay, _lib.sh, the
#     upstream pointer) match the running tag's: a rolled-back tag or a pass
#     that waited for an image leaves the checkout ahead of the server;
#   - no restart failed in the last FAIL_BACKOFF seconds ($RESTART_FAILED's
#     time). During that backoff the pass goes on, so a newer tag still deploys;
#     a pass that then deploys nothing exits 1 and keeps restart-failed in `last`.
# A restart from a failed unit leaves the unit failed: `sudo systemctl restart
# ae-omnigent` hands the stack back to it, and only then does `systemctl stop`
# run its compose down. The Admin Center hold cannot keep a dead server down:
# it is read from the server itself, so with the server down it reads as no hold.
# AE_AUTO_UPDATE_SERVER_UNIT="" turns this off (the tests do, apart from its own).
SERVER_UNIT="${AE_AUTO_UPDATE_SERVER_UNIT-ae-omnigent.service}"
RESTART_FAILED="$STATE_DIR/restart-failed"
COMPOSE_PATHS=(deploy/compose.sh deploy/docker-compose.override.yml scripts/_lib.sh upstream)
# Set when this pass found the server down inside the restart backoff (finish reads it).
SERVER_DOWN=""
heal_if_down() {
  local unit_state running age unit_note="" rc=0
  [ -n "$SERVER_UNIT" ] || return 0
  if curl --silent --output /dev/null --max-time 5 --fail "http://127.0.0.1:$PORT/health"; then
    rm -f "$RESTART_FAILED"
    return 0
  fi
  unit_state="$(systemctl is-active "$SERVER_UNIT" 2>/dev/null || true)"
  case "$unit_state" in
    active | failed) ;;
    *)
      note "/health does not answer, but $SERVER_UNIT is ${unit_state:-unknown}; not starting the server"
      return 0
      ;;
  esac
  if ! running="$(docker ps -q --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME:-omnigent}" \
    --filter label=com.docker.compose.service=omnigent \
    --filter status=running --filter status=restarting --filter status=paused 2>/dev/null)"; then
    note "/health does not answer, but docker ps failed, so whether the server runs is unknown; not starting it"
    return 0
  fi
  if [ -n "$running" ]; then
    note "/health does not answer, but an omnigent container is running, restarting or paused; up -d would not change it"
    return 0
  fi
  if ! git -C "$REPO" rev-parse --verify --quiet "refs/tags/$FROM^{commit}" >/dev/null \
    || ! git -C "$REPO" diff --quiet "refs/tags/$FROM^{commit}" HEAD -- "${COMPOSE_PATHS[@]}" \
    || ! git -C "$REPO" diff --quiet --ignore-submodules=dirty HEAD -- "${COMPOSE_PATHS[@]}"; then
    note "/health does not answer, but the checkout's compose files differ from $FROM's; not starting the server on them"
    return 0
  fi
  if [ -e "$RESTART_FAILED" ] && [ "$FAIL_BACKOFF" -gt 0 ]; then
    age=$((PASS_START - $(stat -c %Y "$RESTART_FAILED" 2>/dev/null || echo 0)))
    if [ "$age" -ge 0 ] && [ "$age" -lt "$FAIL_BACKOFF" ]; then
      printf 'AUTO-UPDATE backing off: the server is down on %s and a restart failed %ss ago; the next try is %ss after it (AE_AUTO_UPDATE_FAIL_BACKOFF=0 retries now)\n' \
        "$FROM" "$age" "$FAIL_BACKOFF" >&2
      SERVER_DOWN=1
      return 0
    fi
  fi
  printf 'AUTO-UPDATE: the server is down on %s (%s is %s); starting it again\n' "$FROM" "$SERVER_UNIT" "$unit_state" >&2
  "$COMPOSE" up -d --remove-orphans || rc=$?
  if [ "$rc" -eq 0 ] && healthy; then
    rm -f "$RESTART_FAILED"
    [ "$unit_state" != failed ] || unit_note="; $SERVER_UNIT still shows failed until root runs: systemctl restart ae-omnigent"
    status restarted "the server was down on $FROM and answers again after up -d$unit_note"
    exit 0
  fi
  touch "$RESTART_FAILED"
  fail restart-failed "the server is down on $FROM and up -d did not bring it back healthy (deploy/compose.sh logs omnigent for why); the next try is ${FAIL_BACKOFF}s after this"
}

# rebuild_host: the host venv and a restart of the host unit; clears
# host-pending on success. Callers write host-pending first, so a pass killed
# halfway (the unit's timeout) still leaves the retry behind.
rebuild_host() {
  "$HOST_REBUILD" && systemctl --user restart ae-omnigent-host.service && rm -f "$HOST_PENDING" "$DEFERRED_HOST" \
    && drafter_check rebuilt
}

# drafter_check [rebuilt]: write stale to DRAFTER_CHECK and run the drafter context check when
# the CLI, the SDK or the confined agent list differs from what the file's ok or fail line names
# (agents= since 2026-12-12, so a new agent reruns the check), when the check script itself
# differs from the one that wrote the line (its hash, kept in DRAFTER_CHECK.script since
# 2026-12-16; no hash counts as differing), or always after a host rebuild.
# Two agents launch one after the other, so the run gets 900 seconds. Draft reply and the
# issues Review are off from the stale line until the check writes ok. A failed check
# never fails the pass: the line says why, and the next such change or rebuild runs it again.
drafter_check() {
  local now="" last script
  if [ -z "$DRAFTER_SCRIPT" ]; then
    return 0
  fi
  script="$(sha256sum "$DRAFTER_SCRIPT" 2>/dev/null | cut -d' ' -f1 || true)"
  if [ "${1:-}" != rebuilt ]; then
    if ! now="$(timeout 120 "$DRAFTER_PY" "$DRAFTER_SCRIPT" --versions 2>/dev/null)" || [ -z "$now" ]; then
      note "drafter check: could not read the CLI and SDK versions with $DRAFTER_PY; not run"
      return 0
    fi
    last="$(sed -n -E '1s/^(ok|fail) (cli=[^ ]+ sdk=[^ ]+( agents=[^ ]+)?) .*/\2/p' "$DRAFTER_CHECK" 2>/dev/null || true)"
    if [ "$now" = "$last" ] && [ "$script" = "$(cat "$DRAFTER_CHECK.script" 2>/dev/null || true)" ]; then
      return 0
    fi
  fi
  printf 'stale at=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$DRAFTER_CHECK.tmp" && mv -f "$DRAFTER_CHECK.tmp" "$DRAFTER_CHECK"
  if timeout 900 "$DRAFTER_PY" "$DRAFTER_SCRIPT" --check-file "$DRAFTER_CHECK" >/dev/null 2>"$STATE_DIR/drafter-check.log"; then
    note "drafter check passed (${now:-after the host rebuild}); Draft reply is on"
  else
    note "drafter check failed; Draft reply stays off: $(head -c 400 "$DRAFTER_CHECK" 2>/dev/null)"
  fi
  # After the run, pass or fail: a pass killed before here runs the check again.
  printf '%s\n' "$script" >"$DRAFTER_CHECK.script"
  return 0
}

# checkout_matches_running: whether the checkout would build the host the
# running tag needs: the tag exists here, HEAD has the same host code as it,
# and the working tree (the checked-out submodule included) matches HEAD.
# It keeps the raw diff of HOST_PATHS on purpose (2026-12-02): it guards a retry
# that would build the checkout's host, and being conservative there only defers
# the retry, so it does not use host_moved's narrower answer.
checkout_matches_running() {
  git -C "$REPO" rev-parse --verify --quiet "refs/tags/$FROM^{commit}" >/dev/null || return 1
  git -C "$REPO" diff --quiet "refs/tags/$FROM^{commit}" HEAD -- "${HOST_PATHS[@]}" || return 1
  git -C "$REPO" diff --quiet --ignore-submodules=dirty HEAD -- "${HOST_PATHS[@]}"
}

# busy_count: the sessions mid-turn, on stdout. A session counts when its
# last relay-observed live_status is running or waiting (2 and 3 in
# upstream's enum_codecs.SESSION_LIVE_STATUS; waiting is a turn held on an
# approval prompt) and its runner checked in within five minutes, so a row
# left running by a runner that died does not hold every deploy. Read through
# compose.sh exec, like run_dump, and given BUSY_TIMEOUT seconds, so a
# postgres that hangs costs half a minute, not the unit's twenty. The single
# quotes are deliberate: the variables expand inside the container.
# Changed 2026-12-04: the query prints one row per session, `STATUS|\xID`
# (psql's bytea hex), so read_busy can tell running from waiting turns and
# knows which sessions they are. A bare whole number (the root gate's verb,
# below) is still read, as a count of sessions that hold every deploy.
busy_count() {
  if [ -n "$BUSY_CMD" ]; then
    timeout "$BUSY_TIMEOUT" "$BUSY_CMD"
    return
  fi
  # Root hardening: with the root-owned gate installed this is its `omnigent busy` verb (the
  # query is fixed in the gate). The direct call below is removed after the cutover.
  # Follow-up: the verb prints a bare count, so on this path a running turn still holds a
  # server-only deploy (read_busy); the verb needs the per-row answer to lift that.
  if [ -x "$AE_GATE" ]; then
    timeout "$BUSY_TIMEOUT" sudo -n "$AE_GATE" omnigent busy
    return
  fi
  # shellcheck disable=SC2016
  timeout "$BUSY_TIMEOUT" "$COMPOSE" exec -T postgres sh -c 'exec psql -X -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT live_status, id FROM omnigent_conversation_metadata WHERE live_status IN (2, 3) AND runner_last_seen >= extract(epoch from now())::bigint - 300"'
}

# read_busy: run busy_count and set BUSY_TOTAL (sessions mid-turn),
# BUSY_WAITING (those waiting on an approval), BUSY_IDS (their ids as bare
# lowercase hex, space separated) and BUSY_EXACT (1 when the answer named
# each session). Returns 1, with the raw answer in BUSY_RAW, when the count
# failed or a line is in neither shape. A bare whole number names no
# statuses, so all of it counts as waiting too: it holds a server-only pass
# as it did before 2026-12-04.
BUSY_TOTAL=0
BUSY_WAITING=0
BUSY_IDS=""
BUSY_EXACT=""
BUSY_RAW=""
read_busy() {
  local line state id
  BUSY_TOTAL=0 BUSY_WAITING=0 BUSY_IDS="" BUSY_EXACT=1 BUSY_RAW=""
  BUSY_RAW="$(busy_count)" || return 1
  if [[ "$BUSY_RAW" =~ ^[0-9]+$ ]]; then
    BUSY_TOTAL="$((10#$BUSY_RAW))" BUSY_WAITING="$((10#$BUSY_RAW))" BUSY_EXACT=""
    return 0
  fi
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    state="${line%%|*}"
    id="${line#*|}"
    id="${id#\\x}"
    [[ "$state" =~ ^[23]$ ]] && [[ "$id" =~ ^[0-9a-fA-F]{32}$ ]] || return 1
    BUSY_TOTAL=$((BUSY_TOTAL + 1))
    [ "$state" != 3 ] || BUSY_WAITING=$((BUSY_WAITING + 1))
    BUSY_IDS="$BUSY_IDS ${id,,}"
  done <<<"$BUSY_RAW"
  return 0
}

# background_shell_count: added 2026-11-23. How many runner-launched Claude
# sessions ended their turn with a background shell still running (Claude's
# status file reads "shell"), on stdout. Those sessions read idle to the
# server, so busy_count leaves them out, but a host restart kills the shell
# and its completion notice never arrives: on 2026-11-23 a planner that
# launched a 20-minute render with run_in_background and ended its turn
# sat dead for five hours after the 00:57Z restart. A file counts when its
# process is alive and was started by an omnigent runner (its environment
# carries OMNIGENT_TERMINAL_LAUNCH_SESSION_ID); a Claude started by hand in
# a terminal does not die with the host and does not count. A server-only
# deploy leaves runners and their shells alone, so only a pass that restarts
# the host asks (wait_for_quiet's third argument). A reused pid must not
# revive a stale file: the file's "pid" must name its own process, and its
# "procStart" (Claude writes the process start time in clock ticks) must equal
# field 22 of /proc/<pid>/stat; a file without procStart counts only when it
# was written after that process started.
# Added 2026-12-04, background subagents: a turn that ends with an Agent
# tool run_in_background still running leaves the file at "busy" (never
# "idle") until the subagent finishes, while the server row reads idle. Such
# a file counts too, unless its session (the launch variable's value) is
# already among read_busy's mid-turn rows, so no session counts twice. When
# read_busy got a bare count (no ids), every such file counts.
background_shell_count() {
  local f pid n=0 stat rest start want tick btime launch kind
  local -a fields
  for f in "$CLAUDE_SESSIONS"/*.json; do
    [ -r "$f" ] || continue
    if grep -Eq '"status" *: *"shell"' "$f"; then
      kind=shell
    elif grep -Eq '"status" *: *"busy"' "$f"; then
      kind=busy
    else
      continue
    fi
    pid="$(basename "$f" .json)"
    [[ "$pid" =~ ^[0-9]+$ ]] || continue
    if grep -Eq '"pid" *: *[0-9]' "$f" && ! grep -Eq "\"pid\" *: *$pid([^0-9]|\$)" "$f"; then
      continue
    fi
    stat="$(cat "$PROC_ROOT/$pid/stat" 2>/dev/null)" || continue
    rest="${stat##*) }"
    read -ra fields <<<"$rest"
    start="${fields[19]:-}"
    [[ "$start" =~ ^[0-9]+$ ]] || continue
    want="$(grep -Eo '"procStart" *: *"?[0-9]+' "$f" | grep -Eo '[0-9]+$')" || want=""
    if [ -n "$want" ]; then
      [ "$want" = "$start" ] || continue
    else
      tick="$(getconf CLK_TCK 2>/dev/null)" || tick=100
      btime="$(awk '$1 == "btime" { print $2 }' "$PROC_ROOT/stat" 2>/dev/null)" || btime=""
      [[ "$btime" =~ ^[0-9]+$ ]] || continue
      [ "$(stat -c %Y "$f")" -ge $((btime + start / tick)) ] || continue
    fi
    launch="$(grep -azom1 '^OMNIGENT_TERMINAL_LAUNCH_SESSION_ID=[^[:cntrl:]]*' <"$PROC_ROOT/$pid/environ" 2>/dev/null | tr -d '\0')" \
      || continue
    [ -n "$launch" ] || continue
    if [ "$kind" = busy ] && [ -n "$BUSY_EXACT" ]; then
      launch="${launch#*=}"
      launch="${launch#conv_}"
      launch="${launch//-/}"
      launch="${launch,,}"
      case " $BUSY_IDS " in
        *" $launch "*) continue ;;
      esac
    fi
    n=$((n + 1))
  done
  printf '%s\n' "$n"
}

# host_restart_due: whether this pass's deploy rebuilds and restarts the host
# (step 10): the host code moved between the tags, or a rebuild is pending.
host_restart_due() {
  [ -n "$HOST_REBUILD" ] && { [ -e "$HOST_PENDING" ] || host_moved; }
}

# wait_for_quiet FILE KEY [host]: added 2026-10-17. A deploy that restarts the
# host ends every turn in flight ("The connection to the host dropped
# unexpectedly"), and the server restart may as well; on 2026-10-17 three
# merges between 06:30 and 07:10 PDT cut every live session three times.
# Returns 0 when no session is mid-turn, or when MAX_DEFER seconds have
# passed since the first wait on KEY; else returns 1 with the reason in
# DEFER_DETAIL. KEY is the running tag for a deploy, so a newer tag merged
# while sessions stay busy does not start the clock again, and the pending
# tag for the host retry. FILE ($DEFERRED for a deploy, $DEFERRED_HOST for
# the host retry, so the two never reset each other) holds "KEY SINCE": the
# key and when it first waited. Wall time since then counts toward MAX_DEFER,
# except that, added 2026-10-18, a gap of PAUSE_GAP seconds or more between
# this pass and the previous pass that held the lock (PASS_GAP, from the
# last-pass heartbeat; auto-update was stopped or down) restarts the wait
# once, in the first wait_for_quiet of the pass that sees the gap (SINCE older
# than PASS_START). Before, stopping the timer for hours counted toward the
# two, and the first pass after the pause went ahead over busy sessions. No
# heartbeat yet (the first pass after the upgrade) never restarts. The
# file outlives a go-ahead past the limit: it goes when
# the deploy (or the rebuild) succeeds or when a pass finds nobody mid-turn,
# so a pass that fails after the go-ahead (an image not published yet, a
# failed pull or rebuild) does not buy busy sessions another two hours. A
# count that fails or is not a number goes ahead as before, with a note: a
# broken query must not stall every release. With a third argument `host`
# (the pass restarts the host), sessions waiting on a background shell or
# subagent count too (background_shell_count). Without it (changed
# 2026-12-04: a server-only restart leaves the host and its runners up, and
# on that day ae-v0.18.0.454 deployed over a running turn that kept going),
# only sessions waiting on an approval hold the pass; running turns do not.
# A bare count from busy_count names no statuses and holds either pass.
DEFER_DETAIL=""
wait_for_quiet() {
  local file="$1" key="$2" count now since held_key="" held_since="" held_limit="" limit first="" shells=0 shell_note="" wrap_note="" request_note="" what="mid-turn"
  if ! read_busy; then
    note "could not count the sessions mid-turn (got: ${BUSY_RAW:-nothing}); going ahead as before the wait existed"
    return 0
  fi
  count="$BUSY_TOTAL"
  if [ "${3:-}" = host ]; then
    shells="$(background_shell_count)"
    count=$((count + shells))
    [ "$shells" -eq 0 ] || shell_note=" ($shells of them waiting on a background shell or subagent the host restart would kill)"
  elif [ -n "$BUSY_EXACT" ]; then
    count="$BUSY_WAITING"
    what="waiting on an approval"
    shell_note="; running turns do not hold a server-only deploy"
  fi
  [ ! -r "$file" ] || read -r held_key held_since held_limit <"$file" || true
  limit="$MAX_DEFER"
  # A stored wrap-up limit counts only while the switch is on, and never beyond MAX_DEFER.
  if [ "$file" = "$DEFERRED" ] && [ "$held_key" = "$key" ] && [[ "$held_limit" =~ ^[0-9]+$ ]]; then
    WRAPUP_ACTIVE=1 # a call that is out is ended whatever the switch says now
    if [ "$WRAPUP_S" -gt 0 ]; then
      limit="$((10#$held_limit))"
      [ "$limit" -le "$MAX_DEFER" ] || limit="$MAX_DEFER"
    fi
  fi
  if [ "$count" -eq 0 ]; then
    rm -f "$file"
    return 0
  fi
  # The owner's "deploy now" from the master chat ends the wait. Only for a release (never the
  # host rebuild's wait), only when this pass has a target tag that differs from the running one.
  if [ "$file" = "$DEFERRED" ] && [ -n "${TO:-}" ] && [ "${TO:-}" != "${FROM:-}" ]; then
    if [ -n "$REQUEST_TAKEN" ]; then
      return 0
    fi
    # The pass's own host verdict goes with the take (review fix 2026-12-04): a request the
    # owner approved for a server-only restart named only the turns waiting on an approval, so
    # a pass that restarts the host must not take it (`narrower`; the CLI drops it).
    case "$(request_last take "$TO" "$([ "${3:-}" = host ] && echo restart || echo stays)" 2>/dev/null || true)" in
      deploy)
        note "a deploy was requested from the master chat; $count session(s) $what are cut, going ahead with $TO"
        REQUEST_TAKEN=1
        return 0
        ;;
      stale) request_note="a deploy request named another release and was dropped" ;;
      narrower) request_note="a deploy request approved for a server-only restart was dropped: this pass restarts the host, which would cut turns the pop-up did not name" ;;
      *) request_note="" ;;
    esac
    [ -z "$request_note" ] || note "$request_note"
  fi
  now="$(date +%s)"
  since="$now"
  if [ "$held_key" = "$key" ] && [[ "$held_since" =~ ^[0-9]+$ ]]; then
    since="$held_since"
    if [ "$PASS_GAP" -ge "$PAUSE_GAP" ] && [ "$held_since" -lt "$PASS_START" ]; then
      note "no pass for $((PASS_GAP / 60)) minutes (auto-update was paused or down); the wait on $key starts again"
      since="$now"
      limit="$MAX_DEFER"
      first=1
      printf '%s %s\n' "$key" "$now" >"$file.tmp" && mv "$file.tmp" "$file"
    fi
  else
    first=1
    printf '%s %s\n' "$key" "$now" >"$file.tmp" && mv "$file.tmp" "$file"
  fi
  # The wrap-up call, on the first deferral of a release only. The wait ends at WRAPUP_S only
  # when the server answered `ok`; any other outcome leaves the MAX_DEFER wait as it was.
  if [ -n "$first" ] && [ "$file" = "$DEFERRED" ] && [ "$WRAPUP_S" -gt 0 ] \
    && wrapup_start "$key" "$since" "$((since + WRAPUP_S))"; then
    limit="$WRAPUP_S"
    WRAPUP_ACTIVE=1
    printf '%s %s %s\n' "$key" "$since" "$WRAPUP_S" >"$file.tmp" && mv "$file.tmp" "$file"
  fi
  [ "$limit" -eq "$MAX_DEFER" ] || wrap_note=" (wrap-up call, $((limit / 60)) minutes)"
  if [ $((now - since)) -ge "$limit" ]; then
    note "$count session(s) still $what$shell_note after $(((now - since) / 60)) minutes of waiting on $key; going ahead anyway"
    return 0
  fi
  DEFER_DETAIL="$count session(s) $what$shell_note; waiting since $(date -u -d "@$since" +%H:%MZ) on $key, and it goes ahead anyway at $(date -u -d "@$((since + limit))" +%H:%MZ)$wrap_note"
  return 1
}

# wrapup_call ARGS...: the server's wrap-up CLI (deploy_wrapup.py), the way read_deploy_hold
# reaches the hold: through the gate's `omnigent deploy-wrapup` verb once it is installed, else
# a compose exec. The verb takes the CLI's own arguments (start KEY SINCE DEADLINE, done RESULT).
wrapup_call() {
  # Root hardening: the gate has to learn `deploy-wrapup start|done` before the cutover.
  if [ -x "$AE_GATE" ]; then
    timeout "$BUSY_TIMEOUT" sudo -n "$AE_GATE" omnigent deploy-wrapup "$@"
    return
  fi
  timeout "$BUSY_TIMEOUT" "$COMPOSE" exec -T omnigent python -m ae_omni_policies.deploy_wrapup "$@"
}

# wrapup_last ARGS...: the CLI's last stdout line (the import may print first); nonzero when the
# call failed or timed out.
wrapup_last() {
  local out="" rc=0
  out="$(wrapup_call "$@" 2>/dev/null)" || rc=$?
  [ "$rc" -eq 0 ] || return "$rc"
  printf '%s\n' "$out" | tail -n 1
}

# wrapup_start KEY SINCE DEADLINE: returns 0 only when the server printed exactly `ok`. A failed
# call, a timeout, an old image without the CLI or `ok already` all return 1 with a note, and the
# caller keeps the MAX_DEFER wait.
wrapup_start() {
  local answer=""
  answer="$(wrapup_last start "$1" "$2" "$3")" || answer="no answer"
  if [ "$answer" = ok ]; then
    note "wrap-up call sent for $1: sessions are told a restart comes at $(date -u -d "@$3" +%H:%MZ)"
    return 0
  fi
  note "no wrap-up call for $1 (got: ${answer:-nothing}); the wait for quiet keeps its $((MAX_DEFER / 60)) minute limit"
  return 1
}

# wrapup_detect: sets WRAPUP_ACTIVE when $DEFERRED carries a wrap-up limit (a third numeric
# field), so a call that is out is known even on a pass whose busy count failed or whose switch
# is 0 now. Never fails and never ends the script: a missing or malformed file means no call.
wrapup_detect() {
  local l=""
  if [ -z "$WRAPUP_ACTIVE" ] && [ -r "$DEFERRED" ]; then
    read -r _ _ l <"$DEFERRED" 2>/dev/null || true
    if [[ "$l" =~ ^[0-9]+$ ]]; then
      WRAPUP_ACTIVE=1
    fi
  fi
  return 0
}

# wrapup_report RESULT: best effort, never changes the pass. Tells the server how the wrap-up
# ended (ok, failed or held), only when this pass knows a call is out: this pass's wait saw one,
# or $DEFERRED still carries its limit.
wrapup_report() {
  wrapup_detect
  [ -n "$WRAPUP_ACTIVE" ] || return 0
  wrapup_last "done" "$1" >/dev/null || note "could not report the wrap-up as $1; the server ends it on its own after the deadline"
  return 0
}

# retry_host_pending: added 2026-09-24. A healthy deploy whose host rebuild
# failed used to record host-failed once; the next pass saw the new tag
# running, exited noop, and the host stayed on the old code until someone
# typed the two commands. Now the failed rebuild leaves host-pending (the tag
# it was for) and every pass retries it, first thing: before the fetch, so a
# fetch failure cannot block the recovery, and before any fast-forward, so
# the host is never built from a newer release than the server runs. A
# checkout that has already moved past the running tag (a pass that ended
# waiting, a rolled-back tag) is left alone; the pass that deploys the
# checkout's tag rebuilds, because host-pending is still there. A failed
# retry records host-failed but lets the pass go on, so a newer tag (one
# that fixes the rebuild, say) can still deploy; a pass that deploys nothing
# then fails the unit (finish).
HOST_RETRY_FAILED=""
retry_host_pending() {
  local tag
  if [ ! -e "$HOST_PENDING" ] || [ -z "$HOST_REBUILD" ]; then
    return 0
  fi
  tag="$(cat "$HOST_PENDING")"
  if ! checkout_matches_running; then
    status host-deferred "host-pending (${tag:-no tag named}) not retried: the host code in $REPO (${HOST_PATHS[*]}) is not the running tag $FROM's, and building it would put the host ahead of the server; the pass that deploys the checkout's tag rebuilds it"
    return 0
  fi
  if ! wait_for_quiet "$DEFERRED_HOST" "${tag:-unnamed}" host; then
    status deferred "the host rebuild pending for ${tag:-no tag named} is not retried yet: $DEFER_DETAIL"
    return 0
  fi
  note "retrying the host rebuild left pending for ${tag:-an unnamed tag}, from $REPO at the running tag's host code"
  if rebuild_host; then
    status host-ok "host rebuilt for $FROM on a retry (pending for ${tag:-no tag named})"
    return 0
  fi
  HOST_RETRY_FAILED="the host rebuild pending for ${tag:-no tag named} failed again; the next pass retries it (by hand: deploy/install-host.sh, then systemctl --user restart ae-omnigent-host)"
  status host-failed "$HOST_RETRY_FAILED"
  printf 'AUTO-UPDATE host-failed: %s\n' "$HOST_RETRY_FAILED" >&2
}

# finish RESULT [DETAIL]: a pass that deploys nothing: records and exits 0,
# or exits 1 without a second record when this pass's host retry failed (its
# host-failed line stays in `last`, and the unit shows failed).
# checkout_busy: print why $REPO is not a clean checkout of $BRANCH and
# return 0, or return 1 when it is clean. Added 2026-10-13 with the move to a
# deploy clone nobody works in (deploy/README.md, "The deploy clone"):
# until then the fast-forward and the submodule update ran in the checkout
# every session opened, reset whatever branch a session had checked out in
# upstream/, and the host built its runners from that branch. A busy clone
# now fails the pass, so the unit shows failed and nothing is overwritten;
# the first pass after it is clean deploys. Untracked files do not count.
checkout_busy() {
  local branch changes
  branch="$(git -C "$REPO" symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
  if [ "$branch" != "$BRANCH" ]; then
    printf '%s is on %s, not %s' "$REPO" "${branch:-a detached HEAD}" "$BRANCH"
    return 0
  fi
  changes="$(git -C "$REPO" status --porcelain --untracked-files=no 2>/dev/null | head -n 3 | tr '\n' ' ')"
  if [ -n "$changes" ]; then
    printf '%s has changes (git status: %s)' "$REPO" "${changes% }"
    return 0
  fi
  return 1
}

finish() {
  if [ -n "$SERVER_DOWN" ]; then
    note "no deploy this pass ($1); the server is still down, so restart-failed stays the record"
    exit 1
  fi
  if [ -n "$HOST_RETRY_FAILED" ]; then
    note "no deploy this pass ($1); failing the unit for the host rebuild"
    exit 1
  fi
  status "$@"
  exit 0
}

# run_dump: a pg_dump of the running database on stdout. Same command as
# deploy/backup-omnigent.sh, through compose.sh exec, which the deploy user can run
# without sudo (docker group, 640 root:<user> secrets) exactly like the up -d
# below. The single quotes are deliberate: the variables expand inside the
# container.
run_dump() {
  if [ -n "$DUMP_CMD" ]; then
    "$DUMP_CMD"
    return
  fi
  # Root hardening: under the gate the same pg_dump streams from `omnigent pg-dump --stdout`.
  if [ -x "$AE_GATE" ]; then
    sudo -n "$AE_GATE" omnigent pg-dump --stdout
    return
  fi
  # shellcheck disable=SC2016
  "$COMPOSE" exec -T postgres sh -c 'exec pg_dump --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}

# dump_db: added 2026-09-24. An image rollback does not roll back migrations,
# so before a deploy that may migrate, the database as the running tag left it
# goes to $DUMP_DIR/omnigent-<UTC stamp>-<running tag>.sql.gz, newest
# $DUMP_KEEP kept. Not /secure/omnigent/backups: that is root-only and this
# runs as the deploy user. Restore: deploy/README.md, "Rollback".
dump_db() {
  local stamp out tmp old f
  mkdir -p "$DUMP_DIR"
  chmod 700 "$DUMP_DIR"
  rm -f -- "$DUMP_DIR"/*.tmp
  stamp="$(date -u +%Y-%m-%dT%H%M%SZ)"
  out="$DUMP_DIR/omnigent-$stamp-$FROM.sql.gz"
  tmp="$out.tmp"
  # pipefail makes a pg_dump failure fail the line although gzip exits 0.
  if ! run_dump | gzip -9 >"$tmp"; then
    rm -f -- "$tmp"
    DUMP_ERROR="the dump command exited non-zero (the journal has its output)"
    return 1
  fi
  if ! gzip -t "$tmp"; then
    rm -f -- "$tmp"
    DUMP_ERROR="the dump is not a valid gzip stream"
    return 1
  fi
  # A gzip of nothing is still about twenty bytes, so look inside.
  if [ -z "$(gzip -dc "$tmp" | head -c 1)" ]; then
    rm -f -- "$tmp"
    DUMP_ERROR="the dump is empty"
    return 1
  fi
  chmod 600 "$tmp"
  mv -f -- "$tmp" "$out"
  # The names start with the UTC stamp, so a name sort is a time sort.
  mapfile -t old < <(find "$DUMP_DIR" -maxdepth 1 -type f -name 'omnigent-*.sql.gz' -printf '%f\n' | sort -r | tail -n +"$((DUMP_KEEP + 1))")
  for f in "${old[@]}"; do
    rm -f -- "${DUMP_DIR:?}/${f:?}"
  done
  note "dumped the database to $out before the upgrade; ${#old[@]} older dump(s) removed"
}

[ -w "$SETTINGS" ] || die "cannot write $SETTINGS. Copy config/server.env.example to config/server.env as the deploy user (deploy/README.md, step 3)."
FROM="$(setting OMNIGENT_IMAGE_TAG)"
[ -n "$FROM" ] || die "$SETTINGS has no OMNIGENT_IMAGE_TAG line; add the running tag (deploy/README.md, step 3)."
IMAGE="$(setting AE_IMAGE)"
[ -n "$IMAGE" ] || die "$SETTINGS has no AE_IMAGE line; add AE_IMAGE=ghcr.io/<owner>/<repo>, the package this box pulls (deploy/README.md, step 3)."
PORT="$(setting OMNIGENT_PORT)"
PORT="${PORT:-8010}"

# The deploy hold, first: before the host retry, the fetch and any
# fast-forward, so a held box changes nothing at all. Both wait files go, so
# the two-hour busy wait starts fresh when the hold ends.
#
# 2026-12-11: a chat hold does not end the pass here. It is set aside in CHAT_HOLD, the host
# retry is skipped (it restarts the host), and the pass fetches; a server-only release goes
# ahead below, any release that moves host code ends the pass on-hold, naming the chat.
CHAT_HOLD=""
if deploy_held; then
  if [ "$HOLD_KIND" = chat ]; then
    CHAT_HOLD=1
    note "chat $HOLD_SESSION holds deploys until $(date -u -d "@$HOLD_UNTIL" +%H:%MZ); a server-only release still goes ahead"
  else
    wrapup_report held
    rm -f "$DEFERRED" "$DEFERRED_HOST"
    finish on-hold "deploys are held until $(date -u -d "@$HOLD_UNTIL" +%H:%MZ) by $HOLD_BY (Admin Center, Deploys); nothing was fetched, deployed or rebuilt"
  fi
fi

heal_if_down

[ -n "$CHAT_HOLD" ] || retry_host_pending
drafter_check

run_git fetch --quiet --tags origin \
  || fail fetch-failed "git fetch origin failed in $REPO: $GIT_ERROR (ssh -T git@github.com as the deploy user tests the deploy key)"

PIN="$(cat "$STATE_DIR/pin" 2>/dev/null || true)"
if [ -n "$PIN" ]; then
  TO="$PIN"
else
  TO="$(git -C "$REPO" tag --list 'ae-v*' --sort=-version:refname | sed -n 1p)"
fi

if [ -z "$TO" ]; then
  finish noop "no ae-v* tag"
fi
if [ "$TO" = "$FROM" ]; then
  finish noop
fi
if [ -z "$PIN" ] && [ "$(printf '%s\n%s\n' "$FROM" "$TO" | sort -V | tail -n 1)" = "$FROM" ]; then
  finish noop "running tag is newer than any ae-v* tag; write a tag to $STATE_DIR/pin to move it"
fi
if [ "$(cat "$STATE_DIR/failed" 2>/dev/null || true)" = "$TO" ]; then
  finish skipped "$TO was rolled back once; delete $STATE_DIR/failed to retry it"
fi

# Added 2026-09-24 for the three-week trip: an upstream move brings upstream's
# migrations and behaviour changes, which an iPhone cannot debug. The hold
# stops before the fast-forward, so compose.sh and the override keep matching
# the running image; the tag is not marked failed and deploys once lifted.
if [ -e "$HOLD" ] && upstream_tag_moved; then
  from_up="$(upstream_of "$FROM")"
  to_up="$(upstream_of "$TO")"
  finish held "$TO moves upstream from ${from_up:-an unknown version} to ${to_up:-an unknown version}; staying on $FROM while $HOLD exists (rm $HOLD to let it deploy)"
fi

git -C "$REPO" rev-parse --verify --quiet "refs/tags/$TO^{commit}" >/dev/null \
  || fail refused "tag $TO does not exist in $REPO (check $STATE_DIR/pin)"
git -C "$REPO" merge-base --is-ancestor "refs/tags/$TO^{commit}" "refs/remotes/origin/$BRANCH" \
  || fail refused "tag $TO is not on origin/$BRANCH; releases are tagged on $BRANCH only"

if busy="$(checkout_busy)"; then
  fail busy "$busy; nothing was deployed or reset. Commit, stash or switch back to $BRANCH there (it should be a clone nobody works in, deploy/README.md), and the next pass deploys $TO"
fi

RESTARTS_HOST=""
if host_restart_due; then
  RESTARTS_HOST=host
fi
# Added 2026-12-04: the verdict for this pair of tags, for the master chat's deploy-now pop-up
# (ae_omni_policies.deploy_now), which cannot ask host_moved itself. `restart` or `stays`; a
# reader that finds other tags, or no file, assumes a restart.
printf '%s %s %s\n' "$FROM" "$TO" "$([ -n "$RESTARTS_HOST" ] && echo restart || echo stays)" \
  >"$STATE_DIR/host-verdict.tmp" && mv "$STATE_DIR/host-verdict.tmp" "$STATE_DIR/host-verdict"
# 2026-12-11: a chat hold stops a release that moves host code, using the verdict just computed
# (the 2026-12-04 rule: the verdict the wait uses is never asked again). A server-only release
# never cuts a chat's turn, so it goes ahead.
if [ -n "$CHAT_HOLD" ]; then
  if [ -n "$RESTARTS_HOST" ]; then
    wrapup_report held
    rm -f "$DEFERRED" "$DEFERRED_HOST"
    finish on-hold "$TO moves host code and chat $HOLD_SESSION holds deploys until $(date -u -d "@$HOLD_UNTIL" +%H:%MZ) (the hold ends when that chat goes idle); the server stays on $FROM"
  fi
  note "chat hold $HOLD_SESSION skipped: $TO is a server-only release"
fi
if ! wait_for_quiet "$DEFERRED" "$FROM" "$RESTARTS_HOST"; then
  finish deferred "$DEFER_DETAIL"
fi

run_git merge --ff-only --quiet "refs/remotes/origin/$BRANCH" \
  || fail git-failed "git merge --ff-only origin/$BRANCH failed in $REPO: $GIT_ERROR (git status there)"
run_git submodule update --init --quiet \
  || fail git-failed "git submodule update --init failed in $REPO: $GIT_ERROR"

# Root hardening: with the root-owned gate installed this is `omnigent check-tag TO` (exit 0
# published, 3 not published yet, anything else an error; no pull, no restart), here where the old
# pull ran. The pull itself happens inside `omnigent deploy` below, before it stops anything. The
# docker pull arm is removed after the cutover.
if [ -x "$AE_GATE" ]; then
  check_rc=0
  sudo -n "$AE_GATE" omnigent check-tag "$TO" >/dev/null 2>&1 || check_rc=$?
  case "$check_rc" in
    0) ;;
    3) finish waiting "$IMAGE:$TO is not published yet (image.yml still running?)" ;;
    *) fail pull-failed "ae-gate omnigent check-tag $TO failed (exit $check_rc)" ;;
  esac
elif ! pull_out="$(docker pull --quiet "$IMAGE:$TO" 2>&1)"; then
  case "$pull_out" in
    *"manifest unknown"* | *"not found"* | *"manifest for"*)
      finish waiting "$IMAGE:$TO is not published yet (image.yml still running?)"
      ;;
    *)
      fail pull-failed "docker pull $IMAGE:$TO: $(printf '%s' "$pull_out" | tr '\n' ' ') (not logged in? docker login ghcr.io as the deploy user, deploy/README.md \"Automatic updates\")"
      ;;
  esac
fi

if db_may_migrate; then
  note "the upstream code moved between $FROM and $TO; dumping the database before the upgrade"
  dump_db \
    || fail dump-failed "pg_dump before moving from $FROM to $TO failed: $DUMP_ERROR; nothing was deployed and the next pass tries again (deploy/compose.sh ps shows whether postgres is up)"
fi

# Asked again here: the pull and the dump can take minutes, and a turn
# started meanwhile would be cut by the restart below.
if ! wait_for_quiet "$DEFERRED" "$FROM" "$RESTARTS_HOST"; then
  finish deferred "$DEFER_DETAIL"
fi

# The deploy hold, asked again: it may have been set during the pull or the
# dump. The checkout may already be on $TO here, as for a deferral at this
# point; the server stays on $FROM until the hold ends. Both wait clocks go,
# as at the first check: retry_host_pending may have written $DEFERRED_HOST
# earlier in this pass, and a stale one would let the next pass rebuild the
# host over busy sessions at once.
if deploy_held; then
  if [ "$HOLD_KIND" = chat ] && [ -z "$RESTARTS_HOST" ]; then
    [ -n "$CHAT_HOLD" ] || note "chat hold $HOLD_SESSION skipped: $TO is a server-only release"
  elif [ "$HOLD_KIND" = chat ]; then
    wrapup_report held
    rm -f "$DEFERRED" "$DEFERRED_HOST"
    finish on-hold "$TO deploys after chat $HOLD_SESSION's hold ends (at the latest $(date -u -d "@$HOLD_UNTIL" +%H:%MZ)); the server stays on $FROM"
  else
    wrapup_report held
    rm -f "$DEFERRED" "$DEFERRED_HOST"
    finish on-hold "$TO deploys after the hold set by $HOLD_BY ends at $(date -u -d "@$HOLD_UNTIL" +%H:%MZ) (Admin Center, Deploys); the server stays on $FROM"
  fi
fi

printf '%s\n' "$FROM" >"$STATE_DIR/previous"
note "deploying $TO (was $FROM)"
set_tag "$TO"
# Root hardening: the gate's `omnigent deploy` exits 4 when it refused before touching the stack
# (not signed, not on main, tag lower than the pin, pull failure). The server is still on $FROM
# with its pin unchanged, so there is nothing to roll back: put the settings file back and report
# it as a pull failure, which backs off like one.
deploy_rc=0
if [ -x "$AE_GATE" ]; then
  sudo -n "$AE_GATE" omnigent deploy "$TO" || deploy_rc=$?
else
  "$COMPOSE" up -d --remove-orphans || deploy_rc=$?
fi
if [ "$deploy_rc" -eq 4 ] && [ -x "$AE_GATE" ]; then
  set_tag "$FROM"
  fail pull-failed "ae-gate omnigent deploy $TO refused before touching the stack (exit 4); still on $FROM (journalctl --user -u ae-omnigent-auto-update for the E_ code)"
fi
if [ "$deploy_rc" -eq 0 ] && healthy; then
  # Decided before the rm below: the file is how a pass whose busy count failed knows a call is out.
  wrapup_detect
  rm -f "$STATE_DIR/failed" "$DEFERRED"
  # The verdict the wait used, never asked again (review fix 2026-12-04): a second host_moved
  # that timed out or answered otherwise would restart the host over the running turns a
  # server-only wait let through. A first call that failed already said restart.
  if [ -n "$RESTARTS_HOST" ]; then
    note "the host's code moved between $FROM and $TO (or a rebuild was pending); rebuilding the host to match the server"
    printf '%s\n' "$TO" >"$HOST_PENDING"
    # The wrap-up ends only after the host restart: the woken turns would otherwise be cut by it.
    # A failed rebuild still ends the call, as a failure, before the pass's own failure exit.
    rebuild_host \
      || { wrapup_report failed; fail host-failed "server is healthy on $TO but the host rebuild failed; the next pass retries it (by hand: deploy/install-host.sh, then systemctl --user restart ae-omnigent-host)"; }
  fi
  wrapup_report ok
  status ok
  exit 0
fi

printf 'AUTO-UPDATE: %s is unhealthy; rolling back to %s\n' "$TO" "$FROM" >&2
printf '%s\n' "$TO" >"$STATE_DIR/failed"
set_tag "$FROM"
# Root hardening: the gate's `omnigent rollback` restores the previous pin and brings it up. The
# settings file above is still put back, so the next pass reads the right running tag.
# Exit 5 means the gate holds no previous pin (the first deploy after the cutover), so there is
# nothing it can bring back.
rollback_rc=0
if [ -x "$AE_GATE" ]; then
  sudo -n "$AE_GATE" omnigent rollback || rollback_rc=$?
else
  "$COMPOSE" up -d --remove-orphans || rollback_rc=$?
fi
if [ "$rollback_rc" -eq 0 ] && healthy; then
  wrapup_report failed
  fail rolled-back "$TO failed its health check; back on $FROM (deploy/compose.sh logs omnigent for why)"
fi
if [ "$rollback_rc" -eq 5 ] && [ -x "$AE_GATE" ]; then
  fail rollback-failed "$TO failed its health check and the gate holds no previous pin to roll back to; the server may be DOWN (deploy/README.md, Rollback)"
fi
fail rollback-failed "$TO failed its health check and $FROM did not come back healthy either; the server is DOWN (deploy/README.md, Rollback)"
