"""The plan limits refresh bridge and the server route that proxies to it (2026-12-01)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from ae_omni_policies import limits_refresh
from ae_omni_policies import limits_refresh_bridge as bridge

MEMBER = {"X-Forwarded-Email": "member@example.com"}
OWNER = {"X-Forwarded-Email": "owner@example.com"}


class CountingRunner:
    """A relay stand-in: counts runs, can be held open, and answers a fixed result."""

    def __init__(self, result: bridge.RunResult | None = None, delay: float = 0.0) -> None:
        self.result = result or bridge.RunResult(ok=True, status=0)
        self.delay = delay
        self.calls = 0
        self.started = threading.Event()
        self._lock = threading.Lock()

    def __call__(self) -> bridge.RunResult:
        with self._lock:
            self.calls += 1
        self.started.set()
        time.sleep(self.delay)
        return self.result


@pytest.fixture()
def served(tmp_path: Path) -> Iterator[tuple[Path, CountingRunner]]:
    runner = CountingRunner()
    socket = tmp_path / "refresh.sock"
    with bridge.RefreshServer(socket, bridge.Refresher(runner)) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            yield socket, runner
        finally:
            server.shutdown()
            worker.join(timeout=3)


def _client(socket: Path) -> httpx.Client:
    return httpx.Client(transport=httpx.HTTPTransport(uds=str(socket)), timeout=10)


def test_a_socket_request_runs_the_relay_once_and_answers_ok_and_status(
    served: tuple[Path, CountingRunner],
) -> None:
    socket, runner = served
    with _client(socket) as http:
        assert http.get("http://s/health").json() == {"service": "limits-refresh"}
        answer = http.post("http://s/refresh")
        assert answer.status_code == 200
        assert answer.json() == {"ok": True, "status": 0, "counts": None}
        assert http.post("http://s/nope").status_code == 404
        assert http.post("http://s/refresh", content=b"x" * 2000).status_code == 413
    assert runner.calls == 1


def test_a_bad_content_length_is_400_and_starts_no_run(
    served: tuple[Path, CountingRunner],
) -> None:
    import socket as socketlib

    socket, runner = served
    with socketlib.socket(socketlib.AF_UNIX) as raw:
        raw.settimeout(5)
        raw.connect(str(socket))
        raw.sendall(b"POST /refresh HTTP/1.1\r\nHost: s\r\nContent-Length: abc\r\n\r\n")
        status_line = raw.recv(200).split(b"\r\n")[0]
    assert status_line.split()[1] == b"400"
    assert runner.calls == 0


def test_the_counts_ride_back_through_a_real_unix_socket_round_trip(
    served: tuple[Path, CountingRunner],
) -> None:
    socket, runner = served
    runner.result = bridge.RunResult(
        ok=True, status=0, counts={"read": 1, "skipped": 2, "unreadable": 0}
    )

    async def ask() -> dict[str, Any]:
        transport = httpx.AsyncHTTPTransport(uds=str(socket))
        async with httpx.AsyncClient(transport=transport, timeout=10) as http:
            return (await http.post("http://s/refresh")).json()

    import asyncio

    assert asyncio.run(ask()) == {
        "ok": True,
        "status": 0,
        "counts": {"read": 1, "skipped": 2, "unreadable": 0},
    }


def test_a_failed_run_is_reported_with_its_exit_status(
    served: tuple[Path, CountingRunner],
) -> None:
    socket, runner = served
    runner.result = bridge.RunResult(ok=False, status=1)
    with _client(socket) as http:
        assert http.post("http://s/refresh").json() == {"ok": False, "status": 1, "counts": None}


def test_requests_during_a_run_share_it_and_a_later_one_waits_out_the_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = CountingRunner(delay=0.3)
    refresher = bridge.Refresher(runner)
    results: list[bridge.RunResult] = []
    workers = [
        threading.Thread(target=lambda: results.append(refresher.refresh())) for _ in range(5)
    ]
    workers[0].start()
    assert runner.started.wait(2)
    for worker in workers[1:]:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)
    assert runner.calls == 1
    assert results == [bridge.RunResult(ok=True, status=0)] * 5
    # Within the floor: the finished run's result comes back and nothing starts.
    assert refresher.refresh() == bridge.RunResult(ok=True, status=0)
    assert runner.calls == 1
    # Past the floor: a new run.
    monkeypatch.setattr(bridge, "RERUN_FLOOR_S", 0.0)
    refresher.refresh()
    assert runner.calls == 2


def test_a_follower_waits_on_a_slow_leader_and_gets_its_result() -> None:
    runner = CountingRunner(
        result=bridge.RunResult(
            ok=True, status=0, counts={"read": 2, "skipped": 0, "unreadable": 0}
        ),
        delay=0.6,
    )
    refresher = bridge.Refresher(runner)
    leader = threading.Thread(target=refresher.refresh)
    leader.start()
    assert runner.started.wait(2)
    began = time.monotonic()
    follower = refresher.refresh()
    assert time.monotonic() - began >= 0.3
    leader.join(timeout=5)
    assert follower == runner.result and runner.calls == 1


def test_a_runner_that_crashes_is_a_failed_run_and_the_gate_reopens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    def runner() -> bridge.RunResult:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return bridge.RunResult(ok=True, status=0)

    refresher = bridge.Refresher(runner)
    monkeypatch.setattr(bridge, "RERUN_FLOOR_S", 0.0)
    assert refresher.refresh() == bridge.RunResult(ok=False, status=bridge.STATUS_NOT_RUN)
    assert refresher.refresh().ok is True


def test_parse_counts_reads_the_last_json_line_and_nothing_else() -> None:
    good = b'noise\n{"read": 1, "skipped": 2, "unreadable": 0}\n'
    assert bridge.parse_counts(good) == {"read": 1, "skipped": 2, "unreadable": 0}
    assert bridge.parse_counts(b"") is None
    assert bridge.parse_counts(b"not json\n") is None
    assert bridge.parse_counts(b'{"read": "1", "skipped": 0, "unreadable": 0}') is None
    assert bridge.parse_counts(b'{"read": 1}') is None


def test_the_relay_runs_forced_in_its_own_group_and_reports_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    class FakeProc:
        returncode = 0

        def communicate(self, timeout: float | None = None) -> tuple[bytes, None]:
            seen["timeout"] = timeout
            return b'{"read": 1, "skipped": 1, "unreadable": 0}\n', None

    def fake_popen(argv: list[str], **kwargs: Any) -> FakeProc:
        seen.update(argv=argv, **kwargs)
        return FakeProc()

    monkeypatch.setattr(bridge.subprocess, "Popen", fake_popen)
    result = bridge.run_relay_once()
    assert result == bridge.RunResult(
        ok=True, status=0, counts={"read": 1, "skipped": 1, "unreadable": 0}
    )
    assert seen["argv"][1:] == ["-m", "ae_omni_policies.limits_relay", "--force", "--report-json"]
    assert seen["start_new_session"] is True
    assert seen["stderr"] == subprocess.DEVNULL and seen["stdin"] == subprocess.DEVNULL
    assert seen["timeout"] == bridge.RUN_TIMEOUT_S == 120.0


def _child_exited(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        # Reaping can remove the process before open (ENOENT) or during read (ESRCH).
        return Path(f"/proc/{pid}/stat").read_text().split()[2] == "Z"
    except (FileNotFoundError, ProcessLookupError):
        return True


@pytest.mark.parametrize("error", [FileNotFoundError, ProcessLookupError, PermissionError])
def test_child_exit_probe_handles_only_disappearance(monkeypatch, error):
    monkeypatch.setattr(os, "kill", lambda *_: None)

    def vanished(_path):
        raise error()

    monkeypatch.setattr(Path, "read_text", vanished)
    if error is PermissionError:
        with pytest.raises(PermissionError):
            _child_exited(123)
    else:
        assert _child_exited(123)


@pytest.mark.parametrize("state, exited", [("Z", True), ("S", False), ("R", False)])
def test_child_exit_probe_distinguishes_live_process(monkeypatch, state, exited):
    monkeypatch.setattr(os, "kill", lambda *_: None)
    monkeypatch.setattr(Path, "read_text", lambda _: f"123 (python) {state}")
    assert _child_exited(123) is exited


def test_a_timed_out_run_leaves_no_child_alive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pidfile = tmp_path / "grandchild.pid"
    script = (
        "import os, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    monkeypatch.setattr(bridge, "relay_argv", lambda: [sys.executable, "-c", script])
    monkeypatch.setattr(bridge, "RUN_TIMEOUT_S", 1.5)
    monkeypatch.setattr(bridge, "KILL_GRACE_S", 1.0)
    assert bridge.run_relay_once() == bridge.RunResult(ok=False, status=bridge.STATUS_NOT_RUN)
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if _child_exited(pid):
            return
        time.sleep(0.1)
    os.kill(pid, signal.SIGKILL)
    pytest.fail("the relay's child outlived a timed-out run")


def test_the_log_names_no_account_and_no_output(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO")
    bridge.Refresher(lambda: bridge.RunResult(ok=True, status=0)).refresh()
    assert [r.getMessage().split(" in ")[0] for r in caplog.records] == ["relay run finished"]


def test_the_socket_dir_must_be_private(tmp_path: Path) -> None:
    loose = tmp_path / "loose"
    loose.mkdir(mode=0o755)
    loose.chmod(0o755)
    with pytest.raises(ValueError, match="private"):
        bridge.prepare_socket_dir(loose / "s.sock")


# -- the server route


@pytest.fixture()
def host(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[httpx.Request]]:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"ok": True, "status": 0})

    monkeypatch.setenv(limits_refresh.SOCKET_ENV, "/run/ae-limits-refresh/refresh.sock")
    limits_refresh.reset(httpx.MockTransport(handler))
    yield calls
    limits_refresh.reset()


async def test_an_owner_refreshes_and_gets_ok_and_status(
    client: httpx.AsyncClient, ae_admins: set[str], host: list[httpx.Request]
) -> None:
    response = await client.post("/v1/ae/limits/refresh", json={}, headers=OWNER)
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "status": 0, "counts": None}
    assert response.headers["cache-control"] == "no-store"
    assert [r.url.path for r in host] == ["/refresh"]


async def test_the_counts_pass_through_to_the_browser(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    counts = {"read": 1, "skipped": 2, "unreadable": 0}
    limits_refresh.reset(
        httpx.MockTransport(
            lambda r: httpx.Response(200, json={"ok": True, "status": 0, "counts": counts})
        )
    )
    try:
        response = await client.post("/v1/ae/limits/refresh", json={}, headers=OWNER)
    finally:
        limits_refresh.reset()
    assert response.json()["counts"] == counts


async def test_a_run_that_failed_still_answers_200_with_a_short_message(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    limits_refresh.reset(
        httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": False, "status": 1}))
    )
    try:
        response = await client.post("/v1/ae/limits/refresh", json={}, headers=OWNER)
    finally:
        limits_refresh.reset()
    body = response.json()
    assert response.status_code == 200 and body["ok"] is False and body["status"] == 1
    assert "last reading" in body["message"]


async def test_a_non_owner_gets_403_and_the_host_is_never_asked(
    client: httpx.AsyncClient, ae_admins: set[str], host: list[httpx.Request]
) -> None:
    response = await client.post("/v1/ae/limits/refresh", json={}, headers=MEMBER)
    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "admin_only"
    assert host == []


async def test_a_missing_socket_is_a_503_with_a_short_message(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    limits_refresh.reset()
    monkeypatch.setenv(limits_refresh.SOCKET_ENV, str(tmp_path / "absent" / "refresh.sock"))
    response = await client.post("/v1/ae/limits/refresh", json={}, headers=OWNER)
    assert response.status_code == 503
    assert (
        response.json()["error"]["message"] == "The refresh service is not set up on this server."
    )
    assert "Traceback" not in response.text


async def test_a_down_bridge_and_a_timeout_are_503s(
    client: httpx.AsyncClient, ae_admins: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(limits_refresh.SOCKET_ENV, "/run/x/refresh.sock")

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    try:
        limits_refresh.reset(httpx.MockTransport(refused))
        down = await client.post("/v1/ae/limits/refresh", json={}, headers=OWNER)
        limits_refresh.reset(httpx.MockTransport(slow))
        late = await client.post("/v1/ae/limits/refresh", json={}, headers=OWNER)
        limits_refresh.reset(httpx.MockTransport(lambda r: httpx.Response(500, text="private")))
        broken = await client.post("/v1/ae/limits/refresh", json={}, headers=OWNER)
    finally:
        limits_refresh.reset()
    assert down.status_code == 503 and "could not be reached" in down.json()["error"]["message"]
    assert late.status_code == 503 and "took too long" in late.json()["error"]["message"]
    assert broken.status_code == 503 and "private" not in broken.text


async def test_the_limits_answer_tells_only_an_admin_it_may_refresh(
    client: httpx.AsyncClient, ae_admins: set[str]
) -> None:
    admin = await client.get("/v1/ae/limits", headers=OWNER)
    member = await client.get("/v1/ae/limits", headers=MEMBER)
    assert admin.json()["can_refresh"] is True
    assert "can_refresh" not in member.json()
