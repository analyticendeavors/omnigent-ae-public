"""watch_host and its route: the public contract a host relay posts to."""

from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ae_omni_policies import router as router_module
from ae_omni_policies import watch_host

ROOT = Path(__file__).resolve().parents[3]
KIND = "example-host-kind"


def finding(ident: str = "one", kind: str = KIND, **fields: Any) -> dict[str, Any]:
    fields = fields or {"repo": "sample", "count": 2, "age_h": 30}
    return {
        "id": ident,
        "kind": kind,
        "fp": watch_host.fingerprint(kind, fields),
        "fields": fields,
    }


def body(*findings: dict[str, Any]) -> dict[str, Any]:
    return {"v": 1, "scan_at": 1.7e9, "git_at": None, "findings": list(findings), "results": []}


def parse(value: Any) -> Any:
    return watch_host.parse(json.dumps(value).encode())


def refused(value: Any) -> None:
    with pytest.raises(watch_host.Refused):
        parse(value)


def test_a_good_body_passes() -> None:
    full = finding(
        repo="owner/sample",
        name="topic/one",
        names=["a", "b"],
        tips=["a" * 40, "b" * 40],
        count=12,
        age_h=3,
        pr=4,
        tag="v1.2.3",
        result="deferred",
        path="/home/user/repos/sample",
    )
    assert parse(body(full))["findings"] == [full]


@pytest.mark.parametrize(
    "change",
    [
        lambda b: b.update(extra=1),
        lambda b: b.pop("results"),
        lambda b: b.update(v=2),
        lambda b: b.update(scan_at="now"),
        lambda b: b["findings"][0].update(extra=1),
        lambda b: b["findings"][0].pop("fp"),
        lambda b: b["results"].append({"order": "a", "ok": True, "outcome": "done"}),
        lambda b: b["findings"].append(copy.deepcopy(b["findings"][0])),
    ],
)
def test_keys_are_exact_at_every_level(change: Any) -> None:
    value = body(finding())
    change(value)
    refused(value)


@pytest.mark.parametrize(
    "fields",
    [
        {"command": "x"},
        {"repo": "[a](b)"},
        {"name": "a`b"},
        {"name": "two words"},
        {"names": ["a"] * 11},
        {"tips": ["abc"]},
        {"count": -1},
        {"count": True},
        {"tag": "http://x"},
        {"result": "Not A Word"},
        {"path": "/etc/passwd"},
        {"path": "home/user/x"},
        {"path": "/home/user"},
        {"path": "/home/user/../root/x"},
        {"path": "/home/user/a\nb"},
    ],
)
def test_each_field_has_a_pattern(fields: dict[str, Any]) -> None:
    refused(body(finding(**fields)))


def test_the_fingerprint_is_recomputed() -> None:
    wrong = finding()
    wrong["fields"]["count"] = 3
    refused(body(wrong))
    aged = finding()
    aged["fields"]["age_h"] = 31  # age alone does not change what was found
    parse(body(aged))
    assert finding(names=["a"])["fp"] != finding(names=["a", "b"])["fp"]
    assert finding(path="/home/user/a")["fp"] != finding(path="/home/user/b")["fp"]


def test_size_caps() -> None:
    refused(body(*[finding(f"f{n}") for n in range(201)]))
    with pytest.raises(watch_host.Refused, match="bytes"):
        watch_host.parse(json.dumps(body()).encode() + b" " * watch_host.MAX_BYTES)


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    router_module._owner_identity._permissions = None
    rules = json.loads((ROOT / "config" / "watch-rules.json.example").read_text())
    rules["users"] = ["_single_user", "admin-a", "admin-b"]
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(rules))
    monkeypatch.setenv("AE_WATCH_RULES_FILE", str(path))
    monkeypatch.setenv("AE_WATCH_HOST_FILE", str(tmp_path / "host.json"))
    monkeypatch.setenv(watch_host.ORDERS_FILE_ENV, str(tmp_path / "orders.json"))
    monkeypatch.setenv("AE_WATCH_AUDIT_FILE", str(tmp_path / "audit.jsonl"))

    async def admin_only(request: Any, user: Any, action: str) -> Any:
        if request.headers.get("x-test-admin") == "no":
            return router_module._error(403, "forbidden", "admins only")
        return None

    monkeypatch.setattr(router_module, "_admin_only", admin_only)
    app = FastAPI()
    app.include_router(router_module.router, prefix="/v1/ae")
    app.dependency_overrides[router_module.require_ae_user] = lambda: app.state.user
    app.state.user = "admin-a"
    return TestClient(app)


def post(client: TestClient, value: Any, **headers: str) -> Any:
    return client.post("/v1/ae/watch/host", json=value, headers=headers)


def test_a_post_is_kept_under_the_posters_own_key_and_replaces(client: TestClient) -> None:
    answer = post(client, body(finding("one"), finding("two")))
    assert (answer.status_code, answer.json()) == (200, {"orders": []})
    client.app.state.user = "admin-b"
    assert post(client, body(finding("three"))).status_code == 200
    assert [f["id"] for f in watch_host.read("admin-a")["findings"]] == ["one", "two"]
    assert [f["id"] for f in watch_host.read("admin-b")["findings"]] == ["three"]
    assert post(client, body()).status_code == 200
    assert watch_host.read("admin-b")["findings"] == []
    assert len(watch_host.read("admin-a")["findings"]) == 2


def test_a_kind_the_rules_do_not_name_is_dropped(client: TestClient) -> None:
    assert post(client, body(finding("one", "made-up"), finding("two"))).status_code == 200
    assert [f["id"] for f in watch_host.read("admin-a")["findings"]] == ["two"]


def test_a_refused_post_keeps_the_last_good_one(client: TestClient) -> None:
    post(client, body(finding("one")))
    bad = body(finding("two"))
    bad["findings"][0]["fp"] = "0" * 64
    answer = post(client, bad)
    assert answer.status_code == 422
    assert "fingerprint" in answer.text
    assert [f["id"] for f in watch_host.read("admin-a")["findings"]] == ["one"]


def test_only_an_admin_posts(client: TestClient) -> None:
    assert post(client, body(finding()), **{"x-test-admin": "no"}).status_code == 403
    assert watch_host.read("admin-a") is None


def test_at_capacity_a_new_order_is_refused_and_old_ones_expire_by_age() -> None:
    watch_host.reset()
    made = [{"finding": f"x{n}", "fp": "f"} for n in range(watch_host.MAX_ORDERS)]
    assert len(watch_host.queue("admin-a", made, 1000.0)) == watch_host.MAX_ORDERS
    extra = {"finding": "extra", "fp": "f"}
    full: set[str] = set()
    assert watch_host.queue("admin-a", [extra], 1001.0, full=full) == set()
    assert full == {"extra"}, "refused, and no waiting order was dropped for it"
    rows = watch_host._orders_read(watch_host._orders_path())["admin-a"]["orders"]
    assert len(rows) == watch_host.MAX_ORDERS and rows[0]["finding"] == "x0"
    events: list[dict[str, Any]] = []
    later = 1000.0 + watch_host.ORDER_WAIT_S
    assert watch_host.queue("admin-a", [extra], later, events=events) == {"extra"}
    assert {e["outcome"] for e in events} == {watch_host.LOST}
    assert len(events) == watch_host.MAX_ORDERS


def test_no_other_post_lands_between_storing_a_post_and_handing_its_orders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watch_host.reset()
    old = finding("one", repo="sample", count=2)
    new = finding("one", repo="sample", count=3)
    watch_host.queue("admin-a", [{"finding": "one", "fp": old["fp"]}], time.time())
    real_hand, seen = watch_host.hand, []
    other = threading.Thread(
        target=watch_host.put, args=("admin-a", body(new), {KIND}, time.time())
    )

    def paused(key: str, held: Any, now: float) -> Any:
        other.start()
        other.join(0.3)
        seen.append((other.is_alive(), watch_host.read(key)["findings"][0]["fp"]))
        return real_hand(key, held, now)

    monkeypatch.setattr(watch_host, "hand", paused)
    orders, _ = watch_host.store_and_hand("admin-a", body(old), {KIND}, time.time())
    other.join(5)
    assert seen == [(True, old["fp"])], "the second post waited for the hand-out"
    assert [o["fp"] for o in orders] == [old["fp"]]


def test_a_queued_order_goes_out_once_on_the_next_matching_post(client: TestClient) -> None:
    watch_host.reset()
    first = finding("one", repo="sample", count=2)
    post(client, body(first))
    order = {"finding": "one", "fp": first["fp"], "ref": "AB12", "kind": KIND, "target": "sample"}
    assert watch_host.queue("admin-a", [order], time.time()) == {"one"}
    assert watch_host.queue("admin-a", [order], time.time()) == set(), "one open order a finding"
    client.app.state.user = "admin-b"
    assert post(client, body(first)).json() == {"orders": []}, "never another user's order"
    client.app.state.user = "admin-a"
    sent = post(client, body(first)).json()["orders"]
    assert [sorted(o) for o in sent] == [["finding", "fp", "id"]]
    assert post(client, body(first)).json() == {"orders": []}
