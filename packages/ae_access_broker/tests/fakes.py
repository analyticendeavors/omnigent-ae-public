"""Fakes with teeth: a Table that enforces create-only and If-Match, and an Azure that answers the
contract's five calls at the transport, records every request and fails on demand."""

from __future__ import annotations

import json
import threading

from azure.core import MatchConditions
from azure.core.exceptions import (
    ResourceExistsError,
    ResourceModifiedError,
    ResourceNotFoundError,
)
from azure.data.tables import TableEntity

from ae_access_broker import config
from ae_access_broker.azcalls import Azure, CloudError
from ae_access_broker.jobs import Broker
from ae_access_broker.store import Store
from ae_access_broker.web import Web

# The DNS suffix config.py accepts, read from its own rule.
VAULT_DNS = config._VAULT.pattern.split("}", 1)[1].replace("\\", "")
SECRET = "FAKE-SECRET-VALUE-do-not-show-7f3a"
OTHER = "FAKE-OTHER-SETTING-VALUE-91cc"
BOX_KEY = "box-key-for-tests"
KEY_SHA = "0f" * 32
VERSION = "a" * 32
APP_ID = (
    "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/example-group"
    "/providers/Microsoft.Web/sites/example-app"
)


class Table:
    def __init__(self):
        self.rows: dict[tuple[str, str], tuple[dict, int]] = {}
        self.etag = 0
        self.guard = threading.Lock()

    def _put(self, key, entity):
        self.etag += 1
        self.rows[key] = (dict(entity), self.etag)

    def _entity(self, key):
        props, etag = self.rows[key]
        e = TableEntity(**props)
        e._metadata = {"etag": etag}
        return e

    def create_entity(self, entity):
        with self.guard:
            key = (entity["PartitionKey"], entity["RowKey"])
            if key in self.rows:
                raise ResourceExistsError(message="exists")
            self._put(key, entity)

    def get_entity(self, pk, rk):
        with self.guard:
            if (pk, rk) not in self.rows:
                raise ResourceNotFoundError(message="none")
            return self._entity((pk, rk))

    def update_entity(self, entity, *, mode, etag, match_condition):
        assert match_condition == MatchConditions.IfNotModified
        with self.guard:
            key = (entity["PartitionKey"], entity["RowKey"])
            if self.rows[key][1] != etag:
                raise ResourceModifiedError(message="etag")
            self._put(key, entity)

    def delete_entity(self, pk, rk):
        with self.guard:
            self.rows.pop((pk, rk), None)

    def query_entities(self, flt, *, parameters):
        assert flt == "PartitionKey eq @pk and at ge @since"
        with self.guard:
            return [
                self._entity(k)
                for k, (p, _) in sorted(self.rows.items())
                if k[0] == parameters["pk"] and p["at"] >= parameters["since"]
            ]


class Cloud:
    """``fail[call]`` is a status int, or a CloudError to raise instead of answering."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.sent: list[tuple[str, str]] = []  # (method, url)
        self.settings = {"EXAMPLE_LIMIT": "200", "ANOTHER_SETTING": OTHER}
        self.secret, self.version, self.updated = SECRET, VERSION, 1_700_000_000
        self.stored: list[str] = []
        self.fail: dict[str, object] = {}

    def __call__(self, method, url, headers, body):
        self.sent.append((method, url))
        path = url.split("?")[0]
        if "example-source-vault" in path:
            name = "read_secret"
        elif "example-target-vault" in path:
            name = "store"
        else:
            name = {
                "refresh": "reload",
                "list": "read_setting",
                "restart": "restart",
            }.get(path.rsplit("/", 1)[1], "change")
        self.calls.append((name, method))
        failure = self.fail.get(name)
        if isinstance(failure, CloudError):
            raise failure
        if failure:
            # An error body that echoes secrets: none of it may travel on.
            return failure, f"error {SECRET} {OTHER}".encode()
        if name == "read_secret":
            got = {
                "value": self.secret,
                "id": f"{path}/{self.version}",
                "attributes": {"updated": self.updated},
            }
            return 200, json.dumps(got).encode()
        if name == "read_setting":
            return 200, json.dumps({"properties": self.settings}).encode()
        if name == "store":
            self.stored.append(json.loads(body)["value"])
        if name == "change":
            self.settings[path.rsplit("/", 1)[1]] = json.loads(body)["properties"]["value"]
        return 200, f"ok {SECRET}".encode()


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def env(key_sha=KEY_SHA, **changes):
    cfg = {
        "app": {"id": APP_ID, "label": "the website app"},
        "source": {"url": f"https://example-source-vault{VAULT_DNS}", "label": "main vault"},
        "target": {
            "url": f"https://example-target-vault{VAULT_DNS}",
            "label": "the website's vault",
        },
        "secrets": ["example-secret"],
        "limits": [
            {
                "setting": "EXAMPLE_LIMIT",
                "label": "Bookings a day",
                "min": 100,
                "max": 1000,
                "default": 200,
            }
        ],
    }
    cfg.update(changes)
    return {
        "BROKER_BOX_KEY_SHA256": key_sha,
        # leak-scan: allow=azure-endpoint reason="made-up example host"
        "BROKER_TABLE_ENDPOINT": "https://examplestore.table.core.windows.net",
        "BROKER_CONFIG": json.dumps(cfg),
    }


class Rig:
    def __init__(self):
        import hashlib

        self.config = config.load(env(hashlib.sha256(BOX_KEY.encode()).hexdigest()))
        self.table, self.cloud, self.clock = Table(), Cloud(), Clock()
        azure = Azure(self.config, lambda scope: "fake-token", self.cloud)
        self.broker = Broker(self.config, Store(self.table), azure, self.clock)
        self.web = Web(self.broker)
        self.answers: list[bytes] = []
        self.ids = 0

    def new_id(self) -> str:
        self.ids += 1
        return f"{self.ids:032x}"

    def call(self, method, path, body=None, query=None, key=BOX_KEY):
        raw = b"" if body is None else body
        if not isinstance(raw, bytes):
            raw = json.dumps(raw).encode()
        headers = {"Authorization": f"Bearer {key}"}
        status, answer = self.web.handle(method, path, query or {}, headers, raw)
        self.answers.append(answer)
        return status, json.loads(answer)

    def job(self, job="store_key", value=300, run_id=None, expect=None):
        params = (
            {"secret": "example-secret"}
            if job == "store_key"
            else {"setting": "EXAMPLE_LIMIT", "value": value}
        )
        if expect is None:
            status, checked = self.call("POST", "/v1/check", {"job": job, "params": params})
            assert status == 200, checked
            expect = checked["seen"]
        body = {
            "run_id": run_id or self.new_id(),
            "card_id": self.new_id(),
            "job": job,
            "params": params,
            "expect": expect,
        }
        status, run = self.call("POST", "/v1/run", body)
        assert status == 200, run
        return run

    def window(self):
        status, window = self.call(
            "POST", "/v1/windows", {"window_id": self.new_id(), "card_id": self.new_id()}
        )
        assert status == 200, window
        return window["window_id"]

    def restart(self, window_id, run_id=None):
        status, got = self.call(
            "POST", f"/v1/windows/{window_id}/restart", {"run_id": run_id or self.new_id()}
        )
        assert status == 200, got
        return got
