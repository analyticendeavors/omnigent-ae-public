"""``POLICY_REGISTRY`` for the server's ``policy_modules`` scan.

Same shape as upstream's builtins (``omnigent/policies/builtins/cost.py``):
``GET /v1/policy-registry`` serves these entries, the UI can attach them to a
session with validated ``factory_params``, and the registry doubles as the
allowlist of handlers the server will import (``is_registered_handler``).
"""

from __future__ import annotations

from ae_omni_policies import labels

POLICY_REGISTRY: list[dict[str, object]] = [
    {
        "handler": "ae_omni_policies.slot_cap.slot_cap",
        "kind": "factory",
        "name": "AE Slot Cap",
        "description": (
            "The slot rule as a request-phase gate. A session's first prompt claims a "
            "slot (ae.status=working) while fewer than `limit` top-level sessions are working; "
            "past the limit the prompt is held for approval (mode warn) or dropped (mode block) "
            "with the working sessions named. A message starting with 'ride unparked' runs "
            "one more anyway and marks the session ae.overflow=1. Sessions waiting on an answer "
            "do not count, nor does a chat quiet for an hour (AE_SLOT_QUIET_MINUTES; 0 turns "
            "that off). In warn mode a session already blocked, in review or parked is never "
            "held again (AE_LIMIT_OPEN_CHATS=0 restores the count), and an answer to a question "
            "card the session asked in the last 48 hours always passes. A family (a session and "
            "the sessions it started through create_session) holds one slot between them."
        ),
        "params_schema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": (
                        "Working sessions allowed at once. Unset: AE_SLOT_LIMIT (default 3). "
                        "With several enabled caps, the lowest limit wins."
                    ),
                    "default": labels.SLOT_LIMIT,
                    "minimum": 1,
                },
                "mode": {
                    "type": "string",
                    "enum": ["warn", "block"],
                    "description": (
                        "warn holds the prompt for approval (ASK); block drops it (DENY)."
                    ),
                    "default": "warn",
                },
                "family_children": {
                    "type": "integer",
                    "description": (
                        "Busy children per lead, the lead not counted. Default 3. 0 lifts only "
                        "this cap; another cap's lowest nonzero value still applies."
                    ),
                    "default": 3,
                    "minimum": 0,
                },
                "helpers_count": {
                    "type": "boolean",
                    "description": (
                        "Off (default): helpers never hold a slot. On: each working helper does. "
                        "Of several caps, the lowest limit sets this (a tie goes to the cap "
                        "that counts helpers). family_children still applies."
                    ),
                    "default": False,
                },
                "lot_url": {
                    "type": "string",
                    "description": (
                        "Optional link to the Parking Lot page, appended to the reason text."
                    ),
                },
            },
        },
    },
    {
        "handler": "ae_omni_policies.hurry.hurry_modes",
        "kind": "callable",
        "name": "AE Hurry Modes",
        "description": (
            "Session-scoped triage modes from the branch-discipline rules: a message that is "
            "exactly 'triage off' or 'triage capture' sets ae.triage, 'triage on' clears it. "
            "Always allows; other messages are untouched."
        ),
    },
    {
        "handler": "ae_omni_policies.voice.voice_style",
        "kind": "callable",
        "name": "AE Voice Mode",
        "description": (
            "While a chat's ae.voice label is 'on', each message you send carries one extra "
            "line asking for a short, plain, spoken-style reply. Off by default."
        ),
    },
    {
        "handler": "ae_omni_policies.card_note.open_card_note",
        "kind": "callable",
        "name": "AE Open Card Note",
        "description": (
            "While a chat has open question cards, a message you type that carries no card marker "
            "also tells the chat which cards are open, so it closes the one you answered. Always "
            "allows; it closes nothing itself."
        ),
    },
    {
        "handler": "ae_omni_policies.deploy_wrapup.wrapup_note",
        "kind": "callable",
        "name": "AE Deploy Wrap-up Call",
        "description": (
            "While a release waits to deploy, a working claude-native or codex-native session "
            "gets one note on its next tool result per turn: a restart is coming at about "
            "HH:MM, finish the step, save notes and end the turn. Always allows; other "
            "harnesses are untouched."
        ),
    },
    {
        "handler": "ae_omni_policies.spawn_watch.spawn_watch",
        "kind": "factory",
        "name": "AE Spawn Watch",
        "description": (
            "Warn only, never blocks. A native lead gets a note on the result of a helper start "
            "when it started more than `per_hour` helpers in a rolling hour (once per hour), or "
            "started a helper on Opus where its preset runs that role on a smaller model (once "
            "per role per hour). Two more notes keep fix rounds on the helper that has the "
            "context: a fresh fix start for a PR whose builder or reviewer this lead already "
            "used in the last 6 hours, and a builder fix round past `fix_rounds` on one PR "
            "(each once per PR per 24 hours; 0 turns both off). A note for a foreground helper "
            "arrives with its result. Every start is logged without its text."
        ),
        "params_schema": {
            "type": "object",
            "properties": {
                "per_hour": {
                    "type": "integer",
                    "description": (
                        "Helper starts per lead in a rolling hour before the note. 15 by "
                        "default; 0 turns this note off."
                    ),
                    "default": 15,
                    "minimum": 0,
                },
                "opus_check": {
                    "type": "boolean",
                    "description": (
                        "On (default): note an Opus helper where the lead's preset runs that "
                        "role on a smaller model. Off: no model note."
                    ),
                    "default": True,
                },
                "fix_rounds": {
                    "type": "integer",
                    "description": (
                        "Fix rounds per PR before the round cap note, and the switch for the "
                        "fix round note. 2 by default; 0 turns both notes off."
                    ),
                    "default": 2,
                    "minimum": 0,
                },
            },
        },
    },
    {
        # Retired 2026-11-19. Hidden from the page, but registered so a stored row that still
        # names this handler can be edited: the default-policy routes refuse any handler that is
        # not in the registry. The handler abstains on every event.
        "handler": "ae_omni_policies.decision_nudge.nudge",
        "kind": "callable",
        "name": "AE Decision-1 Nudges (retired)",
        "description": "Retired. Does nothing; delete this policy.",
        "internal_only": True,
    },
    {
        "handler": "ae_omni_policies.fork_suspect.fork_suspect",
        "kind": "factory",
        "name": "AE Fork Suspect",
        "description": (
            "Asks the server's policy model (the llm: block) whether a user message starts a "
            "second deliverable and, on yes, allows with ae.fork_suspect=<hash> for a chip. "
            "Never gates. Abstains with no llm: block, on short messages, while ae.triage is "
            "set, and while a gate is open. Verdicts are cached per message in session state."
        ),
        "params_schema": {
            "type": "object",
            "properties": {
                "min_chars": {
                    "type": "integer",
                    "description": "Messages shorter than this are never classified.",
                    "default": 40,
                    "minimum": 0,
                },
                "annotate_prompt": {
                    "type": "boolean",
                    "description": (
                        "On a yes, append one line to the user text telling the agent to "
                        "gate it if it is a fork. Off by default."
                    ),
                    "default": False,
                },
            },
        },
    },
    {
        "handler": "ae_omni_policies.rabbit_hole.rabbit_hole",
        "kind": "factory",
        "name": "AE Rabbit Hole",
        "description": (
            "One card per chat, at the end of a turn, once its own turns have run `hours` or it "
            "has taken `turns` messages: keep going, park it, or hand off what is left. Never "
            "holds a message. Helpers and the master chat are never asked. hours: 0 disables it."
        ),
        "params_schema": {
            "type": "object",
            "properties": {
                "hours": {
                    "type": "number",
                    "description": "Hours the chat's own turns ran before the card; 0 disables.",
                    "default": 4,
                    "minimum": 0,
                },
                "turns": {
                    "type": "integer",
                    "description": "Prompts before the ask; 0 drops the turn threshold.",
                    "default": 60,
                    "minimum": 0,
                },
            },
        },
    },
    {
        "handler": "ae_omni_policies.popup_reading.popup_needs_reading",
        "kind": "factory",
        "name": "AE Pop-up Needs Reading",
        "description": (
            "Denies a Claude pop-up question (AskUserQuestion) when none of its questions "
            "carries anything to read above its 'Question:' line, and tells the model how to "
            "write it. Checks only the pop-up's own text. Off until added on Settings > "
            "Global Policies."
        ),
        "params_schema": {"type": "object", "properties": {}},
    },
    {
        "handler": "ae_omni_policies.observer.observe",
        "kind": "callable",
        "name": "AE Observer Fallback",
        "description": (
            "Only for an upstream without patch P3 (the item-observers registry): at each "
            "prompt, scans the session's newest items for the branch-discipline tokens "
            "(FORK:, Absorbed:, UNFILED, THREAD:/NEXT:) and writes the ae.gate, ae.fork, "
            "ae.absorbed, ae.unfiled and ae.next labels the registered observer would have. "
            "Abstains when the patch is present."
        ),
    },
]

__all__ = ["POLICY_REGISTRY"]
