#!/usr/bin/env bash
# Install the CI box runners: five GitHub Actions self-hosted runners for one
# repository under their own unprivileged user, as systemd units.
#
# Run once as root: sudo bash install.sh --repo <owner>/<name> <token-file>
# --repo names the repository the runners register with. It is needed whenever a runner
# still has to be registered (an option, because sudo drops the environment).
# <token-file> holds a registration token (README.md has the command that writes
# one); this script reads it and deletes it. It may be left out when every runner
# is already registered. Safe to run again: it only fills in what is missing or
# out of date, and restarts only the units it changed (a unit running a job
# unchanged is left alone).
#
# sudo bash install.sh --limits sets only the CPU and memory limits of ghrunner.slice.
# They apply at once; no runner restarts and running jobs go on.
set -euo pipefail

RUNNER_VERSION="2.338.2"
RUNNER_SHA256="baebf204307bac6193480852732f0aba2ae97b6c5597c244f4d5558390147c40"
RUNNER_USER="ghrunner"
RUNNER_HOME="/home/${RUNNER_USER}"
COUNT=5
# Tests point this at a folder of their own; sudo drops it from the environment.
SYSTEMD_DIR="${AE_SYSTEMD_DIR:-/etc/systemd}"

if [ "$(id -u)" -ne 0 ]; then
  echo "error: run as root (sudo bash $0 --repo <owner>/<name> <token-file>)" >&2
  exit 1
fi

# CI's share of the box. The kernel scales it: CPUWeight is CI's part when others want the
# CPU too (user.slice and system.slice weigh 100 each), CPUQuota is how far it may burst
# into idle time, on average three quarters of the box. It was 1200% until 2026-12-16: CI
# sat at exactly 12 cores, stopped in every time slice, while about 6 of the 32 were idle,
# and web tests timed out.
write_limits() {
  local slice="${SYSTEMD_DIR}/system/ghrunner.slice" new
  # Next to the target, so the move below is atomic; systemd ignores the odd suffix.
  new="$(mktemp "${slice}.XXXXXX")"
  cat >"$new" <<UNIT
[Unit]
Description=CI box runners (omnigent-ae)

[Slice]
MemoryMax=32G
CPUWeight=30
CPUQuota=$(($(nproc --all) * 75))%
UNIT
  chmod 0644 "$new"
  mv -f "$new" "$slice"
  # A value set by hand with `systemctl set-property` would win over this file. Only now:
  # removed before a failed write, it would leave CI at the default weight of 100.
  rm -rf "${SYSTEMD_DIR}/system.control/ghrunner.slice.d"
  systemctl daemon-reload
}

if [ "$#" -eq 1 ] && [ "$1" = "--limits" ]; then
  write_limits
  systemctl show ghrunner.slice -p CPUWeight -p CPUQuotaPerSecUSec -p MemoryMax
  exit 0
fi

TOKEN_FILE=""
REPO_URL=""
# Argument errors are reported only after the cleanup trap is set (2026-12-29). A run whose
# arguments all parse deletes its one token file, as before. After a parse error the script
# cannot tell which word was meant as the token, so it deletes only plain arguments whose
# contents look like a registration token (one short alphanumeric word), never another file.
PARSE_ERROR=""
PLAIN=()
fail_later() { [ -n "$PARSE_ERROR" ] || PARSE_ERROR="$1"; }
looks_like_token() {
  local content
  [ -f "$1" ] && [ ! -L "$1" ] && [ "$(stat -c %s -- "$1")" -le 200 ] || return 1
  content="$(<"$1")" || return 1
  [[ "$content" =~ ^[[:space:]]*[A-Za-z0-9]{20,100}[[:space:]]*$ ]]
}
while [ "$#" -gt 0 ]; do
  case "$1" in
    --repo)
      # A value that is an existing file is the token given without a repo (./token).
      if [[ "${2:-}" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] && [ ! -f "$2" ]; then
        REPO_URL="https://github.com/$2"
        shift 2
      else
        # Only the option is dropped: a following word is read as a plain argument.
        fail_later "error: --repo needs <owner>/<name>, got '${2:-}'; add --repo <owner>/<name>"
        shift
      fi
      ;;
    --limits)
      fail_later "error: --limits goes alone: sudo bash $0 --limits"
      shift
      ;;
    -*)
      fail_later "error: unknown option $1; the options are --repo <owner>/<name> and --limits (alone)"
      shift
      ;;
    *)
      PLAIN+=("$1")
      shift
      ;;
  esac
done
if [ "${#PLAIN[@]}" -gt 1 ]; then
  fail_later "error: more than one token file given (${PLAIN[*]}); give one"
fi

work=""
cleanup() {
  [ -z "$work" ] || rm -rf "$work"
  if [ -n "$PARSE_ERROR" ]; then
    local f
    for f in "${PLAIN[@]}"; do
      if looks_like_token "$f"; then rm -f -- "$f"; fi
    done
  elif [ -n "$TOKEN_FILE" ]; then
    rm -f -- "$TOKEN_FILE"
  fi
}
trap cleanup EXIT

if [ -n "$PARSE_ERROR" ]; then
  echo "$PARSE_ERROR" >&2
  echo "(a token file among the arguments is deleted; write a new one)" >&2
  exit 1
fi
TOKEN_FILE="${PLAIN[0]:-}"

RUNNER_TOKEN=""
if [ -n "$TOKEN_FILE" ]; then
  [ -f "$TOKEN_FILE" ] || { echo "error: token file ${TOKEN_FILE} not found" >&2; exit 1; }
  RUNNER_TOKEN="$(tr -d '[:space:]' <"$TOKEN_FILE")"
fi

work="$(mktemp -d)"

# Before anything on the box changes: a token is only used to register, which needs the repo.
if [ -n "$TOKEN_FILE" ] && [ -z "$REPO_URL" ]; then
  echo "error: a token file was given but no repository to register with; add --repo <owner>/<name> and write a new token file (this one is deleted)" >&2
  exit 1
fi

# 1. The user: no sudo, not in docker, not in the owner's group.
if ! id "$RUNNER_USER" >/dev/null 2>&1; then
  useradd --system --create-home --home-dir "$RUNNER_HOME" --shell /bin/bash --user-group "$RUNNER_USER"
fi
if [ "$(id -nG "$RUNNER_USER")" != "$RUNNER_USER" ]; then
  echo "error: ${RUNNER_USER} must belong to its own group only (no sudo, docker or the owner's group); it is in: $(id -nG "$RUNNER_USER")" >&2
  exit 1
fi
chmod 0750 "$RUNNER_HOME"

# 2. No other home directory may be readable or searchable by others: the runner
# user could read it.
for d in /home/*/; do
  d="${d%/}"
  [ "$d" = "$RUNNER_HOME" ] && continue
  [ -d "$d" ] || continue
  mode="$(stat -c %a "$d")"
  if [ $((8#$mode & 8#005)) -ne 0 ]; then
    echo "error: ${d} is readable or searchable by others (mode ${mode}); run: chmod o-rwx ${d}" >&2
    exit 1
  fi
done

# 3. What the python job would otherwise apt-install on every run.
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends shellcheck webp curl ca-certificates git

# 3b. Each runner's tool cache appears at the path the prebuilt Pythons expect.
# actions/setup-python's Linux builds carry RUNPATH /opt/hostedtoolcache/Python/<ver>/x64/lib,
# so a Python unpacked anywhere else finds libpython only through LD_LIBRARY_PATH, and every
# test that starts it with a clean environment fails (2026-11-07 parity drill:
# test_host_relink, test_omni and test_ae_context_usage, "libpython3.12.so.1.0: cannot open
# shared object file"). Each unit bind-mounts its own toolcache-N over this path (step 5), so
# no two runners write one cache: setup actions replace a version directory without a lock,
# and a shared cache could end up with a complete marker beside a half-copied tree.
# On the host this stays an empty, root-owned mount point.
TOOL_CACHE=/opt/hostedtoolcache
install -d -m 0755 "$TOOL_CACHE"

# 4. The job-started hook. Each runner has its own HOME, so this clears only its own
# tools: no job inherits another job's, and no job loses a tool to a neighbour.
hooks="${RUNNER_HOME}/hooks"
mkdir -p "$hooks"
cat >"${hooks}/job-started.sh" <<'HOOK'
#!/usr/bin/env bash
# Runs before every job on this runner (ACTIONS_RUNNER_HOOK_JOB_STARTED).
set -euo pipefail
rm -rf "${HOME:?}/.local/bin"
mkdir -p "${HOME}/.local/bin"
# Leftovers of earlier jobs; anything younger than a minute belongs to this job.
if [ -n "${RUNNER_TEMP:-}" ] && [ -d "$RUNNER_TEMP" ]; then
  find "$RUNNER_TEMP" -mindepth 1 -maxdepth 1 -mmin +1 -exec rm -rf {} +
fi
HOOK
chmod 0755 "${hooks}/job-started.sh"
chown -R "${RUNNER_USER}:${RUNNER_USER}" "$hooks"

# 5. The units first (a changed service unit marks every runner as changed; the slice's
# limits apply live, so they restart nothing).
write_limits

# ProtectHome=tmpfs hides every home directory; BindPaths puts the runner user's
# back. A job can reach the runner home, /usr, /opt and a private /tmp, nothing else.
# The second BindPaths shows this runner's own toolcache-N at /opt/hostedtoolcache.
cat >"${work}/ghrunner@.service" <<UNIT
[Unit]
Description=GitHub Actions runner %i (omnigent-ae)
After=network-online.target
Wants=network-online.target

[Service]
User=${RUNNER_USER}
Environment=HOME=${RUNNER_HOME}/home-%i
WorkingDirectory=${RUNNER_HOME}/runner-%i
ExecStart=${RUNNER_HOME}/runner-%i/run.sh
Restart=always
RestartSec=10
Nice=10
Slice=ghrunner.slice
ProtectHome=tmpfs
BindPaths=${RUNNER_HOME}
BindPaths=${RUNNER_HOME}/toolcache-%i:${TOOL_CACHE}
ProtectSystem=full
PrivateTmp=yes
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
UNIT

units_changed=0
if ! cmp -s "${work}/ghrunner@.service" "${SYSTEMD_DIR}/system/ghrunner@.service"; then
  install -m 0644 "${work}/ghrunner@.service" "${SYSTEMD_DIR}/system/ghrunner@.service"
  units_changed=1
fi
[ "$units_changed" -eq 0 ] || systemctl daemon-reload

# 6. Five runner instances. changed[i]=1 means "restart this unit at the end".
archive="${work}/runner.tar.gz"
fetched=0
fetch_runner() {
  [ "$fetched" -eq 0 ] || return 0
  curl --fail --silent --show-error --location --max-time 300 --retry 3 --output "$archive" \
    "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/actions-runner-linux-x64-${RUNNER_VERSION}.tar.gz"
  echo "${RUNNER_SHA256}  ${archive}" | sha256sum --check --strict -
  fetched=1
}

declare -a changed
for i in $(seq 1 "$COUNT"); do
  changed[i]="$units_changed"
  dir="${RUNNER_HOME}/runner-${i}"
  home="${RUNNER_HOME}/home-${i}"
  install -d -m 0700 -o "$RUNNER_USER" -g "$RUNNER_USER" "$home"
  install -d -m 0700 -o "$RUNNER_USER" -g "$RUNNER_USER" "${RUNNER_HOME}/toolcache-${i}"

  have=""
  if [ -x "${dir}/bin/Runner.Listener" ]; then
    have="$(runuser -u "$RUNNER_USER" -- "${dir}/bin/Runner.Listener" --version 2>/dev/null || true)"
  fi
  # Runners update themselves, so a newer version than the pin is normal: reinstall only a
  # missing runner or one older than the pin, never downgrade (that would stop a unit mid-job).
  oldest="$(printf '%s\n%s\n' "${have:-0}" "$RUNNER_VERSION" | sort -V | head -n 1)"
  if [ -z "$have" ] || [ "$oldest" != "$RUNNER_VERSION" ]; then
    fetch_runner
    # A running unit is stopped for the swap and started again below.
    systemctl stop "ghrunner@${i}.service" 2>/dev/null || true
    mkdir -p "$dir"
    tar -xzf "$archive" -C "$dir"
    chown -R "${RUNNER_USER}:${RUNNER_USER}" "$dir"
    "${dir}/bin/installdependencies.sh" >/dev/null
    changed[i]=1
  fi

  # Registered means both files exist; anything less is configured again.
  if [ ! -f "${dir}/.runner" ] || [ ! -f "${dir}/.credentials" ]; then
    if [ -z "$RUNNER_TOKEN" ]; then
      echo "error: runner-${i} is not registered and no token file was given; add --repo <owner>/<name> <token-file>" >&2
      exit 1
    fi
    systemctl stop "ghrunner@${i}.service" 2>/dev/null || true
    (cd "$dir" && runuser -u "$RUNNER_USER" -- ./config.sh --unattended --replace --url "$REPO_URL" \
      --token "$RUNNER_TOKEN" --name "ae-box-${i}" --labels "self-hosted,ae-box" --work _work)
    changed[i]=1
  fi

  # Point the runner at the hook and its tool cache mount (rewrite those lines, keep the
  # rest of .env). The runner resolves its tool directory from RUNNER_TOOL_CACHE, then
  # AGENT_TOOLSDIRECTORY; setup-python reads AGENT_TOOLSDIRECTORY.
  touch "${dir}/.env"
  grep -v -e '^ACTIONS_RUNNER_HOOK_JOB_STARTED=' -e '^AGENT_TOOLSDIRECTORY=' -e '^RUNNER_TOOL_CACHE=' \
    "${dir}/.env" >"${dir}/.env.new" || true
  {
    echo "ACTIONS_RUNNER_HOOK_JOB_STARTED=${hooks}/job-started.sh"
    echo "AGENT_TOOLSDIRECTORY=${TOOL_CACHE}"
    echo "RUNNER_TOOL_CACHE=${TOOL_CACHE}"
  } >>"${dir}/.env.new"
  if ! cmp -s "${dir}/.env.new" "${dir}/.env"; then
    changed[i]=1
  fi
  mv "${dir}/.env.new" "${dir}/.env"
  chown "${RUNNER_USER}:${RUNNER_USER}" "${dir}/.env"
done

# 7. Enable all; start or restart only what changed or is not running.
for i in $(seq 1 "$COUNT"); do
  unit="ghrunner@${i}.service"
  systemctl enable "$unit" >/dev/null 2>&1
  if [ "${changed[i]}" -eq 1 ]; then
    systemctl restart "$unit"
  elif ! systemctl is-active --quiet "$unit"; then
    systemctl start "$unit"
  fi
done

echo "installed: ${COUNT} runners (ae-box-1..${COUNT}), enabled at boot. Check: systemctl list-units 'ghrunner@*'"
echo "They take jobs only once CI_BOX_RUNNER is on and CI_BOX_AUTHORS is set (see README.md)."
