"""The master chat as a watcher: what needs a look (2026-11-30).

Checks every install runs over the owner's own sessions (``docs/features/master-chat.md``,
"The watcher"): a helper left open with its work done, a side chat on an archived chat, a
silent turn and a status that is out of date. Stopped sessions are the list
:mod:`ae_omni_policies.master_alerts` already reads. Box, git and host faults come only
through a rules file (:mod:`ae_omni_policies.watch_rules`) and a relay's posts
(:mod:`ae_omni_policies.watch_host`).

:func:`collect` is read by two callers. The tick (:func:`scan`, from
:mod:`ae_omni_policies.master_alerts`) is the only one that reads pull requests, keeps the
host clock and writes the state row's ``watch`` key. The ``GET /v1/ae/master-chat/watch``
route computes the same list live and writes nothing, so a fixed fault leaves at once.

Nothing here changes a session, and no text a session or GitHub wrote leaves except a title
cleaned into a code span.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from omnigent.server.auth import RESERVED_USER_LOCAL

from ae_omni_policies import (
    deploy_wrapup,
    families,
    finished,
    labels,
    master_chat,
    question_shape,
    sessions,
    watch_host,
    watch_rules,
    your_move,
)
from ae_omni_policies.watch_rules import Finding

_logger = logging.getLogger(__name__)

HOUR = 3600.0
HELPER_IDLE_S = 2 * HOUR
LEAD_DONE_S = 2 * HOUR
SIDE_CHAT_S = 24 * HOUR
SILENT_S = 2 * HOUR
STALE_STATUS_S = 24 * HOUR
#: One session's pull request state is read again no sooner than this; merged is final.
PR_READ_S = 900.0
#: How often the tick reads the Admin Center's items.
BOX_READ_S = 300.0
#: Host findings older than this say when they were read, then are dropped.
HOST_OLD_S = 2 * HOUR
HOST_DROP_S = 26 * HOUR
HOST_SILENT_S = 3 * HOUR
ROWS_MAX = 8
MERGED_PHRASE = "is still open and its pull requests are merged"
LOST_LINE = "A box fix was never confirmed."
TITLE_MAX = 60

SIDE_CHAT_LABEL = "omnigent.side_chat"
SIDE_CHAT_SOURCE_LABEL = "omnigent.side_chat.source_id"
ADMIN_PATH = "/extensions/analyticendeavors.parking-lot/fabric"

STOPPED = "stopped"
FINISHED_CHILD = "finished_child"
SIDE_CHAT = "side_chat"
SILENT = "silent"
STALE_STATUS = "stale_status"

SESSIONS = "session"
OFFLINE = "offline"
RELAY = "relay"

MERGED = "merged"
NOT_MERGED = "not merged"
UNKNOWN = "unknown"

RULES_ERROR_LINE = "The watcher rules file could not be read."
SILENT_RELAY_LINE = "The box watcher has not reported since {at}."
OFFLINE_LINE = "The host has been offline for over {minutes} minutes."


@dataclass
class Collected:
    findings: list[Finding] = field(default_factory=list)
    #: The sources this pass read, and those of them whose absence of a finding proves nothing.
    sources: set[str] = field(default_factory=set)
    unknown: set[str] = field(default_factory=set)
    since: dict[str, float] = field(default_factory=dict)
    rules: str = watch_rules.NONE
    relay_at: float | None = None
    resolver: Any = None


#: Per session id: ``(read at, newest item time, state)``.
_pulls: dict[str, tuple[float, float, str]] = {}
#: Per user key: when the tick first saw the host missing.
_offline: dict[str, float] = {}
#: Per user key: ``(read at, rules, answer of watch_rules.forwarded)``.
_box: dict[str, tuple[float, Any, tuple[list[Finding], set[str], set[str]]]] = {}


def reset() -> None:
    """Forget what is held in memory (tests)."""
    _pulls.clear()
    _offline.clear()
    _box.clear()


def _notes() -> Any:
    from ae_omni_policies import master_notes

    return master_notes


def title_of(conv: Any) -> str:
    cleaned = question_shape.link_safe_title(sessions.display_title(conv))
    return cleaned[:TITLE_MAX].strip() or "untitled"


def admin_url() -> str | None:
    from ae_omni_policies import master_alerts

    url = master_alerts._url("x")
    return url.removesuffix("/c/x") + ADMIN_PATH if url else None


def _status(conv: Any) -> str | None:
    return labels.status_of(conv.labels)


def _no_popup(conv: Any) -> bool:
    return not (conv.pending_elicitation_count or 0) and conv.labels.get(labels.GATE) != "open"


def _newest_item(store: Any, conv: Any) -> float:
    """When *conv*'s newest item was written; its creation time when it has none."""
    page = store.list_items(conv.id, order="desc", limit=1)
    return float(page.data[0].created_at if page.data else conv.created_at)


def _source_gone(store: Any, source: str) -> bool:
    bare = source.removeprefix("conv_")
    if not finished.SESSION_ID.fullmatch(bare):
        return False  # a label nobody can read proves nothing
    conv = store.get_conversation(bare)
    return conv is None or bool(conv.archived)


def _session_finding(conv: Any, kind: str, phrase: str, newest: float | None = None) -> Finding:
    """*newest* (the newest item's time) goes into the fingerprint of a fixable finding, so a
    "Leave all" mute ends when the session or its status changes."""
    return Finding(
        id=f"{kind}:{conv.id}",
        kind=kind,
        source=SESSIONS,
        fp=kind if newest is None else f"{kind}:{_status(conv)}:{newest}",
        line=phrase,
        session_id=conv.id,
    )


def _turn_running(conv: Any) -> bool:
    """A turn runs now. ``waiting`` is a turn that ended with background agents still going,
    which :func:`deploy_wrapup.session_state` counts as busy and this check must not."""
    from omnigent.server.routes._sessions.common import _session_status_cache

    status = _session_status_cache.get(conv.id, conv.live_status)
    return status != "waiting" and deploy_wrapup.session_state(conv) == "busy"


def _session_checks(
    rows: list[Any], resolver: Any, store: Any, ts: float, before: Mapping[str, float], out: Any
) -> list[tuple[Any, float]]:
    """Checks 3 to 5 into *out*; returns the idle helpers that wait on a pull request read.

    A session takes the first check that hits it. Sync store reads.
    """
    waiting: list[tuple[Any, float]] = []

    def first_seen(key: str) -> float:
        out.since[key] = float(before.get(key) or ts)
        return ts - out.since[key]

    def check(conv: Any) -> None:
        status = _status(conv)
        if conv.archived or master_chat.is_master(conv.id) or status == labels.REFERENCE:
            return
        if sessions.is_failed(conv):
            return  # check 1's
        busy = deploy_wrapup.session_state(conv) == "busy"
        idle = not busy and _no_popup(conv)
        side = bool(conv.labels.get(SIDE_CHAT_LABEL))
        if side and idle and status != labels.PARKED:
            source = str(conv.labels.get(SIDE_CHAT_SOURCE_LABEL) or "")
            if _source_gone(store, source) and first_seen(f"side:{conv.id}") >= SIDE_CHAT_S:
                phrase = "is a side chat on an archived chat"
                newest = _newest_item(store, conv)
                out.findings.append(_session_finding(conv, SIDE_CHAT, phrase, newest))
                return
        family = resolver.lead_of(conv)
        helper = family.kind in (families.CHILD, families.ORPHAN)
        if helper and idle and status != labels.PARKED:
            newest = _newest_item(store, conv)
            if ts - newest >= HELPER_IDLE_S:
                done = family.why == families.WHY_ARCHIVED
                if family.kind == families.CHILD:
                    lead = resolver.row(family.lead)
                    if lead is not None and _status(lead) == labels.REFERENCE:
                        done = first_seen(f"leadref:{lead.id}") >= LEAD_DONE_S
                if done:
                    phrase = "is still open and its lead is done"
                    out.findings.append(_session_finding(conv, FINISHED_CHILD, phrase, newest))
                    return
                waiting.append((conv, newest))
        # A running turn, never a session that only has a background shell left.
        running = _turn_running(conv) and _no_popup(conv)
        if running and ts - _newest_item(store, conv) >= SILENT_S:
            out.findings.append(
                _session_finding(conv, SILENT, "is running and has written nothing for 2 hours")
            )
            return
        if status in (labels.WORKING, labels.BLOCKED) and idle:
            if ts - _newest_item(store, conv) >= STALE_STATUS_S:
                out.findings.append(
                    _session_finding(
                        conv, STALE_STATUS, f"still says {status} after a day with nothing new"
                    )
                )

    for conv in rows:
        try:
            check(conv)
        except Exception:  # noqa: BLE001 (one unreadable session must not hide the others)
            _logger.warning("watcher: session=%s could not be checked", conv.id, exc_info=True)
            out.unknown.add(SESSIONS)
    return waiting


async def _read_pulls(due: list[tuple[Any, float]], ts: float) -> None:
    """Read the pull request state of *due* helpers into :data:`_pulls`.

    The identity is the one the urgent notes post as: each session's owner, over the
    server's own routes. A session that cannot be read is ``unknown`` and is read again
    after :data:`PR_READ_S`.
    """
    from ae_omni_policies import github, merge_watch, prs

    mn = _notes()
    settings = github.GitHubSettings.from_env()
    chips: dict[str, dict[str, Any]] = {}
    unknown = {conv.id for conv, _ in due}
    if settings.configured and mn._app is not None and mn._identity is not None:

        async def fetch(path: str) -> httpx.Response:
            headers = await mn._identity.headers(path.split("/")[3])
            if headers is None:
                raise httpx.HTTPError("the server cannot act as this session's owner")
            return await merge_watch._call(mn._app, "GET", path, headers)

        try:
            async with github.GitHubClient(settings) as client:

                async def read_state(repo: str, number: int) -> str | None:
                    return await prs.read_state(client, repo, number)

                chips, unknown = await finished._pull_chips(
                    [{"conv": conv} for conv, _ in due], fetch, read_state
                )
        except Exception:  # noqa: BLE001 (unreadable is unknown, and is tried again)
            _logger.warning("watcher: pull requests could not be read", exc_info=True)
    for conv, newest in due:
        if conv.id in unknown:
            state = UNKNOWN
        else:
            state = MERGED if chips.get(conv.id, {}).get("state") == "merged" else NOT_MERGED
        _pulls[conv.id] = (ts, newest, state)


async def _merged_helpers(
    waiting: list[tuple[Any, float]], ts: float, live: bool, out: Collected
) -> None:
    def final(conv: Any, newest: float) -> bool:
        held = _pulls.get(conv.id)
        return held is not None and held[1] == newest and held[2] == MERGED

    if live:
        due = [
            (conv, newest)
            for conv, newest in waiting
            if not final(conv, newest)
            and (conv.id not in _pulls or ts - _pulls[conv.id][0] >= PR_READ_S)
        ]
        # At most the reader's own cap in one pass; the rest are read on the next.
        if due:
            await _read_pulls(due[: finished.MAX_PR_READS], ts)
    for conv, newest in waiting:
        if final(conv, newest):
            # One finding per session: this check comes before the stale status one.
            out.findings[:] = [f for f in out.findings if f.session_id != conv.id]
            out.findings.append(_session_finding(conv, FINISHED_CHILD, MERGED_PHRASE, newest))


def _check_offline(
    key: str, minutes: int, host_id: str | None, ts: float, live: bool, out: Collected
) -> None:
    """Away for *minutes* is a finding. A registry that cannot be asked proves nothing: the
    source is unknown, the clock stands, and an outage already due stays until a good read
    says connected."""
    registry = getattr(getattr(_notes()._app, "state", None), "host_registry", None)
    if registry is None or not host_id:
        return
    out.sources.add(OFFLINE)
    try:
        connected: bool | None = registry.get(host_id) is not None
    except Exception:  # noqa: BLE001 (a registry fault must not stop the scan)
        _logger.warning("watcher: the host registry could not be asked", exc_info=True)
        connected = None
    if connected:
        if live:
            _offline.pop(key, None)
        return
    if connected is None:
        out.unknown.add(OFFLINE)
        first = _offline.get(key)
    else:
        first = _offline.setdefault(key, ts) if live else _offline.get(key, ts)
    if first is None or ts - first < minutes * 60:
        out.unknown.add(OFFLINE)  # not known to be away long enough to say either way
        return
    out.findings.append(
        Finding(
            id=f"offline:{host_id}",
            kind="offline",
            source=OFFLINE,
            fp=host_id,
            line=OFFLINE_LINE.format(minutes=minutes),
            topic="host",
            url=admin_url(),
        )
    )


def render(text: str, fields: Mapping[str, Any]) -> str | None:
    """A host kind's sentence with its values in code spans; ``None`` when one is missing."""
    values: dict[str, str] = {}
    for name in watch_rules.PLACEHOLDERS:
        if "{" + name + "}" not in text:
            continue
        if name not in fields:
            return None
        value = fields[name]
        if name == "names":
            values[name] = ", ".join(f"`{v}`" for v in value)
            count = fields.get("count")
            if isinstance(count, int) and count > len(value):
                values[name] += f" and {count - len(value)} more"
        elif name in ("count", "age_h"):
            values[name] = str(value)
        else:
            values[name] = f"`{value}`"
    return text.format(**values)


def live_workspaces(rows: list[Any]) -> list[str]:
    """The folders the live sessions in *rows* work in."""
    return [
        c.workspace
        for c in rows
        if not c.archived and _status(c) != labels.REFERENCE and getattr(c, "workspace", None)
    ]


def worked_in(path: str, workspaces: list[str]) -> bool:
    return any(_inside(w, path) for w in workspaces)


def _inside(workspace: str, path: str) -> bool:
    import os

    # Whole folders, on real paths: a repo path may be a symlink.
    outer, inner = os.path.realpath(path), os.path.realpath(workspace)
    return inner == outer or inner.startswith(outer.rstrip("/") + "/")


def _clock(ts: float, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


def _host_findings(
    key: str, rules: Any, rows: list[Any], ts: float, tz: ZoneInfo, out: Collected
) -> None:
    post = watch_host.read(key)
    if post is None:
        return
    posted = float(post.get("posted_at") or 0)
    out.relay_at = posted
    out.sources.add(RELAY)
    age = ts - posted
    if age >= HOST_OLD_S:
        out.unknown.add(RELAY)
    url = admin_url()
    if age >= HOST_SILENT_S:
        out.findings.append(
            Finding(
                id="relay:silent",
                kind="relay_silent",
                source="relay-silent",
                fp="silent",
                line=SILENT_RELAY_LINE.format(at=_clock(posted, tz)),
                url=url,
            )
        )
    if age >= HOST_DROP_S:
        return
    live = live_workspaces(rows)
    for entry in post.get("findings") or []:
        kind = rules.host_kinds.get(entry.get("kind"))
        if kind is None:
            continue
        fields = entry.get("fields") or {}
        if kind.needs_no_live_session:
            path = fields.get("path")
            if not path or worked_in(path, live):
                continue
        line = render(kind.text, fields)
        if line is None:
            continue
        if age >= HOST_OLD_S:
            line += f" (as of {_clock(posted, tz)})"
        out.findings.append(
            Finding(
                id=f"relay:{entry['id']}",
                kind=entry["kind"],
                source=RELAY,
                fp=entry["fp"],
                line=line,
                topic=kind.topic,
                url=url,
            )
        )


async def collect(
    key: str,
    rows: list[Any],
    now: datetime,
    tz: ZoneInfo,
    *,
    host_id: str | None,
    since: Mapping[str, float],
    live: bool,
    truncated: bool = False,
) -> Collected:
    """Everything that needs a look for the user *key*, whose sessions are *rows*.

    *live* is the tick: it reads pull requests, runs the host clock and reuses the Admin
    Center read for :data:`BOX_READ_S`.
    """
    from omnigent.runtime import get_conversation_store

    from ae_omni_policies import router

    ts = now.timestamp()
    out = Collected(sources={SESSIONS})
    if truncated:
        out.unknown.add(SESSIONS)
    store = get_conversation_store()
    viewer = None if key == master_chat.SINGLE_USER_KEY else key

    def check_sessions() -> list[tuple[Any, float]]:
        permissions = router._permission_store() if viewer is not None else None
        out.resolver = families.Resolver(rows, store, viewer, permissions)
        for conv in your_move.stopped_conversations(rows):
            out.findings.append(_session_finding(conv, STOPPED, your_move.stopped_reason(conv)))
        return _session_checks(rows, out.resolver, store, ts, since, out)

    waiting = await asyncio.to_thread(check_sessions)
    await _merged_helpers(waiting, ts, live, out)

    rules, out.rules = await asyncio.to_thread(watch_rules.for_user, key)
    if out.rules == watch_rules.ERROR:
        out.findings.append(
            Finding(
                id="rules:error",
                kind="rules",
                source="rules",
                fp="error",
                line=RULES_ERROR_LINE,
            )
        )
    if rules is None:
        return out
    held = _box.get(key)
    if live and held is not None and held[1] == rules and 0 <= ts - held[0] < BOX_READ_S:
        box = held[2]
    else:
        # The Admin Center reads a single-user install's own lists as the local login.
        box = await watch_rules.forwarded(rules, viewer or RESERVED_USER_LOCAL, now, admin_url())
        if live:
            _box[key] = (ts, rules, box)
    out.findings.extend(box[0])
    out.sources |= box[1]
    out.unknown |= box[2]
    if rules.offline_minutes is not None:
        _check_offline(key, rules.offline_minutes, host_id, ts, live, out)
    await asyncio.to_thread(_host_findings, key, rules, rows, ts, tz, out)
    if await asyncio.to_thread(watch_host.lost, key, ts):
        out.findings.append(
            Finding(
                id="orders:lost", kind="order_lost", source="orders", fp="lost", line=LOST_LINE
            )
        )
    return out


async def scan(
    key: str,
    session_id: str,
    rows: list[Any],
    truncated: bool,
    now: datetime,
    tz: ZoneInfo,
    path: Path | None,
) -> Collected:
    """The tick's pass: :func:`collect`, then keep the first sightings in ``watch.since``."""
    from omnigent.runtime import get_conversation_store

    from ae_omni_policies import master_alerts

    mn = _notes()
    row = (await asyncio.to_thread(mn._read, path)).get(key, {})
    state = master_alerts._dict(row.get("watch"))
    before = {k: mn._number(v) for k, v in master_alerts._dict(state.get("since")).items()}
    master = await asyncio.to_thread(get_conversation_store().get_conversation, session_id)
    out = await collect(
        key,
        rows,
        now,
        tz,
        host_id=getattr(master, "host_id", None),
        since=before,
        live=True,
        truncated=truncated,
    )
    ts = now.timestamp()
    # An urgent finding's first sighting says whether it is the night's. Nothing is forgotten
    # on the strength of a source that could not be read.
    for found in out.findings:
        if found.topic:
            mark = f"u:{found.source}:{found.id}"
            out.since[mark] = before.get(mark) or ts
    for mark, first in before.items():
        parts = mark.split(":", 2)
        source = parts[1] if parts[0] == "u" else SESSIONS
        if source in out.unknown:
            out.since.setdefault(mark, first)
    if out.since != before:
        await asyncio.to_thread(
            master_alerts._save, path, key, {"watch": {**state, "since": out.since}}
        )
    return out


def urgent(found: Collected) -> list[Finding]:
    """The findings that also go out as a note (stopped sessions have their own)."""
    return [f for f in found.findings if f.topic]


def _linked(line: str, url: str | None) -> str:
    from ae_omni_policies import master_alerts

    return line + (master_alerts.OPEN_LINK.format(url=url) if url else "")


def needs_look(found: Collected, rows: list[Any]) -> tuple[list[dict[str, Any]], int]:
    """``(rows, more)``: one row per session family, urgent rows first.

    Each row carries ``ids``, the findings it covers; the route drops it.
    """
    from ae_omni_policies import master_alerts

    by_id = {c.id: c for c in rows}
    groups: dict[str, list[tuple[Finding, Any]]] = {}
    others: list[tuple[bool, dict[str, Any]]] = []
    for f in found.findings:
        conv = by_id.get(f.session_id) if f.session_id else None
        if conv is None:
            row = {
                "kind": f.kind,
                "family": None,
                "line": _linked(f.line, f.url),
                "url": f.url,
                "ids": [f.id],
            }
            others.append((bool(f.topic), row))
            continue
        groups.setdefault(found.resolver.lead_of(conv).lead, []).append((f, conv))

    folded: list[tuple[bool, dict[str, Any]]] = []
    for lead_id, members in groups.items():
        members.sort(key=lambda m: (m[0].kind != STOPPED, m[1].id != lead_id))
        first, conv = members[0]
        lead = found.resolver.row(lead_id) or conv
        outcome = found.resolver.lead_of(conv)
        line = f"`{title_of(lead)}`"
        if tag := families.ORPHAN_TAGS.get(outcome.why or ""):
            line += f" ({tag})"
        if conv.id != lead.id:
            line += f": helper `{title_of(conv)}`"
        line += f" {first.line}."
        if len(members) > 1:
            line += f" And {len(members) - 1} more in this family."
        url = master_alerts._url(lead.id)
        row = {
            "kind": first.kind,
            "family": {"id": lead.id, "title": title_of(lead)},
            "line": _linked(line, url),
            "url": url,
            "ids": [f.id for f, _ in members],
        }
        folded.append((first.kind == STOPPED, row))

    ordered = sorted([*others, *folded], key=lambda pair: not pair[0])  # stable
    shown = [row for _, row in ordered]
    return shown[:ROWS_MAX], max(0, len(shown) - ROWS_MAX)
