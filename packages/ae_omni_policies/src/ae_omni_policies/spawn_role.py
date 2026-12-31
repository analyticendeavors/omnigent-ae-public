"""Resolve a ``create_session`` role to a model, effort and harness (2026-10-24).

The lead passes ``role`` instead of restating "Sonnet builds" in every prompt. The
role's setting in the parent's preset decides (``role_prefs.py`` documents the
shapes): ``fixed`` gives its model and effort, ``session`` the parent's own,
``auto`` and a lead-picks preset leave both unset, ``multi`` (reviewer) uses slot 1
(or, when the request asks for ``harness="codex"``, the slot run by Codex, 2026-10-24),
and a slot run by Codex switches the harness to ``codex``. A slot run by any other agent
(2026-11-30) names that ``agent``, and ``agent`` in the request picks the reviewer slot it
runs. Explicit values in the request always win; that merge is :func:`resolve`'s last step.

The preset comes from ``omnigent.inner.ae_roles.resolve_roles`` (same server
process), so a session's own ``ae.team`` choice counts. With no parent session the
owner's default preset applies. A standalone chat (a handoff the lead opens for the owner,
2026-10-25) is no one's helper: its role comes from the preset it opens on, and the
opener only lends its own model and effort to a ``session`` role.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from omnigent.runtime import get_agent_cache, get_agent_store, get_conversation_store

from ae_omni_policies import role_prefs

_logger = logging.getLogger(__name__)
# Which native wrapper runs a session (the router's ``_WRAPPER_LABEL``).
_WRAPPER_LABEL = "omnigent.wrapper"
#: :func:`_harness_of` for a session that runs neither Claude nor Codex.
OTHER_HARNESS = "other"
#: :func:`_harness_of` when it cannot tell which agent runs a session.
UNKNOWN_HARNESS = "unknown"
_CLAUDE_AGENT_NAME = "claude-native-ui"
# Only for an agent row with no harness (its bundle cannot be loaded, which leaves
# ``GET /v1/agents`` without one too): the built-in Claude agent and this repository's own
# (``agents/``) are still known by name.
_CLAUDE_AGENTS = frozenset(
    {_CLAUDE_AGENT_NAME, "orchestrator", "preset-reviewer", "shutdown", "steward"}
)
_CODEX_AGENTS = frozenset({role_prefs.CODEX_AGENT_NAME, "reviewer-codex"})


@dataclass
class Spawn:
    """What a new session runs on: unset fields leave the harness default."""

    model: str | None = None
    effort: str | None = None
    harness: str = "claude"
    # A registered agent other than Claude and Codex; ``harness`` then means nothing.
    agent: str | None = None
    preset: str = role_prefs.DEFAULT_PRESET


class UnknownPreset(ValueError):
    """The request named a preset the owner does not have."""


def _prefs(user: str) -> tuple[str, list[dict[str, Any]]]:
    state = role_prefs.store().get(user).model_dump()
    return str(state["default_preset"]), [p for p in state["presets"] if isinstance(p, dict)]


def _effective(parent: Any | None, user: str) -> dict[str, Any]:
    """``{"preset": {...}}`` or a lead-picks shape for the parent, else the owner's default."""
    if parent is not None:
        from omnigent.inner import ae_roles

        try:
            return ae_roles.resolve_roles(parent, get_conversation_store())
        except Exception:  # noqa: BLE001 (an unreadable preset must not block a start)
            _logger.warning("spawn role: could not resolve the parent's preset", exc_info=True)
    default_id, presets = _prefs(user)
    chosen = next((p for p in presets if p.get("id") == default_id), presets[0])
    return {"preset": chosen}


def _slot_values(
    setting: dict[str, Any],
) -> tuple[str | None, str | None, str | None, str | None]:
    """``(model, effort, harness, agent)`` a fixed or agent slot asks for.

    Another agent's model and effort pass through as stored. A slot that stores only an
    agent id (no registered name) cannot be started by name, so it asks for nothing.
    """
    mode = setting.get("mode")
    if mode == "fixed":
        return setting.get("model"), setting.get("effort"), None, None
    if mode == "agent":
        name = setting.get("agent_name")
        harness = agent = None
        if name == role_prefs.CODEX_AGENT_NAME or setting.get("agent") == (
            role_prefs.CODEX_AGENT_ID
        ):
            harness = "codex"
        elif name == _CLAUDE_AGENT_NAME:
            harness = "claude"
        elif name:
            agent = str(name)
        else:
            return None, None, None, None
        return setting.get("model"), setting.get("effort"), harness, agent
    return None, None, None, None


def _is_codex_slot(slot: Any) -> bool:
    return isinstance(slot, dict) and _slot_values(slot)[2] == "codex"


def _runs_agent(slot: Any, agent: str) -> bool:
    return isinstance(slot, dict) and _slot_values(slot)[3] == agent


def _spec_harness(agent: Any) -> str | None:
    """The agent's harness as ``GET /v1/agents`` derives it, ``None`` if it cannot load."""
    try:
        loaded = get_agent_cache().load(
            agent.id, agent.bundle_location, expand_env=agent.operator_authored
        )
        return str(loaded.spec.executor.harness_kind)
    except Exception:  # noqa: BLE001 (a broken bundle falls back to the agent's name)
        _logger.warning("spawn role: could not load agent %s", agent.id, exc_info=True)
        return None


def wrapper_harness(wrapper: str) -> str:
    """``claude``, ``codex`` or :data:`OTHER_HARNESS` for a native wrapper label."""
    if wrapper.startswith(role_prefs.CODEX_AGENT_NAME):
        return "codex"
    return "claude" if wrapper.startswith("claude-code-native-ui") else OTHER_HARNESS


def declared_harness(harness: str | None, name: str | None) -> str:
    """:func:`_harness_of`'s answer for an agent with no wrapper label, from its *harness*."""
    if harness:
        # ``native-claude`` and ``native-codex`` are older spellings of the native ones.
        harness = harness.removeprefix("native-")
        return next((own for own in ("claude", "codex") if harness.startswith(own)), OTHER_HARNESS)
    if name in _CODEX_AGENTS:
        return "codex"
    return "claude" if name in _CLAUDE_AGENTS else UNKNOWN_HARNESS


def _harness_of(conv: Any) -> str:
    """``claude``, ``codex``, :data:`OTHER_HARNESS` or :data:`UNKNOWN_HARNESS` for *conv*.

    The wrapper label decides. Without one (an SDK agent, or a bare child) the agent's
    harness does. A session with no agent counts as ``claude``; an agent that cannot be
    read, or no longer exists, is unknown.
    """
    wrapper = (getattr(conv, "labels", None) or {}).get(_WRAPPER_LABEL)
    if wrapper:
        return wrapper_harness(wrapper)
    agent_id = getattr(conv, "agent_id", None)
    if not agent_id:
        return "claude"
    if agent_id == role_prefs.CODEX_AGENT_ID:
        return "codex"
    try:
        found = get_agent_store().get(agent_id)
    except Exception:  # noqa: BLE001 (cannot tell which agent runs the session)
        _logger.warning("spawn role: could not read agent %s", agent_id, exc_info=True)
        return UNKNOWN_HARNESS
    if found is None:
        return UNKNOWN_HARNESS
    return declared_harness(_spec_harness(found), found.name)


def _fill_personas(effective: dict[str, Any], owner: str) -> dict[str, Any]:
    """*effective* with each reviewer slot's missing model and effort taken from its persona.

    A slot that names a persona may leave the model and effort out (2026-11-01); the persona
    then supplies them. A persona that no longer exists leaves the slot as it is.
    """
    preset = effective.get("preset")
    setting = (
        ((preset or {}).get("roles") or {}).get("reviewer") if isinstance(preset, dict) else None
    )
    if not isinstance(setting, dict) or setting.get("mode") != "multi":
        return effective
    slots = setting.get("reviewers") or []
    if not any(isinstance(s, dict) and s.get("persona") for s in slots):
        return effective
    try:
        state = role_prefs.store().get(owner)
    except Exception:  # noqa: BLE001 (an unreadable store leaves the slots as saved)
        return effective

    def fill(slot: Any) -> Any:
        if not isinstance(slot, dict) or not slot.get("persona"):
            return slot
        found = role_prefs.find_persona(state, str(slot["persona"]))
        if found is None or slot.get("mode") != "fixed":
            return slot
        model = slot.get("model") or found.model
        if not model:
            # The lead notice reads this slot as a plain reviewer on the lead's pick; so does
            # the spawn (review fix, patch 0278).
            return {"mode": "auto", "persona": slot["persona"]}
        # A missing effort is medium, as the lead notice says (review fix, patch 0278).
        return {**slot, "model": model, "effort": slot.get("effort") or found.effort or "medium"}

    filled = {**setting, "reviewers": [fill(s) for s in slots]}
    roles = {**preset["roles"], "reviewer": filled}
    return {**effective, "preset": {**preset, "roles": roles}}


def _from_role(
    role: str,
    effective: dict[str, Any],
    parent: Any | None,
    harness: str | None = None,
    agent: str | None = None,
) -> Spawn:
    preset = effective.get("preset")
    out = Spawn()
    if not isinstance(preset, dict):
        return out
    setting = (preset.get("roles") or {}).get(role)
    if not isinstance(setting, dict):
        return out
    if setting.get("mode") == "multi":
        slots = setting.get("reviewers") or []
        pick = slots[0] if slots else None
        if harness == "codex":
            # A lead that asks for a Codex reviewer gets the slot Codex runs, not slot 1.
            pick = next((slot for slot in slots if _is_codex_slot(slot)), pick)
        elif agent:
            pick = next((slot for slot in slots if _runs_agent(slot, agent)), pick)
        setting = pick if isinstance(pick, dict) else {}
    if setting.get("mode") == "session":
        # The parent's harness comes along, or a Codex parent's model lands on Claude. Another
        # agent's model means nothing to a Claude child, so that parent lends nothing, and
        # neither does one whose agent is unknown.
        if parent is not None and (own := _harness_of(parent)) in ("claude", "codex"):
            out.model = getattr(parent, "model_override", None)
            out.effort = getattr(parent, "reasoning_effort", None)
            out.harness = own
        return out
    out.model, out.effort, harness, out.agent = _slot_values(setting)
    out.harness = harness or "claude"
    return out


def resolve(
    *,
    parent: Any | None,
    user: str | None,
    role: str | None,
    model: str | None,
    effort: str | None,
    preset: str | None,
    harness: str | None = None,
    standalone: bool = False,
    agent: str | None = None,
) -> Spawn:
    """The model, effort, harness, agent and preset id for a new session.

    :param parent: The lead's conversation, or ``None``.
    :param user: The caller, ``local`` when there is none.
    :param harness: The harness the request named, ``None`` when it left it out. One that
        differs from what the role's slot implies drops the role's model and effort,
        which belong to the other harness; explicit ``model`` and ``effort`` still apply.
    :param agent: Another agent the request named, ``None`` when it named none. One that
        differs from the role's slot drops the slot's model and effort the same way.
    :param standalone: Take the role from *preset* (else the owner's default) instead of
        from *parent*'s preset; *parent* is then the opener, read only for a ``session``
        role.
    :raises UnknownPreset: When *preset* is not one of the owner's presets.
    """
    owner = user or "local"
    default_id, presets = _prefs(owner)
    if preset:
        validate_preset(preset, presets)
    if standalone:
        wanted = preset or default_id
        chosen = next((p for p in presets if p.get("id") == wanted), None)
        if chosen is None and not preset and presets:
            chosen = presets[0]
        # lead-picks names no preset: the role then leaves model and effort unset.
        effective = {"preset": chosen} if chosen is not None else {}
    else:
        effective = _effective(parent, owner)
    effective = _fill_personas(effective, owner)
    out = _from_role(role, effective, parent, harness, agent) if role else Spawn()
    if agent:
        if out.agent != agent:
            out.model = out.effort = None
            out.harness, out.agent = "claude", agent
    elif harness and (out.agent or harness != out.harness):
        out.model = out.effort = out.agent = None
    out.harness = harness or out.harness
    if model:
        out.model = model
    if effort:
        out.effort = effort
    # The preset the child really runs under: the one asked for, else the owner's default
    # (its ae.team label is only written when a preset is asked for).
    out.preset = preset or default_id
    return out


def validate_preset(preset: str, presets: list[dict[str, Any]]) -> None:
    """Raise :class:`UnknownPreset` unless *preset* is in *presets* or is ``lead-picks``."""
    if preset != role_prefs.LEAD_PICKS and preset not in {p.get("id") for p in presets}:
        raise UnknownPreset(
            f"preset {preset!r} is not one of your presets; pick an id from Settings > Roles"
        )


def check_preset(user: str | None, preset: str) -> None:
    """:func:`validate_preset` against *user*'s saved presets (the starters when none)."""
    validate_preset(preset, _prefs(user or "local")[1])


def team_label(preset: str) -> str:
    """The ``ae.team`` label that opens a session on *preset* (shape: ``aeTeam.ts``)."""
    return json.dumps(
        {"version": 1, "mode": "auto", "members": [], "roles": {"preset": preset}},
        separators=(",", ":"),
    )
