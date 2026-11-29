"""Answer one session's pop-up question from the master chat, one at a time (2026-11-27).

The owner says "go through them". For one waiting session the master chat shows him a pop-up
with that session's question; his pick goes into that session's waiting pop-up as if he had
clicked it there. The pick never travels through the master chat's agent, whose context holds
text other sessions wrote (titles, questions, option labels): the server opens a ticket
(:mod:`ae_omni_policies.owner_confirm`), builds the pop-up text itself, records the pick itself
when the pop-up resolves on his registered master chat, and delivers it only against the ticket.

Two steps, both answered as ``(status, body)``:

- :func:`prepare`: the caller's registered master chat, read from the registry and never from an
  argument; that chat is not shared at edit level; the target is a top-level session the caller
  owns by a direct owner grant (``check_session_access`` passes an admin through, so it cannot
  say whose a session is) and is not a master chat; its oldest pending prompt is one plain
  single-choice question. Anything else is refused, or answered ``relayable: false`` with the
  reason (a tool permission, plan approval, command approval, MCP form, multi-select, several
  questions and a question with no options are the owner's to answer in the session itself).
- :func:`deliver`: only the ticket. It resolves the target's pop-up with the recorded pick when
  every check still holds; the same elicitation id is still pending on the target with an
  unchanged question, and the master chat is still the registered one.
"""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable
from typing import Any

from omnigent.runtime import get_conversation_store, pending_elicitations

from ae_omni_policies import master_chat, owner_confirm, sessions
from ae_omni_policies.question_shape import (
    answer_content,
    clean_title,
    fingerprint,
    plain,
    plain_question,
    prompt_kind,
    question_key,
)

KIND = "relay"
SKIP = "Skip this one (ask me again later)"
STOP = "Stop for now (keep the other {n} for later)"
#: Seconds deliver waits for an observer that has not run yet, then looks once more.
PICK_WAIT_S = 0.2
QUESTION_CAP = 400
LABEL_CAP = 120
MAX_TOTAL = 999
ELLIPSIS = "\u2026"
#: Every double quote a session could use to end its own quote, as a single quote.
QUOTES = {ord(c): "'" for c in '"\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033\uff02'}
NOTE = "Numbered choices are the session's own words. Skip and Stop carry no number."
DESCRIPTION_CAP = 200
HEADER_CAP = 80
THERE = "I will answer it there"
#: The connector's own wording; a label holding one could pass for a choice the owner never saw.
RESERVED = (
    SKIP.lower(),
    "stop for now (keep the other",
    THERE.lower(),
    "(the session recommends)",
)
NO_PICK = "No pick from the master chat pop-up was recorded, so nothing was sent."

Result = tuple[int, dict[str, Any]]
#: ``resolve(target, elicitation_id, body)`` answers the resolve call's ``(status, text)``.
Resolve = Callable[[str, str, dict[str, Any]], Awaitable[tuple[int, str]]]


def _no(status: int, message: str, **extra: Any) -> Result:
    return status, {"message": message, **extra}


def _line(text: str, cap: int) -> str:
    """One clean line of at most *cap* characters, ending in an ellipsis when cut."""
    one = plain(text).translate(QUOTES)
    return one if len(one) <= cap else one[: cap - 1].rstrip() + ELLIPSIS


def _showable(label: str) -> bool:
    """Whether *label* can be shown exactly as it will be delivered (whitespace collapsed)."""
    one = " ".join(label.split())
    if len(one) > LABEL_CAP:
        return False
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in one):
        return False
    return not _reserved(one) and not _mixed_script(one)


def _fold(text: str) -> str:
    """*text* the way look-alikes are compared: NFKD, invisible marks dropped, casefolded."""
    kept = "".join(
        c
        for c in unicodedata.normalize("NFKD", text)
        if unicodedata.category(c) not in ("Mn", "Me", "Cf", "Cc")
    )
    return " ".join(kept.casefold().split())


def _reserved(text: str) -> bool:
    """Whether *text* holds a fixed value or the recommends marker (compared folded)."""
    folded = _fold(text)
    return any(_fold(word) in folded for word in RESERVED)


def _displayable(text: str) -> bool:
    """Whether a header or description may be printed: no fixed value, no mixed script."""
    shown = plain(text)  # judged as it will be printed, invisible characters gone
    return not _reserved(shown) and not _mixed_script(shown)


def _mixed_script(text: str) -> bool:
    """Whether one word of *text* mixes Latin letters with Cyrillic or Greek ones."""
    for word in re.findall(r"[^\W\d_]+", text):
        scripts = {unicodedata.name(c, "?").split(" ", 1)[0] for c in word}
        if "LATIN" in scripts and scripts & {"CYRILLIC", "GREEK"}:
            return True
    return False


def _option_rows(question: dict[str, Any]) -> list[tuple[str, str]]:
    """``(label, description)`` per option, with the filter :func:`option_labels` applies."""
    options = question.get("options")
    rows: list[tuple[str, str]] = []
    for option in options if isinstance(options, list) else []:
        label = option.get("label") if isinstance(option, dict) else option
        if isinstance(label, str) and label.strip():
            desc = option.get("description") if isinstance(option, dict) else None
            rows.append((label, desc if isinstance(desc, str) else ""))
    return rows


def _check_owner(store: Any, who: str | None, session_id: str) -> bool:
    """Whether *who* holds the direct owner grant on *session_id* (any caller on single user)."""
    if who is None:
        return True
    from omnigent.server.auth import LEVEL_OWNER

    if store is None:
        return False
    grant = store.get(who, session_id)
    return grant is not None and grant.level >= LEVEL_OWNER


def _shared_at_edit(store: Any, who: str | None, session_id: str) -> bool:
    """Whether anyone but *who* (the public sentinel included) holds edit level or above."""
    if who is None or store is None:
        return False
    from omnigent.server.auth import LEVEL_EDIT

    cursor: str | None = None
    while True:
        grants, cursor = store.list_for_session(session_id, after_user_id=cursor)
        if any(g.user_id != who and g.level >= LEVEL_EDIT for g in grants):
            return True
        if cursor is None:
            return False


def _master(user_key: str, who: str | None, store: Any) -> tuple[str | None, Result | None]:
    """The caller's usable master chat id, or the refusal that says why not."""
    session_id = master_chat.store().get(user_key, multi_user=who is not None)
    if session_id is None:
        return None, _no(409, "You have no master chat yet. Open it from the sidebar first.")
    conv = get_conversation_store().get_conversation(session_id)
    if conv is None or conv.archived or not sessions.is_top_level(conv):
        return None, _no(409, "Your master chat is gone. Open it again from the sidebar.")
    if not _check_owner(store, who, session_id):
        return None, _no(409, "The master chat is not yours. Open your own from the sidebar.")
    if _shared_at_edit(store, who, session_id):
        return None, _no(
            409,
            "Your master chat is shared with someone at edit level, so its pop-ups cannot "
            "prove they were your click. Remove the share, then ask again.",
        )
    return session_id, None


#: The caller's usable master chat, shared with :mod:`ae_omni_policies.deploy_now` (same refusals).
usable_master = _master


def _pending(target: str) -> tuple[str, dict[str, Any]] | None:
    """The target's oldest pending prompt as ``(elicitation id, params)``."""
    events = pending_elicitations.snapshot_for(target)
    for event in events[:1]:
        eid = event.get("elicitation_id")
        params = event.get("params")
        if isinstance(eid, str) and eid and isinstance(params, dict):
            return eid, params
    return None


def _shown(rows: list[tuple[str, str]]) -> list[tuple[str, str, str]]:
    """``(displayed, original, description)`` per option: recommended first, numbered from 1."""
    ranked: list[tuple[str, bool, str, str]] = []
    for original, description in rows:
        text = " ".join(original.split())
        recommended = text.lower().endswith("(recommended)")
        if recommended:
            text = text[: text.lower().rindex("(recommended)")].rstrip()
        ranked.append((text or "(no label)", recommended, original, description))
    ranked.sort(key=lambda row: not row[1])  # stable: the session's own order otherwise
    shown = []
    for number, (text, recommended, original, description) in enumerate(ranked, start=1):
        suffix = " (the session recommends)" if recommended else ""
        shown.append((f"{number}. {text}{suffix}", original, description))
    return shown


def prepare(
    user_key: str,
    who: str | None,
    store: Any,
    session_id: str,
    position: int,
    total: int,
    *,
    now: float | None = None,
) -> Result:
    """Check the target and open a ticket; see the module docstring for the order.

    :param user_key: The caller's registry key (the single-user key on a runtime without
        accounts).
    :param who: The signed-in account, ``None`` on a single-user runtime.
    :param store: Upstream's permission store (``None`` when it cannot be opened).
    :returns: ``(200, {"relayable": true, "ticket", "title", "message", "options"})``, ``(200,
        {"relayable": false, "reason", "title", "path"})`` or a refusal ``(status,
        {"message"})``.
    """
    if not (isinstance(position, int) and isinstance(total, int) and 1 <= position <= total):
        return _no(400, "position and total must be whole numbers with 1 <= position <= total.")
    if total > MAX_TOTAL:
        return _no(400, f"total is at most {MAX_TOTAL}.")
    master_id, refusal = _master(user_key, who, store)
    if refusal is not None or master_id is None:
        return refusal or _no(409, "You have no master chat yet.")
    conv = get_conversation_store().get_conversation(session_id)
    if conv is None or not sessions.is_top_level(conv):
        return _no(404, f"No session {session_id} was found to answer for.")
    if master_chat.is_master(session_id):
        return _no(409, "A master chat's own pop-up is answered in that chat, not relayed.")
    if not _check_owner(store, who, session_id):
        return _no(403, f"You do not own session {session_id}, so it cannot be answered for you.")
    title = clean_title(sessions.display_title(conv))
    path = f"/c/{session_id}"
    found = _pending(session_id)
    if found is None:
        return 200, {"relayable": False, "reason": "nothing_pending", "title": title, "path": path}
    eid, params = found
    kind = prompt_kind(params)
    questions = plain_question(params)
    if kind != "question" or questions is None:
        return 200, {"relayable": False, "reason": kind, "title": title, "path": path}
    question = questions[0]
    rows = _option_rows(question)
    if not all(_showable(label) for label, _ in rows):
        return 200, {
            "relayable": False,
            "reason": "label_not_showable",
            "title": title,
            "path": path,
        }
    shown = _shown(rows)
    waited = sessions.format_elapsed((now if now is not None else time.time()) - _stamp(conv))
    quoted = _line(str(question.get("question") or ""), QUESTION_CAP)
    header = question.get("header")
    header_line = (
        f'Topic: "{_line(header, HEADER_CAP)}"'
        if isinstance(header, str) and plain(header) and _displayable(header)
        else ""
    )
    details = "".join(
        f'\n{label.split(". ", 1)[0]}. means: "{_line(desc, DESCRIPTION_CAP)}"'
        for label, _, desc in shown
        if plain(desc) and _displayable(desc)
    )
    skip, stop = SKIP, STOP.format(n=max(total - position, 0))

    def build(nonce: str) -> tuple[str, list[str], list[str]]:
        message = (
            f"Master chat · question {position} of {total} · ref {nonce}\n"
            f"{title} · waiting {waited}\n"
            + (f"{header_line}\n" if header_line else "")
            + f'\nThe session asks: "{quoted}"{details}\n\n{NOTE}'
        )
        return message, [label for label, _, _ in shown] + [skip, stop], [skip, stop]

    try:
        ticket = owner_confirm.open_ticket(
            KIND,
            user_key,
            master_id,
            build,
            {
                "target": session_id,
                "eid": eid,
                "fingerprint": fingerprint(questions),
                "key": question_key(question),
                "originals": {label: original for label, original, _ in shown},
                "title": title,
                "path": path,
            },
        )
    except owner_confirm.TicketError as exc:
        return _no(429, str(exc))
    return 200, {
        "relayable": True,
        "ticket": ticket.id,
        "title": title,
        "message": ticket.message,
        "options": list(ticket.options),
    }


def _stamp(conv: Any) -> float:
    return float(conv.updated_at or conv.created_at)


def _stale(ticket: owner_confirm.Ticket) -> Result:
    """The pop-up is gone or changed: close the ticket and say so."""
    owner_confirm.close(ticket)
    return 200, {
        "stale": "answered in its own chat",
        "title": ticket.data["title"],
        "path": ticket.data["path"],
    }


def _still_asking(ticket: owner_confirm.Ticket) -> list[dict[str, Any]] | None:
    """The target's questions if the same elicitation is pending unchanged, else ``None``."""
    found = pending_elicitations.snapshot_for(ticket.data["target"])
    event = next((e for e in found if e.get("elicitation_id") == ticket.data["eid"]), None)
    params = event.get("params") if isinstance(event, dict) else None
    questions = plain_question(params) if isinstance(params, dict) else None
    if (
        questions is None
        or prompt_kind(params) != "question"  # type: ignore[arg-type]
        or fingerprint(questions) != ticket.data["fingerprint"]
    ):
        return None
    return questions


def _deliver_checks(
    user_key: str, who: str | None, store: Any, ticket_id: str
) -> tuple[owner_confirm.Ticket, str, dict[str, Any]] | Result:
    """Every check before the resolve; the ticket, picked label and body, or the refusal.

    A refusal a retry cannot cure (the owner's grants or master chat changed, the question is
    gone) closes the ticket so it stops counting toward the cap.
    """
    ticket = owner_confirm.get(ticket_id, KIND, user_key)
    if ticket is None:
        return _no(404, "No such ticket. Ask for the question again.")
    state = ticket.state()
    if state != "open":
        return _no(409, f"That pop-up's ticket is {state}. Ask for the question again.")
    picked = ticket.picked
    if picked is None or picked in ticket.closing or picked not in ticket.data["originals"]:
        return _no(409, NO_PICK)
    master_id, refusal = _master(user_key, who, store)
    if refusal is not None:
        owner_confirm.close(ticket)
        return refusal
    if master_id != ticket.master_id:
        owner_confirm.close(ticket)
        return _no(409, "The master chat changed since the pop-up was shown. Ask again.")
    target = ticket.data["target"]
    if not _check_owner(store, who, target):
        owner_confirm.close(ticket)
        return _no(403, f"You do not own session {target}, so it cannot be answered for you.")
    questions = _still_asking(ticket)
    if questions is None:
        return _stale(ticket)
    original = ticket.data["originals"][picked]
    content, why = answer_content(questions, {ticket.data["key"]: original})
    if content is None:
        return _no(409, f"The pick could not be turned into an answer: {why}.")
    return ticket, picked, {"action": "accept", "content": content}


async def deliver(
    user_key: str, who: str | None, store: Any, ticket_id: str, resolve: Resolve
) -> Result:
    """Resolve the target's pop-up with the pick the server recorded; the ticket is all it takes.

    Answers ``(200, {"answered": true, "title", "path", "picked"})``, ``(200, {"stale": ...})``
    when the question is gone or changed, or a refusal.
    """
    outcome = await asyncio.to_thread(_deliver_checks, user_key, who, store, ticket_id)
    if len(outcome) == 2 and outcome[1].get("message") == NO_PICK:
        # Observers run as background tasks: the pick may land a moment after the click.
        await asyncio.sleep(PICK_WAIT_S)
        outcome = await asyncio.to_thread(_deliver_checks, user_key, who, store, ticket_id)
    if len(outcome) == 2:
        return outcome  # type: ignore[return-value]
    ticket, picked, body = outcome  # type: ignore[misc]
    if not owner_confirm.claim(ticket):
        return _no(409, "That pop-up's ticket was already used. Ask for the question again.")
    if await asyncio.to_thread(_still_asking, ticket) is None:
        owner_confirm.release(ticket)  # claim marked it used; close() must be what it ends as
        return _stale(ticket)
    try:
        status, text = await resolve(ticket.data["target"], ticket.data["eid"], body)
    except BaseException:
        owner_confirm.release(ticket)
        raise
    if not 200 <= status < 300:
        owner_confirm.release(ticket)
        return _no(502, f"The session did not take the answer ({status} {text[:200]}).")
    return 200, {
        "answered": True,
        "title": ticket.data["title"],
        "path": ticket.data["path"],
        "picked": " ".join(ticket.data["originals"][picked].split()),
    }


__all__ = ["KIND", "SKIP", "STOP", "deliver", "prepare", "usable_master"]
