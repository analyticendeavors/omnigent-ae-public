"""A log of each slot limit decision, old rule beside planned rule (2026-12-17).

The limit is being redesigned in small steps. Before a rule changes, this records what
:mod:`ae_omni_policies.slot_cap` decides today and what the planned rules would decide, so
the change can be judged on real messages. Records hold the time, the session id, the status
before, the kind of message, both decisions and two counts. Never message text, titles or
reasons.

One JSON line per request event on a top-level chat, in ``/data/ae-limit-log.jsonl``
(``AE_LIMIT_LOG_FILE`` overrides it; empty means no file). ``AE_LIMIT_LOG=0`` turns the log
off. A read answers from at most :data:`MAX_RECORDS` records, none older than
:data:`MAX_DAYS`.

A message costs one appended line (mode 0600), so the file may run past the caps for a
while: it is cut back once it passes :data:`MAX_RECORDS` times :data:`RECORD_BYTES`, or its
first record is a day past :data:`MAX_DAYS`. Writers in any thread or process take turns on a
``.lock`` file beside it, and one that cannot get it within :data:`LOCK_WAIT_S` drops its
record rather than hold the message.

The counts need a full session list read. A chat already ``working``, ``reference`` or the
master chat (the common path) is recorded without them, so that path gains only a read of its
own row. Nothing here changes a decision: a failure is logged once and ignored.

Both counts include the claims the slot cap made a moment ago for other chats, as its own
decision does. They are read just after the decision, so a claim made in between shows too.

``used`` is the slot count itself, which leaves out resting chats (:func:`sessions.split_working`).
``used_active`` equals it; lines written before 2026-12-17's resting rule hold an estimate there.

Not judged here: the rule that a chat a person closed asks again (no marker tells it from a
scheduled agent yet). A helper report the continuation patterns do not know counts as typed.
"""

from __future__ import annotations

import contextlib
import fcntl
import functools
import json
import logging
import os
import tempfile
import time
from collections import Counter
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from omnigent.policies.schema import PolicyCallable, PolicyEvent, PolicyResponse, request_user_text

from ae_omni_policies import labels, master_chat, sessions
from ae_omni_policies.continuation import is_system_continuation

SWITCH_ENV = "AE_LIMIT_LOG"
FILE_ENV = "AE_LIMIT_LOG_FILE"
FILE_NAME = "ae-limit-log.jsonl"
MAX_RECORDS = 5000
MAX_DAYS = 60
NEWEST = 200
#: About twice a record's real size, so a trim happens once in thousands of writes.
RECORD_BYTES = 400
LOCK_WAIT_S = 0.2
#: Statuses the planned rules let through without a count.
_OPEN = (labels.WORKING, labels.BLOCKED, labels.REVIEW, labels.PARKED, labels.REFERENCE)

_logger = logging.getLogger(__name__)
_warned = False


def _now() -> float:
    """The clock, as a function so tests can pin it."""
    return time.time()


def log_path() -> Path | None:
    """:data:`FILE_ENV` (empty: no file), else the ``/data`` file if ``/data`` exists."""
    if FILE_ENV in os.environ:
        raw = (os.environ[FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    # Imported here: preset_runs pulls in half the package, and slot_cap imports this module.
    from ae_omni_policies import preset_runs

    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / FILE_NAME
    return None


def enabled() -> bool:
    return (os.environ.get(SWITCH_ENV) or "").strip() != "0" and log_path() is not None


def _load(path: Path, since: float) -> list[dict[str, Any]]:
    """The records at or after *since*, oldest first; lines that do not parse are skipped."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    out: list[dict[str, Any]] = []
    for line in raw:
        with contextlib.suppress(ValueError, TypeError, KeyError):
            row = json.loads(line)
            if isinstance(row, dict) and row["at"] >= since:
                out.append(row)
    return out


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Hold the ``.lock`` file beside *path*. The log itself is replaced by a trim, so it is
    opened only once this is held.

    :raises TimeoutError: When another writer holds it past :data:`LOCK_WAIT_S`.
    """
    fd = os.open(path.with_name(path.name + ".lock"), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"{path} stayed locked; record dropped") from None
                time.sleep(0.005)
        yield
    finally:
        os.close(fd)  # also drops the lock


def _due(fd: int) -> bool:
    """Whether the log is big or old enough to cut back, without reading it all."""
    if os.fstat(fd).st_size > MAX_RECORDS * RECORD_BYTES:
        return True
    with contextlib.suppress(ValueError, TypeError, KeyError):
        first = json.loads(os.pread(fd, RECORD_BYTES * 2, 0).split(b"\n", 1)[0])
        return first["at"] < _now() - (MAX_DAYS + 1) * 86400
    return False


def _trim(path: Path) -> None:
    """Keep the newest records within both caps, through a temp file and ``os.replace``."""
    kept = _load(path, _now() - MAX_DAYS * 86400)[-MAX_RECORDS:]
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(row) + "\n" for row in kept))
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def append(record: Mapping[str, Any]) -> None:
    """Add one record as one line; now and then cut the file back to the caps."""
    path = log_path()
    if path is None:
        return
    line = (json.dumps(dict(record)) + "\n").encode("utf-8")
    with _locked(path):
        fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            size = os.fstat(fd).st_size
            if size and os.pread(fd, 1, size - 1) != b"\n":  # a line cut short by a crash
                line = b"\n" + line
            os.write(fd, line)
            due = _due(fd)
        finally:
            os.close(fd)
        if due:
            _trim(path)


def report(days: int) -> dict[str, Any]:
    """Totals per (today, planned) decision pair over *days*, and the newest records."""
    path = log_path()
    rows: list[dict[str, Any]] = []
    if path is not None:
        with contextlib.suppress(OSError):
            rows = _load(path, _now() - min(days, MAX_DAYS) * 86400)[-MAX_RECORDS:]
    pairs = Counter((str(row.get("decision")), str(row.get("planned"))) for row in rows)
    return {
        "days": days,
        "enabled": enabled(),
        "count": len(rows),
        "totals": [
            {"decision": today, "planned": planned, "n": n}
            for (today, planned), n in sorted(pairs.items())
        ],
        "records": rows[::-1][:NEWEST],
    }


def _observe(
    event: PolicyEvent,
    response: PolicyResponse | None,
    limit: int,
    helpers_count: bool,
) -> None:
    from ae_omni_policies.slot_cap import _RIDE, claimed_slots

    if event.get("type") != "request":
        return
    row = sessions.own_row(event=event)
    if row is None or not sessions.is_top_level(row):
        return
    now = _now()
    status = labels.status_of(row.labels)
    text = request_user_text(event.get("data"))
    riding = _RIDE.match(text) is not None
    if riding:
        kind = "ride"
    elif is_system_continuation(text):
        kind = "note"
    else:
        kind = "typed" if status else "first"
    master = master_chat.is_master(row.id)
    used = None
    planned = "ALLOW"
    if not master and status not in (labels.WORKING, labels.REFERENCE):
        rows = sessions.drop_orphan_side_chats(sessions.list_top_level())
        count = sessions.slot_count(rows, helpers_count=helpers_count)
        claimed = claimed_slots(row.id, count.working, helpers_count)
        used = count.used + claimed
        helper = labels.orch_parent(row.labels) is not None and not helpers_count
        if status not in _OPEN and not riding and not helper and used >= limit:
            planned = "ASK"
    append(
        {
            "at": int(now),
            "session": row.id,
            "status": status,
            "kind": kind,
            "decision": response["result"] if response else "none",
            "planned": planned,
            "used": used,
            # The count leaves out resting chats itself now; both keys stay so old and
            # new lines read alike.
            "used_active": used,
            "limit": limit,
        }
    )


def observed(evaluate: PolicyCallable, *, limit: int, helpers_count: bool) -> PolicyCallable:
    """*evaluate* with each decision logged; what it returns or raises passes unchanged."""

    @functools.wraps(evaluate)
    def wrapper(event: PolicyEvent) -> PolicyResponse | None:
        response = evaluate(event)
        try:
            if enabled():
                _observe(event, response, limit, helpers_count)
        except Exception:  # noqa: BLE001 (the log must never change a decision)
            global _warned
            if not _warned:
                _warned = True
                _logger.warning(
                    "limit log not written; decisions are unaffected. Later failures are "
                    "silent until restart",
                    exc_info=True,
                )
        return response

    return wrapper
