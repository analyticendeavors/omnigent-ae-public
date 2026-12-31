"""Host service that runs the plan limits relay once, on request (2026-12-01).

Readings come from ``ae_omni_policies.limits_relay`` on the box host, because only the host
has the ``claude`` binary and the logins. The server runs in a container, so the "Refresh
usage" button reaches the host the way the approval summary does: ``python -m
ae_omni_policies.limits_refresh_bridge --socket <path>`` serves ``POST /refresh`` and
``GET /health`` on a private Unix socket, and the server's ``POST /v1/ae/limits/refresh``
proxies to it through a read-only container mount.

One request runs ``limits_relay --force --report-json`` once. Two things throttle repeated
clicks: the relay skips a usage login read under 60 seconds ago (the default login's
``get_usage`` and the Codex read are not covered by that), and this service answers a request
that comes within 30 seconds of the last finished run with that run's result and starts
nothing. A request that arrives while a run is going waits for that run and gets its result;
there is never a second run beside it. A run that outlasts its deadline is stopped together
with everything it started (its own process group), so no ``claude -p`` or ``codex
app-server`` outlives it. The log keeps counts and exit statuses only: no account names,
tokens or relay output.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import signal
import socketserver
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from ae_omni_policies.approval_summary_bridge import prepare_socket_dir

_logger = logging.getLogger(__name__)

# The relay's own budget is 45 s for the default login's get_usage, 30 s per usage slot and
# 30 s for Codex, in sequence, so one slot already passes 80 s. 120 s matches
# ae-omnigent-limits.service (TimeoutStartSec=2min); the server waits a little longer.
RUN_TIMEOUT_S = 120.0
# After SIGTERM the group gets this long to leave before SIGKILL.
KILL_GRACE_S = 3.0
# A request this soon after a finished run gets that run's result and starts nothing.
RERUN_FLOOR_S = 30.0
# The most of the relay's stdout that is read; the count line is the last line.
MAX_OUTPUT = 4096
SERVICE = "limits-refresh"

# Status reported when the relay could not be started or did not finish in time.
STATUS_NOT_RUN = -1


@dataclass(frozen=True)
class RunResult:
    ok: bool
    status: int
    # Slot counts from ``--report-json`` ({read, skipped, unreadable}); None when not reported.
    counts: dict[str, int] | None = None


def relay_argv() -> list[str]:
    return [sys.executable, "-m", "ae_omni_policies.limits_relay", "--force", "--report-json"]


def parse_counts(output: bytes) -> dict[str, int] | None:
    """The relay's last JSON line of slot counts, or ``None`` when there is none."""
    for line in reversed(output.decode("utf-8", "replace").splitlines()):
        if not line.startswith("{"):
            continue
        try:
            body = json.loads(line)
        except ValueError:
            return None
        keys = ("read", "skipped", "unreadable")
        if isinstance(body, dict) and all(
            isinstance(body.get(k), int) and not isinstance(body.get(k), bool) for k in keys
        ):
            return {k: int(body[k]) for k in keys}
        return None
    return None


def _stop_group(proc: subprocess.Popen[bytes]) -> None:
    """End the relay and everything it started: SIGTERM its group, then SIGKILL after a grace."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=KILL_GRACE_S)
    # Whether or not the leader left, a child that ignored SIGTERM still holds the group.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def run_relay_once() -> RunResult:
    """Run the relay with ``--force`` in its own process group; its exit status is the answer."""
    try:
        proc = subprocess.Popen(
            relay_argv(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return RunResult(ok=False, status=STATUS_NOT_RUN)
    try:
        out, _ = proc.communicate(timeout=RUN_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _stop_group(proc)
        proc.communicate()
        return RunResult(ok=False, status=STATUS_NOT_RUN)
    return RunResult(
        ok=proc.returncode == 0, status=proc.returncode, counts=parse_counts(out[-MAX_OUTPUT:])
    )


class _Flight:
    """One relay run that every request made during it waits on."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.result: RunResult | None = None


class Refresher:
    """The single-flight gate around the relay run; one per server."""

    def __init__(self, runner: Callable[[], RunResult] = run_relay_once) -> None:
        self._runner = runner
        self._lock = threading.Lock()
        self._flight: _Flight | None = None
        self._last: tuple[float, RunResult] | None = None

    def refresh(self) -> RunResult:
        with self._lock:
            if self._flight is None and self._last is not None:
                finished, result = self._last
                if time.monotonic() - finished < RERUN_FLOOR_S:
                    # A run just finished: its result stands, and nothing starts.
                    return result
            flight = self._flight
            leader = flight is None
            if flight is None:
                flight = self._flight = _Flight()
        if not leader:
            # A run is already going: share its result, never start a second one.
            flight.done.wait(RUN_TIMEOUT_S + KILL_GRACE_S + 10)
            return flight.result or RunResult(ok=False, status=STATUS_NOT_RUN)
        started = time.monotonic()
        try:
            try:
                flight.result = self._runner()
            except Exception as exc:  # noqa: BLE001 (a runner crash is a failed run, not a dead handler)
                _logger.error("relay run crashed: %s", type(exc).__name__)
                flight.result = RunResult(ok=False, status=STATUS_NOT_RUN)
            _logger.info(
                "relay run finished in %.1fs, status %d",
                time.monotonic() - started,
                flight.result.status,
            )
            return flight.result
        finally:
            with self._lock:
                self._flight = None
                if flight.result is not None:
                    self._last = (time.monotonic(), flight.result)
            flight.done.set()


class RefreshHandler(BaseHTTPRequestHandler):
    server: RefreshServer
    # A stalled local peer must not pin a handler thread.
    timeout = 10

    def log_message(self, format: str, *args: Any) -> None:
        # Per-request access lines are dropped; the log keeps counts and statuses only.
        del format, args

    def _reply(self, status: int, body: dict[str, Any] | None = None) -> None:
        content = json.dumps(body if body is not None else {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        if self.path != "/health":
            self._reply(404)
            return
        self._reply(200, {"service": SERVICE})

    def do_POST(self) -> None:
        if self.path != "/refresh":
            self._reply(404)
            return
        # The body carries nothing; read and drop a small one so the peer is not left blocked.
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._reply(400, {"error": "Invalid request size"})
            return
        if size < 0 or size > 1024:
            self._reply(413, {"error": "Body is over 1024 bytes"})
            return
        if size:
            self.rfile.read(size)
        result = self.server.refresher.refresh()
        self._reply(200, {"ok": result.ok, "status": result.status, "counts": result.counts})


class RefreshServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, socket_path: Path, refresher: Refresher | None = None):
        self.refresher = refresher or Refresher()
        super().__init__(str(socket_path), RefreshHandler)


def serve(socket_path: Path) -> None:
    os.umask(0o077)
    prepare_socket_dir(socket_path)
    if socket_path.exists() or socket_path.is_symlink():
        if not stat.S_ISSOCK(socket_path.lstat().st_mode):
            raise ValueError(f"Refusing to replace non-socket path: {socket_path}")
        socket_path.unlink()
    with RefreshServer(socket_path) as server:
        os.chmod(socket_path, 0o600)
        signal.signal(
            signal.SIGTERM,
            lambda _signum, _frame: threading.Thread(target=server.shutdown, daemon=True).start(),
        )
        try:
            server.serve_forever()
        finally:
            socket_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Plan limits refresh bridge for OmniGent")
    parser.add_argument("--socket", required=True, type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    serve(args.socket)


if __name__ == "__main__":
    main()
