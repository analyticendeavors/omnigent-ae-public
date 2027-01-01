#!/usr/bin/env bash
# The one compose command for the box: upstream's compose file plus the AE
# overlay, with both environment files, from wherever this checkout lives.
# Phase 6, 2026-09-23.
#
#   deploy/compose.sh up -d          # start or update (what the systemd unit runs)
#   deploy/compose.sh pull           # fetch the tag named in config/server.env
#   deploy/compose.sh logs -f omnigent
#   deploy/compose.sh exec -T postgres pg_dump ...   # what backup-omnigent.sh runs
#   deploy/compose.sh down           # stop (the unit's ExecStop)
#
# Why a wrapper: compose interpolates ${POSTGRES_PASSWORD}, ${OMNIGENT_IMAGE_TAG}
# and ${OMNIGENT_PORT} from the process environment or the project's .env,
# never from a service's env_file, and the project directory is upstream's
# deploy/docker/. Typing the two --env-file flags and the two -f flags by hand,
# every time, is how a deploy ends up with a different tag than the unit runs.
#
# Environment files, in order (a later file wins on a repeated key):
#   config/server.env            settings, copied from config/server.env.example
#   /secure/env/omnigent-ae.env  secrets, written by deploy/pull-secrets.sh, or
#                                config/secrets.env whenever that exists
#                                (README.md "Quick start", 2026-10-22).
#                                AE_SERVER_SECRETS names any other file.
# Both are readable by root and by <user> (640 root:<user>), so the same command
# works under sudo for the system unit and unprivileged for a look at the logs
# when <user> is in the docker group.
#
# Compose files, in order: upstream's, deploy/docker-compose.override.yml, and
# config/compose.local.yml when it exists (this machine's own additions, such
# as the per-user host networks; config/compose.local.yml.example).
set -euo pipefail

# shellcheck source=scripts/_lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/../scripts/_lib.sh"

SERVER_SETTINGS="${AE_SERVER_SETTINGS:-$ROOT/config/server.env}"
# config/secrets.env, when it exists, wins over /secure: a try-out checkout on a
# machine that also runs the full deploy must never start on that deploy's
# secrets (found 2026-10-22, walking the Quick start on the box).
SERVER_SECRETS="${AE_SERVER_SECRETS:-/secure/env/omnigent-ae.env}"
if [ -z "${AE_SERVER_SECRETS:-}" ] && [ -e "$ROOT/config/secrets.env" ]; then
  SERVER_SECRETS="$ROOT/config/secrets.env"
fi
# The overlay's env_file reads these (compose interpolates ${AE_SERVER_SETTINGS}
# from the process environment), so it follows this checkout or the override.
export AE_SERVER_SETTINGS="$SERVER_SETTINGS" AE_SERVER_SECRETS="$SERVER_SECRETS"
# The overlay mounts the deploy state from ${AE_AUTO_UPDATE_HOST_DIR:-${HOME}/...}.
# The boot-time system unit runs this with no HOME, so after a reboot that became
# /.omnigent-ae-auto-update and the server would not start (2026-12-11). With no
# HOME, and no folder named by the caller or by either env file, use the checkout
# owner's home: auto-update.sh runs as that user and keeps its state there. The
# files are checked first (any form compose reads: export, spaces, quotes; an
# empty value counts as unset, as in the overlay) because an exported value beats
# --env-file in compose. A caller with HOME keeps the overlay's default.
host_dir_re="^[[:space:]]*(export[[:space:]]+)?AE_AUTO_UPDATE_HOST_DIR[[:space:]]*=[[:space:]]*[\"']?[^[:space:]#\"']"
if [ -z "${HOME:-}" ] && [ -z "${AE_AUTO_UPDATE_HOST_DIR:-}" ] \
  && ! grep -Eqs "$host_dir_re" "$SERVER_SETTINGS" "$SERVER_SECRETS"; then
  owner_home="$(getent passwd "$(stat -c %u "$ROOT" 2>/dev/null)" 2>/dev/null | cut -d: -f6)" || owner_home=""
  if [ -n "$owner_home" ]; then
    export AE_AUTO_UPDATE_HOST_DIR="$owner_home/.omnigent-ae-auto-update"
  else
    warn "compose.sh: no HOME and no home folder for the owner of $ROOT, so the deploy state mounts from /.omnigent-ae-auto-update; set AE_AUTO_UPDATE_HOST_DIR in $SERVER_SETTINGS"
  fi
fi
UPSTREAM_COMPOSE="$UPSTREAM_DIR/deploy/docker/docker-compose.yaml"
OVERRIDE="$ROOT/deploy/docker-compose.override.yml"
LOCAL_COMPOSE="$ROOT/config/compose.local.yml"

[ -r "$SERVER_SETTINGS" ] || die "cannot read $SERVER_SETTINGS. Copy config/server.env.example to config/server.env and fill in its REQUIRED block (README.md, Quick start; deploy/README.md, step 3 for the full deploy)."
[ -r "$SERVER_SECRETS" ] || die "cannot read $SERVER_SECRETS. For a try-out, write config/secrets.env with POSTGRES_PASSWORD=<random> (README.md, Quick start); for the full deploy, run deploy/pull-secrets.sh (deploy/README.md, step 1)."
[ -f "$UPSTREAM_COMPOSE" ] || die "missing $UPSTREAM_COMPOSE; run: git submodule update --init"

files=(-f "$UPSTREAM_COMPOSE" -f "$OVERRIDE")
[ -f "$LOCAL_COMPOSE" ] && files+=(-f "$LOCAL_COMPOSE")

# Say when the checkout's secrets file is the one in effect: once a try-out
# grows into the full deploy, a forgotten config/secrets.env would otherwise
# shadow /secure without a word (review of PR 258, 2026-10-22).
if [ "$SERVER_SECRETS" = "$ROOT/config/secrets.env" ]; then
  note "compose.sh: secrets from $SERVER_SECRETS (delete it, or set AE_SERVER_SECRETS, to use /secure/env/omnigent-ae.env)" >&2
fi

# Root hardening: with the root-owned gate installed (reid is out of the docker group), the two
# lifecycle commands the units run go through its fixed verbs. The gate runs only the
# owner-installed snapshot, so it never reads the compose files above and the checkout-owner
# check below does not apply. Any other compose command has no verb. The else branch is the old
# direct call and is removed after the cutover.
AE_GATE="${AE_GATE:-/usr/local/sbin/ae-gate}"
if [ -x "$AE_GATE" ]; then
  case "$*" in
    "up -d --remove-orphans") exec sudo -n "$AE_GATE" stack-up "${COMPOSE_PROJECT_NAME:-omnigent}" ;;
    "down") exec sudo -n "$AE_GATE" stack-stop "${COMPOSE_PROJECT_NAME:-omnigent}" ;;
    *) die "compose.sh $*: the gate has no verb for this (only 'up -d --remove-orphans' and 'down')" ;;
  esac
fi

# The project name decides which containers a command touches, and upstream's
# compose file names it `omnigent` for every checkout. A second checkout on a
# machine that already runs the stack (a Quick start beside the full deploy)
# would recreate the running server on its own data directory, or stop it, so
# refuse a lifecycle command when the running project was started from another
# checkout's overlay (review of PR 258, 2026-10-22).
project="${COMPOSE_PROJECT_NAME:-omnigent}"
lifecycle=""
prev=""
for arg in "$@"; do
  case "$prev" in -p | --project-name) project="$arg" ;; esac
  case "$arg" in --project-name=*) project="${arg#--project-name=}" ;; esac
  case "$arg" in up | down | start | stop | restart | rm | create | run) lifecycle="${lifecycle:-$arg}" ;; esac
  prev="$arg"
done
if [ -n "$lifecycle" ]; then
  # Any one container from this checkout is enough: on the box the server and
  # Postgres were last created from two different checkouts (2026-10-22).
  owners="$(docker ps -a --filter "label=com.docker.compose.project=$project" \
    --format '{{.Label "com.docker.compose.project.config_files"}}' 2>/dev/null || true)"
  if [ -n "$owners" ] && ! grep -qF -- "$OVERRIDE" <<<"$owners"; then
    die "compose project '$project' already runs from another checkout ($(head -n 1 <<<"$owners")); '$lifecycle' here would replace or stop it. For a second stack, prefix every compose.sh command with COMPOSE_PROJECT_NAME=<another name> and give it its own OMNIGENT_PORT (README.md, Quick start)."
  fi
  # Per-user host networks live in config/compose.local.yml since 2026-10-22;
  # a machine upgraded from the overlay that declared them, without that file,
  # would recreate the server off them and cut those hosts off. Only the
  # default project: a renamed try-out never carried them.
  if [ "$project" = omnigent ] && [ ! -f "$LOCAL_COMPOSE" ] && [ -n "$(docker network ls -q --filter name=omnigent-host- 2>/dev/null)" ]; then
    warn "omnigent-host-* networks exist but $LOCAL_COMPOSE does not, so the server joins none of them and those host containers lose it; copy config/compose.local.yml.example with each user's name (deploy/README.md, \"Second user's host (container)\")"
  fi
fi

# The overlay masks log and dumps/ inside the read-only deploy state folder, so both must exist
# before the container starts. Only auto-update.sh made them, which a Quick start never runs, and
# the first `up` on a new machine failed (2027-01-01). A folder named in an env file is used when
# it is a plain absolute path; any other form is compose's to resolve, so nothing is made for it.
case "$lifecycle" in
  up | create | run)
    state_dir="${AE_AUTO_UPDATE_HOST_DIR:-${HOME:-}/.omnigent-ae-auto-update}"
    if [ -z "${AE_AUTO_UPDATE_HOST_DIR:-}" ]; then
      for file in "$SERVER_SECRETS" "$SERVER_SETTINGS"; do # the later --env-file wins
        line="$(grep -E "$host_dir_re" "$file" | tail -n 1)" || continue
        state_dir="$(sed -nE "s|^[^=]*=[[:space:]]*([\"']?)(/[^[:space:]#\"'\$]*)\\1([[:space:]]+#.*)?[[:space:]]*\$|\\2|p" <<<"$line")"
        break
      done
    fi
    case "$state_dir" in
      /*)
        made=()
        # An empty folder of root's is what Docker left behind when that first `up` failed.
        [ -d "$state_dir" ] && [ -z "$(ls -A "$state_dir" 2>/dev/null)" ] && made=("$state_dir")
        for path in "$state_dir" "$state_dir/dumps" "$state_dir/log"; do
          [ -e "$path" ] && continue
          if [ "$path" = "$state_dir/log" ]; then : 2>/dev/null >>"$path"; else mkdir -p "$path" 2>/dev/null; fi \
            || die "cannot create $path, which the server's mounts need. If an earlier failed start left $state_dir empty and owned by root, run: sudo rmdir '$state_dir' and try again. Otherwise create the folder $state_dir/dumps and the file $state_dir/log yourself."
          made+=("$path")
        done
        # As root (the boot-time unit), auto-update.sh still writes here as the checkout's owner.
        if [ "$(id -u)" = 0 ] && [ "${#made[@]}" -gt 0 ]; then chown --reference="$ROOT" "${made[@]}"; fi
        ;;
    esac
    ;;
esac

exec docker compose \
  --env-file "$SERVER_SETTINGS" \
  --env-file "$SERVER_SECRETS" \
  "${files[@]}" \
  "$@"
