"""Urgent notes in the master chat (2026-11-28): a failed session, a failed unit, a host.

Called from the brief loop's tick (:mod:`ae_omni_policies.master_notes`), so that task stays the
only writer of ``ae-master-notes.json``. Every :data:`SCAN_S` seconds, for each master chat that
qualifies as the brief requires, when the user's ``master_alerts`` setting is not off.

The threat it is built against: every session on the box carries the owner's login and can set
its own title, and text a session read can steer it. So a note starts no agent turn. The server
posts it as its own assistant message (``external_assistant_message``, answered 202 with
``queued: false``), in the fixed sentences below, with a link it builds from the session id. The
reason is a fixed phrase chosen from the error code; nothing is ever taken from an error message
or a transcript, and a title sits inside a code span after :func:`question_shape.link_safe_title`.

A note names families, not helpers (:mod:`ae_omni_policies.families`, over the owner's own
rows): one line per family, under the lead's title, with the lead's link. The marks below stay
per session.

Every note is one plain line (2026-12-01): the title, what happened, one link, and a count of
the others when more than one family is named. No header, no card, no per-session rows. A deploy
posts no note at all: nothing in "still working" is a thing to act on, and ``deploy_status``
answers on demand. The master chat keeps its context small; live load stays in the sidebar and
the Admin Center.

Live card (2026-12-03): the same ``master_alerts`` switch is the live card's. With it on, the
stopped-session note is not posted: the card at the top of the chat lists stopped work, and the
scan only records the session as named and stamps ``note_at`` so the sidebar dot still lights.
Watcher notes (a failed unit, a host) still post.

A failed session (the list is :func:`your_move.stopped_conversations`, the one the brief reads)
is named once :data:`DUE_S` seconds of *connected* host time have passed since the loop first saw
it failed (in memory only; a host that is away pauses the clock, a session running again is
forgotten). Then:

- **Once per failure.** The row's ``notified`` maps a session id to its episode key (the failed
  runner and the reason code). Ids that are no longer failed are pruned. A session named in a
  note waits :data:`NAMED_S` before it is named again, even under a new key (``named``).
- **First run.** A row with no ``notified`` records every session failed now and posts nothing.
- **One note per scan**, one family named and a count of the rest, and at
  most :data:`PER_HOUR` notes per user in a rolling hour (``sent``). Sessions over the limit stay
  due. Every due session is marked ``notified``; only the sessions the note shows by name (a
  lead's own stop, and one helper per family) are marked ``named``.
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

``note_at`` (the time of the newest note) is the row's, written here; what the owner has opened
is :mod:`ae_omni_policies.master_seen`'s, written only by its route. :func:`unseen` compares.

The watcher (:mod:`ae_omni_policies.watch`, 2026-11-30) runs from the same scan, with the
notes off too, since the brief reads its first sightings. Its urgent findings (disk, unit,
host) are a third note type under the same rules: once per finding and fingerprint, the same
:data:`NAMED_S`, :data:`NAMED_MAX`, hourly count (shared), write before post and tries. Its
marks sit under the row's ``watch`` key, are pruned only here, and never for a source that
could not be read. Each source's first read with a rules file, known or not, records what
it holds and posts nothing. A
night finding is marked without a note only when the posted brief's shown rows hold it. Its
findings name no session, so there is no family to fold.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ae_omni_policies import (
    compact_queue,
    families,
    master_chat,
    master_mode,
    master_seen,
    question_shape,
    role_prefs,
    sessions,
    watch,
    watch_rules,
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
#: The registry of posted notes the page may draw as cards.
CARDS_MAX = 50
CARD_KEEP_S = 30 * 86_400.0
#: One row's ``cards`` stays under this as written, so no row can push the shared file over
#: :data:`ae_omni_policies.master_notes.MAX_FILE_BYTES`, where every row reads empty.
CARDS_MAX_BYTES = 64 * 1024
ITEM_ID_MAX = 64

STOPPED_LINE = "`{title}`{tag} {reason} at {at} and is still stopped."
HELPER_LINE = "`{title}`{tag}: its helper `{helper}` {reason} at {at} and is still stopped."
OPEN_LINK = " [Open it]({url})"
MORE_LINE = "And {n} more are stopped."
#: The watcher's fixed sentences, by topic; ``{line}`` is its cleaned, code-spanned need line.
TOPIC_LINES = {
    "disk": "Disk or memory needs a look: {line}",
    "unit": "A unit failed: {line}",
    "host": "A host needs a look: {line}",
}
WATCH_MORE_LINE = "And {n} more need a look."
ADMIN_LINK = "[Open the Admin Center]({url})"

#: The fields this module owns in the state row; the brief's writes keep them.
ROW_FIELDS = ("notified", "named", "sent", "deploy", "note_at", "retry", "cards", "watch")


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
#: Users whose notes are listing each session because the families could not be read.
_unfolded: set[str] = set()


#: Post the one-line stopped-session note into the thread. Off since the live card (2026-12-03):
#: the card lists stopped work and the sidebar dot still lights. Kept as a switch so the note path
#: stays tested for a server whose web client has no card.
STOPPED_NOTES = False


def reset() -> None:
    """Forget the in-memory clocks (tests)."""
    _clocks.clear()
    _last_scan.clear()
    _cut_short.clear()
    _unfolded.clear()
    global _bad_public_url_logged
    _bad_public_url_logged = False


def forget_except(keys: Any) -> None:
    """Drop the clocks and scan times of users that no longer have a master chat registered."""
    for table in (_clocks, _last_scan):
        for key in [k for k in table if k not in keys]:
            del table[key]
    _cut_short.intersection_update(keys)
    _unfolded.intersection_update(keys)


def _notes() -> Any:
    # master_notes imports this module at its top, so this one reaches back for its helpers.
    from ae_omni_policies import master_notes

    return master_notes


def _title(conv: Any) -> str:
    return question_shape.link_safe_title(sessions.display_title(conv))[:TITLE_MAX].strip() or (
        UNTITLED
    )


PUBLIC_URL_ENV = "AE_PUBLIC_URL"
_PUBLIC_URL_RE = re.compile(
    r"(https?)://([a-z0-9](?:[a-z0-9.-]*[a-z0-9])?)(?::([0-9]{1,5}))?/?", re.IGNORECASE
)
_bad_public_url_logged = False


def _plain_if_numeric(host: str) -> bool:
    """A host that ends in a number (as a browser reads it) must be four plain decimal parts."""
    parts = host.split(".")
    last = parts[-1].lower()
    if not (
        last.isdigit()
        or (last.startswith("0x") and all(c in "0123456789abcdef" for c in last[2:]))
    ):
        return True
    return len(parts) == 4 and all(
        p.isdigit() and int(p) <= 255 and (p == "0" or not p.startswith("0")) for p in parts
    )


def _public_url() -> str | None:
    """``AE_PUBLIC_URL`` as ``scheme://host[:port]``, or None when unset or not a plain address.

    The value ends up inside a markdown link in the owner's chat, so only an allow-list passes:
    http(s), an ASCII host name or IPv4 address, an optional port from 1 to 65535 and an optional
    trailing slash. The warning never prints the value.
    """
    global _bad_public_url_logged
    raw = os.environ.get(PUBLIC_URL_ENV, "").strip()
    if not raw:
        return None
    match = raw.isascii() and _PUBLIC_URL_RE.fullmatch(raw)
    if (
        match
        and ".." not in match[2]
        and (match[3] is None or 1 <= int(match[3]) <= 65535)
        and _plain_if_numeric(match[2])
    ):
        port = f":{int(match[3])}" if match[3] else ""
        return f"{match[1].lower()}://{match[2].lower()}{port}"
    if not _bad_public_url_logged:
        _bad_public_url_logged = True
        _logger.warning(
            "%s is not a plain http(s) address (scheme and host, optional port, no path); "
            "urgent notes carry no link from it.",
            PUBLIC_URL_ENV,
        )
    return None


def _url(session_id: str) -> str | None:
    public = _public_url()
    if public:
        return f"{public}/c/{session_id}"
    from ae_omni_policies.mcp import session_url
    from ae_omni_policies.omni import Settings

    return session_url(Settings.from_env(), f"/c/{session_id}")


def _fold_input(
    convs: list[Any], resolver: families.Resolver
) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
    """*convs* as the items :mod:`ae_omni_policies.families` folds, and each family's title."""
    items: list[dict[str, Any]] = []
    titles: dict[str, dict[str, str]] = {}
    for conv in convs:
        found = resolver.lead_of(conv)
        items.append(
            {
                "id": conv.id,
                "title": _title(conv),
                "lead": found.lead,
                "outcome": found.kind,
                "why": found.why,
            }
        )
        lead = conv if found.lead == conv.id else resolver.row(found.lead)
        titles[found.lead] = {"title": _title(lead)}
    return items, titles


@dataclass
class _Note:
    """One note: its text, and the sessions it shows by name."""

    text: str
    card: dict[str, Any] | None
    shown: set[str]


def failure_note(
    due: list[Any],
    resolver: families.Resolver,
    *,
    now: datetime,
    tz: ZoneInfo,
) -> _Note:
    """The note for the *due* sessions among the *failed* ones: one line, the first family's
    title, what happened and one link, plus a count of the other families. Blocking."""
    items, titles = _fold_input(due, resolver)
    for item, conv in zip(items, due, strict=True):
        item["reason"] = your_move.stopped_reason(conv)
        item["at"] = your_move.stopped_at(conv, tz=tz, now=now)
    folded = families.fold_stopped(items, titles)
    row, more = folded[0], len(folded) - 1
    mine = [item for item in items if item["lead"] == row["id"]]
    own = next((i for i in mine if i["outcome"] != families.CHILD), None)
    helper = next((i for i in mine if i["outcome"] == families.CHILD), None)
    named = (row.get("helpers") or {}).get("named")
    tag = f" ({row['orphan']})" if row.get("orphan") else ""
    said = {"title": row["title"], "tag": tag}
    if own is None and named:
        said["helper"] = named["title"]
        line = HELPER_LINE.format(**said, reason=named["why"], at=named["at"])
        shown = {helper["id"]} if helper else set()
    else:
        line = STOPPED_LINE.format(**said, reason=row["reason"], at=row["at"])
        shown = {own["id"]} if own else set()
    url = _url(row["id"])
    line += OPEN_LINK.format(url=url) if url else ""
    if more:
        line += " " + MORE_LINE.format(n=more)
    return _Note(line, None, shown)


def _resolver(rows: list[Any], owner: str | None) -> families.Resolver:
    """The family resolver over the owner's own *rows*. Blocking."""
    from omnigent.runtime import get_conversation_store

    from ae_omni_policies import router

    permissions = None if owner is None else router._permission_store()
    return families.Resolver(rows, get_conversation_store(), owner, permissions)


class _Flat:
    """Every session its own family, so a note reads as one line per session."""

    def lead_of(self, conv: Any) -> families.FamilyOutcome:
        return families.FamilyOutcome(families.SOLO, conv.id)

    def row(self, _session_id: str) -> Any | None:
        return None


def _build(key: str, rows: list[Any], owner: str | None, make: Callable[[Any], _Note]) -> _Note:
    """*make*'s note by family. When that raises, the same note by session:
    a family that cannot be read must not silence the urgent notes. Blocking."""
    try:
        note = make(_resolver(rows, owner))
    except Exception:  # noqa: BLE001 (the words matter more than the folding)
        if key not in _unfolded:
            _unfolded.add(key)
            _logger.warning(
                "master alerts: the session families for %s could not be read; "
                "notes list each session",
                key,
                exc_info=True,
            )
        note = make(_Flat())
        note.card = None
    else:
        _unfolded.discard(key)
    return note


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
    """``("posted" | "refused" | "no answer", detail)``; for ``posted`` the detail is the stored
    item's id, or empty when the answer carries none."""
    mn = _notes()
    if mn._app is None or mn._identity is None:
        return "no answer", "off"
    body = {"type": "external_assistant_message", "data": {"agent": "orchestrator", "text": text}}
    status, detail = await compact_queue.post_event(
        mn._app, mn._identity, session_id, body, timeout=mn.POST_TIMEOUT_S
    )
    if status == 0:
        return "no answer", detail
    if 200 <= status < 300:
        denied = compact_queue.denied_reason(detail)
        if denied is not None:
            return "refused", f"denied by policy: {denied}"
        return "posted", _item_id(detail)
    return "refused", f"HTTP {status}"


async def post_note(session_id: str, text: str) -> bool:
    """Post one fixed *text* line into master chat *session_id* as the owner; ``True`` when it
    was accepted. For callers outside this module (the quiet scheduled runs sweep)."""
    kind, _detail = await _post(session_id, text)
    return kind == "posted"


def _item_id(answer: str) -> str:
    """The ``item_id`` of the events route's answer, else empty."""
    try:
        found = _dict(json.loads(answer)).get("item_id")
    except ValueError:
        return ""
    return found if isinstance(found, str) and 0 < len(found) <= ITEM_ID_MAX else ""


def _append_card(path: Path | None, key: str, entry: dict[str, Any]) -> None:
    """Add *entry* to the row's ``cards``, dropping old ones and all but the newest. Blocking."""
    mn = _notes()
    raw = mn._read(path).get(key, {}).get("cards")
    kept = [
        old
        for old in (raw if isinstance(raw, list) else [])
        if isinstance(old, dict) and entry["ts"] - mn._number(old.get("ts")) < CARD_KEEP_S
    ]
    kept = [*kept, entry][-CARDS_MAX:]
    # Measured as the file writer dumps it, where one non-ASCII character takes six bytes or more.
    while kept and len(json.dumps(kept, separators=(",", ":"))) >= CARDS_MAX_BYTES:
        del kept[0]
    _save(path, key, {"cards": kept})


async def _keep_card(
    key: str, session_id: str, item: str, note: _Note, ts: float, path: Path | None
) -> None:
    """Record a posted note so the page may draw it as a card; without this it stays text."""
    if note.card is None:
        return
    if not item:
        _logger.warning("master alerts: no item id for the note in %s; it stays text", session_id)
        return
    entry = {
        "session": session_id,
        "item": item,
        "sha": hashlib.sha256(note.text.encode()).hexdigest(),
        "ts": ts,
        "card": note.card,
    }
    try:
        await asyncio.to_thread(_append_card, path, key, entry)
    except Exception:  # noqa: BLE001 (the note is out; only its card is lost)
        _logger.warning(
            "master alerts: the card for the note in %s was not saved; it stays text",
            session_id,
            exc_info=True,
        )
        return
    from ae_omni_policies import router

    # The page asks as the note streams in, before this save; that cached miss must not last.
    router._MASTER_NOTES.pop(key, None)


async def _failures(
    key: str,
    session_id: str,
    rows: list[Any],
    user: str,
    owner: str | None,
    now: datetime,
    tz: ZoneInfo,
    path: Path | None,
    *,
    quiet: bool = False,
    off: bool = False,
) -> None:
    """Name the sessions that stayed stopped; with *quiet* (the live card is on) mark the sidebar
    dot and the sessions as named, but post nothing: the card lists the stopped work. With *off*
    (the master chat is Off) mark every due session before any cap, retry or night rule, so
    nothing seen during Off posts after it."""
    mn = _notes()
    ts = now.timestamp()
    failed = await asyncio.to_thread(your_move.stopped_conversations, rows)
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
    if off:
        for conv in due:
            notified[conv.id] = your_move.episode_key(conv)
            named[conv.id] = ts
        skipped = {"notified": notified, "named": named, "sent": sent, "retry": None}
        await asyncio.to_thread(_save, path, key, skipped)
        return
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
    if quiet:
        for conv in due:
            notified[conv.id] = your_move.episode_key(conv)
            named[conv.id] = ts
        await asyncio.to_thread(_save, path, key, {**base, "note_at": ts, "retry": None})
        return
    note = await asyncio.to_thread(
        _build,
        key,
        rows,
        owner,
        lambda resolver: failure_note(due, resolver, now=now, tz=tz),
    )
    previous_note_at = row.get("note_at")
    for conv in due:
        notified[conv.id] = your_move.episode_key(conv)
        if conv.id in note.shown:
            named[conv.id] = ts
    await asyncio.to_thread(
        _save, path, key, {**base, "sent": [*sent, ts], "note_at": ts, "retry": None}
    )
    kind, detail = await _post(session_id, note.text)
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


def watch_text(named: list[Any], more: int) -> str:
    """The note for the watcher's urgent findings: one line, the first finding and one link."""
    line = TOPIC_LINES[named[0].topic].format(line=named[0].line)
    if url := watch.admin_url():
        line += " " + ADMIN_LINK.format(url=url)
    if more + len(named) - 1 > 0:
        line += " " + WATCH_MORE_LINE.format(n=more + len(named) - 1)
    return line


async def _urgent(
    key: str,
    session_id: str,
    found: watch.Collected,
    rows: list[Any],
    user: str,
    now: datetime,
    tz: ZoneInfo,
    path: Path | None,
    *,
    off: bool = False,
) -> None:
    """Post the watcher's urgent findings; with *off* (the master chat is Off) mark every due
    finding before any cap, retry or night rule and post nothing, so leaving Off posts none."""
    mn = _notes()
    if found.rules != watch_rules.OK:
        return  # no rules, nothing to judge: the marks stay as they are
    ts = now.timestamp()
    row = _dict((await asyncio.to_thread(mn._read, path)).get(key))
    state = _dict(row.get("watch"))
    urgent = watch.urgent(found)
    present = {f.id for f in urgent}
    ran = [s for s in state.get("ran") or [] if isinstance(s, str)]
    # id to [fingerprint, source]; an id goes only when its source was read and lacks it.
    notified = {
        fid: mark
        for fid, mark in _dict(state.get("notified")).items()
        if fid in present
        or not (isinstance(mark, list) and mark[-1] in found.sources - found.unknown)
    }
    # A source's first read records what is there now: old news, and nothing goes out. A
    # first read that came back unknown counts, so what turns up later is posted.
    for f in urgent:
        if f.source not in ran:
            notified[f.id] = [f.fp, f.source]
    ran = sorted(set(ran) | found.sources)
    named = {
        fid: mn._number(t)
        for fid, t in _dict(state.get("named")).items()
        if mn._number(t) and ts - mn._number(t) < NAMED_S
    }
    raw_sent = row.get("sent")
    sent = [
        t
        for t in (mn._number(x) for x in (raw_sent if isinstance(raw_sent, list) else []))
        if 0 < ts - t < 3600
    ]
    due = [f for f in urgent if notified.get(f.id) != [f.fp, f.source] and f.id not in named]
    if off:
        marks = {f.id: [f.fp, f.source] for f in due}
        skipped = {
            **state,
            "since": found.since,
            "notified": {**notified, **marks},
            "named": named,
            "ran": ran,
            "retry": None,
        }
        await asyncio.to_thread(_save, path, key, {"watch": skipped})
        return
    at = await asyncio.to_thread(lambda: role_prefs.store().master_brief_at(user))
    start = mn._brief_start(now.date(), at or role_prefs.DEFAULT_BRIEF_AT, tz)
    midnight = datetime.combine(now.date(), time(0), tz).timestamp()

    def is_night(f: Any) -> bool:
        first = mn._number(found.since.get(f"u:{f.source}:{f.id}")) or ts
        return midnight <= first < start.timestamp()

    marked = False
    if now < start:
        due = [f for f in due if not is_night(f)]
    elif any(is_night(f) for f in due):
        verdict = _brief_verdict(row, now=now, start=start, brief_on=at is not None)
        if verdict == "wait":
            due = [f for f in due if not is_night(f)]
        elif verdict == "mark":
            from ae_omni_policies import watch_fix

            # The brief hides what "Leave all" muted, so a muted finding is not marked.
            shown = await asyncio.to_thread(watch_fix.unmuted, replace(found), key, ts)
            shown_rows, _ = watch.needs_look(shown, rows)
            listed = {fid for r in shown_rows for fid in r["ids"]}
            for f in [f for f in due if is_night(f) and f.id in listed]:
                notified[f.id] = [f.fp, f.source]
                marked = True
            due = [f for f in due if notified.get(f.id) != [f.fp, f.source]]
    retry = _dict(state.get("retry"))
    waiting_retry = bool(retry) and 0 <= ts - mn._number(retry.get("at")) < RETRY_GAP_S
    if not due:
        retry = {}
    base = {
        **state,
        "since": found.since,
        "notified": notified,
        "named": named,
        "ran": ran,
        "retry": retry or None,
    }
    if not due or len(sent) >= PER_HOUR or waiting_retry:
        if base != state or marked:
            await asyncio.to_thread(_save, path, key, {"watch": base})
        return
    shown, more = due[:NAMED_MAX], max(0, len(due) - NAMED_MAX)
    text = watch_text(shown, more)
    previous_note_at = row.get("note_at")
    marks = {f.id: [f.fp, f.source] for f in due}
    done = {
        **base,
        "notified": {**notified, **marks},
        "named": {**named, **dict.fromkeys(marks, ts)},
        "retry": None,
    }
    await asyncio.to_thread(_save, path, key, {"watch": done, "sent": [*sent, ts], "note_at": ts})
    kind, detail = await _post(session_id, text)
    if kind == "posted":
        _logger.info("master alerts: a watcher note named %d finding(s)", len(due))
    elif kind == "refused":
        tries = int(mn._number(retry.get("tries"))) + 1
        undo: dict[str, Any] = {"sent": sent, "note_at": previous_note_at}
        if tries >= MAX_TRIES:
            _logger.warning(
                "master alerts: the server refused the watcher note %d times (%s); giving up",
                tries,
                detail,
            )
            undo["watch"] = done
        else:
            undo["watch"] = {**base, "retry": {"tries": tries, "at": ts}}
            _logger.info("master alerts: watcher note refused (%s), will retry", detail)
        await asyncio.to_thread(_save, path, key, undo)
    else:
        _logger.warning("master alerts: no answer posting the watcher note: %s", detail)


async def scan(key: str, session_id: str, now: datetime, tz: ZoneInfo, path: Path | None) -> None:
    """One user's scan, when :data:`SCAN_S` has passed since the last; see the module docstring."""
    mn = _notes()
    ts = now.timestamp()
    last = _last_scan.get(key)
    if last is not None and 0 <= ts - last < SCAN_S - 1:
        return
    _last_scan[key] = ts
    user = "local" if key == master_chat.SINGLE_USER_KEY else key
    alerts_on = await asyncio.to_thread(lambda: role_prefs.store().master_alerts(user))
    if not alerts_on:
        _clocks.pop(key, None)  # a clock covers only time the loop watched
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
    # Off (2026-12-03): the scan still runs (the cards at the top keep updating) but posts nothing.
    off = await asyncio.to_thread(master_mode.off, key)
    if alerts_on:
        # The live card (the same switch) shows stopped work, so no note is posted for it.
        quiet = not STOPPED_NOTES
        await _failures(key, session_id, rows, user, owner, now, tz, path, quiet=quiet, off=off)
    found = await watch.scan(key, session_id, rows, truncated, now, tz, path)
    if alerts_on:
        await _urgent(key, session_id, found, rows, user, now, tz, path, off=off)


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


__all__ = [
    "ROW_FIELDS",
    "failure_note",
    "post_note",
    "reset",
    "scan",
    "unseen",
    "watch_text",
]
