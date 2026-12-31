"""Per-session progress record: the lead's checkpoints, ticked from what the server can prove.

Added 2026-11-30. The lead writes asks (one per user request) and checkpoints (``set_progress``);
each read (``get_progress``, ``GET /v1/ae/sessions/{id}/progress``) fills in the state of
checkpoints owned by a child session, a native helper or a pull request, and computes one
likely finish time. The lead never sends times: the server stamps them.

:func:`gather_facts` does every read; :func:`reconcile` is pure and builds the view, so the
logic is tested without a server. The record lives in one state file keyed by session id
(``/data/ae-progress.json``, :data:`STATE_FILE_ENV` overrides it).

No step is on the user without a real question (2026-12-10). A step of the user's own (owner
``user``, or the lead's marked ``needs_you``) counts and draws as on them only while its
``card_id`` names an open question card of this chat, or the chat has a pop-up open
(:func:`_unasked`). Without either it reads as waiting, and the answer to the write tells the
lead once to file the question. A blocked child's step stays on the user: the child asks for
itself. A pull request's merge wait (owner ``pr:``) is on the user only while they have a Merge
button (2026-12-12): ``Questions.merges`` names those, and any other merge wait reads as waiting,
like an unasked step, but is never named for a card. Unreadable, it counts as before. One whose
one-time Merge for me yes is in at the pull request's current head (``Questions.merging``,
2026-12-14) is the machine's: its row is marked ``merging`` and ``counts.merging`` counts it apart
from ``waiting``, so the page draws it as merging when green. One that cannot merge yet
(``Questions.getting_ready``, 2026-12-22) is marked ``getting_ready`` and reads as waiting.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import statistics
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    field_validator,
    model_validator,
)

from ae_omni_policies import (
    background_shells,
    cards,
    deploy_wrapup,
    labels,
    preset_runs,
    preset_stats,
    prs,
    sessions,
)
from ae_omni_policies.continuation import is_whole_note
from ae_omni_policies.schedules import CHECKIN_TEXT

_logger = logging.getLogger(__name__)

STATE_FILE_ENV = "AE_PROGRESS_STATE_FILE"
STATE_FILE_NAME = "ae-progress.json"
#: How far ahead a step's ``until_at`` may be, checked at write time.
UNTIL_MAX_DAYS = 30

#: Minutes per checkpoint kind, measured on this box (2026-12-08, Opus at high effort: a
#: builder run takes 31 to 51 minutes with its site smoke, a review 2 to 7, a fix round is a
#: builder run, and a lead's check is mostly CI or a deploy). They are not plan hours. How a
#: step's size is chosen is in :func:`_size`. A ``wait`` has no measured size: owned by the
#: user or a pull request it stops the clock, owned by anyone else its size is unknown.
#: Child session steps, pull request checks and lead checks take none of these
#: (:func:`_span_class`).
SEED_SIZES_MIN: dict[str, int] = {"plan": 10, "build": 40, "review": 6, "fix": 35, "check": 20}
#: Finished steps of one class (:func:`_span_class`) needed before their spans size the next.
SPAN_MIN_SAMPLES = 3
#: The most minutes a measured span size may say. :data:`MAX_SIZE_MIN` bounds only what a lead
#: types; a child's real span runs far past it, and cutting it would promise too early.
SPAN_MAX_MIN = 72 * 60
#: A child that is not working reads idle only after this long with no activity, so one that
#: just started, waits for a slot or sleeps between polls does not.
IDLE_AFTER_S = 20 * 60
#: The window of ``added_6h`` and ``done_6h``.
GROWTH_S = 6 * 3600
#: Learned sizes: the :data:`LEARN_PERCENTILE` of the newest :data:`LEARN_KEEP` helper runs
#: per key (kind, kind and model, kind and model and effort), once :data:`LEARN_MIN_SAMPLES`
#: exist for that key; :data:`OVER_PERCENTILE` of the same runs prices an overrun. The run
#: log is read back :data:`LEARN_LOG_DAYS` days and at most :data:`LEARN_LOG_ROWS` lines.
LEARN_MIN_SAMPLES = 5
LEARN_PERCENTILE = 75
#: Places for the lead and its child sessions: lead work and ``session:`` steps count, an
#: ``agent:`` helper (an Agent-tool subagent) does not. create_session's own description:
#: "you and the sessions you start hold one slot between you, up to 3 of them working at
#: once". Each agent does one plan, build, review or fix at a time (:func:`_worker_use`).
MAX_WORKING = 3
OVER_PERCENTILE = 90
#: Key prefix of the :data:`OVER_PERCENTILE` entries in a learned table.
OVER_PREFIX = "p90:"
#: Key prefix of the entries :func:`chat_sizes` adds to a learned table: runs of the same
#: chat, which :func:`_lookup` tries before the box-wide keys.
CHAT_PREFIX = "chat:"
#: Model families a learned key names; any other model name is kept as written.
_FAMILIES = ("opus", "sonnet", "haiku", "fable")
#: Kinds a lead or child session step takes from helper runs. A lead's ``check`` is CI, a
#: deploy or a person's look, which no helper run measures, so it keeps its seed.
_LEARNED_FOR_OTHERS = ("plan", "build", "review", "fix")
#: Claude Code's summary when a helper stops with background work of its own still running.
_BACKGROUND_SUMMARY = re.compile(r"<summary>[^<]*waiting on its own background work")
_NOTIFICATION_CALL = re.compile(r"<tool-use-id>\s*([^<\s]+)\s*</tool-use-id>")
#: How long a helper waiting on its own background work still counts as running with no
#: later notice: a site smoke takes 21 to 23 minutes, a whole builder run up to 51.
BACKGROUND_HOLD_S = 2 * 3600
#: Pages of 100 messages read for those notices, newest first.
NOTICE_PAGES = 10
#: A helper's run is stored as a sample only this long after its row went idle, so a
#: background-work notice that lands a moment after the idle can still hold it running.
MEASURE_GRACE_S = 120.0
#: Agent call arguments by call id (they never change), so a running helper's model is
#: not paged for on every view; at most this many are held.
CALL_ARGS_HELD = 500
_call_args: dict[str, dict[str, Any]] = {}
LEARN_KEEP = 20
LEARN_LOG_DAYS = 30
LEARN_LOG_ROWS = 2000
LEARNED_TTL_S = 600.0
_ROLE_KINDS = {"planner": "plan", "builder": "build", "reviewer": "review"}
MAX_SIZE_MIN = 240
MAX_ASKS = 20
MAX_CHECKPOINTS = 60
MAX_REPLIES = 200
MAX_FINISH_LOG = 50
MAX_MACHINE_LOG = 50  # machine finish moves kept, outside the record size check
MAX_FINISHED = 200  # archived steps kept (newest first), not counting ones a step still waits on
MAX_SESSIONS = 500  # records kept; the least recently written go first
MAX_AFTER = 8  # checkpoint ids one checkpoint may wait on
MAX_RECORD_BYTES = 32 * 1024  # a stored record, serialised, not counting ``finished``
# Added by the server to a checkpoint or an ask, so left out of that size.
_OWN_MARKS = ("waiting_at", "noted", "pr_noted", "listed_at", "chain_noted")
FINISHED_KEEP_S = 48 * 3600  # how long a finished step stays in ``finished`` and in ``since``
SINCE_DONE_SHOWN = 5  # finished steps the seen answer names
NAME_MAX = 120


def clean_name(text: Any) -> str:
    """*text* on one line: every run of whitespace, line breaks included, becomes one space.

    A step name is quoted into lines posted as the owner; a line break in it would start a line
    of its own, one an agent could end in a ``[card id]`` marker (round 1 review, 2026-12-11)."""
    return " ".join(str(text).split())


MESSAGE_PAGES = 3  # pages of 100 message items read for new user messages
MAX_DISMISSED = 60  # dismiss tombstones kept per record, newest last
#: The prompt-time count's longest wait for the state lock: it runs on every lead prompt.
COUNT_LOCK_WAIT_S = 0.25
LOCAL_USER = "local"  # omnigent.server.auth.RESERVED_USER_LOCAL, the single-user identity
SNIPPET_CHARS = 80
#: The text the Claude bridge posts when a scheduled prompt wakes a session; a copy of
#: ``_SCHEDULED_WAKE_MARKER_TEXT`` in upstream ``omnigent/harnesses/claude_native/bridge.py``.
SCHEDULED_WAKE_TEXT = "[System: scheduled prompt fired]"
FALLBACK_ROWS = 12  # rows the no-record view shows; the rest are counted in ``hidden``
STALE_AFTER_REPLIES = 2
ANSWER_PAGES = 30  # pages of 100 items a write reads to see which messages were answered
#: Item types a turn writes; the nearest one before a message tells what was running.
_TURN_ITEMS = ("message", "function_call", "function_call_output", "reasoning")
_PR_REF = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*")
_NAMES_PR = re.compile(r"\bPR #?([1-9][0-9]*)\b")

Kind = Literal["plan", "build", "review", "fix", "check", "wait"]
State = Literal["next", "running", "done", "needs_you", "dropped", "parked"]
_ID = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")]
_MESSAGE_ID = Annotated[str, Field(min_length=1, max_length=120)]
_OWNER = re.compile(
    r"^(lead|user|session:[A-Za-z0-9_-]{1,120}|agent:.{1,200}|pr:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*)$",
    re.DOTALL,
)
_NOT_COUNTED = ("dropped",)
_SETTLED = ("done", "dropped", "parked")
SETTLED = _SETTLED  # for the router


# ---------------------------------------------------------------------------
# The record the lead writes


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: _ID
    title: str = Field(min_length=1, max_length=NAME_MAX)
    message_id: _MESSAGE_ID | None = None


class CheckpointIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: _ID
    ask: _ID
    name: str = Field(min_length=1, max_length=NAME_MAX)
    kind: Kind
    owner: str = Field(min_length=1, max_length=210)
    state: State
    size_min: int | None = Field(default=None, ge=1, le=MAX_SIZE_MIN)
    # Omitted: after the previous checkpoint of the same ask. An empty list: no dependency.
    after: list[_ID] | None = Field(default=None, max_length=MAX_AFTER)
    # A user step that waits on an ``ask_later`` card names it; it ticks when the card settles.
    card_id: _ID | None = None
    # Epoch seconds: the earliest the step can end, for a lead ``wait`` or ``check`` tied to a
    # scheduled time (a deploy window, a reminder, "tomorrow 6 AM"). Without it the step is
    # sized like any other, which reads as minutes from now (2026-12-10).
    until_at: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    # A pull request whose merge ends the step, whoever owns it (a smoke test or a review
    # before the merge). Stored as ``owner/repo#number``.
    pr: str | None = Field(default=None, max_length=300)

    @field_validator("name")
    @classmethod
    def _one_line_name(cls, value: str) -> str:
        cleaned = clean_name(value)
        if not cleaned:
            raise ValueError("name must not be blank")
        return cleaned

    @field_validator("pr")
    @classmethod
    def _pr_shape(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _PR_REF.fullmatch(value) and prs.valid_repo(*value.partition("#")[0].split("/")):
            return value
        parsed = prs.parse_pull_url(value)
        if parsed is None:
            raise ValueError("pr must be owner/repo#number or the pull request's GitHub URL")
        return f"{parsed[0]}#{parsed[1]}"

    @field_validator("owner")
    @classmethod
    def _owner_shape(cls, value: str) -> str:
        if not _OWNER.match(value):
            raise ValueError(
                "owner must be lead, user, session:<id>, agent:<the Agent description> or "
                "pr:<owner/repo#number>"
            )
        return value


class ProgressPost(BaseModel):
    """``POST /v1/ae/sessions/{id}/progress``: the whole list, replacing the last one."""

    model_config = ConfigDict(extra="forbid")

    asks: list[AskIn] = Field(max_length=MAX_ASKS)
    checkpoints: list[CheckpointIn] = Field(max_length=MAX_CHECKPOINTS)
    replies: list[_MESSAGE_ID] = Field(default_factory=list, max_length=MAX_REPLIES)
    # ``{checkpoint id: after ids not in this list}``. Only the record knows whether such an id
    # is a finished step it archived (settled), so :func:`write_record` refuses the rest.
    _unknown_after: dict[str, list[str]] = PrivateAttr(default_factory=dict)

    @model_validator(mode="after")
    def _references(self) -> ProgressPost:
        ask_ids = [a.id for a in self.asks]
        if len(set(ask_ids)) != len(ask_ids):
            raise ValueError("ask ids must be unique")
        cp_ids = [c.id for c in self.checkpoints]
        if len(set(cp_ids)) != len(cp_ids):
            raise ValueError("checkpoint ids must be unique")
        known = set(cp_ids)
        for cp in self.checkpoints:
            if cp.ask not in ask_ids:
                raise ValueError(f"checkpoint {cp.id} names unknown ask {cp.ask}")
            after = cp.after or []
            if len(set(after)) != len(after):
                raise ValueError(f"checkpoint {cp.id} names a checkpoint twice in after")
            if cp.id in after:
                raise ValueError(f"checkpoint {cp.id} waits on unknown checkpoints {[cp.id]}")
            missing = [a for a in after if a not in known]
            if missing:
                self._unknown_after[cp.id] = missing
        cycle = _find_cycle(dependencies([c.model_dump() for c in self.checkpoints]))
        if cycle:
            raise ValueError(f"checkpoints wait on each other in a loop: {' -> '.join(cycle)}")
        return self


def dependencies(checkpoints: list[Mapping[str, Any]]) -> dict[str, list[str]]:
    """``{id: ids it waits on}``: ``after`` when given (``[]`` is none), else the previous
    checkpoint of the same ask."""
    deps: dict[str, list[str]] = {}
    last_of_ask: dict[str, str] = {}
    for cp in checkpoints:
        after = cp.get("after")
        if after is not None:
            deps[cp["id"]] = list(after)
        else:
            deps[cp["id"]] = [last_of_ask[cp["ask"]]] if cp["ask"] in last_of_ask else []
        last_of_ask[cp["ask"]] = cp["id"]
    return deps


def _find_cycle(deps: Mapping[str, list[str]]) -> list[str] | None:
    """One loop in *deps* as a path of ids (first id repeated at the end), or ``None``."""
    done: set[str] = set()
    for start in deps:
        path: list[str] = []
        on_path: set[str] = set()
        stack: list[tuple[str, int]] = [(start, 0)]
        while stack:
            node, index = stack.pop()
            if index == 0:
                if node in done:
                    continue
                if node in on_path:
                    return [*path[path.index(node) :], node]
                path.append(node)
                on_path.add(node)
            kids = [d for d in deps.get(node, []) if d in deps]
            if index < len(kids):
                stack.append((node, index + 1))
                stack.append((kids[index], 0))
            else:
                done.add(node)
                on_path.discard(node)
                path.pop()
    return None


# ---------------------------------------------------------------------------
# State


class ProgressState(preset_runs.StateFile):
    """``{"sessions": {session_id: record}}``, locked and saved like the preset run state."""

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"sessions": {}, "seen": {}}


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """:data:`STATE_FILE_ENV` (empty: memory only), else the ``/data`` file if ``/data`` exists."""
    env = environ if environ is not None else os.environ
    if STATE_FILE_ENV in env:
        raw = (env[STATE_FILE_ENV] or "").strip()
        return Path(raw) if raw else None
    if preset_runs.DATA_DIR.is_dir():
        return preset_runs.DATA_DIR / STATE_FILE_NAME
    return None


_shared: ProgressState | None = None


def shared_state() -> ProgressState:
    """The one state object per path the routes use."""
    global _shared
    path = state_path()
    if _shared is None or _shared.path != path:
        _shared = ProgressState(path)
    return _shared


def reset_shared() -> None:
    """Forget the shared state object (tests)."""
    global _shared
    _shared = None


class RecordInvalid(ValueError):
    """The write cannot be stored; the message says what to change."""


class RecordTooLarge(RecordInvalid):
    """The record would pass :data:`MAX_RECORD_BYTES` once stored."""


def read_record(
    state: ProgressState,
    session_id: str,
    wait_s: float | None = None,  # noqa: ARG001 (a read never waits)
) -> dict[str, Any] | None:
    """*session_id*'s record, a private copy. Never waits: *wait_s* is accepted, not used."""
    record = state.snapshot()[0]["sessions"].get(session_id)
    return preset_runs.copied(record) if isinstance(record, dict) else None


def write_record(
    state: ProgressState,
    session_id: str,
    post: ProgressPost,
    facts: Facts,
    now: float,
    owner: str | None = LOCAL_USER,
) -> dict[str, Any]:
    """Replace asks and checkpoints, merge replies, keep and stamp times; answer the record.

    *owner* is the session's owner, not the caller (an admin may write another user's
    session). The first one stored stays; ``None`` (unknown) leaves the record unowned.

    The answer carries ``ask_for``, not stored: the ``(id, name)`` of each step the user could
    act on now but for having no real question, listed once in the record's life. It also
    carries ``auto_placed``, the ``{id, text}`` of each answered message this write takes off
    the unplaced list without the lead filing it (``facts.answered``; the ids are stored in
    ``auto_named``, which is the only thing that hides them), and ``pr_note``, what to say about
    steps and their pull requests (``None`` for nothing). A ``pr:`` step written ``done``
    while its pull request is still open keeps its earlier state. ``chain_note`` is
    :func:`_chain_note` (``None`` for nothing).
    """
    with state.locked() as data:
        sessions = data["sessions"]
        old = sessions.get(session_id) if isinstance(sessions.get(session_id), dict) else None
        old_asks = {a["id"]: a for a in (old or {}).get("asks", [])}
        old_cps = {c["id"]: c for c in (old or {}).get("checkpoints", [])}
        new_ids = {c.id for c in post.checkpoints}
        needed = {a for ids in post._unknown_after.values() for a in ids}
        pool = _finished_pool(old, old_asks, new_ids, facts, now, needed)
        by_id = {e["id"]: e for e in pool}
        for cid, ids in post._unknown_after.items():
            # A finished step the lead dropped is settled, not unknown.
            missing = [a for a in ids if a not in by_id]
            if missing:
                raise RecordInvalid(f"checkpoint {cid} waits on unknown checkpoints {missing}")
        for cp in post.checkpoints:
            if cp.until_at is not None and cp.until_at > now + UNTIL_MAX_DAYS * 86400:
                raise RecordInvalid(
                    f"checkpoint {cp.id} has until_at more than {UNTIL_MAX_DAYS} days ahead: "
                    f"the limit is {UNTIL_MAX_DAYS} days from now, so send a nearer time "
                    "(Unix seconds)"
                )
        asks = [
            {**a.model_dump(), "at": old_asks.get(a.id, {}).get("at") or now} for a in post.asks
        ]
        for ask in asks:
            noted = old_asks.get(ask["id"], {}).get("chain_noted")
            if isinstance(noted, list) and noted:
                ask["chain_noted"] = list(noted)
        # A step the user cleared stays dropped until its id or name changes.
        dismissed = dict((old or {}).get("dismissed") or {})
        for cp in post.checkpoints:
            if cp.id in dismissed and dismissed[cp.id].get("name") != cp.name:
                del dismissed[cp.id]
        checkpoints = []
        pr_notes: list[str] = []
        for cp in post.checkpoints:
            prior = old_cps.get(cp.id) or by_id.get(cp.id) or {}
            cp, note = _check_pr_done(cp, prior, facts)
            if note:
                pr_notes.append(note)
            row = cp.model_dump()
            if not row.get("card_id") and prior.get("card_id") and prior.get("name") == cp.name:
                # A write that leaves the card out keeps the link a filing made (2026-12-11).
                row["card_id"] = prior["card_id"]
            for key in ("until_at", "pr"):
                if row.get(key) is None:
                    row.pop(key, None)  # the exception, not the rule; keep rows small
            if prior.get("pr_noted") and prior.get("name") == cp.name:
                row["pr_noted"] = True
            # Stamped when the id first appears; a step older than the stamp stays without.
            listed = prior.get("listed_at") if prior else now
            if listed is not None:
                row["listed_at"] = listed
            started, ended = prior.get("started_at"), prior.get("ended_at")
            if cp.owner in ("lead", "user"):
                if cp.state in ("running", "done") and started is None:
                    started = now
                if cp.state == "done":
                    ended = ended or now
                else:
                    ended = None
            elif cp.owner.startswith("pr:"):
                card = facts.prs.get(cp.owner[3:].lower())
                if cp.state == "running" and started is None:
                    started = now
                if card is not None and card.get("state") == "merged":
                    ended = card.get("merged_at") or ended or now
                elif cp.state == "done":
                    ended = ended or now
                elif card is not None:
                    ended = None
            if cp.state == "next" and prior.get("owner") == cp.owner and prior.get("seen_busy"):
                row["seen_busy"] = True
            if _is_user_step(row, cp.state) and cp.state not in _SETTLED:
                # A renamed step is a new ask: an answer to the old name must not tick it.
                same = prior.get("name") == cp.name
                row["waiting_at"] = (same and prior.get("waiting_at")) or now
            if prior.get("noted"):
                row["noted"] = True
            card_end = _card_settled_at(cp.card_id, prior, facts)
            if card_end is not None and cp.state not in _SETTLED and not _pr_open(cp.owner, facts):
                # The question card this step waits on is settled: keep the step done even
                # after the card record is dropped (48 hours, or an eviction).
                row["state"] = "done"
                row["card_id"] = cp.card_id or prior.get("card_id")
                row["card_settled_at"] = card_end
                started = started if started is not None else card_end
                ended = ended or card_end
            if cp.id in dismissed and row["state"] not in _SETTLED:
                # Dropped, or done when the owner pressed Done (``as: "done"``, 2026-12-11): the
                # agent still holds the step as open, and its next write must not reopen it.
                if dismissed[cp.id].get("state") == "done":
                    row["state"] = "done"
                    ended = ended or dismissed[cp.id].get("at") or now
                    started = started if started is not None else ended
                else:
                    row["state"] = "dropped"
                    ended = None
            checkpoints.append(row | {"started_at": started, "ended_at": ended})
        # Freeze a child's or helper's end at the first write that sees it done; clear it
        # when the step is no longer done.
        helpers = _match_helpers(checkpoints, facts)
        roles = _session_roles(checkpoints)
        last_of_owner = {c["owner"]: c["id"] for c in checkpoints if c["state"] != "dropped"}
        for row in checkpoints:
            kind, _, rest = row["owner"].partition(":")
            if kind not in ("session", "agent"):
                continue
            seen = _resolve(row, facts, helpers, roles)
            first, live = roles.get(row["id"], (True, False))
            pending = kind == "session" and row["state"] == "next" and not first
            if pending:
                if not live:
                    row.pop("seen_busy", None)  # an earlier step is open again
                elif (
                    rest in facts.children
                    and facts.children[rest].busy
                    and _settled_before(checkpoints, row, old_cps)
                ):
                    row["seen_busy"] = True
            done = seen["state"] == "done"
            if kind == "session" and not roles[row["id"]][0]:
                # A later step on a shared session: stamped like a lead-owned step.
                uncounted = pending and not row.get("seen_busy")
                if (
                    not uncounted
                    and seen["state"] in ("running", "done")
                    and row["started_at"] is None
                ):
                    row["started_at"] = now
            if kind == "session" and first and row["started_at"] is None:
                # Stored, so a finished step still in the list has a span (:func:`chat_spans`).
                child = facts.children.get(rest)
                row["started_at"] = _first_start(child, row, done) if child else None
            fact_end = seen["ended_at"]
            if kind == "session" and done and fact_end is None:
                # A step the lead closed itself still ends when its finished child did. Only
                # a session's last step: an earlier round ended before the child went on.
                child = facts.children.get(rest)
                if (
                    child is not None
                    and last_of_owner.get(row["owner"]) == row["id"]
                    and _child_state(child, "done") == "done"
                ):
                    fact_end = child.updated_at
            # A done step with no fact to date it (no matching helper, an earlier round,
            # no child found) ends at this write, as lead-owned steps do.
            ended = min(fact_end or now, now) if done else None
            if kind == "agent":
                prior, helper = old_cps.get(row["id"], {}), helpers.get(row["id"])
                # The model and effort are read while the helper runs; keep them for its run.
                for key in ("model", "effort"):
                    value = getattr(helper, key, None) or prior.get(key)
                    if value:
                        row[key] = value
                who = (row.get("model"), row.get("effort"))
                measured = _measured(prior, helper, done, row["kind"], now, who)
                if measured:
                    row["measured"] = measured
            start = seen["started_at"] if seen["started_at"] is not None else row["started_at"]
            row["ended_at"] = _not_before(ended, start)
        for row in checkpoints:
            note = _unlinked_pr_note(row)
            if note:
                pr_notes.append(note)
        replies = list(dict.fromkeys([*(old or {}).get("replies", []), *post.replies]))
        # An id that left the message window cannot be listed again, so it is let go. An
        # empty window may be a failed read: then every id is kept.
        window = {m.id for m in facts.messages}
        named = [i for i in (old or {}).get("auto_named") or [] if not window or i in window]
        filed = {a.get("message_id") for a in asks} | set(replies) | set(named)
        answered = [
            m
            for m in sorted(facts.messages, key=lambda m: m.at)
            if m.id in facts.answered and m.id not in filed
        ]
        record = {
            "user": (old or {}).get("user") or owner,
            "asks": asks,
            "checkpoints": checkpoints,
            "replies": replies[-MAX_REPLIES:],
            "finish_log": list((old or {}).get("finish_log", [])),
            "first_write_at": (old or {}).get("first_write_at") or now,
            "last_write_at": now,
        }
        added = [a["id"] for a in asks if a["id"] not in old_asks]
        was = reconcile(old, facts, now) if old else None
        kept = [e for e in pool if e["id"] not in new_ids]
        # The logs hold what the reader sees, the archive included.
        now_view = reconcile({**record, "finished": kept}, facts, now)
        if added and (was["finish_at"] if was else None) != now_view["finish_at"]:
            record["finish_log"].append(
                {
                    "at": now,
                    "ask": added[0],
                    "before": was["finish_at"] if was else None,
                    "after": now_view["finish_at"],
                }
            )
            record["finish_log"] = record["finish_log"][-MAX_FINISH_LOG:]
        # The machine finish keeps its own log: it moves on most writes and must not evict
        # the ask entries ``moved`` and ``added_min`` read, nor eat the record's size cap.
        machine_log = [e for e in (old or {}).get("machine_log", []) if isinstance(e, dict)]
        before_m = was["machine_finish_at"] if was else None
        if before_m != now_view["machine_finish_at"]:
            machine_log.append(
                {"at": now, "before": before_m, "after": now_view["machine_finish_at"]}
            )
        machine_log = machine_log[-MAX_MACHINE_LOG:]
        ask_for = _newly_unasked(now_view, checkpoints)
        # The cap is on what the caller wrote: the server's own marks must not refuse a record
        # that saved before they existed.
        chain_note = _chain_note(now_view, asks)
        sent = [{k: v for k, v in c.items() if k not in _OWN_MARKS} for c in checkpoints]
        plain = [{k: v for k, v in a.items() if k not in _OWN_MARKS} for a in asks]
        measured_as = {**record, "asks": plain, "checkpoints": sent}
        size = len(json.dumps(measured_as, separators=(",", ":")).encode())
        if size > MAX_RECORD_BYTES:
            raise RecordTooLarge(
                f"the progress record would be {size} bytes, over the {MAX_RECORD_BYTES} byte "
                "limit: shorten ask titles and checkpoint names, drop finished steps (the "
                "server keeps them), or send fewer replies"
            )
        record["finished"] = kept
        record["machine_log"] = machine_log
        # ``auto_named`` counts toward the size, but never refuses a write: what does not fit
        # is not stored, so it stays listed and is not named.
        ids = named + [m.id for m in answered]
        while ids and size + len(json.dumps({"auto_named": ids}, separators=(",", ":"))) - 1 > (
            MAX_RECORD_BYTES
        ):
            ids.pop()
        if ids:
            record["auto_named"] = ids
        stored = set(ids)
        auto_placed = [{"id": m.id, "text": m.text} for m in answered if m.id in stored]
        if dismissed:
            record["dismissed"] = dict(list(dismissed.items())[-MAX_DISMISSED:])
        sessions[session_id] = record
        if len(sessions) > MAX_SESSIONS:
            others = sorted(
                (k for k in sessions if k != session_id),
                key=lambda k: (
                    sessions[k].get("last_write_at") or sessions[k].get("first_write_at") or 0
                ),
            )
            for key in others[: len(sessions) - MAX_SESSIONS]:
                sessions.pop(key, None)
        return {
            **record,
            "ask_for": ask_for,
            "auto_placed": auto_placed,
            "pr_note": " ".join(pr_notes) or None,
            "chain_note": chain_note,
        }


def _check_pr_done(
    cp: CheckpointIn, prior: Mapping[str, Any], facts: Facts
) -> tuple[CheckpointIn, str | None]:
    """A ``pr:`` step written ``done``: refused while its pull request is open, and said when
    the pull request cannot be checked. Answers the step to store and the note, if any."""
    kind, _, ref = cp.owner.partition(":")
    if kind != "pr" or cp.state != "done":
        return cp, None
    pr_state = (facts.prs.get(ref.lower()) or {}).get("state")
    if _pr_open(cp.owner, facts):
        was = prior.get("state")
        kept = was if was and was != "done" else "running"
        return cp.model_copy(update={"state": kept}), (
            f"{cp.id} was not marked done: {ref} is still open. It ticks itself when the "
            "pull request merges."
        )
    if pr_state is None and prior.get("state") != "done":
        return cp, f"{cp.id} is marked done, but {ref} could not be checked."
    return cp, None


def _pr_open(owner: str, facts: Facts) -> bool:
    """Whether *owner* is a pull request the facts show still open: its step is not done,
    whatever else says so (a write, an answered card)."""
    kind, _, ref = owner.partition(":")
    return kind == "pr" and (facts.prs.get(ref.lower()) or {}).get("state") == "open"


def _unlinked_pr_note(row: dict[str, Any]) -> str | None:
    """The note for an open lead step whose name says ``PR n`` with no link to it, once in
    the step's life; marks the row ``pr_noted``."""
    found = _NAMES_PR.search(row["name"])
    if (
        not found
        or row["owner"] != "lead"
        or row["state"] in _SETTLED
        or row.get("pr")
        or row.get("pr_noted")
    ):
        return None
    row["pr_noted"] = True
    return (
        f"{row['id']} names PR {found[1]} but will not close when it merges: set pr on the "
        "step, or owner pr:<owner/repo#n> if the step is the merge itself."
    )


def _newly_unasked(
    view: Mapping[str, Any], checkpoints: list[dict[str, Any]]
) -> list[tuple[str, str]]:
    """The open steps of the user's own with no real question, as ``(id, name)``, that no
    earlier write named; marks each stored row ``noted``. A step still behind open work is
    named too: the lead may not write again, and the step would stay waiting unasked."""
    rows = {cp["id"]: cp for ask in view.get("asks", []) for cp in ask["checkpoints"]}
    found = []
    for row in checkpoints:
        seen = rows.get(row["id"])
        if row.get("noted") or not seen or not seen.get("unasked"):
            continue
        if str(row.get("owner") or "").startswith("pr:"):
            continue  # a merge wait is never a question to file
        if seen["state"] in (*_SETTLED, "parked"):
            continue
        row["noted"] = True
        found.append((row["id"], row["name"]))
    return found


def _noted(ask: Mapping[str, Any]) -> list[str]:
    """The step ids already noted for *ask*; a stored value that is no list counts as none."""
    noted = ask.get("chain_noted")
    return list(noted) if isinstance(noted, list) else []


def _chain_note(view: Mapping[str, Any], asks: list[dict[str, Any]]) -> str | None:
    """What to say about open build or fix steps with no open step after them (by ``after``),
    so nothing listed checks or merges them. Each step is named once: its id is kept in its
    ask's ``chain_noted``."""
    steps = {r["id"]: (ask["id"], r) for ask in view.get("asks", []) for r in ask["checkpoints"]}
    followed: set[str] = set()
    todo = [d for _, r in steps.values() if r["state"] not in _SETTLED for d in r.get("after", [])]
    while todo:
        cid = todo.pop()
        if cid in steps and cid not in followed:
            followed.add(cid)
            todo.extend(steps[cid][1].get("after", []))
    by_ask = {ask["id"]: ask for ask in asks}
    found = []
    for cid, (ask_id, row) in steps.items():
        ask = by_ask.get(ask_id)
        if (
            ask is None
            or cid in followed
            or cid in _noted(ask)
            or row["state"] in _SETTLED
            or row["kind"] not in ("build", "fix")
            or row["owner"].startswith("pr:")
        ):
            continue
        ask["chain_noted"] = [*_noted(ask), cid]
        found.append(f"{cid} ({row['name']})")
    if not found:
        return None
    return (
        f"Nothing listed checks or merges: {'; '.join(found)}. The finish only counts listed "
        "steps, so add each ask's remaining review, fix round, CI check, merge and live check."
    )


def question_note(steps: list[tuple[str, str]]) -> str:
    """What the write's answer tells the lead about steps :func:`write_record` listed."""
    named = "; ".join(f"{cid} ({name})" for cid, name in steps)
    return (
        f"Shown as waiting, not as on the user, because no open question is behind: {named}. "
        "File each question with ask_later, once the work it follows is done, and name its "
        "card_id on the step. A step that is not the user's to do takes owner lead, kind wait."
    )


def _card_settled_at(card_id: str | None, prior: Mapping[str, Any], facts: Facts) -> float | None:
    """When the card a step names settled: from the live card, else from the stamp an earlier
    write or :func:`freeze_card_steps` left on the step. A write that leaves ``card_id`` out
    keeps a frozen step done; only a different ``card_id`` unfreezes it."""
    if card_id:
        seen = facts.cards.get(card_id)
        if seen is not None:
            return seen
    if prior.get("card_settled_at") is not None and card_id in (None, prior.get("card_id")):
        return float(prior["card_settled_at"])
    return None


def freeze_settled_steps(
    state: Any, session_id: str, record: Mapping[str, Any], facts: Facts
) -> int:
    """Save the tick of every step the record still holds open whose card the facts show
    settled, so it outlives the card record. The retry for a freeze that failed when the card
    was answered. Returns how many card ids were frozen."""
    frozen = 0
    for cp in (record or {}).get("checkpoints") or []:
        card_id = cp.get("card_id")
        when = facts.cards.get(card_id) if card_id else None
        if when is not None and cp.get("state") not in _SETTLED:
            frozen += freeze_card_steps(state, session_id, card_id, when)
    return frozen


def freeze_card_steps(state: ProgressState, session_id: str, card_id: str, when: float) -> int:
    """Mark every open step of *session_id*'s record that names *card_id* done at *when*, in
    the stored record: the tick then survives the card record being dropped. Answers how many
    steps changed."""
    changed = 0
    with state.locked() as data:
        record = data["sessions"].get(session_id)
        if not isinstance(record, dict):
            return 0
        for cp in record.get("checkpoints", []):
            if cp.get("card_id") != card_id or cp.get("state") in _SETTLED:
                continue
            if str(cp.get("owner")).startswith("pr:"):
                continue  # the pull request decides; no PR state is known here
            cp["state"] = "done"
            cp["card_settled_at"] = when
            cp["started_at"] = cp.get("started_at") or when
            cp["ended_at"] = cp.get("ended_at") or when
            changed += 1
    return changed


def link_step_card(state: ProgressState, session_id: str, step_id: str, card_id: str) -> bool:
    """Name *card_id* on the open user step *step_id* of *session_id* when it has no card yet
    (``ask_later``'s ``step_id``); ``False`` when there is no such step, it is settled, not the
    user's, or already names a card."""
    with state.locked() as data:
        record = data["sessions"].get(session_id)
        if not isinstance(record, dict):
            return False
        for cp in record.get("checkpoints", []):
            if cp.get("id") != step_id:
                continue
            if cp.get("state") in _SETTLED or cp.get("owner") != "user" or cp.get("card_id"):
                return False
            cp["card_id"] = card_id
            return True
    return False


def unlinked_user_steps(state: ProgressState, session_id: str) -> list[dict[str, str]]:
    """The open user steps of *session_id* that name no card, as ``{id, name}``."""
    record = read_record(state, session_id) or {}
    return [
        {"id": cp["id"], "name": cp.get("name", "")}
        for cp in record.get("checkpoints", [])
        if cp.get("owner") == "user" and cp.get("state") not in _SETTLED and not cp.get("card_id")
    ]


def find_step(
    state: ProgressState, session_id: str, step_id: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """``(stored step, its dismiss tombstone)`` of *session_id*'s record, ``None`` for each
    that is not there."""
    record = read_record(state, session_id) or {}
    step = next((c for c in record.get("checkpoints", []) if c.get("id") == step_id), None)
    return step, (record.get("dismissed") or {}).get(step_id)


def dismiss_step(
    state: ProgressState,
    session_id: str,
    step_id: str,
    name: str,
    reason: str,
    now: float,
    *,
    done: bool = False,
) -> bool:
    """Drop an open step and leave a tombstone that later writes respect; ``False`` when the
    step is gone, already settled or no longer called *name* (a write renamed it after the
    caller read it, so it is another step)."""
    with state.locked() as data:
        record = data["sessions"].get(session_id)
        if not isinstance(record, dict):
            return False
        for cp in record.get("checkpoints", []):
            if cp.get("id") != step_id or cp.get("state") in _SETTLED or cp.get("name") != name:
                continue
            tomb = {"name": cp.get("name"), "reason": reason, "at": now}
            if done:
                cp["state"] = "done"
                cp["started_at"] = cp.get("started_at") or now
                cp["ended_at"] = now
                tomb["state"] = "done"
            else:
                cp["state"] = "dropped"
                cp["ended_at"] = None
            record.setdefault("dismissed", {})[step_id] = tomb
            return True
    return False


def message_text(data: Any) -> str:
    """A message's text blocks, one per line, so a marker ending a block still ends a line."""
    return "\n".join(
        block["text"]
        for block in getattr(data, "content", None) or []
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    )


def delivered_items(store: Any, session_id: str, since: float, pages: int = MESSAGE_PAGES) -> list:
    """The stored user messages at or after *since*, newest first, harness-stamped ones left
    out. Whole items, so a reader can also check who wrote each one."""
    from ae_omni_policies.router import _is_injected

    found: list[Any] = []
    after: str | None = None
    floor = int(since)  # item times are whole seconds
    for _ in range(pages):
        page = store.list_items(session_id, limit=100, after=after, order="desc", type="message")
        for item in page.data:
            if float(getattr(item, "created_at", 0) or 0) < floor:
                return found
            data = getattr(item, "data", None)
            if getattr(data, "role", None) == "user" and not _is_injected(data):
                found.append(item)
        if not page.has_more or not page.last_id:
            break
        after = page.last_id
    return found


def texts_of(items: Iterable[Any]) -> list[tuple[float, str]]:
    """``(time, whole text)`` per item. :func:`new_messages` keeps only a snippet, and the
    marker that says what a message answers sits at the end of a line."""
    return [
        (float(getattr(item, "created_at", 0) or 0), message_text(item.data)) for item in items
    ]


def delivered_texts(
    store: Any, session_id: str, since: float, pages: int = MESSAGE_PAGES
) -> list[tuple[float, str]]:
    return texts_of(delivered_items(store, session_id, since, pages))


def answered_by(texts: list[tuple[float, str]], markers: Collection[str], since: float) -> bool:
    """Whether a message at or after *since* carries one of *markers* as an answer
    (:func:`card_markers.markers_in`). With no *since* nothing counts, because step ids are
    reused from one ask to the next."""
    from ae_omni_policies.card_markers import markers_in

    return bool(since) and any(
        at >= int(since) and not markers_in(text).isdisjoint(markers) for at, text in texts
    )


def user_step_sessions(state: ProgressState) -> list[str]:
    """Sessions whose stored record might hold a step the user can act on: an open step owned
    by ``user`` or marked ``needs_you``. The waiting list reconciles each of them."""
    data = state.snapshot()[0]
    return [
        session_id
        for session_id, record in data["sessions"].items()
        if isinstance(record, dict)
        and any(
            cp.get("state") not in _SETTLED
            and (cp.get("owner") == "user" or cp.get("state") == "needs_you")
            for cp in record.get("checkpoints", [])
        )
    ]


def pr_step_sessions(state: ProgressState) -> list[str]:
    """Sessions whose stored record holds an open step waiting on a pull request merge (owner
    ``pr:<owner/repo#n>``, kind ``wait``): the waiting list offers the owner's Merge for me on
    them (2026-12-11)."""
    data = state.snapshot()[0]
    return [
        session_id
        for session_id, record in data["sessions"].items()
        if isinstance(record, dict)
        and any(
            cp.get("state") not in _SETTLED
            and cp.get("kind") == "wait"
            and str(cp.get("owner") or "").startswith("pr:")
            for cp in record.get("checkpoints", [])
        )
    ]


def pr_merge_steps(view: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The open pull request merge waits a reconciled *view* holds that are reachable now (every
    step they wait on settled), as ``{id, name, at, pr, merging, getting_ready}`` newest first,
    ``pr`` the ``owner/repo#n`` from the step's owner, ``merging`` when the owner's yes is in at
    its head and ``getting_ready`` when it cannot merge yet (both listed, never
    counted). The step's text is the agent's: the waiting list shows the pull
    request's facts from the server's own read beside it, never from it."""
    rows = {cp["id"]: cp for ask in view.get("asks", []) for cp in ask.get("checkpoints", [])}
    ask_at = {ask["id"]: ask.get("at") or 0.0 for ask in view.get("asks", [])}
    found = []
    for cp in rows.values():
        owner = str(cp.get("owner") or "")
        if cp["state"] in _SETTLED or cp.get("kind") != "wait" or not owner.startswith("pr:"):
            continue
        if cp.get("unasked") and not (cp.get("merging") or cp.get("getting_ready")):
            continue
        if any(rows[d]["state"] not in _SETTLED for d in cp.get("after") or [] if d in rows):
            continue
        at = cp.get("waiting_since") or cp.get("started_at") or ask_at.get(cp["ask"]) or 0.0
        found.append(
            {
                "id": cp["id"],
                "name": cp["name"],
                "at": at,
                "pr": owner[3:],
                "merging": bool(cp.get("merging")),
                "getting_ready": bool(cp.get("getting_ready")),
            }
        )
    return sorted(found, key=lambda step: step["at"], reverse=True)


def actionable_user_steps(
    view: Mapping[str, Any], open_card_ids: Collection[str] = ()
) -> list[dict[str, Any]]:
    """The user steps a reconciled *view* says the person can act on now, as
    ``{id, name, at}``, newest first: the ``on_you_now`` rule (an open step the user holds,
    a real question behind it, every step it waits on settled), ``at`` the time it has waited
    since. A step whose ``card_id`` names one of *open_card_ids* is
    left out, because that card is listed on its own; a pull request the user must merge is
    left out too (the merges are listed). *open_card_ids* are the open cards of this session."""
    rows = {cp["id"]: cp for ask in view.get("asks", []) for cp in ask.get("checkpoints", [])}
    ask_at = {ask["id"]: ask.get("at") or 0.0 for ask in view.get("asks", [])}
    found = []
    for cp in rows.values():
        if cp["state"] in _SETTLED or cp["owner"].startswith("pr:"):
            continue
        if cp.get("unasked") or not _is_user_step(cp, cp["state"]):
            continue
        if any(rows[d]["state"] not in _SETTLED for d in cp.get("after") or [] if d in rows):
            continue
        if cp.get("card_id") and cp["card_id"] in open_card_ids:
            continue
        at = cp.get("waiting_since") or cp.get("started_at") or ask_at.get(cp["ask"]) or 0.0
        found.append({"id": cp["id"], "name": cp["name"], "at": at})
    return sorted(found, key=lambda step: step["at"], reverse=True)


def _finished_pool(
    old: Mapping[str, Any] | None,
    old_asks: Mapping[str, Any],
    new_ids: set[str],
    facts: Facts,
    now: float,
    needed: Collection[str] = (),
) -> list[dict[str, Any]]:
    """The old record's ``finished`` plus its steps the new write drops that are done, newest
    first. A new list: the stored one is never changed.

    Pruned to :data:`FINISHED_KEEP_S` and the newest :data:`MAX_FINISHED`; an entry the write
    names in an ``after`` (*needed*) stays whatever its age, so a step waiting on it can
    always be written again; only such an entry older than 48 hours is outside the cap (a
    younger one counts against it like any other).

    "Done" is :func:`_resolve` on the old step (a merged pull request, a finished helper),
    not the stored state, which only the lead's own steps carry. A step dropped while open
    is not kept.
    """
    old_cps = list((old or {}).get("checkpoints", []))
    helpers, roles = _match_helpers(old_cps, facts), _session_roles(old_cps)
    pool = [dict(e) for e in (old or {}).get("finished", []) if isinstance(e, dict)]
    for cp in old_cps:
        if cp["id"] in new_ids:
            continue
        row = _resolve(cp, facts, helpers, roles)
        if row["state"] != "done":
            continue
        entry = {
            "id": cp["id"],
            "ask": cp["ask"],
            "ask_title": old_asks.get(cp["ask"], {}).get("title", ""),
            "name": cp["name"],
            "owner": cp["owner"],
            "owner_label": row["owner_label"],
            "kind": cp["kind"],
            "started_at": row["started_at"],
            "ended_at": min(row["ended_at"] or cp.get("ended_at") or now, now),
        }
        if cp.get("noted"):
            entry["noted"] = True  # a step written again is not asked about twice
        if cp.get("listed_at") is not None:
            entry["listed_at"] = cp["listed_at"]  # nor counted as added again
        if cp.get("until_at"):
            entry["until_at"] = cp["until_at"]  # a scheduled step's span is never a sample
        # The helper's own measured run (identity, model, effort) travels with the step, so
        # a later view still sizes from it; a step with none is never a sample.
        if cp["owner"].startswith("agent:"):
            who = (cp.get("model"), cp.get("effort"))
            run = _measured(cp, helpers.get(cp["id"]), True, cp["kind"], now, who)
            if run:
                entry["measured"] = run
        pool.append(entry)
    pool.sort(key=lambda e: -(e.get("ended_at") or 0))
    recent = [e for e in pool if (e.get("ended_at") or 0) >= now - FINISHED_KEEP_S]
    kept = {e["id"] for e in recent[:MAX_FINISHED]}
    return [e for e in pool if e["id"] in kept or e["id"] in needed]


def _measured(
    prior: Mapping[str, Any],
    helper: Helper | None,
    done: bool,
    kind: str,
    now: float,
    who: tuple[str | None, str | None] = (None, None),
) -> dict[str, Any] | None:
    """The finished helper run behind a done step, both times from the helper's row; the
    first one stored for a helper stays, with the step's kind then (later label changes move
    the row's end, and a later change of the step's kind must not move an old run). A row
    idle for less than :data:`MEASURE_GRACE_S` is not stored yet. *who* is the model and
    effort the step kept from its running helper."""
    if not done:
        return None
    held = prior.get("measured")
    if helper is None or (held and held["helper"] == helper.id):
        return held
    if helper.running or helper.ended_at is None or helper.ended_at <= helper.started_at:
        return None
    if now - helper.ended_at < MEASURE_GRACE_S:
        return None
    run = {"helper": helper.id, "kind": kind, "start": helper.started_at, "end": helper.ended_at}
    model, effort = helper.model or who[0], helper.effort or who[1]
    if model:
        run["model"] = model
    if effort:
        run["effort"] = effort
    return run


# ---------------------------------------------------------------------------
# Learned sizes


def model_family(model: Any) -> str | None:
    """``"opus"`` for ``"claude-opus-5-5"`` or ``"opus"``: the family a learned key names.

    An Agent call names a family and a session row a full model id, so both read the same.
    Any other model name is kept, lower-cased; no name is ``None``.
    """
    if not isinstance(model, str) or not model.strip():
        return None
    name = model.strip().lower()
    return next((family for family in _FAMILIES if family in name), name)


def _effort_of(effort: Any) -> str | None:
    """A named effort, lower-cased; ``"default"`` (an effort reset) names none."""
    name = effort.strip().lower() if isinstance(effort, str) else ""
    return name if name and name != "default" else None


def size_keys(kind: str, model: str | None = None, effort: str | None = None) -> list[str]:
    """The learned-table keys for a step, most specific first: ``build/opus/high``,
    ``build/opus``, ``build``. Effort counts only with a model."""
    keys = [kind]
    if model:
        keys.insert(0, f"{kind}/{model}")
        if effort:
            keys.insert(0, f"{kind}/{model}/{effort}")
    return keys


def _percentile(values: list[float], pct: int) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[pct - 1]


def _learned_table(
    samples: Mapping[str, list[tuple[float, float]]],
    need: int = LEARN_MIN_SAMPLES,
    cap: int = MAX_SIZE_MIN,
) -> dict[str, int]:
    """``{key: minutes}`` from ``{key: [(when, seconds)]}``: for each key with at least
    *need*, the :data:`LEARN_PERCENTILE` of its newest :data:`LEARN_KEEP`
    under the key and the :data:`OVER_PERCENTILE` under :data:`OVER_PREFIX` plus the key,
    whole minutes rounded up (1 to *cap*)."""
    out = {}
    for key, runs in samples.items():
        newest = [seconds for _, seconds in sorted(runs, reverse=True)[:LEARN_KEEP]]
        if len(newest) < need:
            continue
        for prefix, pct in (("", LEARN_PERCENTILE), (OVER_PREFIX, OVER_PERCENTILE)):
            minutes = math.ceil(_percentile(newest, pct) / 60)
            out[prefix + key] = min(max(minutes, 1), cap)
    return out


def _span_class(cp: Mapping[str, Any]) -> str | None:
    """``session/<kind>``, ``pr/check`` or ``lead/check``: the steps no helper run measures,
    sized by the spans of finished steps of the same class; ``None`` for every other step."""
    owner, kind = str(cp.get("owner")), cp.get("kind")
    if owner.startswith("session:"):
        return f"session/{kind}" if kind in SEED_SIZES_MIN else None
    if kind != "check":
        return None
    if owner.startswith("pr:"):
        return "pr/check"
    return "lead/check" if owner == "lead" else None


def _span_sizes(records: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """Minutes per :func:`_span_class`, from the finished steps of *records* (checkpoints and
    ``finished``) that carry the server's own start and end, once :data:`SPAN_MIN_SAMPLES`
    exist. Wall time, idle included: it is what the person waits. A step tied to a scheduled
    time (``until_at``) measures the schedule, so it is left out."""
    samples: dict[str, list[tuple[float, float]]] = {}
    for held in records:
        for step in [*held.get("checkpoints", []), *held.get("finished", [])]:
            if not isinstance(step, dict) or step.get("until_at"):
                continue
            key = _span_class(step)
            start, end = step.get("started_at"), step.get("ended_at")
            if key is None or step.get("state") in ("dropped", "parked"):
                continue
            if start is not None and end is not None and end > start:
                samples.setdefault(key, []).append((end, end - start))
    return _learned_table(samples, SPAN_MIN_SAMPLES, SPAN_MAX_MIN)


def chat_spans(record: Mapping[str, Any]) -> dict[str, int]:
    """:func:`_span_sizes` of this chat alone, under :data:`CHAT_PREFIX`."""
    return {CHAT_PREFIX + key: minutes for key, minutes in _span_sizes([record]).items()}


def learned_sizes(state: ProgressState, now: float, owner: str | None = None) -> dict[str, int]:
    """Minutes per key for *owner*, from helper runs, and apart from those, from the spans of
    *owner*'s finished steps under their own keys (:func:`_span_sizes`); the answer holds
    keys and numbers.

    A run counts under its kind, under its kind and model family, and under its kind, model
    and effort when the run names them (:func:`size_keys`), so a step finds the most specific
    key with enough runs. Two sources: finished ``agent:`` checkpoints of *owner*'s own
    records (a record with no stored owner is skipped: a checkpoint's kind is what its writer
    said it was), and the run log's ``subagent`` rows, which carry the Agent call's model and
    effort. A log line that names another user is skipped; a line that names none stays
    pooled, since its role and seconds are the server's own measure. A helper any line marks
    hung (:data:`preset_stats.MIN_HANG_RULE` on) did not finish cleanly and is left out; the
    log has no other unfinished mark.

    A child session's span is its whole life, idle time included, and a lead or user step's
    times are write times, so none of those is ever a helper sample. A helper listed on several log
    lines (a lead that ended again) or in both sources counts once.
    """
    # helper -> (kind, when, seconds, model, effort)
    runs: dict[object, tuple[str, float, float, str | None, str | None]] = {}
    viewer = owner or LOCAL_USER
    hung: set[object] = set()
    since = now - LEARN_LOG_DAYS * 86400
    lines = preset_stats._read_jsonl(preset_runs.log_path())[-LEARN_LOG_ROWS:]
    for n, line in enumerate(lines):
        at = preset_stats._num(line.get("at"))
        if at is None or at < since or (line.get("user") or viewer) != viewer:
            continue
        rule = preset_stats._num(line.get("hang_rule")) or 0
        for i, agent in enumerate(preset_stats._agents(line)):
            if agent.get("kind") != "subagent":
                continue
            kind = _ROLE_KINDS.get(str(agent.get("role")))
            seconds = preset_stats._num(agent.get("seconds"))
            if kind is None or seconds is None or seconds <= 0:
                continue
            key = agent.get("session") or (n, i)
            if agent.get("hung") and rule >= preset_stats.MIN_HANG_RULE:
                hung.add(key)
            # The first line is nearest the run's end; the last one has its final length.
            when = runs[key][1] if key in runs else at
            model, effort = model_family(agent.get("model")), _effort_of(agent.get("effort"))
            runs[key] = (kind, when, seconds, model, effort)
    with state.locked() as data:
        mine = [held for held in data["sessions"].values() if held.get("user") == viewer]
        stepped = [
            {key: [dict(s) for s in held.get(key, []) if isinstance(s, dict)]}
            for held in mine
            for key in ("checkpoints", "finished")
        ]
        for held in mine:
            for step in held.get("checkpoints", []):
                run = step.get("measured")
                if not run or run.get("kind") not in SEED_SIZES_MIN:
                    continue
                logged = runs.get(run["helper"])
                model = model_family(run.get("model")) or (logged[3] if logged else None)
                effort = _effort_of(run.get("effort")) or (logged[4] if logged else None)
                seconds = run["end"] - run["start"]
                runs[run["helper"]] = (run["kind"], run["end"], seconds, model, effort)
    spans = _span_sizes(stepped)
    samples: dict[str, list[tuple[float, float]]] = {}
    for key, (kind, when, seconds, model, effort) in runs.items():
        if key in hung:
            continue
        for name in size_keys(kind, model, effort):
            samples.setdefault(name, []).append((when, seconds))
    return {**_learned_table(samples), **spans}


def chat_sizes(record: Mapping[str, Any]) -> dict[str, int]:
    """Minutes per key from this chat's own measured helper runs, under :data:`CHAT_PREFIX`.

    Only ``measured`` values count (a helper's own start and end, :func:`_measured`), from the
    record's checkpoints and from its ``finished`` archive, which carries a dropped step's
    ``measured`` with it (:func:`_finished_pool`). A write time is never a sample, as in
    :func:`learned_sizes`, and a helper counts once whatever its step was named or how many
    times it was archived. The same rule as :func:`learned_sizes` (:data:`LEARN_MIN_SAMPLES`,
    :data:`LEARN_PERCENTILE`, :func:`size_keys`), so a chat of long builds sizes its next
    build by them, not by the box's typical one.
    """
    runs: dict[object, tuple[str, float, float, str | None, str | None]] = {}
    held = [*record.get("checkpoints", []), *record.get("finished", [])]
    for step in held:
        run = step.get("measured") if isinstance(step, dict) else None
        if not run or run.get("kind") not in SEED_SIZES_MIN:
            continue
        model, effort = model_family(run.get("model")), _effort_of(run.get("effort"))
        runs[run["helper"]] = (run["kind"], run["end"], run["end"] - run["start"], model, effort)
    samples: dict[str, list[tuple[float, float]]] = {}
    for kind, when, seconds, model, effort in runs.values():
        for name in size_keys(kind, model, effort):
            samples.setdefault(name, []).append((when, seconds))
    return {CHAT_PREFIX + key: minutes for key, minutes in _learned_table(samples).items()}


# ---------------------------------------------------------------------------
# Facts read at view time


@dataclass
class Child:
    id: str
    title: str
    status: str | None
    busy: bool
    archived: bool
    created_at: float
    updated_at: float
    count: tuple[int, int] | None = None  # (done, total)
    model: str | None = None  # :func:`model_family`
    effort: str | None = None
    waiting: bool = False  # not busy, but work of its own (shell, agent, CI, wake) is going


@dataclass
class Helper:
    id: str
    description: str
    running: bool
    started_at: float
    ended_at: float | None
    model: str | None = None  # :func:`model_family` of the Agent call's model
    effort: str | None = None


@dataclass
class Message:
    id: str
    at: float
    text: str


@dataclass(frozen=True)
class Questions:
    """What a chat is really asking the user right now."""

    cards: Mapping[str, float] = field(default_factory=dict)  # open card id -> asked at
    popup: bool = False  # a pop-up is open in the chat (a helper's mirrored one counts)
    # ``owner/repo#n`` of the chat's merge waits the owner can press Merge on (2026-12-12);
    # ``None`` when that cannot be read, so every reachable merge wait counts as before.
    merges: frozenset[str] | None = None
    # Of the merge waits, those whose Merge for me yes is in at the pull request's current head
    # (2026-12-14): never in ``merges``, they count and draw as merging when green.
    merging: frozenset[str] = frozenset()
    # Of the merge waits, those that cannot merge yet (``look_merge.step_waits``: a draft, a check
    # to pass, a review to record): never in ``merges``, on no one until they are ready or stall.
    getting_ready: frozenset[str] = frozenset()
    # Of ``cards``, those whose answer or dismissal sits in the answer queue (2026-12-15): the
    # owner has acted, so a step waiting on one is not on them, but a question *was* asked, so
    # the step is never reported as unasked (the chat is not told to file it again).
    queued: frozenset[str] = frozenset()
    # Of ``cards``, the look cards with nothing the owner can press yet (2026-12-23): also in
    # ``queued``, and a merge wait on one is getting ready with it.
    resting: frozenset[str] = frozenset()


def open_questions(session_id: str) -> Questions | None:
    """The chat's open question cards and whether a pop-up is open in it; ``None`` when that
    cannot be read, so the caller counts every user step rather than hide a real one.

    Pop-ups are read from the server's in-memory index, which lives and dies with the parked
    pop-up itself.
    """
    try:
        from omnigent.runtime import pending_elicitations

        from ae_omni_policies import answer_queue  # late: it imports modules that read this one

        # A card whose answer or dismissal sits in the server's answer queue (the chat was busy)
        # is still open until the batch posts, but the owner has acted: a step waiting on it
        # stops reading "on you" (2026-12-15) without ever reading as unasked.
        queued = {
            item
            for item, entry in answer_queue.by_item(cards.shared_state())[0].items()
            if entry.get("kind") in ("answer", "dismiss")
        }
        mine = {
            card["id"]: card["asked_at"]
            for card in cards.open_cards(cards.shared_state(), strict=True)
            if card["session_id"] == session_id
        }
        popup = any(
            pending_elicitations.count_for(key) for key in (session_id, f"conv_{session_id}")
        )
    except Exception:  # noqa: BLE001 (an unreadable source must not hide what waits)
        _logger.warning("progress: could not read %s's questions", session_id, exc_info=True)
        return None
    return Questions(mine, popup, queued=frozenset(queued & set(mine)))


@dataclass
class Facts:
    children: dict[str, Child] = field(default_factory=dict)
    helpers: list[Helper] = field(default_factory=list)  # oldest first
    prs: dict[str, dict[str, Any]] = field(default_factory=dict)  # "owner/repo#n" (lower)
    messages: list[Message] = field(default_factory=list)  # user messages, newest first
    replies_at: list[float] = field(default_factory=list)  # assistant message times
    # :func:`answered_messages`, read only for a write
    answered: set[str] = field(default_factory=set)
    todos: list[dict[str, Any]] = field(default_factory=list)
    sizes: dict[str, int] = field(default_factory=dict)  # :func:`learned_sizes`
    lead_model: str | None = None  # :func:`model_family` of the lead's own model
    lead_effort: str | None = None
    # settled card id -> when, this session's cards only (a step never ticks on another chat's)
    cards: dict[str, float] = field(default_factory=dict)
    # :func:`open_questions`, read per view and never held with the other facts; ``None`` when
    # not read, and every user step then counts.
    questions: Questions | None = None


def _busy(conv: Any) -> bool:
    try:
        return deploy_wrapup.session_state(conv) == "busy"
    except Exception:  # noqa: BLE001 (liveness is a hint; a failed read reads idle)
        return False


def _todo_count(todos: Any) -> tuple[int, int] | None:
    if not isinstance(todos, list) or not todos:
        return None
    done = sum(1 for t in todos if isinstance(t, dict) and t.get("status") == "completed")
    return done, len(todos)


def _record_count(record: Mapping[str, Any] | None) -> tuple[int, int] | None:
    if not record:
        return None
    cps = [c for c in record.get("checkpoints", []) if c.get("state") not in _NOT_COUNTED]
    if not cps:
        return None
    return sum(1 for c in cps if c.get("state") == "done"), len(cps)


def _is_native(row: Any) -> bool:
    row_labels = getattr(row, "labels", None) or {}
    return (
        getattr(row, "kind", None) == "sub_agent"
        or preset_runs._NATIVE_CALL_ID in row_labels
        or preset_runs._NATIVE_DESCRIPTION in row_labels
    )


def cached_pr_states(sessions: set[str]) -> dict[str, dict[str, Any]]:
    """Pull request cards already held by :mod:`prs` that one of *sessions* tracks.

    Never a GitHub call. The card cache is global, so a card is used only when a held
    tracked-PR scan shows the lead or one of its children tracking that pull request. A pull
    request merged before the server started has no card; the merge watcher's record stands in.
    """
    trackers = prs.cached_trackers()
    out: dict[str, dict[str, Any]] = {}
    for (repo, number), (_, card) in list(prs._cards.items()):
        if not trackers.get((repo.lower(), number), set()) & sessions:
            continue
        out[f"{repo}#{number}".lower()] = {
            "state": card.get("state"),
            "draft": bool(card.get("draft")),
            "title": card.get("title"),
            "merged_at": _epoch(card.get("merged_at")),
            "ci_pending": (card.get("ci") or {}).get("pending") or 0,
        }
    for (repo, number), tracking in trackers.items():
        key = f"{repo}#{number}".lower()
        record = prs.known_merged(repo, number) if key not in out and tracking & sessions else None
        if record is not None:
            out[key] = {
                "state": "merged",
                "draft": False,
                "title": record.title,
                # The watcher's time is when it noticed, close to the merge only when it saw the
                # change (it then wrote a note). Else none: the step keeps the end it has.
                "merged_at": record.settled_at if record.note else None,
                "ci_pending": 0,
            }
    return out


def _epoch(stamp: Any) -> float | None:
    """GitHub's ISO time as epoch seconds, ``None`` when absent or unreadable."""
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except (TypeError, ValueError):
        return None


def _texts(data: Any) -> str:
    return " ".join(
        block["text"]
        for block in getattr(data, "content", None) or []
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    )


def backgrounded_calls(
    store: Any, session_id: str, wanted: set[str], now: float, pages: int = NOTICE_PAGES
) -> set[str]:
    """The *wanted* Agent call ids whose newest task notification says the helper stopped
    with background work of its own still running: the harness reports it completed, but
    its report is still to come. A notice older than :data:`BACKGROUND_HOLD_S` no longer
    holds. Only a harness-stamped item counts, never text the owner typed.

    Reads the lead's messages newest first, apart from the unplaced-message window, and
    stops once every wanted call has its newest notice, at the hold, or after *pages* pages.
    """
    from ae_omni_policies.router import _is_injected

    out: set[str] = set()
    seen: set[str] = set()
    after: str | None = None
    for _ in range(pages):
        page = store.list_items(session_id, limit=100, after=after, order="desc", type="message")
        for item in page.data:
            if float(getattr(item, "created_at", 0) or 0) < now - BACKGROUND_HOLD_S:
                return out
            data = getattr(item, "data", None)
            if getattr(data, "role", None) != "user" or not _is_injected(data):
                continue
            text = _texts(data).lstrip()
            call = _NOTIFICATION_CALL.search(text[:2000])
            if not text.startswith("<task-notification>") or not call or call[1] in seen:
                continue
            seen.add(call[1])  # newest first: an older notice never overrides
            if call[1] in wanted and _BACKGROUND_SUMMARY.search(text):
                out.add(call[1])
            if wanted <= seen:
                return out
        if not page.has_more or not page.last_id:
            break
        after = page.last_id
    return out


def item_markers(
    session_id: str,
    record: Mapping[str, Any] | None,
    wait_s: float | None = None,  # noqa: ARG001 (a read never waits)
) -> set[str]:
    """The endings of a line that answers a step of *record* or a question card of this chat
    (``[step id]``, ``[card id]``, ``[vote tag]``), for the ids that are real. Never waits:
    *wait_s* is accepted, not used."""
    record = record or {}
    steps = {c["id"] for key in ("checkpoints", "finished") for c in record.get(key) or []}
    found = {f"[step {i}]" for i in steps | set(record.get("dismissed") or {})}
    try:
        for card_id, card in cards.kept_cards(cards.shared_state(), time.time()).items():
            if card.get("session_id") != session_id:
                continue
            found.add(f"[card {card_id}]")
            if card.get("tag"):
                found.add(f"[vote {card['tag']}]")
    except Exception:  # noqa: BLE001 (an answer line listed as unplaced beats no view)
        _logger.warning("progress: could not read the question cards", exc_info=True)
    return found


def answered_messages(store: Any, session_id: str, wanted: set[str]) -> set[str]:
    """The *wanted* message ids that a later turn replied to, never the turn that was
    running when one arrived.

    A message that follows a tool item arrived mid-turn. A Claude chat gives the rest of that
    turn a new response id, so its replies count only once a further message has arrived
    after a closing reply. A message that follows an assistant message is answered by a reply
    of another response. Reads every kind of item, at most :data:`ANSWER_PAGES` pages; a
    message it cannot settle is left out, so it stays listed.
    """
    if not wanted:
        return set()
    items: list[Any] = []  # newest first
    left = set(wanted)
    whole = False  # whether the read reached the start of the chat
    after: str | None = None
    for _ in range(ANSWER_PAGES):
        page = store.list_items(session_id, limit=100, after=after, order="desc")
        items.extend(page.data)
        left -= {item.id for item in page.data}
        if not page.has_more or not page.last_id:
            whole = True
            break
        # Enough once every wanted message has an older turn item behind it.
        if not left and _is_turn_item(page.data[-1]):
            break
        after = page.last_id
    found: set[str] = set()
    pending: dict[str, tuple[bool, str | None]] = {}  # id -> (mid-turn, running response)
    last: Any = None  # the newest turn item so far, oldest first
    for item in reversed(items):
        role = getattr(item.data, "role", None)
        if role == "user":
            mid_turn = last is not None and last.type != "message"
            if not mid_turn:
                pending = {i: (False, response) for i, (_, response) in pending.items()}
            if item.id in wanted and (last is not None or whole):
                pending[item.id] = (mid_turn, getattr(last, "response_id", None))
        elif _is_turn_item(item):
            if role == "assistant":
                found.update(
                    i
                    for i, (mid_turn, response) in pending.items()
                    if not mid_turn and response != item.response_id
                )
            last = item
    return found


def _is_turn_item(item: Any) -> bool:
    return getattr(item.data, "role", None) != "user" and item.type in _TURN_ITEMS


def new_messages(
    store: Any,
    session_id: str,
    since: float,
    pages: int = MESSAGE_PAGES,
    markers: Collection[str] = (),
) -> tuple[list[Message], list[float]]:
    """User messages newer than *since* (newest first) and the assistant message times.

    Harness-stamped items (``is_meta``, ``subagent_return_id``), the check-in prompt and the
    server's own notes (whole, with nothing added) are not the user's words and are left
    out, as is a line that ends with one of *markers* (:func:`item_markers`): it belongs to
    that card or step. Reads at most *pages* pages.
    """
    from ae_omni_policies.router import _is_injected

    users: list[Message] = []
    replies: list[float] = []
    after: str | None = None
    for _ in range(pages):
        page = store.list_items(session_id, limit=100, after=after, order="desc", type="message")
        older = False
        for item in page.data:
            at = float(getattr(item, "created_at", 0) or 0)
            if at <= since:
                older = True
                break
            data = getattr(item, "data", None)
            role = getattr(data, "role", None)
            if role == "assistant":
                replies.append(at)
            elif role == "user" and not _is_injected(data):
                text = _texts(data).strip()
                if (
                    text
                    and not text.startswith(CHECKIN_TEXT)
                    and text != SCHEDULED_WAKE_TEXT
                    and not is_whole_note(text)
                    and not text.endswith(tuple(markers))
                ):
                    users.append(Message(id=item.id, at=at, text=text[:SNIPPET_CHARS]))
        if older or not page.has_more or not page.last_id:
            break
        after = page.last_id
    return users, replies


def _still_at_work(store: Any, sweeper: Any, quiet: list[Any], family: list[Any]) -> set[str]:
    """The ids of *quiet* children that still have work of their own going: a background shell,
    Monitor or agent the server counts, a busy child chat, an active scheduled task whose
    prompt names them, or a one-time wake-up the server holds for them (2026-12-15). A timer
    held inside the child's own process (``ScheduleWakeup``) is not visible here."""
    if not quiet:
        return set()
    found: set[str] = set()
    try:
        from omnigent.server.routes._sessions import ae_session_activity as activity

        for row in quiet:
            own = [*sweeper._children(row.id), *sessions.children_of(family, row.id)]
            live = list({r.id for r in own if not getattr(r, "archived", False)})
            if (
                activity.session_background_task_count(row.id) > 0
                or activity.session_active_child_count(live) > 0
            ):
                found.add(row.id)
    except Exception:  # noqa: BLE001 (liveness is a hint; a failed read reads idle)
        _logger.warning("progress: could not read the children's own work", exc_info=True)
    try:
        from ae_omni_policies import wakeups

        waiting = wakeups.pending_sessions(wakeups.shared_state())
        found.update(row.id for row in quiet if row.id in waiting)
    except Exception:  # noqa: BLE001 (liveness is a hint; a failed read reads idle)
        _logger.warning("progress: could not read the wake-ups", exc_info=True)
    location = getattr(store, "storage_location", None)
    if location is None:
        return found
    try:
        from omnigent.stores.scheduled_task_store import sqlalchemy_store

        # Same database as the conversation store; the engine is cached per URI.
        tasks = sqlalchemy_store.SqlAlchemyScheduledTaskStore(location).list()
        prompts = [str(t.prompt) for t in tasks if t.state == "active"]
        found.update(row.id for row in quiet if any(_names(p, row.id) for p in prompts))
    except Exception:  # noqa: BLE001 (liveness is a hint; a failed read reads idle)
        _logger.warning("progress: could not read the scheduled tasks", exc_info=True)
    return found


def _names(prompt: str, session_id: str) -> bool:
    """Whether *prompt* holds *session_id* as a whole word, wherever it sits."""
    return re.search(rf"(?<![\w-]){re.escape(session_id)}(?![\w-])", prompt) is not None


def gather_facts(
    store: Any,
    session_id: str,
    *,
    since: float | None = None,
    family_rows: Callable[[], list[Any]] | None = None,
    answers: bool = False,
) -> Facts:
    """Every read the view needs: children, helpers, cached PR cards, todos, new messages.

    Children are the rows whose ``parent_conversation_id`` is the lead (native helpers) plus
    its family children, the rows of *family_rows* whose ``ae.orch`` names the lead
    (:func:`sessions.children_of`); sessions started with ``create_session`` have no parent.
    """
    facts = Facts()
    lead = store.get_conversation(session_id)
    if lead is not None:
        facts.todos = list(getattr(lead, "session_todos", None) or [])
        facts.lead_model = model_family(preset_runs._model_of(lead))
        facts.lead_effort = _effort_of(getattr(lead, "reasoning_effort", None))
    sweeper = preset_runs.Sweeper(store=store, state=preset_runs.StateFile(None))
    try:
        rows = sweeper._children(session_id)
    except Exception:  # noqa: BLE001 (a view without children beats no view)
        _logger.warning("progress: could not read %s's children", session_id, exc_info=True)
        rows = []
    natives = [r for r in rows if _is_native(r)]
    kids = {r.id: r for r in rows if not _is_native(r)}
    family: list[Any] = []
    if family_rows is not None:
        try:
            family = family_rows()
            for row in sessions.children_of(family, session_id):
                kids.setdefault(row.id, row)
        except Exception:  # noqa: BLE001 (a view without family children beats no view)
            _logger.warning("progress: could not list %s's family", session_id, exc_info=True)
    kid_rows = list(kids.values())[: preset_runs.MAX_KIDS]
    state = shared_state()
    data = state.snapshot()[0]
    records = {r.id: data["sessions"].get(r.id) for r in kid_rows}  # only counted below
    for row in kid_rows:
        facts.children[row.id] = Child(
            id=row.id,
            title=preset_runs._title(row),
            status=labels.status_of(row.labels),
            busy=_busy(row),
            archived=bool(getattr(row, "archived", False)),
            created_at=preset_runs._time(row, "created_at"),
            updated_at=preset_runs._time(row, "updated_at"),
            count=_record_count(records.get(row.id))
            or _todo_count(getattr(row, "session_todos", None)),
            model=model_family(preset_runs._model_of(row)),
            effort=_effort_of(getattr(row, "reasoning_effort", None)),
            # The label outlives a shell that ended with no later turn, so it holds briefly.
            waiting=background_shells.pending(row)
            and preset_runs._time(row, "updated_at") >= time.time() - BACKGROUND_HOLD_S,
        )
    quiet = [
        row
        for row in kid_rows
        if not facts.children[row.id].busy
        and facts.children[row.id].updated_at < time.time() - IDLE_AFTER_S
    ]
    for kid in _still_at_work(store, sweeper, quiet, family):
        facts.children[kid].waiting = True
    if since is not None:
        try:
            record = read_record(state, session_id)
            facts.messages, facts.replies_at = new_messages(
                store, session_id, since, markers=item_markers(session_id, record)
            )
            if answers:
                facts.answered = answered_messages(
                    store, session_id, {m.id for m in facts.messages} - _placed(record or {})
                )
        except Exception:  # noqa: BLE001 (unplaced messages are a hint)
            _logger.warning("progress: could not read %s's messages", session_id, exc_info=True)
    now = time.time()
    call_of = {r.id: r.labels.get(preset_runs._NATIVE_CALL_ID) or "" for r in natives}
    busy_ids = {r.id for r in natives if _busy(r)}
    # An idle helper that went idle within the hold may be waiting on its own background work.
    idle = {
        call_of[r.id]
        for r in natives
        if r.id not in busy_ids
        and call_of[r.id]
        and preset_runs._time(r, "updated_at") >= now - BACKGROUND_HOLD_S
    }
    try:
        held = backgrounded_calls(store, session_id, idle, now) if idle else set()
    except Exception:  # noqa: BLE001 (a view that reads the helper as done beats no view)
        _logger.warning("progress: could not read %s's notices", session_id, exc_info=True)
        held = set()
    running = busy_ids | {r.id for r in natives if call_of[r.id] in held}
    # Agent call arguments name a helper with no description label, and the model and
    # effort of a running one: only a running helper's size is still ahead.
    wanted = {
        call_of[r.id]
        for r in natives
        if call_of[r.id] and (r.id in running or not r.labels.get(preset_runs._NATIVE_DESCRIPTION))
    }
    calls = {c: _call_args[c] for c in wanted if c in _call_args}
    if wanted - calls.keys():
        found = sweeper._native_calls(session_id, wanted - calls.keys())
        calls.update(found)
        _call_args.update(found)
        while len(_call_args) > CALL_ARGS_HELD:
            _call_args.pop(next(iter(_call_args)))
    for row in natives:
        args = calls.get(call_of[row.id], {})
        description = row.labels.get(preset_runs._NATIVE_DESCRIPTION) or args.get("description")
        if not isinstance(description, str) or not description:
            continue
        busy = row.id in running
        facts.helpers.append(
            Helper(
                id=row.id,
                description=description.strip(),
                running=busy,
                started_at=preset_runs._time(row, "created_at"),
                ended_at=None if busy else preset_runs._time(row, "updated_at"),
                # A call that names no model or effort runs on the lead's.
                model=model_family(args.get("model")) or facts.lead_model,
                effort=_effort_of(args.get("effort") or args.get("reasoning_effort"))
                or facts.lead_effort,
            )
        )
    facts.helpers.sort(key=lambda h: h.started_at)
    facts.prs = cached_pr_states({session_id, *kids})
    for (repo, number), trackers in prs.cached_trackers().items():
        card = facts.prs.get(f"{repo}#{number}".lower()) or {}
        if card.get("state") == "open" and card.get("ci_pending"):
            for kid in trackers & facts.children.keys():
                facts.children[kid].waiting = True
    try:
        facts.cards = cards.settled_cards(cards.shared_state(), session_id=session_id)
    except Exception:  # noqa: BLE001 (a view without card ticks beats no view)
        _logger.warning("progress: could not read the question cards", exc_info=True)
    return facts


# ---------------------------------------------------------------------------
# The view (pure)


def _owner_label(owner: str, facts: Facts) -> str:
    if owner == "lead":
        return "Lead"
    if owner == "user":
        return "You"
    kind, _, rest = owner.partition(":")
    if kind == "session":
        child = facts.children.get(rest)
        return child.title if child else f"Session {rest}"
    if kind == "pr":
        return f"PR {rest}"
    return rest


def _not_before(ended: float | None, started: float | None) -> float | None:
    """*ended*, never earlier than *started*: an end older than the start is clamped to it."""
    if ended is None or started is None:
        return ended
    return max(ended, started)


def _session_roles(checkpoints: list[Mapping[str, Any]]) -> dict[str, tuple[bool, bool]]:
    """``{checkpoint id: (first, live)}`` for checkpoints owned by a child session.

    By list order among the checkpoints that share one ``session:`` owner: the first one
    starts when the session was created, and only the first one the lead has not written
    ``done`` or ``dropped`` is live (takes the session's state); a round listed ahead keeps
    the state the lead wrote until the ones before it are closed.
    """
    by_owner: dict[str, list[Mapping[str, Any]]] = {}
    for cp in checkpoints:
        if cp["owner"].startswith("session:"):
            by_owner.setdefault(cp["owner"], []).append(cp)
    roles: dict[str, tuple[bool, bool]] = {}
    for group in by_owner.values():
        open_ids = [c["id"] for c in group if c["state"] not in ("done", "dropped")]
        live = open_ids[0] if open_ids else None
        for i, cp in enumerate(group):
            roles[cp["id"]] = (i == 0, cp["id"] == live)
    return roles


def _child_state(child: Child, written: str, *, first: bool = True) -> str:
    if child.busy:
        return "running"
    if child.archived or child.status in (labels.REVIEW, labels.REFERENCE):
        return "done"
    if child.status == labels.BLOCKED:
        return "needs_you"
    if child.status == labels.PARKED:
        return "parked"
    # The session exists, so its first step has started: "next" is out of date. A later
    # step on the same session reads running only while the session is busy (above).
    return "running" if written == "next" and first else written


def _awaits_round(cp: Mapping[str, Any], child: Child, first: bool) -> bool:
    """A later step written ``next``, with no counted sighting of its child busy: the
    child's finished (or blocked) status is the earlier round's.

    A sighting (a write, or a view through :func:`note_busy`) counts only when every earlier
    step on that child was already stored done or dropped, so the write that closes an
    earlier step never counts: the child may still be finishing that one. If no write or
    view catches a later busy spell, the step stays ``next`` until the lead writes it
    ``running`` or ``done``. That limit is accepted.
    """
    return not first and cp["state"] == "next" and not cp.get("seen_busy") and not child.busy


def _settled_before(
    checkpoints: list[Mapping[str, Any]],
    row: Mapping[str, Any],
    stored: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Whether every step listed before *row* on its owner is done or dropped in *stored*."""
    for cp in checkpoints:
        if cp["id"] == row["id"]:
            break
        if cp["owner"] == row["owner"]:
            held = stored.get(cp["id"], {})
            if held.get("owner") != cp["owner"] or held.get("state") not in ("done", "dropped"):
                return False
    return True


def _new_rounds(record: Mapping[str, Any], facts: Facts) -> list[str]:
    """Ids of live later steps written ``next`` whose child is busy and not yet noted."""
    cps = list(record.get("checkpoints", []))
    roles = _session_roles(cps)
    out = []
    for cp in cps:
        kind, _, rest = cp["owner"].partition(":")
        if kind != "session" or cp["state"] != "next" or cp.get("seen_busy"):
            continue
        first, live = roles[cp["id"]]
        child = facts.children.get(rest)
        if live and not first and child is not None and child.busy:
            out.append(cp["id"])
    return out


def note_busy(
    state: ProgressState,
    session_id: str,
    record: Mapping[str, Any] | None,
    facts: Facts,
    now: float,
) -> Mapping[str, Any] | None:
    """Store that a new round's child was seen busy, so its finished status may tick the
    step later. Answers *record*, re-read and updated when there is something to store."""
    if not record or not _new_rounds(record, facts):
        return record
    with state.locked() as data:
        held = data["sessions"].get(session_id)
        if not isinstance(held, dict):
            return record
        ids = set(_new_rounds(held, facts))
        for cp in held["checkpoints"]:
            if cp["id"] in ids:
                cp["seen_busy"] = True
                cp["started_at"] = cp.get("started_at") or now
        return json.loads(json.dumps(held))


def _first_start(child: Child, step: Mapping[str, Any], done: bool) -> float | None:
    """When a child's first step began: its creation, or the write that first listed the step
    when that is later, so a long-lived child reused for new work adds no old hours to it. A
    step listed only after its child had finished has no known start."""
    start = max(child.created_at, step.get("listed_at") or 0)
    # The end frozen on the step beats ``updated_at``, which later label changes move.
    return None if done and (step.get("ended_at") or child.updated_at) < start else start


def _resolve(
    cp: Mapping[str, Any],
    facts: Facts,
    helpers: Mapping[str, Helper],
    roles: Mapping[str, tuple[bool, bool]] | None = None,
) -> dict[str, Any]:
    """One checkpoint with state and times filled in from the facts.

    *roles* is :func:`_session_roles` for the record; without it every ``session:``
    checkpoint is the first and live one for its owner.
    """
    owner = cp["owner"]
    state, started, ended = cp["state"], cp.get("started_at"), cp.get("ended_at")
    count = None
    kind, _, rest = owner.partition(":")
    if state != "dropped":
        if kind == "session" and rest in facts.children:
            child = facts.children[rest]
            first, live = (roles or {}).get(cp["id"], (True, True))
            if live and not _awaits_round(cp, child, first):
                state = _child_state(child, state, first=first)
            # A later step on the same session starts at the write that first saw it running,
            # and keeps that start once the steps before it are gone.
            started = (started or _first_start(child, cp, state == "done")) if first else started
            # A stored end (frozen at the write that first saw it done) beats ``updated_at``,
            # which later label changes move; a step the lead closed ends at that write.
            fact_end = child.updated_at if live else None
            ended = (ended or fact_end) if state == "done" else None
            count = list(child.count) if child.count else None
        elif kind == "agent" and cp["id"] in helpers:
            helper = helpers[cp["id"]]
            state = "running" if helper.running else "done"
            started = helper.started_at
            ended = (ended or helper.ended_at) if state == "done" else None
        elif kind == "pr":
            card = facts.prs.get(rest.lower())
            if card is not None and card.get("state") == "merged":
                state = "done"
                ended = card.get("merged_at") or ended
            elif card is not None and card.get("state") == "closed":
                state, ended = "dropped", None
        linked = facts.prs.get((cp.get("pr") or "").lower())
        if linked is not None and linked.get("state") == "merged" and state not in _SETTLED:
            state, ended = "done", linked.get("merged_at") or ended
        settled = facts.cards.get(cp.get("card_id") or "")
        if settled is not None and state not in _SETTLED and not _pr_open(owner, facts):
            # The question card this user step waits on was answered or closed.
            state, ended = "done", ended or settled
    return {
        "id": cp["id"],
        "ask": cp["ask"],
        "name": cp["name"],
        "ended_at": _not_before(ended, started),
        "kind": cp["kind"],
        "owner": owner,
        "owner_label": _owner_label(owner, facts),
        "state": state,
        "started_at": started,
        "count": count,
        "card_id": cp.get("card_id"),
        # A lead that rebuilds the record from the view must get the link back.
        **({"pr": cp["pr"]} if cp.get("pr") else {}),
        **({"listed_at": cp["listed_at"]} if cp.get("listed_at") is not None else {}),
    }


def _match_helpers(checkpoints: list[Mapping[str, Any]], facts: Facts) -> dict[str, Helper]:
    """``{checkpoint id: helper}``: oldest to oldest per exact description.

    Helpers with a description, by start time, go to the checkpoints that name it, in list
    order; a checkpoint with no helper left keeps the state the lead wrote.
    """
    taken: set[str] = set()
    out: dict[str, Helper] = {}
    helpers = sorted(facts.helpers, key=lambda h: h.started_at)
    for cp in checkpoints:
        kind, _, desc = cp["owner"].partition(":")
        if kind != "agent":
            continue
        for helper in helpers:
            if helper.id not in taken and helper.description == desc.strip():
                taken.add(helper.id)
                out[cp["id"]] = helper
                break
    return out


def _lookup(
    learned: Mapping[str, int], prefix: str, kind: str, who: tuple[str | None, str | None]
) -> int | None:
    keys = size_keys(kind, *who)
    for lead in (CHAT_PREFIX, ""):  # the chat's own runs first, then the box-wide table
        found = next(
            (learned[lead + prefix + k] for k in keys if lead + prefix + k in learned), None
        )
        if found is not None:
            return found
    return None


def _size(
    cp: Mapping[str, Any],
    learned: Mapping[str, int],
    who: tuple[str | None, str | None] = (None, None),
) -> tuple[float | None, float | None]:
    """(minutes the step takes, its :data:`OVER_PERCENTILE` from history or ``None``).

    The size model (2026-12-08), first match wins:

    1. ``size_min``, the lead's own measured time.
    2. A child session step, a pull request's check and a lead's check (:func:`_span_class`)
       take the span of finished steps of their class, this chat's first, and are unknown
       with none. A helper run never sizes them (2026-12-10: it read hours as minutes).
    3. Any other step a pull request owns takes its seed.
    4. A helper (``agent:``) step, and a lead step of a kind helpers run
       (:data:`_LEARNED_FOR_OTHERS`), takes the learned size for its model and effort
       (*who*: the helper's Agent call or the lead's own), then for its model, then for its
       kind (:func:`learned_sizes`, :func:`size_keys`).
    5. The seed for its kind (:data:`SEED_SIZES_MIN`); a ``wait`` has none.

    The second answer prices an overrun in :func:`_left_when_running`; it comes from the
    same keys, for the steps rules 2 and 4 let learn.
    """
    kind, owner = cp["kind"], cp["owner"]
    span = _span_class(cp)
    if span:
        p75, p90 = (_lookup(learned, prefix, span, (None, None)) for prefix in ("", OVER_PREFIX))
        size = cp.get("size_min") or p75
        return (None if size is None else float(size)), (None if p90 is None else float(p90))
    learns = owner.startswith("agent:") or (owner == "lead" and kind in _LEARNED_FOR_OTHERS)
    p90 = _lookup(learned, OVER_PREFIX, kind, who) if learns else None
    over = None if p90 is None else float(p90)
    if cp.get("size_min"):
        return float(cp["size_min"]), over
    seeded = SEED_SIZES_MIN.get(kind)
    if seeded is None:
        return None, over
    if owner.startswith("pr:"):
        return float(seeded), None
    if learns:
        seeded = _lookup(learned, "", kind, who) or seeded
    return float(seeded), over


def _left_when_running(size: float, over: float | None, elapsed: float) -> float | None:
    """Minutes left for a running step *elapsed* minutes in, ``None`` when it is overdue.

    Within its size: the rest of it. Past it, the run is long, not nearly done: the rest of
    the :data:`OVER_PERCENTILE` of its key's history, but never less than a quarter of its
    size (with no history, that quarter). Never under a minute. Past that percentile, or
    past twice its size with no history, nothing measured says when it ends.
    """
    if elapsed <= size:
        left = size - elapsed
    elif elapsed > (2 * size if over is None else over):
        return None
    elif over is not None:
        left = max(over - elapsed, size / 4)  # never runs down to a minute near the p90
    else:
        left = size / 4
    return max(left, 1.0)


def _is_user_step(cp: Mapping[str, Any], state: str) -> bool:
    """An open step the user (or a pull request they must merge) holds, not a machine."""
    owner = cp["owner"]
    return (
        state == "needs_you"
        or owner == "user"
        or (cp["kind"] == "wait" and owner.startswith("pr:"))
    )


def _user_owns(cp: Mapping[str, Any], state: str) -> bool:
    """A step that is the user's own to do: owner ``user``, or the lead's marked ``needs_you``.

    A ``needs_you`` resolved from a ``session:`` or ``agent:`` owner (a blocked child) is not:
    the child asks for itself, and a card filed on the lead's step would ask twice and tick
    the step done while the child still works. A pull request's merge wait is not either (the
    Merge button is its question). Both stay on the user as :func:`_is_user_step` says.
    """
    return cp["owner"] == "user" or (cp["owner"] == "lead" and state == "needs_you")


def _unasked(cp: Mapping[str, Any], state: str, questions: Questions | None) -> bool:
    """A step of the user's own (:func:`_user_owns`) that no real question is behind, so it is
    not on them: no pop-up is open in the chat and its ``card_id`` names none of the chat's
    open cards."""
    if questions is None or questions.popup or not _user_owns(cp, state):
        return False
    return cp.get("card_id") not in questions.cards


PR_NAME = re.compile(r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([1-9][0-9]{0,9})$")


def _quiet_ids(
    record: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]], questions: Questions | None
) -> set[str]:
    """The open merge waits (owner ``pr:``) the owner has no Merge button for: a well-formed
    name not in ``questions.merges``, with no open card of this chat on it, or one whose card has
    nothing to press yet (``questions.resting``). Empty when the
    merges are unknown; a name that does not parse stays counted."""
    if questions is None or questions.merges is None:
        return set()
    asking = set(questions.cards) - questions.resting
    by_id = {cp["id"]: cp for cp in record.get("checkpoints", [])}
    return {
        cid
        for cid, row in rows.items()
        if row["state"] not in _SETTLED
        and by_id[cid]["kind"] == "wait"
        and by_id[cid]["owner"].startswith("pr:")
        and PR_NAME.fullmatch(by_id[cid]["owner"][3:])
        and (
            by_id[cid]["owner"][3:] not in questions.merges
            or by_id[cid].get("card_id") in questions.resting
        )
        and by_id[cid].get("card_id") not in asking
    }


def _merging_ids(
    record: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]], questions: Questions | None
) -> set[str]:
    """The open merge waits whose pull request merges on its own: the owner's Merge for me
    yes is in at its current head (``questions.merging``), whether or not a card is linked."""
    if questions is None or not questions.merging:
        return set()
    by_id = {cp["id"]: cp for cp in record.get("checkpoints", [])}
    return {
        cid
        for cid, row in rows.items()
        if row["state"] not in _SETTLED
        and by_id[cid]["kind"] == "wait"
        and by_id[cid]["owner"].startswith("pr:")
        and by_id[cid]["owner"][3:] in questions.merging
    }


def _getting_ready_ids(
    record: Mapping[str, Any], quiet: Collection[str], questions: Questions | None
) -> set[str]:
    """Of the *quiet* merge waits (:func:`_quiet_ids`), those whose pull request is not ready
    for the owner's press (``questions.getting_ready``, or its card's own
    ``questions.resting``). One with any other open card of this chat on it is not quiet, so it
    stays the owner's: the card is a question to answer now."""
    if questions is None or not (questions.getting_ready or questions.resting):
        return set()
    return {
        cp["id"]
        for cp in record.get("checkpoints", [])
        if cp["id"] in quiet
        and (cp["owner"][3:] in questions.getting_ready or cp.get("card_id") in questions.resting)
    }


def _unasked_ids(
    record: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]], questions: Questions | None
) -> set[str]:
    """The open steps of *record* that :func:`_unasked` says no question is behind."""
    by_id = {cp["id"]: cp for cp in record.get("checkpoints", [])}
    return {
        cid
        for cid, row in rows.items()
        if row["state"] not in _SETTLED and _unasked(by_id[cid], row["state"], questions)
    }


def _queued_ids(
    record: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]], questions: Questions | None
) -> set[str]:
    """The open steps of the user's own whose open card has the owner's answer or dismissal
    queued: not on them (nothing is left to do), yet asked (never :func:`_unasked`). With a
    pop-up open only those on a card with nothing to press yet (``questions.resting``)."""
    if questions is None:
        return set()
    held = questions.resting if questions.popup else questions.queued
    if not held:
        return set()
    by_id = {cp["id"]: cp for cp in record.get("checkpoints", [])}
    return {
        cid
        for cid, row in rows.items()
        if row["state"] not in _SETTLED
        and _user_owns(by_id[cid], row["state"])
        and by_id[cid].get("card_id") in held
    }


def _worker_use(cp: Mapping[str, Any]) -> tuple[bool, str | None]:
    """(takes one of the :data:`MAX_WORKING` places, the agent that does it one step at a time).

    The lead's own plan, build, review and fix take a place and are serial under ``"lead"``;
    a child session's plan, build, review and fix are the same, serial under its
    ``session:<id>``. An ``agent:`` helper (one Agent-tool subagent) is outside the cap, so
    it takes no place, but it too does one plan, build, review or fix at a time, under its
    own ``agent:`` owner. A ``wait`` or ``check`` of any owner (CI, a deploy, a scheduled
    time) and a pull request's step take nothing.
    """
    owner = cp["owner"]
    if cp["kind"] not in _LEARNED_FOR_OTHERS or owner.startswith("pr:") or owner == "user":
        return False, None
    return (not owner.startswith("agent:")), owner


def _until_min(cp: Mapping[str, Any], now: float) -> float:
    """Minutes from *now* before which a step with ``until_at`` cannot end (0 with none)."""
    until = cp.get("until_at")
    if cp["owner"] != "lead" or cp["kind"] not in ("wait", "check"):
        return 0.0
    return max((until - now) / 60, 0.0) if until else 0.0


def _ask_rank(record: Mapping[str, Any]) -> dict[str, int]:
    """Ask id -> place in the queue, oldest ask first (an ask with no time goes last)."""
    asks = list(record.get("asks", []))
    ranked = sorted(range(len(asks)), key=lambda i: (asks[i].get("at") or math.inf, i))
    return {asks[i]["id"]: place for place, i in enumerate(ranked)}


def _run(
    cps: list[Mapping[str, Any]],
    deps: Mapping[str, list[str]],
    rows: dict[str, dict[str, Any]],
    now: float,
    learned: Mapping[str, int],
    who: Mapping[str, tuple[str | None, str | None]] | None = None,
    done_now: frozenset[str] = frozenset(),
    write: bool = True,
    rank: Mapping[str, int] | None = None,
    unasked: Collection[str] = (),
) -> tuple[dict[str, float], list[float], list[tuple[float, int, str]], set[str]]:
    """The queue simulation: (minutes from now each step ends, when the work reaches each
    user wait, the unmeasured steps the work reaches as (when, list order, id), and the ids
    that are such a step or wait on one, whose end is unknown rather than merely late).

    A list-scheduling pass (2026-12-09): at most :data:`MAX_WORKING` steps of the lead and its
    child sessions work at once, and one agent does one plan, build, review or fix at a time
    (:func:`_worker_use`). Running steps hold their places first, for the time they have
    left; ready steps start in queue order (*rank* of their ask, then list order) as places
    free up. A user step ends at infinity, so everything behind it does too. A step with no
    measured size that takes a place holds it for good (its end is unknown); a step that has
    to wait for such a place is unknown too. The loop ends because every pass either starts
    or finishes a step, or, when only unknown steps hold places, turns the steps still
    waiting into unknown ones; a loop of steps waiting on each other is broken at its first.
    *done_now* ids count as done at once (an answer given now). *unasked* user steps still stop
    the work behind them but are left out of the user waits. With *write*,
    ``remaining_min`` and ``over`` are set on the rows: a running step's time left, any
    other step's own length (a queued step's finish is in the returned map).
    """
    finish: dict[str, float] = {}
    user_waits: list[float] = []
    unknown: list[tuple[float, int, str]] = []
    tainted: set[str] = set()
    by_id = {cp["id"]: cp for cp in cps}
    order = {cp["id"]: i for i, cp in enumerate(cps)}
    place = {
        cid: ((rank or {}).get(cp["ask"], len(rank or {})), order[cid])
        for cid, cp in by_id.items()
    }
    active: dict[str, float] = {}  # step id -> minutes from now it ends (inf: unknown, held)
    ready: list[tuple[str, float | None]] = []  # step id, its length in minutes (None: unknown)
    pending = [cp["id"] for cp in cps]
    forced: set[str] = set()

    def sized(cp: Mapping[str, Any], cid: str) -> tuple[float | None, float | None]:
        """:func:`_size`, with a step that has ``until_at`` measured: it ends at that time at
        the earliest, and a wait with nothing else to size it ends exactly then."""
        size, over = _size(cp, learned, (who or {}).get(cid, (None, None)))
        if _until_min(cp, now):
            size = size or 0.0
        return size, over

    def put(cid: str, remaining: int | None, overran: bool) -> None:
        if write:
            rows[cid]["remaining_min"], rows[cid]["over"] = remaining, overran

    def hold_unknown(cid: str, when: float, holds: bool = True) -> None:
        unknown.append((when, order[cid], cid))
        tainted.add(cid)
        put(cid, None, False)
        finish[cid] = math.inf
        if holds and _worker_use(by_id[cid]) != (False, None):
            active[cid] = math.inf

    # Steps that need nothing from their dependencies: done and running ones.
    for cid in list(pending):
        cp, row = by_id[cid], rows[cid]
        state = row["state"]
        if state == "done" or cid in done_now:
            finish[cid] = 0.0
            put(cid, 0, False)
            pending.remove(cid)
        elif state in ("dropped", "parked") or _is_user_step(cp, state) or state != "running":
            continue
        else:
            size, over = sized(cp, cid)
            pending.remove(cid)
            elapsed = (now - row["started_at"]) / 60 if row.get("started_at") else 0.0
            until = _until_min(cp, now)
            left = None if size is None else _left_when_running(size, over, elapsed)
            overdue = size is not None and left is None and not until
            if size is not None and until:
                left = max(left or 0.0, until)
            idle = row.get("idle", False)
            if left is None or idle:
                # An idle child is not working, so it holds no place.
                hold_unknown(cid, 0.0, holds=not idle)
                if write:
                    row["over"] = row["overdue"] = overdue
                continue
            put(cid, math.ceil(left), elapsed > size and not until)
            active[cid] = left

    t = 0.0
    while pending or ready or any(math.isfinite(end) for end in active.values()):
        progressed = True
        while progressed:
            progressed = False
            for cid in list(pending):
                ds = [d for d in deps[cid] if d in by_id]
                if not (cid in forced or all(d in finish for d in ds)):
                    continue
                pending.remove(cid)
                progressed = True
                cp, row = by_id[cid], rows[cid]
                start = max((finish[d] for d in ds if d in finish), default=0.0)
                if any(d in tainted for d in ds):
                    tainted.add(cid)
                state = row["state"]
                size, over = sized(cp, cid)
                if state in ("dropped", "parked"):
                    finish[cid] = start
                    put(cid, 0, False)
                elif _is_user_step(cp, state):
                    if math.isfinite(start) and cid not in unasked:
                        user_waits.append(start)
                    put(cid, None, False)
                    finish[cid] = math.inf
                elif not math.isfinite(start):
                    until = _until_min(cp, now) if size is not None else 0.0
                    put(cid, None if size is None else math.ceil(max(size, until)), False)
                    if size is None:
                        tainted.add(cid)
                    finish[cid] = math.inf
                elif size is None and _worker_use(cp) == (False, None):
                    unknown.append((start, order[cid], cid))
                    tainted.add(cid)
                    put(cid, None, False)
                    finish[cid] = math.inf
                else:
                    until = _until_min(cp, now) if size is not None else 0.0
                    put(cid, None if size is None else math.ceil(max(size, until)), False)
                    ready.append((cid, size))
        workers = sum(1 for c in active if _worker_use(by_id[c])[0])
        busy = {key for c in active if (key := _worker_use(by_id[c])[1])}
        for item in sorted(ready, key=lambda r: place[r[0]]):
            cid, size = item
            takes, key = _worker_use(by_id[cid])
            if (takes and workers >= MAX_WORKING) or (key and key in busy):
                continue
            ready.remove(item)
            if size is None:
                hold_unknown(cid, t)
            else:
                active[cid] = max(t + size, _until_min(by_id[cid], now))
            workers += takes
            if key:
                busy.add(key)
        finite = [end for end in active.values() if math.isfinite(end)]
        if finite:
            t = min(finite)
            for cid in [c for c, end in active.items() if end <= t]:
                finish[cid] = active.pop(cid)
        elif ready:
            # Only unknown steps hold the places: what waits for one never gets it.
            for cid, _size_min in ready:
                unknown.append((t, order[cid], cid))
                tainted.add(cid)
                finish[cid] = math.inf
            ready.clear()
        elif pending:
            forced.add(pending[0])  # a loop of steps waiting on each other: break it here
    return finish, user_waits, unknown, tainted


def _schedule(
    record: Mapping[str, Any],
    rows: dict[str, dict[str, Any]],
    now: float,
    learned: Mapping[str, int],
    who: Mapping[str, tuple[str | None, str | None]] | None = None,
    unasked: Collection[str] = (),
) -> tuple[float | None, bool, str | None]:
    """Fill ``remaining_min`` and ``over`` per row.

    Answers (finish minutes from now, user wait, the id of the step with no measured size
    the work reaches first). That step makes the finish unknown unless a user wait stops the
    clock strictly earlier.

    A queue simulation over :func:`dependencies` (:func:`_run`): side-by-side work shares at
    most :data:`MAX_WORKING` workers. A user step (:func:`_is_user_step`) stops the clock where the
    work reaches it. When only *unasked* steps stop it there is no finish to give and the
    user wait is False: nothing has been asked of them.
    """
    cps = record.get("checkpoints", [])
    deps, rank = dependencies(cps), _ask_rank(record)
    finish, user_waits, unknown, _ = _run(cps, deps, rows, now, learned, who, rank=rank)
    open_rows = [r for r in rows.values() if r["state"] not in _SETTLED]
    first_unknown = min(unknown, default=None)
    held = bool(unasked and user_waits)
    if held:
        # The user's clock stops only at a step something was asked about, not at an unasked
        # one that happens to be reached sooner.
        user_waits = _run(
            cps, deps, rows, now, learned, who, write=False, rank=rank, unasked=unasked
        )[1]
    if first_unknown and (not user_waits or first_unknown[0] <= min(user_waits)):
        return None, False, first_unknown[2]
    if user_waits:
        return min(user_waits), True, None
    if held:
        return None, False, None
    if not open_rows:
        return None, False, None
    ends = [v for v in finish.values() if math.isfinite(v)]
    return (max(ends) if ends else 0.0), False, None


def _unmeasured(row: Mapping[str, Any]) -> bool:
    """Whether a step with no known end lacks a size, rather than being overdue or idle."""
    return not (row.get("overdue") or row.get("idle"))


def _timeline(
    record: Mapping[str, Any],
    rows: dict[str, dict[str, Any]],
    now: float,
    learned: Mapping[str, int],
    who: Mapping[str, tuple[str | None, str | None]],
    questions: Questions | None = None,
) -> dict[str, Any]:
    """What the card needs beyond :func:`_schedule` (rows already carry ``remaining_min``).

    Answers ``counts`` (left, on_you, on_you_now, waiting, running; each open step in one
    bucket: on you, else running, else waiting, so they sum to ``left``), ``machine_finish_at``,
    ``machine_unknown``, ``on_you_after`` (the user steps the machine work reaches, now or
    later, a ``pr:`` wait included), ``asks`` (``{ask id: {finish_at, waits_on_you}}``),
    ``waits`` (``{step id: {unlocks_at, waiting_since}}``) and ``unasked`` (the user steps with
    no real question, :func:`_unasked`: they count as waiting and in none of the on-you
    figures, so ``on_you_after`` agrees with ``on_you``).

    ``waiting_since`` is when the step itself began to wait: the later of the end of what it
    follows and its own start of waiting (its open card's ask, else the write that first
    listed it for the user). Only a record with neither falls back to its ask's time.

    On you (2026-12-09) is a user step the person can act on now: one still behind open work
    is waiting, so the count never asks for something there is nothing to do about yet.
    ``on_you_now`` is the same number, kept for one release for older clients.

    ``finish_basis`` is ``"measured"`` when the machine finish covers all the machine work
    left, else ``"lower_bound"`` and ``machine_finish_at`` is None (2026-12-10: a time over
    part of the work read as the finish). What it would leave out: the steps with no known
    end that the machines reach (unmeasured, ``overdue``, ``idle``), ``behind_you``, the
    open machine steps behind a user or merge wait, and ``behind_merge``, those behind only a
    merging wait (2026-12-14: no one's to act on, but no end before the merge) or one that is
    getting ready (2026-12-22).
    ``machine_unknown`` counts all three, so a
    page that reads only it never says the machine work is done. ``added_6h`` and
    ``done_6h`` count the steps first listed and finished in the last :data:`GROWTH_S`. A
    per-ask finish still goes None when it touches a step with no known end.
    """
    cps = list(record.get("checkpoints", []))
    deps = dependencies(cps)
    by_id = {cp["id"]: cp for cp in cps}
    open_ids = [cid for cid, r in rows.items() if r["state"] not in _SETTLED]
    user = {cid for cid in open_ids if _is_user_step(by_id[cid], rows[cid]["state"])}
    machine = {cid for cid in open_ids if cid not in user}
    unasked = _unasked_ids(record, rows, questions)
    # A merging wait is quiet too: on no one, drawn as waiting, never named for a card.
    merging = _merging_ids(record, rows, questions)
    quiet = _quiet_ids(record, rows, questions) | merging
    getting_ready = _getting_ready_ids(record, quiet - merging, questions)
    answered = _queued_ids(record, rows, questions)
    yours = user - unasked - quiet - answered

    def settled(dep: str) -> bool:
        return dep not in rows or rows[dep]["state"] in _SETTLED

    def reachable(cid: str) -> bool:
        return all(settled(d) for d in deps[cid])

    def at(ids: set[str], finish: Mapping[str, float], unknown: set[str]) -> int | None:
        """The latest finite end of *ids*; None when one is *unknown* (an unmeasured step or
        one waiting on it) or none ends."""
        ends = [finish[c] for c in ids if math.isfinite(finish[c])]
        if ids & unknown or not ends:
            return None
        return round(now + max(ends) * 60)

    rank = _ask_rank(record)
    finish, reached, unk, unknown = _run(
        cps,
        deps,
        rows,
        now,
        learned,
        who,
        write=False,
        rank=rank,
        unasked=unasked | quiet | answered,
    )
    ends_by_id = {cid: r.get("ended_at") for cid, r in rows.items() if r["state"] == "done"}
    ends_by_id.update(
        {e["id"]: e.get("ended_at") for e in record.get("finished", []) if isinstance(e, dict)}
    )
    asks_at = {a["id"]: a.get("at") for a in record.get("asks", [])}
    behind: dict[str, set[str]] = {}
    for cid, ds in deps.items():
        for d in ds:
            behind.setdefault(d, set()).add(cid)
    waits: dict[str, dict[str, Any]] = {}
    for cid in user:
        below: set[str] = set()
        todo = [cid]
        while todo:
            for nxt in behind.get(todo.pop(), ()):
                if nxt not in below:
                    below.add(nxt)
                    todo.append(nxt)
        if below & machine:
            again, _, _, taint2 = _run(
                cps, deps, rows, now, learned, who, frozenset({cid}), False, rank
            )
            unlocks = at(below & machine, again, taint2)
            if unlocks is None and not taint2 & below:
                unlocks = 0  # everything behind it waits on another user step too
        else:
            unlocks = 0
        since = None
        if cid in yours and reachable(cid):
            card_id = by_id[cid].get("card_id")
            asked_at = questions.cards.get(card_id) if questions and card_id else None
            own = asked_at or by_id[cid].get("waiting_at") or rows[cid].get("started_at")
            known = [t for t in (own, *(ends_by_id.get(d) for d in deps[cid])) if t]
            since = max(known) if known else asks_at.get(by_id[cid]["ask"])
        waits[cid] = {"unlocks_at": unlocks, "waiting_since": since}
    on_you = sum(1 for c in yours if reachable(c))
    running = sum(1 for c in open_ids if c not in user and rows[c]["state"] == "running")
    measured = [finish[c] for c in machine if math.isfinite(finish[c])]

    def held_by(seeds: set[str]) -> set[str]:
        """The open steps that wait, directly or not, on one of *seeds*."""
        found: set[str] = set()
        todo = list(seeds)
        while todo:
            for nxt in behind.get(todo.pop(), set()) - found:
                # A running step has its own end whatever it was listed after (:func:`_run`).
                if rows[nxt]["state"] not in ("done", "running"):
                    found.add(nxt)
                    todo.append(nxt)
        return found

    # Behind a merging wait is no one: the pull request merges on its own when green. Nor behind
    # one that is getting ready: there is nothing to press yet. Their work still has no end
    # until the merge, so it counts as unknown, never as behind you.
    unready = {c for c in answered if by_id[c].get("card_id") in questions.resting}
    unready |= getting_ready  # a look with nothing to press yet holds its work the same way
    blocked = held_by(user - merging - unready)
    behind_you = sum(1 for c in blocked & machine if rows[c]["state"] not in _SETTLED)
    unk_ids = {u[2] for u in unk}
    behind_merge = sum(
        1
        for c in (held_by(merging | unready) - blocked - unk_ids) & machine
        if rows[c]["state"] not in _SETTLED
    )
    overdue = sum(1 for c in machine if rows[c].get("overdue"))
    idle = sum(1 for c in machine if rows[c].get("idle") and not rows[c].get("overdue"))
    short = unk or overdue or idle or behind_you or behind_merge
    basis = "lower_bound" if short else "measured"
    steps = [*(e for e in record.get("finished", []) if isinstance(e, dict)), *cps]
    added = {s["id"] for s in steps if (s.get("listed_at") or 0) >= now - GROWTH_S}
    done = {cid for cid, end in ends_by_id.items() if (end or 0) >= now - GROWTH_S}
    return {
        "counts": {
            "left": len(open_ids),
            "on_you": on_you,
            "on_you_now": on_you,
            "waiting": len(open_ids) - on_you - running - len(merging),
            "running": running,
            "merging": len(merging),
        },
        "machine_finish_at": (
            round(now + max(measured) * 60) if measured and basis == "measured" else None
        ),
        "machine_unknown": len(unk) + behind_you + behind_merge,
        "finish_basis": basis,
        "behind_you": behind_you,
        "behind_merge": behind_merge,
        "overdue": overdue,
        "idle": idle,
        "added_6h": len(added),
        "done_6h": len(done),
        "on_you_after": len(reached),
        "unknown_step": min((u for u in unk if _unmeasured(rows[u[2]])), default=(None,) * 3)[2],
        "asks": {
            ask["id"]: {
                "finish_at": at(
                    {c for c in machine if by_id[c]["ask"] == ask["id"]}, finish, unknown
                ),
                "waits_on_you": any(by_id[c]["ask"] == ask["id"] and reachable(c) for c in yours),
            }
            for ask in record.get("asks", [])
        },
        "waits": waits,
        "unasked": unasked,
        "quiet": quiet,
        "merging": merging,
        "getting_ready": getting_ready,
        "queued": answered,
    }


def _placed(record: Mapping[str, Any]) -> set[str]:
    """The message ids the stored record files: by an ask, as a reply, or auto-placed."""
    return (
        {a.get("message_id") for a in record.get("asks", [])}
        | set(record.get("replies", []))
        | set(record.get("auto_named", []))
    )


def _unplaced(record: Mapping[str, Any], facts: Facts) -> list[dict[str, Any]]:
    placed = _placed(record)
    out = []
    for msg in facts.messages:
        if msg.id in placed:
            continue
        later = sum(1 for at in facts.replies_at if at > msg.at)
        out.append(
            {
                "id": msg.id,
                "at": msg.at,
                "text": msg.text,
                "stale": later >= STALE_AFTER_REPLIES,
            }
        )
    return out


def unplaced_count(store: Any, session_id: str, state: ProgressState | None = None) -> int:
    """How many of the newest page of messages the view's ``unplaced`` list would hold.

    It runs on every lead prompt, so it never holds one up: it reads the state without its
    lock, reads one page of messages and answers 0 on any error. 0 at once without a record.
    The state file's read is not bounded.
    """
    try:
        record = read_record(state or shared_state(), session_id, COUNT_LOCK_WAIT_S)
        if not record:
            return 0
        since = record.get("first_write_at") or 0.0
        markers = item_markers(session_id, record, COUNT_LOCK_WAIT_S)
        messages, _ = new_messages(store, session_id, since, pages=1, markers=markers)
        return len(_unplaced(record, Facts(messages=messages)))
    except Exception:  # noqa: BLE001 (a missing count beats a late or failed prompt)
        _logger.debug("progress: could not count unplaced messages", exc_info=True)
        return 0


def _cap_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every running row, then other open rows, then the newest finished ones, to
    :data:`FALLBACK_ROWS` (more only when more are running), in their original order."""
    order = sorted(
        range(len(rows)),
        key=lambda i: (
            {"running": 0, "done": 2, "dropped": 3}.get(rows[i]["state"], 1),
            -(rows[i].get("ended_at") or rows[i].get("started_at") or 0),
        ),
    )
    running = sum(1 for r in rows if r["state"] == "running")
    keep = set(order[: max(FALLBACK_ROWS, running)])
    return [row for i, row in enumerate(rows) if i in keep]


def _fallback(facts: Facts) -> dict[str, Any]:
    """The view for a session with no record: its todos, child sessions and helpers."""
    status = {"completed": "done", "in_progress": "running", "pending": "next"}
    rows: list[dict[str, Any]] = []
    for todo in facts.todos:
        if not isinstance(todo, dict) or not isinstance(todo.get("content"), str):
            continue
        rows.append(
            {
                "name": clean_name(todo["content"])[:NAME_MAX],
                "state": status.get(str(todo.get("status")), "next"),
                "owner": "lead",
                "owner_label": "Lead",
                "started_at": None,
                "ended_at": None,
                "count": None,
            }
        )
    for child in facts.children.values():
        # No record says what was asked of it: an idle child with no status has finished.
        written = "running" if child.status == labels.WORKING else "done"
        state = _child_state(child, written, first=False)
        rows.append(
            {
                "name": clean_name(child.title),
                "state": state,
                "owner": f"session:{child.id}",
                "owner_label": child.title,
                "started_at": child.created_at,
                "ended_at": child.updated_at if state == "done" else None,
                "count": list(child.count) if child.count else None,
            }
        )
    for helper in facts.helpers:
        rows.append(
            {
                "name": clean_name(helper.description)[:NAME_MAX],
                "state": "running" if helper.running else "done",
                "owner": f"agent:{helper.description}",
                "owner_label": helper.description,
                "started_at": helper.started_at,
                "ended_at": helper.ended_at,
                "count": None,
            }
        )
    counted = [r for r in rows if r["state"] not in _NOT_COUNTED]
    shown = _cap_rows(rows)
    running = sum(1 for r in counted if r["state"] == "running")
    left = sum(1 for r in counted if r["state"] != "done")
    return {
        "has_record": False,
        "counts": {
            "done": sum(1 for r in counted if r["state"] == "done"),
            "running": running,
            "total": len(counted),
            "left": left,
            "on_you": 0,
            "on_you_now": 0,
            "waiting": left - running,
            "merging": 0,
        },
        "finish_at": None,
        "machine_finish_at": None,
        "machine_unknown": 0,
        "finish_basis": "measured",
        "behind_you": 0,
        "overdue": 0,
        "idle": 0,
        "added_6h": 0,
        "done_6h": 0,
        "on_you_after": 0,
        "finished": [],
        "waits_on_user": False,
        "finish_unknown": False,
        "unknown_step": None,
        "unknown_reason": None,
        "moved": None,
        "asks": [],
        "rows": shown,
        "hidden": len(rows) - len(shown),
        "unplaced": [],
    }


def _draw_as_waiting(row: dict[str, Any], keep_state: bool = False) -> None:
    """Show a user step with no real question as waiting, and mark it so the page does not
    draw it as the user's from its owner alone. A quiet merge wait (*keep_state*) is only
    marked: its state is the step's own and never changes with the Git mode."""
    row["unasked"] = True
    if not keep_state and row["state"] in ("needs_you", "running"):
        row["state"] = "next"


def _added_min(entry: Mapping[str, Any]) -> int | None:
    """Minutes an ask's arrival added to the finish; ``None`` when it added none to measure.

    An ask can only add time: a write that also closes steps can pull the finish earlier,
    and that is not the ask's doing. Checked at read time, so stored records are covered.
    """
    before, after = entry.get("before"), entry.get("after")
    if not isinstance(before, (int, float)) or not isinstance(after, (int, float)):
        return None
    return round((after - before) / 60) if after - before >= 60 else None


def _moved(log: list[Any]) -> dict[str, Any] | None:
    """``{before, after, asks}``: the time the asks added to a known finish.

    ``before`` is the first counted entry's, and ``after`` is that plus what each counted
    entry added, so a write in between that pulled the finish earlier never shows.

    An entry with no finish before it (the first ask, or one added when everything was done)
    or none at least a minute later is left out; no such entries means ``None``.
    """
    moves = [e for e in log if isinstance(e, dict) and _added_min(e) is not None]
    if not moves:
        return None
    before = moves[0]["before"]
    added = sum(e["after"] - e["before"] for e in moves)
    return {"before": before, "after": before + added, "asks": len(moves)}


def _who(
    cps: list[Mapping[str, Any]], facts: Facts, helpers: Mapping[str, Helper]
) -> dict[str, tuple[str | None, str | None]]:
    """``{checkpoint id: (model family, effort)}`` of whoever runs it, where that is known:
    the matched helper's Agent call, the child session, or the lead itself."""
    out: dict[str, tuple[str | None, str | None]] = {}
    for cp in cps:
        kind, _, rest = cp["owner"].partition(":")
        if kind == "agent" and cp["id"] in helpers:
            helper = helpers[cp["id"]]
            out[cp["id"]] = (helper.model or cp.get("model"), helper.effort or cp.get("effort"))
        elif kind == "session" and rest in facts.children:
            out[cp["id"]] = (facts.children[rest].model, facts.children[rest].effort)
        elif cp["owner"] == "lead":
            out[cp["id"]] = (facts.lead_model, facts.lead_effort)
    return out


def _finished_view(record: Mapping[str, Any], now: float) -> list[dict[str, Any]]:
    """The record's ``finished`` of the last :data:`FINISHED_KEEP_S`, newest first, in the
    contract's shape (the stored ``started_at`` stays inside)."""
    keys = ("id", "ask", "ask_title", "name", "owner", "owner_label", "kind", "ended_at")
    kept = [
        e
        for e in record.get("finished") or []
        if isinstance(e, dict) and (e.get("ended_at") or 0) >= now - FINISHED_KEEP_S
    ]
    kept.sort(key=lambda e: -(e.get("ended_at") or 0))
    return [{k: e.get(k) for k in keys} for e in kept[:MAX_FINISHED]]


def mark_seen(
    state: ProgressState,
    session_id: str,
    user: str,
    view: Mapping[str, Any] | None,
    record: Mapping[str, Any] | None,
    now: float,
) -> dict[str, Any]:
    """Swap *user*'s stamp for this session to *now*; answer ``{seen_at, since}``.

    ``since`` is None on a first look, else what changed after the previous stamp (but never
    further back than :data:`FINISHED_KEEP_S`): the newest :data:`SINCE_DONE_SHOWN` steps
    finished, how many, the asks added and ``moved_min``, the net minutes the machine finish
    moved later (never negative); ``from`` is the previous stamp. *view* is
    :func:`reconcile`'s answer and *record* the stored one; both are
    None for a session with none, which still gets a stamp (in the state file's own map,
    so no record is made and ``last_write_at`` never moves).
    """
    with state.locked() as data:
        seen = data.setdefault("seen", {})
        previous = (seen.get(session_id) or {}).get(user)
        seen.setdefault(session_id, {})[user] = now
        if len(seen) > MAX_SESSIONS:
            newest = lambda k: max((seen[k] or {"": 0}).values())  # noqa: E731
            for key in sorted((k for k in seen if k != session_id), key=newest)[
                : len(seen) - MAX_SESSIONS
            ]:
                seen.pop(key, None)
    if not isinstance(previous, (int, float)):
        return {"seen_at": now, "since": None}
    start = max(previous, now - FINISHED_KEEP_S)
    done: dict[str, dict[str, Any]] = {}
    titles = {a["id"]: a["title"] for a in (view or {}).get("asks", [])}
    for entry in (view or {}).get("finished", []):
        done[entry["id"]] = {
            "name": entry["name"],
            "ask_title": entry["ask_title"],
            "ended_at": entry["ended_at"],
        }
    for ask in (view or {}).get("asks", []):
        for row in ask["checkpoints"]:
            if row["state"] == "done" and row.get("ended_at"):
                done[row["id"]] = {
                    "name": row["name"],
                    "ask_title": titles[ask["id"]],
                    "ended_at": row["ended_at"],
                }
    fresh = sorted(
        (d for d in done.values() if d["ended_at"] > start), key=lambda d: -d["ended_at"]
    )
    # The net change of the machine finish since the stamp, from where the first logged move
    # started to where the last one left it; a fall cancels an earlier rise.
    base: float | None = None
    last: float | None = None
    for e in (record or {}).get("machine_log", []):
        if not isinstance(e, dict) or e.get("at", 0) <= start:
            continue
        if base is None and isinstance(e.get("before"), (int, float)):
            base = e["before"]
        last = e["after"] if isinstance(e.get("after"), (int, float)) else None
    moved = max(0.0, last - base) if base is not None and last is not None else 0.0
    return {
        "seen_at": now,
        "since": {
            "from": previous,
            "done": fresh[:SINCE_DONE_SHOWN],
            "done_count": len(fresh),
            "asks_added": [
                {"title": a["title"], "at": a["at"]}
                for a in (view or {}).get("asks", [])
                if (a.get("at") or 0) > start
            ],
            "moved_min": round(moved / 60),
        },
    }


def reconcile(record: Mapping[str, Any] | None, facts: Facts, now: float) -> dict[str, Any]:
    """The JSON the GET route serves: *record* with read-time facts and the finish time."""
    if not record:
        return _fallback(facts)
    cps = list(record.get("checkpoints", []))
    helpers = _match_helpers(cps, facts)
    roles = _session_roles(cps)
    rows = {cp["id"]: _resolve(cp, facts, helpers, roles) for cp in cps}
    for cid, deps in dependencies(cps).items():
        rows[cid].update(
            after=list(deps), remaining_min=None, over=False, overdue=False, idle=False
        )
    for row in rows.values():
        kind, _, rest = row["owner"].partition(":")
        child = facts.children.get(rest) if kind == "session" else None
        if (
            child
            and row["state"] == "running"
            and not (child.busy or child.waiting)
            and child.updated_at < now - IDLE_AFTER_S
        ):
            row["idle"] = True
    sizes = {**facts.sizes, **chat_sizes(record), **chat_spans(record)}
    minutes, waits, unknown_step = _schedule(
        record,
        rows,
        now,
        sizes,
        _who(cps, facts, helpers),
        _unasked_ids(record, rows, facts.questions) | _queued_ids(record, rows, facts.questions),
    )
    line = _timeline(record, rows, now, sizes, _who(cps, facts, helpers), facts.questions)
    if waits and line["quiet"]:
        # The answer's user wait leaves quiet merge waits out, like on_you (2026-12-12). The
        # finish time and the scheduler's order above are the unquiet run's own.
        waits = _schedule(
            record,
            rows,
            now,
            sizes,
            _who(cps, facts, helpers),
            _unasked_ids(record, rows, facts.questions)
            | _queued_ids(record, rows, facts.questions)
            | line["quiet"],
        )[1]
    if unknown_step is not None and not _unmeasured(rows[unknown_step]):
        unknown_step = None
    if line["unknown_step"] is not None:
        # The machines reach a step with no measured size: the finish is unknown, even where
        # the legacy finish stopped earlier at a user wait.
        unknown_step = line["unknown_step"]
    # A step both overdue and idle says overdue only, as the counts do.
    for row in rows.values():
        if row["overdue"]:
            row["idle"] = False
    reasons = (
        ("unmeasured", unknown_step is not None),
        ("overdue", line["overdue"]),
        ("idle", line["idle"]),
        ("behind_you", line["behind_you"]),
        ("behind_merge", line["behind_merge"]),
    )
    for cid, extra in line["waits"].items():
        rows[cid].update(extra)
    # After the schedule, which still reads these as the user's: nothing a machine runs.
    for cid in line["unasked"]:
        _draw_as_waiting(rows[cid])
    for cid in line["quiet"]:
        _draw_as_waiting(rows[cid], keep_state=True)
    for cid in line["queued"]:
        rows[cid]["queued"] = True  # asked and answered, the batch has not posted: waiting
        if rows[cid]["state"] in ("needs_you", "running"):
            rows[cid]["state"] = "next"
    for cid in line["merging"]:
        rows[cid]["merging"] = True
    for cid in line["getting_ready"]:
        rows[cid]["getting_ready"] = True
    counted = [r for r in rows.values() if r["state"] not in _NOT_COUNTED]
    log = record.get("finish_log") or []
    added = {e["ask"]: _added_min(e) for e in log if isinstance(e, dict) and "ask" in e}
    return {
        "has_record": True,
        "counts": {
            "done": sum(1 for r in counted if r["state"] == "done"),
            "total": len(counted),
            **line["counts"],
        },
        "machine_finish_at": line["machine_finish_at"],
        "machine_unknown": line["machine_unknown"],
        **{
            key: line[key]
            for key in ("finish_basis", "behind_you", "overdue", "idle", "added_6h", "done_6h")
        },
        "on_you_after": line["on_you_after"],
        "finished": _finished_view(record, now),
        "finish_at": None if minutes is None else round(now + minutes * 60),
        "waits_on_user": waits,
        "finish_unknown": unknown_step is not None or line["finish_basis"] != "measured",
        "unknown_step": unknown_step,
        "unknown_reason": next((name for name, holds in reasons if holds), None),
        "moved": _moved(log),
        "asks": [
            {
                "id": ask["id"],
                "title": ask["title"],
                "message_id": ask.get("message_id"),
                "at": ask.get("at"),
                "added_min": added.get(ask["id"]),
                "checkpoints": [r for r in rows.values() if r["ask"] == ask["id"]],
                **line["asks"][ask["id"]],
            }
            for ask in record.get("asks", [])
        ],
        "rows": [],
        "unplaced": _unplaced(record, facts),
    }
