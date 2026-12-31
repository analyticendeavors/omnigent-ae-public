"""Secret requests (2026-12-16): the real routes, the real host service on a real socket, and a
fake ``az``. ``CANARY`` stands for the typed key; it may reach the fake vault and nothing else."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import Request
from tests.server.helpers import create_test_session

from ae_omni_policies import (
    auth,
    continuation,
    secret_request,
    secret_rules,
    waiting,
)
from ae_omni_policies import router as router_module
from ae_omni_policies import secret_store_bridge as bridge
from ae_omni_policies.router import DEBUG_ROUTERS

CANARY = "canary-S3cr3t-value-never-anywhere"
BROWSER = {"Sec-Fetch-Site": "same-origin"}
OWNER = {"X-Forwarded-Email": "owner@example.com"}
OTHER = {"X-Forwarded-Email": "other@example.com"}

# The fake az: versions in vault.json, every call's argv and environment in calls.jsonl, and a
# mode per subcommand in mode.json. Its error text repeats the value, as a real one might.
FAKE_AZ = r"""#!{python}
import json, os, sys, time
from pathlib import Path
home = Path(os.environ["FAKE_AZ_DIR"])
args = sys.argv[1:]
with (home / "calls.jsonl").open("a") as log:
    log.write(json.dumps({{"argv": args, "env": dict(os.environ)}}) + "\n")
def opt(name):
    return args[args.index(name) + 1]
verb, name = args[2], opt("--name")
vault = home / "vault.json"
held = json.loads(vault.read_text()) if vault.exists() else {{}}
modes = json.loads((home / "mode.json").read_text()) if (home / "mode.json").exists() else {{}}
data = Path(opt("--file")).read_bytes() if verb == "set" else b""
mode = modes.get(verb)
if mode == "sleep":
    time.sleep(30)
elif mode == "slow":
    time.sleep(0.5)
elif mode:
    sys.stderr.write(mode + " " + data.decode() + "\n")
    sys.stdout.write(data.decode())
    sys.exit(1)
rows = held.get(name, [])
if verb == "list-versions":
    print(json.dumps([
        {{"id": f"https://v.example/secrets/{{name}}/{{r['v']}}", "created": r["at"],
          "updated": r["at"]}} for r in rows
    ]))
elif verb == "set":
    version = f"ver{{len(rows) + 1}}"
    held[name] = rows + [{{"v": version, "at": f"2026-12-16T10:00:0{{len(rows)}}+00:00",
                           "hex": data.hex()}}]
    vault.write_text(json.dumps(held))
    print(f"https://v.example/secrets/{{name}}/{{version}}")
else:
    sys.exit("only list-versions and set exist here")
"""


class Az:
    def __init__(self, home: Path) -> None:
        self.home = home

    def mode(self, **modes: str) -> None:
        (self.home / "mode.json").write_text(json.dumps(modes))

    def calls(self) -> list[dict[str, Any]]:
        path = self.home / "calls.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def verbs(self) -> list[str]:
        return [c["argv"][2] for c in self.calls()]

    def stored(self, name: str) -> list[bytes]:
        path = self.home / "vault.json"
        held = json.loads(path.read_text()) if path.exists() else {}
        return [bytes.fromhex(r["hex"]) for r in held.get(name, [])]


@pytest.fixture
def az(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Az:
    home = tmp_path / "az"
    home.mkdir()
    (home / "az").write_text(FAKE_AZ.format(python=sys.executable))
    (home / "az").chmod(0o755)
    monkeypatch.setenv("PATH", f"{home}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_AZ_DIR", str(home))
    monkeypatch.setenv(bridge.VAULT_ENV, "kv-example-box")
    return Az(home)


@pytest.fixture
def host(az: Az, tmp_path_factory: pytest.TempPathFactory, monkeypatch) -> Iterator[Az]:
    """The real host service on a private socket, which the server is pointed at."""
    path = tmp_path_factory.mktemp("s") / "s.sock"
    server = bridge.StoreServer(path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv(secret_request.SOCKET_ENV, str(path))
    yield az
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def _browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test app has no session cookie to check: the real bearer and Sec-Fetch refusals
    stay, the cookie itself counts as checked."""
    real = auth.browser_problem

    async def checked(request: Request, user: Any) -> tuple[str | None, bool]:
        why, _ = await real(request, user)
        if request.headers.get("authorization") is None and why is not None:
            why = None if request.headers.get("sec-fetch-site") == "same-origin" else why
        return why, why is None

    monkeypatch.setattr(auth, "browser_problem", checked)
    monkeypatch.setattr(router_module, "browser_problem", checked)


@pytest.fixture
def press_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "press.jsonl"
    monkeypatch.setenv("AE_PRESS_LOG_FILE", str(path))
    return path


@pytest.fixture
def state_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "secrets.json"
    monkeypatch.setenv(secret_request.STATE_FILE_ENV, str(path))
    return path


async def _chat(client: httpx.AsyncClient, **kwargs: Any) -> str:
    return (await create_test_session(client, title="Keys", **kwargs))["id"]


async def _ask(client: httpx.AsyncClient, sid: str, name: str = "example-api-key", **kw: Any):
    return await client.post(
        f"/v1/ae/sessions/{sid}/secret-requests", json={"name": name, "reason": "Needed."}, **kw
    )


async def _save(
    client: httpx.AsyncClient,
    rid: str,
    value: str = CANARY,
    name: str = "example-api-key",
    headers: dict[str, str] | None = None,
    **extra: Any,
) -> httpx.Response:
    return await client.post(
        f"/v1/ae/secret-requests/{rid}/save",
        json={"name": name, "value": value, **extra},
        headers=BROWSER if headers is None else headers,
    )


async def _rows(client: httpx.AsyncClient, sid: str, **kw: Any) -> list[dict[str, Any]]:
    return (await client.get(f"/v1/ae/sessions/{sid}/secret-requests", **kw)).json()["requests"]


async def _filed(client: httpx.AsyncClient) -> tuple[str, str]:
    sid = await _chat(client)
    got = await _ask(client, sid)
    assert got.status_code == 200, got.text
    return sid, got.json()["id"]


def _clean(*texts: str) -> None:
    for text in texts:
        assert CANARY not in text


# ── rules and the host service ───────────────────────────────────────────

REFUSED_VALUES = [
    ("-----" + "BEGIN PRIVATE KEY----- abc", "private key"),
    ("ghp_abcdefghij", "GitHub token"),
    ("gho_abcdefghij", "GitHub token"),
    ("ghu_abcdefghij", "GitHub token"),
    ("ghs_abcdefghij", "GitHub token"),
    ("ghr_abcdefghij", "GitHub token"),
    ("github_pat_abcdefghij", "GitHub token"),
    ("sk-ant-admin01-abcdefghij", "Anthropic admin key"),
    ("first line\nsecond line", "line break"),
    ("tab\there-and-more", "control character"),
    ("zero\u200bwidth-char", "control character"),
    ("lone\ud800surrogate", "control character"),
    ("sh0rt!!", "shorter"),
    ("x" * 4097, "longer"),
]


@pytest.mark.parametrize(("value", "words"), REFUSED_VALUES)
def test_refused_values_on_the_host(value: str, words: str, az: Az) -> None:
    with pytest.raises(secret_rules.Refused, match=words) as caught:
        secret_rules.clean_value(value)
    assert value not in str(caught.value)
    got = bridge.handle("/store", {"name": "a-key", "value": value, "expect_version": None})
    assert got == {"error": "invalid"}
    assert az.calls() == []


@pytest.mark.parametrize(
    "name",
    [
        "ab",
        "Upper-Case",
        "has space",
        "under_score",
        "a" * 128,
        "admin-pass-request-key",
        "some-approver-token",
        "ae-cosign-key",
        "my-signing-key-2",
        "key\n",
    ],
)
def test_refused_names_on_the_host(name: str, az: Az) -> None:
    assert bridge.handle("/check", {"name": name}) == {"error": "invalid"}
    assert az.calls() == []


def test_stored_bytes_are_the_typed_ones_and_reach_az_by_descriptor(
    az: Az, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    typed = f"  {CANARY} é 'quoted' $HOME %x  \n"
    got = bridge.handle("/store", {"name": "a-key", "value": typed, "expect_version": None})
    assert got == {"ok": True}
    assert az.stored("a-key") == [typed.strip().encode()]
    seen = bridge.handle("/check", {"name": "a-key"})
    assert (seen["exists"], seen["updated_at"]) == (True, "2026-12-16T10:00:00+00:00")
    assert az.verbs() == ["list-versions", "set", "list-versions"]  # never show or download
    [_, write, _] = az.calls()
    assert write["argv"][write["argv"].index("--file") + 1].startswith("/proc/self/fd/")
    assert write["argv"][write["argv"].index("--query") + 1] == "id"
    assert write["argv"][write["argv"].index("--vault-name") + 1] == "kv-example-box"
    _clean(json.dumps(az.calls()), caplog.text)


@pytest.mark.parametrize(
    ("verb", "said", "code"),
    [
        ("set", "(Forbidden)", "refused"),
        ("set", "(Conflict) ObjectIsDeletedButRecoverable", "soft_deleted"),
        ("set", "value is too long", "too_long"),
        # A write that failed for a reason not known to come before it may have landed.
        ("set", "Connection reset", "timeout"),
        ("set", "sleep", "timeout"),
        ("list-versions", "Connection reset", "not_reachable"),
        ("list-versions", "sleep", "not_reachable"),
        ("list-versions", "Please run 'az login'", "refused"),
    ],
)
def test_az_failures_become_fixed_codes(
    verb: str, said: str, code: str, az: Az, caplog, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(bridge, "READ_TIMEOUT_S", 1.0)
    monkeypatch.setattr(bridge, "WRITE_TIMEOUT_S", 1.0)
    az.mode(**{verb: said})
    got = bridge.handle("/store", {"name": "a-key", "value": CANARY, "expect_version": None})
    assert got == {"error": code}
    assert az.verbs().count("set") <= 1
    _clean(caplog.text)


def test_no_vault_name_writes_nothing(az: Az, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(bridge.VAULT_ENV)
    got = bridge.handle("/store", {"name": "a-key", "value": CANARY, "vault": "kv-other"})
    assert got == {"error": "not_reachable"} and az.calls() == []


def test_az_that_does_not_start_wrote_nothing(az: Az, monkeypatch: pytest.MonkeyPatch) -> None:
    real = bridge.subprocess.Popen

    def popen(argv: list[str], **kwargs: Any) -> Any:
        if "set" in argv:
            raise FileNotFoundError(argv[0])
        return real(argv, **kwargs)

    monkeypatch.setattr(bridge.subprocess, "Popen", popen)
    got = bridge.handle("/store", {"name": "a-key", "value": CANARY, "expect_version": None})
    assert got == {"error": "not_reachable"}


def test_az_never_logs_to_a_file_whatever_it_inherits(
    az: Az, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AZURE_LOGGING_ENABLE_LOG_FILE", "true")
    monkeypatch.setenv("AZURE_CORE_COLLECT_TELEMETRY", "true")
    bridge.handle("/store", {"name": "a-key", "value": CANARY, "expect_version": None})
    assert az.verbs() == ["list-versions", "set"]
    for call in az.calls():
        assert call["env"]["AZURE_LOGGING_ENABLE_LOG_FILE"] == "false"
        assert call["env"]["AZURE_CORE_COLLECT_TELEMETRY"] == "false"


# The installed CLI's own logging set-up and request logging policy: no command, no network.
REAL_AZ_LOGGING = """
import sys
from types import SimpleNamespace as N
from azure.cli.core import get_default_cli
from azure.cli.core.sdk.policies import SafeNetworkTraceLoggingPolicy
get_default_cli().logging.configure([])
http = N(url="https://v.example", method="PUT", headers={}, body=sys.argv[1])
SafeNetworkTraceLoggingPolicy().on_request(N(http_request=http, context=type(
    "C", (dict,), {"options": {}})()))
"""


@pytest.mark.parametrize("forced", [False, True])
def test_the_real_az_logging_policy_writes_no_value(tmp_path: Path, forced: bool) -> None:
    az = shutil.which("az")
    if az is None:
        pytest.skip("no Azure CLI here")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "AZURE_CONFIG_DIR": str(tmp_path / "azure"),
        "AZURE_LOGGING_ENABLE_LOG_FILE": "true",
        **(bridge.AZ_FORCED if forced else {}),
    }
    # ``az`` may be a shell wrapper, so ask it which Python it runs. The dead proxy
    # keeps its look for a newer version off the network.
    said = subprocess.run(
        [az, "--version"],
        env={**env, "HTTPS_PROXY": "http://127.0.0.1:9"},
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout
    named = re.search(r"Python location '(.+)'", said)
    assert named and Path(named[1]).exists(), f"az --version named no Python:\n{said}"
    python = named[1]
    subprocess.run(
        [python, "-c", REAL_AZ_LOGGING, CANARY], env=env, check=True, capture_output=True
    )
    logs = [p for p in tmp_path.rglob("*") if p.is_file() and CANARY in p.read_text("utf-8")]
    assert bool(logs) is not forced  # the first case shows that the hole is real


def test_a_second_version_in_the_same_second_counts_as_changed(az: Az) -> None:
    at = "2026-12-16T10:00:00+00:00"

    def hold(*versions: str) -> None:
        rows = [{"v": v, "at": at, "hex": ""} for v in versions]
        (az.home / "vault.json").write_text(json.dumps({"a-key": rows}))

    hold("ver5")
    before = bridge.handle("/check", {"name": "a-key"})["version"]
    for added in (["ver5", "ver1"], ["ver1", "ver5"], ["ver5", "ver9"]):
        hold(*added)
        body = {"name": "a-key", "value": CANARY, "expect_version": before}
        got = bridge.handle("/store", body)
        assert got["error"] == "changed"
        assert got["seen"] == bridge.handle("/check", {"name": "a-key"})
    assert "set" not in az.verbs()


def test_the_list_order_does_not_change_the_version(az: Az) -> None:
    rows = [{"v": f"ver{n}", "at": f"2026-12-16T10:00:0{n}+00:00", "hex": ""} for n in range(3)]
    seen = []
    for order in (rows, rows[::-1]):
        (az.home / "vault.json").write_text(json.dumps({"a-key": order}))
        seen.append(bridge.handle("/check", {"name": "a-key"}))
    assert seen[0] == seen[1] and seen[0]["updated_at"] == "2026-12-16T10:00:02+00:00"


def test_a_store_that_waits_too_long_says_nothing_was_written(
    az: Az, monkeypatch: pytest.MonkeyPatch
) -> None:
    worst = bridge.QUEUE_TIMEOUT_S + bridge.READ_TIMEOUT_S + bridge.WRITE_TIMEOUT_S
    assert worst + 10 <= secret_request.STORE_TIMEOUT_S  # the server never gives up first
    monkeypatch.setattr(bridge, "QUEUE_TIMEOUT_S", 0.05)
    body = {"name": "a-key", "value": CANARY, "expect_version": None}
    with bridge._store_lock:
        assert bridge.handle("/store", body) == {"error": "not_reachable"}
    assert az.calls() == []
    assert bridge.handle("/store", body) == {"ok": True}  # the lock is not left held


# ── the routes ───────────────────────────────────────────────────────────


async def test_off_without_the_socket(client: httpx.AsyncClient) -> None:
    sid = await _chat(client)
    got = await _ask(client, sid)
    assert got.status_code == 503
    assert got.json()["error"]["message"] == "Secret requests are not set up"
    listed = await client.get(f"/v1/ae/sessions/{sid}/secret-requests")
    assert listed.json() == {"on": False, "requests": []}
    counts = (await client.get("/v1/ae/cards/waiting")).json()["counts"]
    assert counts["secret"] == 0
    assert any(entry[0] is secret_request.lifespan_router for entry in DEBUG_ROUTERS)


async def test_ask_list_save(
    client: httpx.AsyncClient,
    host: Az,
    press_log: Path,
    state_file: Path,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG)
    sid, rid = await _filed(client)
    again = await _ask(client, sid)
    assert again.json() == {
        "id": rid,
        "name": "example-api-key",
        "state": "open",
        "replaces": None,
        "already_filed": True,
    }
    [row] = await _rows(client, sid)
    assert set(row) == {
        "id", "name", "reason", "state", "replaces", "asked_at", "ended_at", "error"
    }  # fmt: skip
    waits = (await client.get("/v1/ae/cards/waiting")).json()
    [item] = waits["items"]
    assert (item["kind"], item["id"], item["text"]) == (
        "secret",
        f"secret:{rid}",
        "Paste example-api-key",
    )
    assert waits["counts"]["secret"] == 1 and "secret" in waiting.COUNTED_KINDS
    assert router_module._markers(item) == []

    got = await _save(client, rid, value=f" {CANARY}\n")
    assert got.status_code == 200, got.text
    assert got.json()["state"] == "stored"
    assert host.stored("example-api-key") == [CANARY.encode()]
    await asyncio.gather(*router_module._PRESS_TASKS)
    [press] = [json.loads(x) for x in press_log.read_text().splitlines()]
    assert (press["route"], press["secret"], press["outcome"]) == (
        "secret_save",
        "example-api-key",
        "done",
    )
    assert (await _rows(client, sid))[0]["state"] == "stored"
    out, err = capfd.readouterr()
    _clean(got.text, caplog.text, state_file.read_text(), press_log.read_text(), out, err)
    _clean(json.dumps(host.calls()), json.dumps(await _rows(client, sid)))


@pytest.mark.parametrize(
    ("verb", "said", "status", "code", "state"),
    [
        ("set", "(Forbidden)", 502, "refused", "open"),
        ("set", "ObjectIsDeletedButRecoverable", 409, "soft_deleted", "open"),
        ("set", "value is too long", 422, "too_long", "open"),
        ("set", "Connection reset", 504, "unknown", "unknown"),
        ("list-versions", "Connection reset", 503, "not_reachable", "open"),
        ("set", "sleep", 504, "unknown", "unknown"),
    ],
)
async def test_a_failed_save_never_shows_the_value(
    client: httpx.AsyncClient,
    host: Az,
    press_log: Path,
    state_file: Path,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    verb: str,
    said: str,
    status: int,
    code: str,
    state: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    sid, rid = await _filed(client)
    monkeypatch.setattr(bridge, "WRITE_TIMEOUT_S", 1.0)
    host.mode(**{verb: said})
    got = await _save(client, rid)
    assert (got.status_code, got.json()["error"]["code"]) == (status, code), got.text
    [row] = await _rows(client, sid)
    assert row["state"] == state and row["error"]
    if state == "unknown":
        assert row["error"] == secret_request.NOT_SURE
        assert (await _save(client, rid)).status_code == 409
        assert host.verbs().count("set") == 1  # never retried
    await asyncio.gather(*router_module._PRESS_TASKS)
    out, err = capfd.readouterr()
    _clean(got.text, caplog.text, state_file.read_text(), press_log.read_text(), out, err)
    _clean(json.dumps(host.calls()), json.dumps(row))


async def test_a_dropped_connection_after_sending_is_unknown(
    client: httpx.AsyncClient,
    host: Az,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.DEBUG)
    sid, rid = await _filed(client)

    def drop(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadError(f"broke while sending {request.content!r}", request=request)

    monkeypatch.setattr(secret_request, "_transport", httpx.MockTransport(drop))
    got = await _save(client, rid)
    assert got.status_code == 504
    assert (await _rows(client, sid))[0]["state"] == "unknown"
    _clean(got.text, caplog.text)


@pytest.mark.parametrize(
    ("raw", "status"),
    [
        (f'{{"name": "example-api-key", "value": "{CANARY}', 400),
        (f'["{CANARY}"]', 400),
        (f'{{"name": "example-api-key", "value": ["{CANARY}"]}}', 400),
        (f'{{"name": "example-api-key", "value": "{CANARY}", "{CANARY}": 1}}', 400),
        (f'{{"name": "example-api-key", "value": "{CANARY}{"x" * 66000}"}}', 413),
        ("[" * 8000, 400),
        (f'{{"name": "{CANARY}", "value": "{CANARY}"}}', 409),
    ],
)
async def test_a_bad_body_is_not_echoed(
    client: httpx.AsyncClient,
    host: Az,
    state_file: Path,
    caplog: pytest.LogCaptureFixture,
    raw: str,
    status: int,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, rid = await _filed(client)
    got = await client.post(
        f"/v1/ae/secret-requests/{rid}/save",
        content=raw.encode(),
        headers={**BROWSER, "Content-Type": "application/json"},
    )
    assert got.status_code == status, got.text
    assert "set" not in host.verbs()
    _clean(got.text, caplog.text, state_file.read_text())


@pytest.mark.parametrize(("value", "words"), REFUSED_VALUES)
async def test_refused_values_on_the_server(
    client: httpx.AsyncClient, host: Az, state_file: Path, value: str, words: str
) -> None:
    sid, rid = await _filed(client)
    got = await client.post(
        f"/v1/ae/secret-requests/{rid}/save",
        content=json.dumps({"name": "example-api-key", "value": value}).encode(),
        headers={**BROWSER, "Content-Type": "application/json"},
    )
    assert (got.status_code, got.json()["error"]["code"]) == (422, "value_refused")
    assert words in got.json()["error"]["message"] and value not in got.text
    [row] = await _rows(client, sid)
    assert row["state"] == "open" and words in row["error"]
    assert "set" not in host.verbs() and value not in state_file.read_text()


@pytest.mark.parametrize("name", ["admin-pass-x", "some-approver-token", "x-signing-key"])
async def test_refused_names_on_the_server(client: httpx.AsyncClient, host: Az, name: str) -> None:
    got = await _ask(client, await _chat(client), name)
    assert got.status_code == 422 and host.calls() == []


@pytest.mark.parametrize(
    "headers",
    [
        {**BROWSER, "Authorization": "Bearer agent-token"},
        {},
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
async def test_an_agent_cannot_save_or_decline(
    client: httpx.AsyncClient, host: Az, headers: dict[str, str]
) -> None:
    sid, rid = await _filed(client)
    assert (await _save(client, rid, headers=headers)).status_code == 403
    declined = await client.post(f"/v1/ae/secret-requests/{rid}/decline", headers=headers)
    assert declined.status_code == 403
    assert "set" not in host.verbs()
    assert (await _rows(client, sid))[0]["state"] == "open"


async def test_a_header_sign_in_with_no_cookie_check_cannot_save(
    client: httpx.AsyncClient, host: Az, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, rid = await _filed(client)

    async def unchecked(request: Request, user: Any) -> tuple[str | None, bool]:
        return None, False

    monkeypatch.setattr(router_module, "browser_problem", unchecked)
    assert (await _save(client, rid)).status_code == 403
    assert "set" not in host.verbs()


async def test_another_signed_in_user_is_refused(
    ae_permissions: set[str], client: httpx.AsyncClient, host: Az
) -> None:
    client.headers.update(OWNER)
    # Admins, so that the owner checks alone refuse them.
    ae_permissions.add("other@example.com")
    sid = await _chat(client)
    permissions = router_module._permission_store()
    for user in ("owner@example.com", "other@example.com"):
        permissions.ensure_user(user)
    permissions.grant("owner@example.com", sid, 4)
    permissions.grant("other@example.com", sid, 3)  # a manage share is not the owner grant
    rid = (await _ask(client, sid)).json()["id"]
    them = {**BROWSER, **OTHER}
    assert (await _save(client, rid, headers=them)).status_code == 404
    assert (
        await client.post(f"/v1/ae/secret-requests/{rid}/decline", headers=them)
    ).status_code == 404
    listed = await client.get(f"/v1/ae/sessions/{sid}/secret-requests", headers=OTHER)
    assert listed.status_code == 404
    assert (await _ask(client, sid, headers=OTHER)).status_code in (403, 404)
    waits = await client.get("/v1/ae/cards/waiting", headers=OTHER)
    assert waits.json()["counts"]["secret"] == 0
    assert "set" not in host.verbs()
    assert (await _save(client, rid, headers={**BROWSER, **OWNER})).status_code == 200


async def test_only_an_admin_asks_sees_and_answers(
    ae_permissions: set[str], client: httpx.AsyncClient, host: Az
) -> None:
    client.headers.update(OTHER)  # in their own chat, as its owner
    sid = await _chat(client)
    permissions = router_module._permission_store()
    permissions.ensure_user("other@example.com")
    permissions.grant("other@example.com", sid, 4)
    refused = await _ask(client, sid)
    assert (refused.status_code, refused.json()["error"]["code"]) == (403, "admin_only")
    assert host.calls() == []  # so they cannot learn whether a name exists

    async def seen() -> tuple[Any, int]:
        listed = await client.get(f"/v1/ae/sessions/{sid}/secret-requests")
        waits = await client.get("/v1/ae/cards/waiting")
        return listed.json(), waits.json()["counts"]["secret"]

    # An admin's agent (a bearer token, no browser) asks; then the admin role is taken away.
    ae_permissions.add("other@example.com")
    router_module.shared_accounts_routes.reset_admin_cache()
    asked = await _ask(client, sid, headers={"Authorization": "Bearer agent-token"})
    assert asked.status_code == 200, asked.text
    rid = asked.json()["id"]
    listed, count = await seen()
    assert [r["id"] for r in listed["requests"]] == [rid] and count == 1
    ae_permissions.discard("other@example.com")
    router_module.shared_accounts_routes.reset_admin_cache()
    assert await seen() == ({"on": False, "requests": []}, 0)
    # A body that cannot be read would answer 400 if the body came first.
    for act in ("save", "decline"):
        got = await client.post(
            f"/v1/ae/secret-requests/{rid}/{act}", content=b"{", headers={
                **BROWSER, "Content-Type": "application/json"}
        )  # fmt: skip
        assert (got.status_code, got.json()["error"]["code"]) == (403, "admin_only")
    assert (await _save(client, rid)).status_code == 403
    assert host.verbs() == ["list-versions"]  # the admin's own ask, and nothing since
    assert secret_request.find(secret_request.shared_state(), rid, time.time())["state"] == "open"


async def test_when_the_admin_check_fails_nothing_is_asked_or_written(
    ae_permissions: set[str],
    client: httpx.AsyncClient,
    host: Az,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.headers.update(OWNER)
    sid = await _chat(client)
    permissions = router_module._permission_store()
    permissions.ensure_user("owner@example.com")
    permissions.grant("owner@example.com", sid, 4)
    rid = (await _ask(client, sid)).json()["id"]

    async def unknown(_request: Any, _user: str | None) -> None:
        return None

    router_module.shared_accounts_routes.reset_admin_cache()
    monkeypatch.setattr(router_module.shared_accounts_routes, "admin_probe", unknown)
    assert (await _ask(client, sid, "another-key")).status_code == 503
    assert (await _save(client, rid)).status_code == 503
    # Not "off": the card of a real admin must not go away for a hiccup.
    assert (await client.get(f"/v1/ae/sessions/{sid}/secret-requests")).status_code == 503
    assert host.verbs() == ["list-versions"]


async def test_the_longest_legal_value_is_stored(client: httpx.AsyncClient, host: Az) -> None:
    _, rid = await _filed(client)
    value = "\U0001f600" * secret_rules.VALUE_MAX
    raw = json.dumps({"name": "example-api-key", "value": value}).encode()  # 12 bytes for each
    assert len(raw) > 12 * secret_rules.VALUE_MAX
    got = await client.post(
        f"/v1/ae/secret-requests/{rid}/save",
        content=raw,
        headers={**BROWSER, "Content-Type": "application/json"},
    )
    assert got.status_code == 200, got.text
    assert host.stored("example-api-key") == [value.encode()]
    assert len(raw) + 200 <= bridge.MAX_BODY  # however the server's client escapes it


async def test_twenty_newer_finished_requests_do_not_hide_an_open_one(
    client: httpx.AsyncClient, host: Az
) -> None:
    sid, rid = await _filed(client)
    state, now = secret_request.shared_state(), time.time()
    seen = {"exists": False, "updated_at": None, "version": None}
    ended = []
    for n in range(25):
        rec = secret_request.add(
            state, session_id=sid, owner=None, name=f"key-{n}", reason="r", seen=seen, now=now + n
        )
        secret_request.move(state, rec["id"], "open", "declined", now + n)
        ended.insert(0, rec["id"])
    want = [*ended[:19], rid]
    assert [r["id"] for r in await _rows(client, sid)] == want
    secret_request.move(state, rid, "open", "saving", now)
    assert [r["id"] for r in await _rows(client, sid)] == want


async def test_the_name_must_match_and_a_replace_needs_the_confirm(
    client: httpx.AsyncClient, host: Az
) -> None:
    bridge.handle("/store", {"name": "example-api-key", "value": "older-value"})
    sid, rid = await _filed(client)
    [row] = await _rows(client, sid)
    assert row["replaces"] == {"updated_at": 1797415200.0}  # 2026-12-16T10:00:00Z
    wrong = await _save(client, rid, name="other-api-key", confirm_replace=True)
    assert (wrong.status_code, wrong.json()["error"]["code"]) == (409, "name_mismatch")
    for unsure in ({}, {"confirm_replace": False}, {"confirm_replace": "true"}):
        got = await _save(client, rid, **unsure)
        assert got.json()["error"]["code"] == "confirm_replace"
    assert len(host.stored("example-api-key")) == 1
    assert (await _save(client, rid, confirm_replace=True)).status_code == 200
    assert host.stored("example-api-key")[1] == CANARY.encode()


async def test_a_version_changed_since_the_ask_writes_nothing(
    client: httpx.AsyncClient, host: Az
) -> None:
    sid, rid = await _filed(client)
    bridge.handle("/store", {"name": "example-api-key", "value": "someone-elses"})
    got = await _save(client, rid)
    assert (got.status_code, got.json()["error"]["code"]) == (409, "changed")
    assert host.stored("example-api-key") == [b"someone-elses"]
    [row] = await _rows(client, sid)
    assert row["state"] == "open" and row["replaces"]  # now says what it would replace
    assert (await _save(client, rid)).json()["error"]["code"] == "confirm_replace"
    assert (await _save(client, rid, confirm_replace=True)).status_code == 200


async def test_a_save_after_changed_works_when_the_host_fails_in_between(
    client: httpx.AsyncClient, host: Az, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal itself carries what is in the vault now: no second read that can fail."""
    sid, rid = await _filed(client)
    bridge.handle("/store", {"name": "example-api-key", "value": "someone-elses"})
    real, failed = secret_request.check, []

    async def fails_once(name: str) -> dict[str, Any]:
        if not failed:
            failed.append(name)
            raise secret_request.HostError("not_reachable")
        return await real(name)

    monkeypatch.setattr(secret_request, "check", fails_once)
    assert (await _save(client, rid)).json()["error"]["code"] == "changed"
    [row] = await _rows(client, sid)
    assert row["replaces"] == {"updated_at": 1797415200.0}
    # The owner still confirms, and a further change is still caught.
    assert (await _save(client, rid)).json()["error"]["code"] == "confirm_replace"
    now = bridge.handle("/check", {"name": "example-api-key"})["version"]
    bridge.handle(
        "/store", {"name": "example-api-key", "value": "third-one", "expect_version": now}
    )
    assert (await _save(client, rid, confirm_replace=True)).json()["error"]["code"] == "changed"
    assert (await _save(client, rid, confirm_replace=True)).status_code == 200
    assert host.stored("example-api-key") == [b"someone-elses", b"third-one", CANARY.encode()]


@pytest.mark.parametrize("text", [None, "", "soon", 5, "2026-12-16T10:00:00", "9" * 40])
def test_a_bad_vault_date_is_null(text: Any) -> None:
    rec = {
        "id": "x", "name": "a-key", "reason": "", "state": "open", "exists": True, "asked_at": 1.0,
        "updated_at": text,
    }  # fmt: skip
    assert secret_request.public(rec)["replaces"] == {"updated_at": None}


async def test_a_double_tap_stores_once(client: httpx.AsyncClient, host: Az) -> None:
    _, rid = await _filed(client)
    host.mode(set="slow")
    first, second = await asyncio.gather(_save(client, rid), _save(client, rid))
    assert sorted((first.status_code, second.status_code)) == [200, 409]
    assert host.verbs().count("set") == 1


async def test_at_most_three_open_and_decline_frees_one(
    client: httpx.AsyncClient, host: Az
) -> None:
    sid = await _chat(client)
    ids = [(await _ask(client, sid, f"key-{n}")).json()["id"] for n in range(3)]
    assert (await _ask(client, sid, "key-3")).status_code == 409
    got = await client.post(f"/v1/ae/secret-requests/{ids[0]}/decline", headers=BROWSER)
    assert got.json()["state"] == "declined"
    assert (await _ask(client, sid, "key-3")).status_code == 200


async def test_ends_are_told_once_and_restart_and_age_end_requests(
    client: httpx.AsyncClient, host: Az, state_file: Path
) -> None:
    sid = await _chat(client)
    ids = [(await _ask(client, sid, f"key-{n}")).json()["id"] for n in range(2)]
    state = secret_request.shared_state()
    now = time.time()
    secret_request.move(state, ids[0], "open", "saving", now)
    secret_request.recover(state, now)  # the restart
    assert secret_request.find(state, ids[0], now)["state"] == "unknown"
    later = now + secret_request.LIFE_S + 1
    assert secret_request.find(state, ids[1], later)["state"] == "expired"
    posted: list[tuple[str, str]] = []

    async def post(session_id: str, text: str) -> tuple[int, str]:
        posted.append((session_id, text))
        return 202, "{}"

    loop = secret_request.SecretLoop(
        route=lambda rec: (rec["session_id"], None), post=post, clock=lambda: later
    )
    await loop.tick()
    await loop.tick()
    assert [s for s, _ in posted] == [sid, sid]
    for _, text in posted:
        assert text.startswith("Secret request result (") and "\n" not in text
        assert continuation.is_system_continuation(text) and continuation.is_whole_note(text)
    assert {t.split("): ")[1].split(".")[0] for _, t in posted} == {"unknown", "expired"}


def test_recover_runs_at_startup(state_file: Path) -> None:
    state = secret_request.shared_state()
    seen = {"exists": False, "updated_at": None, "version": None}
    rec = secret_request.add(
        state, session_id="c", owner=None, name="a-key", reason="r", seen=seen, now=time.time()
    )
    secret_request.move(state, rec["id"], "open", "saving", time.time())

    async def start_and_stop() -> None:
        async with secret_request.lifespan(None):  # type: ignore[arg-type]
            pass

    asyncio.run(start_and_stop())
    assert secret_request.find(state, rec["id"], time.time())["state"] == "unknown"
