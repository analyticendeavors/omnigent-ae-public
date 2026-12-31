"""Each user's role presets: which model and effort every role gets, kept on the server.

The owner asked on 2026-10-23 (role routing) to stop restating "Opus plans,
Sonnet builds, Haiku polls" in every prompt and pick it once instead. A preset
names a model and effort for each role (lead, planner, reviewer, builder,
helper) plus three rules about changing models mid-task. Settings > Roles edits
the list; the lead notice (upstream ``omnigent/inner/ae_roles.py``) reads it on
every turn and tells the lead which model to give each helper it starts.

Seven starters (:data:`STARTERS`; the first four are pinned) are owned here. A user who
never saved reads as revision 0 with the starters and ``balanced`` as the default; "Restore
starters" in the web client appends any missing starter and saves.

Each preset also carries a Helpers rule (``rules.helpers``, added 2026-10-23
when the composer's Auto / Solo / Team button folded into presets): ``any``
lets the lead bring in other agents and sessions, ``own`` keeps work with the
lead and its native subagents (what Solo used to mean). It defaults to ``any``
so presets saved before it stay valid. The Solo starter came with it; a user
who saved before it existed gets it once, appended on read, and the starters a
user has been offered are kept in ``starters_seen`` (absent means the three
original ones) so deleting a starter does not bring it back.

Reviewers (2026-10-24, multiple reviewers per preset): ``roles.reviewer`` is
either one role setting, as before (read as one reviewer), or
``{"mode": "multi", "reviewers": [slot, ...]}`` with 1 to 3 slots. A slot is a
Claude model and effort (``fixed``, run as a native subagent), ``auto`` (slot 1
only, so a second opinion never lands on the lead's own pick), or another agent:
``{"mode": "agent", "agent": "<agent id>", "agent_name": "codex-native-ui" or None,
"name": "Codex", "model": id or None, "effort": effort or None}`` (``agent_name`` is how
readers find the live id when an install seeded the agent under a different one; the
agent runs as a fresh child session each review; ``None`` means the agent's default).
Clients write the single shape for one Claude reviewer. Two rules go with it, both with
defaults so older presets stay valid:
``review_merge`` (``merged``: one merged verdict, or ``separate``: each list,
then the verdict) and ``reviewer_unavailable`` (``run_rest``: skip it and say
so, or ``ask``); both are left out of the stored JSON when they hold the default.
Balanced and YOLO ship with Codex as Reviewer 2; a user who
already saved keeps the presets they saved and gets the new starters only
through "Restore starters".

Reviewer personas (2026-11-01, ``personas.py``): a reviewer slot may name a persona by id
(``"persona": "security"``), a purpose, instructions and a ``when`` of ``always`` or ``risky``.
Five are built in (read in ``GET /roles`` as ``builtin_personas``) and the user's own sit in
the optional ``personas`` list (at most 20, left out of the stored JSON until set, kept when a
``PUT`` leaves it out). The slot's model and effort override the persona's, and a Claude slot
with a persona may leave them out. Reviewer 1 cannot use a persona that runs only when risky.
Every starter ends with the ``security`` persona; a user who already saved keeps the
presets they saved.

Same storage rules as ``sidebar_prefs.py``: one revision per user so two
devices that edit at once get a conflict instead of a silent overwrite. The file
shape is ``{"version": 1, "users": {"<user>": {"revision": n, "updated_at":
"<iso utc>", "default_preset": id, "apply_start_on": bool, "presets": [...],
"starters_seen": [id, ...], "insights": {"enabled", "weeks", "scope", "show"}}}}``
(``insights``, added 2026-10-24, is optional and left out until set; ``preset_runs`` reads it).
The Family cost card's settings (2026-10-29) sit beside it, top level and left out until set:
``family_cost_unit`` (``tokens`` or ``dollars``), ``runaway_family_tokens`` and
``runaway_family_usd`` and ``family_flag_on`` (``tokens``, ``dollars`` or ``either``, 2026-11-23).
Where it lives: :data:`STATE_FILE_ENV` when set; else ``/data/ae-roles.json``
when ``/data`` is a directory; else memory only.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictBool,
    StrictFloat,
    StrictInt,
    ValidationError,
    field_validator,
    model_serializer,
    model_validator,
)

from ae_omni_policies import personas as persona_defs

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_ROLES_STATE_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-roles.json"
MAX_PRESETS = 30
#: Lead handoff threshold (2026-10-29): the default, and the largest value a user may save.
DEFAULT_HANDOFF_TOKENS = 300_000
MAX_HANDOFF_TOKENS = 5_000_000
#: Family cost card (2026-10-29): the unit it leads with, and the largest runaway amounts saved.
MAX_RUNAWAY_TOKENS = 1_000_000_000
MAX_RUNAWAY_USD = 100_000
DEFAULT_RUNAWAY_TOKENS = 50_000_000
DEFAULT_RUNAWAY_USD = 25.0
CODE_NOT_SAVED = "roles_not_saved"
DEFAULT_PRESET = "balanced"
SOLO_PRESET = "solo"
# The starters every user had before ``starters_seen`` existed (2026-10-23).
ORIGINAL_STARTERS: tuple[str, ...] = ("save-tokens", "balanced", "yolo")
# The starters that came with pins (2026-10-24). Offering any of them once ends the
# pin migration in :func:`with_new_starters`, even if the rest wait for room.
PIN_ERA_STARTERS: tuple[str, ...] = ("think-it-through", "deep-debug", "quick-fix")
# Reserved for the per-session override: the lead chooses among the user's presets.
LEAD_PICKS = "lead-picks"

ROLES: tuple[str, ...] = ("lead", "planner", "reviewer", "builder", "helper")
Effort = Literal["low", "medium", "high", "xhigh", "max"]
# An agent reviewer slot also takes "ultra", which some Codex models offer above max.
# Claude rows and fixed slots stay on Effort.
AgentEffort = Literal["low", "medium", "high", "xhigh", "max", "ultra"]
Color = Literal["green", "teal", "blue", "violet", "amber", "red", "pink", "slate"]

# Catalog ids as the claude-native harness reports them (checked 2026-10-23
# against ~/.omnigent/cache/model-catalogs/claude-native-*.json on the box; Fable moved to
# 5.2 on 2026-11-10, which the subscription answers although Claude Code 2.1.322's catalog
# still lists 5.1).
OPUS = "claude-opus-5-5"
SONNET = "claude-sonnet-5-5"
HAIKU = "claude-haiku-5-5"
FABLE = "claude-fable-5-2"


def current_ids() -> dict[str, str]:
    """The current id per tier alias: each tier's newest served model, else the constant.

    The lead notice names a row by its tier alias (``opus``) only when the row is on this id
    (2026-12-22). With the constants alone, a row Update moved to Opus 5.6, or a built-in
    persona that follows its family, read as the full id, although a native subagent takes
    the alias. See :func:`personas.newest_served`.
    """
    tiers = (("fable", FABLE), ("opus", OPUS), ("sonnet", SONNET), ("haiku", HAIKU))
    return {alias: persona_defs.newest_served(model) or model for alias, model in tiers}


# Free text reaches the lead's prompt, one line per preset: no control characters.
_NO_CONTROL = r"^[^\x00-\x1f\x7f-\x9f\u2028\u2029]*$"
# Catalog ids seen so far: "claude-opus-5-5", "gpt-5.6-sol", "anthropic/claude-sonnet-5",
# "system.ai.claude-fable-5-1", "claude-fable-5-1[1m]".
_MODEL_ID = r"^[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,127}$"


MAX_REVIEWERS = 3
# The id GET /v1/agents reports: a bare 32-char hex for built-ins, other forms elsewhere.
_AGENT_ID = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"
# Codex's built-in agent id (sha256 of "builtin:codex-native-ui", first 32 hex digits;
# omnigent.db.utils.builtin_agent_id).
CODEX_AGENT_ID = "16a06503889b0c3034496821afd41b9e"
CODEX_NAME = "Codex"
# The built-in agent's registered name. An install seeded before the id scheme keeps a random
# id for this row, so slots also carry the name and the server and web resolve the live id by it.
CODEX_AGENT_NAME = "codex-native-ui"
_AGENT_NAME = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AutoRole(_Strict):
    """The lead picks the model for this role."""

    mode: Literal["auto"]


class SessionRole(_Strict):
    """Lead only: the session's own model and effort."""

    mode: Literal["session"]


class FixedRole(_Strict):
    """A fixed catalog model and effort."""

    mode: Literal["fixed"]
    model: str = Field(pattern=_MODEL_ID)
    effort: Effort


RoleSetting = Annotated[AutoRole | SessionRole | FixedRole, Field(discriminator="mode")]


class FixedReviewer(_Strict):
    """A Claude reviewer slot (a native subagent): a model and effort, or a persona's.

    ``persona`` (2026-11-01) names a reviewer persona (``personas.py``); the slot's own model
    and effort override the persona's, and a slot with a persona may leave them out. Without a
    persona both are required, as before. A slot with no persona serializes as it always did.
    """

    mode: Literal["fixed"]
    model: str | None = Field(default=None, pattern=_MODEL_ID)
    effort: Effort | None = None
    persona: str | None = Field(default=None, pattern=persona_defs.ID_PATTERN)

    @model_validator(mode="after")
    def _model_unless_persona(self) -> FixedReviewer:
        if self.persona is None and (self.model is None or self.effort is None):
            raise ValueError("a reviewer needs a model and an effort, or a persona")
        return self

    @model_serializer(mode="wrap")
    def _serialize_slot(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        return {
            k: v
            for k, v in data.items()
            if not (v is None and k in ("persona", "model", "effort"))
        }


class AgentReviewer(_Strict):
    """A reviewer slot run by another agent (Codex and so on) as a fresh child session."""

    mode: Literal["agent"]
    agent: str = Field(pattern=_AGENT_ID)
    # The agent's display name, as the team picker shows it; the lead notice names it.
    name: str = Field(min_length=1, max_length=40, pattern=_NO_CONTROL)
    # The agent's registered name ("codex-native-ui"), stable where the id is not: readers
    # resolve the live id by it when set. None for a slot that only knows an id.
    agent_name: str | None = Field(default=None, pattern=_AGENT_NAME)
    # None: the agent's default model or effort.
    model: str | None = Field(default=None, pattern=_MODEL_ID)
    effort: AgentEffort | None = None
    # A reviewer persona (2026-11-01, ``personas.py``); the slot's model and effort override it.
    persona: str | None = Field(default=None, pattern=persona_defs.ID_PATTERN)

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if data.get("persona") is None:
            data.pop("persona", None)
        return data

    @model_validator(mode="after")
    def _named(self) -> AgentReviewer:
        if not self.name.strip():
            raise ValueError("a reviewer agent's name cannot be blank")
        return self


ReviewerSlot = Annotated[AutoRole | FixedReviewer | AgentReviewer, Field(discriminator="mode")]

# Planner, builder and helper take the same picker as a reviewer (2026-10-26): Auto, a Claude
# model, the session's, or any registered agent run as a child session. Other agents were
# refused until ``create_session`` could start them (2026-11-30); it now gives them the slot
# cap, ``ae.orch`` and ``ae.role``, so they are family members like a Claude or Codex child.
WorkerSetting = Annotated[
    AutoRole | SessionRole | FixedRole | AgentReviewer, Field(discriminator="mode")
]


_FIRST_REVIEWER_RISKY = (
    "reviewer 1 must always run (it takes the fix checks), so it cannot use the "
    "{name} persona, which runs only when the diff is risky; use it on a later reviewer"
)


class MultiReviewer(_Strict):
    """One to three reviewers, run independently on the same diff and merged by the lead."""

    mode: Literal["multi"]
    reviewers: list[ReviewerSlot] = Field(min_length=1, max_length=MAX_REVIEWERS)

    @model_validator(mode="after")
    def _auto_first_only(self) -> MultiReviewer:
        if any(isinstance(slot, AutoRole) for slot in self.reviewers[1:]):
            raise ValueError("only reviewer 1 can be auto; name a model or agent for the others")
        first = getattr(self.reviewers[0], "persona", None)
        built_in = persona_defs.builtin(first) if first else None
        if built_in is not None and built_in.when == "risky":
            raise ValueError(_FIRST_REVIEWER_RISKY.format(name=built_in.name))
        return self


ReviewerSetting = Annotated[
    AutoRole | SessionRole | FixedRole | MultiReviewer, Field(discriminator="mode")
]


class Roles(_Strict):
    """One setting per role, all five required."""

    lead: RoleSetting
    planner: WorkerSetting
    # One setting (one reviewer, the shape before 2026-10-24) or 1 to 3 reviewers.
    reviewer: ReviewerSetting
    builder: WorkerSetting
    helper: WorkerSetting

    @model_validator(mode="after")
    def _session_is_lead_only(self) -> Roles:
        for role in ROLES[1:]:
            if isinstance(getattr(self, role), SessionRole):
                raise ValueError(f"{role} cannot use the session model; only the lead can")
        return self


class Rules(_Strict):
    """When the lead may change models mid-task."""

    raise_or_lower: Literal["off", "tell", "ask"]
    lead_steps_down: StrictBool
    auto_raises: StrictInt = Field(ge=0, le=3)
    # "any": the lead may bring in other agents and sessions; "own": only its
    # native subagents. Missing in presets saved before 2026-10-23, so "any".
    helpers: Literal["any", "own"] = "any"
    # With two or more reviewers (2026-10-24): one merged verdict, or each list then the
    # verdict; and what to do when a reviewer cannot start. Defaults keep older presets valid.
    review_merge: Literal["merged", "separate"] = "merged"
    reviewer_unavailable: Literal["run_rest", "ask"] = "run_rest"

    @model_serializer(mode="wrap")
    def _omit_review_defaults(self, handler: Any) -> dict[str, Any]:
        """Leave the two review rules out when they hold their defaults.

        Re-saving a preset nobody touched then writes the same file as before 2026-10-24.
        """
        data: dict[str, Any] = handler(self)
        for key, default in (("review_merge", "merged"), ("reviewer_unavailable", "run_rest")):
            if data.get(key) == default:
                del data[key]
        return data


class Custom(_Strict):
    """A per-session customization carried in the ``ae.team`` label.

    The session picker that sets this field writes it.
    """

    roles: Roles
    rules: Rules


class Preset(_Strict):
    """One named preset, as Settings > Roles shows it."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    title: str = Field(min_length=1, max_length=40, pattern=_NO_CONTROL)
    icon: str = Field(pattern=r"^[a-z0-9-]{1,48}$")
    color: Color
    description: str = Field(default="", max_length=120, pattern=_NO_CONTROL)
    when_to_use: str = Field(default="", max_length=400, pattern=_NO_CONTROL)
    pinned: StrictBool = False
    roles: Roles
    rules: Rules

    @model_validator(mode="after")
    def _not_reserved(self) -> Preset:
        if self.id == LEAD_PICKS:
            raise ValueError(f"{LEAD_PICKS!r} is reserved for the lead picks option")
        if not self.title.strip():
            raise ValueError("a preset title cannot be blank")
        return self


class Insights(_Strict):
    """The user's preset-insights setting (2026-10-24): whether the run log is written for them.

    ``enabled`` switches the per-run log on, ``weeks`` is how far back a report reads, and
    ``scope`` is whose runs it covers. The roles editor carries it unchanged.
    """

    enabled: StrictBool
    weeks: StrictInt = Field(ge=1, le=52)
    scope: Literal["all", "own"]
    # What the Presets card shows (2026-10-24): cost, tokens or both. Old saved values lack it.
    show: Literal["cost", "tokens", "both"] = "both"
    # How often the scheduled review runs (2026-10-26). Old saved values lack it and read as
    # every two weeks, which is what the review did before the setting existed.
    frequency: Literal["weekly", "biweekly", "monthly"] = "biweekly"

    @field_validator("frequency", mode="before")
    @classmethod
    def _frequency_null_is_default(cls, value: Any) -> Any:
        """A null frequency reads as the default; any other bad value is refused by the Literal."""
        return "biweekly" if value is None else value


#: The morning brief time when a user never set one, and the shape a set one must have.
DEFAULT_BRIEF_AT = "08:00"
_BRIEF_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):(?:00|15|30|45)")
#: The brief's window is two hours and must end before midnight, so a tick on the same date can
#: still record the window's end: the latest time is 21:45.
LATEST_BRIEF_AT = "21:45"


class _PresetList(_Strict):
    default_preset: str
    apply_start_on: StrictBool
    presets: list[Preset] = Field(min_length=1, max_length=MAX_PRESETS)
    # Starter ids this user has been offered; None means the original three.
    starters_seen: list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]] | None = (
        Field(default=None, max_length=64)
    )
    # Absent until the user sets it; left out of the stored JSON and the views while None.
    insights: Insights | None = None
    # Family settings (2026-10-27), top level and not per preset: whether a lead's chat shows its
    # children's prompts in the action dock, and whether the lead may relay the owner's answer to a
    # child's question. Absent until the user sets them, and absent reads as on.
    child_prompts: StrictBool | None = None
    child_relay: StrictBool | None = None
    # Lead handoff (2026-10-29): tokens of context at which a top-level chat is nudged to hand
    # off to a fresh lead; 0 turns it off. Absent until set, and absent reads as 300000.
    lead_handoff_tokens: StrictInt | None = Field(default=None, ge=0, le=MAX_HANDOFF_TOKENS)
    # Family cost card (2026-10-29): the number it shows first ("tokens" when absent), and the
    # spend today that flags a family as a runaway, one value per unit so switching the unit does
    # not turn 50M tokens into $50M. Absent reads as 50M tokens or $25 (5M before 2026-11-23); 0
    # turns the flag off. ``family_flag_on`` (2026-11-23) picks which limit raises it: absent
    # reads as "either".
    family_cost_unit: Literal["tokens", "dollars"] | None = None
    # The master chat's morning brief time (2026-11-28): "HH:MM" on a quarter hour, "off", or
    # absent for the default 08:00. Settings, General, Master chat shows it and
    # ``PUT /v1/ae/roles`` saves it.
    master_brief_at: str | None = None
    # Urgent notes in the master chat (2026-11-28): absent reads as on.
    # Settings, General, Master chat shows it.
    master_alerts: StrictBool | None = None
    # Cards per tool call of the master chat's walk (2026-11-30): absent reads as all of them in
    # one call, 1 shows one card per call. Settings, General, Master chat shows it.
    master_cards_per_call: StrictInt | None = Field(default=None, ge=1, le=1)
    runaway_family_tokens: StrictInt | None = Field(default=None, ge=0, le=MAX_RUNAWAY_TOKENS)
    runaway_family_usd: StrictInt | StrictFloat | None = Field(
        default=None, ge=0, le=MAX_RUNAWAY_USD
    )
    family_flag_on: Literal["tokens", "dollars", "either"] | None = None
    # The user's own reviewer personas (2026-11-01, ``personas.py``); the built-in ones are
    # not stored. Absent until the user adds one, and left out of the stored JSON while None.
    personas: list[persona_defs.Persona] | None = Field(
        default=None, max_length=persona_defs.MAX_PERSONAS
    )

    @field_validator("master_brief_at")
    @classmethod
    def _brief_time_shape(cls, value: str | None) -> str | None:
        if value is not None and value != "off" and _BRIEF_TIME.fullmatch(value) is None:
            raise ValueError(
                'master_brief_at must be "off" or a time on a quarter hour as HH:MM, '
                'such as "08:00" or "08:15"'
            )
        if value is not None and value != "off" and value > LATEST_BRIEF_AT:
            raise ValueError(
                f"master_brief_at cannot be after {LATEST_BRIEF_AT}: the brief's two hour window "
                "must end before midnight"
            )
        return value

    @model_serializer(mode="wrap")
    def _without_absent_insights(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        for key in (
            "insights",
            "child_prompts",
            "child_relay",
            "lead_handoff_tokens",
            "master_brief_at",
            "master_alerts",
            "master_cards_per_call",
            "family_cost_unit",
            "runaway_family_tokens",
            "runaway_family_usd",
            "family_flag_on",
            "personas",
        ):
            if data.get(key) is None:
                data.pop(key, None)
        return data

    @model_validator(mode="after")
    def _ids_and_default(self) -> _PresetList:
        ids = [preset.id for preset in self.presets]
        repeated = sorted({i for i in ids if ids.count(i) > 1})
        if repeated:
            raise ValueError(f"preset ids must be unique; repeated: {', '.join(repeated)}")
        if self.default_preset not in ids:
            raise ValueError(f"default_preset {self.default_preset!r} is not one of the presets")
        return self

    @model_validator(mode="after")
    def _personas_and_first_reviewer(self) -> _PresetList:
        mine = self.personas or []
        persona_defs.check_user_personas(mine)
        risky = {p.id: p.name for p in mine if p.when == "risky"}
        for preset in self.presets:
            reviewer = preset.roles.reviewer
            first = reviewer.reviewers[0] if isinstance(reviewer, MultiReviewer) else None
            name = risky.get(getattr(first, "persona", None) or "")
            if name:
                raise ValueError(
                    f"preset {preset.id!r}: " + _FIRST_REVIEWER_RISKY.format(name=name)
                )
        return self


class FamilyCostPrefs(NamedTuple):
    """What :meth:`RolePrefsStore.family_cost_settings` returns for one user."""

    unit: str
    runaway_tokens: float
    runaway_usd: float
    flag_on: str


class FamilyCostSettings(_Strict):
    """The body of ``POST /family-cost/settings``: the Family cost card's own fields.

    The extension cannot PUT, and the whole list is not the card's to resend, so the route
    merges these into the saved state. A field left out keeps its saved value; at least one
    must be present.
    """

    family_cost_unit: Literal["tokens", "dollars"] | None = None
    runaway_family_tokens: StrictInt | None = Field(default=None, ge=0, le=MAX_RUNAWAY_TOKENS)
    runaway_family_usd: StrictInt | StrictFloat | None = Field(
        default=None, ge=0, le=MAX_RUNAWAY_USD
    )
    family_flag_on: Literal["tokens", "dollars", "either"] | None = None

    @model_validator(mode="after")
    def _something_to_save(self) -> FamilyCostSettings:
        if not self.model_fields_set or all(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("send at least one of the family cost settings")
        return self


class RolesState(_PresetList):
    """A user's saved presets and the revision they are at."""

    revision: StrictInt = Field(ge=0)


class RolesPut(_PresetList):
    """The body of ``PUT /roles``: the whole new list and the revision it was based on."""

    revision: StrictInt = Field(ge=0)


def _fixed(model: str, effort: str) -> dict[str, str]:
    return {"mode": "fixed", "model": model, "effort": effort}


_SESSION = {"mode": "session"}


def _reviewers(*slots: dict[str, Any]) -> dict[str, Any]:
    return {"mode": "multi", "reviewers": list(slots)}


def _security(model: str | None = None, effort: str | None = None) -> dict[str, Any]:
    """The security persona as a reviewer slot; it runs only when the diff is risky.

    With no model the slot takes the persona's (Opus, high); Save tokens overrides it.
    """
    return {
        "mode": "fixed",
        **({"model": model, "effort": effort} if model else {}),
        "persona": "security",
    }


def _codex(effort: str) -> dict[str, Any]:
    return {
        "mode": "agent",
        "agent": CODEX_AGENT_ID,
        "agent_name": CODEX_AGENT_NAME,
        "name": CODEX_NAME,
        "effort": effort,
    }


STARTERS: tuple[Preset, ...] = tuple(
    Preset.model_validate(raw)
    for raw in (
        {
            "id": "save-tokens",
            "pinned": True,
            "title": "Save tokens",
            "icon": "coins",
            "color": "green",
            "description": "Sonnet plans, Haiku does the rest",
            "when_to_use": "Routine or well-understood work where cost matters more than depth.",
            "roles": {
                "lead": _SESSION,
                "planner": _fixed(SONNET, "high"),
                "reviewer": _reviewers(_fixed(HAIKU, "medium"), _security(SONNET, "medium")),
                "builder": _fixed(HAIKU, "medium"),
                "helper": _fixed(HAIKU, "low"),
            },
            "rules": {"raise_or_lower": "tell", "lead_steps_down": True, "auto_raises": 1},
        },
        {
            "id": "balanced",
            "pinned": True,
            "title": "Balanced",
            "icon": "scale",
            "color": "teal",
            "description": "Opus plans, Sonnet builds, Sonnet and Codex review",
            "when_to_use": "Most tasks: design judgment up front, then a pinned plan built "
            "and checked at a lower cost.",
            "roles": {
                "lead": _SESSION,
                "planner": _fixed(OPUS, "high"),
                "reviewer": _reviewers(_fixed(SONNET, "medium"), _codex("medium"), _security()),
                "builder": _fixed(SONNET, "medium"),
                "helper": _fixed(HAIKU, "low"),
            },
            "rules": {"raise_or_lower": "tell", "lead_steps_down": True, "auto_raises": 1},
        },
        {
            "id": SOLO_PRESET,
            "pinned": True,
            "title": "Solo",
            "icon": "user",
            "color": "slate",
            "description": "Balanced roles, own subagents only",
            "when_to_use": "Work that should stay in this chat: the lead and its native "
            "subagents, no other agents or sessions.",
            "roles": {
                "lead": _SESSION,
                "planner": _fixed(OPUS, "high"),
                "reviewer": _reviewers(_fixed(SONNET, "medium"), _security()),
                "builder": _fixed(SONNET, "medium"),
                "helper": _fixed(HAIKU, "low"),
            },
            "rules": {
                "raise_or_lower": "tell",
                "lead_steps_down": True,
                "auto_raises": 1,
                "helpers": "own",
            },
        },
        {
            "id": "yolo",
            "pinned": True,
            "title": "YOLO",
            "icon": "rocket",
            "color": "red",
            "description": "Fable at max on every role, Codex as second reviewer",
            "when_to_use": "Hard, high-stakes problems where quality beats cost and nobody "
            "is around to approve a raise.",
            "roles": {
                **{role: _fixed(FABLE, "max") for role in ROLES},
                "reviewer": _reviewers(_fixed(FABLE, "max"), _codex("xhigh"), _security()),
            },
            "rules": {"raise_or_lower": "off", "lead_steps_down": False, "auto_raises": 0},
        },
        {
            "id": "think-it-through",
            "title": "Think it through",
            "icon": "brain",
            "color": "violet",
            "description": "Opus xhigh plans and reviews, Sonnet builds",
            "when_to_use": "Design calls, research and architecture: most of the cost goes "
            "into thinking, and the build stays cheap.",
            "roles": {
                "lead": _SESSION,
                "planner": _fixed(OPUS, "xhigh"),
                "reviewer": _reviewers(_fixed(OPUS, "high"), _codex("high"), _security()),
                "builder": _fixed(SONNET, "medium"),
                "helper": _fixed(HAIKU, "low"),
            },
            "rules": {"raise_or_lower": "tell", "lead_steps_down": True, "auto_raises": 1},
        },
        {
            "id": "deep-debug",
            "title": "Deep debug",
            "icon": "bug",
            "color": "amber",
            "description": "Opus high everywhere, Codex checks the fix",
            "when_to_use": "A bug whose cause is unknown: every role can root-cause, and "
            "the lead does not step down mid-hunt.",
            "roles": {
                "lead": _SESSION,
                "planner": _fixed(OPUS, "high"),
                "reviewer": _reviewers(_fixed(OPUS, "high"), _codex("high"), _security()),
                "builder": _fixed(OPUS, "high"),
                "helper": _fixed(SONNET, "low"),
            },
            "rules": {"raise_or_lower": "tell", "lead_steps_down": False, "auto_raises": 1},
        },
        {
            "id": "quick-fix",
            "title": "Quick fix",
            "icon": "bolt",
            "color": "blue",
            "description": "Sonnet low, one reviewer plus a Sonnet security check on risky diffs",
            "when_to_use": "Small, clear changes such as a copy fix, a config value or a "
            "one-file bug: the cheapest preset that still reviews.",
            "roles": {
                "lead": _SESSION,
                "planner": _fixed(SONNET, "low"),
                "reviewer": _reviewers(_fixed(SONNET, "low"), _security(SONNET, "medium")),
                "builder": _fixed(SONNET, "low"),
                "helper": _fixed(HAIKU, "low"),
            },
            "rules": {
                "raise_or_lower": "tell",
                "lead_steps_down": True,
                "auto_raises": 1,
                "helpers": "own",
            },
        },
    )
)


def starters() -> list[dict[str, Any]]:
    """The canonical starters as JSON, in their fixed order."""
    return [preset.model_dump() for preset in STARTERS]


def never_saved() -> RolesState:
    """What a user who never saved reads: the starters, ``balanced`` the default."""
    return RolesState(
        revision=0,
        default_preset=DEFAULT_PRESET,
        apply_start_on=True,
        presets=[preset.model_copy(deep=True) for preset in STARTERS],
        starters_seen=[preset.id for preset in STARTERS],
    )


def with_new_starters(state: RolesState) -> RolesState:
    """*state* with every starter the user has not been offered yet appended.

    A starter counts as offered once it is in the list (appended here or
    already there); one that does not fit under :data:`MAX_PRESETS` stays
    unoffered and is appended on a later read once there is room. The returned
    ``starters_seen`` lists every offered id; :meth:`RolePrefsStore.put` stores it.
    """
    seen = list(state.starters_seen if state.starters_seen is not None else ORIGINAL_STARTERS)
    presets = list(state.presets)
    ids = {preset.id for preset in presets}
    # Presets saved before pins existed keep today's picker: the first append pins
    # what was already there. Only a state offered none of the pin-era starters yet
    # qualifies, so a full list that gets them one at a time is never re-pinned.
    unpinned_state = not any(preset.pinned for preset in presets) and not any(
        starter_id in seen for starter_id in PIN_ERA_STARTERS
    )
    appended = False
    for starter in STARTERS:
        if starter.id in seen:
            continue
        if starter.id not in ids:
            if len(presets) >= MAX_PRESETS:
                continue
            if unpinned_state and not appended:
                presets = [preset.model_copy(update={"pinned": True}) for preset in presets]
            presets.append(starter.model_copy(deep=True))
            ids.add(starter.id)
            appended = True
        seen.append(starter.id)
    return state.model_copy(update={"presets": presets, "starters_seen": seen})


def find_persona(state: _PresetList, persona_id: str) -> persona_defs.Persona | None:
    """The persona a reviewer slot names (a built-in, else one of the user's); ``None`` if gone."""
    return persona_defs.find(persona_id, state.personas)


def validate_custom(raw: object) -> dict[str, Any]:
    """Check a per-session ``custom`` block from the ``ae.team`` label.

    :param raw: The decoded ``custom`` value.
    :returns: ``{"roles": ..., "rules": ...}`` as plain JSON.
    :raises ValueError: When it is not a valid roles and rules pair.
    """
    try:
        return Custom.model_validate(raw).model_dump()
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc


class RolesInvalid(ValueError):
    """A save whose merged state is invalid, e.g. a risky saved persona moved to reviewer 1.

    Added with the review fixes (patch 0278): a ``PUT`` that leaves ``personas`` out keeps the
    stored list, so the body alone can pass while the merged state fails. Routes answer 422.
    """


class RolesSaveError(OSError):
    """The presets could not be written to the state file; nothing was changed."""


@dataclass(frozen=True)
class PutResult:
    """What :meth:`RolePrefsStore.put` did: the state now held, and whether it conflicted."""

    state: RolesState
    conflict: bool = False


class RolePrefsStore:
    """Per-user presets, optionally mirrored to a JSON file (memory only without a path)."""

    def __init__(self, path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._path = path
        # user -> the entry as stored on disk (a valid one, or a bad one kept verbatim).
        self._users: dict[str, dict[str, Any]] = {}
        # user -> the parsed state, only for valid entries.
        self._states: dict[str, RolesState] = {}
        self._loaded = False
        self._memory_only = False

    def _quarantine(self, reason: object) -> None:
        assert self._path is not None
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        aside = self._path.with_name(f"{self._path.name}.corrupt-{stamp}")
        try:
            os.replace(self._path, aside)
        except OSError as exc:
            self._memory_only = True
            _logger.warning(
                "ae roles: %s is unreadable (%s) and could not be moved aside (%s); "
                "presets stay in memory until restart. Fix or remove the file.",
                self._path,
                reason,
                exc,
            )
            return
        _logger.warning(
            "ae roles: %s was unreadable (%s); moved it to %s and started empty.",
            self._path,
            reason,
            aside,
        )

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self._path is None:
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self._quarantine(exc)
            return
        users = raw.get("users") if isinstance(raw, dict) else None
        if not isinstance(users, dict):
            self._quarantine("not a roles state file")
            return
        for user, entry in users.items():
            if not isinstance(entry, dict):
                continue
            revision = entry.get("revision")
            if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
                continue
            self._users[str(user)] = entry
            try:
                self._states[str(user)] = RolesState.model_validate(
                    {k: v for k, v in entry.items() if k != "updated_at"}
                )
            except ValidationError as exc:
                # Kept verbatim in the file until the user saves; reads as the starters
                # at the stored revision so the next save does not conflict.
                _logger.warning(
                    "ae roles: %s's saved presets are invalid (%s); serving the starters",
                    user,
                    exc.errors()[0].get("msg", "invalid") if exc.errors() else "invalid",
                )

    def _save(self) -> bool:
        if self._path is None or self._memory_only:
            return True
        body = {"version": 1, "users": self._users}
        tmp: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ae-roles-", dir=str(self._path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(body, handle, separators=(",", ":"))
            os.replace(tmp, self._path)
        except OSError as exc:
            _logger.warning("ae roles: could not write %s: %s", self._path, exc)
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            return False
        return True

    def _current(self, user: str) -> RolesState:
        state = self._states.get(user)
        if state is not None:
            return state.model_copy(deep=True)
        entry = self._users.get(user)
        fallback = never_saved()
        if entry is not None:
            fallback.revision = entry["revision"]
        return fallback

    def get(self, user: str) -> RolesState:
        """The saved presets for *user*; the starters at revision 0 when none were saved.

        Starters added since the user last saved are appended (see :func:`with_new_starters`).
        """
        with self._lock:
            self._load()
            return with_new_starters(self._current(user))

    def family_flags(self, user: str) -> tuple[bool, bool]:
        """*user*'s family settings as ``(child_prompts, child_relay)``; both on when never set.

        Read by the server's family prompt mirror and the ``answer_child_question`` tool, so it
        skips the starters work :meth:`get` does.
        """
        with self._lock:
            self._load()
            state = self._states.get(user)
        if state is None:
            return True, True
        return state.child_prompts is not False, state.child_relay is not False

    def lead_handoff_tokens(self, user: str) -> int:
        """*user*'s lead handoff threshold in tokens; the default (300000) when never set.

        0 means off. Read by the lead handoff sweep (:mod:`ae_omni_policies.lead_handoff`).
        """
        with self._lock:
            self._load()
            state = self._states.get(user)
        if state is None or state.lead_handoff_tokens is None:
            return DEFAULT_HANDOFF_TOKENS
        return state.lead_handoff_tokens

    def master_brief_at(self, user: str) -> str | None:
        """The time of *user*'s morning brief as ``"HH:MM"``, or ``None`` when it is off.

        Never set reads as :data:`DEFAULT_BRIEF_AT`. Read by the master chat's brief loop
        (:mod:`ae_omni_policies.master_notes`).
        """
        with self._lock:
            self._load()
            state = self._states.get(user)
        value = state.master_brief_at if state is not None else None
        if value is None:
            return DEFAULT_BRIEF_AT
        return None if value == "off" else value

    def master_alerts(self, user: str) -> bool:
        """Whether *user* gets urgent notes in the master chat; never set reads as on.

        Read by :mod:`ae_omni_policies.master_alerts` and the master chat route's ``unseen``.
        """
        with self._lock:
            self._load()
            state = self._states.get(user)
        value = state.master_alerts if state is not None else None
        return True if value is None else value

    def master_cards_per_call(self, user: str) -> int | None:
        """How many cards one ``go_through`` call shows for *user*: ``1``, or ``None`` for all.

        Read by the walk's queue route (:mod:`ae_omni_policies.walk_queue`).
        """
        with self._lock:
            self._load()
            state = self._states.get(user)
        return state.master_cards_per_call if state is not None else None

    def family_cost_settings(self, user: str) -> FamilyCostPrefs:
        """*user*'s ``(unit, runaway tokens, runaway dollars, flag on)``; defaults when never set.

        Read by the Family cost card's route (:mod:`ae_omni_policies.family_cost`), so it skips the
        starters work :meth:`get` does.
        """
        with self._lock:
            self._load()
            state = self._states.get(user)
        if state is None:
            return FamilyCostPrefs("tokens", DEFAULT_RUNAWAY_TOKENS, DEFAULT_RUNAWAY_USD, "either")
        return FamilyCostPrefs(
            state.family_cost_unit or "tokens",
            DEFAULT_RUNAWAY_TOKENS
            if state.runaway_family_tokens is None
            else state.runaway_family_tokens,
            DEFAULT_RUNAWAY_USD if state.runaway_family_usd is None else state.runaway_family_usd,
            state.family_flag_on or "either",
        )

    def all_states(self) -> dict[str, RolesState]:
        """Every user's saved presets (valid entries only), each with new starters appended.

        A user whose saved entry is invalid, or who never saved, is left out. Added with the
        preset reviewer (2026-10-24), which reads other users' lists when an admin runs it.
        """
        with self._lock:
            self._load()
            return {
                user: with_new_starters(state.model_copy(deep=True))
                for user, state in self._states.items()
            }

    def put(self, user: str, body: RolesPut, *, now: datetime | None = None) -> PutResult:
        """Store *body* when its revision is the one held; else report a conflict.

        :param user: The user key.
        :param body: The validated new list and the revision it was based on.
        :returns: The new state at ``body.revision + 1``, or the current state
            with ``conflict`` set when the held revision differs.
        :raises RolesInvalid: When the merged state fails validation (nothing changed).
        :raises RolesSaveError: When the file could not be written (nothing changed).
        """
        with self._lock:
            self._load()
            current = with_new_starters(self._current(user))
            if current.revision != body.revision:
                return PutResult(current, conflict=True)
            # A starter counts as seen when it was already stored as seen, the client
            # says its read offered it (``starters_seen``), or it is in the saved list.
            # One the server only appended on this read is not seen: a PUT based on a
            # read from before it existed must not hide it.
            stored = self._current(user).starters_seen
            in_list = {preset.id for preset in body.presets}
            offered = [
                *(stored if stored is not None else ORIGINAL_STARTERS),
                *(body.starters_seen or []),
                *(starter.id for starter in STARTERS if starter.id in in_list),
            ]
            seen = list(dict.fromkeys(offered))
            try:
                state = RolesState(
                    revision=current.revision + 1,
                    default_preset=body.default_preset,
                    apply_start_on=body.apply_start_on,
                    presets=[preset.model_copy(deep=True) for preset in body.presets],
                    starters_seen=seen,
                    # Absent keeps the saved setting; an explicit null clears it.
                    insights=(
                        body.insights if "insights" in body.model_fields_set else current.insights
                    ),
                    child_prompts=(
                        body.child_prompts
                        if "child_prompts" in body.model_fields_set
                        else current.child_prompts
                    ),
                    child_relay=(
                        body.child_relay
                        if "child_relay" in body.model_fields_set
                        else current.child_relay
                    ),
                    lead_handoff_tokens=(
                        body.lead_handoff_tokens
                        if "lead_handoff_tokens" in body.model_fields_set
                        else current.lead_handoff_tokens
                    ),
                    master_brief_at=(
                        body.master_brief_at
                        if "master_brief_at" in body.model_fields_set
                        else current.master_brief_at
                    ),
                    master_alerts=(
                        body.master_alerts
                        if "master_alerts" in body.model_fields_set
                        else current.master_alerts
                    ),
                    master_cards_per_call=(
                        body.master_cards_per_call
                        if "master_cards_per_call" in body.model_fields_set
                        else current.master_cards_per_call
                    ),
                    family_cost_unit=(
                        body.family_cost_unit
                        if "family_cost_unit" in body.model_fields_set
                        else current.family_cost_unit
                    ),
                    runaway_family_tokens=(
                        body.runaway_family_tokens
                        if "runaway_family_tokens" in body.model_fields_set
                        else current.runaway_family_tokens
                    ),
                    runaway_family_usd=(
                        body.runaway_family_usd
                        if "runaway_family_usd" in body.model_fields_set
                        else current.runaway_family_usd
                    ),
                    family_flag_on=(
                        body.family_flag_on
                        if "family_flag_on" in body.model_fields_set
                        else current.family_flag_on
                    ),
                    # Absent keeps the saved personas; a list (even empty) replaces them.
                    personas=(
                        body.personas if "personas" in body.model_fields_set else current.personas
                    ),
                )
            except ValidationError as exc:
                first = exc.errors()[0]["msg"]
                raise RolesInvalid(first.removeprefix("Value error, ")) from exc
            old_entry = self._users.get(user)
            old_state = self._states.get(user)
            self._users[user] = {
                **state.model_dump(),
                "updated_at": (now or datetime.now(UTC)).isoformat(),
            }
            self._states[user] = state
            if not self._save():
                if old_entry is None:
                    del self._users[user]
                else:
                    self._users[user] = old_entry
                if old_state is None:
                    del self._states[user]
                else:
                    self._states[user] = old_state
                raise RolesSaveError(
                    f"could not write {self._path}; check that the folder is writable and "
                    "has space, then retry."
                )
            return PutResult(state.model_copy(deep=True))


def view(state: RolesState) -> dict[str, Any]:
    """The JSON ``GET /roles`` and ``PUT /roles`` answer with: the state plus the starters."""
    return {
        **state.model_dump(),
        "starters": starters(),
        "builtin_personas": persona_defs.builtin_view(),
    }


def _default_path() -> Path | None:
    raw = (os.environ.get(STATE_FILE_ENV) or "").strip()
    if raw:
        return Path(raw)
    if DATA_DIR.is_dir():
        return DATA_DIR / DATA_FILE_NAME
    return None


_store: RolePrefsStore | None = None
_store_lock = threading.Lock()


def store() -> RolePrefsStore:
    """The process-wide store, built on first use from :data:`STATE_FILE_ENV` or ``/data``."""
    global _store
    with _store_lock:
        if _store is None:
            _store = RolePrefsStore(_default_path())
        return _store


def reset_store(replacement: RolePrefsStore | None = None) -> None:
    """Drop the process-wide store (tests change the environment between cases)."""
    global _store
    with _store_lock:
        _store = replacement


__all__ = [
    "CODEX_AGENT_ID",
    "CODEX_AGENT_NAME",
    "CODE_NOT_SAVED",
    "DATA_DIR",
    "DEFAULT_PRESET",
    "LEAD_PICKS",
    "MAX_PRESETS",
    "MAX_REVIEWERS",
    "ORIGINAL_STARTERS",
    "PIN_ERA_STARTERS",
    "ROLES",
    "SOLO_PRESET",
    "STARTERS",
    "STATE_FILE_ENV",
    "Preset",
    "PutResult",
    "RolePrefsStore",
    "RolesInvalid",
    "RolesPut",
    "RolesSaveError",
    "RolesState",
    "current_ids",
    "find_persona",
    "never_saved",
    "reset_store",
    "starters",
    "store",
    "validate_custom",
    "view",
    "with_new_starters",
]
