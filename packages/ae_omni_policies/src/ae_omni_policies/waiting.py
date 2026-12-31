"""Pure helpers for the one waiting list (round 4 part S1, 2026-12-11).

Why: every surface (dock, pane, track, side panel, sidebar bubble, Inbox, ``get_progress``)
drew "needs the owner" from its own rule, so they disagreed. ``GET /v1/ae/cards/waiting`` is the
one source; this module holds the parts that need no server state: the pop-ups of the in-memory
elicitation index as list items, the counts folded per chat and per family, and the content hash
that is the list's ETag.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any

#: Pop-ups that ask the owner a question, as opposed to a tool approval (I3 of the attack review).
QUESTION_TOOLS = frozenset({"AskUserQuestion", "ExitPlanMode"})
#: The param upstream marks a helper's pop-up copied into its lead's stream with.
FAMILY_CHILD_PARAM = "ae_family_child"
TEXT_MAX = 300
#: Item kinds that count as the owner's, in one place so the counts and the list agree.
COUNTED_KINDS = (
    "decide",
    "vote",
    "task",
    "run",
    "look",
    "merge",
    "conflict",
    "stopped",
    "prompt",
    "stuck",
    "secret",
    "access",
    "rabbit",
    "start",
)


def _bare(session_id: str) -> str:
    return session_id.removeprefix("conv_")


def popups(
    session_ids: Iterable[str], snapshot_for: Callable[[str], list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """The live pop-ups of the in-memory index, one per ``elicitation_id``.

    Upstream publishes a helper's pop-up into its lead's stream too, under either spelling of
    the id; the copy names its helper in ``target_session_id``, so the pop-up is attributed to
    the helper, whichever stream it was read from. Never reads a persisted row count.
    Answers ``{elicitation_id, owner, params, mirrored, streams}`` in first-seen order;
    ``streams`` holds every chat whose stream carried the pop-up (bare ids).
    """
    found: dict[str, dict[str, Any]] = {}
    for key in session_ids:
        for event in snapshot_for(key):
            params = event.get("params")
            params = params if isinstance(params, dict) else {}
            eid = str(event.get("elicitation_id") or "")
            if not eid:
                continue
            target = str(params.get("target_session_id") or "")
            # A copy names its helper in target_session_id; native ancestor mirrors carry no
            # ae_family_child, so the target alone decides (round 1 review, 2026-12-11).
            mirrored = bool(target) and _bare(target) != _bare(key)
            owner = target if mirrored else key
            held = found.get(eid)
            streams = held["streams"] if held else set()
            streams.add(_bare(key))
            if held is None or (mirrored and not held["mirrored"]):
                found[eid] = {
                    "elicitation_id": eid,
                    "owner": owner,
                    "params": params,
                    "mirrored": bool(mirrored),
                    "streams": streams,
                }
    return list(found.values())


def prompt_item(popup: Mapping[str, Any], conv: Any, title: str, url: str) -> dict[str, Any]:
    """One list item for a pop-up whose owning chat is *conv*."""
    params = popup["params"]
    tool = str(params.get("tool_name") or params.get("toolName") or "")
    message = str(params.get("message") or params.get("prompt") or tool or "A pop-up is waiting")
    return {
        "id": f"prompt:{popup['elicitation_id']}",
        "kind": "prompt",
        "text": message[:TEXT_MAX],
        "choices": [],
        "pictures": [],
        "session_id": conv.id,
        "session_title": title,
        "asked_at": float(params.get("created_at") or 0.0),
        "url": url,
        "elicitation_id": popup["elicitation_id"],
        "tool_name": tool or None,
        "is_question": tool in QUESTION_TOOLS,
    }


def folded_counts(items: Iterable[Mapping[str, Any]]) -> tuple[dict[str, int], dict[str, int]]:
    """``(counts by chat, counts by family root)`` of the items that carry a chat. An item with
    no chat (a merge not tracked by one) counts in neither."""
    by_session: dict[str, int] = {}
    by_family: dict[str, int] = {}
    for item in items:
        sid = item.get("session_id")
        if not sid:
            continue
        by_session[sid] = by_session.get(sid, 0) + 1
        root = item.get("family_root") or sid
        by_family[root] = by_family.get(root, 0) + 1
    return by_session, by_family


def owner_counts(
    items: Iterable[Mapping[str, Any]], kinds: Iterable[str] = COUNTED_KINDS
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """The one count rule: ``(counts by kind, counts by chat, counts by family root)`` of the
    items that wait on the owner. Every surface and every server reader of "on you" folds the
    list through this, so none keeps a rule of its own (round 4 S1.7)."""
    rows = list(items)
    counts = {kind: sum(1 for i in rows if i["kind"] == kind) for kind in kinds}
    by_session, by_family = folded_counts(rows)
    return counts, by_session, by_family


def etag(body: Mapping[str, Any]) -> str:
    """A strong ETag over the content of a list answer. Content, not a counter, so a restart
    cannot repeat a value with other content behind it."""
    blob = json.dumps(body, sort_keys=True, default=str, separators=(",", ":"))
    return '"' + hashlib.sha256(blob.encode()).hexdigest()[:32] + '"'


def etag_matches(header: str | None, tag: str) -> bool:
    """Whether an ``If-None-Match`` header names *tag* (RFC 9110 weak comparison).

    A proxy that compresses a response turns its strong validator into ``W/"..."``, and the
    browser then sends that back, a list of tags, or ``*``; an exact string compare answered 200
    with the whole body to all of them (round 1 review, 2026-12-11)."""
    if not header:
        return False
    if header.strip() == "*":
        return True
    wanted = tag.removeprefix("W/")
    return any(part.strip().removeprefix("W/") == wanted for part in header.split(","))
