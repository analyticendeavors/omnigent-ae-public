"""The broker end to end through its routes, on fakes."""

from __future__ import annotations

import importlib.util
import logging
import runpy
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from azure.core.exceptions import ServiceRequestError
from fakes import OTHER, SECRET, VAULT_DNS, VERSION, Rig, env

from ae_access_broker import azcalls, config
from ae_access_broker.azcalls import CloudError, vault_scope
from ae_access_broker.web import Web

SENT_NO_ANSWER = CloudError("timeout", maybe_applied=True)


@pytest.fixture
def rig(caplog):
    caplog.set_level(logging.DEBUG)
    r = Rig()
    yield r
    # No answer, stored row or log line of any path above holds either fake value.
    seen = b" ".join(r.answers).decode() + repr(r.table.rows) + caplog.text
    seen += repr([(rec.msg, rec.args, rec.exc_info) for rec in caplog.records])
    assert SECRET not in seen and OTHER not in seen


def test_store_key_stores_reloads_and_restarts(rig):
    run = rig.job()
    assert (run["state"], run["steps"]) == ("done", ["stored", "reloaded", "restarted"])
    assert rig.cloud.stored == [SECRET]


def test_set_limit_changes_one_setting_and_never_the_full_list(rig):
    run = rig.job("set_limit")
    assert (run["state"], run["steps"]) == ("done", ["changed_setting"])
    assert rig.cloud.settings["EXAMPLE_LIMIT"] == "300"


def test_the_same_run_id_in_two_threads_runs_once(rig):
    run_id, expect = rig.new_id(), {"source_version": VERSION, "source_updated_at": 1_700_000_000}
    threads = [
        threading.Thread(target=rig.job, kwargs={"run_id": run_id, "expect": expect})
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert rig.cloud.stored == [SECRET]
    assert rig.job(run_id=run_id, expect=expect)["state"] == "done"
    assert rig.cloud.stored == [SECRET]


def test_one_window_at_a_time_and_the_same_id_answers_the_same_window(rig):
    first = rig.window()
    body = {"window_id": rig.new_id(), "card_id": rig.new_id()}
    assert rig.call("POST", "/v1/windows", body) == (409, {"error": "window_open"})
    again = rig.call("POST", "/v1/windows", {"window_id": first, "card_id": rig.new_id()})
    assert again[1]["window_id"] == first
    for _ in range(2):
        status, closed = rig.call("POST", f"/v1/windows/{first}/close")
        assert (status, closed["ended_by"]) == (200, "closed")
    assert rig.window() != first
    assert rig.restart(first)["run"]["code"] == "window_closed"


def test_the_gap_is_120_seconds_and_the_sixth_restart_is_refused(rig):
    window = rig.window()
    assert rig.restart(window)["run"]["state"] == "done"
    rig.clock.now += 119
    assert rig.restart(window)["run"]["code"] == "too_soon"
    rig.clock.now += 1
    for _ in range(4):
        got = rig.restart(window)
        assert got["run"]["state"] == "done"
        rig.clock.now += 120
    assert (got["window"]["ended_by"], got["window"]["restarts"]) == ("used_up", 5)
    assert rig.restart(window)["run"]["code"] == "window_closed"
    assert sum(name == "restart" for name, _ in rig.cloud.calls) == 5


def test_a_window_past_its_time_is_ended_on_read(rig):
    window = rig.window()
    rig.clock.now += 3600
    _, got = rig.call("GET", f"/v1/windows/{window}")
    assert (got["state"], got["ended_by"], got["ended_at"]) == (
        "ended",
        "expired",
        got["expires_at"],
    )


def test_the_eleventh_job_of_a_utc_day_is_refused(rig):
    for n in range(10):
        assert rig.job("set_limit", value=300 + n)["state"] == "done"
    assert rig.job("set_limit")["code"] == "cap_reached"
    body = {"window_id": rig.new_id(), "card_id": rig.new_id()}
    assert rig.call("POST", "/v1/windows", body) == (429, {"error": "cap_reached"})
    rig.clock.now += 86400
    assert rig.job("set_limit", value=400)["state"] == "done"


def test_the_eleventh_restart_of_a_day_is_refused_before_anything_is_stored(rig):
    for _ in range(10):
        assert rig.job()["state"] == "done"
        rig.table.rows.pop(("cap", f"{int(rig.clock.now // 86400)}-jobs"))
    assert rig.job()["code"] == "cap_reached"
    assert len(rig.cloud.stored) == 10


@pytest.mark.parametrize("field,value", [("version", "b" * 32), ("updated", 1_700_000_001)])
def test_a_changed_source_writes_nothing(rig, field, value):
    _, checked = rig.call(
        "POST", "/v1/check", {"job": "store_key", "params": {"secret": "example-secret"}}
    )
    setattr(rig.cloud, field, value)
    run = rig.job(expect=checked["seen"])
    assert (run["state"], run["code"], rig.cloud.stored) == ("refused", "changed", [])


@pytest.mark.parametrize("now", ["201", None, "not a number"])
def test_a_changed_setting_writes_nothing(rig, now):
    if now is None:
        del rig.cloud.settings["EXAMPLE_LIMIT"]
    else:
        rig.cloud.settings["EXAMPLE_LIMIT"] = now
    assert rig.job("set_limit", expect={"value": "200"})["code"] == "changed"
    assert not any(name == "change" for name, _ in rig.cloud.calls)


def test_an_unset_value_is_null_and_can_be_set(rig):
    del rig.cloud.settings["EXAMPLE_LIMIT"]
    assert rig.job("set_limit")["state"] == "done"


@pytest.mark.parametrize("status", [400, 403, 404, 405, 409, 429])
def test_a_refused_setting_write_never_touches_the_full_list(rig, status):
    rig.cloud.fail["change"] = status
    run = rig.job("set_limit")
    assert (run["state"], run["code"], run["steps"]) == ("refused", "azure_refused", [])
    writes = [url for method, url in rig.cloud.sent if method == "PUT"]
    assert len(writes) == 1 and "/config/web/appsettings/EXAMPLE_LIMIT?" in writes[0]
    assert not any("/config/appsettings?" in url for _, url in rig.cloud.sent)


@pytest.mark.parametrize(
    "step,failure,state,code,steps",
    [
        ("read_secret", 403, "refused", "azure_refused", []),
        ("read_secret", 500, "refused", "azure_down", []),
        ("store", 403, "refused", "azure_refused", []),
        ("store", SENT_NO_ANSWER, "unknown", "timeout", []),
        ("store", 500, "unknown", "azure_down", []),
        ("reload", 403, "partial", "azure_refused", ["stored"]),
        ("reload", SENT_NO_ANSWER, "unknown", "timeout", ["stored"]),
        ("restart", 409, "partial", "azure_refused", ["stored", "reloaded"]),
        ("restart", SENT_NO_ANSWER, "unknown", "timeout", ["stored", "reloaded"]),
        ("store", 202, "unknown", "timeout", []),
        ("reload", 202, "unknown", "timeout", ["stored"]),
        ("restart", 202, "unknown", "timeout", ["stored", "reloaded"]),
    ],
)
def test_each_step_failing_alone(rig, step, failure, state, code, steps):
    expect = {"source_version": VERSION, "source_updated_at": 1_700_000_000}
    rig.cloud.fail[step] = failure
    run = rig.job(expect=expect)
    assert (run["state"], run["code"], run["steps"]) == (state, code, steps)
    assert sum(name == step for name, _ in rig.cloud.calls) == 1  # never retried


@pytest.mark.parametrize(
    "failure,code", [(403, "azure_refused"), (500, "azure_down"), (SENT_NO_ANSWER, "timeout")]
)
def test_a_failed_setting_read_writes_nothing(rig, failure, code):
    rig.cloud.fail["read_setting"] = failure
    run = rig.job("set_limit", expect={"value": "200"})
    assert (run["state"], run["code"], run["steps"]) == ("refused", code, [])
    assert not any(name == "change" for name, _ in rig.cloud.calls)


def test_a_crash_stays_running_until_the_timer_calls_it_unknown(rig):
    class Killed(BaseException):
        pass

    def die(*args):
        raise Killed

    send, rig.broker.azure._send = rig.broker.azure._send, die
    with pytest.raises(Killed):
        rig.broker.run("c" * 32, "d" * 32, "set_limit", _limit(300), {"value": "200"})
    rig.broker.azure._send = send
    rig.broker.tidy()
    assert rig.broker.get_run("c" * 32)["state"] == "running"
    rig.clock.now += 291
    rig.broker.tidy()
    assert rig.broker.get_run("c" * 32)["state"] == "unknown"
    rig.clock.now += 91 * 86400
    rig.broker.tidy()
    assert rig.call("GET", f"/v1/runs/{'c' * 32}") == (404, {"error": "not_found"})


def _limit(value):
    return {"setting": "EXAMPLE_LIMIT", "value": value}


def test_a_held_lock_answers_busy(rig):
    with rig.broker.lock():
        assert rig.job("set_limit", expect={"value": "200"})["code"] == "busy"


@pytest.mark.parametrize(
    "body,status,code",
    [
        ({"job": "set_limit", "params": _limit(99)}, 422, "out_of_range"),
        ({"job": "set_limit", "params": _limit("300")}, 422, "not_a_number"),
        ({"job": "set_limit", "params": {"setting": "ANOTHER_SETTING", "value": 1}}, 422,
         "not_listed"),
        ({"job": "store_key", "params": {"secret": "other"}}, 422, "not_listed"),
        ({"job": "store_key", "params": {"secret": "x", "more": 1}}, 400, "bad_request"),
        ({"job": "delete", "params": {}}, 400, "bad_request"),
        ({"job": "restart", "params": {}, "extra": 1}, 400, "bad_request"),
        (b'{"job":"restart","job":"restart","params":{}}', 400, "bad_request"),
        (b" " * 9000, 400, "bad_request"),
    ],
)  # fmt: skip
def test_bad_requests_are_error_answers_and_claim_nothing(rig, body, status, code):
    assert rig.call("POST", "/v1/check", body) == (status, {"error": code})
    assert rig.table.rows == {} and rig.cloud.calls == []


def test_the_current_value_is_only_returned_when_it_is_a_number(rig):
    rig.cloud.settings["EXAMPLE_LIMIT"] = SECRET
    got = rig.call("POST", "/v1/check", {"job": "set_limit", "params": _limit(300)})
    assert got == (422, {"error": "not_a_number"})


def test_key_lists_log_and_unknown_routes(rig):
    assert rig.call("GET", "/v1/lists", key="wrong") == (401, {"error": "unauthorized"})
    _, lists = rig.call("GET", "/v1/lists")
    assert lists["app"] == "example-app" and lists["limits"][0]["default"] == 200
    assert lists["window"] == {"minutes": 60, "restarts": 5, "gap_s": 120}
    assert rig.call("GET", "/v1/nothing")[0] == 404
    rig.job()
    rig.clock.now += 200
    rig.window()
    _, got = rig.call("GET", "/v1/log", query={"since": "0"})
    assert [(r["kind"], r["target"]) for r in got["rows"]] == [
        ("run", "example-secret"),
        ("window", "example-app"),
    ]
    assert got["more"] is False


def test_unusable_settings_turn_every_route_off():
    bad = [
        env(key_sha="nope"),
        env(secrets=["a"] * 6),
        env(secrets=["a", "A"]),
        env(extra=1),
        {**env(), "BROKER_CONFIG": '{"app":1,"app":2}'},
        {**env(), "BROKER_CONFIG": '{"app":NaN}'},
        {**env(), "BROKER_CONFIG": " " * 17000},
        *(
            env(limits=[{"setting": name, "label": "x", "min": 0, "max": 1, "default": 0}])
            for name in ("website_run", "AzureWebJobsX", "SCM_X", "identity_x", "Azure_x")
        ),
    ]
    for settings in bad:
        with pytest.raises(config.ConfigError):
            config.load(settings)
    assert Web(None).handle("GET", "/v1/lists", {}, {}, b"")[0] == 503
    assert config.load(env()).app_name == "example-app"


@pytest.mark.parametrize(
    "where,failure,maybe",
    [
        ("connect", OSError(), False),
        ("connect", TimeoutError(), False),
        ("request", TimeoutError(), True),
        ("request", ConnectionResetError(), True),
    ],
)
def test_only_a_request_that_left_may_have_been_applied(monkeypatch, where, failure, maybe):
    class Connection:
        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            if where == "connect":
                raise failure

        def request(self, *args, **kwargs):
            raise failure

        def close(self):
            pass

    monkeypatch.setattr(azcalls.http.client, "HTTPSConnection", Connection)
    with pytest.raises(CloudError) as caught:
        azcalls.https("PUT", "https://example.test/x?a=1", {}, b"")
    assert caught.value.maybe_applied is maybe


def test_the_function_host_loads_and_answers_off_without_settings(monkeypatch):
    for name in ("BROKER_BOX_KEY_SHA256", "BROKER_TABLE_ENDPOINT", "BROKER_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    host = Path(__file__).resolve().parents[3] / "deploy/access-broker/host/function_app.py"
    loaded = runpy.run_path(str(host))
    assert loaded["web"]().handle("GET", "/v1/lists", {}, {}, b"")[0] == 503


def test_the_vault_token_scope_is_the_suffix_without_the_vault_name():
    assert vault_scope(f"https://example-source-vault{VAULT_DNS}") == (
        f"https://{VAULT_DNS[1:]}/.default"
    )


def _during_arm_token(rig, action):
    def token(scope):
        if scope == azcalls.ARM_SCOPE:
            action()
        return "fake-token"

    rig.broker.azure._token = token


def _restarts_sent(rig):
    return sum(name == "restart" for name, _ in rig.cloud.calls)


@pytest.mark.parametrize("how", ["closed", "expired"])
def test_a_window_that_ends_during_the_token_fetch_sends_no_restart(rig, how):
    window = rig.window()

    def end():
        if how == "closed":
            rig.broker.close_window(window)
        else:
            rig.clock.now += 3600

    _during_arm_token(rig, end)
    got = rig.restart(window)
    assert (got["run"]["code"], got["window"]["ended_by"]) == ("window_closed", how)
    assert _restarts_sent(rig) == 0


def test_the_expiry_is_judged_at_the_time_the_window_is_used(rig, monkeypatch):
    window, marked = rig.window(), []
    create, get = rig.table.create_entity, rig.table.get_entity

    def create_entity(entity):
        if entity["PartitionKey"] == "meta":
            marked.append(True)
        create(entity)

    def get_entity(pk, rk):
        if pk == "window" and marked:
            rig.clock.now += 3600
            marked.clear()
        return get(pk, rk)

    monkeypatch.setattr(rig.table, "create_entity", create_entity)
    monkeypatch.setattr(rig.table, "get_entity", get_entity)
    assert rig.restart(window)["run"]["code"] == "window_closed"
    assert _restarts_sent(rig) == 0


@pytest.mark.parametrize("job", ["store_key", "restart"])
@pytest.mark.parametrize("status", [200, 500])
def test_the_gap_counts_from_the_end_of_the_restart_call(rig, job, status):
    send = rig.broker.azure._send

    def slow(method, url, headers, body):
        if "/restart?" in url:
            rig.clock.now += 100
        return send(method, url, headers, body)

    rig.broker.azure._send = slow
    rig.cloud.fail["restart"] = status if status != 200 else None
    window = rig.window()
    rig.restart(window) if job == "restart" else rig.job()
    rig.cloud.fail.clear()
    rig.clock.now += 119
    assert rig.restart(window)["run"]["code"] == "too_soon"
    rig.clock.now += 1
    assert rig.restart(window)["run"]["state"] == "done"


@pytest.mark.parametrize(
    "failure,state,steps",
    [(None, "unknown", ["changed_setting"]), (500, "unknown", []), (403, "refused", [])],
)
def test_a_run_whose_end_cannot_be_stored_is_still_answered(
    rig, monkeypatch, failure, state, steps
):
    update = rig.table.update_entity

    def update_entity(entity, **kwargs):
        if entity["PartitionKey"] == "run" and entity["state"] != "running":
            raise ServiceRequestError("down")
        update(entity, **kwargs)

    monkeypatch.setattr(rig.table, "update_entity", update_entity)
    rig.cloud.fail["change"] = failure
    run = rig.job("set_limit")
    assert (run["state"], run["steps"]) == (state, steps)


def test_a_failed_window_read_after_a_restart_keeps_the_run_record(rig, monkeypatch):
    window, get = rig.window(), rig.table.get_entity

    def get_entity(pk, rk):
        if pk == "window" and _restarts_sent(rig):
            raise ServiceRequestError("down")
        return get(pk, rk)

    monkeypatch.setattr(rig.table, "get_entity", get_entity)
    got = rig.restart(window)
    assert got["run"]["state"] == "done"
    assert (got["window"]["state"], got["window"]["restarts"]) == ("open", 1)


@pytest.mark.parametrize("how", ["exit", "timeout"])
def test_a_failed_box_key_write_says_the_outcome_is_not_known(monkeypatch, how):
    monkeypatch.setenv("AE_VAULT_NAME", "example-vault")
    path = Path(__file__).resolve().parents[3] / "deploy/access-broker/box-key.py"
    spec = importlib.util.spec_from_file_location("box_key", path)
    box_key = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    spec.loader.exec_module(box_key)

    def run(argv):
        if "show" in argv:
            return subprocess.CompletedProcess(argv, 1, "", "SecretNotFound")
        if how == "timeout":
            raise subprocess.TimeoutExpired(argv, 60)
        return subprocess.CompletedProcess(argv, 1, "", "")

    with pytest.raises(SystemExit, match=r"may still have landed.*list-versions"):
        box_key.make(run)


@pytest.mark.parametrize("when", ["before the token", "during the token"])
def test_a_refused_restart_never_answers_an_open_window(rig, monkeypatch, when):
    window, get = rig.window(), rig.table.get_entity
    reads = []

    def get_entity(pk, rk):
        if any(p == "run" and row["state"] != "running" for (p, _), (row, _) in rows.items()):
            if pk == "window":
                raise ServiceRequestError("down")
        if pk == "window" and when == "before the token":
            reads.append(True)
            if len(reads) == 2:  # the first read inside the run: another instance closed it
                row = rows[("window", window)][0]
                rig.table._put(("window", window), {**row, "state": "ended"})
        return get(pk, rk)

    rows = rig.table.rows
    monkeypatch.setattr(rig.table, "get_entity", get_entity)
    if when == "during the token":
        _during_arm_token(rig, lambda: rig.broker.close_window(window))
    got = rig.restart(window)
    assert (got["run"]["code"], got["window"]["state"]) == ("window_closed", "ended")
