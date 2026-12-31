"""Routes, the box key and the error codes. The platform level is anonymous on purpose: every
route checks ``Authorization: Bearer <box key>`` here. Answers and log lines hold fixed words."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from collections.abc import Mapping
from typing import Any

from . import jobs
from .azcalls import CloudError
from .config import strict_json
from .jobs import Broker, Refused

log = logging.getLogger("broker")

BODY_CAP = 8 * 1024
STATUS = {
    "bad_request": 400,
    "unauthorized": 401,
    "not_found": 404,
    "not_listed": 422,
    "out_of_range": 422,
    "not_a_number": 422,
    "busy": 409,
    "window_open": 409,
    "window_closed": 409,
    "cap_reached": 429,
    "azure_refused": 502,
    "off": 503,
    "azure_down": 503,
    "timeout": 504,
}
_ID = re.compile(r"[0-9a-f]{32}")
_SINCE = re.compile(r"[0-9]{1,12}")


def _answer(status: int, body: dict) -> tuple[int, bytes]:
    return status, json.dumps(body, separators=(",", ":")).encode()


def _error(code: str) -> tuple[int, bytes]:
    return _answer(STATUS[code], {"error": code})


def _body(raw: bytes, *names: str) -> dict:
    try:
        got = strict_json(raw.decode("utf-8"))
    except ValueError:
        raise Refused("bad_request") from None
    if not isinstance(got, dict) or set(got) != set(names):
        raise Refused("bad_request")
    return got


def _id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise Refused("bad_request")
    return value


class Web:
    def __init__(self, broker: Broker | None):
        """``broker`` is None when the settings are unusable: every route answers ``off``."""
        self.broker = broker

    def handle(
        self,
        method: str,
        path: str,
        query: Mapping[str, str],
        headers: Mapping[str, str],
        body: bytes,
    ) -> tuple[int, bytes]:
        if self.broker is None:
            return _error("off")
        sent = next((v for k, v in headers.items() if k.lower() == "authorization"), "")
        scheme, _, key = sent.partition(" ")
        digest = hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()
        if scheme != "Bearer" or not hmac.compare_digest(digest, self.broker.config.key_sha256):
            return _error("unauthorized")
        if len(body) > BODY_CAP:
            return _error("bad_request")
        try:
            return _answer(200, self._route(method.upper(), path, query, body))
        except Refused as e:
            return _error(e.code)
        except CloudError as e:
            return _error(e.code)
        except Exception as e:  # noqa: BLE001 (log the class only, never the message)
            log.warning("request failed: %s", type(e).__name__)
            return _error("azure_down")

    def _route(self, method: str, path: str, query: Mapping[str, str], body: bytes) -> dict:
        b = self.broker
        parts = path.strip("/").split("/")
        if parts[0] != "v1":
            raise Refused("not_found")
        match (method, parts[1:]):
            case ("GET", ["lists"]):
                return _lists(b)
            case ("POST", ["check"]):
                got = _body(body, "job", "params")
                if not isinstance(got["job"], str):
                    raise Refused("bad_request")
                return {"ok": True, "seen": b.check(got["job"], got["params"])}
            case ("POST", ["run"]):
                got = _body(body, "run_id", "card_id", "job", "params", "expect")
                if not isinstance(got["job"], str):
                    raise Refused("bad_request")
                return b.run(
                    _id(got["run_id"]),
                    _id(got["card_id"]),
                    got["job"],
                    got["params"],
                    got["expect"],
                )
            case ("GET", ["runs", run_id]):
                return b.get_run(_id(run_id))
            case ("POST", ["windows"]):
                got = _body(body, "window_id", "card_id")
                return b.open_window(_id(got["window_id"]), _id(got["card_id"]))
            case ("GET", ["windows", window_id]):
                return b.get_window(_id(window_id))
            case ("POST", ["windows", window_id, "close"]):
                if body:
                    _body(body)
                return b.close_window(_id(window_id))
            case ("POST", ["windows", window_id, "restart"]):
                got = _body(body, "run_id")
                return b.restart(_id(window_id), _id(got["run_id"]))
            case ("GET", ["log"]):
                since = query.get("since", "0")
                if not set(query) <= {"since"} or not _SINCE.fullmatch(since):
                    raise Refused("bad_request")
                return b.log_rows(int(since))
        raise Refused("not_found")


def _lists(b: Broker) -> dict:
    c = b.config
    return {
        "version": 1,
        "app": c.app_name,
        "app_label": c.app_label,
        "source_label": c.source_label,
        "target_label": c.target_label,
        "secrets": list(c.secrets),
        "limits": [vars(x) for x in c.limits],
        "window": {
            "minutes": jobs.WINDOW_S // 60,
            "restarts": jobs.WINDOW_RESTARTS,
            "gap_s": jobs.GAP_S,
        },
        "caps": {"jobs": jobs.JOB_CAP, "restarts": jobs.RESTART_CAP},
    }
