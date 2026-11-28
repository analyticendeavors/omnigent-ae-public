"""Urgent notes in the master chat (2026-11-28): a failed session, and a coming deploy.

Called from the brief loop's tick (:mod:`ae_omni_policies.master_notes`), so that task stays the
only writer of ``ae-master-notes.json``. Every :data:`SCAN_S` seconds, for each master chat that
qualifies as the brief requires, when the user's ``master_alerts`` setting is not off.

The threat it is built against: every session on the box carries the owner's login and can set
its own title, and text a session read can steer it. So a note starts no agent turn. The server
posts it as its own assistant message (``external_assistant_message``, answered 202 with
``queued: false``), in the fixed sentences below, with a link it builds from the session id. The
reason is a fixed phrase chosen from the error code; nothing is ever taken from an error message
or a transcript, and a title sits inside a code span after :func:`question_shape.link_safe_title`.

A failed session (the list is :func:`your_move.stopped_conversations`, the one the brief reads)
is named once :data:`DUE_S` seconds of *connected* host time have passed since the loop first saw
it failed (in memory only; a host that is away pauses the clock, a session running again is
forgotten). Then:

- **Once per failure.** The row's ``notified`` maps a session id to its episode key (the failed
  runner and the reason code). Ids that are no longer failed are pruned. A session named in a
  note waits :data:`NAMED_S` before it is named again, even under a new key (``named``).
- **First run.** A row with no ``notified`` records every session failed now and posts nothing.
- **One note per scan**, at most :data:`NAMED_MAX` named and a count of the rest, and at most
  :data:`PER_HOUR` notes per user in a rolling hour (``sent``). Sessions over the limit stay due.
- **The night.** A night session stopped today from 00:00 to the brief time (08:00 when the brief
  is off), by the earlier of its stop time and the loop's first sighting of the failure. Only
  night sessions wait: once today's brief is ``posted`` or ``own brief`` they are marked without
  a note (the brief lists them), they wait while the brief is still to come, and otherwise they
  go out in one note headed for the night (the heading is left out when day sessions share the
  note). A day session that falls due is named as usual.
- **Write before the post.** ``notified``, ``named``, ``sent`` and ``note_at`` are written first.
  A definite refusal takes them back for a retry, :data:`RETRY_GAP_S` seconds later (``retry``);
  the :data:`MAX_TRIES`-th refusal keeps the marks, with no dot and no hourly count. No answer
  keeps everything.

A deploy note: each scan reads the wrap-up call's control record. A call not seen before
(``deploy``: ``key@since``) that is ``waiting`` with its deadline ahead, while some top level
session is busy, gets one note naming up to five of them. It ignores the hourly limit and the
night, and a refusal keeps its mark (a late deploy note is no use).

``note_at`` (the time of the newest note) is the row's, written here; what the owner has opened
is :mod:`ae_omni_policies.master_seen`'s, written only by its route. :func:`unseen` compares.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ae_omni_policies import (
    compact_queue,
    deploy_wrapup,
    master_chat,
    master_seen,
    question_shape,
    role_prefs,
    sessions,
    your_move,
)

_logger = logging.getLogger(__name__)

SCAN_S = 60.0
#: Seconds of connected host time a session must have been failed before it is named.
DUE_S = 600.0
#: A session named in a note is not named again for this long.
NAMED_S = 6 * 3600.0
NAMED_MAX = 5
PER_HOUR = 4
#: Tries of one note when the server refuses, and the seconds between two tries.
MAX_TRIES = 3
RETRY_GAP_S = 600.0
#: One step of a session's clock is at most this long, so a stalled loop adds no hours.
MAX_STEP_S = 300.0
TITLE_MAX = 60
UNTITLED = "untitled"

HEADER = "**Server note · {at}**"
NIGHT_INTRO = "Stopped since midnight:"
STOPPED_LINE = "`{title}` {reason} at {at} and is still stopped."
OPEN_LINK = " [Open it]({url})"
MORE_LINE = "And {n} more are stopped."
DEPLOY_LINE = (
    "A deploy restarts the box at about {at}. Still working: {titles}. "
    "They were told to finish their step and stop."
)
DEPLOY_MORE = " and {n} more"

#: The fields this module owns in the state row; the brief's writes keep them.
ROW_FIELDS = ("notified", "named", "sent", "deploy", "note_at", "retry")


@dataclass
class _Clock:
    """When the loop first saw a session failed, and its connected seconds since."""

    first: float
    last: float
    episode: str
    connected: float = 0.0


#: Per user key, then per session id. The other module values are shared and safe to share: the
#: constants and fixed texts never change, and ``_last_scan`` is keyed by user too.
_clocks: dict[str, dict[str, _Clock]] = {}
_last_scan: dict[str, float] = {}
#: Users whose session list was cut short at the last scan, so the warning is logged once.
_cut_short: set[str] = set()


def reset() -> None:
    """Forget the in-memory clocks (tests)."""
    _clocks.clear()
    _last_scan.clear()
    _cut_short.clear()


def forget_except(keys: Any) -> None:
    """Drop the clocks and scan times of users that no longer have a master chat registered."""
    for table in (_clocks, _last_scan):
        for key in [k for k in table if k not in keys]:
            del table[key]
    _cut_short.intersection_update(keys)


def _notes() -> Any:
    # master_notes imports this module at its top, so this one reaches back for its helpers.
    from ae_omni_policies import master_notes

    return master_notes


def _title(conv: Any) -> str:
    return question_shape.link_safe_title(sessions.display_title(conv))[:TITLE_MAX].strip() or (
        UNTITLED
    )


def _url(session_id: str) -> str | None:
    from ae_omni_policies.mcp import session_url
    from ae_omni_policies.omni import Settings

    return session_url(Settings.from_env(), f"/c/{session_id}")


def failure_text(
    named: list[Any], more: int, *, now: datetime, tz: ZoneInfo, night: bool = False
) -> str:
    """The note for *named* failed sessions (and *more* not named), in the fixed sentences."""
    parts = [HEADER.format(at=now.astimezone(tz).strftime("%H:%M"))]
    if night:
        parts.append(NIGHT_INTRO)
    for conv in named:
        line = STOPPED_LINE.format(
            title=_title(conv),
            reason=your_move.stopped_reason(conv),
            at=your_move.stopped_at(conv, tz=tz, now=now),
        )
        url = _url(conv.id)
        parts.append(line + (OPEN_LINK.format(url=url) if url else ""))
    if more > 0:
        parts.append(MORE_LINE.format(n=more))
    return "\n\n".join(parts)


def deploy_text(busy: list[Any], *, deadline: float, now: datetime, tz: ZoneInfo) -> str:
    """The deploy note: the restart time and up to five busy sessions."""
    titles = ", ".join(f"`{_title(conv)}`" for conv in busy[:NAMED_MAX])
    if len(busy) > NAMED_MAX:
        titles += DEPLOY_MORE.format(n=len(busy) - NAMED_MAX)
    at = datetime.fromtimestamp(deadline, tz).strftime("%H:%M")
    header = HEADER.format(at=now.astimezone(tz).strftime("%H:%M"))
    return f"{header}\n\n{DEPLOY_LINE.format(at=at, titles=titles)}"


def _host_connected(conv: Any) -> bool:
    """Whether *conv*'s host is connected to the server (``auto_resume.runner_alive``'s registry).

    A session with no host recorded, or a server with no registry to ask, reads as connected, so
    the clock is never frozen by a question nobody can answer.
    """
    registry = getattr(getattr(_notes()._app, "state", None), "host_registry", None)
    host_id = getattr(conv, "host_id", None)
    if registry is None or not host_id:
        return True
    try:
        return registry.get(host_id) is not None
    except Exception:  # noqa: BLE001 (a registry fault must not stop the scan)
        _logger.warning("master alerts: the host registry could not be asked", exc_info=True)
        return True


def _advance(key: str, failed: list[Any], ts: float) -> dict[str, _Clock]:
    """Move *key*'s failed sessions' clocks to *ts*; forget its sessions that are not failed.

    A session that failed again under a new episode key starts a new clock.
    """
    clocks = _clocks.setdefault(key, {})
    ids = {conv.id for conv in failed}
    for sid in [sid for sid in clocks if sid not in ids]:
        del clocks[sid]
    for conv in failed:
        episode = your_move.episode_key(conv)
        clock = clocks.get(conv.id)
        if clock is None or clock.episode != episode:
            clocks[conv.id] = _Clock(first=ts, last=ts, episode=episode)
            continue
        step = max(0.0, min(ts - clock.last, MAX_STEP_S))
        clock.last = ts
        if _host_connected(conv):
            clock.connected += step
    return clocks


def _stopped_ts(conv: Any) -> float:
    return float(conv.updated_at or conv.created_at or 0)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _save(path: Path | None, key: str, updates: dict[str, Any]) -> None:
    mn = _notes()
    users = mn._read(path)
    row = users.get(key, {})
    row.update(updates)
    users[key] = row
    mn._write(path, users)


def _brief_verdict(row: dict[str, Any], *, now: datetime, start: datetime, brief_on: bool) -> str:
    """What to do with sessions due before the brief time: ``mark``, ``wait`` or ``send``."""
    if now.weekday() > 4 or not brief_on:
        return "send"
    if row.get("brief_date") == now.date().isoformat():
        result = str(row.get("brief_result") or "")
        if result in ("posted", "own brief"):
            return "mark"
        return "wait" if result == "posting" else "send"
    return "send" if now >= start + _notes().WINDOW else "wait"


async def _post(session_id: str, text: str) -> tuple[str, str]:
    """``("posted" | "refused" | "no answer", detail)``."""
    mn = _notes()
    if mn._app is None or mn._identity is None:
        return "no answer", "off"
    body = {"type": "external_assistant_message", "data": {"agent": "orchestrator", "text": text}}
    status, detail = await compact_queue.post_event(mn._app, mn._identity, session_id, body)
    if status == 0:
        return "no answer", detail
    if 200 <= status < 300:
        denied = compact_queue.denied_reason(detail)
        return ("posted", "") if denied is None else ("refused", f"denied by policy: {denied}")
    return "refused", f"HTTP {status}"


async def _failures(
    key: str,
    session_id: str,
    rows: list[Any],
    user: str,
    now: datetime,
    tz: ZoneInfo,
    path: Path | None,
) -> None:
    mn = _notes()
    ts = now.timestamp()
    failed = your_move.stopped_conversations(rows)
    clocks = _advance(key, failed, ts)
    row = _dict((await asyncio.to_thread(mn._read, path)).get(key))
    ids = {conv.id for conv in failed}
    raw = row.get("notified")
    if raw is None:
        # First run: what is failed now is old news, and nothing goes out.
        notified = {conv.id: your_move.episode_key(conv) for conv in failed}
        await asyncio.to_thread(_save, path, key, {"notified": notified})
        return
    notified = {sid: ep for sid, ep in _dict(raw).items() if sid in ids}
    named = {
        sid: float(t)
        for sid, t in _dict(row.get("named")).items()
        if mn._number(t) and ts - mn._number(t) < NAMED_S
    }
    raw_sent = row.get("sent")
    sent = [
        t
        for t in (mn._number(x) for x in (raw_sent if isinstance(raw_sent, list) else []))
        if 0 < ts - t < 3600
    ]
    due = [
        conv
        for conv in failed
        if clocks[conv.id].connected >= DUE_S
        and notified.get(conv.id) != your_move.episode_key(conv)
        and conv.id not in named
    ]
    at = await asyncio.to_thread(lambda: role_prefs.store().master_brief_at(user))
    start = mn._brief_start(now.date(), at or role_prefs.DEFAULT_BRIEF_AT, tz)
    held_marks: list[Any] = []
    # A night session stopped today from 00:00 to the brief time; every other one is a day session.
    midnight = datetime.combine(now.date(), time(0), tz).timestamp()

    def is_night(conv: Any) -> bool:
        # A rename moves ``updated_at``; the first sighting is the server's, so take the earlier.
        stopped = min(_stopped_ts(conv), clocks[conv.id].first)
        return midnight <= stopped < start.timestamp()

    night = [c for c in due if is_night(c)]
    if now < start:
        # Only the night's sessions wait for the brief; one that stopped before midnight is named.
        due = [c for c in due if not is_night(c)]
    else:
        verdict = _brief_verdict(row, now=now, start=start, brief_on=at is not None)
        if night and verdict == "mark":
            held_marks = night
        if night and verdict != "send":
            gone = {c.id for c in night}
            due = [c for c in due if c.id not in gone]
    for conv in held_marks:
        notified[conv.id] = your_move.episode_key(conv)
    base = {"notified": notified, "named": named, "sent": sent}
    retry = _dict(row.get("retry"))
    waiting_retry = bool(retry) and 0 <= ts - mn._number(retry.get("at")) < RETRY_GAP_S
    if not due and row.get("retry") is not None:
        base["retry"] = None  # nothing left to retry, so the next note starts with all its tries
    if not due or len(sent) >= PER_HOUR or waiting_retry:
        if base != {k: row.get(k) for k in base} or held_marks:
            await asyncio.to_thread(_save, path, key, base)
        return
    shown, more = due[:NAMED_MAX], max(0, len(due) - NAMED_MAX)
    text = failure_text(shown, more, now=now, tz=tz, night=all(is_night(c) for c in shown))
    previous_note_at = row.get("note_at")
    for conv in due:
        notified[conv.id] = your_move.episode_key(conv)
        named[conv.id] = ts
    await asyncio.to_thread(
        _save, path, key, {**base, "sent": [*sent, ts], "note_at": ts, "retry": None}
    )
    kind, detail = await _post(session_id, text)
    if kind == "posted":
        _logger.info(
            "master alerts: a note named %d stopped session(s) for %s", len(due), session_id
        )
    elif kind == "refused":
        tries = int(mn._number(retry.get("tries"))) + 1
        if tries >= MAX_TRIES:
            _logger.warning(
                "master alerts: the server refused the note for %s %d times (%s); giving up on it",
                session_id,
                tries,
                detail,
            )
            # No note was written: no dot for it, and no count against the hour. The marks stay.
            await asyncio.to_thread(
                _save,
                path,
                key,
                {
                    "notified": notified,
                    "named": named,
                    "sent": sent,
                    "note_at": previous_note_at,
                    "retry": None,
                },
            )
            return
        for conv in due:
            notified.pop(conv.id, None)
            named.pop(conv.id, None)
        await asyncio.to_thread(
            _save,
            path,
            key,
            {
                "notified": notified,
                "named": named,
                "sent": sent,
                "note_at": previous_note_at,
                "retry": {"tries": tries, "at": ts},
            },
        )
        _logger.info("master alerts: note for %s refused (%s), will retry", session_id, detail)
    else:
        _logger.warning("master alerts: no answer posting the note for %s: %s", session_id, detail)


async def _deploy(
    key: str,
    session_id: str,
    rows: list[Any],
    now: datetime,
    tz: ZoneInfo,
    path: Path | None,
) -> None:
    mn = _notes()
    control = await asyncio.to_thread(deploy_wrapup.cached_control)
    if not isinstance(control, dict) or control.get("state") != "waiting":
        return
    ts = now.timestamp()
    deadline = mn._number(control.get("deadline"))
    if deadline <= ts:
        return
    call = f"{control.get('key')}@{control.get('since')}"
    row = (await asyncio.to_thread(mn._read, path)).get(key, {})
    if row.get("deploy") == call:
        return
    busy = [
        conv
        for conv in rows
        if not master_chat.is_master(conv.id) and deploy_wrapup.session_state(conv) == "busy"
    ]
    if not busy:
        return
    text = deploy_text(busy, deadline=deadline, now=now, tz=tz)
    await asyncio.to_thread(_save, path, key, {"deploy": call, "note_at": ts})
    kind, detail = await _post(session_id, text)
    if kind == "refused":
        await asyncio.to_thread(_save, path, key, {"note_at": row.get("note_at")})
        _logger.warning(
            "master alerts: the server refused the deploy note for %s (%s)", session_id, detail
        )
    elif kind == "no answer":
        _logger.warning(
            "master alerts: no answer posting the deploy note for %s: %s", session_id, detail
        )


async def scan(key: str, session_id: str, now: datetime, tz: ZoneInfo, path: Path | None) -> None:
    """One user's scan, when :data:`SCAN_S` has passed since the last; see the module docstring."""
    mn = _notes()
    ts = now.timestamp()
    last = _last_scan.get(key)
    if last is not None and 0 <= ts - last < SCAN_S - 1:
        return
    _last_scan[key] = ts
    user = "local" if key == master_chat.SINGLE_USER_KEY else key
    if not await asyncio.to_thread(lambda: role_prefs.store().master_alerts(user)):
        _clocks.pop(key, None)  # a clock covers only time the loop watched
        return
    if not await asyncio.to_thread(mn._qualifies, key, session_id):
        _clocks.pop(key, None)
        return
    owner = None if key == master_chat.SINGLE_USER_KEY else key
    rows, truncated = await asyncio.to_thread(
        lambda: sessions.list_every_top_level(owned_by=owner)
    )
    if not truncated:
        _cut_short.discard(key)
    elif key not in _cut_short:
        _cut_short.add(key)
        _logger.warning("master alerts: the session list for %s was cut short", session_id)
    await _failures(key, session_id, rows, user, now, tz, path)
    await _deploy(key, session_id, rows, now, tz, path)


def unseen(key: str, path: Path | None = None) -> bool:
    """Whether a note is newer than the last time the owner opened the master chat.

    False when the user's notes are off. Blocking (two small files); call it off the event loop.
    """
    user = "local" if key == master_chat.SINGLE_USER_KEY else key
    if not role_prefs.store().master_alerts(user):
        return False
    mn = _notes()
    note_at = mn._number(mn._read(path or mn.state_path()).get(key, {}).get("note_at"))
    return note_at > 0 and note_at > master_seen.store().get(key)


__all__ = ["ROW_FIELDS", "deploy_text", "failure_text", "reset", "scan", "unseen"]
