#!/bin/sh
# ae-gh-count: write one line about this gh command for the GitHub limit badge, then be the real gh.
#
# install.sh puts this file, with the two paths below filled in, where the shells of the box
# find gh first (2026-12-23, README.md beside it). The second line is how a copy is recognised;
# keep it. It counts only: whatever goes wrong with that, the real gh runs with the same
# arguments and nothing is counted. AE_GH_COUNT=0 skips the count.
ae_gh_real='__AE_GH_REAL__'
ae_gh_calls='__AE_GH_CALLS__'

# Whether $1 is a gh that may be run: not this file, not a copy of it.
ae_gh_usable() {
  [ -f "$1" ] && [ -x "$1" ] && [ ! "$1" -ef "$0" ] || return 1
  ae_gh_second=
  { IFS= read -r ae_gh_second && IFS= read -r ae_gh_second; } 2>/dev/null <"$1"
  case "$ae_gh_second" in '# ae-gh-count'*) return 1 ;; esac
  return 0
}

# Set kind to one of the fixed words that gh_calls.py (KINDS) reads; keep the two in
# step. Which commands ask by GraphQL was measured with gh 2.103.0 (README.md).
ae_gh_kind() {
  group='' verb='' graphql='' help='' skip=''
  for arg; do
    case "$arg" in
      --help) help=1 ;;
      graphql | /graphql) graphql=1 ;;
    esac
    if [ -n "$skip" ]; then
      skip=
      continue
    fi
    case "$arg" in
      -R | --repo) skip=1 ;;
      -*) ;;
      *) if [ -z "$group" ]; then group="$arg"; elif [ -z "$verb" ]; then verb="$arg"; fi ;;
    esac
  done
  [ -z "$help" ] || group=help
  case "$group/$verb" in
    / | version/* | help/* | completion/* | config/* | alias/* | licenses/*) kind=local ;;
    auth/token | auth/git-credential | auth/setup-git | auth/switch | auth/logout) kind=local ;;
    pr/view | pr/checks) kind="pr $verb" ;;
    pr/* | co/*) kind='pr other' ;;
    issue/*) kind=issue ;;
    api/*) if [ -n "$graphql" ]; then kind='api graphql'; else kind='api rest'; fi ;;
    # These two ask one GraphQL question first. GitHub counts a search itself apart from both.
    search/issues | search/prs) kind='other graphql' ;;
    search/*) kind=local ;;
    org/* | project/* | discussion/* | status/*) kind='other graphql' ;;
    gist/list | label/list | release/list | ruleset/list) kind='other graphql' ;;
    repo/view | repo/list | repo/clone | repo/create | repo/sync | repo/archive | repo/unarchive)
      kind='other graphql' ;;
    *) kind=other ;;
  esac
}

# Append the line: Unix time, the chat's id or "-", the kind, split by tabs. Never an argument,
# a repository, a text or a token. Runs in a subshell of its own, so nothing set here is left.
ae_gh_note() {
  PATH=/usr/bin:/bin LC_ALL=C
  umask 077
  # At most about 1 MB an hour: a write past the limit fails instead of killing this subshell.
  trap '' XFSZ
  ulimit -f 1950
  chat=-
  # The last good one counts. A runner's id names the chat it was started for, also in the
  # shells of that chat's helpers; a terminal's names the chat the terminal was opened for.
  for id in "$OMNIGENT_RUNNER_PRIMARY_SESSION_ID" "$OMNIGENT_TERMINAL_LAUNCH_SESSION_ID"; do
    case "$id" in '' | *[!A-Za-z0-9_-]*) continue ;; esac
    [ "${#id}" -gt 64 ] || chat="$id"
  done
  now="$(date -u '+%s %Y%m%d%H')" || return
  file="$ae_gh_calls/${now#* }"
  [ -d "$ae_gh_calls" ] || mkdir "$ae_gh_calls"
  # A regular file or none: a pipe there would block, a link could point anywhere.
  new=
  [ -e "$file" ] || new=1
  if [ -L "$file" ] || { [ -z "$new" ] && [ ! -f "$file" ]; }; then return; fi
  ae_gh_kind "$@"
  # One write of one short line: two commands at the same time never mix.
  printf '%s\t%s\t%s\n' "${now% *}" "$chat" "$kind" >>"$file"
  [ -n "$new" ] || return
  # The first line of an hour clears what is older than two days.
  oldest="$(date -u -d '48 hours ago' +%Y%m%d%H)" || return
  for file in "$ae_gh_calls"/[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]; do
    [ "${file##*/}" -ge "$oldest" ] || rm -f "$file"
  done
}

if ! ae_gh_usable "$ae_gh_real"; then
  # gh was moved or removed since the install: any other gh on PATH will do.
  ae_gh_real=
  ae_gh_ifs="$IFS"
  IFS=:
  set -f
  for ae_gh_dir in $PATH; do
    if ae_gh_usable "${ae_gh_dir:-.}/gh"; then
      ae_gh_real="${ae_gh_dir:-.}/gh"
      break
    fi
  done
  set +f
  IFS="$ae_gh_ifs"
fi
if [ -z "$ae_gh_real" ]; then
  echo "gh: command not found (this is the counting wrapper $0, and it finds no real gh; install gh, or remove the wrapper with deploy/gh-count/install.sh --remove)" >&2
  exit 127
fi

# The outer braces keep the shell's own word about a killed subshell off gh's stderr.
[ "${AE_GH_COUNT:-1}" = 0 ] || { (ae_gh_note "$@") </dev/null >/dev/null 2>&1; } 2>/dev/null
exec "$ae_gh_real" "$@"
