"""The ``ae.*`` label vocabulary.

One place for the keys and values every module reads and writes. ``docs/LABELS.md``
documents them for people; Phase 2's ``web/src/lib/aeLabels.ts`` mirrors them for
the UI. The ``ae.`` namespace is free of upstream's reserved keys
(``omnigent.*``, ``omni_project``; see
``omnigent/server/routes/_sessions/helpers.py`` ``_reject_server_reserved_label_seed``).

Policies cannot delete a label: ``set_labels`` is an upsert. A key is cleared by
writing ``""``, so every reader here treats an empty or blank value as unset.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

NAMESPACE = "ae."

STATUS = "ae.status"
STARTED = "ae.started"
GATE = "ae.gate"
# The call id of the pop-up question (AskUserQuestion) that asks the open gate,
# so its answer, which lands as a tool result, can close it (2026-10-23).
GATE_ASK = "ae.gate_ask"
FORK = "ae.fork"
NEXT = "ae.next"
ABSORBED = "ae.absorbed"
UNFILED = "ae.unfiled"
FORK_SUSPECT = "ae.fork_suspect"
TRIAGE = "ae.triage"
# Voice mode (2026-11-09): "on" while the chat is hands-free; the voice policy reads it.
VOICE = "ae.voice"
TASK = "ae.task"
OVERFLOW = "ae.overflow"
# Sessions the orchestrator agent started (POST /v1/ae/sessions, 2026-09-25):
# who started it (the orchestrator's session id), the idempotency key a retry
# is matched on, and the repository and branch its pull request will come from.
ORCH = "ae.orch"
ORCH_KEY = "ae.orch_key"
# The chat that opened a standalone chat the owner picked as its child (2026-12-24): the sidebar
# draws it under that session while that session is listed, and the lead handoff copies it
# unchanged to the new lead. Any agent can write it, so it never grants anything: the free notes
# between the two chats come from the server's own record (``chat_pairs``), and this label only
# narrows it (cleared or changed, the pair is over). Slots, helpers, archive, pin and dock ignore
# it. The chat stays its own lead with ``ae.orch=1``.
OPENED_BY = "ae.opened_by"
# A helper that keeps the account's claude.ai connectors; read by upstream patch 0568.
CONNECTORS = "ae.connectors"
CONNECTORS_ON = "on"
# What ae.orch holds when the orchestrator did not pass its own id: started by the
# orchestrator, but no parent to group under.
ORCH_UNKNOWN = "1"
REPO = "ae.repo"
BRANCH = "ae.branch"
# Set on a quiet scheduled run the sweep brought back into the list, so auto-archive leaves it
# visible until the owner handles it (2026-12-14).
QUIET_SURFACED = "ae.quiet_surfaced"
# The role a lead started the session for (create_session role, 2026-10-24) and the
# id of the role preset the session runs under (set at start, changed by
# PUT /v1/ae/sessions/{id}/preset).
ROLE = "ae.role"
PRESET = "ae.preset"
# Model changes a lead made (POST /v1/ae/sessions/{id}/model, 2026-10-24): the
# "<model>|<effort>" the session started on (set at its first change), the raises
# counted against the preset's auto_raises, and the cap that applied.
MODEL_START = "ae.model_start"
MODEL_LAST = "ae.model_last"
RAISES = "ae.raises"
RAISE_CAP = "ae.raise_cap"
ROLE_IDS = ("lead", "planner", "reviewer", "builder", "helper")
# Lead handoff (lead_handoff.py, 2026-10-29): ``ae.handoff`` is ``suggest`` (the web shows a
# Compact card) or ``snoozed`` with the context size it happened at in ``ae.handoff_at``;
# ``ae.handoff_to`` on the old lead names the lead that took over (the commit point),
# ``ae.handoff_from`` on the new lead names the old one.
HANDOFF = "ae.handoff"
HANDOFF_AT = "ae.handoff_at"
HANDOFF_TO = "ae.handoff_to"
HANDOFF_FROM = "ae.handoff_from"
# ``posted`` on the new lead once its brief (the packet) was delivered; ``1`` on the old lead once
# every step after the commit point ran with no problem (the sweep never repairs it again).
HANDOFF_BRIEF = "ae.handoff_brief"
HANDOFF_DONE = "ae.handoff_done"
# The old lead's status before the handoff, written with ``ae.handoff_to`` so a handoff whose
# new lead died can put it back.
HANDOFF_PREV_STATUS = "ae.handoff_prev_status"
HANDOFF_SUGGEST = "suggest"
# Written by the earlier version that posted a note into the chat; the sweep rewrites it.
HANDOFF_NUDGED = "nudged"
HANDOFF_SNOOZED = "snoozed"
# The runner id an automatic resume was last tried for (auto_resume.py, 2026-10-13).
AUTORESUME = "ae.autoresume"
# Background shells a claude-native turn left running at its Stop (background_shells.py,
# 2026-11-23): the count, set while above zero, so auto-resume can revive the idle session a
# host restart killed them in.
BG_SHELLS = "ae.bg_shells"
# The Needs you item a chat was started on (``attention.py``, 2026-11-03): the item's id, how the
# list finds "Claude is on it"; and the fingerprint of the item's state when the chat started.
ATTENTION = "ae.attention"
ATTENTION_FP = "ae.attention_fp"
# Which button started the chat (2026-11-05): "fix" for a Fix chat, "draft" for a Draft reply
# chat (2026-12-11); a Review sets none.
ATTENTION_ACTION = "ae.attention_action"
# Draft reply (2026-12-11, :mod:`ae_omni_policies.community_draft`): ``off`` when nothing may be
# posted from the chat (a Diagram Tool form item); the posted comment's id once the one post is
# made (``pending`` while the GitHub write is under way, ``unknown`` when GitHub did not answer
# it, so the reply may or may not be on the thread; either blocks every further post); and how
# many post pop-ups the chat raised, kept here so a restart does not reset it.
DRAFT_POST = "ae.draft_post"
DRAFT_POST_OFF = "off"
DRAFT_POSTED = "ae.draft_posted"
DRAFT_POSTED_PENDING = "pending"
DRAFT_POSTED_UNKNOWN = "unknown"
DRAFT_ASKS = "ae.draft_asks"
# Set to ``off`` on a Draft reply chat (2026-12-11): the team and roles notice upstream adds to
# every user message carries the owner's preset text, and a drafter chat must see none of it.
NOTICE = "ae.notice"
NOTICE_OFF = "off"
# A Review all chat (2026-11-04) holds up to BATCH_MAX items: ``ae.attention.1`` .. ``.N``, one
# item id each, and ``ae.attention_batch`` is how many it was started on.
ATTENTION_BATCH = "ae.attention_batch"
# "1" once the batch chat has reported (first move to review, or hold_items). From then on it
# holds only the item numbers in ATTENTION_KEPT, comma-joined ("1,6"; "" means none), so the
# items it never takes stop reading "Chat working" (2026-12-29).
ATTENTION_REPORTED = "ae.attention_reported"
ATTENTION_KEPT = "ae.attention_kept"
BATCH_MAX = 20

WORKING = "working"
BLOCKED = "blocked"
REVIEW = "review"
PARKED = "parked"
REFERENCE = "reference"
STATUS_VALUES = (WORKING, BLOCKED, REVIEW, PARKED, REFERENCE)

GATE_OPEN = "open"
GATE_ANSWERED = "answered"

TRIAGE_OFF = "off"
TRIAGE_CAPTURE = "capture"
TRIAGE_VALUES = (TRIAGE_OFF, TRIAGE_CAPTURE)

# The slot cap: working sessions allowed at once. One setting since 2026-09-24,
# so moving from three slots to four is one line in config/server.env
# (AE_SLOT_LIMIT=4) and a container recreate. Since 2026-10-22 a limit set on the
# slot cap policy on Settings > Global Policies replaces it for the policy and, through
# slot_limit.effective_limit and GET /v1/ae/capacity, for every count in the web UI.
SLOT_LIMIT_ENV = "AE_SLOT_LIMIT"
DEFAULT_SLOT_LIMIT = 3


def slot_limit_from_env(environ: Mapping[str, str] | None = None) -> int:
    """Read :data:`SLOT_LIMIT_ENV`: a positive integer, :data:`DEFAULT_SLOT_LIMIT` when unset.

    :param environ: The mapping to read; ``os.environ`` when omitted.
    :returns: The slot limit.
    :raises ValueError: On a value that is not a whole number of one or more, so a
        typo stops the server at startup instead of silently capping at three.
    """
    env = os.environ if environ is None else environ
    raw = (env.get(SLOT_LIMIT_ENV) or "").strip()
    if not raw:
        return DEFAULT_SLOT_LIMIT
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        raise ValueError(
            f"{SLOT_LIMIT_ENV}={raw!r} is not a whole number of one or more. Set "
            f"{SLOT_LIMIT_ENV} in config/server.env to the number of slots (for example "
            f"{SLOT_LIMIT_ENV}=4), or remove the line for the default of {DEFAULT_SLOT_LIMIT}."
        )
    return value


# Read once at import, which is server startup (the policy registry scan).
SLOT_LIMIT = slot_limit_from_env()

# ``ae.fork`` and ``ae.next`` hold one line each; the store caps a label value at
# 256 characters (upstream ``omnigent/db/db_models.py`` ``LABEL_VALUE_MAX_LEN``).
TEXT_CAP = 200

# One label per ``Absorbed:`` and ``UNFILED`` line (2026-10-19): ``ae.absorbed.1``,
# ``ae.absorbed.2`` and on, and ``ae.unfiled.1`` and on, numbered by the count the
# line brought ``ae.absorbed`` or ``ae.unfiled`` to, each the line's text clipped to
# :data:`TEXT_CAP`. The session rail's Triage card lists them, so a note stays
# readable after its message is too old for the chat to have loaded; before, the
# card said "The lines are in older messages not loaded here." A label value holds
# 256 characters, hence one label per note. Only the first :data:`NOTE_CAP` of each
# kind are kept, since every label rides in each sidebar row: at most about 8 KB a
# session. Past the cap the card shows what the loaded messages hold.
NOTE_CAP = 20
_NOTE_KEY = re.compile(r"^ae\.(?:absorbed|unfiled|attention)\.\d+$")
_ATTENTION_KEY = re.compile(r"^ae\.attention\.(\d+)$")


def label(labels: Mapping[str, str] | None, key: str) -> str | None:
    """Return the label's value, or ``None`` when missing, empty or blank.

    :param labels: A session's labels, e.g. ``event["context"]["labels"]``.
    :param key: The label key, e.g. :data:`STATUS`.
    :returns: The stripped value, or ``None`` when the key is unset.
    """
    if not labels:
        return None
    value = labels.get(key)
    if value is None:
        return None
    value = value.strip()
    return value or None


def status_of(labels: Mapping[str, str] | None) -> str | None:
    """Return the session's ``ae.status``, or ``None`` when it has none yet."""
    return label(labels, STATUS)


def is_working(labels: Mapping[str, str] | None) -> bool:
    """Whether the session holds a slot (``ae.status`` is ``working``)."""
    return status_of(labels) == WORKING


def orch_parent(labels: Mapping[str, str] | None) -> str | None:
    """The session that started this one (``ae.orch``), or ``None`` without a usable id.

    A session family (2026-10-23) is a session plus the ones it started: the
    lead holds one slot for all of them, and the sidebar marks them alike.
    ``ae.orch`` set to :data:`ORCH_UNKNOWN` names no parent.
    """
    value = label(labels, ORCH)
    return None if value is None or value == ORCH_UNKNOWN else value


def clip(text: str, cap: int = TEXT_CAP) -> str:
    """Collapse *text* to one line and cut it to *cap* characters.

    :param text: Any string, possibly multi-line.
    :param cap: Maximum length; the result carries ``...`` when cut.
    :returns: A single line of at most *cap* characters.
    """
    flat = " ".join(text.split())
    if len(flat) <= cap:
        return flat
    return flat[: cap - 3].rstrip() + "..."


def count(labels: Mapping[str, str] | None, key: str) -> int:
    """A counter label (:data:`ABSORBED`, :data:`UNFILED`) as a number; 0 when unset or not one."""
    raw = label(labels, key)
    return int(raw) if raw and raw.isdigit() else 0


def note_key(counter: str, number: int) -> str:
    """The label holding note *number* of *counter*, e.g. ``"ae.absorbed.3"``.

    :param counter: :data:`ABSORBED` or :data:`UNFILED`.
    :param number: The note's place in the count, from 1.
    :returns: The label key.
    """
    return f"{counter}.{number}"


def is_note_key(key: str) -> bool:
    """Whether *key* holds one saved note (:func:`note_key`), not a count or a status."""
    return bool(_NOTE_KEY.match(key))


def ae_labels_without_notes(labels: Mapping[str, str]) -> dict[str, str]:
    """The ``ae.*`` labels minus the saved notes, for answers that echo a session's labels."""
    return {k: v for k, v in labels.items() if k.startswith(NAMESPACE) and not is_note_key(k)}


def attention_key(number: int) -> str:
    """The label holding item *number* of a Review all chat, e.g. ``"ae.attention.3"``."""
    return f"{ATTENTION}.{number}"


def attention_ids(labels: Mapping[str, str] | None) -> list[str]:
    """Every Needs you id in a session's labels: the single ``ae.attention`` and the batch's,
    released or not. For what the chat holds now, use :func:`held_attention_ids`."""
    if not labels:
        return []
    out: list[str] = []
    single = label(labels, ATTENTION)
    if single:
        out.append(single)
    for key in labels:
        match = _ATTENTION_KEY.match(key)
        if match and 1 <= int(match.group(1)) <= BATCH_MAX:
            value = label(labels, key)
            if value:
                out.append(value)
    return out


def held_attention_ids(labels: Mapping[str, str] | None) -> list[str]:
    """The Needs you ids a session holds now: what marks an item as having a chat on it.

    The single ``ae.attention`` always counts. A batch holds every item until it has reported
    (:data:`ATTENTION_REPORTED`), then only the numbers in :data:`ATTENTION_KEPT`; a bad token,
    or a number outside 1..:data:`BATCH_MAX` or with no label, holds nothing.
    """
    if not labels or label(labels, ATTENTION_REPORTED) != "1":
        return attention_ids(labels)
    kept = {token.strip() for token in (labels.get(ATTENTION_KEPT) or "").split(",")}
    single = label(labels, ATTENTION)
    out = [single] if single else []
    for number in range(1, BATCH_MAX + 1):
        value = label(labels, attention_key(number))
        if str(number) in kept and value:
            out.append(value)
    return out
