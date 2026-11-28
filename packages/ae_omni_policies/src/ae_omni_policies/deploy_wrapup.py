"""A wrap-up call before an automatic deploy (2026-11-27).

A deploy restarts the server and the host, which cuts every turn in flight. Until now
``deploy/auto-update.sh`` waited up to two hours for the box to go quiet and then went ahead
over whoever was still mid-turn. The wrap-up replaces most of that wait with a call: each
working native session is told once, on its next tool result, that a restart is coming at
about HH:MM and that it should finish the step it is on, save its notes and end its turn. The
deploy goes when no session is mid-turn, or 20 minutes after the call. After the restart each
session that stopped for it gets one message saying to carry on.

Three files, one writer each, so two processes never rewrite the same file:

- The control file (``/data/ae-deploy-wrapup.json``, :data:`CONTROL_FILE_ENV` overrides) is
  written only by this module's CLI, which ``auto-update.sh`` runs through ``compose exec``:
  ``{"version": 1, "key", "since", "deadline", "state": "waiting" | "done", "result",
  "done_at"}``. ``key`` is the running release tag the wait is for.
- The told file (``/data/ae-deploy-wrapup-sessions.json``, :data:`TOLD_FILE_ENV` overrides) is
  written only by the server: which sessions were told and when, and which were woken and when.
  It belongs to one release (``wrapup`` is the release key), so a second ``start`` for the same
  release keeps who was told.
- The ready file (``/data/ae-deploy-wrapup-ready.json``, :data:`READY_FILE_ENV` overrides) is
  written only by the server's loop every :data:`POLL_S` seconds: whether the policy store holds
  an enabled ``ae_deploy_wrapup`` row. ``start`` prints ``ok`` only when that file is fresh and
  says yes; otherwise it prints ``off`` and the script keeps its two hour wait, because a call
  nobody can hear must not shorten the wait.

Every write is a temp file plus an atomic rename. Without ``/data`` and without an override
the control file does not exist (the CLI exits 2, the policy stays silent) and the told file
is kept in memory.

The call is the policy :func:`wrapup_note`, at the tool-result phase. While the control state
is ``waiting`` and the deadline has not passed it answers ``ALLOW`` with
``data={"ae_note": <fixed sentence>}``, once per session per turn (a turn edge from
``omnigent.server.ae_turn_edges`` re-arms it), and only for claude-native and codex-native
sessions: an SDK harness would replace the tool output with the marker. The control file is
re-read only when its modification time changes. A clean point is a turn ending, as the server
already sees it; there is no tool or label a session could claim it with. Any error inside the
policy answers a plain ``ALLOW``.

The wake is a server lifespan loop (:func:`lifespan`, every :data:`POLL_S` seconds). Once the
control state is ``done`` it posts one fixed text (:mod:`ae_omni_policies.continuation`) as the
owner to each told session whose turn has ended, writing ``woken_at`` before the post so a
restart in the middle never posts twice. After a deploy (``ok`` or ``failed``) it skips a
session that carries ``ae.autoresume``, because auto-resume already revived it. A session still
mid-turn on the first look after the result is marked as not woken (it never stopped for the
call). A state still ``waiting`` :data:`EXPIRY_S` after the deadline (a stopped timer, a hold
nobody reported) counts as postponed and sends the postponed text.

The 20 minutes apply to every session, a session waiting on a pop-up included. Sessions that
cannot hear the call (SDK harnesses, a turn inside one long tool call, a pop-up nobody
answered) are cut at the deadline and revived by auto-resume. If any part cannot run,
``auto-update.sh`` keeps its two hour wait.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI
from omnigent.policies.schema import PolicyEvent, PolicyResponse

from ae_omni_policies import compact_queue, labels, merge_watch
from ae_omni_policies.continuation import (
    WRAPUP_DONE_TEXT,
    WRAPUP_FAILED_TEXT,
    WRAPUP_POSTPONED_TEXT,
)

_logger = logging.getLogger(__name__)

CONTROL_FILE_ENV = "AE_DEPLOY_WRAPUP_FILE"
TOLD_FILE_ENV = "AE_DEPLOY_WRAPUP_TOLD_FILE"
READY_FILE_ENV = "AE_DEPLOY_WRAPUP_READY_FILE"
#: The handler the policy row names in the store.
HANDLER = "ae_omni_policies.deploy_wrapup.wrapup_note"
#: ``start`` trusts a ready file this young (the loop rewrites it every POLL_S).
READY_FRESH_S = 60
DATA_DIR = Path("/data")
CONTROL_FILE_NAME = "ae-deploy-wrapup.json"
TOLD_FILE_NAME = "ae-deploy-wrapup-sessions.json"
READY_FILE_NAME = "ae-deploy-wrapup-ready.json"
#: Harnesses whose tool results carry ``ae_note`` as context; every other one gets no data.
NATIVE_HARNESSES = frozenset({"claude-native", "codex-native"})
#: Results ``done`` takes, and the text each sends after the restart.
RESULTS = ("ok", "failed", "held")
TEXTS = {"ok": WRAPUP_DONE_TEXT, "failed": WRAPUP_FAILED_TEXT, "held": WRAPUP_POSTPONED_TEXT}
#: A wait still open this long after its deadline is treated as postponed. A pass that starts
#: at the deadline can still pull, dump, restart and wait for health, and the auto-update unit
#: kills a pass at 45 minutes (``TimeoutStartSec=45min`` in
#: ``deploy/systemd/user/ae-omnigent-auto-update.service``): 2700 s, plus 300 s of margin.
EXPIRY_S = 3000
#: How often the wake loop looks, and the tries a post gets.
POLL_S = 15.0
POST_TRIES = 3
#: A wake the server refuses outright (a full slot cap) is tried on this many ticks, then dropped.
WAKE_TRIES = 3
RETRY_WAIT_S = 5.0
#: A deploy that finished more than this long ago is not shown as recent.
RECENT_S = 3600
_MAX_EPOCH_S = 10**11

#: The line a session is told. ``{clock}`` is the deadline as ``HH:MM`` UTC.
NOTE_TEXT = (
    "Deploy notice: the box restarts for a release at about {clock} UTC, and that cuts any turn "
    "still running. Finish the step you are on, save your notes, and end your turn at a clean "
    "point before then."
)

_ALLOW: PolicyResponse = {"result": "ALLOW"}


def _clock(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, UTC).strftime("%H:%M")


def _atomic_write(path: Path, body: Mapping[str, Any]) -> None:
    """Write *body* as JSON to *path* through a temp file and an atomic rename."""
    tmp: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".ae-deploy-wrapup-", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(body, handle, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
        raise


def _epoch(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < _MAX_EPOCH_S


# ── the control file (the CLI writes it) ───────────────────────────────────


def control_path() -> Path | None:
    """The control file: the override, else ``/data`` when it is a directory, else nowhere."""
    raw = (os.environ.get(CONTROL_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / CONTROL_FILE_NAME if DATA_DIR.is_dir() else None


def parse_control(raw: object) -> dict[str, Any]:
    """A stored control record, checked; raises ValueError with the reason when it is not one."""
    if not isinstance(raw, dict):
        raise ValueError("not a wrap-up control file (expected a JSON object)")
    if raw.get("version") != 1:
        raise ValueError(f"unknown version {raw.get('version')!r} (expected 1)")
    key = raw.get("key")
    if not isinstance(key, str) or not key.strip() or any(c.isspace() for c in key):
        raise ValueError(f"key is {key!r}, not a release tag")
    for name in ("since", "deadline"):
        if not _epoch(raw.get(name)):
            raise ValueError(f"{name} is {raw.get(name)!r}, not whole epoch seconds")
    if raw.get("state") not in ("waiting", "done"):
        raise ValueError(f"state is {raw.get('state')!r}, not waiting or done")
    result = raw.get("result")
    if raw["state"] == "done" and result not in RESULTS:
        raise ValueError(f"result is {result!r}, not one of {RESULTS}")
    return raw


def read_control(path: Path | None = None) -> dict[str, Any] | None:
    """The control record, ``None`` when there is no file; raises ValueError for a bad one."""
    where = path if path is not None else control_path()
    if where is None:
        return None
    try:
        text = where.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError(f"could not read {where}: {exc}") from exc
    try:
        return parse_control(json.loads(text))
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from exc


_cache_lock = threading.Lock()
_cache: tuple[str | None, int, int, int, dict[str, Any] | None] | None = None


def cached_control() -> dict[str, Any] | None:
    """The control record through a modification-time cache; ``None`` on any problem.

    The file is read only when its mtime, size or inode changed since the last read, so a tool
    result costs one ``stat``. A missing or broken file reads as ``None``.
    """
    global _cache
    path = control_path()
    if path is None:
        return None
    try:
        info = path.stat()
    except OSError:
        with _cache_lock:
            _cache = None
        return None
    stamp = (str(path), info.st_mtime_ns, info.st_size, info.st_ino)
    with _cache_lock:
        if _cache is not None and _cache[:4] == stamp:
            return _cache[4]
    try:
        record: dict[str, Any] | None = read_control(path)
    except ValueError:
        record = None
    with _cache_lock:
        _cache = (*stamp, record)
    return record


def reset_cache() -> None:
    """Forget the cached control record (tests change the file between cases)."""
    global _cache
    with _cache_lock:
        _cache = None


def ready_path() -> Path | None:
    """The ready file: the override, else ``/data`` when it is a directory, else nowhere."""
    raw = (os.environ.get(READY_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / READY_FILE_NAME if DATA_DIR.is_dir() else None


def is_ready(now: int) -> bool:
    """Whether the server said, within :data:`READY_FRESH_S`, that the policy row is enabled."""
    path = ready_path()
    if path is None:
        return False
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(raw, dict) or raw.get("ready") is not True or not _epoch(raw.get("at")):
        return False
    return 0 <= now - int(raw["at"]) <= READY_FRESH_S


def policy_enabled(policies: Any) -> bool:
    """Whether *policies* (the store's global rows) hold an enabled row for :data:`HANDLER`."""
    return any(
        getattr(row, "handler", None) == HANDLER and getattr(row, "enabled", False) is True
        for row in policies
    )


def publish_ready(now: int | None = None) -> bool:
    """Server only: write whether the store holds an enabled row; returns what was written.

    An unreadable store or no store writes ``False``, so ``start`` prints ``off``.
    """
    from ae_omni_policies import slot_limit

    at = int(time.time()) if now is None else now
    ready = False
    try:
        store = slot_limit.current_store()
        ready = store is not None and policy_enabled(store.list_defaults())
    except Exception:  # noqa: BLE001 (an unreadable store means the call cannot be heard)
        _logger.warning("deploy wrap-up: could not read the policy store", exc_info=True)
    path = ready_path()
    if path is not None:
        try:
            _atomic_write(path, {"version": 1, "at": at, "ready": ready})
        except OSError:
            _logger.warning("deploy wrap-up: could not write %s", path, exc_info=True)
            return False
    return ready


def _usage() -> int:
    print(
        "usage: python -m ae_omni_policies.deploy_wrapup "
        "start <key> <since> <deadline> | status | done ok|failed|held",
        file=sys.stderr,
    )
    return 2


def _start(args: list[str], now: int) -> int:
    if len(args) != 3:
        return _usage()
    key, since_s, deadline_s = args
    if not (since_s.isdigit() and deadline_s.isdigit()):
        print("ae deploy wrapup: since and deadline must be whole epoch seconds", file=sys.stderr)
        return 2
    since, deadline = int(since_s), int(deadline_s)
    record = {
        "version": 1,
        "key": key,
        "since": since,
        "deadline": deadline,
        "state": "waiting",
        "result": None,
        "done_at": None,
    }
    try:
        parse_control(record)
    except ValueError as exc:
        print(f"ae deploy wrapup: {exc}", file=sys.stderr)
        return 2
    path = control_path()
    if path is None:
        print("ae deploy wrapup: no /data folder and no override file", file=sys.stderr)
        return 2
    if not is_ready(now):
        print(
            "ae deploy wrapup: the server does not report an enabled ae_deploy_wrapup policy "
            "(add it in Settings > Global Policies, handler "
            f"{HANDLER}); the wait keeps its long limit",
            file=sys.stderr,
        )
        print("off")
        return 0
    try:
        current = read_control(path)
    except ValueError:
        current = None  # a broken file is replaced by a good one
    if (
        current is not None
        and current["state"] == "waiting"
        and current["key"] == key
        and current["since"] == since
    ):
        print("ok already")
        return 0
    try:
        _atomic_write(path, record)
    except OSError as exc:
        print(f"ae deploy wrapup: could not write {path}: {exc}", file=sys.stderr)
        return 2
    print("ok")
    return 0


def _status() -> int:
    try:
        record = read_control()
    except ValueError as exc:
        print(f"ae deploy wrapup: {exc}", file=sys.stderr)
        return 2
    if record is None:
        print("none")
    elif record["state"] == "waiting":
        print(f"waiting {record['key']} {record['since']} {record['deadline']}")
    else:
        print(f"done {record['result']} {record['key']} {record['done_at'] or 0}")
    return 0


def _done(args: list[str], now: int) -> int:
    if len(args) != 1 or args[0] not in RESULTS:
        return _usage()
    path = control_path()
    if path is None:
        print("ae deploy wrapup: no /data folder and no override file", file=sys.stderr)
        return 2
    try:
        current = read_control(path)
    except ValueError as exc:
        print(f"ae deploy wrapup: {exc}", file=sys.stderr)
        return 2
    if current is None or current["state"] != "waiting":
        print("none")
        return 0
    try:
        _atomic_write(path, {**current, "state": "done", "result": args[0], "done_at": now})
    except OSError as exc:
        print(f"ae deploy wrapup: could not write {path}: {exc}", file=sys.stderr)
        return 2
    print("ok")
    return 0


def main(argv: list[str] | None = None, *, now: int | None = None) -> int:
    """The CLI ``deploy/auto-update.sh`` runs; one line on stdout and exit 0, or exit 2.

    ``start <key> <since> <deadline>`` prints ``ok`` (a new wait; also when it replaces a wait
    for another key or start time) or ``ok already`` (the same wait is open), or ``off`` and
    writes nothing when the server does not report an enabled policy row. ``status`` prints
    ``none``, ``waiting <key> <since> <deadline>`` or ``done <result> <key> <epoch>``.
    ``done <ok|failed|held>`` ends an open wait with that result and prints ``ok``, or ``none``
    when no wait is open. A file or write problem is a reason on stderr and exit 2.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    at = int(time.time()) if now is None else now
    if not args:
        return _usage()
    verb, rest = args[0], args[1:]
    if verb == "start":
        return _start(rest, at)
    if verb == "status" and not rest:
        return _status()
    if verb == "done":
        return _done(rest, at)
    return _usage()


# ── the told file (the server writes it) ───────────────────────────────────

_told_lock = threading.RLock()
_told_memory: dict[str, Any] | None = None
#: Sessions told in their current turn. A turn edge removes the session.
_told_turn: set[str] = set()


def told_path() -> Path | None:
    raw = (os.environ.get(TOLD_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / TOLD_FILE_NAME if DATA_DIR.is_dir() else None


def wrapup_id(control: Mapping[str, Any]) -> str:
    """The id that ties the told file to one release (a new ``since`` keeps the rows)."""
    return str(control["key"])


def read_told(control: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The sessions told for *control*'s wrap-up; ``{}`` for another wrap-up or a bad file."""
    with _told_lock:
        path = told_path()
        raw: object
        if path is None:
            raw = _told_memory
        else:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        if not isinstance(raw, dict) or raw.get("wrapup") != wrapup_id(control):
            return {}
        sessions = raw.get("sessions")
        if not isinstance(sessions, dict):
            return {}
        return {
            str(sid): dict(row)
            for sid, row in sessions.items()
            if isinstance(row, dict) and _epoch(row.get("told_at"))
        }


def _save_told(control: Mapping[str, Any], sessions: dict[str, dict[str, Any]]) -> None:
    global _told_memory
    body = {"version": 1, "wrapup": wrapup_id(control), "sessions": sessions}
    path = told_path()
    if path is None:
        _told_memory = body
    else:
        _atomic_write(path, body)


def reset_told() -> None:
    """Forget every in-memory record (tests)."""
    global _told_memory
    with _told_lock:
        _told_memory = None
        _told_turn.clear()


def record_told(
    control: Mapping[str, Any], session_id: str, now: int, autoresume: str | None = None
) -> None:
    """Note that *session_id* was told in the wrap-up *control* describes.

    :param autoresume: The session's ``ae.autoresume`` value now (``""`` for none), kept so the
        wake can tell a label this restart wrote from an old one; ``None`` when unknown.
    """
    with _told_lock:
        sessions = read_told(control)
        row = sessions.get(session_id, {})
        sessions[session_id] = {**row, "told_at": now}
        row = sessions[session_id]
        # Told again in a new turn: it owes a wake after the restart.
        for stale in ("woken_at", "skipped", "tries"):
            row.pop(stale, None)
        if autoresume is None:
            row.pop("autoresume", None)
        else:
            row["autoresume"] = autoresume
        _save_told(control, sessions)


def refuse_wake(control: Mapping[str, Any], session_id: str, now: int) -> bool:
    """A wake the server refused: clear ``woken_at`` for another try; ``False`` after the last.

    The third refusal keeps ``woken_at`` and marks the session with the reason.
    """
    with _told_lock:
        sessions = read_told(control)
        row = sessions.get(session_id)
        if row is None:
            return False
        row["tries"] = int(row.get("tries") or 0) + 1
        if row["tries"] >= WAKE_TRIES:
            row["woken_at"] = now
            row["skipped"] = f"refused {WAKE_TRIES} times"
            _save_told(control, sessions)
            return False
        row.pop("woken_at", None)
        _save_told(control, sessions)
        return True


def mark_woken(
    control: Mapping[str, Any], session_id: str, now: int, *, skipped: str | None = None
) -> None:
    """Write ``woken_at`` for *session_id* (before posting to it)."""
    with _told_lock:
        sessions = read_told(control)
        row = sessions.get(session_id)
        if row is None:
            return
        row["woken_at"] = now
        if skipped:
            row["skipped"] = skipped
        _save_told(control, sessions)


# ── the call: a tool-result policy ─────────────────────────────────────────


def wrapup_note(event: PolicyEvent) -> PolicyResponse | None:
    """Tool-result policy: carry the wrap-up call to a native session once per turn.

    :param event: The policy event.
    :returns: ``ALLOW`` with ``data={"ae_note": ...}`` the first time a native session's tool
        result comes in while a wrap-up is waiting and its deadline has not passed; a plain
        ``ALLOW`` otherwise, and on any error.
    """
    session = ""
    try:
        if event.get("type") != "tool_result":
            return _ALLOW
        context = event.get("context") or {}
        if context.get("harness") not in NATIVE_HARNESSES:
            return _ALLOW
        session = str(context.get("conversation_id") or "")
        if not session:
            return _ALLOW
        control = cached_control()
        now = int(time.time())
        if control is None or control["state"] != "waiting" or now >= control["deadline"]:
            return _ALLOW
        with _told_lock:
            if session in _told_turn:
                return _ALLOW
            _told_turn.add(session)
        try:
            record_told(control, session, now, _autoresume_of(session))
        except OSError:
            # A session that cannot be recorded cannot be woken, so it is not told.
            with _told_lock:
                _told_turn.discard(session)
            _logger.warning("deploy wrap-up: could not record %s as told", session, exc_info=True)
            return _ALLOW
        return {
            "result": "ALLOW",
            "data": {"ae_note": NOTE_TEXT.format(clock=_clock(control["deadline"]))},
        }
    except Exception:  # noqa: BLE001 (a broken wrap-up must never block a tool result)
        with _told_lock:
            _told_turn.discard(session)
        _logger.warning("deploy wrap-up: policy failed; answering a plain ALLOW", exc_info=True)
        return _ALLOW


def _autoresume_of(session_id: str) -> str | None:
    """The session's ``ae.autoresume`` value now (``""`` for none); ``None`` when unreadable."""
    try:
        conv = _store().get_conversation(session_id)
    except Exception:  # noqa: BLE001 (an unreadable label only means the wake cannot skip)
        _logger.warning("deploy wrap-up: could not read labels of %s", session_id, exc_info=True)
        return None
    if conv is None:
        return None
    return labels.label(conv.labels, labels.AUTORESUME) or ""


def on_edge(edge: Any) -> None:
    """Turn-edge observer: a finished turn re-arms the call for that session."""
    if getattr(edge, "turn_completed", False):
        with _told_lock:
            _told_turn.discard(str(getattr(edge, "session_id", "")))


# ── the wake ───────────────────────────────────────────────────────────────

_app: FastAPI | None = None
_identity: merge_watch.OwnerIdentity | None = None


def _store() -> Any:
    from omnigent.runtime import get_conversation_store

    return get_conversation_store()


def session_state(conv: Any) -> str:
    """``"idle"`` (turn ended), ``"busy"`` (mid-turn) or ``"skip"`` (archived or failed)."""
    from omnigent.server.routes._sessions.common import (
        _session_active_response_cache,
        _session_status_cache,
    )

    if conv.archived:
        return "skip"
    status = _session_status_cache.get(conv.id, conv.live_status)
    if status == "failed":
        return "skip"
    if status in ("running", "waiting") or _session_active_response_cache.get(conv.id):
        return "busy"
    return "idle"


def wake_text(control: Mapping[str, Any], now: int) -> tuple[str, bool] | None:
    """The text to send for *control* now and whether a restart happened, or ``None`` to wait."""
    if control["state"] == "done":
        result = control["result"]
        return TEXTS[result], result in ("ok", "failed")
    if now >= control["deadline"] + EXPIRY_S:
        return WRAPUP_POSTPONED_TEXT, False
    return None


async def _post(session_id: str, text: str) -> tuple[str, str]:
    """Post *text*; ``("posted" | "refused" | "failed", detail)``.

    ``refused`` is a definite no from the server (a full slot cap, say), worth another tick;
    ``failed`` is no answer after the retries.
    """
    if _app is None or _identity is None:
        return "failed", "off"
    body = {
        "type": "message",
        "data": {"role": "user", "content": [{"type": "input_text", "text": text}]},
    }
    outcome = ""
    for attempt in range(POST_TRIES):
        status, detail = await compact_queue.post_event(_app, _identity, session_id, body)
        if 200 <= status < 300:
            denied = compact_queue.denied_reason(detail)
            if denied is None:
                return "posted", ""
            return "refused", f"denied by policy: {denied}"
        outcome = f"HTTP {status}: {detail}" if status else detail
        if status not in (0, 409, 429, 502, 503, 504):
            return "refused", outcome
        if attempt + 1 < POST_TRIES:
            await asyncio.sleep(RETRY_WAIT_S)
    return "failed", outcome


async def tick(*, now: int | None = None) -> int:
    """One pass of the wake loop; returns how many sessions it posted to."""
    at = int(time.time()) if now is None else now
    try:
        control = await asyncio.to_thread(read_control)
    except ValueError:
        return 0
    if control is None:
        return 0
    chosen = wake_text(control, at)
    if chosen is None:
        return 0
    text, restarted = chosen
    sessions = await asyncio.to_thread(read_told, control)
    store = _store()
    posted = 0
    for sid, row in sessions.items():
        if row.get("woken_at"):
            continue
        conv = await asyncio.to_thread(store.get_conversation, sid)
        state = "skip" if conv is None else session_state(conv)
        if state != "idle":
            # Mid-turn (or gone) on the first look after the result: it never stopped for the
            # call, so it gets no message now or later.
            await asyncio.to_thread(mark_woken, control, sid, at, skipped=f"{state} at done")
            continue
        told_value = row.get("autoresume")
        now_value = labels.label(conv.labels, labels.AUTORESUME)
        if (
            restarted
            and told_value is not None
            and now_value is not None
            and now_value != told_value
        ):
            await asyncio.to_thread(mark_woken, control, sid, at, skipped="autoresume")
            continue
        # Written before the post: a restart between the two loses one wake, never repeats it.
        await asyncio.to_thread(mark_woken, control, sid, at)
        kind, detail = await _post(sid, text)
        if kind == "posted":
            posted += 1
            continue
        if kind == "refused":
            await asyncio.to_thread(refuse_wake, control, sid, at)
        _logger.warning("deploy wrap-up: the wake for %s was not posted (%s)", sid, detail)
    return posted


async def _loop() -> None:
    while True:
        try:
            await asyncio.to_thread(publish_ready)
            await tick()
        except Exception:  # noqa: BLE001 (the loop must outlive one bad pass)
            _logger.warning("deploy wrap-up: a wake pass failed", exc_info=True)
        await asyncio.sleep(POLL_S)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Register the turn-edge observer and run the wake loop for the life of the server."""
    global _app, _identity
    _app, _identity = app, merge_watch.OwnerIdentity()
    registered = False
    try:
        from omnigent.server import ae_turn_edges

        ae_turn_edges.register_turn_edge_observer(on_edge)
        registered = True
    except ImportError:  # pragma: no cover - exercised only on an unpatched upstream
        _logger.info("deploy wrap-up: upstream has no turn-edge observers; calls repeat each tool")
    task = asyncio.get_running_loop().create_task(_loop())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        if registered:
            from omnigent.server import ae_turn_edges

            ae_turn_edges.unregister_turn_edge_observer(on_edge)
        _app = _identity = None


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)


# ── the read for the master chat ───────────────────────────────────────────


def view(
    control: Mapping[str, Any] | None,
    told: Mapping[str, Mapping[str, Any]],
    titles: Mapping[str, tuple[str, bool]],
    *,
    now: int | None = None,
) -> dict[str, Any]:
    """The route's answer: the state, the deadline and who was told, with who has stopped.

    :param titles: Per session id, its cleaned title and whether its turn has ended; a session
        the caller may not open is absent and left out.
    """
    at = int(time.time()) if now is None else now
    if control is None:
        return {"state": "none", "recent": False, "sessions": []}
    waiting = control["state"] == "waiting"
    expired = waiting and at >= control["deadline"] + EXPIRY_S
    state = "postponed" if expired else control["state"]
    rows = [
        {
            "title": titles[sid][0],
            "stopped": titles[sid][1],
            "told_at": _iso(int(row["told_at"])),
            "woken": bool(row.get("woken_at")),
        }
        for sid, row in told.items()
        if sid in titles
    ]
    rows.sort(key=lambda row: (row["stopped"], row["title"]))
    return {
        "state": state,
        "recent": recent(control, now=at),
        "release": control["key"],
        "result": control.get("result"),
        "since": _iso(control["since"]),
        "deadline": _iso(control["deadline"]),
        "seconds_left": max(0, control["deadline"] - at) if waiting else 0,
        "done_at": _iso(control["done_at"]) if control.get("done_at") else None,
        "sessions": rows,
    }


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def recent(control: Mapping[str, Any] | None, *, now: int | None = None) -> bool:
    """Whether the wrap-up is waiting or finished within the last hour (``deploy_status``)."""
    if control is None:
        return False
    if control["state"] == "waiting":
        return True
    at = int(time.time()) if now is None else now
    return at - int(control.get("done_at") or 0) <= RECENT_S


__all__ = [
    "CONTROL_FILE_ENV",
    "NOTE_TEXT",
    "TOLD_FILE_ENV",
    "lifespan_router",
    "main",
    "on_edge",
    "recent",
    "tick",
    "view",
    "wrapup_note",
]


if __name__ == "__main__":
    sys.exit(main())
