"""Which ``[card id]``, ``[vote tag]`` and ``[step id]`` markers a user message carries.

One rule for the tick and the settle (2026-12-10). Why: an answer pasted into the composer with
notes written under it did not close its card, because a marker counted only at the very end of
the whole message. A marker now counts when it ends a line. Quoted lines (``>``), fenced code,
the lines the server writes that are not an answer, and server continuations (child reports,
wakes) carry no marker, so text someone merely repeats closes nothing.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from ae_omni_policies import cards
from ae_omni_policies.continuation import is_system_continuation

_logger = logging.getLogger(__name__)

#: How long after a card was asked its answer still passes the slot cap.
ANSWER_PASS_S = 48 * 3600
#: Passed to the card read, which takes no lock and so no longer waits (2026-12-23).
STORE_WAIT_S = 2.0

_AT_LINE_END = re.compile(r"\[(?:card|vote|step) [A-Za-z0-9_.:-]{1,64}\][ \t\r]*$")
#: A code fence: backticks or tildes, three or more, and what follows them on the line.
_FENCE = re.compile(r"^([ \t]*)(`{3,}|~{3,})(.*)$")
#: Lines that carry a marker and are not an answer.
_LINE_LEADS = (cards.EXPLAIN_LEAD, cards.CLEARED_LEAD, cards.NOTE_LEAD, cards.KEPT_LEAD)


def _marked_lines(text: str) -> Iterator[str]:
    """The marker ending each line of *text* that may answer something, in order."""
    for _, marker in _marked_indexed(text):
        yield marker


def _marked_indexed(text: str) -> Iterator[tuple[int, str]]:
    """``(line index, marker)`` for each line of *text* that may answer something, in order.
    The one line filter: fenced, quoted and server-written lines never appear."""
    for index, marker, lead in _scan(text):
        if not lead:
            yield index, marker


def _scan(text: str) -> Iterator[tuple[int, str, bool]]:
    """``(line index, marker, server-written)`` for each unfenced, unquoted line ending in a
    marker. A server-written line (a dismissal, an explain ask, a restore, a step clear) carries
    a marker but answers nothing."""
    head = text.lstrip()
    # The still-needed note runs over several lines, so its whole message is out.
    if head.startswith(cards.NOTE_LEAD) or is_system_continuation(text):
        return
    opened: tuple[str, int] | None = None  # the open fence and its indent
    for index, line in enumerate(text.split("\n")):
        start = line.lstrip()
        fence = _FENCE.match(line.rstrip("\r"))
        if opened:
            # CommonMark: only the same character, at least as long, with nothing after it.
            mark, indent = opened
            if (
                fence
                and fence[2].startswith(mark)
                and not fence[3].strip()
                and len(fence[1]) <= indent + 3
            ):
                opened = None
            continue
        # A backtick fence's info string holds no backtick, else it is inline code.
        if fence and not (fence[2][0] == "`" and "`" in fence[3]):
            opened = (fence[2], len(fence[1]))
            continue
        if start.startswith(">"):
            continue
        found = _AT_LINE_END.search(line)
        if found:
            yield index, found.group().rstrip(), start.startswith(_LINE_LEADS)


def markers_in(text: str) -> set[str]:
    """The markers *text* carries, each as written, e.g. ``[vote my-tag]``."""
    if "[" not in text:
        return set()
    return set(_marked_lines(text))


def may_be_card_answer(text: str) -> bool:
    """Whether *text* could answer a card: a ``[card ...]`` or ``[vote ...]`` marker, or the
    start of an answer line. Read from the text alone, so a plain line never waits on the
    card store."""
    return text.lstrip().startswith(cards.ANSWER_LEAD) or answers(text)


def is_card_act(text: str) -> bool:
    """Whether *text* comes from a card: an answer, or a line the card buttons write (explain,
    clear, still needed, restore). Read from the text alone, with no store read."""
    return text.lstrip().startswith(_LINE_LEADS) or may_be_card_answer(text)


def is_card_answer(session_id: str | None, text: str, now: float) -> bool:
    """Whether *text* answers a card this same session asked in the last
    :data:`ANSWER_PASS_S`: it carries the card's marker, or it is the card's answer line.
    Answered cards count, since the page settles a card before its line is sent. Never
    raises: a card store that cannot be read is ``False``."""
    if not session_id or not may_be_card_answer(text):
        return False
    try:
        asked = [
            card
            for card in cards.session_cards(
                cards.shared_state(), session_id, now, wait_s=STORE_WAIT_S
            )
            if now - card["asked_at"] <= ANSWER_PASS_S
        ]
        line = text.lstrip()
        return bool(answered_cards(asked, markers_in(text))) or any(
            line.startswith(cards.answer_text(card, "")) for card in asked
        )
    except Exception:  # noqa: BLE001 (the message is then treated as any other)
        _logger.warning("could not check %s for a card answer", session_id, exc_info=True)
        return False


#: Why a message an agent writes is turned back.
REFUSED = (
    "A line of that text ends in a [card ...] or [vote ...] marker, which answers a waiting "
    "card in the user's name; take the marker out (a card id without brackets is fine). "
    "Nothing was posted."
)


def answers(text: str) -> bool:
    """Whether *text* carries a marker that could close a card."""
    return any(not marker.startswith("[step ") for marker in markers_in(text))


def strings_in(value: Any) -> Iterator[str]:
    """Every string inside *value*, looking into JSON text too."""
    if isinstance(value, str):
        yield value
        # Arguments can arrive as JSON text, where a line break is two characters.
        if value.lstrip()[:1] in ("{", "[", '"'):
            try:
                parsed = json.loads(value)
            except (ValueError, RecursionError):
                return
            yield from strings_in(parsed)
    elif isinstance(value, Mapping):
        for part in value.values():
            yield from strings_in(part)
    elif isinstance(value, list):
        for part in value:
            yield from strings_in(part)


def refuse_card_markers(event: Mapping[str, Any]) -> dict[str, str] | None:
    """Policy: deny a ``sys_session_send`` whose message would answer a card as the user.

    Declared under ``policies:`` in ``config/server.yaml``, so Settings cannot switch it off.
    A shell ``curl`` stays open, the same reach as ``close_card``.
    """
    target = event.get("target")
    if event.get("type") != "tool_call" or not isinstance(target, str):
        return None
    if re.split(r"__|\.", target)[-1] != "sys_session_send":
        return None
    data = event.get("data")
    arguments = data.get("arguments") if isinstance(data, Mapping) else None
    texts = list(strings_in(arguments))
    if any(text.lstrip().startswith("Fix conflicts: PR #") for text in texts):
        return {"result": "DENY", "reason": "Only the Fix conflicts button sends that line."}
    if any(answers(text) for text in texts):
        return {"result": "DENY", "reason": REFUSED}
    return None


def answer_from(text: str, card: Mapping[str, Any], marker: str) -> str:
    """The answer to record for *card* from a message carrying *marker*: the marker removed and
    the ``Answer to your question "...":`` wrapper stripped, so the card's own answer route and a
    delivered message record the same words."""
    lines = text.split("\n")
    scanned = list(_scan(text))
    marked = [(i, found) for i, found, lead in scanned if not lead]
    # A batched message holds one line per act, each with its own marker (2026-12-11): a card
    # records only the line that holds its marker, never the other answers beside it.
    if len({found for _, found in marked}) > 1:
        own = [i for i, found in marked if found == marker]
        if own:
            text = lines[own[0]]
    else:
        # One answer beside dismissals or step clears: those lines are the server's, not words
        # of the answer (round 1 review, 2026-12-11).
        other = {i for i, found, lead in scanned if lead and found != marker}
        if other:
            text = "\n".join(line for i, line in enumerate(lines) if i not in other)
    words = text.replace(marker, "").strip()
    words = words.removeprefix(cards.answer_text(card, "")).strip()
    return words[: cards.ANSWER_MAX]


def answered_cards(
    waiting: Iterable[Mapping[str, Any]], marks: set[str]
) -> list[tuple[Mapping[str, Any], str]]:
    """``(card, marker)`` for each card of *waiting* that *marks* answer. A ``[card id]``
    names its card; a ``[vote tag]`` names the open vote cards with that tag, and a replaced one
    only when no open card holds the tag and no newer card has taken it (``tag_moved``)."""
    waiting = list(waiting)
    live = {
        (c["session_id"], c.get("tag")) for c in waiting if c.get("closed_reason") != "replaced"
    }
    found = []
    for card in waiting:
        marker = f"[card {card['id']}]"
        if marker not in marks:
            marker = f"[vote {card.get('tag')}]"
            if card["kind"] != "vote" or not card.get("tag") or marker not in marks:
                continue
            if card.get("tag_moved"):
                continue
            if card.get("closed_reason") == "replaced" and (
                (card["session_id"], card["tag"]) in live
            ):
                continue
        found.append((card, marker))
    return found
