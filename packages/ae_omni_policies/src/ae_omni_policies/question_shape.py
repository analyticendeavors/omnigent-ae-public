"""What a plain AskUserQuestion pop-up looks like, shared by the server and the connector.

``mcp.py`` (the connector process) and ``relay.py`` (the server) both need to tell a plain
question from every other kind of pending prompt, key its answers the way the web card does,
and build the ``content`` of a verdict. They share this one copy (2026-11-27). It imports
nothing server side, so the connector can load it.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import Any


def plain(text: str) -> str:
    """*text* on one line (whitespace collapsed) with control and format characters removed."""
    one = "".join(c for c in " ".join(text.split()) if unicodedata.category(c) not in ("Cc", "Cf"))
    return " ".join(one.split())


def clean_title(title: str) -> str:
    """A session title as one short line with no double quote, safe inside a pop-up."""
    one = "".join(
        c for c in " ".join(title.split()) if unicodedata.category(c) not in ("Cc", "Cf")
    )
    return one[:80].replace('"', "'")


def link_safe_title(title: str) -> str:
    """:func:`clean_title`, then no character that can shape a markdown link or code span.

    For titles handed to an agent as tool results: ``[`` and ``]`` become ``(`` and ``)``, a
    backtick becomes ``'``.
    """
    return clean_title(title).replace("[", "(").replace("]", ")").replace("`", "'")


def question_key(question: dict[str, Any]) -> str:
    """The key the web card files an answer under: the question's id, else its text."""
    qid = question.get("id")
    return qid if isinstance(qid, str) and qid else str(question.get("question", ""))


def answer_content(
    questions: list[dict[str, Any]], answers: Any
) -> tuple[dict[str, Any] | None, str]:
    """The ``content`` the web card posts for AskUserQuestion answers, or why *answers* is wrong.

    The shape is ``askUserQuestion.ts``'s: a flat ``{question id or text: label | [labels]}``
    map with every question answered; a multi-select question takes a list.
    """
    keys = [question_key(q) for q in questions]
    if not isinstance(answers, dict) or not answers:
        return None, "answers is missing; pass one entry per question, keys " + json.dumps(keys)
    unknown = [key for key in answers if key not in keys]
    missing = [key for key in keys if key not in answers]
    if unknown or missing:
        return None, f"answers must have exactly the keys {json.dumps(keys)}"
    content: dict[str, Any] = {}
    for question, key in zip(questions, keys, strict=True):
        value = answers[key]
        if question.get("multiSelect") is True:
            picked = [value] if isinstance(value, str) else value
            if (
                not isinstance(picked, list)
                or not picked
                or not all(isinstance(v, str) and v.strip() for v in picked)
            ):
                return None, f"the answer to {key!r} must be a non-empty list of strings"
            content[key] = list(dict.fromkeys(picked))
        else:
            if not isinstance(value, str) or not value.strip():
                return None, f"the answer to {key!r} must be one non-empty string"
            content[key] = value
    return content, ""


def plain_question(params: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The questions of a plain AskUserQuestion prompt, else ``None`` for every other kind.

    A tool permission, plan approval (ExitPlanMode), Codex command and MCP form or write
    approval carry no ``ask_user_question`` payload, or carry one of their own markers beside it.
    """
    payload = params.get("ask_user_question")
    questions = payload.get("questions") if isinstance(payload, dict) else None
    if not isinstance(questions, list) or not questions:
        return None
    if params.get("exit_plan_mode") or params.get("command"):
        return None
    meta = params.get("_meta")
    if isinstance(meta, dict) and meta.get("codex_approval_kind"):
        return None
    if not all(isinstance(q, dict) for q in questions):
        return None
    return questions


def option_labels(question: dict[str, Any]) -> list[str]:
    """The non-empty option labels of one question, in the session's order (strings or dicts)."""
    options = question.get("options")
    labels: list[str] = []
    for option in options if isinstance(options, list) else []:
        label = option.get("label") if isinstance(option, dict) else option
        if isinstance(label, str) and label.strip():
            labels.append(label)
    return labels


def prompt_kind(params: dict[str, Any]) -> str:
    """Why a pending prompt is not a plain single-choice question, or ``"question"`` if it is.

    One of ``plan_approval``, ``command_approval``, ``mcp_form``, ``tool_permission``,
    ``several_questions``, ``multi_select``, ``no_options``, ``unreadable``, ``question``.
    The relay opens a ticket only for ``question``.
    """
    if params.get("exit_plan_mode"):
        return "plan_approval"
    meta = params.get("_meta")
    if params.get("command") or (isinstance(meta, dict) and meta.get("codex_approval_kind")):
        return "command_approval"
    payload = params.get("ask_user_question")
    if not isinstance(payload, dict):
        if params.get("requestedSchema") or params.get("mode") == "form":
            return "mcp_form"
        return "tool_permission"
    questions = plain_question(params)
    if questions is None:
        return "unreadable"
    if len(questions) != 1:
        return "several_questions"
    if questions[0].get("multiSelect") is True:
        return "multi_select"
    if not option_labels(questions[0]):
        return "no_options"
    return "question"


def fingerprint(questions: list[dict[str, Any]]) -> str:
    """sha256 of the questions' canonical JSON: a reused id with a new question differs."""
    canonical = json.dumps(questions, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


__all__ = [
    "answer_content",
    "clean_title",
    "fingerprint",
    "link_safe_title",
    "option_labels",
    "plain_question",
    "prompt_kind",
    "question_key",
]
