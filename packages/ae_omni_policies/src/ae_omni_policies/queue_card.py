"""The queue card ``go_through`` shows first (2026-11-30, patch 0478).

The tool builds the whole pop-up from the server's read-only queue answer
(:mod:`ae_omni_policies.walk_queue`). Nothing is checked by the server here: no ticket is opened
and the pick only decides where the run starts, so the card claims no check, wears no ref chip and
no Reject. Session names are drawn as plain text and link by id on the web. The pure builder
imports nothing server side, so the connector process can load it.
"""

from __future__ import annotations

import re
from typing import Any

from ae_omni_policies.question_shape import clean_title

KIND = "queue"
FIELD = "choice"
START_QUESTIONS = "Start with the questions"
START_FINISHED = "Start with the finished ones"
NOT_NOW = "Not now"
#: Names listed on one row; the rest are counted ("2 more").
NAMES_PER_ROW = 3
#: The words for a reason code, so a session's own text never says why it waits elsewhere.
#: The card draws each as "<title> waits on <words>", so each one finishes that sentence.
REASONS = {
    "tool_permission": "a tool permission",
    "plan_approval": "a plan approval",
    "command_approval": "a command approval",
    "mcp_form": "an MCP form",
    "multi_select": "a multi-select question",
    "several_questions": "several questions in one pop-up",
    "no_options": "a question with no options",
    "nothing_pending": "nothing any more",
    "label_not_showable": "an option the pop-up cannot show whole",
    "blocked": "a blocker",
    "gate": "an open gate",
    "helper_waits": "a helper",
    "helper_stopped": "a stopped helper",
}
OTHER_REASON = "a prompt that cannot be relayed"
_ID = re.compile(r"[0-9a-f]{32}")
#: Longest wait text kept; the server writes it, but the tool never trusts a length.
WAITED_CAP = 40


def reason_words(code: Any) -> str:
    """The fixed words for a reason code; any other code reads as :data:`OTHER_REASON`."""
    return REASONS.get(str(code), OTHER_REASON)


def _names(rows: list[dict[str, Any]], reasons: bool = False) -> tuple[list[dict[str, str]], int]:
    """At most :data:`NAMES_PER_ROW` ``{id, title[, reason]}`` and how many more there are."""
    out: list[dict[str, str]] = []
    for row in rows:
        if len(out) >= NAMES_PER_ROW:
            break
        session_id = row.get("id")
        if not isinstance(session_id, str) or not _ID.fullmatch(session_id):
            continue
        entry = {"id": session_id, "title": clean_title(str(row.get("title") or session_id))}
        if reasons:
            entry["reason"] = reason_words(row.get("reason"))
        out.append(entry)
    return out, max(len(rows) - len(out), 0)


def _count(group: Any, key: str) -> int:
    counts = group if isinstance(group, dict) else {}
    value = counts.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def build(queue: dict[str, Any]) -> dict[str, Any] | None:
    """The pop-up for the server's queue answer: ``{"schema", "values", "card"}``, or ``None``.

    ``None`` when no question and no finished session waits: there is nothing to start.
    """
    questions = [r for r in queue.get("questions") or [] if isinstance(r, dict)]
    finished = [r for r in queue.get("finished") or [] if isinstance(r, dict)]
    there = [r for r in queue.get("there") or [] if isinstance(r, dict)]
    counts = queue.get("counts") if isinstance(queue.get("counts"), dict) else {}
    n_questions = max(_count(counts, "questions"), len(questions))
    n_finished = max(_count(counts, "finished"), len(finished))
    n_there = max(_count(counts, "there"), len(there))
    if not n_questions and not n_finished:
        return None
    q_names, _ = _names(questions)
    f_names, _ = _names(finished)
    t_names, _ = _names(there, reasons=True)
    waited = next((r.get("waited") for r in questions if isinstance(r.get("waited"), str)), None)
    merged = min(sum(1 for r in finished if r.get("merged") is True), n_finished)
    card: dict[str, Any] = {
        "v": 1,
        "kind": KIND,
        "total": n_questions + n_finished + n_there,
        "questions": {
            "count": n_questions,
            "names": q_names,
            "more": max(n_questions - len(q_names), 0),
            **(
                {"oldest": " ".join(waited.split())[:WAITED_CAP]} if waited and n_questions else {}
            ),
        },
        "finished": {
            "count": n_finished,
            "merged": merged,
            "names": f_names,
            "more": max(n_finished - len(f_names), 0),
        },
        "there": {
            "count": n_there,
            "names": t_names,
            "more": max(n_there - len(t_names), 0),
        },
        "starts": [],
        "notnow": {"value": NOT_NOW, "label": NOT_NOW},
    }
    if n_questions:
        card["starts"].append(
            {"value": START_QUESTIONS, "label": START_QUESTIONS, "first": "questions"}
        )
    if n_finished:
        card["starts"].append(
            {"value": START_FINISHED, "label": START_FINISHED, "first": "finished"}
        )
    values = [s["value"] for s in card["starts"]] + [NOT_NOW]
    message = (
        f"Master chat · {card['total']} wait on you · "
        f"{n_questions} questions, {n_finished} finished, {n_there} to answer in their own chat"
    )
    schema = {
        "type": "object",
        "properties": {FIELD: {"type": "string", "title": message, "enum": values}},
        "required": [FIELD],
        "x-ae-card": card,
    }
    return {"schema": schema, "values": values, "card": card, "message": message}


__all__ = ["KIND", "NOT_NOW", "START_FINISHED", "START_QUESTIONS", "build", "reason_words"]
