"""The GitHub issues Review chat's tool gate (2026-12-12): ``issues-reviewer`` may call four
tools (``review_propose`` added 2026-12-18).

``agents/issues-reviewer/agent.yaml`` names :func:`gate` as its one function policy. The server
evaluates it on every tool call with the chat's labels, and the policy engine stops at the
first DENY. First match wins:

1. Not a tool call: allow (not this policy's phase).
2. Labels present but ``ae.attention_action`` is not ``issues-review``: deny.
3. ``ae__review_items`` or ``ae__review_ready`` with no arguments: allow.
4. ``ae__review_issue`` with only ``k``, an integer from 1 to 20: allow (the route checks it
   against the chat's own item count).
5. ``ae__review_propose`` with exactly ``k`` (1 to 20) and ``pick`` (1 to 9), both integers:
   allow (the route checks both against the options the server recorded for the chat).
6. One of the four with other arguments: deny.
7. Anything else: deny.

A handler that raises is a deny (the engine's behaviour). Empty labels mean an evaluation with
no context, which no production caller makes; every review route checks the chat itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: The most items one reviewer chat holds (``labels.BATCH_MAX``, kept here so the gate imports
#: nothing that touches the server).
ITEMS_MAX = 20
ACTION = "issues-review"
NO_ARGS = frozenset({"ae__review_items", "ae__review_ready"})
READ = "ae__review_issue"
PROPOSE = "ae__review_propose"
#: The most options one item offers (``review_act.PICKS_MAX``, kept here for the same reason).
PICKS_MAX = 9
ONLY_REVIEW = "This agent runs only as a GitHub issues Review chat."
BAD_ARGS = (
    "review_items and review_ready take no arguments; review_issue takes only k, an item "
    "number from review_items; review_propose takes only k and pick, an item's number and "
    "one of its action numbers from review_items."
)
ONLY_FOUR = "This chat may only call review_items, review_issue, review_propose and review_ready."


def _deny(reason: str) -> dict[str, Any]:
    return {"result": "DENY", "reason": reason}


def _number(value: Any, top: int) -> bool:
    """An integer from 1 to *top*, never a bool."""
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= top


def gate(event: Mapping[str, Any], config: Any = None) -> dict[str, Any] | None:  # noqa: ARG001
    """The decision table in the module docstring; default deny.

    Upstream's translator drops ``on: tool_call`` from a function policy, so this is called for
    every phase; a phase other than ``tool_call`` returns ``None`` (upstream reads that as
    ALLOW), or the chat could not run at all.
    """
    if event.get("type") != "tool_call":
        return None
    context = event.get("context")
    labels = context.get("labels") if isinstance(context, Mapping) else None
    if labels and (not isinstance(labels, Mapping) or labels.get("ae.attention_action") != ACTION):
        return _deny(ONLY_REVIEW)
    data = event.get("data")
    name = data.get("name") if isinstance(data, Mapping) else None
    arguments = data.get("arguments") if isinstance(data, Mapping) else None
    if name in NO_ARGS:
        if isinstance(arguments, Mapping) and not arguments:
            return {"result": "ALLOW"}
        return _deny(BAD_ARGS)
    if name == READ:
        if (
            isinstance(arguments, Mapping)
            and set(arguments) == {"k"}
            and _number(arguments.get("k"), ITEMS_MAX)
        ):
            return {"result": "ALLOW"}
        return _deny(BAD_ARGS)
    if name == PROPOSE:
        if (
            isinstance(arguments, Mapping)
            and set(arguments) == {"k", "pick"}
            and _number(arguments.get("k"), ITEMS_MAX)
            and _number(arguments.get("pick"), PICKS_MAX)
        ):
            return {"result": "ALLOW"}
        return _deny(BAD_ARGS)
    return _deny(ONLY_FOUR)
