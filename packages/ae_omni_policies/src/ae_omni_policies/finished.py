"""Close the sessions that finished, from one list card in the master chat (2026-11-29).

Before this, each finished session (status ``review``) was offered through ``ask_user`` and the
master chat's agent then set it to ``reference`` itself, so a title or message a session wrote
could talk the agent into closing something. Now the server builds one list, the owner's tick
and click are recorded by the server against the exact pop-up it built
(:mod:`ae_omni_policies.owner_confirm`, ticket kind ``close``), and the server closes only the
rows the recorded ticks name. The agent never decides what closes.

Two steps, both answered as ``(status, body)``:

- :func:`prepare`: the caller's registered master chat (the relay's check), the caller's sessions
  whose most urgent kind is ``review``, oldest first, at most :data:`MAX_ROWS`; or, with ``only``,
  one row for a named session whatever its status. A row starts ticked only when the session
  tracks at least one pull request and every one is merged, and never under ``only``. A session
  whose pull request state could not be read is marked ``pr_unknown`` and never starts ticked.
- :func:`close`: only the ticket. For each ticked row, one at a time: the caller still owns the
  session; its status, newest assistant message and newest work item (a tool call counts) still
  equal what the list was built from (a session that did something since stays open); then
  ``ae.status`` is set to ``reference``.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Collection
from typing import Any

from omnigent.runtime import get_conversation_store

from ae_omni_policies import (
    families,
    labels,
    master_chat,
    owner_confirm,
    prs,
    relay,
    sessions,
    tracked_read,
    your_move,
)
from ae_omni_policies.question_shape import clean_title

_logger = logging.getLogger(__name__)

KIND = "close"
CARD_KIND = "finished"
CLOSE = "Close ticked"
LEAVE = "Leave all open"
STOP = "Stop"
CHOICES = (CLOSE, LEAVE, STOP)
MAX_ROWS = 12
#: Pull request reads one card makes at most; a session past the cap has an unknown state.
MAX_PR_READS = 40
#: Pull request reads in flight at once.
PR_READ_PARALLEL = 6
MAX_EXCLUDE = 200
LINE_CAP = 100
#: Newest items read to find a session's last assistant message.
SCAN = 20
SESSION_ID = re.compile(r"[0-9a-f]{32}")
#: What the card shows for a session whose ``ae.status`` is unset.
SHOWN_STATUSES = (labels.REVIEW, labels.WORKING, labels.BLOCKED, labels.PARKED)

Result = relay.Result
#: ``fetch(path)``: GET a server path as the caller (the router's loopback).
Fetch = prs.LoopbackGet
#: ``read_state(repo, number)``: ``open``, ``merged`` or ``closed``, ``None`` if unreadable.
ReadState = Callable[[str, int], Awaitable[str | None]]
#: ``patch(session_id)``: set ``ae.status`` to ``reference`` as the caller; ``(status, text)``.
Patch = Callable[[str], Awaitable[tuple[int, str]]]

_no = relay._no  # one refusal shape for both modules
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*\S)\s*$")
_DONE = re.compile(r"^\s*[*_]*\s*Done\s*[*_]*\s*:\s*[*_]*\s*$", re.IGNORECASE)
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def _marks_off(text: str) -> str:
    """*text* without paired markdown marks and link targets (``[a](u)`` becomes ``a``).

    Only a pair is removed (``**x**``, ``*x*``, a code span) and an opening ``*`` needs the line
    start or a space before it, so ``ae_omni_policies``, ``__init__.py`` and ``foo(**kwargs)``
    keep their marks.
    """
    text = _LINK.sub(r"\1", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"(?<!\S)\*\*(?=\S)(.+?)(?<=\S)\*\*", r"\1", text)
    return re.sub(r"(?<!\S)\*(?=[^\s*])([^*]+?)(?<=[^\s*])\*(?![\w*])", r"\1", text)


def summary_line(text: str) -> str | None:
    """What a session's last message says it finished: one clean line, or ``None``.

    The first bullet under a line that reads ``Done:`` (bold marks allowed), else the first
    non-empty line. Cut at :data:`LINE_CAP`, then held to the relay's display test.
    """
    lines = text.splitlines()
    chosen: str | None = None
    for index, line in enumerate(lines):
        if not _DONE.match(line):
            continue
        for later in lines[index + 1 :]:
            if not later.strip():
                continue
            found = _BULLET.match(later)
            chosen = found.group(1) if found else None
            break
        break
    if chosen is None:
        chosen = next((line for line in lines if line.strip()), "")
    shown = relay.line(_marks_off(chosen), LINE_CAP)
    return shown if shown and relay.displayable(shown) else None


def _newest_assistant(session_id: str) -> tuple[str | None, str]:
    """``(id, text)`` of the session's newest assistant message; raises when it cannot be read."""
    return relay.newest_assistant(session_id, SCAN)


def _tail(session_id: str) -> str | None:
    """The id of the newest item that is not a user message or a system note, else ``None``.

    A tool call, a tool result or an assistant message counts; the merge watcher's note is a user
    message and does not. Raises when the store cannot be read.
    """
    page = get_conversation_store().list_items(session_id, order="desc", limit=SCAN)
    for item in page.data:
        if item.type == "message" and getattr(item.data, "role", None) != "assistant":
            continue
        return str(item.id)
    return None


def _mark(conv: Any) -> dict[str, Any]:
    """The change mark of *conv*: status, newest assistant message id, newest work item id."""
    message_id, _ = _newest_assistant(conv.id)
    return {"status": labels.status_of(conv.labels), "msg": message_id, "tail": _tail(conv.id)}


def _shown_status(status: str | None) -> str:
    return status if status in SHOWN_STATUSES else labels.WORKING


def _chip_words(pr: dict[str, Any] | None, unknown: bool = False) -> str:
    if unknown:
        return "pull request state unavailable"
    if pr is None:
        return "no pull request"
    extra = f" and {pr['more']} more" if pr["more"] else ""
    return f"pull request {pr['number']}{extra}, {pr['state']}"


def _eligible(who: str | None, store: Any, session_id: str) -> Any:
    """The session's conversation when it may be listed (sync store reads), else ``None``."""
    conv = get_conversation_store().get_conversation(session_id)
    if conv is None or conv.archived or not sessions.is_top_level(conv):
        return None
    if master_chat.is_master(session_id) or not relay.check_owner(store, who, session_id):
        return None
    return conv


def _eligible_ids(who: str | None, store: Any, ids: list[str]) -> list[str]:
    """*ids* in order, without the sessions that cannot be listed (not yours, a master chat...)."""
    out: list[str] = []
    for session_id in ids:
        try:
            if _eligible(who, store, session_id) is not None:
                out.append(session_id)
        except Exception:  # noqa: BLE001 (a session that cannot be read is not listed)
            _logger.warning("finished list could not check session=%s", session_id, exc_info=True)
    return out


def _gather(who: str | None, store: Any, ids: list[str], now: float) -> list[dict[str, Any]]:
    """The row facts of each session id (sync store reads). Sessions failing a check are left."""
    found: list[dict[str, Any]] = []
    for session_id in ids:
        conv = _eligible(who, store, session_id)
        if conv is None:
            continue
        try:
            message_id, text = _newest_assistant(session_id)
            tail = _tail(session_id)
        except Exception:  # noqa: BLE001 (a store that does not answer leaves the line out)
            _logger.warning("finished list could not read session=%s", session_id, exc_info=True)
            message_id, text, tail = None, "", None
        found.append(
            {
                "conv": conv,
                "id": session_id,
                "title": clean_title(sessions.display_title(conv)),
                "status": labels.status_of(conv.labels),
                "msg": message_id,
                "tail": tail,
                "line": summary_line(text) if text else None,
                "age": sessions.format_elapsed(now - float(conv.updated_at or conv.created_at)),
            }
        )
    return found


async def _pull_chips(
    found: list[dict[str, Any]], fetch: Fetch, read_state: ReadState | None
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """``(chips, unknown)``: ``session id -> {number, more, state}`` for the sessions whose pull
    requests were all read, and the ids of sessions that track one that could not be read.

    At most :data:`MAX_PR_READS` pull requests are read, :data:`PR_READ_PARALLEL` at a time; a
    session with one past the cap, or one that fails, is unknown, never merged.
    """
    if read_state is None or not found:
        return {}, set()
    by_url, errors, _scanned = await prs.tracked_by_session([r["conv"] for r in found], fetch)
    mine: dict[str, set[tuple[str, int]]] = {}
    for url, refs in by_url.items():
        parsed = prs.parse_pull_url(url)
        for ref in refs if parsed is not None else []:
            mine.setdefault(ref["id"], set()).add(parsed)  # type: ignore[arg-type]
    wanted = sorted({pull for pulls in mine.values() for pull in pulls})[:MAX_PR_READS]
    gate = asyncio.Semaphore(PR_READ_PARALLEL)

    async def read(repo: str, number: int) -> str | None:
        async with gate:
            return await _read(read_state, repo, number)

    states = dict(
        zip(wanted, await asyncio.gather(*(read(repo, n) for repo, n in wanted)), strict=True)
    )
    chips: dict[str, dict[str, Any]] = {}
    # A session whose GitHub panel could not be read (runner and host offline) may track one.
    # A closed one with an empty list gets no look at its branch and shows no pull request.
    unknown: set[str] = {e["session_id"] for e in errors if e["message"] != tracked_read.CLOSED}
    for session_id, pulls in mine.items():
        got = [states.get(p) for p in pulls]
        if None in got:
            unknown.add(session_id)  # past the cap or unreadable: tracked, state unknown
            continue
        state = (
            "merged" if all(s == "merged" for s in got) else "open" if "open" in got else "closed"
        )
        chips[session_id] = {
            "number": max(n for _, n in pulls),
            "more": len(pulls) - 1,
            "state": state,
        }
    return chips, unknown


async def _read(read_state: ReadState, repo: str, number: int) -> str | None:
    try:
        state = await read_state(repo, number)
    except Exception:  # noqa: BLE001 (one unreadable pull request leaves that chip out)
        _logger.warning("finished list could not read %s#%s", repo, number, exc_info=True)
        return None
    return state if state in ("open", "merged", "closed") else None


def _only(who: str | None, store: Any, session_id: str) -> Result | None:
    """The refusal for a named session that cannot be closed from the master chat, or ``None``."""
    conv = get_conversation_store().get_conversation(session_id)
    if conv is None or conv.archived or not sessions.is_top_level(conv):
        return _no(404, f"No session {session_id} was found to close.")
    if master_chat.is_master(session_id):
        return _no(409, "A master chat is not closed from the master chat list.")
    if not relay.check_owner(store, who, session_id):
        return _no(403, f"You do not own session {session_id}, so it cannot be closed for you.")
    if labels.status_of(conv.labels) == labels.REFERENCE:
        return _no(409, f"Session {session_id} is already closed (reference).")
    return None


async def prepare(
    user_key: str,
    who: str | None,
    store: Any,
    fetch: Fetch,
    read_state: ReadState | None,
    *,
    card: bool = True,
    exclude: Collection[str] = (),
    only: str | None = None,
    now: float | None = None,
) -> Result:
    """Build the list and open a ticket of kind ``close``; see the module docstring.

    :param card: Include the ``x-ae-card`` block the master chat draws from. The schema's tick
        properties and defaults are there either way; the ticket compares all of it.
    :param exclude: Session ids already shown in this walk (at most :data:`MAX_EXCLUDE`).
    :param only: One session id for a spoken "close X": a one row list whatever its status.
    :returns: ``(200, {"rows": 0, "more": 0})`` with nothing to list, else ``(200, {"rows",
        "more", "shown", "ticket", "message", "options", "schema"})``, or a refusal.
    """
    if only is not None and exclude:
        return _no(400, "only and exclude cannot be asked together.")
    if only is not None and not SESSION_ID.fullmatch(only):
        return _no(400, "only must be a session id of 32 hex characters.")
    if len(exclude) > MAX_EXCLUDE or not all(SESSION_ID.fullmatch(e) for e in exclude):
        return _no(400, f"exclude is at most {MAX_EXCLUDE} session ids of 32 hex characters.")
    master_id, refusal = await asyncio.to_thread(relay.usable_master, user_key, who, store)
    if refusal is not None or master_id is None:
        return refusal or _no(409, "You have no master chat yet.")
    stamp = now if now is not None else time.time()
    more = 0
    if only is not None:
        refused = await asyncio.to_thread(_only, who, store, only)
        if refused is not None:
            return refused
        ids = [only]
    else:
        part = await your_move.sessions_source(stamp, who, with_rows=True)
        items, held = await asyncio.to_thread(families.view, part["rows"], stamp, who, store)
        # Leads, solo sessions and orphans in review, never a helper, and never a lead
        # with a helper that waits or stopped. Oldest first, the order of the items.
        waiting = [
            row["id"]
            for row in items
            if row["kind"] == your_move.KIND_REVIEW
            and row["outcome"] != families.CHILD
            and row["id"] not in held
            and row["id"] not in exclude
        ]
        # Sessions shared with the caller are listed too: drop what cannot be shown before the
        # cap and the count, or twelve shared ones hide the caller's own.
        waiting = await asyncio.to_thread(_eligible_ids, who, store, waiting)
        ids, more = waiting[:MAX_ROWS], max(len(waiting) - MAX_ROWS, 0)
    found = await asyncio.to_thread(_gather, who, store, ids, stamp)
    if not found:
        return 200, {"rows": 0, "more": more}
    chips, unknown = await _pull_chips(found, fetch, read_state)
    single = only is not None
    rows = [
        {
            **row,
            "key": f"s{n}",
            "n": n,
            "pr": chips.get(row["id"]),
            "pr_unknown": row["id"] in unknown,
            # A named session ("close X") never starts ticked: the owner ticks it on purpose.
            "ticked": not single and row["id"] in chips and chips[row["id"]]["state"] == "merged",
        }
        for n, row in enumerate(found, start=1)
    ]
    return _open(user_key, master_id, rows, more, card=card, single=single)


def _open(
    user_key: str,
    master_id: str,
    rows: list[dict[str, Any]],
    more: int,
    *,
    card: bool,
    single: bool,
) -> Result:
    count = len(rows)
    lead = "1 session" if count == 1 else f"{count} sessions"
    message_for = lambda nonce: (  # noqa: E731 (a one line frame the ticket builds)
        f"Master chat · {lead} {'to close' if single else 'finished'} · "
        f"ticked ones close with {CLOSE} · ref {nonce}"
    )

    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        return message_for(nonce), list(CHOICES), [LEAVE, STOP]

    def schema(nonce: str, message: str, options: tuple[str, ...]) -> dict[str, Any]:
        properties: dict[str, Any] = {
            row["key"]: {
                "type": "boolean",
                "title": _plain_title(row),
                "default": row["ticked"],
            }
            for row in rows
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
                "total": count,
                "more": more,
                "rows": [_card_row(row) for row in rows],
                "close": {"value": CLOSE, "label": CLOSE},
                "leave": {"value": LEAVE, "label": LEAVE},
                "stop": {"value": STOP, "label": STOP},
            }
            if single:
                body[owner_confirm.CARD_KEY]["mode"] = "only"
        return body

    try:
        ticket = owner_confirm.open_ticket(
            KIND,
            user_key,
            master_id,
            build,
            {
                "rows": {
                    row["key"]: {
                        "id": row["id"],
                        "title": row["title"],
                        "status": row["status"],
                        "msg": row["msg"],
                        "tail": row["tail"],
                    }
                    for row in rows
                },
                "ticks": None,
                "single": single,
            },
            schema=schema,
        )
    except owner_confirm.TicketError as exc:
        return _no(429, str(exc))
    return 200, {
        "rows": count,
        "more": more,
        "shown": [row["id"] for row in rows],
        "ticket": ticket.id,
        "message": ticket.message,
        "options": list(ticket.options),
        "schema": ticket.schema,
    }


def _plain_title(row: dict[str, Any]) -> str:
    """The tick's title for a plain form: number, session, chip in words, status if not review."""
    status = _shown_status(row["status"])
    tail = "" if status == labels.REVIEW else f" ({status})"
    return f"{row['n']}. {row['title']} ({_chip_words(row['pr'], row['pr_unknown'])}){tail}"


def _card_row(row: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {
        "key": row["key"],
        "n": row["n"],
        "session": {"id": row["id"], "title": row["title"]},
        "status": _shown_status(row["status"]),
        "age": row["age"],
        "ticked": row["ticked"],
    }
    if row["pr"] is not None:
        body["pr"] = dict(row["pr"])
    if row["pr_unknown"]:
        body["pr_unknown"] = True
    if row["line"]:
        body["line"] = row["line"]
    return body


def _why_not(who: str | None, store: Any, mark: dict[str, Any]) -> str | None:
    """``None`` when the row may close, else why it stays open (sync: store reads)."""
    session_id = mark["id"]
    if master_chat.is_master(session_id):
        return "it is a master chat"
    if not relay.check_owner(store, who, session_id):
        return "it is not yours any more"
    try:
        conv = get_conversation_store().get_conversation(session_id)
        if conv is None or conv.archived:
            return "it is gone"
        now = _mark(conv)
    except Exception:  # noqa: BLE001 (fail closed: a session that cannot be read stays open)
        _logger.warning("finished close could not read session=%s", session_id, exc_info=True)
        return "it could not be read"
    if now["status"] != mark["status"] or now["msg"] != mark["msg"] or now["tail"] != mark["tail"]:
        return "it did something since the list was built"
    return None


async def close(
    user_key: str, who: str | None, store: Any, ticket_id: str, patch: Patch
) -> Result:
    """Close the ticked rows of the list the owner clicked; the ticket is all it takes.

    Answers ``(200, {"closed", "left", "changed", "failed"})`` (each a list of ``{id, title,
    path}``, with ``why`` on the last two) or a refusal. The ticket is used after one call.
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
    if why := owner_confirm.refuse_unclicked(ticket, "Nothing was closed."):
        return _no(409, why)
    if ticket.picked != CLOSE or not owner_confirm.claim(ticket):
        return _no(
            409,
            f"That list's ticket is {ticket.state()} or has no recorded {CLOSE!r} pick. "
            "Ask for the list again.",
        )
    ticks: dict[str, bool] = ticket.data.get("ticks") or {}
    # A helper may have stopped since the list was built. A named session ("close X") keeps
    # its own checks. A listing that cannot be read closes nothing.
    held: dict[str, str] = {}
    if not ticket.data.get("single"):
        try:
            stamp = time.time()
            part = await your_move.sessions_source(stamp, who, with_rows=True)
            _items, held = await asyncio.to_thread(families.view, part["rows"], stamp, who, store)
        except Exception:  # noqa: BLE001 (fail closed, and give the click's ticket back)
            _logger.warning("finished close could not read the helpers", exc_info=True)
            owner_confirm.release(ticket)
            return _no(
                503,
                "The sessions could not be read, so nothing was closed. Ask for the list again.",
            )
    out: dict[str, list[dict[str, Any]]] = {"closed": [], "left": [], "changed": [], "failed": []}
    for key, mark in ticket.data["rows"].items():
        entry = {"id": mark["id"], "title": mark["title"], "path": f"/c/{mark['id']}"}
        if not ticks.get(key):
            out["left"].append(entry)
            continue
        why = await asyncio.to_thread(_why_not, who, store, mark)
        if why is None and mark["id"] in held:
            why = "a helper of it waits or stopped"
        if why is not None:
            out["changed"].append({**entry, "why": why})
            continue
        try:
            status, text = await patch(mark["id"])
        except Exception as exc:  # noqa: BLE001 (one failed close must not stop the others)
            status, text = 0, exc.__class__.__name__
        if 200 <= status < 300:
            out["closed"].append(entry)
        else:
            out["failed"].append({**entry, "why": f"the server answered {status} {text[:100]}"})
    return 200, out


__all__ = ["CHOICES", "CLOSE", "KIND", "LEAVE", "STOP", "close", "prepare", "summary_line"]
