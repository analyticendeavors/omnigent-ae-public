"""Access requests (2026-12-24): the real routes against a fake broker transport. ``KEY`` stands
for the box key; it may go to the broker and nowhere else."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import Request
from tests.server.helpers import create_test_session

from ae_omni_policies import access_broker, access_request, auth, continuation
from ae_omni_policies import router as router_module
from ae_omni_policies.router import DEBUG_ROUTERS

KEY = "canary-box-key-never-anywhere"
BROWSER = {"Sec-Fetch-Site": "same-origin"}
OWNER = {"X-Forwarded-Email": "owner@example.com"}
OTHER = {"X-Forwarded-Email": "other@example.com"}
LISTS = {
    "version": 1,
    "app": "example-app",
    "app_label": "the website app",
    "source_label": "main vault",
    "target_label": "the website's vault",
    "secrets": ["example-api-key", "other-key", "third-key", "fourth-key"],
    "limits": [
        {
            "setting": "EXAMPLE_LIMIT",
            "label": "Bookings a day",
            "min": 100,
            "max": 1000,
            "default": 200,
        }
    ],
    "window": {"minutes": 60, "restarts": 5, "gap_s": 120},
    "caps": {"jobs": 10, "restarts": 10},
}


class Broker:
    """A fake broker. ``fail`` maps ``"METHOD path-tail"`` to an error code, or ``"drop"`` (the
    request arrives and the answer is lost)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.runs: dict[str, dict[str, Any]] = {}
        self.windows: dict[str, dict[str, Any]] = {}
        self.fail: dict[str, str] = {}
        self.log: list[dict[str, Any]] = []

    def posts(self, path: str) -> list[Any]:
        return [b for m, p, b in self.calls if m == "POST" and p == path]

    def run_record(self, run_id: str, job: str) -> dict[str, Any]:
        steps = {"store_key": ["stored", "reloaded", "restarted"]}.get(job, ["changed_setting"])
        return {"run_id": run_id, "job": job, "state": "done", "code": None, "steps": steps}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {KEY}"
        method, path = request.method, request.url.path
        body = json.loads(request.content) if request.content else None
        self.calls.append((method, path, body))
        fail = self.fail.get(f"{method} {path.rsplit('/', 1)[-1]}")
        if fail and fail != "drop":
            return httpx.Response(409, json={"error": fail})
        answer = self.answer(method, path, body)
        if fail == "drop":
            raise httpx.ReadTimeout("lost", request=request)
        if answer is None:
            return httpx.Response(404, json={"error": "not_found"})
        return httpx.Response(200, json=answer)

    def answer(self, method: str, path: str, body: Any) -> Any:
        parts = path.split("/")[2:]
        if path == "/v1/lists":
            return LISTS
        if path == "/v1/check":
            seen = {
                "store_key": {"source_version": "a" * 32, "source_updated_at": 100},
                "set_limit": {"value": "200"},
                "restart": {},
            }[body["job"]]
            return {"ok": True, "seen": seen}
        if path == "/v1/run":
            run = self.run_record(body["run_id"], body["job"])
            return self.runs.setdefault(body["run_id"], run)
        if parts[0] == "runs":
            return self.runs.get(parts[1])
        if path == "/v1/log":
            return {"rows": self.log, "more": False}
        if path == "/v1/windows":
            now = time.time()
            return self.windows.setdefault(
                body["window_id"],
                {
                    "window_id": body["window_id"],
                    "state": "open",
                    "opened_at": now,
                    "expires_at": now + 3600,
                    "ended_at": None,
                    "ended_by": None,
                    "restarts": 0,
                },
            )
        window = self.windows.get(parts[1])
        if window is None:
            return None
        if parts[-1] == "close":
            window.update(state="ended", ended_at=time.time(), ended_by="closed")
        if parts[-1] == "restart":
            window["restarts"] += 1
            run = self.runs.setdefault(body["run_id"], self.run_record(body["run_id"], "restart"))
            return {"run": run, "window": window}
        return window


@pytest.fixture
def broker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Broker:
    monkeypatch.setenv(access_broker.URL_ENV, "https://broker.example.com")
    monkeypatch.setenv(access_broker.KEY_ENV, KEY)
    monkeypatch.setenv(access_request.STATE_FILE_ENV, str(tmp_path / "access.json"))
    monkeypatch.setenv("AE_PRESS_LOG_FILE", str(tmp_path / "press.jsonl"))
    fake = Broker()
    access_request.reset(httpx.MockTransport(fake))
    yield fake
    access_request.reset()


@pytest.fixture(autouse=True)
def _browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """As test_secret_request: the real bearer and Sec-Fetch refusals, the cookie counts."""
    real = auth.browser_problem

    async def checked(request: Request, user: Any) -> tuple[str | None, bool]:
        why, _ = await real(request, user)
        if request.headers.get("authorization") is None and why is not None:
            why = None if request.headers.get("sec-fetch-site") == "same-origin" else why
        return why, why is None

    monkeypatch.setattr(auth, "browser_problem", checked)
    monkeypatch.setattr(router_module, "browser_problem", checked)


STORE = {"job": "store_key", "secret": "example-api-key"}
LIMIT = {"job": "set_limit", "setting": "EXAMPLE_LIMIT", "value": 300}
RESTART = {"job": "restart"}


async def _chat(client: httpx.AsyncClient) -> str:
    return (await create_test_session(client, title="Access"))["id"]


async def _ask(client: httpx.AsyncClient, sid: str, job: dict[str, Any] = STORE, **kw: Any):
    return await client.post(
        f"/v1/ae/sessions/{sid}/access-requests", json={**job, "reason": "Needed."}, **kw
    )


async def _filed(client: httpx.AsyncClient, job: dict[str, Any] = STORE) -> tuple[str, str]:
    sid = await _chat(client)
    got = await _ask(client, sid, job)
    assert got.status_code == 200, got.text
    return sid, got.json()["id"]


async def _press(
    client: httpx.AsyncClient, rid: str, act: str = "approve", headers: Any = BROWSER
) -> httpx.Response:
    return await client.post(f"/v1/ae/access-requests/{rid}/{act}", json={}, headers=headers)


async def _row(client: httpx.AsyncClient, sid: str) -> dict[str, Any]:
    return (await client.get(f"/v1/ae/sessions/{sid}/access-requests")).json()["requests"][0]


def _loop(posted: list[str], clock: Any = time.time) -> access_request.AccessLoop:
    async def post(_session_id: str, text: str) -> tuple[int, str]:
        posted.append(text)
        return 202, "{}"

    return access_request.AccessLoop(
        route=lambda rec: (rec["session_id"], None), post=post, clock=clock
    )


async def test_off_without_config(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(access_broker.URL_ENV, raising=False)
    monkeypatch.delenv(access_broker.KEY_ENV, raising=False)
    sid = await _chat(client)
    got = await _ask(client, sid)
    assert (got.status_code, got.json()["error"]["message"]) == (
        503,
        "Access requests are not set up",
    )
    listed = await client.get(f"/v1/ae/sessions/{sid}/access-requests")
    assert listed.json() == {"on": False, "requests": []}
    assert any(entry[0] is access_request.lifespan_router for entry in DEBUG_ROUTERS)


@pytest.mark.parametrize(
    "url", ["http://b.example.com", "https://b.example.com/x", "https://u@b.example.com", "b"]
)
def test_only_an_https_origin_turns_it_on(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(access_broker.URL_ENV, url)
    monkeypatch.setenv(access_broker.KEY_ENV, KEY)
    assert not access_broker.is_on()


async def test_a_yes_runs_the_job_once(
    client: httpx.AsyncClient, broker: Broker, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    sid, rid = await _filed(client)
    assert (await _ask(client, sid)).json()["already_filed"] is True
    row = await _row(client, sid)
    assert (row["state"], row["source_updated_at"], row["target_label"]) == (
        "open",
        100,
        "the website's vault",
    )
    waits = (await client.get("/v1/ae/cards/waiting")).json()
    assert waits["counts"]["access"] == 1
    first, second = await asyncio.gather(_press(client, rid), _press(client, rid))
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert (await _row(client, sid))["state"] == "done"
    [run] = broker.posts("/v1/run")
    assert run["expect"] == {"source_version": "a" * 32, "source_updated_at": 100}
    assert len({run["run_id"], run["card_id"]}) == 2
    posted: list[str] = []
    loop = _loop(posted)
    await loop.tick()
    await loop.tick()
    [text] = posted
    assert "not yet proven: test the feature" in text and "\n" not in text
    assert continuation.is_system_continuation(text) and continuation.is_whole_note(text)
    assert KEY not in caplog.text + first.text + second.text + text


@pytest.mark.parametrize("fail", [{"POST run": "drop"}, {"POST run": "drop", "GET": "x"}])
async def test_a_lost_answer_is_looked_up_never_sent_again(
    client: httpx.AsyncClient, broker: Broker, fail: dict[str, str]
) -> None:
    broker.fail = fail
    _, rid = await _filed(client)
    assert (await _press(client, rid)).json()["state"] == "done"
    assert len(broker.posts("/v1/run")) == 1


async def test_a_restart_of_the_server_looks_the_run_up(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    sid, rid = await _filed(client)
    state = access_request.shared_state()
    rec, _ = access_request.claim(state, rid, time.time())
    broker.runs[rec["run_id"]] = broker.run_record(rec["run_id"], "store_key")
    access_request.reset(httpx.MockTransport(broker))  # a new process
    await _loop([]).tick()
    assert (await _row(client, sid))["state"] == "done"
    assert broker.posts("/v1/run") == []

    # One the broker never heard of never started: failed, and not sent now.
    sid, rid = await _filed(client)
    access_request.claim(access_request.shared_state(), rid, time.time() - 300)
    access_request.reset(httpx.MockTransport(broker))
    await _loop([]).tick()
    row = await _row(client, sid)
    assert (row["state"], row["code"]) == ("failed", "not_found")
    assert broker.posts("/v1/run") == []


@pytest.mark.parametrize(
    ("answer", "state", "words"),
    [
        ({"state": "refused", "code": "changed", "steps": []}, "failed", "It changed since"),
        (
            {"state": "partial", "code": "azure_refused", "steps": ["stored"]},
            "partial",
            "within 24 hours",
        ),
        ({"state": "refused", "code": "azure_down", "steps": []}, "failed", "Nothing was done"),
        ({"state": "refused", "code": "timeout", "steps": []}, "failed", "in time"),
        ({"state": "unknown", "code": "timeout", "steps": []}, "unknown", "Not sure"),
    ],
)
async def test_every_end_of_a_run(
    client: httpx.AsyncClient, broker: Broker, answer: dict[str, Any], state: str, words: str
) -> None:
    broker.run_record = lambda run_id, job: {"run_id": run_id, **answer}  # type: ignore[method-assign]
    _, rid = await _filed(client)
    assert (await _press(client, rid)).json()["state"] == state
    posted: list[str] = []
    await _loop(posted).tick()
    assert words in posted[0]
    assert continuation.is_whole_note(posted[0])


async def test_no_answer_in_24_hours_and_a_decline_run_nothing(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    _, rid = await _filed(client)
    declined = await _press(client, rid, "decline")
    assert declined.json()["state"] == "declined"
    assert (await _press(client, rid)).status_code == 409
    _, other = await _filed(client, LIMIT)
    posted: list[str] = []
    later = time.time() + access_request.LIFE_S + 1
    await _loop(posted, lambda: later).tick()
    state = access_request.shared_state()
    assert access_request.find(state, other, later)["state"] == "expired"
    assert any("Do not ask again" in t for t in posted)
    assert (await _press(client, other)).status_code == 409
    assert broker.posts("/v1/run") == []


async def test_what_is_not_listed_is_never_filed(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    sid = await _chat(client)
    for job, code in (
        ({"job": "store_key", "secret": "unlisted"}, "not_listed"),
        ({**LIMIT, "value": 5000}, "out_of_range"),
        ({"job": "restart", "secret": "example-api-key"}, "bad_request"),
    ):
        got = await _ask(client, sid, job)
        assert (got.status_code, got.json()["error"]["code"]) == (422, code)
    assert broker.posts("/v1/check") == []
    for name in LISTS["secrets"][:3]:
        assert (await _ask(client, sid, {"job": "store_key", "secret": name})).status_code == 200
    assert (await _ask(client, sid, RESTART)).status_code == 409


async def test_a_restart_window(client: httpx.AsyncClient, broker: Broker) -> None:
    sid, rid = await _filed(client, RESTART)
    use = f"/v1/ae/sessions/{sid}/access-window"
    assert (await client.post(f"{use}/restart")).status_code == 409
    assert (await _press(client, rid)).json()["state"] == "active"
    _, other = await _filed(client, RESTART)
    assert (await _press(client, other)).status_code == 409  # one window for the box
    posted: list[str] = []
    loop = _loop(posted)
    await loop.tick()
    assert "Call use_access" in posted[0] and continuation.is_whole_note(posted[0])
    another = await _chat(client)  # any admin's chat
    used = await client.post(f"/v1/ae/sessions/{another}/access-window/restart")
    assert (used.json()["state"], used.json()["window"]["restarts"]) == ("done", 1)
    assert (await client.post(f"{use}/end")).json()["state"] == "ended"
    assert (await _press(client, rid, "end")).status_code == 409
    await loop.tick()
    assert "1 restarts were used" in posted[-1]


async def test_an_agent_cannot_answer(client: httpx.AsyncClient, broker: Broker) -> None:
    sid, rid = await _filed(client)
    for act in ("approve", "decline", "end"):
        got = await _press(client, rid, act, {"Authorization": "Bearer agent-token"})
        assert got.status_code == 403
    assert (await _row(client, sid))["state"] == "open"
    assert broker.posts("/v1/run") == []


async def test_only_the_owning_admin(
    ae_permissions: set[str], client: httpx.AsyncClient, broker: Broker
) -> None:
    client.headers.update(OWNER)
    ae_permissions.add("other@example.com")
    sid = await _chat(client)
    permissions = router_module._permission_store()
    for user in ("owner@example.com", "other@example.com"):
        permissions.ensure_user(user)
    permissions.grant("owner@example.com", sid, 4)
    permissions.grant("other@example.com", sid, 3)
    rid = (await _ask(client, sid)).json()["id"]
    them = {**BROWSER, **OTHER}
    assert (await _press(client, rid, headers=them)).status_code == 404  # an admin, no owner
    ae_permissions.discard("other@example.com")
    router_module.shared_accounts_routes.reset_admin_cache()
    permissions.grant("other@example.com", sid, 4)
    got = await _press(client, rid, headers=them)  # an owner, no admin
    assert (got.status_code, got.json()["error"]["code"]) == (403, "admin_only")
    assert broker.posts("/v1/run") == []


async def test_an_unknown_job_in_the_log_alarms_once(broker: Broker) -> None:
    state = access_request.shared_state()
    row = {"kind": "run", "id": "f" * 32, "job": "store_key", "target": "example-api-key"}
    broker.log = [{**row, "at": 1500.0}]
    filed: list[str] = []

    async def alarm(got: Any) -> bool:
        filed.append(got["id"])
        return True

    await access_request.check_log(state, 1000.0, alarm)  # no state: start from now
    assert filed == [] and broker.calls == []
    await access_request.check_log(state, 2000.0, alarm)
    await access_request.check_log(state, 3000.0, alarm)
    assert filed == ["f" * 32]


async def test_a_503_after_the_claim_is_looked_up(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    sid, rid = await _filed(client)
    state = access_request.shared_state()
    rec = access_request.find(state, rid, time.time())
    broker.fail = {"POST run": "azure_down"}
    broker.runs[rec["run_id"]] = {"run_id": rec["run_id"], "state": "running"}
    assert (await _press(client, rid)).json()["state"] == "running"
    broker.runs[rec["run_id"]] = broker.run_record(rec["run_id"], "store_key")
    await _loop([]).tick()
    assert (await _row(client, sid))["state"] == "done"
    assert len(broker.posts("/v1/run")) == 1


async def test_the_fifth_restart_ends_the_window(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    sid, rid = await _filed(client, RESTART)
    assert (await _press(client, rid)).json()["state"] == "active"
    [window] = broker.windows.values()
    window.update(state="ended", ended_at=time.time(), ended_by="used_up", restarts=5)
    used = await client.post(f"/v1/ae/sessions/{sid}/access-window/restart")
    assert used.json()["window"]["ended_by"] == "used_up"
    assert (await _row(client, sid))["state"] == "ended"


async def test_a_404_is_not_never_started_while_the_send_may_still_land(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    sid, rid = await _filed(client)
    state = access_request.shared_state()
    access_request.claim(state, rid, time.time())
    access_request.reset(httpx.MockTransport(broker))  # the send is still on its way
    await _loop([]).tick()
    assert (await _row(client, sid))["state"] == "running"
    access_request.change(
        access_request.shared_state(), rid, "running", approved_at=time.time() - 241
    )
    await _loop([]).tick()
    assert (await _row(client, sid))["code"] == "not_found"


async def _window(client: httpx.AsyncClient) -> tuple[str, str]:
    sid, rid = await _filed(client, RESTART)
    assert (await _press(client, rid)).json()["state"] == "active"
    return sid, rid


async def _use_access(client: httpx.AsyncClient, sid: str) -> dict[str, Any]:
    return (await client.post(f"/v1/ae/sessions/{sid}/access-window/restart")).json()


async def test_a_lost_restart_late_in_the_window_is_not_given_up_at_once(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    sid, rid = await _window(client)
    state = access_request.shared_state()
    access_request.change(state, rid, "active", approved_at=time.time() - 1800)
    broker.fail = {"POST restart": "azure_down"}
    got = await _use_access(client, sid)
    assert (got["state"], got["error"]) == ("running", None)


async def test_a_restart_that_never_reached_the_broker_says_so(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    sid, _ = await _window(client)

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    access_broker.reset(httpx.MockTransport(refuse))
    got = await _use_access(client, sid)
    assert (got["state"], got["code"]) == ("failed", "not_reached")
    assert "could not be reached" in got["error"]


async def test_a_restart_cut_off_by_a_server_restart_is_told_once(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    sid, rid = await _window(client)
    posted: list[str] = []
    loop = _loop(posted)
    await loop.tick()  # the "window is open" line
    posted.clear()
    state = access_request.shared_state()
    run_id = access_request.add_use(state, rid, sid, time.time())
    broker.runs[run_id] = broker.run_record(run_id, "restart")
    access_request._use(state, rid, run_id, state="done")
    await loop.tick()
    assert posted == []  # its route is still waiting
    access_request.reset(httpx.MockTransport(broker))  # a new process
    await _loop(posted).tick()
    assert [t for t in posted if "restart: restarted." in t] == posted
    assert len(posted) == 1
    # One the route answered itself gets no line.
    posted.clear()
    assert (await _use_access(client, sid))["state"] == "done"
    await _loop(posted).tick()
    assert posted == []


@pytest.mark.parametrize("lands", [True, False])
async def test_a_lost_close_is_looked_up_once(
    client: httpx.AsyncClient, broker: Broker, lands: bool
) -> None:
    sid, rid = await _window(client)
    broker.fail = {"POST close": "drop"}
    if not lands:
        answer = broker.answer
        broker.answer = lambda method, path, body: (  # type: ignore[method-assign]
            None if path.endswith("/close") else answer(method, path, body)
        )
    got = await client.post(f"/v1/ae/sessions/{sid}/access-window/end")
    if lands:
        assert got.json()["state"] == "ended"
    else:
        assert got.status_code == 502
        assert "Not sure the window was closed" in got.json()["error"]["message"]
        pressed = await _press(client, rid, "end")
        assert "Not sure the window was closed" in pressed.json()["error"]["message"]


@pytest.mark.parametrize(
    ("job", "seen"),
    [
        ("store_key", {"source_version": "a" * 32}),
        ("store_key", {"source_version": "a" * 32, "source_updated_at": "100"}),
        ("set_limit", {"value": 200}),
        ("set_limit", {"value": "200", "extra": "x"}),
        ("restart", {"value": "200"}),
    ],
)
async def test_a_check_with_another_shape_files_nothing(
    client: httpx.AsyncClient, broker: Broker, job: str, seen: dict[str, Any]
) -> None:
    answer = broker.answer
    broker.answer = lambda method, path, body: (  # type: ignore[method-assign]
        {"ok": True, "seen": seen} if path == "/v1/check" else answer(method, path, body)
    )
    sid = await _chat(client)
    got = await _ask(client, sid, {"store_key": STORE, "set_limit": LIMIT}.get(job, RESTART))
    assert got.status_code == 502
    listed = await client.get(f"/v1/ae/sessions/{sid}/access-requests")
    assert listed.json()["requests"] == []


async def test_the_first_log_check_is_a_floor(broker: Broker) -> None:
    state = access_request.shared_state()
    row = {"kind": "run", "job": "store_key", "target": "example-api-key"}
    broker.log = [{**row, "id": "a" * 32, "at": 900.0}, {**row, "id": "b" * 32, "at": 1100.0}]
    filed: list[str] = []

    async def alarm(got: Any) -> bool:
        filed.append(got["id"])
        return True

    await access_request.check_log(state, 1000.0, alarm)
    await access_request.check_log(state, 1200.0, alarm)
    assert filed == ["b" * 32]


@pytest.mark.parametrize("job", [STORE, RESTART])
async def test_a_claim_that_is_not_saved_sends_nothing(
    client: httpx.AsyncClient,
    broker: Broker,
    monkeypatch: pytest.MonkeyPatch,
    job: dict[str, Any],
) -> None:
    sid, rid = await _filed(client, job)

    def full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("no space left")

    with monkeypatch.context() as broken:
        broken.setattr(access_request.preset_runs.tempfile, "mkstemp", full)
        got = await _press(client, rid)
        assert (got.status_code, got.json()["error"]["code"]) == (503, "not_saved")
        assert (await _row(client, sid))["state"] == "open"
    assert broker.posts("/v1/run") == [] and broker.posts("/v1/windows") == []
    assert (await _press(client, rid)).status_code == 200
    if job == RESTART:
        with monkeypatch.context() as broken:
            broken.setattr(access_request.preset_runs.tempfile, "mkstemp", full)
            assert (await _use_access(client, sid))["error"]["code"] == "not_saved"
        assert not [c for c in broker.calls if c[1].endswith("/restart")]


async def test_an_unknown_end_names_the_confirmed_steps(
    client: httpx.AsyncClient, broker: Broker
) -> None:
    broker.run_record = lambda run_id, job: {  # type: ignore[method-assign]
        "run_id": run_id,
        "state": "unknown",
        "code": "timeout",
        "steps": ["stored"],
    }
    sid, rid = await _filed(client)
    await _press(client, rid)
    assert "steps confirmed: stored" in (await _row(client, sid))["error"]
    posted: list[str] = []
    await _loop(posted).tick()
    assert "steps confirmed: stored" in posted[0] and continuation.is_whole_note(posted[0])
