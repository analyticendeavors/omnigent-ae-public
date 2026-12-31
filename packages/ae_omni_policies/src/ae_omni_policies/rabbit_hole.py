"""Rabbit hole: one question per chat when a task runs long.

A chat that has worked for hours or taken dozens of messages is often a task that should have
been split, parked or handed off. This policy counts the owner's messages in ``session_state``.
:mod:`ae_omni_policies.work_check` adds up the time the chat's own turns ran, reads the thresholds
of the enabled policy from the policy store at the end of a turn, and past either one files one
card. Propose, never lecture (decided 2026-09-23).

This policy never asks and never holds a message (decided 2026-12-17). Before, it measured the
hours since ``ae.started``, nights included, and held whatever message came next.

``hours: 0`` turns the check off, the owner's switch; ``turns: 0`` drops the message threshold and
keeps the time one. Not counted: a note the server posts to continue existing work
(:mod:`ae_omni_policies.continuation`), an answer to a question card, and the lines the card
buttons write. Sub-agents, the helpers a lead started and the master chat are neither counted nor
asked. Known gap: a line another agent posts into a lead chat counts as a message.

:data:`ACK_KEY` is the old answer, kept in the chats that gave one: they are never asked again.
"""

from __future__ import annotations

import logging

from omnigent.policies.schema import (
    PolicyCallable,
    PolicyEvent,
    PolicyResponse,
    request_user_text,
)

from ae_omni_policies import labels, master_chat, sessions
from ae_omni_policies.continuation import is_system_continuation
from ae_omni_policies.slot_cap import STORE_ERRORS

_logger = logging.getLogger(__name__)

TURNS_KEY = "_ae_turns"
ACK_KEY = "_ae_rabbit_ack"
DEFAULT_HOURS = 4
DEFAULT_TURNS = 60

#: What the card's "Hand off what is left" says to the chat, as the owner.
RABBIT_HANDOFF_TEXT = (
    "Hand off what is left to a new chat: write the handoff packet for the unfinished asks, "
    "then call hand_off."
)


def rabbit_hole(hours: float = DEFAULT_HOURS, turns: int = DEFAULT_TURNS) -> PolicyCallable:
    """Factory: ask once, with a card, when a chat is past *hours* of work or *turns* messages.

    :param hours: Hours the chat's own turns ran before the card; ``0`` disables the policy.
    :param turns: Messages before the card; ``0`` drops the message threshold.
    :returns: The policy callable. It answers ALLOW or nothing, never ASK or DENY.
    :raises ValueError: On a negative threshold.
    """
    if hours < 0 or turns < 0:
        raise ValueError(
            f"rabbit_hole thresholds must be at least 0, got hours={hours!r}, turns={turns!r}"
        )

    def evaluate(event: PolicyEvent) -> PolicyResponse | None:
        if event.get("type") != "request":
            return None
        context = event.get("context") or {}
        if hours == 0:
            return None
        if master_chat.is_master(
            context.get("conversation_id") or sessions.current_conversation_id()
        ):
            return None
        if labels.orch_parent(context.get("labels")) is not None:
            return None
        try:
            row = sessions.own_row(event=event)
        except STORE_ERRORS:
            # Counted all the same: the card is filed only after the chat is read again.
            _logger.warning("rabbit_hole could not read the store", exc_info=True)
            row = None
        if row is not None and not sessions.is_top_level(row):
            return None
        # Late: cards reaches modules that import this one.
        from ae_omni_policies.card_markers import is_card_act

        text = request_user_text(event.get("data"))
        if (
            is_system_continuation(text)
            or is_card_act(text)
            or text.strip() == RABBIT_HANDOFF_TEXT
        ):
            return None
        return {
            "result": "ALLOW",
            "state_updates": [{"key": TURNS_KEY, "action": "increment", "value": 1}],
        }

    return evaluate


__all__ = ["ACK_KEY", "RABBIT_HANDOFF_TEXT", "TURNS_KEY", "rabbit_hole"]
