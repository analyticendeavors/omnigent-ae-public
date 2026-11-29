"""``GET /v1/ae/your-move``: everything waiting on the owner, in one payload.

Why (the owner, 2026-09-24): across a long day they kept asking "what's left", runs
several sessions at once and merges from their phone.
This answers "what is waiting on me right now" from signals that already
exist; it adds no prompt rule (CLAUDE.md rule 4) and writes nothing.

Five sources, each isolated: one that fails answers ``{"ok": false,
"error": {...}}`` in its own slot and the others still render.

- ``sessions``: top-level sessions with an open gate (``ae.gate=open``), an
  outstanding approval or question (``pending_elicitation_count > 0``, what
  the sidebar shows as awaiting), or ``ae.status`` ``blocked`` or ``review``.
  One row per session, the first matching reason as its ``kind``.
- ``lot``: Parking Lot tasks whose resurface date is today or earlier in
  ``AE_TASK_STORE_TZ``, oldest first.
- ``stopped`` (2026-11-28, for the master chat's morning brief): the caller's own top-level
  sessions that are failed now (not archived, not ``reference`` or ``parked``, not the master
  chat), newest first, at most :data:`STOPPED_ITEMS` plus a count of the rest. Each carries a
  cleaned title, a fixed reason phrase chosen from the session's last-error code
  (:data:`STOPPED_REASONS`) and the clock time of its last update. The error's own message text
  is never returned: it is written by whatever failed, and the brief's agent reads this answer.
- ``pulls``: open pull requests by or awaiting ``AE_GITHUB_LOGIN`` across
  ``AE_GITHUB_REPOS``, with CI state (:mod:`ae_omni_policies.github`).

In multi-user mode (2026-10-21, pre-publication audit A2) ``sessions`` lists
only sessions the caller may open (upstream's ``accessible_by``, the filter
``GET /v1/sessions`` applies) and ``stopped`` only sessions the caller owns. The lot and
pull requests are the server's own task-store and GitHub settings.

The whole answer is cached per caller for :data:`CACHE_TTL_S` seconds, so a
phone and a laptop polling together do not multiply the task-store calls; ``fresh=1``
skips that cache after the page changed something. Pull requests keep their
own :data:`PULLS_TTL_S` cache, which ``fresh`` does not skip: nothing the page
does changes them, and two pages polling every 20 seconds would otherwise
spend a fine-grained token's hourly allowance on check runs.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from omnigent.entities.conversation import Conversation

from ae_omni_policies import github, labels, master_chat, question_shape, sessions
from ae_omni_policies.taskstore import Settings, TaskStoreClient, TaskStoreError

_logger = logging.getLogger(__name__)

CACHE_TTL_S = 5.0
PULLS_TTL_S = 60.0
LOT_SCAN = 100
#: Rows of the ``stopped`` source; the rest is a count.
STOPPED_ITEMS = 5
#: The reason phrase for each last-error code; any other code reads as :data:`STOPPED_OTHER`.
STOPPED_REASONS = {
    "runner_unavailable": "lost its runner",
    "runner_disconnected": "lost its runner",
    "runner_error": "lost its runner",
    "rate_limit_exceeded": "hit a rate limit",
    "context_length_exceeded": "ran out of context",
    "budget_exhausted": "hit its budget",
}
STOPPED_OTHER = "stopped with an error"
_ERROR_CODE_LABEL = "omnigent.last_task_error_code"
_ERROR_MESSAGE_LABEL = "omnigent.last_task_error_message"
_ERROR_RUNNER_LABEL = "omnigent.last_task_error_runner_id"

# Session kinds, most urgent first: a row takes the first that applies.
KIND_GATE = "gate"
KIND_AWAITING = "awaiting"
KIND_BLOCKED = "blocked"
KIND_REVIEW = "review"
KINDS = (KIND_GATE, KIND_AWAITING, KIND_BLOCKED, KIND_REVIEW)

# Keyed by the caller (``None`` on a single-user runtime), so one user's
# sessions are never served to another.
# Keyed by the caller and whether they are an admin, so a redacted answer never serves an admin.
_cache: dict[tuple[str | None, bool | None], tuple[float, dict[str, Any]]] = {}
_pulls_cache: tuple[float, dict[str, Any]] | None = None


def reset_cache() -> None:
    """Forget the cached answers, pull requests included (tests, a changed setting)."""
    global _pulls_cache
    _cache.clear()
    _pulls_cache = None


def forget_answer() -> None:
    """Forget every caller's cached answer but keep the pull requests (after a gate reply)."""
    _cache.clear()


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message, **extra}}


def session_kinds(conv: Conversation) -> list[str]:
    """Every reason *conv* waits on the owner, most urgent first; empty when it does not."""
    kinds: list[str] = []
    if labels.label(conv.labels, labels.GATE) == labels.GATE_OPEN:
        kinds.append(KIND_GATE)
    if sessions.is_blocked(conv):
        kinds.append(KIND_AWAITING)
    status = labels.status_of(conv.labels)
    if status == labels.BLOCKED:
        kinds.append(KIND_BLOCKED)
    if status == labels.REVIEW:
        kinds.append(KIND_REVIEW)
    return kinds


def waiting_sessions(rows: list[Conversation], *, now: float) -> list[dict[str, Any]]:
    """The rows that wait on the owner, by kind in :data:`KINDS` order, oldest wait first."""
    found: list[dict[str, Any]] = []
    for conv in rows:
        if master_chat.is_master(conv.id):
            continue  # the master chat asks as pop-ups; it would list itself as waiting
        kinds = session_kinds(conv)
        if not kinds:
            continue
        found.append(
            {
                "id": conv.id,
                "title": sessions.display_title(conv),
                "kind": kinds[0],
                "kinds": kinds,
                "status": labels.status_of(conv.labels),
                "fork": labels.label(conv.labels, labels.FORK),
                "next": labels.label(conv.labels, labels.NEXT),
                "task": labels.label(conv.labels, labels.TASK),
                "pending": conv.pending_elicitation_count or 0,
                "updated_at": int(conv.updated_at or conv.created_at),
                "since": sessions.format_elapsed(now - (conv.updated_at or conv.created_at)),
            }
        )
    found.sort(key=lambda row: (KINDS.index(row["kind"]), row["updated_at"]))
    return found


async def sessions_source(now: float, user: str | None = None) -> dict[str, Any]:
    rows = await asyncio.to_thread(lambda: sessions.list_top_level(accessible_by=user))
    items = waiting_sessions(rows, now=now)
    counts = {kind: sum(1 for row in items if row["kind"] == kind) for kind in KINDS}
    return {"ok": True, "items": items, "counts": counts}


async def lot_source(today: str) -> dict[str, Any]:
    settings = Settings.from_env()
    if not settings.configured:
        return _error(
            "task_store_not_configured",
            "task-store is not configured: set AE_TASK_STORE_URL, AE_CF_ACCESS_CLIENT_ID "
            "and AE_CF_ACCESS_CLIENT_SECRET in the server's environment.",
        )
    async with TaskStoreClient(settings) as client:
        try:
            lot = await client.list_parked(status="open", limit=LOT_SCAN)
        except TaskStoreError as exc:
            return _error("task_store_unavailable", str(exc), kind=exc.result.kind)
    due = [
        {**task, "overdue": task["resurfaces"] < today}
        for task in lot.get("tasks") or []
        if isinstance(task, dict) and task.get("resurfaces") and task["resurfaces"] <= today
    ]
    due.sort(key=lambda task: (task["resurfaces"], str(task.get("title") or "")))
    return {"ok": True, "today": today, "items": due, "note": lot.get("note")}


def stopped_code(conv: Conversation) -> str:
    """The reason code for why *conv* failed ("" when it left none), from its last-error labels.

    The code is refined with upstream's own classifier (a rate limit or an exhausted budget
    arrives as a generic turn error with the cause in the message); the message is read for that
    and never returned.
    """
    code = conv.labels.get(_ERROR_CODE_LABEL) or ""
    if not code:
        return ""
    try:
        from omnigent.runner.launch_failure import classify_native_turn_error

        code = classify_native_turn_error(code, conv.labels.get(_ERROR_MESSAGE_LABEL) or "")
    except Exception:  # noqa: BLE001 (a classifier fault must not hide the stopped session)
        _logger.warning("your-move: classifying a last-task error failed", exc_info=True)
    return code


def stopped_reason(conv: Conversation) -> str:
    """The fixed phrase for why *conv* failed, from its last-error code alone."""
    return STOPPED_REASONS.get(stopped_code(conv), STOPPED_OTHER)


def episode_key(conv: Conversation) -> str:
    """One failure of *conv*: the runner that failed and the reason code (``runner:code``)."""
    return f"{conv.labels.get(_ERROR_RUNNER_LABEL) or conv.runner_id or ''}:{stopped_code(conv)}"


def stopped_conversations(rows: list[Conversation]) -> list[Conversation]:
    """The failed sessions among *rows*, newest first: the one list the brief and the urgent
    notes (:mod:`ae_omni_policies.master_alerts`) both read, so they can never disagree.

    Not archived, not ``reference`` or ``parked``, not a master chat. Top level and owner are
    the caller's (``sessions.list_top_level(owned_by=...)``).
    """
    found = [
        conv
        for conv in rows
        if sessions.is_failed(conv)
        and not conv.archived
        and labels.status_of(conv.labels) not in (labels.REFERENCE, labels.PARKED)
        and not master_chat.is_master(conv.id)
    ]
    found.sort(key=lambda conv: conv.updated_at or conv.created_at, reverse=True)
    return found


def stopped_at(conv: Conversation, *, tz: ZoneInfo, now: datetime | None = None) -> str:
    """``HH:MM`` for a stop today in *tz* and ``Mon D HH:MM`` for an earlier day; *now* (default
    the clock) says which day is today."""
    today = (now.astimezone(tz) if now is not None else datetime.now(tz)).date()
    moment = datetime.fromtimestamp(conv.updated_at or conv.created_at, tz)
    return moment.strftime("%H:%M" if moment.date() == today else "%b %-d %H:%M")


def stopped_sessions(
    rows: list[Conversation], *, tz: ZoneInfo, now: datetime | None = None
) -> tuple[list[dict[str, Any]], int]:
    """Failed sessions among *rows* (newest first, at most :data:`STOPPED_ITEMS`) and the rest.

    ``at`` is ``HH:MM`` for a stop today in *tz* and ``Mon D HH:MM`` for an earlier day; *now*
    (default the clock) says which day is today.
    """
    found = stopped_conversations(rows)
    items = [
        {
            "id": conv.id,
            "title": question_shape.clean_title(sessions.display_title(conv)),
            "reason": stopped_reason(conv),
            "at": stopped_at(conv, tz=tz, now=now),
        }
        for conv in found[:STOPPED_ITEMS]
    ]
    return items, max(0, len(found) - STOPPED_ITEMS)


async def stopped_source(tz_name: str, user: str | None = None) -> dict[str, Any]:
    rows = await asyncio.to_thread(lambda: sessions.list_top_level(owned_by=user))
    items, more = stopped_sessions(rows, tz=ZoneInfo(tz_name))
    return {"ok": True, "items": items, "more": more}


async def pulls_source() -> dict[str, Any]:
    """Pull requests, from their own cache when it is under :data:`PULLS_TTL_S` old."""
    global _pulls_cache
    now = time.time()
    if _pulls_cache is not None and now - _pulls_cache[0] < PULLS_TTL_S:
        return _pulls_cache[1]
    answer = await _read_pulls()
    if answer.get("configured"):
        _pulls_cache = (now, answer)
    return answer


async def _read_pulls() -> dict[str, Any]:
    settings = github.GitHubSettings.from_env()
    if not settings.configured or not settings.repos:
        return {
            "ok": True,
            "configured": False,
            "login": settings.login,
            "repos": list(settings.repos),
            "items": [],
            "errors": [],
            "note": github.HOW_TO_ENABLE if not settings.configured else github.NO_REPOS,
            "missing": "token" if not settings.configured else "repos",
        }
    async with github.GitHubClient(settings) as client:
        result = await client.open_pulls()
    return {
        "ok": True,
        "configured": True,
        "login": result["login"],
        "repos": result["repos"],
        "items": result["pulls"],
        "errors": result["errors"],
    }


async def _members(part: dict[str, Any]) -> dict[str, Any]:
    return part


async def _isolated(name: str, source: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    """Run one source; any exception becomes that source's error, never the route's."""
    try:
        return await source()
    except Exception as exc:  # noqa: BLE001 (isolation is the point: one source, one error)
        # The class name only: a message could carry a URL with a credential in it.
        _logger.warning("your-move: the %s source failed: %s", name, type(exc).__name__)
        return _error("source_failed", f"{name} could not be read ({type(exc).__name__}).")


def _members_lot(today: str) -> dict[str, Any]:
    """The lot part a non-admin is shown: nothing due, since the task store is the admin's."""
    return {"ok": True, "today": today, "items": [], "note": "The Parking Lot is for admins."}


def _members_pulls() -> dict[str, Any]:
    """The pull request part a non-admin is shown: none (the server token reads the box repos)."""
    return {
        "ok": True,
        "configured": True,
        "login": "",
        "repos": [],
        "items": [],
        "errors": [],
        "note": "Pull requests are shown to admins.",
    }


async def build(
    *, fresh: bool = False, user: str | None = None, admin: bool | None = True
) -> dict[str, Any]:
    """The whole answer, from the cache when it is under :data:`CACHE_TTL_S` old.

    :param fresh: Skip the cached answer.
    :param user: The caller, whose sessions alone are read; ``None`` reads every
        session (a single-user runtime).
    :param admin: Whether the caller is an OmniGent admin; ``None`` when that could not be
        told, which is answered like a non-admin and never cached. A non-admin gets no due lot
        items and no pull requests (2026-10-28): both are read with the server's own
        task-store and GitHub credentials, the box owner's.
    """
    now = time.time()
    held = _cache.get((user, admin))
    if not fresh and held is not None and now - held[0] < CACHE_TTL_S:
        return {**held[1], "cached": True}
    tz = Settings.from_env().tz
    local_now = datetime.fromtimestamp(now, ZoneInfo(tz))
    today = local_now.date().isoformat()
    session_part, lot_part, stopped_part, pulls_part = await asyncio.gather(
        _isolated("sessions", lambda: sessions_source(now, user)),
        _isolated("lot", lambda: lot_source(today))
        if admin is True
        else _members(_members_lot(today)),
        _isolated("stopped", lambda: stopped_source(tz, user)),
        _isolated("pulls", pulls_source) if admin is True else _members(_members_pulls()),
    )
    total = 0
    if session_part.get("ok"):
        total += len(session_part["items"])
    if lot_part.get("ok"):
        total += len(lot_part["items"])
    if pulls_part.get("ok"):
        total += len(pulls_part["items"])
    answer = {
        "now": local_now.isoformat(timespec="seconds"),
        "today": today,
        "timezone": tz,
        "total": total,
        "sessions": session_part,
        "lot": lot_part,
        "stopped": stopped_part,
        "pulls": pulls_part,
    }
    if admin is not None:
        _cache[(user, admin)] = (now, answer)
    return {**answer, "cached": False}


__all__ = [
    "CACHE_TTL_S",
    "KINDS",
    "PULLS_TTL_S",
    "build",
    "episode_key",
    "forget_answer",
    "reset_cache",
    "session_kinds",
    "stopped_at",
    "stopped_code",
    "stopped_conversations",
    "stopped_reason",
    "stopped_sessions",
    "waiting_sessions",
]
