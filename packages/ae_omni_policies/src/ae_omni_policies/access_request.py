"""Access requests: a chat asks for one listed job, the owner says yes on a card (2026-12-24).

Some work needs a change in Azure that the box has no right to make. An off-box broker
(:mod:`ae_omni_policies.access_broker`) holds that right for a short list of jobs: copy one
listed key to an app (``store_key``), change one listed whole-number setting (``set_limit``), or
open a window of restarts (``restart``). No value of any key passes through this process.

State: its own locked JSON file (``/data/ae-access-requests.json``, :data:`STATE_FILE_ENV`
overrides it, empty means memory only). States: ``open``, ``running``, then ``done``,
``partial``, ``failed``, ``unknown``; a restart goes ``running``, ``active``, ``ended``; an
unanswered one ``expired`` after 24 hours, and ``declined``. No answer is never a yes.

``run_id``, ``window_id`` and ``card_id`` are made and saved before the broker is called, so a
server that restarts mid-job looks the job up and never sends it again.

The loop expires, looks up, closes ended windows, posts one line into the chat for each end (and
one when a window opens), and every 15 minutes reads the broker's log: a job this server has no
record of files one task for the owner.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, FastAPI

from ae_omni_policies import (
    access_broker,
    compact_queue,
    continuation,
    merge_watch,
    preset_runs,
    secret_request,
    taskstore,
)

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_ACCESS_REQUESTS_STATE_FILE"
STATE_FILE_NAME = "ae-access-requests.json"

NOT_SET_UP = "Access requests are not set up"
NOT_SURE = "Not sure what was done; check before asking again."
CHANGED = "It changed since you were asked; nothing was done. The chat can ask again."
SELF_HEALS = "The website picks up a stored key by itself within 24 hours."

JOBS = ("store_key", "set_limit", "restart")
LIVE = ("open", "running", "active")
ENDED = ("done", "partial", "failed", "unknown", "declined", "expired", "ended")
STEPS = ("stored", "reloaded", "restarted", "changed_setting")

REASON_MAX = secret_request.REASON_MAX
MAX_OPEN_PER_CHAT = 3
LIFE_S = 24 * 3600.0
KEEP_S = 100 * 24 * 3600.0  # over the broker's 90 days of log
MAX_RECORDS = 500
LIST_MAX = 20
TELL_RETRY_S = 15.0
TELL_TRIES = 5
IDLE_S = 300.0
#: While something runs or a window is open.
BUSY_S = 30.0
#: A job still not known to have ended after this long is ``unknown``.
RUNNING_MAX_S = 900.0
LOG_EVERY_S = 900.0
LOG_OVERLAP_S = 600.0
LOG_PAGES = 10
TASK_TITLE = "Access broker ran a job without a card"

_WHY = {
    "changed": CHANGED,
    "busy": "The broker was busy with another job; nothing was done.",
    "cap_reached": "The day's limit for these jobs is used up; nothing was done.",
    "too_soon": "The app was restarted less than two minutes ago; nothing was done.",
    "window_closed": "The restart window is closed; nothing was done.",
    "window_open": "Another restart window is open; nothing was done.",
    "azure_refused": "Azure refused it.",
    "azure_down": "Azure could not be reached.",
    "timeout": "Azure did not answer in time.",
    "not_listed": "The broker does not list this job; nothing was done.",
    "out_of_range": "The value is outside the listed range; nothing was done.",
    "not_a_number": "The setting does not hold a whole number; nothing was done.",
    "unauthorized": "The broker refused the box's key; nothing was done.",
    "off": "The broker is turned off; nothing was done.",
    "not_reached": "The broker could not be reached; nothing was done.",
    "not_found": "The broker never started it; nothing was done.",
    "unsure": "The broker gave no answer that could be read.",
}
CLOSE_NOT_SURE = "Not sure the window was closed; check it and end it again."
NOT_SAVED = (
    "This could not be saved to disk, so nothing was sent to the broker. Free space on the "
    "server, then try again."
)


#: A run or window POST that ends so may still have claimed its id: look it up.
_LOOK_UP = (access_broker.UNSURE, "azure_down", "off")


def why(code: str | None) -> str:
    return _WHY.get(code or "", "The broker refused it; nothing was done.")


def not_sure(steps: list[str]) -> str:
    if not steps:
        return NOT_SURE
    confirmed = ", ".join(steps)
    return f"Not sure what was done (steps confirmed: {confirmed}); check before asking again."


class NotSaved(Exception):
    """A claim did not reach the disk and was undone; see :data:`NOT_SAVED`."""


# ---------------------------------------------------------------------------
# State


def _valid(key: str, rec: Any) -> bool:
    return (
        isinstance(rec, dict)
        and rec.get("id") == key
        and rec.get("job") in JOBS
        and rec.get("state") in LIVE + ENDED
        and all(isinstance(rec.get(k), str) for k in ("session_id", "reason", "card_id"))
        and isinstance(rec.get("params"), dict)
        and isinstance(rec.get("uses"), list)
        and type(rec.get("asked_at")) in (int, float)
    )


class AccessState(preset_runs.StateFile):
    """``{"requests": {id: record}, "log": {"since", "alarmed"}}``."""

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"requests": {}, "log": {}}

    def _clean(self, data: dict[str, Any]) -> dict[str, Any]:
        data["requests"] = {k: v for k, v in data["requests"].items() if _valid(k, v)}
        return data

    @property
    def on_disk(self) -> bool:
        """Whether the last write reached the file (the base class goes on in memory)."""
        return not self._disk_behind


def state_path() -> Path | None:
    if STATE_FILE_ENV in os.environ:
        raw = os.environ[STATE_FILE_ENV].strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: AccessState | None = None
#: request ids (and restart run ids) whose broker call is running in this process
_inflight: set[str] = set()
#: restart run ids whose route in this process has not answered yet
_waiting: set[str] = set()


def shared_state() -> AccessState:
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = AccessState(path)
    return _shared


def reset(transport: Any = None) -> None:
    """Forget the shared state; tests also set the broker's transport."""
    global _shared
    _shared = None
    _inflight.clear()
    _waiting.clear()
    access_broker.reset(transport)


def records(state: AccessState, now: float) -> list[dict[str, Any]]:
    """Every record, newest first (copies). An open one past its 24 hours ends here."""
    with state.locked() as data:
        for rec in data["requests"].values():
            if rec["state"] == "open" and now - rec["asked_at"] >= LIFE_S:
                rec.update(state="expired", ended_at=now)
        rows = json.loads(json.dumps(list(data["requests"].values())))
    return sorted(rows, key=lambda r: -r["asked_at"])


def find(state: AccessState, request_id: str, now: float) -> dict[str, Any] | None:
    return next((r for r in records(state, now) if r["id"] == request_id), None)


def add(
    state: AccessState,
    *,
    session_id: str,
    owner: str | None,
    job: str,
    params: Mapping[str, Any],
    reason: str,
    lists: Mapping[str, Any],
    seen: Mapping[str, Any],
    now: float,
) -> dict[str, Any]:
    limit = limit_of(lists, params.get("setting"))
    window = lists["window"]
    rec = {
        "id": secrets.token_hex(16),
        "card_id": secrets.token_hex(16),
        "run_id": secrets.token_hex(16) if job != "restart" else None,
        "window_id": secrets.token_hex(16) if job == "restart" else None,
        "session_id": session_id,
        "owner": owner,
        "job": job,
        "params": dict(params),
        "reason": reason,
        "seen": dict(seen),
        "app": lists["app"],
        "app_label": lists["app_label"],
        "source_label": lists["source_label"] if job == "store_key" else None,
        "target_label": lists["target_label"] if job == "store_key" else None,
        "setting_label": limit["label"] if limit else None,
        "default_value": limit["default"] if limit else None,
        "max_minutes": window["minutes"],
        "max_restarts": window["restarts"],
        "state": "open",
        "asked_at": now,
        "approved_at": None,
        "ended_at": None,
        "error": None,
        "code": None,
        "window": None,
        "steps": [],
        "uses": [],
        "told_at": None,
        "told_state": None,
        "told_in": None,
        "tell_tries": 0,
    }
    with state.locked() as data:
        data["requests"][rec["id"]] = rec
    return rec


def change(
    store: AccessState, request_id: str, was: str, /, **fields: Any
) -> dict[str, Any] | None:
    """Update a record that is in state *was*, under the lock: the record, or ``None`` when it
    was not (so a double press claims it once)."""
    with store.locked() as data:
        rec = data["requests"].get(request_id)
        if rec is None or rec["state"] != was:
            return None
        if fields.get("state", was) != was:
            rec["tell_tries"] = 0
        rec.update(fields)
        return dict(rec)


def claim(state: AccessState, request_id: str, now: float) -> tuple[dict[str, Any] | None, str]:
    """``open`` to ``running``. One restart window at a time, for the whole box."""
    with state.locked() as data:
        rec = data["requests"].get(request_id)
        if rec is None or rec["state"] != "open" or now - rec["asked_at"] >= LIFE_S:
            return None, "not_open"
        if rec["job"] == "restart" and any(
            r["job"] == "restart" and r["state"] in ("running", "active")
            for r in data["requests"].values()
        ):
            return None, "window_open"
        _inflight.add(request_id)  # before the loop can see it `running`
        was = dict(rec)
        rec.update(state="running", approved_at=now, tell_tries=0)
        state.checkpoint(data)
        if not state.on_disk:
            rec.clear()
            rec.update(was)
            state.checkpoint(data)
            _inflight.discard(request_id)
            return None, "not_saved"
        return dict(rec), ""


def open_window(state: AccessState, now: float) -> dict[str, Any] | None:
    return next(
        (r for r in records(state, now) if r["job"] == "restart" and r["state"] == "active"), None
    )


def purge(state: AccessState, now: float) -> None:
    ended = [r for r in records(state, now) if r["state"] in ENDED]
    gone = [
        r["id"] for i, r in enumerate(ended) if i >= MAX_RECORDS or now - r["asked_at"] > KEEP_S
    ]
    if gone:
        with state.locked() as data:
            for request_id in gone:
                data["requests"].pop(request_id, None)


def listed(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    room = max(0, LIST_MAX - sum(r["state"] in LIVE for r in rows))
    ended = [r["id"] for r in rows if r["state"] in ENDED][:room]
    return [r for r in rows if r["state"] in LIVE or r["id"] in ended]


def public(rec: Mapping[str, Any]) -> dict[str, Any]:
    """A row as the card reads it (the contract's fields, nothing else)."""
    params, seen = rec["params"], rec.get("seen") or {}
    return {
        "id": rec["id"],
        "job": rec["job"],
        "state": rec["state"],
        "reason": rec["reason"],
        "asked_at": rec["asked_at"],
        "closes_at": rec["asked_at"] + LIFE_S,
        "ended_at": rec.get("ended_at"),
        "error": rec.get("error"),
        "code": rec.get("code"),
        "app": rec.get("app"),
        "app_label": rec.get("app_label"),
        "secret": params.get("secret"),
        "source_label": rec.get("source_label"),
        "target_label": rec.get("target_label"),
        "source_updated_at": seen.get("source_updated_at"),
        "setting": params.get("setting"),
        "setting_label": rec.get("setting_label"),
        "old_value": seen.get("value"),
        "default_value": rec.get("default_value"),
        "new_value": params.get("value"),
        "max_minutes": rec.get("max_minutes"),
        "max_restarts": rec.get("max_restarts"),
        "window": rec.get("window"),
        "steps": rec.get("steps") or [],
    }


# ---------------------------------------------------------------------------
# The broker's answers, checked before anything is kept


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise access_broker.BrokerError(access_broker.UNSURE)
    return secret_request.one_line(value)[:100]


def _whole(value: Any) -> int:
    if type(value) is not int:
        raise access_broker.BrokerError(access_broker.UNSURE)
    return value


def limit_of(lists: Mapping[str, Any], setting: Any) -> Mapping[str, Any] | None:
    return next((x for x in lists["limits"] if x["setting"] == setting), None)


async def lists() -> dict[str, Any]:
    """``GET /v1/lists``, or :class:`~access_broker.BrokerError`."""
    got = await access_broker.call("GET", "/v1/lists")
    try:
        return {
            **{
                key: _text(got[key])
                for key in ("app", "app_label", "source_label", "target_label")
            },
            "secrets": [_text(x) for x in got["secrets"]],
            "limits": [
                {
                    "setting": _text(x["setting"]),
                    "label": _text(x["label"]),
                    **{key: _whole(x[key]) for key in ("min", "max", "default")},
                }
                for x in got["limits"]
            ],
            "window": {
                key: _whole(got["window"][key]) for key in ("minutes", "restarts", "gap_s")
            },
        }
    except (KeyError, TypeError):
        raise access_broker.BrokerError(access_broker.UNSURE) from None


#: job -> the fields of ``seen`` and the types each may have
_SEEN: dict[str, dict[str, tuple[type, ...]]] = {
    "store_key": {"source_version": (str,), "source_updated_at": (int, float)},
    "set_limit": {"value": (str, type(None))},
    "restart": {},
}


async def check(job: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """``POST /v1/check``: what the job would act on, sent back as ``expect``."""
    got = await access_broker.call("POST", "/v1/check", {"job": job, "params": dict(params)})
    seen, fields = got.get("seen"), _SEEN[job]
    if (
        got.get("ok") is not True
        or not isinstance(seen, dict)
        or set(seen) != set(fields)
        or any(type(seen[key]) not in types for key, types in fields.items())
        or any(isinstance(value, str) and len(value) > 100 for value in seen.values())
    ):
        raise access_broker.BrokerError(access_broker.UNSURE)
    return {key: seen[key] for key in fields}


def _run_end(run: Any) -> dict[str, Any] | None:
    """The record fields a run record gives, ``None`` while it still runs."""
    if not isinstance(run, dict):
        return {"state": "unknown", "code": None, "steps": [], "error": NOT_SURE}
    state, code = run.get("state"), run.get("code")
    code = code if isinstance(code, str) and code in access_broker.CODES else None
    steps = run.get("steps")
    steps = [s for s in steps if s in STEPS] if isinstance(steps, list) else []
    if state == "running":
        return None
    if state == "done":
        return {"state": "done", "code": None, "steps": steps, "error": None}
    if state == "partial":
        return {"state": "partial", "code": code, "steps": steps, "error": why(code)}
    if state in ("refused", "failed"):
        # Both mean nothing was written.
        words = why(code)
        if "nothing was done" not in words:
            words = f"{words} Nothing was done."
        return {"state": "failed", "code": code, "steps": steps, "error": words}
    return {"state": "unknown", "code": code, "steps": steps, "error": not_sure(steps)}


def _window(got: Any) -> dict[str, Any] | None:
    """A window record as the row holds it, ``None`` for another shape."""
    if not isinstance(got, dict) or got.get("state") not in ("open", "ended"):
        return None
    times = {k: got.get(k) for k in ("opened_at", "expires_at", "ended_at")}
    if any(v is not None and type(v) not in (int, float) for v in times.values()):
        return None
    if times["expires_at"] is None or type(got.get("restarts")) is not int:
        return None
    by = got.get("ended_by")
    by = by if by in ("closed", "expired", "used_up") else None
    return {**times, "ended_by": by, "restarts": got["restarts"]}


def _keep_window(
    state: AccessState, rec: Mapping[str, Any], got: Any, was: str
) -> dict[str, Any] | None:
    window = _window(got)
    if window is None:
        return None
    ended = got["state"] == "ended"
    return change(
        state,
        rec["id"],
        was,
        state="ended" if ended else "active",
        window=window,
        ended_at=(window["ended_at"] or time.time()) if ended else None,
    )


# ---------------------------------------------------------------------------
# Jobs


def _failed(state: AccessState, rec: Mapping[str, Any], code: str) -> None:
    change(
        state,
        rec["id"],
        "running",
        state="failed",
        code=code if code in access_broker.CODES else None,
        error=why(code),
        ended_at=time.time(),
    )


async def look_up(state: AccessState, rec: Mapping[str, Any]) -> None:
    """Find out how a ``running`` record ended. Never sends a job."""
    try:
        if rec["job"] == "restart":
            got = await access_broker.call("GET", f"/v1/windows/{rec['window_id']}")
            if _keep_window(state, rec, got, "running") is not None:
                return
        else:
            got = await access_broker.call("GET", f"/v1/runs/{rec['run_id']}")
            end = _run_end(got)
            if end is not None:
                change(state, rec["id"], "running", ended_at=time.time(), **end)
                return
    except access_broker.BrokerError as exc:
        if exc.code == "not_found":
            # The send may still be on its way (a cold start) until its own timeout.
            if time.time() - rec["approved_at"] >= access_broker.RUN_TIMEOUT_S:
                _failed(state, rec, "not_found")
            return
        if time.time() - rec["approved_at"] < RUNNING_MAX_S:
            return
    else:
        if time.time() - rec["approved_at"] < RUNNING_MAX_S:
            return
    change(state, rec["id"], "running", state="unknown", error=NOT_SURE, ended_at=time.time())


async def run_job(state: AccessState, rec: Mapping[str, Any]) -> None:
    """Send a claimed (``running``) record's job to the broker, once."""
    _inflight.add(rec["id"])  # claim() did; a direct call too
    try:
        if rec["job"] == "restart":
            got = await access_broker.call(
                "POST",
                "/v1/windows",
                {"window_id": rec["window_id"], "card_id": rec["card_id"]},
            )
            if _keep_window(state, rec, got, "running") is None:
                raise access_broker.BrokerError(access_broker.UNSURE)
        else:
            body = {
                "run_id": rec["run_id"],
                "card_id": rec["card_id"],
                "job": rec["job"],
                "params": rec["params"],
                "expect": rec["seen"],
            }
            got = await access_broker.call(
                "POST", "/v1/run", body, timeout=access_broker.RUN_TIMEOUT_S
            )
            end = _run_end(got)
            if end is not None:
                change(state, rec["id"], "running", ended_at=time.time(), **end)
    except access_broker.BrokerError as exc:
        if exc.code in _LOOK_UP:
            await look_up(state, rec)
        else:
            _failed(state, rec, exc.code)
    finally:
        # Cancelled mid call leaves it `running`, which the loop looks up.
        _inflight.discard(rec["id"])
        wake()


def _use(store: AccessState, request_id: str, run_id: str, /, **fields: Any) -> None:
    with store.locked() as data:
        rec = data["requests"].get(request_id)
        for use in rec["uses"] if rec else ():
            if use["run_id"] == run_id:
                use.update(fields)


def add_use(state: AccessState, request_id: str, session_id: str, now: float) -> str | None:
    """Save a restart's run id in the window's record before the broker hears of it."""
    run_id = secrets.token_hex(16)
    with state.locked() as data:
        rec = data["requests"].get(request_id)
        if rec is None or rec["state"] != "active":
            return None
        _inflight.add(run_id)
        _waiting.add(run_id)
        rec["uses"].append(
            {
                "run_id": run_id,
                "session_id": session_id,
                "at": now,
                "state": "running",
                "code": None,
                "tell": True,  # until the route has answered with the end
                "tell_tries": 0,
            }
        )
        state.checkpoint(data)
        if not state.on_disk:
            rec["uses"].pop()
            state.checkpoint(data)
            _inflight.discard(run_id)
            _waiting.discard(run_id)
            raise NotSaved
    return run_id


async def run_restart(state: AccessState, rec: Mapping[str, Any], run_id: str) -> None:
    """One restart inside the open window."""
    _inflight.add(run_id)
    sent_at = time.time()
    try:
        got = await access_broker.call(
            "POST",
            f"/v1/windows/{rec['window_id']}/restart",
            {"run_id": run_id},
            timeout=access_broker.RUN_TIMEOUT_S,
        )
        end = _run_end(got.get("run"))
        if end is not None:
            _use(state, rec["id"], run_id, state=end["state"], code=end["code"])
        _keep_window(state, rec, got.get("window"), "active")
    except access_broker.BrokerError as exc:
        if exc.code in _LOOK_UP:
            held = find(state, rec["id"], time.time()) or {"uses": []}
            at = next((u["at"] for u in held["uses"] if u["run_id"] == run_id), sent_at)
            await _look_up_use(state, rec["id"], run_id, at)
        else:
            known = exc.code in access_broker.CODES or exc.code == access_broker.NOT_REACHED
            code = exc.code if known else None
            _use(state, rec["id"], run_id, state="failed", code=code)
    finally:
        _inflight.discard(run_id)
        wake()


async def _look_up_use(state: AccessState, request_id: str, run_id: str, at: float) -> None:
    try:
        end = _run_end(await access_broker.call("GET", f"/v1/runs/{run_id}"))
    except access_broker.BrokerError as exc:
        if exc.code == "not_found":
            if time.time() - at < access_broker.RUN_TIMEOUT_S:
                return
            end = {"state": "failed", "code": "not_found"}
        elif time.time() - at < RUNNING_MAX_S:
            return
        else:
            end = {"state": "unknown", "code": None}
    if end is not None:
        _use(state, request_id, run_id, state=end["state"], code=end["code"])
    elif time.time() - at >= RUNNING_MAX_S:
        _use(state, request_id, run_id, state="unknown")


def route_done(state: AccessState, request_id: str, run_id: str, ended: bool) -> None:
    """The tool's route is through: with the end in its answer (*ended*) no line is posted,
    else the loop tells the chat."""
    if ended:
        _use(state, request_id, run_id, tell=False)
    _waiting.discard(run_id)
    wake()


def use_words(use: Mapping[str, Any]) -> str | None:
    """Why a restart did not happen, ``None`` for one that did or still runs."""
    if use["state"] == "unknown":
        return NOT_SURE
    return why(use.get("code")) if use["state"] == "failed" else None


async def close_window(state: AccessState, rec: Mapping[str, Any]) -> dict[str, Any]:
    """Give an ``active`` window back, or :class:`~access_broker.BrokerError`."""
    try:
        got = await access_broker.call("POST", f"/v1/windows/{rec['window_id']}/close", {})
    except access_broker.BrokerError as exc:
        if exc.code not in _LOOK_UP:
            raise
        # The close may have landed: look once.
        try:
            got = await access_broker.call("GET", f"/v1/windows/{rec['window_id']}")
        except access_broker.BrokerError:
            got = None
        if not isinstance(got, dict) or got.get("state") != "ended":
            raise access_broker.BrokerError(access_broker.UNSURE) from None
    done = _keep_window(state, rec, got, "active")
    if done is None:
        done = find(state, rec["id"], time.time())
        if done is None or done["state"] == "active":
            raise access_broker.BrokerError(access_broker.UNSURE)
    wake()
    return done


# ---------------------------------------------------------------------------
# The chat line


def _hhmm(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%H:%M UTC")


def result_text(rec: Mapping[str, Any]) -> str:
    """The one line posted into the chat. Names are the broker's listed ones, one line each."""
    job, params, state = rec["job"], rec["params"], rec["state"]
    what = params.get("secret") or params.get("setting") or "restart window"
    if state == "done" and job == "store_key":
        words = (
            f"{what}: stored and reloaded, not yet proven: test the feature that uses it "
            "before you call it done."
        )
    elif state == "done":
        old = (rec.get("seen") or {}).get("value") or f"the default {rec.get('default_value')}"
        words = f"{what} changed from {old} to {params.get('value')}; the app restarts by itself."
    elif state == "partial":
        steps = ", ".join(rec.get("steps") or []) or "none confirmed"
        words = f"{what}: steps done: {steps}. {rec.get('error')}"
        if "stored" in (rec.get("steps") or []):
            words = f"{words} {SELF_HEALS}"
    elif state == "failed":
        words = f"{what}: {rec.get('error')}"
    elif state == "unknown":
        words = f"{what}: {rec.get('error') or NOT_SURE}"
    elif state == "declined":
        words = f"{what}: nothing was done. Do not ask again unless the owner says so."
    elif state == "expired":
        words = f"{what}: nothing was done; nobody answered in 24 hours."
    elif state == "active":
        words = (
            f"The restart window is open until {_hhmm(rec['window']['expires_at'])}. Call "
            "use_access to restart, and end_access as soon as the work is done."
        )
    else:
        window = rec.get("window") or {}
        words = (
            f"the restart window is over ({window.get('ended_by') or 'ended'}); "
            f"{window.get('restarts', 0)} restarts were used."
        )
    words = " ".join(words.split())
    return f"{continuation.ACCESS_REQUEST_PREFIX}({rec['id']}): {state}. {words}"


def use_text(rec: Mapping[str, Any], use: Mapping[str, Any]) -> str:
    words = "restarted." if use["state"] == "done" else why(use.get("code"))
    if use["state"] == "unknown":
        words = NOT_SURE
    state = {"done": "done", "unknown": "unknown"}.get(use["state"], "failed")
    return f"{continuation.ACCESS_REQUEST_PREFIX}({rec['id']}): {state}. restart: {words}"


# ---------------------------------------------------------------------------
# The log check: a job the broker ran that this server never asked for


def _known_ids(data: Mapping[str, Any]) -> set[str]:
    ids: set[str] = set()
    for rec in data["requests"].values():
        ids.update(x for x in (rec.get("run_id"), rec.get("window_id")) if x)
        ids.update(use["run_id"] for use in rec["uses"])
    return ids


async def file_alarm(row: Mapping[str, Any]) -> bool:
    """One task for the owner, due now so the phone rings. ``False`` retries at the next check."""
    settings = taskstore.Settings.from_env()
    if not settings.configured:
        _logger.warning("access requests: a job without a card, and no task store is configured")
        return False
    when = datetime.fromtimestamp(row["at"], UTC).strftime("%Y-%m-%d %H:%M UTC")
    due = (datetime.now(UTC) + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    notes = (
        f"The access broker's log has a {row['kind']} this server has no record of.\n\n"
        f"Job: {row['job']}\nTarget: {row['target']}\nTime: {when}\nId: {row['id']}\n\n"
        "If you did not expect it, change the broker's box key."
    )
    client = taskstore.TaskStoreClient(settings)
    try:
        made = await client.create_task(
            {
                "title": TASK_TITLE,
                "notes": notes,
                "kind": "task",
                "status": "open",
                "due_at": due,
                "reminder_at": due,
                "due_is_all_day": 0,
                "floating": 1,
                "important": 1,
                "urgent": 1,
                "origin_surface": taskstore.ORIGIN_SURFACE,
            }
        )
        if made.ok:
            return True
        # It may have landed: look before the next check files it again.
        listed_tasks = await client.list_tasks("open")
        rows = (listed_tasks.data or {}).get("tasks") if listed_tasks.ok else None
        return any(isinstance(t, dict) and t.get("notes") == notes for t in rows or [])
    finally:
        await client.aclose()


async def check_log(
    state: AccessState,
    now: float,
    alarm: Callable[[Mapping[str, Any]], Awaitable[bool]] = file_alarm,
) -> None:
    with state.locked() as data:
        log = data["log"]
        since = log.get("since")
        if type(since) not in (int, float):
            # A new or lost state file: an old row is not an alarm.
            data["log"] = {"since": now, "floor": now, "alarmed": {}}
            _logger.warning("access requests: no log state; checking the log from now")
            return
        floor = log.get("floor") or 0
    cursor, unfiled, seen = max(since - LOG_OVERLAP_S, floor), None, set()
    for _ in range(LOG_PAGES):
        try:
            got = await access_broker.call("GET", f"/v1/log?since={quote(str(int(cursor)))}")
        except access_broker.BrokerError as exc:
            _logger.warning("access requests: log not read (%s)", exc.code)
            return
        rows = got.get("rows")
        if not isinstance(rows, list):
            return
        for row in rows:
            if not (
                isinstance(row, dict)
                and isinstance(row.get("id"), str)
                and type(row.get("at")) in (int, float)
            ):
                continue
            cursor = max(cursor, row["at"])
            if row["at"] < floor:  # from before the state began: its record may be lost
                continue
            if row["id"] in seen:  # `since` is inclusive, so pages repeat rows
                continue
            seen.add(row["id"])
            with state.locked() as data:
                done = row["id"] in data["log"].get("alarmed", {})
                if done or row["id"] in _known_ids(data):
                    continue
            clean = {
                "id": secret_request.one_line(row["id"])[:64],
                "at": row["at"],
                **{
                    k: secret_request.one_line(str(row.get(k)))[:100]
                    for k in ("kind", "job", "target")
                },
            }
            if await alarm(clean):
                with state.locked() as data:
                    data["log"].setdefault("alarmed", {})[row["id"]] = row["at"]
            else:
                unfiled = min(unfiled or row["at"], row["at"])
        if got.get("more") is not True:
            break
    else:
        unfiled = min(unfiled or cursor, cursor)  # pages left: go on from here
    with state.locked() as data:
        data["log"]["since"] = unfiled if unfiled is not None else now
        data["log"]["alarmed"] = {
            k: v for k, v in data["log"].get("alarmed", {}).items() if now - v < KEEP_S
        }


# ---------------------------------------------------------------------------
# The loop


#: record -> (the chat its line goes to, or None and why it cannot go anywhere)
Route = secret_request.Route


def _due_use(state: AccessState, request_id: str, run_id: str) -> dict[str, Any] | None:
    """The restart whose line is due, read now: a route may have answered it since the tick
    read the records, and one still waiting answers it itself."""
    if run_id in _waiting:
        return None
    rec = find(state, request_id, time.time())
    use = next((u for u in rec["uses"] if u["run_id"] == run_id), None) if rec else None
    due = use and use["tell"] and use["state"] != "running" and use["tell_tries"] < TELL_TRIES
    return use if due else None


class AccessLoop:
    def __init__(
        self,
        *,
        route: Route,
        post: Callable[[str, str], Awaitable[tuple[int, str]]],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._route = route
        self._post = post
        self._clock = clock
        self._log_at = 0.0
        self.wake = asyncio.Event()

    async def tick(self) -> float:
        """Serve everything due; the seconds until something is due again."""
        state = shared_state()
        now = self._clock()
        await asyncio.to_thread(purge, state, now)
        on = access_broker.is_on()
        if on:
            for rec in records(state, now):
                await self._follow(state, rec)
            if now - self._log_at >= LOG_EVERY_S:
                self._log_at = now
                await check_log(state, now)
        pause = IDLE_S
        for rec in await asyncio.to_thread(records, state, self._clock()):
            if rec["state"] == "open":
                pause = min(pause, rec["asked_at"] + LIFE_S - self._clock())
            if on and (
                rec["state"] in ("running", "active")
                or any(u["state"] == "running" for u in rec["uses"])
            ):
                pause = min(pause, BUSY_S)
            if (rec["state"] in ENDED or rec["state"] == "active") and rec["told_state"] != rec[
                "state"
            ]:
                if rec["tell_tries"] < TELL_TRIES and not await self._tell(state, rec):
                    pause = min(pause, TELL_RETRY_S)
            for run_id in [u["run_id"] for u in rec["uses"] if u["tell"]]:
                use = _due_use(state, rec["id"], run_id)
                if use is not None:
                    if not await self._tell_use(state, rec, use):
                        pause = min(pause, TELL_RETRY_S)
        return max(0.1, pause)

    async def _follow(self, state: AccessState, rec: dict[str, Any]) -> None:
        """Look up what is running, and notice a window that closed by itself."""
        for use in rec["uses"]:
            if use["state"] == "running" and use["run_id"] not in _inflight:
                await _look_up_use(state, rec["id"], use["run_id"], use["at"])
        if rec["state"] == "running" and rec["id"] not in _inflight:
            await look_up(state, rec)
        elif rec["state"] == "active":
            try:
                got = await access_broker.call("GET", f"/v1/windows/{rec['window_id']}")
                _keep_window(state, rec, got, "active")
            except access_broker.BrokerError:
                over = rec["window"]["expires_at"]
                if self._clock() > over + RUNNING_MAX_S:
                    window = {**rec["window"], "ended_at": over, "ended_by": "expired"}
                    change(
                        state,
                        rec["id"],
                        "active",
                        state="ended",
                        window=window,
                        ended_at=over,
                    )

    async def _send(self, rec: Mapping[str, Any], text: str) -> tuple[bool, bool, str | None]:
        """``(told, nowhere to say it, the chat)``."""
        target, reason, status, body = None, None, 0, ""
        try:
            target, reason = await asyncio.to_thread(self._route, dict(rec))
            if target is not None:
                status, body = await self._post(target, text)
        except Exception as exc:  # noqa: BLE001 (it counts as a try, or it would repeat for ever)
            reason = type(exc).__name__
        told = 200 <= status < 300 and not compact_queue.denied_reason(body)
        if not told:
            _logger.warning("access request %s: not told (%s)", rec["id"], reason or status)
        return told, target is None and reason is not None, target

    async def _tell(self, state: AccessState, rec: dict[str, Any]) -> bool:
        told, nowhere, target = await self._send(rec, result_text(rec))
        with state.locked() as data:
            held = data["requests"].get(rec["id"])
            if held is not None and held["state"] == rec["state"]:
                held["tell_tries"] = TELL_TRIES if nowhere else held["tell_tries"] + 1
                if told:
                    held.update(told_at=self._clock(), told_in=target, told_state=rec["state"])
        return told

    async def _tell_use(
        self, state: AccessState, rec: dict[str, Any], use: Mapping[str, Any]
    ) -> bool:
        told, nowhere, _ = await self._send(
            {**rec, "session_id": use["session_id"]}, use_text(rec, use)
        )
        tries = TELL_TRIES if nowhere else use["tell_tries"] + 1
        _use(state, rec["id"], use["run_id"], tell_tries=tries, tell=not told)
        return told

    async def run(self) -> None:
        while True:
            self.wake.clear()
            pause = TELL_RETRY_S
            try:
                pause = await self.tick()
            except Exception:  # noqa: BLE001 (the loop must outlive one bad tick)
                _logger.warning("access requests: tick failed", exc_info=True)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.wake.wait(), timeout=pause)


_current: AccessLoop | None = None


def wake() -> None:
    if _current is not None:
        _current.wake.set()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global _current
    from ae_omni_policies import router, wakeups  # late: the router imports this module

    identity = merge_watch.OwnerIdentity()

    async def post(session_id: str, text: str) -> tuple[int, str]:
        return await compact_queue.post_event(app, identity, session_id, router._message(text))

    _current = AccessLoop(route=wakeups.live_route(identity), post=post)
    task = asyncio.get_running_loop().create_task(_current.run(), name="ae-access-requests")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        _current = None


#: No routes; included for its lifespan.
lifespan_router = APIRouter(lifespan=lifespan)
