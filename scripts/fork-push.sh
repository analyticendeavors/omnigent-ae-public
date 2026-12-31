#!/usr/bin/env bash
# Push a topic branch to the public fork only after the leak scan passes (2026-10-28).
#
#   scripts/fork-push.sh BRANCH [-f | --force-with-lease[=<ref>:<sha>]] [--allow-stale-main]
#                                                                       (run it inside upstream/)
#
# Stale-main guard (issue 527): when the outer repo's origin/main moved AE_BRANCH_SHA
# in upstream.lock since this checkout's merge base with it, the push is refused,
# because the feature PR would open CONFLICTING and GitHub runs no CI on such a PR. The flag
# --allow-stale-main warns and pushes anyway (a backup push, say). AE_FORK_PUSH_OUTER_REMOTE
# names the outer repo's remote (origin by default). Outside a submodule the guard is skipped.
#
# The pre-push hook covers a push only when `just hooks-install` ran in this clone and the
# push does not say --no-verify. This script runs the same check itself, every time, and
# refuses on a hit before anything leaves the box. AE_FORK_PUSH_REMOTE names the remote (the
# fork, origin by default).
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "usage: scripts/fork-push.sh BRANCH [git push options] [--allow-stale-main]" >&2
  exit 2
fi
branch="$1"
shift
# Only these options pass through: --tags, --follow-tags, --all and --mirror would push refs
# the scan below never saw (2026-10-28, second review).
allow_stale=0
push_opts=()
for option in "$@"; do
  case "$option" in
    --allow-stale-main) allow_stale=1 ;;
    -f | --force-with-lease | --force-with-lease=*) push_opts+=("$option") ;;
    *)
      echo "fork-push: the option '$option' is refused: it could push refs that were not scanned. Allowed: -f, --force-with-lease, --force-with-lease=<ref>:<sha>, --allow-stale-main." >&2
      exit 2
      ;;
  esac
done
remote="${AE_FORK_PUSH_REMOTE:-origin}"
here="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

# Stale-main guard. Reads the lock through git show, so nothing is sourced or checked out.
lock_field() { git -C "$outer" show "$1:upstream.lock" 2>/dev/null | sed -n "s/^$2=//p" | head -n1; }
outer="$(git rev-parse --show-superproject-working-tree 2>/dev/null || true)"
if [ -z "$outer" ]; then
  echo "fork-push: stale-main guard skipped (not run from the upstream/ submodule of omnigent-ae)" >&2
fi
if [ -n "$outer" ]; then
  outer_remote="${AE_FORK_PUSH_OUTER_REMOTE:-origin}"
  if ! git -C "$outer" fetch --quiet "$outer_remote" main; then
    stale="could not fetch $outer_remote/main of the outer repo, so the check could not run"
  else
    main_ref="$(git -C "$outer" rev-parse --verify FETCH_HEAD)"
    base_ref="$(git -C "$outer" merge-base HEAD "$main_ref" || true)"
    stale=""
    if [ -n "$base_ref" ]; then
      was="$(lock_field "$base_ref" AE_BRANCH_SHA)"
      now="$(lock_field "$main_ref" AE_BRANCH_SHA)"
      if [ "$was" != "$now" ]; then
        stale="${stale}  AE_BRANCH_SHA: $was at the branch base, $now on $outer_remote/main
"
      fi
    else
      stale="the outer branch shares no history with $outer_remote/main"
    fi
  fi
  if [ -n "$stale" ]; then
    if [ "$allow_stale" = 1 ]; then
      echo "fork-push: WARNING: main moved since this branch was cut; pushing anyway (--allow-stale-main)." >&2
      printf '%s\n' "$stale" >&2
    else
      {
        echo "fork-push: refused: main gained patches since this branch was cut. A PR from it would open CONFLICTING and get no CI."
        printf '%s\n' "$stale"
        echo "Rebuild the branch on main's pin:"
        echo "  1. Cherry-pick the branch's [ae-patch] commits onto main's AE_BRANCH_SHA (the sha in upstream.lock on $outer_remote/main, not origin/<AE_BRANCH>, which only moves at release time)."
        echo "  2. Reset the outer branch to $outer_remote/main and restore the branch's own files."
        echo "  3. Hand-merge the shared ones: config/server.yaml, test_policy_seed.py, registry.py, patches/README.md."
        echo "  4. Run just patches-export, then push again."
        echo "To push this stale branch on purpose (a backup push), add --allow-stale-main."
      } >&2
      exit 1
    fi
  fi
fi

local_sha="$(git rev-parse --verify "refs/heads/$branch")"
remote_sha="$(git ls-remote --heads "$remote" "refs/heads/$branch" | cut -f1)"
if [ -n "$remote_sha" ]; then
  git fetch --quiet "$remote" "refs/heads/$branch" || true
else
  remote_sha="0000000000000000000000000000000000000000"
fi
url="$(git remote get-url "$remote")"

printf 'refs/heads/%s %s refs/heads/%s %s\n' "$branch" "$local_sha" "$branch" "$remote_sha" |
  "$here/hooks/pre-push" "$remote" "$url"

# The scan above is this push's check; --no-verify only stops the hook running it twice.
exec git push --no-verify ${push_opts[@]+"${push_opts[@]}"} "$remote" "refs/heads/$branch"
