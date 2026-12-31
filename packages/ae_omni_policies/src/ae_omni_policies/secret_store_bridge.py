"""Host service that writes one typed secret to the box's Azure Key Vault (2026-12-16).

The server runs in a container with no ``az`` login, so the write happens on the host:
``python -m ae_omni_policies.secret_store_bridge --socket <path>`` serves ``POST /check``,
``POST /store`` and ``GET /health`` on a private Unix socket the server mounts read-only, like
the plan limits refresh service.

``/check {name}`` answers ``{exists, updated_at, version}`` from ``az keyvault secret
list-versions``, which returns attributes only; no call here ever reads a value back.
``/store {name, value, expect_version}`` reads the current version again, answers ``changed``
when it is not *expect_version* (null: the name must not exist), and otherwise writes a new
version. ``version`` is a digest of every version's id, so any version added since counts.
Every failure is ``{error: code}`` with one of :data:`CODES`, and ``changed`` also carries
``seen``, the ``/check`` answer it was refused on; ``az`` output is never returned or logged.
The log holds the name, the result code and the duration.

The value reaches ``az`` through a memfd passed by descriptor (``--file /proc/self/fd/N``): it is
in no argument, environment variable or file on disk, so nothing is left behind if this process
is killed. ``az``'s own log file, which would hold the request body, is forced off.

The vault is ``AE_VAULT_NAME`` from the host's config, never a request field.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import os
import re
import signal
import socketserver
import stat
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from ae_omni_policies import secret_rules
from ae_omni_policies.approval_summary_bridge import prepare_socket_dir

_logger = logging.getLogger(__name__)

SERVICE = "secret-store"
VAULT_ENV = "AE_VAULT_NAME"
READ_TIMEOUT_S = 20.0
WRITE_TIMEOUT_S = 40.0
# A store waits this long for the one before it, then answers that nothing was written. The three
# limits together stay under the server's `secret_request.STORE_TIMEOUT_S`.
QUEUE_TIMEOUT_S = 15.0
# Room for 4096 characters that JSON escapes to twelve bytes each (a surrogate pair).
MAX_BODY = 64 * 1024

CODES = (
    "not_reachable",
    "refused",
    "soft_deleted",
    "changed",
    "too_long",
    "timeout",
    "invalid",
)

_VAULT = re.compile(r"[A-Za-z0-9-]{3,24}")
_AZ_CODES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "soft_deleted",
        ("ObjectIsDeletedButRecoverable", "ObjectIsBeingDeleted", "deleted but recoverable"),
    ),
    ("refused", ("Forbidden", "AuthorizationFailed", "Unauthorized", "az login", "AADSTS")),
    ("too_long", ("RequestEntityTooLarge", "value is too long")),
)
_store_lock = threading.Lock()

#: Over whatever the service or the owner's ``~/.azure/config`` sets; an environment variable wins
#: there (``AZURE_<SECTION>_<OPTION>``, knack's ``CLIConfig``). With its log file on, ``az`` writes
#: each request's body to ``~/.azure/logs``, the value included.
AZ_FORCED = {
    "PYTHONUTF8": "1",
    "AZURE_LOGGING_ENABLE_LOG_FILE": "false",
    "AZURE_CORE_COLLECT_TELEMETRY": "false",
}


class Failed(Exception):
    """A fixed code from :data:`CODES`, and for ``changed`` what :func:`check` saw."""

    def __init__(self, code: str, seen: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.seen = seen


def _az(args: list[str], timeout: float, pass_fds: tuple[int, ...] = ()) -> str:
    """Run ``az keyvault secret <args>`` in its own process group; its stdout."""
    vault = os.environ.get(VAULT_ENV, "").strip()
    if not _VAULT.fullmatch(vault):
        _logger.error("%s is not set to a vault name", VAULT_ENV)
        raise Failed("not_reachable")
    argv = ["az", "keyvault", "secret", *args, "--vault-name", vault, "--only-show-errors"]
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            pass_fds=pass_fds,
            env={**os.environ, **AZ_FORCED},
        )
    except OSError:
        raise Failed("not_reachable") from None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Failed("timeout") from None
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
    if proc.returncode == 0:
        return out.decode("utf-8", "replace")
    said = err.decode("utf-8", "replace")
    if "SecretNotFound" in said and args[0] == "list-versions":
        return "[]"
    for code, marks in _AZ_CODES:
        if any(mark in said for mark in marks):
            raise Failed(code)
    # A `set` that failed for another reason, such as a reset connection, may have landed.
    raise Failed("timeout" if args[0] == "set" else "not_reachable")


def check(name: str) -> dict[str, Any]:
    """``{exists, updated_at, version}`` of *name* (attributes only): the newest version's date,
    and a digest of all version ids. Two versions of one second have no order, a set does."""
    try:
        out = _az(
            [
                "list-versions",
                "--name",
                name,
                "--query",
                "[].{id:id, created:attributes.created, updated:attributes.updated}",
                "--output",
                "json",
            ],
            READ_TIMEOUT_S,
        )
    except Failed as exc:
        # A read writes nothing, so its timeout is not the "not sure it was stored" one.
        raise Failed("not_reachable" if exc.code == "timeout" else exc.code) from None
    try:
        rows = json.loads(out or "[]")
        if not rows:
            return {"exists": False, "updated_at": None, "version": None}
        newest = max(rows, key=lambda r: str(r.get("created")))
        ids = sorted(str(r["id"]).rstrip("/").rsplit("/", 1)[1] for r in rows)
        return {
            "exists": True,
            "updated_at": str(newest.get("updated") or newest.get("created") or "") or None,
            "version": hashlib.sha256("\n".join(ids).encode()).hexdigest(),
        }
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise Failed("not_reachable") from None


def _write(name: str, value: str) -> None:
    try:
        fd = os.memfd_create("ae-secret")
    except OSError:
        raise Failed("not_reachable") from None
    try:
        left = memoryview(value.encode("utf-8"))
        while left:
            left = left[os.write(fd, left) :]
        _az(
            [
                "set",
                "--name",
                name,
                "--file",
                f"/proc/self/fd/{fd}",
                "--encoding",
                "utf-8",
                # The answer of `secret set` holds the value: only the id is asked for.
                "--query",
                "id",
                "--output",
                "tsv",
            ],
            WRITE_TIMEOUT_S,
            (fd,),
        )
    finally:
        os.close(fd)


def store(name: str, value: str, expect_version: str | None) -> dict[str, Any]:
    """Write a new version of *name*, only when its versions are still *expect_version*."""
    if not _store_lock.acquire(timeout=QUEUE_TIMEOUT_S):
        raise Failed("not_reachable")
    try:
        seen = check(name)
        if seen["version"] != expect_version:
            raise Failed("changed", seen)
        _write(name, value)
        return {"ok": True}
    finally:
        _store_lock.release()


def handle(path: str, body: Any) -> dict[str, Any]:
    """One request's answer; the name and value rules are applied here too."""
    started = time.monotonic()
    name, code, seen = "-", "ok", None
    try:
        if not isinstance(body, dict):
            raise Failed("invalid")
        name = secret_rules.check_name(body.get("name"))
        if path == "/check":
            return check(name)
        value = secret_rules.clean_value(body.get("value"))
        expect = body.get("expect_version")
        if expect is not None and not isinstance(expect, str):
            raise Failed("invalid")
        return store(name, value, expect)
    except secret_rules.Refused:
        code = "invalid"
    except Failed as exc:
        code, seen = exc.code, exc.seen
    except Exception as exc:  # noqa: BLE001 (its class only: a message could hold the value)
        _logger.error("secret store %s crashed: %s", path, type(exc).__name__)
        # Whether a write landed is not known.
        code = "timeout" if path == "/store" else "not_reachable"
    finally:
        _logger.info(
            "%s name=%s result=%s in %.1fs", path[1:], name, code, time.monotonic() - started
        )
    return {"error": code} if seen is None else {"error": code, "seen": seen}


class StoreHandler(BaseHTTPRequestHandler):
    server: StoreServer
    # A stalled local peer must not pin a handler thread.
    timeout = 10

    def log_message(self, format: str, *args: Any) -> None:
        del format, args  # no access lines

    def _reply(self, status: int, body: dict[str, Any]) -> None:
        content = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        if self.path != "/health":
            self._reply(404, {})
            return
        self._reply(200, {"service": SERVICE})

    def do_POST(self) -> None:
        if self.path not in ("/check", "/store"):
            self._reply(404, {})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = -1
        if not 0 < size <= MAX_BODY:
            self._reply(413, {"error": "invalid"})
            return
        try:
            body = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError):
            body = None
        self._reply(200, handle(self.path, body))


class StoreServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    # Not daemon threads: a stop waits for a write that is running.
    daemon_threads = False

    def __init__(self, socket_path: Path) -> None:
        super().__init__(str(socket_path), StoreHandler)

    def handle_error(self, *_: Any) -> None:
        _logger.warning("secret store: a request was dropped")  # no traceback


def serve(socket_path: Path) -> None:
    os.umask(0o077)
    prepare_socket_dir(socket_path)
    if socket_path.exists() or socket_path.is_symlink():
        if not stat.S_ISSOCK(socket_path.lstat().st_mode):
            raise ValueError(f"Refusing to replace non-socket path: {socket_path}")
        socket_path.unlink()
    with StoreServer(socket_path) as server:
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
    parser = argparse.ArgumentParser(description="Secret store bridge for OmniGent")
    parser.add_argument("--socket", required=True, type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    serve(args.socket)


if __name__ == "__main__":
    main()
