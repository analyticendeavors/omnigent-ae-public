"""What waits on the owner, sorted for the master chat's walk (2026-11-30, patch 0478).

``go_through`` shows a queue card first. This module is its read-only half; it opens no ticket,
changes no status and writes nothing:

- :func:`build` sorts the sessions that wait on the owner into the questions the master chat can
  pass on (the relay's own test, :func:`ae_omni_policies.relay.verdict`), the finished sessions
  (status ``review``, with how many tracked pull requests are merged) and the sessions to answer
  in their own chat, each with the reason. A session the caller does not own, or a master chat,
  is in none of them.
- :func:`live` says whether the master chat's agent turn is still going, so a run that the
  owner stopped does not show its next card. Step 0 of the build (2026-11-30): the stop cancels
  the agent's wait but the runner keeps the tool call and its pop-up alive, and a pop-up never
  publishes a status, so a stopped turn reads ``idle`` while the tool still runs. A turn that
  the owner stopped and then restarted reads ``running`` again, so the answer also carries a
  count of interrupts the server has seen (:func:`on_edge`); a run that saw the count move ends.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

from omnigent.runtime import get_conversation_store

from ae_omni_policies import families, finished, relay, your_move
from ae_omni_policies.question_shape import clean_title

_logger = logging.getLogger(__name__)

Result = tuple[int, dict[str, Any]]

#: Rows each group lists at most; the count is always the whole.
MAX_LISTED = 50

#: Why a session is in "answer in its own chat", beside the relay's own reason codes.
REASON_BLOCKED = "blocked"
REASON_GATE = "gate"

_lock = threading.Lock()
_interrupts: dict[str, int] = {}
_registered = False


def on_edge(edge: Any) -> None:
    """The turn edge observer: count the interrupts and failures the server sees per session."""
    if getattr(edge, "status", None) in ("interrupted", "failed"):
        with _lock:
            _interrupts[edge.session_id] = _interrupts.get(edge.session_id, 0) + 1


def register() -> None:
    """Start counting interrupts; safe to call again. A server without the hook counts none."""
    global _registered
    if _registered:
        return
    try:
        from omnigent.server import ae_turn_edges
    except ImportError:  # an upstream without the turn edge hook: the status read stands alone
        return
    ae_turn_edges.register_turn_edge_observer(on_edge)
    _registered = True


def interrupts(session_id: str) -> int:
    """How many interrupts and failures the server has seen on *session_id* since it started."""
    with _lock:
        return _interrupts.get(session_id, 0)


def live(session_id: str, seen: int | None = None) -> dict[str, Any]:
    """Whether the agent turn of *session_id* is going, and the interrupt count now.

    ``live`` needs ``running`` and an unchanged interrupt count (*seen*, when given). ``waiting``
    does not count: the runner publishes it only at the end of a turn that left child sessions
    running, never while a tool call waits on a pop-up. Anything unreadable is not live.
    """
    register()
    count = interrupts(session_id)
    status: str | None = None
    try:
        conv = get_conversation_store().get_conversation(session_id)
        status = conv.live_status if conv is not None else None
    except Exception:  # noqa: BLE001 (a store that does not answer ends the run, never extends it)
        _logger.warning("walk queue could not read the master chat's status", exc_info=True)
    ok = status == "running" and (seen is None or seen == count)
    return {"live": ok, "status": status, "interrupts": count}


def _reason(row: dict[str, Any]) -> tuple[str | None, str | None]:
    """``(group, reason)`` of a waiting row; group is ``questions``, ``finished`` or ``there``."""
    kind = row["kind"]
    if kind == your_move.KIND_REVIEW:
        return "finished", None
    if kind == your_move.KIND_GATE:
        return "there", REASON_GATE
    if kind == your_move.KIND_BLOCKED:
        return "there", REASON_BLOCKED
    relayable, why = relay.verdict(row["id"])
    return ("questions", None) if relayable else ("there", why or "nothing_pending")


def _sort(
    who: str | None, store: Any, listing: list[Any], now: float
) -> tuple[dict[str, list[dict[str, Any]]], int]:
    """Group the waiting families (sync store reads); the second value counts the sessions in
    none. A family is in one group: the lead's own question that can be passed on is a
    question; its other waits, or a waiting helper, are answered there; a lead in review is
    finished unless :func:`families.view` holds it back.
    """
    items, held = families.view(listing, now, who, store)
    mine = set(finished._eligible_ids(who, store, [row["id"] for row in items]))
    groups: dict[str, list[dict[str, Any]]] = {"questions": [], "finished": [], "there": []}
    skipped = sum(1 for item in items if item["id"] not in mine)
    items = [item for item in items if item["id"] in mine]
    titles = {item["lead"]: {"title": item["family_title"]} for item in items}
    for key, own, row in families.waiting_rows(items, titles):
        try:
            group, why = ("there", families.HOLD_WAITS) if own is None else _reason(own)
        except Exception:  # noqa: BLE001 (one session that cannot be read is in none)
            _logger.warning("walk queue could not sort session=%s", key, exc_info=True)
            skipped += 1
            continue
        # A held lead in review is not finished; it links where its helper's pop-up shows.
        link = row["id"]
        if group == "finished" and key in held:
            group, why = "there", held[key]
            link = row.get("helpers", {}).get("named", {}).get("dock") or link
        entry: dict[str, Any] = {
            "id": link,
            "title": clean_title(str(row["title"])),
            "waited": row["since"],
        }
        if why:
            entry["reason"] = why
        groups[str(group)].append(entry)
    return groups, skipped


async def build(
    user_key: str,
    who: str | None,
    store: Any,
    fetch: finished.Fetch,
    read_state: finished.ReadState | None,
    *,
    cards_per_call: int | None = None,
    now: float | None = None,
) -> Result:
    """The queue: ``{"questions", "finished", "there", "counts", "merged", "cards_per_call"}``.

    Each group is oldest wait first and lists at most :data:`MAX_LISTED` rows; ``counts`` is the
    whole of each. ``merged`` is how many listed finished sessions track pull requests that are
    all merged (a session whose state could not be read is not counted). The caller's master chat
    is read from the registry, as every master chat route does, and refused as the relay refuses.
    """
    master_id, refusal = await asyncio.to_thread(relay.usable_master, user_key, who, store)
    if refusal is not None or master_id is None:
        return refusal or (409, {"message": "You have no master chat yet."})
    stamp = now if now is not None else time.time()
    part = await your_move.sessions_source(stamp, who, with_rows=True)
    groups, skipped = await asyncio.to_thread(_sort, who, store, part["rows"], stamp)
    counts = {name: len(rows) for name, rows in groups.items()}
    listed = groups["finished"][:MAX_LISTED]
    merged = 0
    if listed:
        found = await asyncio.to_thread(_conversations, [row["id"] for row in listed])
        chips, _unknown = await finished._pull_chips(found, fetch, read_state)
        for row in listed:
            chip = chips.get(row["id"])
            row["merged"] = chip is not None and chip["state"] == "merged"
        merged = sum(1 for row in listed if row["merged"])
    return 200, {
        "questions": groups["questions"][:MAX_LISTED],
        "finished": listed,
        "there": groups["there"][:MAX_LISTED],
        "counts": counts,
        "merged": merged,
        "skipped": skipped,
        "cards_per_call": cards_per_call,
    }


def _conversations(ids: list[str]) -> list[dict[str, Any]]:
    """``{"conv", "id"}`` per readable session, for the pull request reader."""
    out: list[dict[str, Any]] = []
    for session_id in ids:
        conv = get_conversation_store().get_conversation(session_id)
        if conv is not None:
            out.append({"conv": conv, "id": session_id})
    return out


__all__ = ["build", "interrupts", "live", "on_edge", "register"]
