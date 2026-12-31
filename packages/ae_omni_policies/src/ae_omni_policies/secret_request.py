"""Secret requests: an agent asks for a key by name, the owner types it in that chat (2026-12-16).

The value goes from the owner's browser through the server to the host service
(:mod:`ae_omni_policies.secret_store_bridge`), which writes it to Key Vault, in the one HTTP
call. This module never stores, queues, logs or posts it: a record holds the name, the reason,
the state and which vault version the owner was shown.

Config: :data:`SOCKET_ENV` (default :data:`DEFAULT_SOCKET`). The feature is off when the socket's
folder is not there, so a box without the container mount shows nothing.

State: its own locked JSON file (``/data/ae-secret-requests.json``, :data:`STATE_FILE_ENV`
overrides it, empty means memory only). States: ``open``, ``saving``, then ``stored``,
``declined``, ``expired`` (24 hours open) or ``unknown`` (a write whose answer never came; it is
never retried by itself). A refused value or a failed write returns to ``open``.

The loop expires old requests and posts one line into the chat for each that ended. The end is
saved before the line is posted, so a restart carries on; a line whose post is in doubt is
posted again.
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
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, FastAPI

from ae_omni_policies import compact_queue, continuation, merge_watch, preset_runs

_logger = logging.getLogger(__name__)

SOCKET_ENV = "AE_SECRET_STORE_SOCKET"
DEFAULT_SOCKET = "/run/ae-secret-store/store.sock"
STATE_FILE_ENV = "AE_SECRET_REQUESTS_STATE_FILE"
STATE_FILE_NAME = "ae-secret-requests.json"

NOT_SET_UP = "Secret requests are not set up"
NOT_SURE = "Not sure it was stored, check before asking again."

OPEN = ("open", "saving")
ENDED = ("stored", "declined", "expired", "unknown")

#: The host service's fixed codes, as the owner and the agent read them.
HOST_WORDS = {
    "not_reachable": "The vault could not be reached; nothing was written. Try again.",
    "refused": "The vault refused the write; nothing was written.",
    "soft_deleted": "That name is deleted but recoverable in the vault. Recover or purge it "
    "first; nothing was written.",
    "changed": "The secret changed in the vault since this was asked; nothing was written. "
    "Check what it replaces and save again.",
    "too_long": "The vault says the value is too long; nothing was written.",
    "invalid": "The host service refused the name or value; nothing was written.",
    "timeout": NOT_SURE,
}

REASON_MAX = 280
MAX_OPEN_PER_CHAT = 3
LIFE_S = 24 * 3600.0
KEEP_S = 30 * 24 * 3600.0
MAX_RECORDS = 500
LIST_MAX = 20
TELL_RETRY_S = 15.0
TELL_TRIES = 5
IDLE_S = 300.0
CHECK_TIMEOUT_S = 30.0
# Over the host service's own worst case, 75 s: 15 s behind another write, a check of 20 s and a
# write of 40 s. It answers "nothing was written" when the queue is longer (test_secret_request).
STORE_TIMEOUT_S = 90.0

_transport: httpx.AsyncBaseTransport | None = None


class HostError(Exception):
    """One of :data:`HOST_WORDS`' codes; ``changed`` also has what the host saw (*seen*)."""

    def __init__(self, code: str, seen: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.seen = seen


def reset(transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Forget the shared state; tests also set the transport (``None`` is the real socket)."""
    global _transport, _shared
    _transport = transport
    _shared = None


def socket_path() -> str:
    path = os.environ.get(SOCKET_ENV, "").strip()
    return path if path.startswith("/") else DEFAULT_SOCKET


def is_on() -> bool:
    return _transport is not None or os.path.isdir(os.path.dirname(socket_path()))


def one_line(text: str) -> str:
    """*text* as one line without control or direction characters, capped."""
    kept = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(kept.split())[:REASON_MAX]


# ---------------------------------------------------------------------------
# The host service


async def _ask_host(path: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
    """The service's answer. An error after the request may have left is ``timeout``; its
    exception is never logged or chained, because it holds the request and so the value."""
    transport = _transport or httpx.AsyncHTTPTransport(uds=socket_path())
    code, seen = "timeout", None
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout) as client:
            response = await client.post(f"http://secret-store{path}", json=body)
        answer = response.json()
        if response.status_code == 200 and isinstance(answer, dict):
            if "error" not in answer:
                return answer
            code = answer["error"] if answer["error"] in HOST_WORDS else "timeout"
            seen = answer.get("seen")
    except (httpx.ConnectError, httpx.ConnectTimeout):
        code = "not_reachable"  # never connected: nothing was sent
    except Exception as exc:  # noqa: BLE001 (the class only)
        _logger.warning("secret store %s failed: %s", path, type(exc).__name__)
    if code == "changed":
        raise HostError(code, _facts(seen))
    raise HostError(code)


def _facts(answer: Any) -> dict[str, Any]:
    """The host's ``{exists, updated_at, version}``, or :class:`HostError` for another shape."""
    if not isinstance(answer, dict) or not isinstance(answer.get("exists"), bool):
        raise HostError("not_reachable")
    updated, version = answer.get("updated_at"), answer.get("version")
    return {
        "exists": answer["exists"],
        "updated_at": updated if isinstance(updated, str) else None,
        "version": version if isinstance(version, str) else None,
    }


async def check(name: str) -> dict[str, Any]:
    """``{exists, updated_at, version}``, or :class:`HostError`; nothing is written."""
    try:
        answer = await _ask_host("/check", {"name": name}, CHECK_TIMEOUT_S)
    except HostError as exc:
        code = "not_reachable" if exc.code == "timeout" else exc.code
        raise HostError(code) from None
    return _facts(answer)


async def store(name: str, value: str, expect_version: str | None) -> None:
    """Write through the host service once, or :class:`HostError`."""
    body = {"name": name, "value": value, "expect_version": expect_version}
    answer = await _ask_host("/store", body, STORE_TIMEOUT_S)
    if answer.get("ok") is not True:
        raise HostError("timeout")


# ---------------------------------------------------------------------------
# State


def _valid(key: str, rec: Any) -> bool:
    return (
        isinstance(rec, dict)
        and rec.get("id") == key
        and rec.get("state") in OPEN + ENDED
        and all(isinstance(rec.get(k), str) for k in ("session_id", "name", "reason"))
        and type(rec.get("asked_at")) in (int, float)
    )


class SecretState(preset_runs.StateFile):
    """``{"requests": {id: record}}``; a record of the wrong shape is dropped on read."""

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"requests": {}}

    def _clean(self, data: dict[str, Any]) -> dict[str, Any]:
        data["requests"] = {k: v for k, v in data["requests"].items() if _valid(k, v)}
        return data


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    env = environ if environ is not None else os.environ
    if STATE_FILE_ENV in env:
        raw = (env[STATE_FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: SecretState | None = None


def shared_state() -> SecretState:
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = SecretState(path)
    return _shared


def records(state: SecretState, now: float) -> list[dict[str, Any]]:
    """Every record, newest first (copies). An open one past its 24 hours ends here."""
    with state.locked() as data:
        for rec in data["requests"].values():
            if rec["state"] == "open" and now - rec["asked_at"] >= LIFE_S:
                rec.update(state="expired", ended_at=now, error=None)
        rows = json.loads(json.dumps(list(data["requests"].values())))
    return sorted(rows, key=lambda r: -r["asked_at"])


def find(state: SecretState, request_id: str, now: float) -> dict[str, Any] | None:
    return next((r for r in records(state, now) if r["id"] == request_id), None)


def add(
    state: SecretState,
    *,
    session_id: str,
    owner: str | None,
    name: str,
    reason: str,
    seen: Mapping[str, Any],
    now: float,
) -> dict[str, Any]:
    rec = {
        "id": secrets.token_hex(16),
        "session_id": session_id,
        "owner": owner,
        "name": name,
        "reason": reason,
        "state": "open",
        "exists": seen["exists"],
        "updated_at": seen["updated_at"],
        "version": seen["version"],
        "asked_at": now,
        "ended_at": None,
        "error": None,
        "told_at": None,
        "told_in": None,
        "tell_tries": 0,
    }
    with state.locked() as data:
        data["requests"][rec["id"]] = rec
    return rec


def move(
    state: SecretState,
    request_id: str,
    was: str,
    to: str,
    now: float,
    error: str | None = None,
    seen: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Change a record from state *was* to *to* under the lock: the record, or ``None`` when it
    was not in *was* (so a double tap claims it once)."""
    with state.locked() as data:
        rec = data["requests"].get(request_id)
        if rec is None or rec["state"] != was:
            return None
        rec.update(state=to, error=error, ended_at=now if to in ENDED else None)
        if seen is not None:
            rec.update(seen)
        return dict(rec)


def recover(state: SecretState, now: float) -> None:
    """A write that was running when the server stopped has an unknown end."""
    for rec in records(state, now):
        if rec["state"] == "saving":
            move(state, rec["id"], "saving", "unknown", now, NOT_SURE)


def purge(state: SecretState, now: float) -> None:
    ended = [r for r in records(state, now) if r["state"] in ENDED]
    gone = [
        r["id"] for i, r in enumerate(ended) if i >= MAX_RECORDS or now - r["asked_at"] > KEEP_S
    ]
    if gone:
        with state.locked() as data:
            for request_id in gone:
                data["requests"].pop(request_id, None)


def _epoch(text: object) -> float | None:
    """The vault's ISO time as epoch seconds, like every other time on a row."""
    try:
        when = datetime.fromisoformat(text) if isinstance(text, str) else None
        return when.timestamp() if when is not None and when.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def listed(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*rows* (newest first) cut to :data:`LIST_MAX`: the finished ones give way, never an open
    one."""
    room = max(0, LIST_MAX - sum(r["state"] in OPEN for r in rows))
    ended = [r["id"] for r in rows if r["state"] in ENDED][:room]
    return [r for r in rows if r["state"] in OPEN or r["id"] in ended]


def public(rec: Mapping[str, Any]) -> dict[str, Any]:
    """A row as the page reads it: never a vault address or version."""
    return {
        "id": rec["id"],
        "name": rec["name"],
        "reason": rec["reason"],
        "state": rec["state"],
        "replaces": {"updated_at": _epoch(rec.get("updated_at"))} if rec.get("exists") else None,
        "asked_at": rec["asked_at"],
        "ended_at": rec.get("ended_at"),
        "error": rec.get("error"),
    }


# ---------------------------------------------------------------------------
# The chat line and the loop


def result_text(rec: Mapping[str, Any]) -> str:
    """The one line posted into the chat. The name passed the name rule, so it needs no quoting."""
    name = rec["name"]
    words = {
        "stored": f"stored. {name} is in the vault; read it with the usual vault command.",
        "declined": f"declined. {name} was not stored. Do not ask again unless the owner says so.",
        "expired": f"expired. {name} was not stored; nobody saved it in 24 hours.",
        "unknown": f"unknown. Not sure {name} was stored; check the vault before asking again.",
    }[rec["state"]]
    return f"{continuation.SECRET_REQUEST_PREFIX}({rec['id']}): {words}"


#: record -> (the chat its line goes to, or None and why it cannot go anywhere)
Route = Callable[[dict[str, Any]], tuple[str | None, str | None]]


class SecretLoop:
    """Expires requests and tells each chat how its own ended. *route* finds the chat, *post*
    sends the line and answers ``(status, body)``."""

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
        self.wake = asyncio.Event()

    async def tick(self) -> float:
        """Serve everything due; the seconds until something is due again."""
        state = shared_state()
        await asyncio.to_thread(purge, state, self._clock())
        pause = IDLE_S
        for rec in await asyncio.to_thread(records, state, self._clock()):
            if rec["state"] == "open":
                pause = min(pause, rec["asked_at"] + LIFE_S - self._clock())
            if rec["state"] not in ENDED or rec.get("told_at"):
                continue
            if int(rec.get("tell_tries") or 0) >= TELL_TRIES:
                continue
            if not await self._tell(state, rec):
                pause = min(pause, TELL_RETRY_S)
        return max(0.1, pause)

    async def _tell(self, state: SecretState, rec: dict[str, Any]) -> bool:
        target, why, status, body = None, None, 0, ""
        try:
            target, why = await asyncio.to_thread(self._route, rec)
            if target is not None:
                status, body = await self._post(target, result_text(rec))
        except Exception as exc:  # noqa: BLE001 (it counts as a try, or it would repeat for ever)
            why = type(exc).__name__
        told = 200 <= status < 300 and not compact_queue.denied_reason(body)
        if not told:
            _logger.warning("secret request %s: not told (%s)", rec["id"], why or status)
        with state.locked() as data:
            held = data["requests"].get(rec["id"])
            if held is not None:
                held["tell_tries"] = int(held.get("tell_tries") or 0) + 1
                if told:
                    held.update(told_at=self._clock(), told_in=target)
                elif target is None and why is not None:
                    held["tell_tries"] = TELL_TRIES  # nowhere to say it
        return told

    async def run(self) -> None:
        while True:
            # Cleared before the tick reads the state, so an end during it is not missed.
            self.wake.clear()
            pause = TELL_RETRY_S
            try:
                pause = await self.tick()
            except Exception:  # noqa: BLE001 (the loop must outlive one bad tick)
                _logger.warning("secret requests: tick failed", exc_info=True)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.wake.wait(), timeout=pause)


_current: SecretLoop | None = None


def wake() -> None:
    """Tell the loop a request was filed or ended."""
    if _current is not None:
        _current.wake.set()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global _current
    from ae_omni_policies import router, wakeups  # late: the router imports this module

    identity = merge_watch.OwnerIdentity()

    async def post(session_id: str, text: str) -> tuple[int, str]:
        return await compact_queue.post_event(app, identity, session_id, router._message(text))

    await asyncio.to_thread(recover, shared_state(), time.time())
    # Always on: a request that ended before the socket went away is still told.
    _current = SecretLoop(route=wakeups.live_route(identity), post=post)
    task = asyncio.get_running_loop().create_task(_current.run(), name="ae-secret-requests")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):  # not the task's old error
            await task
        _current = None


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)
