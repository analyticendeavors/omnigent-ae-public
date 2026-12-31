#!/usr/bin/env bash
# Install (or remove) the CI box runner stall watchdog: stall-watchdog.sh as
# /usr/local/sbin/ghrunner-stall-watchdog, run every 2 minutes by
# ghrunner-stall-watchdog.timer. README.md ("Stall watchdog") says why.
#
#   sudo bash install-stall-watchdog.sh          install or update, start the timer
#   sudo bash install-stall-watchdog.sh remove   stop the timer, delete the files
#
# Safe to run again. Changes no runner unit and restarts no runner.
set -euo pipefail

BIN="/usr/local/sbin/ghrunner-stall-watchdog"
UNIT_DIR="/etc/systemd/system"

if [ "$(id -u)" -ne 0 ]; then
  echo "error: run as root (sudo bash $0)" >&2
  exit 1
fi

if [ "${1:-}" = "remove" ]; then
  systemctl disable --now ghrunner-stall-watchdog.timer 2>/dev/null || true
  # A run already going could still restart a runner after this reports removal.
  systemctl stop ghrunner-stall-watchdog.service 2>/dev/null || true
  rm -f "${UNIT_DIR}/ghrunner-stall-watchdog.timer" "${UNIT_DIR}/ghrunner-stall-watchdog.service" "$BIN"
  systemctl daemon-reload
  echo "removed the stall watchdog (evidence in /var/log/ghrunner-stall is kept)"
  exit 0
fi

if ! command -v strace >/dev/null 2>&1; then
  apt-get install -y -qq --no-install-recommends strace
fi

install -m 0755 "$(dirname "$0")/stall-watchdog.sh" "$BIN"

cat >"${UNIT_DIR}/ghrunner-stall-watchdog.service" <<UNIT
[Unit]
Description=Restart a CI box runner whose worker lost track of its step (omnigent-ae)

[Service]
Type=oneshot
# A run takes seconds, or about 20 s per stalled runner (all five stalled at once on
# 2026-12-11); a hung one must not keep the timer from starting the next.
TimeoutStartSec=240
ExecStart=${BIN}
UNIT

cat >"${UNIT_DIR}/ghrunner-stall-watchdog.timer" <<'UNIT'
[Unit]
Description=Check the CI box runners for a stalled worker every 2 minutes

[Timer]
OnBootSec=5min
OnUnitActiveSec=2min
AccuracySec=15s

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable --now ghrunner-stall-watchdog.timer
systemctl start ghrunner-stall-watchdog.service
echo "installed: ghrunner-stall-watchdog.timer every 2 minutes. Check: systemctl list-timers ghrunner-stall-watchdog.timer; journalctl -u ghrunner-stall-watchdog.service; evidence under /var/log/ghrunner-stall"
