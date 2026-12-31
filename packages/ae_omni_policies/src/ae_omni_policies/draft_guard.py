"""The Draft reply chat's tool gate (2026-12-11): ``community-drafter`` may call three tools.

``agents/community-drafter/agent.yaml`` names :func:`gate` as its one function policy. The
server evaluates it on every tool call with the chat's labels, and the policy engine stops at
the first DENY, so no other policy can turn a refusal here into an allow. First match wins:

1. Not a tool call: allow (not this policy's phase).
2. Labels present but ``ae.attention_action`` is not ``draft``: deny.
3. ``ae__draft_thread`` or ``ae__draft_ready`` with no arguments: allow.
4. ``ae__draft_post`` with only ``text``, a string of 1 to 4,000 characters: allow (the route
   checks the text again, and the owner's click on the ticket is the approval).
5. One of the three with other arguments: deny.
6. Anything else: deny.

A handler that raises is a deny (the engine's behaviour). Empty labels mean an evaluation with
no context, which no production caller makes; rules 3 and 4 still allow then, because every
draft route checks the label itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: The longest ``draft_post`` text (``community_draft.TEXT_MAX``, kept here so the gate imports
#: nothing that touches the server).
TEXT_MAX = 4000
NO_ARGS = frozenset({"ae__draft_thread", "ae__draft_ready"})
POST = "ae__draft_post"
ONLY_DRAFT = "This agent runs only as a Draft reply chat."
BAD_ARGS = (
    "draft_thread and draft_ready take no arguments; draft_post takes only text, 1 to 4,000 "
    "characters."
)
ONLY_THREE = "This chat may only call draft_thread, draft_ready and draft_post."


def _deny(reason: str) -> dict[str, Any]:
    return {"result": "DENY", "reason": reason}


def gate(event: Mapping[str, Any], config: Any = None) -> dict[str, Any] | None:  # noqa: ARG001
    """The decision table in the module docstring; default deny.

    Upstream's translator drops ``on: tool_call`` from a function policy, so this is called for
    every phase. A phase other than ``tool_call`` returns ``None`` (upstream reads that as
    ALLOW) and is never denied here, or the chat could not run at all.
    """
    if event.get("type") != "tool_call":
        return None
    context = event.get("context")
    labels = context.get("labels") if isinstance(context, Mapping) else None
    if labels and (
        not isinstance(labels, Mapping) or labels.get("ae.attention_action") != "draft"
    ):
        return _deny(ONLY_DRAFT)
    data = event.get("data")
    name = data.get("name") if isinstance(data, Mapping) else None
    arguments = data.get("arguments") if isinstance(data, Mapping) else None
    if name in NO_ARGS:
        if isinstance(arguments, Mapping) and not arguments:
            return {"result": "ALLOW"}
        return _deny(BAD_ARGS)
    if name == POST:
        text = arguments.get("text") if isinstance(arguments, Mapping) else None
        if (
            isinstance(arguments, Mapping)
            and set(arguments) == {"text"}
            and isinstance(text, str)
            and 1 <= len(text) <= TEXT_MAX
        ):
            return {"result": "ALLOW"}
        return _deny(BAD_ARGS)
    return _deny(ONLY_THREE)
