"""The watcher's fix list: what the master chat may fix on the owner's tick (2026-11-30).

:mod:`ae_omni_policies.watch` finds, this module fixes, on the pattern of
:mod:`ae_omni_policies.finished`: the server builds one list, records the owner's ticks and
click against the exact pop-up it built (:mod:`ae_omni_policies.owner_confirm`, kind ``fix``),
and acts by ticket alone, on ticked rows only, each checked again first. The agent never
decides what is fixed.

- :func:`prepare` (``POST /v1/ae/watch/fixes/prepare``, registered master chat only): at most
  :data:`MAX_ROWS` rows. A row with no fix is shown and has no tick.
- :func:`apply` (``POST /v1/ae/watch/fixes/{ticket}/apply``, empty body, once). A session
  fix sets ``ae.status=reference`` through the caller's patch, the one write the finished
  list uses. A host fix queues an order (:mod:`ae_omni_policies.watch_host`) that the relay
  takes with its next post and checks again against its own scan. The server never reaches
  into a host. A recorded "Leave all" mutes the fixable rows for :data:`MUTE_S`.

Every applied row and every order result appends one line to ``/data/ae-watch-audit.jsonl``
(``AE_WATCH_AUDIT_FILE`` overrides; memory only without ``/data``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from omnigent.runtime import get_conversation_store, pending_elicitations

from ae_omni_policies import (
    deploy_wrapup,
    finished,
    labels,
    owner_confirm,
    relay,
    watch,
    watch_host,
    watch_rules,
)

_logger = logging.getLogger(__name__)

KIND = owner_confirm.FIX_KIND
CARD_KIND = "fixes"
FIX = "Fix ticked"
LEAVE = "Leave all"
STOP = "Stop"
CHOICES = (FIX, LEAVE, STOP)
MAX_ROWS = 12
SUBJECT_MAX = 240
#: A host fix is offered, and ordered, only on a post newer than this.
HOST_FRESH_S = watch.HOST_OLD_S
#: How long "Leave all" keeps a row out of the brief, unless its fingerprint changes.
MUTE_S = 3 * 86400.0

REFERENCE_FIX = "reference"
SIDE_CHAT_FIX = "close_side"
HOST_FIX = "host"
SESSION_LABELS = {REFERENCE_FIX: "Set to reference", SIDE_CHAT_FIX: "Close side chat"}
SESSION_UNDO = "set its status back, or unarchive it"

AUDIT_FILE_ENV = "AE_WATCH_AUDIT_FILE"
AUDIT_FILE_NAME = "ae-watch-audit.jsonl"
AUDIT_KEEP_S = 30 * 86400.0
AUDIT_MAX_LINES = 2000

Result = relay.Result
#: ``read()`` answers the watcher's live pass: ``(found, the owner's rows, truncated)``.
Read = Callable[[], Awaitable[tuple[watch.Collected, list[Any], bool]]]

_no = relay._no  # one refusal shape for the master chat's routes


def unmuted(found: watch.Collected, key: str, now: float) -> watch.Collected:
    """*found* without the findings a "Leave all" muted and that have not changed since."""
    muted = watch_host.muted(key, now)
    if muted:
        found.findings = [f for f in found.findings if muted.get(f.id) != f.fp]
    return found


# ---------------------------------------------------------------- the list


def _host_entry(post: Mapping[str, Any], finding_id: str) -> Mapping[str, Any] | None:
    raw = finding_id.removeprefix("relay:")
    return next((f for f in post.get("findings") or [] if f.get("id") == raw), None)


def _session_row(who: str | None, store: Any, found: watch.Collected, f: Any, conv: Any) -> Any:
    if finished._eligible(who, store, conv.id) is None:
        return None
    if relay.shared_with_anyone(store, who, conv.id):
        return None
    side = f.kind == watch.SIDE_CHAT
    merged = f.line == watch.MERGED_PHRASE
    lead_id = found.resolver.lead_of(conv).lead
    lead = found.resolver.row(lead_id) or conv
    fix = SIDE_CHAT_FIX if side else REFERENCE_FIX
    what = "side_chat" if side else "helper_merged" if merged else "helper_done"
    title = watch.title_of(conv)
    return {
        "at": float(f.fp.rsplit(":", 1)[1]),
        "topic": "sessions",
        "family": {"id": lead.id, "title": watch.title_of(lead)},
        "what": what,
        "subject": title,
        "fix": fix,
        "label": SESSION_LABELS[fix],
        # Ticked only when the evidence is GitHub's or the archive's, not a lead's status.
        "ticked": side or merged,
        "mark": {
            **finished._mark(conv),
            "id": conv.id,
            "lead": lead_id,
            "source": conv.labels.get(watch.SIDE_CHAT_SOURCE_LABEL),
            "finding": f.id,
            "fp": f.fp,
            "title": title,
        },
    }


def _host_row(
    post: Mapping[str, Any], rules: Any, f: Any, workspaces: list[str] | None, now: float
) -> Any:
    entry = _host_entry(post, f.id)
    kind = rules.host_kinds.get(entry.get("kind")) if entry else None
    if entry is None or kind is None:
        return None
    fields = entry.get("fields") or {}
    posted = float(post.get("posted_at") or 0)
    rule = kind.fix if now - posted < HOST_FRESH_S else None
    path = fields.get("path")
    # A path somebody works in, or a listing too long to be sure, offers nothing.
    if rule is not None and path and (workspaces is None or watch.worked_in(path, workspaces)):
        rule = None
    subject = (watch.render(kind.text, fields) or "").replace("`", "")[:SUBJECT_MAX]
    if not subject:
        return None
    return {
        "at": posted - float(fields.get("age_h") or 0) * watch.HOUR,
        "topic": "box",
        "family": None,
        "what": "box",
        "subject": subject,
        "fix": HOST_FIX if rule else None,
        "label": str(rule["label"]) if rule else "",
        # A worktree is a folder: it never starts ticked, whatever the rules file says.
        "ticked": bool(rule["ticked"]) and not path if rule else False,
        "mark": {
            "finding": f.id,
            "fp": f.fp,
            "posted_at": posted,
            "path": path,
            "kind": entry["kind"],
            "target": _target(fields),
            "undo": _undo(fields),
            "branch": _branch(fields),
            "title": subject,
        },
    }


def _target(fields: Mapping[str, Any]) -> str:
    names = fields.get("names") or ([fields["name"]] if "name" in fields else [])
    return f"{fields.get('repo', '')}:{', '.join(names)}"


def _names(fields: Mapping[str, Any]) -> list[str]:
    return list(fields.get("names") or ([fields["name"]] if "name" in fields else []))


def _undo(fields: Mapping[str, Any]) -> str:
    """The command that brings back what a host fix removes, from the finding's tip shas.

    A branch's tip here is the one the relay's scan saw; a result that carries the deleted
    commit replaces the text (:func:`ae_omni_policies.watch_host.hand`).
    """
    names, tips = _names(fields), list(fields.get("tips") or [])
    if not names or len(names) != len(tips):
        return "the finding carried no tip sha; see the sweep log on the host"
    repo = shlex.quote(str(fields.get("repo") or "."))
    path = fields.get("path")
    if path:  # a worktree: its branch usually survives the removal
        name, folder = shlex.quote(names[0]), shlex.quote(str(path))
        return (
            f"git -C {repo} worktree prune && (git -C {repo} worktree add {folder} {name} "
            f"|| git -C {repo} worktree add -b {name} {folder} {shlex.quote(tips[0])})"
        )
    commands = "; ".join(
        f"git -C {repo} branch {shlex.quote(n)} {shlex.quote(t)}"
        for n, t in zip(names, tips, strict=True)
    )
    return f"deletion tip unknown; from the scan tip: {commands}"


def _branch(fields: Mapping[str, Any]) -> list[str] | None:
    """``[repo, name]`` of a one-branch finding, whose undo a deleted sha can complete."""
    names = _names(fields)
    if fields.get("path") or len(names) != 1:
        return None
    return [str(fields.get("repo") or "."), names[0]]


def _rows(
    user_key: str,
    who: str | None,
    store: Any,
    found: watch.Collected,
    rows: list[Any],
    truncated: bool,
    now: float,
) -> list[dict[str, Any]]:
    """The list's rows, oldest first (sync: store and file reads)."""
    by_id = {c.id: c for c in rows}
    post = watch_host.read(user_key)
    rules, _status = watch_rules.for_user(user_key)
    workspaces = None if truncated else watch.live_workspaces(rows)
    out: list[dict[str, Any]] = []
    for f in found.findings:
        row = None
        try:
            if f.kind in (watch.FINISHED_CHILD, watch.SIDE_CHAT) and f.session_id in by_id:
                row = _session_row(who, store, found, f, by_id[f.session_id])
            elif f.source == watch.RELAY and post is not None and rules is not None:
                row = _host_row(post, rules, f, workspaces, now)
        except Exception:  # noqa: BLE001 (one unreadable row must not hide the others)
            _logger.warning("watcher fixes: %s could not be listed", f.id, exc_info=True)
        if row is not None:
            out.append(row)
    return out


def _capped(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """At most :data:`MAX_ROWS`, oldest first; a row with no fix never crowds out one with."""
    oldest = sorted(rows, key=lambda r: r["at"])
    kept = sorted(oldest, key=lambda r: r["fix"] is None)[:MAX_ROWS]
    return sorted(kept, key=lambda r: r["at"])


async def prepare(
    user_key: str,
    who: str | None,
    store: Any,
    read: Read,
    *,
    card: bool = True,
    now: float | None = None,
) -> Result:
    """Build the list and open a ticket of kind ``fix``.

    :returns: ``(200, {"rows": 0})`` with nothing to fix, else ``(200, {"rows", "more",
        "ticket", "message", "options", "schema"})``, or a refusal.
    """
    master_id, refusal = await asyncio.to_thread(relay.usable_master, user_key, who, store)
    if refusal is not None or master_id is None:
        return refusal or _no(409, "You have no master chat yet.")
    stamp = now if now is not None else time.time()
    found, sessions_rows, truncated = await read()
    unmuted(found, user_key, stamp)
    every = await asyncio.to_thread(
        _rows, user_key, who, store, found, sessions_rows, truncated, stamp
    )
    if not any(r["fix"] for r in every):
        return 200, {"rows": 0, "more": 0}
    shown = [{**r, "key": f"f{n}", "n": n} for n, r in enumerate(_capped(every), start=1)]
    return _open(user_key, master_id, shown, len(every) - len(shown), card=card)


_CARD_FIELDS = (
    "key",
    "n",
    "topic",
    "family",
    "what",
    "subject",
    "fix",
    "label",
    "ticked",
)


def _open(
    user_key: str, master_id: str, rows: list[dict[str, Any]], more: int, *, card: bool
) -> Result:
    fixable = [r for r in rows if r["fix"]]
    lead = "1 fix" if len(fixable) == 1 else f"{len(fixable)} fixes"

    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        message = f"Master chat · {lead} offered · ticked ones run with {FIX} · ref {nonce}"
        return message, list(CHOICES), [LEAVE, STOP]

    def schema(nonce: str, message: str, options: tuple[str, ...]) -> dict[str, Any]:
        # The plain form: one tick per row that has a fix. A row with none gets no tick.
        properties: dict[str, Any] = {
            r["key"]: {
                "type": "boolean",
                "title": f"{r['n']}. {r['subject']} ({r['label']})",
                "default": r["ticked"],
            }
            for r in fixable
        }
        properties[owner_confirm.FIELD] = {
            "type": "string",
            "title": message,
            "enum": list(options),
        }
        body: dict[str, Any] = {
            "type": "object",
            "properties": properties,
            "required": [owner_confirm.FIELD],
        }
        if card:
            body[owner_confirm.CARD_KEY] = {
                "v": 1,
                "kind": CARD_KIND,
                "ref": nonce,
                "total": len(rows),
                "more": more,
                "rows": [{k: r[k] for k in _CARD_FIELDS} for r in rows],
                "fix": {"value": FIX, "label": FIX},
                "leave": {"value": LEAVE, "label": LEAVE},
                "stop": {"value": STOP, "label": STOP},
            }
        return body

    data = {
        # Only rows with a fix: nothing else can be ticked, applied or muted.
        "rows": {r["key"]: {**r["mark"], "fix": r["fix"]} for r in fixable},
        "ticks": None,
    }
    try:
        ticket = owner_confirm.open_ticket(KIND, user_key, master_id, build, data, schema=schema)
    except owner_confirm.TicketError as exc:
        return _no(429, str(exc))
    return 200, {
        "rows": len(rows),
        "more": more,
        "ticket": ticket.id,
        "message": ticket.message,
        "options": list(ticket.options),
        "schema": ticket.schema,
    }


# ---------------------------------------------------------------- apply


def _session_why_not(
    who: str | None, store: Any, found: watch.Collected, mark: Mapping[str, Any]
) -> str | None:
    """``None`` when the session may still be set to reference (sync: store reads)."""
    present = next((f for f in found.findings if f.id == mark["finding"]), None)
    if present is None or found.resolver is None:
        return "what put it on the list is not true any more"
    if why := finished._why_not(who, store, dict(mark)):
        return why
    try:
        if relay.shared_with_anyone(store, who, mark["id"]):
            return "it is shared"
        conv = get_conversation_store().get_conversation(mark["id"])
        if found.resolver.lead_of(conv).lead != mark["lead"]:
            return "its lead changed"
        if conv.labels.get(watch.SIDE_CHAT_SOURCE_LABEL) != mark["source"]:
            return "its source chat changed"
        if (
            pending_elicitations.snapshot_for(mark["id"])
            or conv.labels.get(labels.GATE) == "open"
            or deploy_wrapup.session_state(conv) == "busy"
        ):
            return "it is working or waits on an answer"
    except Exception:  # noqa: BLE001 (fail closed: a session that cannot be read stays open)
        _logger.warning("watcher fixes: could not read session=%s", mark["id"], exc_info=True)
        return "it could not be read"
    return None


def _host_why_not(
    user_key: str,
    found: watch.Collected,
    mark: Mapping[str, Any],
    workspaces: list[str] | None,
    now: float,
) -> str | None:
    """``None`` when an order may be queued: the relay's newest post still says the same."""
    post = watch_host.read(user_key)
    if post is None or now - float(post.get("posted_at") or 0) >= HOST_FRESH_S:
        return "the box report is too old"
    entry = _host_entry(post, mark["finding"])
    if entry is None:
        return "the box no longer reports it"
    if entry.get("fp") != mark["fp"]:
        return "it changed since the list was built"
    rules, _status = watch_rules.for_user(user_key)
    kind = rules.host_kinds.get(entry.get("kind")) if rules is not None else None
    if kind is None or kind.fix is None:
        return "the rules file no longer offers this fix"
    if not any(f.id == mark["finding"] for f in found.findings):
        return "a live session works there now, or it is no longer listed"
    if mark["path"]:
        if workspaces is None:
            return "the sessions could not all be listed"
        if watch.worked_in(mark["path"], workspaces):
            return "a live session works there now"
    return None


async def apply(
    user_key: str,
    who: str | None,
    store: Any,
    ticket_id: str,
    read: Read,
    patch: finished.Patch,
    *,
    now: float | None = None,
) -> Result:
    """Run the ticked rows of the list the owner clicked; the ticket is all it takes.

    Answers ``(200, {"done", "queued", "changed", "failed", "left"})``, each a list of
    ``{title, path}`` (``path`` is ``None`` for a host row) with ``why`` on ``changed`` and
    ``failed``, or a refusal. A recorded "Leave all" runs nothing and mutes the rows.
    """
    ticket = owner_confirm.get(ticket_id, KIND, user_key)
    if ticket is None:
        return _no(404, "No such ticket. Ask for the list again.")
    master_id, refusal = await asyncio.to_thread(relay.usable_master, user_key, who, store)
    if refusal is not None:
        owner_confirm.close(ticket)
        return refusal
    if master_id != ticket.master_id:
        owner_confirm.close(ticket)
        return _no(409, "The master chat changed since the list was shown. Ask again.")
    if ticket.picked is None and ticket.state() == "open":
        # Observers run as background tasks: the pick may land a moment after the click.
        await asyncio.sleep(relay.PICK_WAIT_S)
    stamp = now if now is not None else time.time()
    marks: dict[str, dict[str, Any]] = ticket.data["rows"]
    out: dict[str, list[dict[str, Any]]] = {
        k: [] for k in ("done", "queued", "changed", "failed", "left")
    }

    def entry(mark: Mapping[str, Any]) -> dict[str, Any]:
        return {"title": mark["title"], "path": f"/c/{mark['id']}" if "id" in mark else None}

    if why := owner_confirm.refuse_unclicked(ticket, "Nothing ran."):
        return _no(409, why)
    if owner_confirm.claim_closing(ticket, LEAVE):
        gone = {m["finding"]: m["fp"] for m in marks.values()}
        await asyncio.to_thread(watch_host.mute, user_key, gone, stamp + MUTE_S, stamp)
        out["left"] = [entry(m) for m in marks.values()]
        return 200, out
    if ticket.picked != FIX or not owner_confirm.claim(ticket):
        return _no(
            409,
            f"That list's ticket is {ticket.state()} or has no recorded {FIX!r} pick. "
            "Ask for the list again.",
        )
    ticks: dict[str, bool] = ticket.data.get("ticks") or {}
    try:
        found, rows, truncated = await read()
    except Exception:  # noqa: BLE001 (fail closed, and give the click's ticket back)
        _logger.warning("watcher fixes: the recheck could not be read", exc_info=True)
        owner_confirm.release(ticket)
        return _no(503, "Nothing could be checked again, so nothing was fixed. Try again.")
    workspaces = None if truncated else watch.live_workspaces(rows)
    audits: list[dict[str, Any]] = []

    def note(bucket: str, mark: Mapping[str, Any], why: str = "") -> None:
        out[bucket].append(entry(mark) | ({"why": why} if why else {}))
        session = "id" in mark
        audits.append(
            {
                "ref": ticket.nonce,
                "kind": mark["fix"] if session else mark["kind"],
                "target": mark["id"] if session else mark["target"],
                "outcome": bucket,
                "why": why,
                "undo": SESSION_UNDO if session else mark["undo"],
            }
        )

    orders: list[dict[str, Any]] = []
    for key, mark in marks.items():
        if not ticks.get(key):
            out["left"].append(entry(mark))
            continue
        if "id" not in mark:
            why = await asyncio.to_thread(_host_why_not, user_key, found, mark, workspaces, stamp)
            if why is not None:
                note("changed", mark, why)
            else:
                orders.append(mark)
            continue
        why = await asyncio.to_thread(_session_why_not, who, store, found, mark)
        if why is not None:
            note("changed", mark, why)
            continue
        try:
            status, text = await patch(mark["id"])
        except Exception as exc:  # noqa: BLE001 (one failed fix must not stop the others)
            status, text = 0, exc.__class__.__name__
        if 200 <= status < 300:
            note("done", mark)
        else:
            note("failed", mark, f"the server answered {status} {text[:100]}")
    full: set[str] = set()
    expired: list[dict[str, Any]] = []
    if orders:
        try:
            queued = await asyncio.to_thread(
                watch_host.queue,
                user_key,
                [
                    {
                        "finding": m["finding"].removeprefix("relay:"),
                        "fp": m["fp"],
                        "ref": ticket.nonce,
                        "kind": m["kind"],
                        "target": m["target"],
                        "undo": m["undo"],
                        "branch": m["branch"],
                    }
                    for m in orders
                ],
                stamp,
                full=full,
                events=expired,
            )
        except OSError:
            _logger.warning("watcher fixes: the orders could not be saved", exc_info=True)
            for mark in orders:
                note("failed", mark, "the order could not be saved")
        else:
            for mark in orders:
                order_id = mark["finding"].removeprefix("relay:")
                if order_id in queued:
                    note("queued", mark)
                elif order_id in full:
                    note("failed", mark, "too many box orders are still waiting for the relay")
                else:
                    note("changed", mark, "an order for it is already waiting")
    await asyncio.to_thread(audit, user_key, audits + expired, stamp)
    return 200, out


# ---------------------------------------------------------------- the audit file

_audit_lock = threading.Lock()
_audit_memory: list[str] = []


def audit_path() -> Path | None:
    raw = (os.environ.get(AUDIT_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    data = watch_host.DATA_DIR
    return data / AUDIT_FILE_NAME if data.is_dir() else None


def _recent(line: str, now: float) -> bool:
    try:
        return now - float(json.loads(line)["at"]) < AUDIT_KEEP_S
    except (ValueError, KeyError, TypeError):
        return False


def audit(user_key: str, events: list[Mapping[str, Any]], now: float) -> None:
    """Append one line per event, keeping 30 days and the newest 2,000. Never raises: the
    fix has already happened, so a line that cannot be saved is logged instead."""
    if not events:
        return
    fields = ("ref", "kind", "target", "outcome", "why", "undo")
    added = [
        json.dumps(
            {"at": now, "user": user_key, **{k: e.get(k, "") for k in fields}},
            separators=(",", ":"),
        )
        for e in events
    ]
    path = audit_path()
    try:
        with _audit_lock:
            if path is None:
                held = _audit_memory
            else:
                held = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
            lines = [x for x in held if _recent(x, now)] + added
            lines = lines[-AUDIT_MAX_LINES:]
            if path is None:
                _audit_memory[:] = lines
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ae-watch-audit-", dir=str(path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write("\n".join(lines) + "\n")
                os.replace(tmp, path)
            finally:
                Path(tmp).unlink(missing_ok=True)
    except (OSError, UnicodeError):
        _logger.warning("watcher fixes: audit lines not saved: %s", added, exc_info=True)


__all__ = ["CHOICES", "FIX", "KIND", "LEAVE", "STOP", "apply", "audit", "prepare", "unmuted"]
