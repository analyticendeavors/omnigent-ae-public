"""The master chat's own pop-up as an ask card (2026-11-29, patch 0477).

``ask_user`` (and ``relay_question``'s answer-there pop-up) build the whole pop-up here when the
caller is the registered master chat. Unlike the question card nothing on the server checks the
words: they are the master chat agent's, so the card says so, never wears a ref chip, a place in a
walk or "The session recommends", and this module refuses any text that could pass for the card's
own chrome. The pure builder imports nothing server side, so the connector process can load it.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from ae_omni_policies.question_shape import (
    CHROME_PATTERNS,
    SKIP,
    STOP,
    _chrome,
    _fold,
    _line,
    _mixed_script,
    _reserved,
    _split_recommended,
    markdown_reading_problem,
    normalize_reading,
    plain,
    stop_label,
)

KIND = "ask"
FIELD = "choice"
#: The optional text field an ``ask_user`` pop-up carries beside its choice, card or not: the
#: user's own words when no option fits. The web draws it as the reply box under the answer tiles
#: (web/src/lib/aeTypedAnswer.ts names the same field).
TYPED_FIELD = "typed_answer"
#: The most characters of a typed answer the asking chat gets.
TYPED_MAX = 2000
TYPED_TITLE = "Or type your own answer"
NOT_NOW = "Not now, nothing is sent"
#: What the shown value of the recommended option ends with; its bare label answers too.
RECOMMENDED_SUFFIX = " (Recommended)"
LABEL_CAP = 80
QUESTION_CAP = 400
MEANS_CAP = 200
TITLE_CAP = 80
MAX_OPTIONS = 4
MAX_TOTAL = 999
#: Claims of a server check; the ask card is the one card that never makes one.
SERVER_WORDS = ("checked by the server", "server checked", "verified by the server")
#: Words only the card or the tool may print; a label or meaning holding one could pass for them.
CARD_WORDS = (
    NOT_NOW.lower(),
    *SERVER_WORDS,
    "sends exactly",
    "sent to",
    "as written",
    "not checked",
    "written by the master chat",
    "master chat asks",
)
#: The same, for the question (it may say "sent to" in ordinary prose).
QUESTION_WORDS = (
    NOT_NOW.lower(),
    *SERVER_WORDS[::2],  # only the whole claims; "server checked" is ordinary prose
    "written by the master chat",
    "master chat asks",
)
#: A label starting with the word could pass for the card's own tag.
TRAILING_TAG = re.compile(r"\(recommended\)[\W_]*$")
EDGE_TAG = re.compile(r"recommended\b")
#: A label that reads as a numbered list item ("1. Go") could pass for the checked card's tiles.
NUMBERED = re.compile(r"^\s*\d+[.)]\s")
#: A label that is only one of these could pass for the card's own tag or button.
LABEL_CHROME = frozenset({"recommended", "not now"})


class AskCardError(ValueError):
    """The pop-up cannot be drawn as an ask card; the message says what to change."""


def _unseen(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Cf") for c in text)


def _has_chrome_pattern(text: str) -> bool:
    folded = _fold(text)
    return any(p.search(folded) for p in CHROME_PATTERNS)


def _problem(text: str, words: tuple[str, ...]) -> str | None:
    """Why *text* may not be printed on the card, or ``None``."""
    if _unseen(text):
        return "it holds a control or invisible character"
    folded = _fold(text)
    if _reserved(text) or any(w in folded for w in words):
        return "it holds wording the card or the tool owns"
    if _chrome(text):
        return "it is one of the card's own tags or buttons"
    if _has_chrome_pattern(text):
        return "it holds a ref chip or a count the card prints itself"
    if _mixed_script(text):
        return "a word mixes Latin letters with Cyrillic or Greek ones"
    return None


def _check_label(label: str) -> None:
    shown, tagged = _split_recommended(label)
    if not shown or len(label) > LABEL_CAP:
        raise AskCardError(
            f'The label "{label[:40]}" must be 1 to {LABEL_CAP} characters. No pop-up was shown.'
        )
    why = _problem(label, CARD_WORDS)
    edge = re.sub(r"^[\W_]+|[\W_]+$", "", _fold(shown))
    if why is None and NUMBERED.match(label):
        why = "it reads as a numbered list item"
    if why is None and TRAILING_TAG.search(_fold(label)):
        why = "it ends in the card's own Recommended tag"
    if why is None and (tagged or _chrome(shown) or edge in LABEL_CHROME or EDGE_TAG.match(edge)):
        why = "it is, starts with, or ends in, one of the card's own tags or buttons"
    if why:
        raise AskCardError(f'The label "{label[:40]}" is refused: {why}. No pop-up was shown.')


def _check_means(label: str, means: str) -> None:
    why = _problem(means, CARD_WORDS)
    if why is None and (_split_recommended(means)[1] or TRAILING_TAG.search(_fold(means))):
        why = "it ends in the card's own Recommended tag"
    if why:
        raise AskCardError(
            f'The meaning "{means[:40]}" of "{label[:40]}" is refused: {why}. No pop-up was shown.'
        )


def typed_property() -> dict[str, Any]:
    """The schema of :data:`TYPED_FIELD`; a pop-up that has it requires neither field."""
    return {"type": "string", "title": TYPED_TITLE, "maxLength": TYPED_MAX}


def build(
    question: str,
    options: list[dict[str, Any]],
    *,
    session: tuple[str, str] | None = None,
    waited: str | None = None,
    walk: tuple[int, int] | None = None,
    message: str | None = None,
    reading: str = "",
    typed: bool = False,
) -> dict[str, Any]:
    """The pop-up for *question* and *options*: ``{"schema", "values", "card"}``.

    :param options: One dict per tile: ``label``, and optionally ``means``, ``recommended``,
        ``relay`` (the tile sends its words to the session) and ``owned`` (a tool-owned tile whose
        text skips the agent-text checks).
    :param session: ``(id, title)`` of the session the pop-up is about.
    :param waited: How long it has waited; drawn only with a session in a walk.
    :param walk: ``(position, total)``: adds Skip and Stop; without it the card has Not now.
    :param message: The pop-up's text for a surface with no card (default: the question).
    :param reading: The text above the question, already split off; drawn as markdown in the
        master chat.
    :param typed: Offer the reply box: the schema gains :data:`TYPED_FIELD` and requires nothing.
        Only for a caller that reads typed words back.
    :raises AskCardError: a text check failed; nothing may be shown.
    """
    if not 1 <= len(options) <= MAX_OPTIONS:
        raise AskCardError("An ask card has one to four options. No pop-up was shown.")
    if walk is not None and not (
        1 <= walk[0] <= walk[1] <= MAX_TOTAL and all(isinstance(n, int) for n in walk)
    ):
        raise AskCardError("position and total must be whole numbers, 1 <= position <= total.")
    flat = plain(question)
    if not flat:
        raise AskCardError("The question is empty. No pop-up was shown.")
    why = _problem(flat, QUESTION_WORDS)
    if why:
        raise AskCardError(f'The question "{flat[:40]}" is refused: {why}. No pop-up was shown.')
    shown = normalize_reading(reading)
    why = markdown_reading_problem(shown, QUESTION_WORDS) if shown else None
    if why:
        raise AskCardError(
            f"The text above the Question: line is refused: {why}. No pop-up was shown."
        )
    choices: list[dict[str, Any]] = []
    for option in options:
        label = " ".join(str(option["label"]).split())
        means = " ".join(str(option.get("means") or "").split())
        if not option.get("owned"):
            _check_label(label)
            if option.get("relay") and means:
                raise AskCardError(
                    f'A relay option carries no meaning ("{label[:40]}"): the card prints '
                    "exactly what it sends. No pop-up was shown."
                )
            if means:
                _check_means(label, means)
        recommended = bool(option.get("recommended"))
        choice: dict[str, Any] = {
            "value": f"{label}{RECOMMENDED_SUFFIX}" if recommended else label,
            "label": label,
            "recommended": recommended,
        }
        if means:
            choice["means"] = _line(means, MEANS_CAP)
        if option.get("relay"):
            choice["relay"] = True
        choices.append(choice)
    values = [c["value"] for c in choices]
    if len(set(values)) != len(values):
        raise AskCardError("Two options have the same label. No pop-up was shown.")
    if sum(c["recommended"] for c in choices) > 1:
        raise AskCardError("At most one option is recommended. No pop-up was shown.")
    if any(c.get("relay") for c in choices) and all(c.get("relay") for c in choices):
        raise AskCardError(
            "Offer at least one option that sends nothing (for example 'Answer it in chat'). "
            "No pop-up was shown."
        )
    card: dict[str, Any] = {
        "v": 1,
        "kind": KIND,
        "question": _line(flat, QUESTION_CAP),
        "choices": choices,
    }
    if shown:
        card["reading"] = shown
    if session is not None:
        card["session"] = {"id": session[0], "title": session[1][:TITLE_CAP]}
        if waited and walk is not None:
            card["waited"] = waited
    if walk is not None:
        left = walk[1] - walk[0]
        card["skip"] = {"value": SKIP, "label": "Skip"}
        card["stop"] = {"value": STOP.format(n=left), "label": stop_label(left)}
        values += [card["skip"]["value"], card["stop"]["value"]]
    else:
        card["notnow"] = {"value": NOT_NOW, "label": NOT_NOW}
        values.append(NOT_NOW)
    properties = {FIELD: {"type": "string", "title": message or question, "enum": values}}
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if typed:
        properties[TYPED_FIELD] = typed_property()
    else:
        schema["required"] = [FIELD]
    schema["x-ae-card"] = card
    return {"schema": schema, "values": values, "card": card}


__all__ = [
    "KIND",
    "NOT_NOW",
    "RECOMMENDED_SUFFIX",
    "TYPED_FIELD",
    "TYPED_MAX",
    "TYPED_TITLE",
    "AskCardError",
    "build",
    "typed_property",
]
