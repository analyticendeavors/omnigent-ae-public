"""The master chat's morning brief: one fixed prompt, weekdays at the brief time (2026-11-28).

At the brief time (default 08:00, in the server's zone; ``AE_TASK_STORE_TZ``) on Monday to
Friday the server posts :data:`~ae_omni_policies.continuation.MORNING_BRIEF_TEXT` into each
user's master chat as that user, and the master chat's agent answers with the brief
(``agents/orchestrator/agent.yaml``). This replaced the steward's 08:00 run.

The threat it is built against: the server posts as the owner and the master chat's agent can
post to and start sessions, so the posted text holds nothing another session wrote. It is one
constant. Titles and reasons reach the agent only as tool results (``your_move``), cleaned.

One tick every :data:`TICK_S` seconds, for each entry of the master chat registry. A brief is
due when it is a weekday, the user's time is not ``off``, now is inside ``[time, time + 2h)``
and the state file holds no ``brief_date`` of today. Then, in order:

1. The master chat must still qualify as the routes require (``router._master_session_ok``:
   exists, not archived, top level, owned by the user). If not, nothing happens and the entry is
   kept. The loop's only registry change: with accounts on, ``entries(multi_user=True)`` drops the
   ``_single_user`` key and saves the file.
2. A master chat created at or after the brief time gets no brief from here (it gives its own on
   its first turn): ``brief_date`` is recorded with the result ``own brief``.
3. The host must be connected and the chat must not be mid-turn. Connected means the server's
   host registry holds the chat's host, the registry the events route uses to start a runner for
   a posted message. The chat's own runner may be offline, as an idle chat's is after a restart
   (2026-11-30). A chat with no host has nothing to start a runner on, so it needs its own runner
   seen within ``release.RUNNER_FRESH_S``. Running, waiting on a pop-up or host
   away: nothing this tick; the reason is remembered and, when the window ends, recorded as
   ``skipped: host away``, ``skipped: chat busy`` or ``skipped: pop-up open``.
4. ``brief_date`` and ``tries`` are written, then the prompt is posted. So a restart between the
   two loses that day's brief and never sends it twice.

Outcomes: a 2xx that is not a policy refusal is ``posted``. A definite refusal (status 400 or
more, or a 2xx body with ``denied`` true) clears ``brief_date`` and tries again on a later tick,
at most :data:`MAX_TRIES` a day, then records ``refused: <reason>``. No answer at all (status 0)
keeps ``brief_date``: the brief may be lost that day. The post waits :data:`POST_TIMEOUT_S`; when
the HTTP loopback still times out, whether the turn then runs is not known.

The state file is ``/data/ae-master-notes.json`` (``AE_MASTER_NOTES_FILE`` overrides; memory only
when ``/data`` is missing): ``{"version": 1, "users": {"<user key>": {"brief_date", "brief_result",
"tries", "tries_date", "tried_at"}}}`` plus the urgent notes' fields
(:mod:`ae_omni_policies.master_alerts`: ``notified``, ``named``, ``sent``, ``deploy``,
``note_at``, ``retry``, and the watcher's ``watch``), which the brief's own writes keep.
The loop is its only writer (temp file plus rename); a missing, empty, oversized or broken
file reads as empty.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, FastAPI

from ae_omni_policies import (
    auth,
    compact_queue,
    deploy_wrapup,
    master_alerts,
    master_chat,
    merge_watch,
    role_prefs,
)
from ae_omni_policies.continuation import MORNING_BRIEF_TEXT
from ae_omni_policies.release import RUNNER_FRESH_S
from ae_omni_policies.taskstore import Settings

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_MASTER_NOTES_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-master-notes.json"
#: A state file larger than this reads as empty.
MAX_FILE_BYTES = 1_000_000
TICK_S = 30.0
#: How long after the brief time a brief may still go out.
WINDOW = timedelta(hours=2)
#: Posts tried in a day when the server refuses.
MAX_TRIES = 3
#: Seconds between two tries of one day, so three tries do not go in one minute.
RETRY_GAP_S = 600.0
#: The brief's loopback timeout. For a chat whose runner is offline the events route can wait
#: about 50 s before it answers (10 s for the old runner, 10 s for the host's launch result,
#: 30 s for the new runner to connect).
POST_TIMEOUT_S = 60.0

_memory: dict[str, dict[str, Any]] = {}
_skips: dict[str, tuple[str, str]] = {}  # user key to (date, reason) seen while waiting
_app: FastAPI | None = None
_identity: merge_watch.OwnerIdentity | None = None


def state_path() -> Path | None:
    raw = (os.environ.get(STATE_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / DATA_FILE_NAME if DATA_DIR.is_dir() else None


def _read(path: Path | None) -> dict[str, dict[str, Any]]:
    """The ``users`` map; empty for a missing, empty, oversized or broken file."""
    if path is None:
        return {k: dict(v) for k, v in _memory.items()}
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            _logger.warning("master notes: %s is over the size cap; reading it as empty", path)
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        _logger.warning("master notes: %s is unreadable; reading it as empty", path)
        return {}
    users = raw.get("users") if isinstance(raw, dict) else None
    if not isinstance(users, dict):
        return {}
    return {str(k): dict(v) for k, v in users.items() if isinstance(v, dict)}


def _write(path: Path | None, users: dict[str, dict[str, Any]]) -> None:
    """Replace the file atomically; a failure is logged and ends this user's pass."""
    if path is None:
        _memory.clear()
        _memory.update(users)
        return
    tmp: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".ae-master-notes-", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "users": users}, handle, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError as exc:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
        _logger.warning(
            "master notes: could not write %s (%s); check the folder is writable", path, exc
        )
        raise


def _brief_start(today: date, hhmm: str, tz: ZoneInfo) -> datetime:
    hour, minute = (int(part) for part in hhmm.split(":"))
    return datetime(today.year, today.month, today.day, hour, minute, tzinfo=tz)


def _host_away(conv: Any) -> bool:
    """Whether a posted prompt has nowhere to run (see point 3 of the module docstring)."""
    if not conv.host_id:
        return time.time() - (conv.runner_last_seen or 0) > RUNNER_FRESH_S
    registry = getattr(getattr(_app, "state", None), "host_registry", None)
    return registry is None or registry.get(conv.host_id) is None


def _busy_reason(conv: Any) -> str | None:
    """Why *conv* cannot take the prompt now, or ``None`` when it can."""
    if _host_away(conv):
        return "host away"
    if deploy_wrapup.session_state(conv) == "busy":
        return "pop-up open" if (conv.pending_elicitation_count or 0) > 0 else "chat busy"
    return None  # idle, or failed: a new turn clears a failure


def _accounts_on() -> bool:
    """Whether missing credentials are denied, so the registry keys are real accounts.

    Upstream's own answer (``authentication_requires_identity``): false only for the single-user
    local runtime, where a request without an identity is the user ``local``. That is exactly
    when ``router._acl_user`` gives ``None`` and the routes register the master chat under
    ``_single_user``, so the two must agree. ``auth.provider()`` is never ``None`` and a
    single-user server runs it in ``header`` mode, so its mode name cannot tell them apart.
    """
    from omnigent.server.auth import authentication_requires_identity

    return authentication_requires_identity(auth.provider())


def _qualifies(key: str, session_id: str) -> bool:
    from ae_omni_policies import router

    who = None if key == master_chat.SINGLE_USER_KEY else key
    return router._master_session_ok(who, session_id)


async def _post(session_id: str) -> tuple[str, str]:
    """``("posted" | "refused" | "no answer", detail)`` for the brief prompt."""
    if _app is None or _identity is None:
        return "no answer", "off"
    body = {
        "type": "message",
        "data": {"role": "user", "content": [{"type": "input_text", "text": MORNING_BRIEF_TEXT}]},
    }
    status, detail = await compact_queue.post_event(
        _app, _identity, session_id, body, timeout=POST_TIMEOUT_S
    )
    if status == 0:
        return "no answer", detail
    if 200 <= status < 300:
        denied = compact_queue.denied_reason(detail)
        return ("posted", "") if denied is None else ("refused", f"denied by policy: {denied}")
    return "refused", f"HTTP {status}"


def _number(value: Any) -> float:
    """*value* when it is a real number (not a ``bool``), else 0, so a damaged row reads as new."""
    if not isinstance(value, int | float) or isinstance(value, bool):
        return 0.0
    try:
        number = float(value)
    except OverflowError:  # an integer of several hundred digits
        return 0.0
    return number if math.isfinite(number) else 0.0


def _short(reason: str) -> str:
    return " ".join(reason.split())[:80]


async def _one(key: str, session_id: str, now: datetime, tz: ZoneInfo, path: Path | None) -> None:
    from omnigent.runtime import get_conversation_store

    iso = now.date().isoformat()
    users = await asyncio.to_thread(_read, path)
    entry = users.get(key, {})
    if entry.get("brief_date") == iso or now.weekday() > 4:
        return
    if 0 <= now.timestamp() - _number(entry.get("tried_at")) < RETRY_GAP_S:
        return
    user = "local" if key == master_chat.SINGLE_USER_KEY else key
    at = await asyncio.to_thread(lambda: role_prefs.store().master_brief_at(user))
    if at is None:
        return
    start = _brief_start(now.date(), at, tz)
    if now < start:
        return

    def record(result: str, *, tries: int = 0, keep_date: bool = True) -> None:
        row: dict[str, Any] = {
            "brief_result": result,
            "tries": tries,
            "tries_date": iso,
            "tried_at": now.timestamp(),
        }
        if keep_date:
            row["brief_date"] = iso
        # The urgent notes' fields (``master_alerts``) live in the same row and survive a brief.
        row.update({k: entry[k] for k in master_alerts.ROW_FIELDS if k in entry})
        users[key] = row
        _write(path, users)

    from ae_omni_policies import master_mode

    if await asyncio.to_thread(master_mode.off, key):
        # Off (2026-12-03): today's brief is skipped, not held back for when Off ends.
        _skips.pop(key, None)
        await asyncio.to_thread(record, "skipped: off")
        _logger.info("master notes: brief for %s skipped: the master chat is Off", session_id)
        return
    if now >= start + WINDOW:
        seen = _skips.pop(key, None)
        if seen is not None and seen[0] == iso:
            await asyncio.to_thread(record, f"skipped: {seen[1]}")
            _logger.info("master notes: brief for %s skipped: %s", session_id, seen[1])
        return
    if not await asyncio.to_thread(_qualifies, key, session_id):
        return
    conv = await asyncio.to_thread(get_conversation_store().get_conversation, session_id)
    if conv is None:
        return
    if conv.created_at >= start.timestamp():
        await asyncio.to_thread(record, "own brief")
        _logger.info("master notes: brief for %s left to the chat's own first brief", session_id)
        return
    why = _busy_reason(conv)
    if why is not None:
        _skips[key] = (iso, why)
        return
    _skips.pop(key, None)  # an earlier blocked pass must not overwrite this attempt's result
    tries = (int(_number(entry.get("tries"))) if entry.get("tries_date") == iso else 0) + 1
    # Written before the post: a restart between the two loses the brief, never repeats it.
    await asyncio.to_thread(record, "posting", tries=tries)
    kind, detail = await _post(session_id)
    if kind == "posted":
        await asyncio.to_thread(record, "posted", tries=tries)
        _logger.info("master notes: brief posted for %s", session_id)
    elif kind == "refused":
        refusal = f"refused: {_short(detail)}"
        done = tries >= MAX_TRIES
        await asyncio.to_thread(lambda: record(refusal, tries=tries, keep_date=done))
        _logger.log(
            logging.WARNING if done else logging.INFO,
            "master notes: brief for %s %s (%s)",
            session_id,
            "gave up" if done else "refused, will retry",
            detail,
        )
    else:
        await asyncio.to_thread(record, f"no answer: {_short(detail)}", tries=tries)
        _logger.warning("master notes: no answer posting the brief for %s: %s", session_id, detail)


async def tick(*, now: datetime | None = None) -> None:
    """One pass over every registered master chat; a failure for one user never stops the rest."""
    tz = ZoneInfo(Settings.from_env().tz)
    moment = now.astimezone(tz) if now is not None else datetime.now(tz)
    path = state_path()
    multi_user = _accounts_on()
    registry = await asyncio.to_thread(lambda: master_chat.store().entries(multi_user=multi_user))
    for key, session_id in registry.items():
        try:
            await _one(key, session_id, moment, tz, path)
        except Exception:  # noqa: BLE001 (one user's pass must not stop the loop)
            _logger.warning(
                "master notes: the brief pass for %s failed", session_id, exc_info=True
            )
        try:
            await master_alerts.scan(key, session_id, moment, tz, path)
        except Exception:  # noqa: BLE001 (the urgent-note scan must not stop the loop either)
            _logger.warning(
                "master notes: the urgent-note scan for %s failed", session_id, exc_info=True
            )
        try:
            from ae_omni_policies import master_mode

            await master_mode.away_tick(key, session_id, moment.timestamp(), path, tz)
        except Exception:  # noqa: BLE001 (the Away pass must not stop the loop either)
            _logger.warning("master notes: the away pass for %s failed", session_id, exc_info=True)
    try:
        from ae_omni_policies import quiet_runs

        if _app is not None and _identity is not None:
            await quiet_runs.tick(registry, app=_app, identity=_identity)
    except Exception:  # noqa: BLE001 (the quiet runs pass must not stop the loop either)
        _logger.warning("master notes: the quiet runs pass failed", exc_info=True)
    master_alerts.forget_except(registry)


async def _loop() -> None:
    while True:
        try:
            await tick()
        except Exception:  # noqa: BLE001 (a failed pass must not end the loop for good)
            _logger.warning(
                "master notes: a brief pass failed; the next one is in %ss", TICK_S, exc_info=True
            )
        await asyncio.sleep(TICK_S)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the brief loop for the life of the server."""
    global _app, _identity
    _app, _identity = app, merge_watch.OwnerIdentity()
    task = asyncio.get_running_loop().create_task(_loop())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        _app = _identity = None


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = ["lifespan_router", "state_path", "tick"]
