"""Tell a chat which question cards are open when a typed message may answer one (2026-12-23).

A card's own answer carries a marker, so the server closes the card itself. An answer typed or
pasted into the message box carries none, and only the chat can tell whether it answers
anything. The card then stood open until the chat happened to close it. While the chat has open
cards, each unmarked message of the owner carries one extra note: the cards, and the call that
closes the one it answers. The note closes nothing and claims nothing was answered. A native
chat gets it as context beside the prompt, so the message on screen stays as typed.

Another chat can post here too (``post_message``, ``sys_session_send``), and its words are not
the owner's answer. The policy sees those calls before they run, so it remembers their words
and adds no note to the message they become.
"""

from __future__ import annotations

import logging
import re
import time
from collections import OrderedDict
from typing import Any

from omnigent.policies.schema import PolicyEvent, PolicyResponse, request_user_text

from ae_omni_policies import card_markers, cards, chat_pairs
from ae_omni_policies.continuation import is_system_continuation

_logger = logging.getLogger(__name__)

#: How the note starts; a message that already carries it gets no second one.
NOTE_LEAD = "ae: question cards still open in this chat: "
#: Cards named in one note, newest first, and the characters of each card's question.
MAX_CARDS = 5
TEXT_CHARS = 120
#: The tools an agent writes to another chat with, how long their words are remembered, and
#: how many at once.
POST_TOOLS = ("post_message", "sys_session_send")
POSTED_S = 3600.0
MAX_POSTED = 500

#: The words an agent posted: when, and the chats the call named (none: any chat).
_posted: OrderedDict[int, tuple[float, frozenset[str]]] = OrderedDict()
_CHAT_ID = re.compile(r"conv_\w+|[0-9a-f]{32}")


def _words(text: str) -> int:
    """One key for *text*, whatever happened to its spacing on the way."""
    return hash(" ".join(text.split()))


def _remember_posted(event: PolicyEvent) -> None:
    """Keep the words of a tool call that writes to another chat."""
    if re.split(r"__|\.", str(event.get("target") or ""))[-1] not in POST_TOOLS:
        return
    data = event.get("data")
    arguments = data.get("arguments") if isinstance(data, dict) else None
    texts = list(card_markers.strings_in(arguments))
    chats = frozenset(t.removeprefix("conv_") for t in texts if _CHAT_ID.fullmatch(t))
    for text in texts:
        _posted[_words(text)] = (time.monotonic(), chats)
        _posted.move_to_end(_words(text))
    while len(_posted) > MAX_POSTED:
        _posted.popitem(last=False)


def _agent_wrote(session_id: str, text: str) -> bool:
    # A free note between a chat and its child carries a first line the call did not hold.
    own = chat_pairs.strip_note(text)
    at, chats = _posted.get(_words(own), (0.0, frozenset()))
    if not at or time.monotonic() - at > POSTED_S:
        return False
    # A free note sent to a chat's old id lands in its successor, so its words alone decide.
    return own != text or not chats or session_id.removeprefix("conv_") in chats


def _question(card: dict[str, Any]) -> str:
    text = " ".join(str(card.get("text") or "").split()).replace('"', "'")
    # A bracket could read as an answer marker once the line is repeated somewhere.
    text = text.replace("[", "(").replace("]", ")")
    return text if len(text) <= TEXT_CHARS else f"{text[: TEXT_CHARS - 1].rstrip()}…"


def note(open_cards: list[dict[str, Any]]) -> str:
    """The line for *open_cards*, newest first."""
    named = "; ".join(f'"{_question(c)}" (card id {c["id"]})' for c in open_cards[:MAX_CARDS])
    more = len(open_cards) - MAX_CARDS
    rest = f"; and {more} more" if more > 0 else ""
    return (
        f"{NOTE_LEAD}{named}{rest}. If the message above is the user's answer to one of them, "
        "call close_card with its card id first, so it leaves the user's screen, then act on "
        "the answer. Leave every other card open."
    )


def open_card_note(event: PolicyEvent) -> PolicyResponse | None:
    """Append the open cards to an owner message that names none of them.

    :param event: The policy event: a ``request``, or a ``tool_call`` that posts to a chat.
    :returns: ALLOW with the replaced payload, or ``None`` (abstain) when the chat has no open
        card, the message already acts on a card, or the server or an agent wrote it. Never
        raises: a card store that cannot be read leaves the message as it is.
    """
    if event.get("type") == "tool_call":
        _remember_posted(event)
        return None
    if event.get("type") != "request":
        return None
    context = event.get("context") or {}
    session_id = str(context.get("conversation_id") or "")
    data = event.get("data")
    text = request_user_text(data)
    if not session_id or not text.strip():
        return None
    if NOTE_LEAD in text or card_markers.is_card_act(text) or is_system_continuation(text):
        return None
    if _agent_wrote(session_id, text):
        return None
    try:
        kept = cards.session_cards(cards.shared_state(), session_id, time.time())
    except Exception:  # noqa: BLE001 (a note is never worth losing a message)
        _logger.warning("could not read the open cards of %s", session_id, exc_info=True)
        return None
    waiting = sorted(
        (c for c in kept if cards.is_open(c)), key=lambda c: c["asked_at"], reverse=True
    )
    if not waiting:
        return None
    said = note(waiting)
    if isinstance(data, dict):
        replaced: Any = {**data, "user_content": f"{text}\n\n{said}"}
    elif isinstance(data, str):
        replaced = f"{data}\n\n{said}"
    else:
        return None
    return {"result": "ALLOW", "data": replaced}


__all__ = ["NOTE_LEAD", "note", "open_card_note"]
