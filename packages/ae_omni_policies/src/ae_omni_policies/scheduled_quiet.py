"""Quiet scheduled runs (2026-12-14): archive a run at launch, give its task a Git merge mode.

A scheduled task such as the design sync fires on a timetable and, on a good day, opens a pull
request, merges it and ends. Each run still lands in the sidebar. The owner can flag one task
as quiet. Then, right after a fire, this module's observer archives the run session (it leaves
the list), seeds the session's Git merge mode and labels it so ``ae-merge`` can track the pull
request it makes. :mod:`ae_omni_policies.quiet_runs` later decides whether the run was clearly
fine; if not, it unarchives the session and posts one note into the master chat.

No upstream patch. The fire observer (patch P29's seam) runs after the launch, so the session
shows in the sidebar for about 30 seconds before the archive.

Two sidecar tables beside ``scheduled_tasks`` (the pattern of upstream's ``task_account``: no
Alembic revision, created on first use; a store without a database keeps them in memory):

- ``ae_scheduled_quiet_task``: the owner's setting for a task (``quiet``, ``mode``, the
  expected ``branch``, ``repo`` and ``bot`` login) and a ``fingerprint`` of the task as it was
  when the owner set it.
- ``ae_scheduled_quiet_run``: one row per quiet run session (with the owner it was fired for),
  ``pending`` until judged, then ``ok`` or ``surfaced`` (``surfacing`` while the unarchive has
  not yet worked; its reason is kept on the row).
- ``ae_scheduled_quiet_beat``: one row, the last time the sweep finished a pass (so a restart
  does not reset the stale-heartbeat clock).

The setting also keeps ``enabled_at``, when quiet first turned on (kept across later saves), so
the sweep can look for any archived run created since, whether or not a row was written.

The fingerprint covers every field of the task except its last-run bookkeeping, with the
retention, project and account settings resolved. A task edited after the owner turned quiet
on (schedule, prompt, agent, host, cost cap, account, ...) no longer matches, so the observer
sets nothing and the run stays visible: the owner looks at the edit and sets quiet again.

A store that cannot be read raises :class:`StoreError`; callers treat that as "do nothing quiet"
(the run stays visible).
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import threading
import time
import weakref
from dataclasses import dataclass
from typing import Any, NamedTuple

from sqlalchemy import Boolean, Column, Float, Integer, MetaData, String, Table, delete, select
from sqlalchemy.engine import Engine

from ae_omni_policies import labels

try:  # Patch P29; absent on an unpatched upstream.
    from omnigent.server.scheduled.retention import FireEvent, register_fire_observer
except ImportError:  # pragma: no cover - exercised only without the patch
    FireEvent = Any  # type: ignore[misc,assignment]
    register_fire_observer = None  # type: ignore[assignment]

_logger = logging.getLogger(__name__)

MODES = ("ask", "ready", "main")
PENDING, OK, SURFACED, SURFACING = "pending", "ok", "surfaced", "surfacing"
STATES = (PENDING, OK, SURFACED, SURFACING)
#: Task fields that only record the last run; everything else is in the fingerprint.
BOOKKEEPING = frozenset({"last_run_at", "last_run_conversation_id", "updated_at"})

_metadata = MetaData()
_task_table = Table(
    "ae_scheduled_quiet_task",
    _metadata,
    Column("workspace_id", Integer, primary_key=True),
    Column("task_id", String(32), primary_key=True),
    Column("quiet", Boolean, nullable=False),
    Column("mode", String(16), nullable=False),
    Column("branch", String(200), nullable=False),
    Column("repo", String(200), nullable=False),
    Column("bot", String(100), nullable=False),
    Column("set_by", String(200), nullable=False),
    Column("set_at", Float, nullable=False),
    Column("fingerprint", String(64), nullable=False),
    Column("enabled_at", Float, nullable=False),
)
_run_table = Table(
    "ae_scheduled_quiet_run",
    _metadata,
    Column("workspace_id", Integer, primary_key=True),
    Column("conv_id", String(64), primary_key=True),
    Column("task_id", String(32), nullable=False),
    Column("state", String(16), nullable=False),
    Column("at", Float, nullable=False),
    Column("noted_at", Float, nullable=True),
    Column("user_id", String(200), nullable=True),
    Column("reason", String(500), nullable=True),
    Column("tries", Integer, nullable=False, default=0),
    Column("since", Float, nullable=True),
    Column("checked_at", Float, nullable=True),
)
_beat_table = Table(
    "ae_scheduled_quiet_beat",
    _metadata,
    Column("key", String(16), primary_key=True),
    Column("at", Float, nullable=False),
)
BEAT_KEY = "pass"
#: The start of the last recovery scan that read every quiet task without a failure.
SCAN_KEY = "scan"
# The engines themselves, weakly: an id is reused once an engine is freed, and the next engine at
# that address was taken for one whose tables exist ("no such table", 2026-12-16).
# custom-lint: disable-next=workspace-scoped-cache -- schema readiness is shared per engine
_ready_engines: weakref.WeakSet[Engine] = weakref.WeakSet()
_ready_lock = threading.Lock()


class StoreError(OSError):
    """A quiet-run table cannot be read or written."""


@dataclass(frozen=True)
class TaskRow:
    """The owner's quiet-run setting for one task."""

    task_id: str
    quiet: bool
    mode: str
    branch: str
    repo: str
    bot: str
    set_by: str
    set_at: float
    fingerprint: str
    workspace_id: int = 0
    enabled_at: float = 0.0


@dataclass(frozen=True)
class RunRow:
    """One quiet run session and whether it has been judged."""

    conv_id: str
    task_id: str
    state: str
    at: float
    noted_at: float | None = None
    workspace_id: int = 0
    user_id: str | None = None
    reason: str | None = None
    #: Failed tries to finish surfacing the run (label, unarchive); reset when surfacing starts.
    tries: int = 0
    #: When the row entered ``surfacing``.
    since: float | None = None
    #: When the sweep last began judging this pending row (the oldest-checked row goes first).
    checked_at: float | None = None


def _engine_for(store: Any) -> Engine | None:
    """The store's engine with both tables created, or ``None`` for a store with no database."""
    location = getattr(store, "storage_location", None)
    if not isinstance(location, str) or "://" not in location:
        return None
    from omnigent.db.query_context import query_name_scope
    from omnigent.db.utils import get_or_create_engine

    engine = get_or_create_engine(location)
    with _ready_lock:
        if engine not in _ready_engines:
            with query_name_scope("omnigent.scheduled_quiet.create_table"):
                _metadata.create_all(
                    engine, tables=[_task_table, _run_table, _beat_table], checkfirst=True
                )
            _ready_engines.add(engine)
    return engine


def _workspace() -> int:
    from omnigent.db.db_models import current_workspace_id

    return current_workspace_id()


def _mem(store: Any, table: str) -> dict[tuple[int, str], dict[str, Any]]:
    """Rows of a store without a database (test fakes), held on the store itself."""
    from omnigent.server.scheduled.store_memory import memory_for

    return memory_for(store, f"_ae_quiet_{table}")


def _guarded(fn: Any) -> Any:
    """Wrap a table call so any database failure reads as :class:`StoreError`."""

    def run(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except StoreError:
            raise
        except Exception as exc:
            raise StoreError(f"quiet-run store: {type(exc).__name__}: {exc}") from exc

    run.__name__ = fn.__name__
    run.__doc__ = fn.__doc__
    return run


def _scope() -> Any:
    from omnigent.db.query_context import query_name_scope

    return query_name_scope


def _task_row(raw: Any) -> TaskRow:
    keys = [f.name for f in dataclasses.fields(TaskRow)]
    data = dict(raw._mapping) if hasattr(raw, "_mapping") else dict(raw)
    return TaskRow(**{k: data[k] for k in keys})


def _run_row(raw: Any) -> RunRow:
    keys = [f.name for f in dataclasses.fields(RunRow)]
    data = dict(raw._mapping) if hasattr(raw, "_mapping") else dict(raw)
    return RunRow(**{k: data[k] for k in keys})


# ── The task setting ─────────────────────────────────────────────────────────


@_guarded
def get_task(store: Any, task_id: str) -> TaskRow | None:
    """The setting for *task_id* in the current workspace, ``None`` when there is none."""
    ws = _workspace()
    engine = _engine_for(store)
    if engine is None:
        found = _mem(store, "task").get((ws, task_id))
        return _task_row(found) if found else None
    stmt = select(_task_table).where(
        _task_table.c.workspace_id == ws, _task_table.c.task_id == task_id
    )
    with _scope()("omnigent.scheduled_quiet.get_task"), engine.connect() as conn:
        row = conn.execute(stmt).first()
    return _task_row(row) if row is not None else None


@_guarded
def put_task(store: Any, row: TaskRow) -> None:
    """Store *row* for its task in the current workspace, replacing any earlier setting."""
    ws = _workspace()
    values = {**dataclasses.asdict(row), "workspace_id": ws}
    engine = _engine_for(store)
    if engine is None:
        _mem(store, "task")[(ws, row.task_id)] = values
        return
    where = (_task_table.c.workspace_id == ws, _task_table.c.task_id == row.task_id)
    with _scope()("omnigent.scheduled_quiet.put_task"), engine.begin() as conn:
        conn.execute(delete(_task_table).where(*where))
        conn.execute(_task_table.insert().values(**values))


@_guarded
def delete_task(store: Any, task_id: str) -> None:
    """Drop the setting for *task_id* (the task was deleted)."""
    ws = _workspace()
    engine = _engine_for(store)
    if engine is None:
        _mem(store, "task").pop((ws, task_id), None)
        return
    where = (_task_table.c.workspace_id == ws, _task_table.c.task_id == task_id)
    with _scope()("omnigent.scheduled_quiet.delete_task"), engine.begin() as conn:
        conn.execute(delete(_task_table).where(*where))


@_guarded
def list_quiet_tasks(store: Any) -> list[TaskRow]:
    """Every task flagged quiet, in every workspace."""
    engine = _engine_for(store)
    if engine is None:
        return [_task_row(v) for v in _mem(store, "task").values() if v["quiet"]]
    with _scope()("omnigent.scheduled_quiet.list_tasks"), engine.connect() as conn:
        rows = conn.execute(select(_task_table).where(_task_table.c.quiet.is_(True))).all()
    return [_task_row(r) for r in rows]


# ── The runs ─────────────────────────────────────────────────────────────────


@_guarded
def put_run(store: Any, row: RunRow) -> None:
    """Insert or replace the row for ``row.conv_id`` in the current workspace."""
    ws = _workspace()
    values = {**dataclasses.asdict(row), "workspace_id": ws}
    engine = _engine_for(store)
    if engine is None:
        _mem(store, "run")[(ws, row.conv_id)] = values
        return
    where = (_run_table.c.workspace_id == ws, _run_table.c.conv_id == row.conv_id)
    with _scope()("omnigent.scheduled_quiet.put_run"), engine.begin() as conn:
        conn.execute(delete(_run_table).where(*where))
        conn.execute(_run_table.insert().values(**values))


@_guarded
def get_run(store: Any, conv_id: str) -> RunRow | None:
    """The row for *conv_id* in the current workspace, ``None`` when there is none."""
    ws = _workspace()
    engine = _engine_for(store)
    if engine is None:
        found = _mem(store, "run").get((ws, conv_id))
        return _run_row(found) if found else None
    stmt = select(_run_table).where(
        _run_table.c.workspace_id == ws, _run_table.c.conv_id == conv_id
    )
    with _scope()("omnigent.scheduled_quiet.get_run"), engine.connect() as conn:
        row = conn.execute(stmt).first()
    return _run_row(row) if row is not None else None


@_guarded
def list_runs(store: Any, *, states: tuple[str, ...] | None = None) -> list[RunRow]:
    """Every run row in every workspace (those in *states* when given), oldest first."""
    engine = _engine_for(store)
    if engine is None:
        rows = [_run_row(v) for v in _mem(store, "run").values()]
    else:
        stmt = select(_run_table)
        with _scope()("omnigent.scheduled_quiet.list_runs"), engine.connect() as conn:
            rows = [_run_row(r) for r in conn.execute(stmt).all()]
    rows = [r for r in rows if states is None or r.state in states]
    return sorted(rows, key=lambda r: r.at)


@_guarded
def delete_run(store: Any, conv_id: str) -> None:
    """Drop the row for *conv_id* in the current workspace."""
    ws = _workspace()
    engine = _engine_for(store)
    if engine is None:
        _mem(store, "run").pop((ws, conv_id), None)
        return
    where = (_run_table.c.workspace_id == ws, _run_table.c.conv_id == conv_id)
    with _scope()("omnigent.scheduled_quiet.delete_run"), engine.begin() as conn:
        conn.execute(delete(_run_table).where(*where))


@_guarded
def get_beat(store: Any, key: str = BEAT_KEY) -> float | None:
    """When the sweep last finished a pass (or, for *key* :data:`SCAN_KEY`, started its last
    clean recovery scan), ``None`` when it never has."""
    engine = _engine_for(store)
    if engine is None:
        found = _mem(store, "beat").get((0, key))
        return float(found["at"]) if found else None
    stmt = select(_beat_table).where(_beat_table.c.key == key)
    with _scope()("omnigent.scheduled_quiet.get_beat"), engine.connect() as conn:
        row = conn.execute(stmt).first()
    return float(row._mapping["at"]) if row is not None else None


@_guarded
def put_beat(store: Any, at: float, key: str = BEAT_KEY) -> None:
    """Record the beat *key* (default: the pass finished) at *at*."""
    engine = _engine_for(store)
    if engine is None:
        _mem(store, "beat")[(0, key)] = {"key": key, "at": at}
        return
    with _scope()("omnigent.scheduled_quiet.put_beat"), engine.begin() as conn:
        conn.execute(delete(_beat_table).where(_beat_table.c.key == key))
        conn.execute(_beat_table.insert().values(key=key, at=at))


def pending_run_ids(store: Any) -> set[str]:
    """The sessions of runs not yet judged (every workspace).

    :raises StoreError: The table cannot be read.
    """
    return {r.conv_id for r in list_runs(store, states=(PENDING,))}


class Expected(NamedTuple):
    """What a quiet run's pull request must look like: author login, head branch, base repo."""

    bot: str
    branch: str
    repo: str


#: Stands for a quiet run whose setting is gone or unreadable: it matches nothing.
NOTHING = Expected("", "", "")


def expectation(store: Any, conv_id: str) -> Expected | None:
    """The :class:`Expected` pull request of a quiet run session, or ``None`` when *conv_id* is
    not a quiet run session. A run whose setting is missing gets :data:`NOTHING` (no pull
    request fits), so the run's powers end with its setting.

    :raises StoreError: A table cannot be read.
    """
    run = get_run(store, conv_id)
    if run is None:
        return None
    task = get_task(store, run.task_id)
    if task is None or not (task.bot and task.branch and task.repo):
        return NOTHING
    return Expected(task.bot, task.branch, task.repo.lower())


def fired_by_schedule(chats: Any, conv_id: str) -> bool:
    """Whether a scheduled task's run row names exactly *conv_id* (any status), by upstream's
    ``ix_scheduled_task_runs_conversation_id``. False for a store with no database. A deleted
    task takes its run rows with it, and a run's helpers have none. Blocking."""
    location = getattr(chats, "storage_location", None)
    if not isinstance(location, str) or "://" not in location:
        return False
    from omnigent.db.db_models import SqlScheduledTaskRun
    from omnigent.db.utils import get_or_create_engine

    stmt = (
        select(SqlScheduledTaskRun.id)
        .where(
            SqlScheduledTaskRun.workspace_id == _workspace(),
            SqlScheduledTaskRun.conversation_id == conv_id,
        )
        .limit(1)
    )
    with (
        _scope()("omnigent.scheduled_quiet.fired_by_schedule"),
        get_or_create_engine(location).connect() as conn,
    ):
        return conn.execute(stmt).first() is not None


# ── Fingerprint and the owner's write ────────────────────────────────────────


def task_store(chats: Any) -> Any:
    """The scheduled task store sharing the conversation store's database."""
    from omnigent.stores.scheduled_task_store.sqlalchemy_store import SqlAlchemyScheduledTaskStore

    return SqlAlchemyScheduledTaskStore(chats.storage_location)


def resolved(tasks: Any, task: Any) -> Any:
    """*task* with its retention, project and account settings filled in from their tables."""
    from omnigent.server.scheduled import task_account, task_project
    from omnigent.server.scheduled.retention import with_keep_runs

    return task_account.with_account(
        tasks, task_project.with_project(tasks, with_keep_runs(tasks, [task]))
    )[0]


def fingerprint(tasks: Any, task: Any) -> str:
    """A hash of every field of *task* except the last-run bookkeeping."""
    full = dataclasses.asdict(resolved(tasks, task))
    kept = {k: v for k, v in sorted(full.items()) if k not in BOOKKEEPING}
    return hashlib.sha256(json.dumps(kept, sort_keys=True, default=str).encode()).hexdigest()


def set_task(
    tasks: Any, task: Any, *, owner: str, now: float | None = None, **setting: Any
) -> TaskRow:
    """Store the owner's setting for *task*, fingerprinted from the task as it is now.

    :raises ValueError: For a mode outside :data:`MODES`.
    :raises StoreError: The table cannot be written.
    """
    if setting["mode"] not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    stamp = time.time() if now is None else now
    before = get_task(tasks, task.id)
    if not setting["quiet"]:
        enabled_at = 0.0
    elif before is not None and before.quiet and before.enabled_at:
        enabled_at = before.enabled_at  # kept across later saves
    else:
        enabled_at = stamp
    row = TaskRow(
        task_id=task.id,
        set_by=owner,
        set_at=stamp,
        fingerprint=fingerprint(tasks, task),
        enabled_at=enabled_at,
        **setting,
    )
    put_task(tasks, row)
    return row


# ── The observer ─────────────────────────────────────────────────────────────


async def on_fired(event: FireEvent) -> None:
    """Fire observer: archive a quiet task's new run session and give it its Git merge mode.

    Nothing happens for a task with no setting, one with quiet off (the stored mode, branch,
    repo and bot are then inert), or whose fingerprint no longer matches the
    setting (the run stays visible). In order: the run row is written ``pending``, the session
    is archived through the store, its ``ae.branch`` and ``ae.repo`` labels are set (so the
    confirm rule can tell the run made its pull request and ``ae-merge`` can track it), and the
    task's mode is stored for the session. A step that fails is logged and the rest still run;
    a session left unarchived is simply visible.
    """
    from ae_omni_policies import git_mode  # late: git_mode's imports need the package loaded

    task, conv_id, deps = event.task, event.conversation_id, event.deps
    tasks = deps.scheduled_task_store
    try:
        row = await asyncio.to_thread(get_task, tasks, task.id)
    except StoreError:
        _logger.warning("quiet run: cannot read the setting of task %s; run left visible", task.id)
        return
    if row is None or not row.quiet:
        return  # quiet off: the setting is inert and the run is an ordinary visible one
    try:
        current = await asyncio.to_thread(fingerprint, tasks, task)
    except Exception:  # noqa: BLE001 (cannot prove the task is unchanged, so leave the run visible)
        _logger.warning("quiet run: cannot fingerprint task %s; run left visible", task.id)
        return
    if current != row.fingerprint:
        _logger.warning(
            "quiet run: task %s changed since its quiet setting was saved; run %s left visible",
            task.id,
            conv_id,
        )
        return
    chats = deps.conversation_store
    if row.quiet:
        try:
            await asyncio.to_thread(
                put_run,
                tasks,
                RunRow(
                    conv_id,
                    task.id,
                    PENDING,
                    time.time(),
                    None,
                    user_id=getattr(task, "user_id", None),
                ),
            )
        except StoreError:
            _logger.warning("quiet run: cannot record run %s; left visible", conv_id)
            return
        try:
            await asyncio.to_thread(chats.update_conversation, conv_id, archived=True)
        except Exception:  # noqa: BLE001 (a session left unarchived is visible, which is safe)
            _logger.warning("quiet run: archiving %s failed; left visible", conv_id, exc_info=True)
    try:
        await asyncio.to_thread(
            chats.set_labels, conv_id, {labels.BRANCH: row.branch, labels.REPO: row.repo}
        )
    except Exception:  # noqa: BLE001 (without labels ae-merge reads untracked, never a wrong merge)
        _logger.warning("quiet run: labelling %s failed", conv_id, exc_info=True)
    try:
        await asyncio.to_thread(
            git_mode.set_mode,
            git_mode.shared_state(),
            conv_id,
            row.mode,
            f"schedule:{task.id}",
        )
    except (git_mode.StoreError, ValueError):
        _logger.warning("quiet run: setting the Git mode of %s failed", conv_id, exc_info=True)


def register() -> bool:
    """Register :func:`on_fired` when patch P29 is present."""
    if register_fire_observer is None:
        _logger.info("fire observers are missing (patch P29 not applied); no run is made quiet")
        return False
    register_fire_observer(on_fired)
    return True


REGISTERED = register()

__all__ = [
    "MODES",
    "NOTHING",
    "OK",
    "PENDING",
    "REGISTERED",
    "SURFACED",
    "SURFACING",
    "Expected",
    "RunRow",
    "StoreError",
    "TaskRow",
    "delete_run",
    "delete_task",
    "expectation",
    "fingerprint",
    "get_beat",
    "get_run",
    "get_task",
    "list_quiet_tasks",
    "list_runs",
    "on_fired",
    "pending_run_ids",
    "put_beat",
    "put_run",
    "put_task",
    "register",
    "set_task",
    "task_store",
]
