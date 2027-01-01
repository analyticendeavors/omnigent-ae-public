"""The ``/v1/ae`` routes: health, capacity, the Parking Lot, gate replies, Your move, plan limits,
pull request cards, Fabric capacities, Databricks warehouses and spend, the deploy hold, the box
host's reconnect, the server's secrets by name.

2026-11-30 (Mark session done) added ``POST /sessions/{session_id}/done``: the merged pull
request card's button sets ``ae.status`` to ``review`` and posts one fixed turn asking the
session to check for running work and ask the owner before it cleans anything up.

2026-10-20 (Admin Center, Secrets) added ``GET /secrets``
(:mod:`ae_omni_policies.secrets_health`): each key ``deploy/pull-secrets.sh``
writes for the server, with whether the running server has it. Names only,
never a value, its length or a hash.

2026-10-20 (Admin Center, Box host) added ``GET /host`` and ``POST
/host/relink`` (:mod:`ae_omni_policies.host_relink`): whether the box host is
connected, what ``deploy/host-relink.sh`` last reported while it is not, and a
button that asks that helper for a sign-in link. The POST is JSON-only and
origin-checked like the deploy hold's, and refuses while the host is online,
because a relink restarts the host and ends every session on it.

2026-10-19 (Admin Center, deploy hold) added ``GET`` and ``POST /deploy/hold``
and ``POST /deploy/resume`` (:mod:`ae_omni_policies.deploy_hold`): a pause on
the box's automatic deploys for 1, 2 or 3 hours, which ends on its own and
replaces stopping the auto-update timer by hand. The POSTs are JSON-only and
origin-checked like the sidebar's ``PUT``. Resume is a POST, not a DELETE,
because the page's extension SDK sends only GET, POST and PATCH.

2026-10-24 (preset insights PR 3) added the preset review: ``PUT /roles`` now creates or deletes
the scheduled review task (:mod:`preset_review`), the reviewer's
``POST /sessions/{id}/preset-insights`` and ``.../preset-suggestions``,
``GET /preset-suggestions`` with ``POST .../{id}/apply``, ``undo``, ``dismiss`` and ``issue``
and ``POST /preset-suggestions/apply-all``
(:mod:`preset_suggestions`), and ``POST /preset-review/run`` with ``GET /preset-review``
for Settings > Roles.
2026-10-26 (model nudge) added ``GET /roles/newer-models`` (:mod:`newer_models`): the caller's
preset rows with a newer model in the same family, read only. The preset review also files one
suggestion per such row (at most three a review).
2026-10-24 (Admin Center, Presets card) added ``GET /presets?days=7|30``
(:mod:`ae_omni_policies.preset_stats`), admins only.
2026-10-29 (Admin Center, Family cost card) added ``GET /family-cost?days=7|30``
(:mod:`ae_omni_policies.family_cost`): each session family's spend; admins see all, others
their own.
Its ``POST /family-cost/settings`` saves the card's "Show cost as" and "Runaway family".
2026-10-22 (Admin Center, Azure card) added ``GET /azure-cost``
(:mod:`ae_omni_policies.azure_cost`).
2026-10-25 added ``GET /azure-cost/targets``, ``PUT`` and ``DELETE
/azure-cost/targets/{id}`` (:mod:`ae_omni_policies.cost_targets`): limits on spend and
on a running Fabric capacity, with a task-store alarm when one is crossed.
2026-11-03 (Admin Center v1.5) added ``GET /attention``, ``GET /attention/summary`` and
``POST /attention/dismiss``, ``.../restore`` and ``.../session`` (the id in the body)
(:mod:`ae_omni_policies.attention`): the Needs you list across the cards (Git repos and Box
health in phase 1), per-person dismissals, and a Review chat on one item. Admins see every
source, box admins Box health only; an id outside the caller's sources is a 404.
2026-12-23 added ``GET /attention/days``, ``/attention/days/rows`` and ``/attention/days/actions``
(:mod:`ae_omni_policies.attention_days`): the Activity tab's 7 days, a day at a time.
2026-11-27 added ``POST /approval-summary`` and ``GET /approval-summary/health``
(:mod:`ae_omni_policies.approval_summary`): one plain-English sentence for an approval card, made
by Haiku in a host service the server reaches over a Unix socket; signed in, 503 when not set up.
2026-11-09 added ``GET /tts/voices`` and ``POST /tts`` (:mod:`ae_omni_policies.tts`): natural
voices for Speak replies through Azure Speech, one sentence to mp3, signed in, rate limited.
2026-11-16 added ``POST /voice-log`` (:mod:`ae_omni_policies.voice_log`): the browser's voice event
log, kept per user in ``/data/ae-voice-logs``, signed in, 12 uploads per 10 minutes.
2026-11-08 added ``GET /home-security`` (:mod:`ae_omni_policies.home_security`): the home
app's Security tab in one line, for the Admin Center's Home security card.
2026-11-07 added ``GET /decision`` (:mod:`ae_omni_policies.decision_status`): whether the judge
model is on for the caller, why not, its calls today and its points' modes. Signed in,
numbers and labels only.
2026-10-19 (Admin Center, Databricks) added ``GET /databricks``,
``POST /databricks/warehouses/{id}/start`` and ``.../stop``, and
``POST /databricks/spend/refresh`` (:mod:`ae_omni_policies.databricks`): the
AWS MVP workspace's SQL warehouses with Start and Stop, and its spend against
its credit (when one is set). The POSTs are JSON-only and origin-checked like Fabric's,
because a Start bills until the warehouse auto stops and a Refresh wakes it;
``GET`` never starts anything and reads spend only off a warehouse already
running.

2026-10-16 (Fabric Admin) added ``GET /fabric``, ``POST /fabric/{name}/wake`` and
``POST /fabric/{name}/suspend`` (:mod:`ae_omni_policies.fabric`): each Fabric
capacity's state through its Logic App, and the page's Wake and Off buttons.
The two POSTs are JSON-only and origin-checked like Merge, because a wake
bills at least seven hours. ``/capacity`` still means session slots. The
second pass the same day added ``POST /fabric/{name}/keepawake`` with
``{"hours": 1..12}``, checked the same way and needing the suspend key, and
the probe's optional details (SKU, region, price, when it sleeps) on ``GET``.
2026-10-21 (the capacity fleet) added ``POST /fabric/{name}/scale`` with
``{"sku": "F8"}``, checked the same way: with ``AE_FABRIC_CAPACITIES_URL`` and
``AE_FABRIC_CAPACITIES_KEY`` set, ``GET`` lists every capacity the shared Logic
App finds, and wake, suspend and scale go through it (fabric.py, module note).
When the fleet fails before any write is sent, wake and suspend fall back to
the capacity's own wake Logic App, if it has one.

2026-09-26 (Dashboard open speed): ``GET /lot`` and ``GET /lot/tags`` are
served stale-while-revalidate (:mod:`ae_omni_policies.swr`, 20 seconds),
because the lot cost about 320 ms through Cloudflare on every call and the
tags 471 ms cold; every AE write to the lot (park, link, resume into a
session) drops both caches, so a Park never shows the lot as it was.

2026-09-25 (the orchestrator agent) added ``GET /sessions`` and ``POST /sessions``:
the sessions the orchestrator started, and starting one with its brief after
holding a slot under the slot cap's own lock, idempotent by ``ae.orch_key``.
Resume (``POST /lot/{task_id}/session``) became idempotent the same way: a live
session already carrying the task's ``ae.task`` is returned, not duplicated
(self-review, https://github.com/analyticendeavors/omnigent-ae/pull/41).

2026-09-24 (PR cards) added ``GET /prs``, ``GET /prs/{owner}/{repo}/{number}``
and ``POST /prs/{owner}/{repo}/{number}/merge`` (:mod:`ae_omni_policies.prs`):
the pull requests upstream tracks per session, as cards with CI, mergeability
and reviews, and a Merge button that is POST-only, JSON-only, origin-checked
and pinned to the head SHA the card showed.

2026-09-24 added ``GET /your-move`` (:mod:`ae_omni_policies.your_move`): one
payload of everything waiting on the owner (sessions that need them, lot items due,
the stopped sessions, pull requests), each source isolated.

2026-09-24 (plan limits) added ``GET /limits`` and ``POST /limits/{harness}``:
the box host's relay posts the newest Claude Code and Codex subscription
windows, and the composer's context ring shows them (``limits.py`` says where
the numbers come from).

2026-10-21 added ``GET /limits/accounts``: every signed-in account's newest
reading, for the Admin Center's Accounts card (``limits.LimitStore.accounts``).

2026-12-01 added ``POST /limits/refresh`` (admin only): runs the host's plan limits relay
once through ``limits_refresh`` and the host bridge, for the "Refresh usage" button.

2026-09-24 (after the first box deploy) added ``POST /lot/{task_id}/session``:
Resume used to copy the block and open a blank composer, and the copy failed
silently in the sandboxed frame, so the owner landed on an empty session. The route
now creates the session itself, the way the web composer does, and posts the
block as its first user message.

2026-09-25 (https://github.com/analyticendeavors/omnigent-ae/issues/28): each lot
task carries ``repo`` and each ``/lot/tags`` row its ``color`` and ``icon``;
``/lot/tags?icons=true`` adds the icons' path data for the Dashboard's tag chips.

Phase 5 (2026-09-23) added ``GET /lot/tags`` and ``POST /lot/{task_id}/link``,
the two task-store calls the worker's ``list_tags`` and ``link_issue`` tools
make, so the stdio MCP server (``ae_omni_policies.mcp``) can offer all four
worker tools through this server alone and never hold the Access token.

Mounted by ``debug_router_modules: [ae_omni_policies.router]`` in
``config/server.yaml``: ``create_app`` reads :data:`DEBUG_ROUTERS` and includes
each ``(router, prefix, tags)`` entry before the SPA mount
(``omnigent/server/app.py`` ``_load_debug_routers``). The mechanism is a plain
router mount; the "debug" in the name is upstream's, and the handoff keeps a
one-line ``extra_routers`` patch as the fallback if the key goes away.

Auth is per route, upstream's convention: every route here depends on
:func:`ae_omni_policies.auth.require_ae_user`. task-store is reached through
:class:`ae_omni_policies.taskstore.TaskStoreClient` with the service token from
the environment; the store is the system of record and these routes are a view
over it plus the session labels.

Trust boundary: most routes in this module are signed-in routes, not admin
routes. Every authenticated identity sees every top-level session on
``/capacity`` and may label any session through ``/lot/park`` and ``/gate``;
there is no per-user scoping there, because upstream's permission store is not
reachable from a router mounted this way. Admin-only (2026-10-21, pre-publication
audit A3): merging, marking ready and updating a pull request branch with the
server's GitHub token, and reading, setting or ending the deploy hold
(:func:`_admin_only`). Admin-only since 2026-10-22 (public issues 4, 18 and 19):
the Fabric wake, suspend, keep-awake and scale actions, the Databricks start,
stop and spend refresh, the host relink (it ends every live session) and the
plan-limits snapshot post, which feeds the usage gate; the box's limits relay
posts with the admin's stored login. Admin-only since 2026-10-23: ``/vault``, every
secret name in both Key Vaults, and the secrets meta post it is built from.
``/your-move`` lists only sessions the caller may open, and
``/limits?session_id=`` answers a session's account only to a caller who may
open it. Who is an admin is decided by ``GET /v1/me`` asked as the caller
(``shared_accounts_routes.admin_probe``), so signed in must never be treated
as admin.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import functools
import hashlib
import json
import logging
import math
import os
import re
import time
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Mapping,
    Sequence,
)
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from datetime import date as date_type
from typing import Annotated, Any, Literal, Self
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, Response
from omnigent._wrapper_labels import CLAUDE_NATIVE_WRAPPER_VALUE, CODEX_NATIVE_WRAPPER_VALUE
from omnigent.entities.conversation import Conversation
from omnigent.errors import ErrorCode, OmnigentError
from omnigent.inner import ae_roles
from omnigent.native import native_coding_agents
from omnigent.onboarding.claude_accounts import CLAUDE_ACCOUNT_LABEL_KEY
from omnigent.runtime import (
    get_agent_store,
    get_conversation_store,
    pending_elicitations,
    pending_inputs,
)
from omnigent.server.auth import (
    RESERVED_USER_LOCAL,
    local_single_user_enabled,
    resolve_auth_header,
)
from omnigent.server.routes._content_type import require_json_content_type
from omnigent.server.routes._origin import require_trusted_origin
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from ae_omni_policies import (
    __version__,
    access_broker,
    access_request,
    admin_cards,
    agent_judge,
    answer_queue,
    approval_summary,
    archived_return,
    areas,
    attention,
    attention_assign,
    attention_days,
    attention_dismissals,
    attention_log,
    auto_archive,
    azure_cost,
    background_shells,
    box_health,
    box_health_cleanup,
    brief_card,
    browser_click,
    card_config,
    card_markers,
    card_secrets,
    cards,
    chat_pairs,
    checkin_sweep,
    child_wake,
    claude_account,
    community_draft,
    compact_queue,
    cost_targets,
    databricks,
    decision_advisor,
    decision_report,
    decision_status,
    deploy_hold,
    deploy_hold_release,
    deploy_now,
    deploy_state,
    deploy_wrapup,
    escalation,
    fabric,
    families,
    family_cost,
    finished,
    fleet_state,
    gh_calls,
    git_center,
    git_issue_actions,
    git_issues,
    git_mode,
    git_mode_created,
    git_mode_guard,
    git_mode_pulls,
    git_personal,
    git_tokens,
    github,
    github_app,
    github_budget,
    github_callers,
    github_reader,
    held_messages,
    hold_end,
    home_security,
    host_presence,
    host_relink,
    issue_reader,
    issues_review,
    kept_press,
    labels,
    lead_handoff,
    limit_log,
    limits,
    limits_refresh,
    link_hosts,
    livestreams,
    look_carry,
    look_merge,
    master_alerts,
    master_chat,
    master_mode,
    master_notes,
    master_seen,
    merge_watch,
    model_log,
    model_watch,
    newer_models,
    owner_confirm,
    pr_compliance,
    pr_conflicts,
    pr_deploy,
    preset_log,
    preset_review,
    preset_runs,
    preset_stats,
    preset_suggestions,
    press_log,
    progress,
    prs,
    question_guard,
    question_shape,
    relay,
    release,
    reminders,
    report_push,
    review_act,
    role_prefs,
    scheduled_quiet,
    secret_alerts,
    secret_owners,
    secret_request,
    secret_rules,
    secrets_health,
    secrets_meta,
    sessions,
    shared_accounts,
    shared_accounts_routes,
    shorts_related,
    shorts_review,
    sidebar_prefs,
    slot_cap,
    slot_limit,
    social,
    social_comments,
    social_made,
    social_refs,
    social_visual,
    spawn_role,
    start_card,
    start_requests,
    stop_dismissals,
    stream_details,
    streams_site,
    tts,
    vault_inventory,
    video_checks,
    video_drafts,
    videos,
    voice_log,
    waiting,
    waiting_nudge,
    wakeups,
    walk_queue,
    watch,
    watch_fix,
    watch_host,
    watch_rules,
    work_check,
    your_move,
)
from ae_omni_policies.auth import browser_problem, require_ae_user, require_browser_caller
from ae_omni_policies.continuation import (
    DONE_CLEANUP_TEXT,
    is_child_report,
    look_approved_text,
    owner_yes_taken_back_text,
    owner_yes_text,
)
from ae_omni_policies.notes import resume_block_from_notes
from ae_omni_policies.rabbit_hole import RABBIT_HANDOFF_TEXT
from ae_omni_policies.swr import SwrCache
from ae_omni_policies.taskstore import (
    ParkFields,
    ReminderFields,
    Settings,
    TaskStoreClient,
    TaskStoreError,
    UpdateFields,
    issue_url_of,
)

_logger = logging.getLogger(__name__)

#: Bumped before and after every write request, so a cached waiting list built before a write is
#: never served after it, and a build that raced a write is never stored (PR 869 review round 1,
#: items 1, 4 and 9).
_waiting_gen = 0


async def _note_writes(request: Request) -> AsyncIterator[None]:
    """Router dependency: any request that is not a read moves the waiting generation."""
    global _waiting_gen
    writes = request.method not in ("GET", "HEAD", "OPTIONS")
    if writes:
        _waiting_gen += 1
    try:
        yield
    finally:
        if writes:
            _waiting_gen += 1


router = APIRouter(dependencies=[Depends(require_ae_user), Depends(_note_writes)])

TaskStatus = Literal["open", "active", "blocked", "done", "dropped", "all"]
GateRoute = Literal["A", "B", "C", "close"]
# The letter is the call; "close" is spelled the way the gate line offers it.
GATE_REPLY_TEXT: dict[str, str] = {"A": "A", "B": "B", "C": "C", "close": "close it"}
# Identity rides along on the loopback: the session cookie (accounts / OIDC),
# a bearer token, the proxy identity header, and the browser's Origin so the
# events route sees the same first-party request the page made.
_FORWARDED_HEADERS = ("cookie", "authorization", "origin")
_LOOPBACK_TIMEOUT_S = 30.0

# The lot and its tags, stale-while-revalidate (2026-09-26): served from what
# is held for LOT_TTL_S, then served while one background read replaces it.
# Past LOT_MAX_STALE_S a held answer is not served while task-store fails;
# the read is awaited and the failure is the route's usual 502. A change made
# outside this server (the app, the GitHub bridge closing a task) shows within
# LOT_TTL_S plus one Dashboard poll; an AE write drops both caches at once.
LOT_TTL_S = 20.0
LOT_MAX_STALE_S = 300.0


def _store_message(exc: BaseException) -> str:
    # TaskStoreError messages are written for the page; anything else by class only.
    return str(exc) if isinstance(exc, TaskStoreError) else type(exc).__name__


_lot_cache = SwrCache[tuple[str, int], dict[str, Any]](
    "parking lot", LOT_TTL_S, max_stale_s=LOT_MAX_STALE_S, describe=_store_message
)
_tags_cache = SwrCache[bool, dict[str, Any]](
    "lot tags", LOT_TTL_S, max_stale_s=LOT_MAX_STALE_S, describe=_store_message
)


def forget_lot() -> None:
    """Drop the cached lot and tags after an AE write to the lot (Your move's lot too)."""
    _lot_cache.invalidate()
    _tags_cache.invalidate()
    your_move.forget_answer()


def reset_lot_cache() -> None:
    """For tests: forget the lot and tags and cancel their background reads."""
    _lot_cache.reset()
    _tags_cache.reset()


def _with_refresh_error(answer: dict[str, Any], failed: str | None) -> dict[str, Any]:
    """The held answer, saying why the last background read failed when one did."""
    return answer if failed is None else {**answer, "refresh_error": failed}


# Error bodies follow upstream's ``{"error": {"code", "message"}}`` (the shape
# ``OmnigentError`` renders and the web client reads), with extra fields where
# the caller needs more than a sentence: the failure kind from task-store, or
# the note that must be filed by hand. Returned, not raised, because a router
# mounted from outside ``create_app`` cannot register an exception handler.
CODE_NOT_CONFIGURED = "task_store_not_configured"
CODE_STORE_UNAVAILABLE = "task_store_unavailable"
CODE_UNFILED = "task_store_unfiled"
CODE_NOT_CREATED = "task_store_not_created"
CODE_ADMIN_UNKNOWN = "admin_unknown"
CODE_REPLY_NOT_POSTED = "gate_reply_not_posted"
CODE_DONE_NOT_SET = "session_done_not_set"
CODE_RESUME_NO_TARGET = "resume_no_target"
CODE_RESUME_NOT_CREATED = "resume_session_not_created"
CODE_RESUME_NOT_POSTED = "resume_block_not_posted"

# What a resumed session runs on. The composer's default for this deployment is
# the seeded Claude Code agent (``claude-native-ui``) on the one online host
# (the box); the three variables override that without a code change.
RESUME_AGENT_ENV = "AE_RESUME_AGENT"
RESUME_HOST_ENV = "AE_RESUME_HOST"
RESUME_WORKSPACE_ENV = "AE_RESUME_WORKSPACE"
DEFAULT_RESUME_AGENT = "claude-native-ui"
# The labels the composer stamps for a native-CLI agent (upstream
# ``omnigent/_wrapper_labels.py``; web ``nativeWrapperLabelsForAgent``), so the
# session opens terminal-first like one started by hand.
_NATIVE_WRAPPERS: dict[str, str] = {
    "claude-native-ui": "claude-code-native-ui",
    "codex-native-ui": "codex-native-ui",
}
_UI_MODE_LABEL = "omnigent.ui"
_WRAPPER_LABEL = "omnigent.wrapper"


def _wrapper_labels(agent: dict[str, Any]) -> dict[str, str]:
    """The terminal-first labels for *agent* (a ``GET /v1/agents`` row): its harness decides,
    else its name, as the composer's ``nativeWrapperLabelsForAgent`` does. An agent that runs
    no native CLI (an SDK agent such as ``debby``) gets neither."""
    native = native_coding_agents.native_coding_agent_for_harness(
        agent.get("harness")
    ) or native_coding_agents.native_coding_agent_for_agent_name(agent.get("name"))
    return dict(native.presentation_labels) if native is not None else {}


class ParkRequest(BaseModel):
    """``POST /v1/ae/lot/park``: the worker's ``park_fork`` inputs plus an optional session.

    Field names match the worker's tool schema so a note filed from here and one
    filed from a chat surface carry the same lines. ``from`` is ``from_`` in code.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    thread: str = Field(min_length=1)
    state: str = Field(min_length=1)
    next: str = Field(min_length=1)
    slot: Literal["never opened", "freed", "swapped-back"]
    quadrant: Literal["hotfix", "feature", "admin"]
    est: str = Field(min_length=1)
    from_: str = Field(alias="from", min_length=1)
    summary: str | None = None
    repo: str | None = None
    tags: list[str] | None = None
    checklist: list[str] | None = None
    due_date: str | None = None
    issue_url: str | None = None
    # When given, the session is marked parked (ae.status) and pointed at the
    # task (ae.task) once the task exists.
    session_id: str | None = None

    def fields(self) -> ParkFields:
        return ParkFields(
            thread=self.thread,
            state=self.state,
            next=self.next,
            slot=self.slot,
            quadrant=self.quadrant,
            est=self.est,
            from_=self.from_,
            summary=self.summary,
            checklist=self.checklist,
            repo=self.repo,
            tags=self.tags,
            due_date=self.due_date,
            issue_url=self.issue_url,
        )


class GateReply(BaseModel):
    """``POST /v1/ae/gate/{session_id}/reply``: one of the gate's four answers."""

    model_config = ConfigDict(extra="forbid")

    route: GateRoute


class RelayPrepare(BaseModel):
    """``POST /v1/ae/relay/prepare``: which waiting session, and where it sits in the walk."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=200)
    position: int = Field(ge=1, le=relay.MAX_TOTAL)
    total: int = Field(ge=1, le=relay.MAX_TOTAL)
    card: bool = False


class FinishedPrepare(BaseModel):
    """``POST /v1/ae/finished/prepare``: the sessions already shown in this walk, or one."""

    model_config = ConfigDict(extra="forbid")

    card: bool = True
    exclude: list[str] = Field(default_factory=list, max_length=finished.MAX_EXCLUDE)
    only: str | None = Field(default=None, max_length=64)


class DeployNowPrepare(BaseModel):
    """``POST /v1/ae/deploy/now/prepare``: the tag, whether a failure backoff may apply, and
    whether the release restarts the host."""

    model_config = ConfigDict(extra="forbid")

    tag: str = Field(min_length=1, max_length=60)
    #: Read on the host by the connector; ``True`` (the default) opens a ticket.
    backoff: bool = True
    #: Whether the release restarts the host, read by the connector from the script's
    #: ``host-verdict``; ``True`` (the default) names every running turn as cut.
    host_restart: bool = True


class LinkRequest(BaseModel):
    """``POST /v1/ae/lot/{task_id}/link``: the worker's ``link_issue`` inputs, minus the id."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1)
    label: str = "GitHub issue"


class CompleteRequest(BaseModel):
    """``POST /v1/ae/lot/{task_id}/complete``: how the work ended, and what to say on the issue.

    ``note`` (2026-12-02) is appended to the task's own note before it closes;
    ``summary`` is the linked issue's closing comment. Both together are refused.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["done", "dropped"] = "done"
    summary: str = ""
    note: str | None = Field(default=None, max_length=20_000)


class UpdateRequest(BaseModel):
    """``POST /v1/ae/lot/{task_id}/update``: the worker's ``update_task`` inputs, minus the id.

    ``list`` is the worker's field name; it is ``list_name`` in code. Shape only here;
    what the values mean is checked by :meth:`TaskStoreClient.update`.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    title: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=20_000)
    append_notes: str | None = Field(default=None, max_length=20_000)
    due_date: str | None = Field(default=None, max_length=20)
    due_time: str | None = Field(default=None, max_length=20)
    add_tags: list[str] | None = Field(default=None, max_length=20)
    remove_tags: list[str] | None = Field(default=None, max_length=20)
    quadrant: Literal["hotfix", "feature", "admin", "neither"] | None = None
    est: str | None = Field(default=None, max_length=100)
    list_name: str | None = Field(default=None, alias="list", max_length=200)

    def fields(self) -> UpdateFields:
        return UpdateFields(
            title=self.title,
            notes=self.notes,
            append_notes=self.append_notes,
            due_date=self.due_date,
            due_time=self.due_time,
            add_tags=self.add_tags,
            remove_tags=self.remove_tags,
            quadrant=self.quadrant,
            est=self.est,
            list_name=self.list_name,
        )


class ReminderRequest(BaseModel):
    """``POST /v1/ae/lot/create``: the worker's ``create_task`` inputs.

    ``list`` is the worker's field name; it is ``list_name`` in code.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    list_name: str | None = Field(default=None, alias="list", max_length=200)
    due_date: str | None = None
    due_time: str | None = None
    notes: str | None = Field(default=None, max_length=20_000)
    checklist: list[str] | None = Field(default=None, max_length=50)
    tags: list[str] | None = Field(default=None, max_length=20)
    quadrant: Literal["hotfix", "feature", "admin", "neither"]
    est: str = Field(min_length=1, max_length=100)

    def fields(self) -> ReminderFields:
        return ReminderFields(
            title=self.title,
            list_name=self.list_name,
            due_date=self.due_date,
            due_time=self.due_time,
            notes=self.notes,
            checklist=self.checklist,
            tags=self.tags,
            quadrant=self.quadrant,
            est=self.est,
        )


class KeepAwakeRequest(BaseModel):
    """``POST /v1/ae/fabric/{name}/keepawake``: how many more hours, whole, 1 to 12.

    Strict: ``"4"`` or ``4.5`` is a 422, so the Logic App never sees a value
    it would refuse with a 400.
    """

    model_config = ConfigDict(extra="forbid")

    hours: StrictInt = Field(ge=fabric.KEEP_AWAKE_HOURS_MIN, le=fabric.KEEP_AWAKE_HOURS_MAX)


class ScaleRequest(BaseModel):
    """``POST /v1/ae/fabric/{name}/scale``: the new size, one of ``fabric.SKU_CHOICES``.

    The allowlist is checked by fabric.py (a 400 naming the choices), before any call.
    """

    model_config = ConfigDict(extra="forbid")

    sku: StrictStr = Field(min_length=1, max_length=16)


class MergeRequest(BaseModel):
    """``POST /v1/ae/prs/{owner}/{repo}/{number}/merge``: the head the card showed, and how.

    ``sha`` is required: the merge is pinned to it, so a commit pushed after
    the card was read makes the merge a 409 instead of merging it unseen.
    ``method`` defaults to the card's ``default_method``, which is its
    recommended method (2026-09-28). ``session_id`` names
    the session the card sits in, so the answer can offer to set it to review.
    """

    model_config = ConfigDict(extra="forbid")

    sha: str = Field(min_length=7, max_length=64, pattern=r"^[0-9a-f]+$")
    method: github.MergeMethod | None = None
    session_id: str | None = None


class ReadyRequest(BaseModel):
    """The head SHA shown on the card before marking a draft ready."""

    model_config = ConfigDict(extra="forbid")

    sha: str = Field(min_length=7, max_length=64, pattern=r"^[0-9a-f]+$")


class UpdateBranchRequest(ReadyRequest):
    """The displayed head SHA to pin an asynchronous branch update."""


def _error(status_code: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        status_code=status_code, content={"error": {"code": code, "message": message, **extra}}
    )


def _settled_card() -> JSONResponse:
    """409 for an act on a question already answered or closed. ``settled`` tells the page to let
    the card go; every other 409 (a busy or archived chat) leaves it open (2026-12-16)."""
    return _error(
        409,
        ErrorCode.CONFLICT,
        "that question was already answered or closed",
        settled=True,
    )


def _press_mark(
    request: Request, repo: str, number: int, head: str | None, session_id: str | None = None
) -> None:
    """Say the route has identified the user and the pull request, so :func:`_pressed` logs
    whatever it answers (2026-12-12)."""
    request.state.press = {
        "pr": f"{repo}#{number}".lower(),
        "head": head,
        "session_id": session_id,
    }


def _press_wrote(request: Request) -> None:
    """Say the route's write has landed, so a later failed read still logs as done."""
    mark = getattr(request.state, "press", None)
    if mark is not None:
        mark["wrote"] = True


def _press_kept(request: Request) -> None:
    """Say the press is only held (:mod:`.kept_press`): it logs as ``kept``, not ``done``."""
    mark = getattr(request.state, "press", None)
    if mark is not None:
        mark["kept"] = True


def _press_unsure(request: Request) -> None:
    """Say the route's write may have landed (GitHub did not answer it), so its error logs as
    ``error_after_write`` rather than ``failed``."""
    mark = getattr(request.state, "press", None)
    if mark is not None:
        mark["unsure"] = True


_PRESS_TASKS: set[asyncio.Task[Any]] = set()


def _press_entry(
    route: str, request: Request, answer: Any, user: str | None, error: BaseException | None = None
) -> dict[str, Any]:
    mark = dict(request.state.press)
    wrote = bool(mark.pop("wrote", False))
    unsure = bool(mark.pop("unsure", False))
    kept = bool(mark.pop("kept", False))
    status = getattr(answer, "status_code", 200)
    detail: str | None = None
    if error is not None:
        # An error after the write landed (a merge that went through, then a failed read)
        # says so, so the entry still answers "did this press reach GitHub" (2026-12-13).
        outcome = "error_after_write" if wrote else "error"
        detail = type(error).__name__
    else:
        if status >= 400:
            code = ""
            with contextlib.suppress(ValueError, AttributeError, TypeError, KeyError):
                code = str(json.loads(answer.body)["error"]["code"])
            detail = f"{status} {code}".strip()
        if wrote:
            outcome = "done"
        elif kept:
            outcome = "kept"
        elif unsure and status >= 500:
            outcome = "error_after_write"
        elif status >= 500:
            outcome = "failed"
        elif status >= 400:
            outcome = "refused"
        else:
            outcome = "done"
    headers = request.headers
    return {
        "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "route": route,
        **mark,
        "user": user,
        "auth": "bearer" if headers.get("authorization") else "cookie",
        "outcome": outcome,
        "detail": detail,
        "client": {
            "user_agent": (headers.get("user-agent") or "")[:160],
            "origin": (headers.get("origin") or "")[:160],
            "sec_fetch_site": (headers.get("sec-fetch-site") or "")[:40],
        },
    }


def _press_spawn(
    route: str, request: Request, answer: Any, user: str | None, error: BaseException | None
) -> None:
    """Start the log write without waiting for it; a failure never reaches the caller."""
    try:
        entry = _press_entry(route, request, answer, user, error)
        task = asyncio.create_task(asyncio.to_thread(press_log.record, entry))
    except Exception:  # noqa: BLE001 (a log write must never change the route's answer)
        _logger.warning("press log entry for %s not written", route, exc_info=True)
        return
    _PRESS_TASKS.add(task)
    task.add_done_callback(_PRESS_TASKS.discard)


def _pressed(route: str) -> Callable[[Any], Any]:
    """Write one :mod:`.press_log` line after an owner write route answers or raises, once
    the route has called :func:`_press_mark`. The write is not awaited and never changes the
    answer (2026-12-12)."""

    def decorate(fn: Any) -> Any:
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            request = kwargs["request"]
            request.state.press = None
            try:
                answer = await fn(*args, **kwargs)
            except BaseException as exc:
                if request.state.press is not None:
                    _press_spawn(route, request, None, kwargs.get("user"), exc)
                raise
            if request.state.press is not None:
                _press_spawn(route, request, answer, kwargs.get("user"), None)
            return answer

        return wrapper

    return decorate


def _not_found(message: str) -> JSONResponse:
    return _error(404, ErrorCode.NOT_FOUND, message)


def _not_configured(settings: Settings) -> JSONResponse:
    return _error(
        503,
        CODE_NOT_CONFIGURED,
        "task-store is not configured: set AE_TASK_STORE_URL (the app's origin), "
        "AE_CF_ACCESS_CLIENT_ID and AE_CF_ACCESS_CLIENT_SECRET (the Cloudflare Access "
        "service token) in the server's environment.",
        url=settings.app_url,
    )


def _store_failure(exc: TaskStoreError) -> JSONResponse:
    return _error(
        502, CODE_STORE_UNAVAILABLE, str(exc), kind=exc.result.kind, status=exc.result.status
    )


async def _conversation(session_id: str) -> Conversation | None:
    return await asyncio.to_thread(get_conversation_store().get_conversation, session_id)


async def _set_labels(session_id: str, updates: dict[str, str]) -> None:
    await asyncio.to_thread(get_conversation_store().set_labels, session_id, updates)


def forwarded_headers(request: Request) -> dict[str, str]:
    """The caller's identity headers, for a request the server makes on the caller's behalf."""
    names = {*_FORWARDED_HEADERS, resolve_auth_header().lower()}
    return {key: value for key, value in request.headers.items() if key.lower() in names}


async def _loopback(
    request: Request, method: str, path: str, body: dict[str, Any] | None = None
) -> httpx.Response:
    """Call this server's own *path* as the caller.

    In-process through ``httpx.ASGITransport`` by default, so nothing depends on
    the server knowing its own address; ``AE_SELF_URL`` switches to a real HTTP
    call for a deployment that fronts the app with something the routes need to
    see (a proxy that injects identity).
    """
    headers = forwarded_headers(request)
    if body is not None:
        headers["content-type"] = "application/json"
    self_url = (os.environ.get("AE_SELF_URL") or "").rstrip("/")
    if self_url:
        async with httpx.AsyncClient(base_url=self_url, timeout=_LOOPBACK_TIMEOUT_S) as http:
            return await http.request(method, path, json=body, headers=headers)
    transport = httpx.ASGITransport(app=request.app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://ae-loopback", timeout=_LOOPBACK_TIMEOUT_S
    ) as http:
        return await http.request(method, path, json=body, headers=headers)


@contextlib.asynccontextmanager
async def _loopback_client(request: Request) -> AsyncIterator[httpx.AsyncClient]:
    """A client for this server's own API as the caller, same transport rules as :func:`_loopback`.

    For code that makes several calls (the preset review's scheduled task): a task created
    through it belongs to the caller.
    """
    headers = forwarded_headers(request)
    self_url = (os.environ.get("AE_SELF_URL") or "").rstrip("/")
    if self_url:
        client = httpx.AsyncClient(base_url=self_url, timeout=_LOOPBACK_TIMEOUT_S, headers=headers)
    else:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=request.app),
            base_url="http://ae-loopback",
            timeout=_LOOPBACK_TIMEOUT_S,
            headers=headers,
        )
    async with client as http:
        yield http


def _post_failure(posted: httpx.Response) -> str | None:
    """Why a message posted to a session did not arrive, or ``None``. A policy refusal is a
    2xx with ``denied``, so the status code alone does not tell."""
    if posted.status_code >= 300:
        return f"{posted.status_code} {posted.text[:200]}"
    denied = compact_queue.denied_reason(posted.text)
    return f"refused: {denied}" if denied else None


async def _loopback_post(request: Request, path: str, body: dict[str, Any]) -> httpx.Response:
    """POST *body* to this server's own *path* as the caller (see :func:`_loopback`)."""
    return await _loopback(request, "POST", path, body)


async def _admin_only(request: Request, user: str | None, action: str) -> JSONResponse | None:
    """``None`` for an OmniGent admin, else the 403 ``shared_accounts_routes`` answers.

    Admin is ``GET /v1/me`` asked as the caller (``shared_accounts_routes.admin_state``),
    so a single-user runtime's one user passes and a signed-in non-admin does not.
    Added 2026-10-21 (pre-publication audit A3): merging with the server's GitHub
    token and holding deploys are admin actions once a second account exists.
    When ``/v1/me`` cannot be asked (2026-10-28) the answer is a retriable 503, so a slow
    loopback never turns an admin into a refused non-admin.
    """
    verdict = await shared_accounts_routes.admin_state(request, user)
    if verdict is True:
        return None
    if verdict is None:
        return _error(
            503,
            CODE_ADMIN_UNKNOWN,
            f"Could not check whether you can {action}: the server's own sign-in check "
            "did not answer. Retry in a few seconds.",
        )
    return _error(
        403,
        shared_accounts_routes.CODE_ADMIN_ONLY,
        f"Only an OmniGent admin can {action}; ask an admin to do it.",
    )


def _transport_failure(exc: httpx.HTTPError, step: str) -> str:
    """What a failed in-process call tells the caller; the details stay in the log.

    httpx's own text names the loopback URL it tried, so it is logged here and
    never sent (2026-10-22, CodeQL py/stack-trace-exposure on the public repo).
    A refused connection never reached the server, so a retry is safe; a timeout
    or a dropped connection may have landed, so the caller checks first.
    """
    _logger.warning("%s failed: %r", step, exc)
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return "could not reach the server; try again, and if it repeats the server log says why"
    if isinstance(exc, httpx.TimeoutException):
        return "timed out before an answer, so it may have gone through; check before trying again"
    return (
        "the connection dropped before an answer, so it may have gone through; "
        "check before trying again"
    )


def _acl_user(user: str | None) -> str | None:
    """The identity to filter session listings by; ``None`` on a single-user runtime."""
    return None if user is None or user == RESERVED_USER_LOCAL else user


async def _own_session_ids(who: str | None) -> set[str] | None:
    """The ids of the top-level sessions *who* may open; ``None`` on a single-user runtime."""
    if who is None:
        return None
    rows = await asyncio.to_thread(lambda: sessions.list_top_level(accessible_by=who))
    return {row.id for row in rows}


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    """Liveness plus whether task-store is configured (not whether it answers).

    Open to a caller without an identity, as a liveness check is; the task store's URL
    is the box owner's, so only a caller known to be an admin sees it (2026-10-28).
    """
    settings = Settings.from_env()
    try:
        who = await require_ae_user(request)
    except (OmnigentError, HTTPException):
        return {
            "ok": True,
            "version": __version__,
            "task_store": {"configured": settings.configured},
        }
    task_store: dict[str, Any] = {"configured": settings.configured}
    if await shared_accounts_routes.is_admin(request, who):
        task_store["url"] = settings.app_url
    return {"ok": True, "version": __version__, "task_store": task_store}


@router.get("/schedule-defaults")
async def schedule_defaults() -> dict[str, Any]:
    """The server's own clock and default project, for the schedule seeder and
    the check-in tool (2026-10-22): ``AE_TASK_STORE_TZ`` (UTC when unset) and
    ``OMNIGENT_SCHEDULED_TASK_DEFAULT_PROJECT`` (``None`` when unset). Both are
    server settings, and the seeder runs on another machine's environment."""
    project = (os.environ.get("OMNIGENT_SCHEDULED_TASK_DEFAULT_PROJECT") or "").strip()
    return {"timezone": Settings.from_env().tz, "project": project or None}


@router.get("/link-hosts")
async def get_link_hosts(
    _user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, list[str]]:
    """The hosts besides .gov that an extension page may open (``AE_LINK_HOSTS``)."""
    return {"hosts": list(link_hosts.listed())}


@router.get("/capacity")
async def capacity(
    user: Annotated[str | None, Depends(require_ae_user)],
    session: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    """Every top-level session bucketed by ``ae.status``, with elapsed time and NEXT.

    ``limit``, ``helpers_count`` and the family cap come from one cap in one read of the
    policy store (2026-10-26). Each working row carries ``helper``; ``own_helper`` says
    whether the session named by ``?session=`` is one, loaded in the web cache or not;
    it is ``None`` unless the caller owns that session, so it cannot probe another
    user's sessions.

    ``working`` holds the slots (``ae.status=working``, not waiting on the human);
    ``blocked`` is derived: working but ``pending_elicitation_count > 0``, or
    working with a failed last turn (``failed`` on the row says which; neither
    holds a slot, 2026-09-25). ``resting`` is working but quiet: it holds no slot until its
    next message (:func:`sessions.split_working`); ``quiet_since`` is the last time anything
    in its group moved. ``unlabelled_running`` catches sessions the slot
    cap has not placed yet.
    """
    who = _acl_user(user)
    rows, rules, mine = await asyncio.gather(
        asyncio.to_thread(sessions.list_top_level),
        asyncio.to_thread(slot_limit.resolve),
        _own_session_ids(who),
    )
    # A side chat whose source was archived or deleted is no slot (2026-11-17).
    rows = await asyncio.to_thread(sessions.drop_orphan_side_chats, rows)
    limit, helpers = rules.limit, rules.helpers_count
    by_id = {row.id: row for row in rows}
    own_helper = None
    if session in by_id and await _may_write_session(user, session):
        own_helper = sessions.is_helper(by_id[session], by_id)
    now = time.time()
    # The clock, in the zone resurface dates are reckoned in, so a scheduled
    # agent can say which lot items resurface today without guessing the date
    # (the scheduled agents, Phase 5, 2026-09-23).
    settings = Settings.from_env()
    local_now = datetime.fromtimestamp(now, ZoneInfo(settings.tz))
    summaries = sorted(
        (sessions.summarize(row, now=now) for row in rows), key=lambda item: item.started
    )
    keys = sessions.family_keys(rows)
    count = await asyncio.to_thread(sessions.slot_count, rows, helpers_count=helpers)
    resting = {row.id for row in count.resting}
    groups = sessions.activity_groups(rows) if resting else {}
    by_status: dict[str, list[dict[str, Any]]] = {
        "working": [],
        "resting": [],
        "blocked": [],
        "review": [],
        "parked": [],
        "reference": [],
        "unlabelled_running": [],
    }
    for item in summaries:
        if master_chat.is_master(item.id):
            continue  # the master chat holds no slot and is no part of the box's capacity
        if item.status == labels.WORKING:
            held = not (item.blocked or item.failed)
            row = item.as_dict() | {
                "family": keys.get(item.id, item.id),
                "helper": sessions.is_helper(by_id[item.id], by_id),
            }
            if item.id in resting:
                row["quiet_since"] = max(map(sessions.last_moved, groups[item.id]))
                by_status["resting"].append(row)
            else:
                by_status["working" if held else "blocked"].append(row)
        elif item.status in by_status:
            by_status[item.status].append(item.as_dict())
        elif item.status is None and item.live_status == "running":
            by_status["unlabelled_running"].append(item.as_dict())
    # The counts above are the box's; the rows are the caller's (2026-10-28): a title and a
    # NEXT line say what someone is working on, which another user must not read.
    slots_used = count.used
    others_working = 0
    if mine is not None:
        others_working = sum(1 for row in by_status["working"] if row["id"] not in mine)
        by_status = {
            name: [row for row in rows_ if row["id"] in mine] for name, rows_ in by_status.items()
        }
    return {
        "limit": limit,
        "helpers_count": helpers,
        "own_helper": own_helper,
        # Working sessions of other users: in slots_used, never listed (2026-10-28).
        "others_working": others_working,
        # One slot per lead (2026-10-23): its helpers hold none, unless Settings counts
        # them (2026-10-26); a helper whose lead is not working holds nothing when off.
        "slots_used": slots_used,
        # Whether the sidebar draws a moon on the resting rows (2026-12-18, AE_RESTING_MOON).
        "moon": start_card.moon(),
        "now": local_now.isoformat(timespec="seconds"),
        "today": local_now.date().isoformat(),
        "timezone": settings.tz,
        **by_status,
    }


@router.get("/limit-log", response_model=None)
async def limit_log_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    days: Annotated[int, Query(ge=1, le=limit_log.MAX_DAYS)] = 14,
) -> dict[str, Any] | JSONResponse:
    """What the slot cap decided beside what the planned rules would (:mod:`.limit_log`).

    Admin only: the records name every user's session ids.
    """
    if (refused := await _admin_only(request, user, "read the limit log")) is not None:
        return refused
    return await asyncio.to_thread(limit_log.report, days)


@router.get("/release")
async def release_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any]:
    """The release the box runs, the newest tagged, and the sessions a deploy waits on.

    For the Session Dashboard's release row (``release.py``, 2026-10-17). A non-admin
    reads the same row with ``env_missing`` emptied (2026-10-28): the names of server
    settings are the admin's.
    """
    answer = await release.status()
    if await shared_accounts_routes.is_admin(request, user):
        return answer
    return {**answer, "env_missing": []}


@router.get("/prs/{owner}/{repo}/{number}/deploy", response_model=None)
async def pull_request_deploy(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    owner: str,
    repo: str,
    number: Annotated[int, Path(ge=1)],
    session_id: Annotated[str | None, Query(max_length=120)] = None,
) -> dict[str, Any] | JSONResponse:
    """Whether the running release contains a merged pull request (``pr_deploy.py``).

    For the chat's action dock and merged row (2026-10-20). GitHub off or
    failing answers ``state: unknown`` with the reason in ``error``, not an error.
    A non-admin is answered only for a pull request their sessions track
    (:func:`_untracked_pull`, 2026-10-28): it reads with the server's token.
    """
    if (bad := _bad_repo(owner, repo)) is not None:
        return bad
    if (
        refused := await _untracked_pull(request, user, owner, repo, number, session_id)
    ) is not None:
        return refused
    return await pr_deploy.status(f"{owner}/{repo}", number)


class TtsRequest(BaseModel):
    """One sentence to speak, with a voice from ``tts.VOICES`` and a rate from ``tts.RATES``."""

    model_config = ConfigDict(extra="forbid")
    text: str
    voice: str
    rate: float


@router.get("/tts/voices", response_model=None)
async def tts_voices() -> dict[str, Any]:
    """The natural voices currently available on this server."""
    voices = list(tts.VOICES) if tts.configured() else []
    if await tts.rocky_available():
        voices.append(tts.ROCKY_VOICE)
    return {
        "voices": [
            {
                "id": v.id,
                "name": v.name,
                "provider": "rocky" if v.id == tts.ROCKY_VOICE.id else "azure",
            }
            for v in voices
        ]
    }


@router.post(
    "/tts",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def tts_speak(
    body: TtsRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> Response:
    """The mp3 for one sentence. Signed in only: the desktop app has no browser proof."""
    if not body.text.strip() or len(body.text) > tts.MAX_TEXT:
        return JSONResponse(
            status_code=422, content={"error": f"Text must be 1 to {tts.MAX_TEXT} characters."}
        )
    if body.voice not in tts.voice_ids() | {tts.ROCKY_VOICE.id} or body.rate not in tts.RATES:
        return JSONResponse(status_code=422, content={"error": "Unknown voice or rate."})
    if body.voice == tts.ROCKY_VOICE.id:
        available = tts.rocky_socket() is not None
    else:
        available = tts.configured()
    if not available:
        return JSONResponse(status_code=503, content={"error": "Natural voices are not set up."})
    if not tts.take_token(user):
        return JSONResponse(
            status_code=429, content={"error": "Too many speech requests. Try again shortly."}
        )
    if not tts.charge_chars(user, len(body.text)):
        return JSONResponse(
            status_code=429,
            content={"error": "Your daily voice budget is used up. It resets within 24 hours."},
        )
    try:
        if body.voice == tts.ROCKY_VOICE.id:
            audio = await tts.synthesize_rocky(body.text, body.rate)
            media_type = "audio/wav"
        else:
            audio = await tts.synthesize(body.text, body.voice, body.rate)
            media_type = "audio/mpeg"
    except tts.TtsUnavailable as exc:
        return JSONResponse(status_code=503, content={"error": str(exc)})
    return Response(content=audio, media_type=media_type, headers={"Cache-Control": "no-store"})


class ApprovalSummaryRequest(BaseModel):
    """A card's tool name, its derived line and its scrubbed argument preview."""

    model_config = ConfigDict(extra="forbid")
    tool: str
    line: str
    args: str


@router.get("/approval-summary/health", response_model=None)
async def approval_summary_health() -> dict[str, bool]:
    """Whether the host summary service answers."""
    return {"available": await approval_summary.available()}


@router.post(
    "/approval-summary",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def approval_summary_make(
    body: ApprovalSummaryRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> JSONResponse:
    """One plain-English sentence for an approval card. Signed in only; never echoes the input."""
    if (
        len(body.tool) > approval_summary.MAX_TOOL
        or len(body.line) > approval_summary.MAX_LINE
        or len(body.args) > approval_summary.MAX_ARGS
        or not (body.tool.strip() or body.line.strip())
    ):
        return JSONResponse(status_code=422, content={"error": "Summary request is too long."})
    if approval_summary.socket_path() is None:
        return JSONResponse(status_code=503, content={"error": "AI summaries are not set up."})
    if (refusal := approval_summary.take_call(user)) is not None:
        return JSONResponse(status_code=429, content={"error": refusal})
    try:
        text = await approval_summary.summarize(body.tool, body.line, body.args)
    except approval_summary.SummaryUnavailable as exc:
        return JSONResponse(status_code=503, content={"error": str(exc)})
    return JSONResponse(content={"text": text}, headers={"Cache-Control": "no-store"})


@router.post(
    "/voice-log",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def voice_log_upload(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> JSONResponse:
    """Keep one voice log the browser sent (``voice_log.py``): signed in only, 12 per 10 minutes.

    The body is read with a 64 KB cap and checked here rather than by the framework, so an
    oversize or malformed upload is refused before anything is parsed or written.
    """
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > voice_log.MAX_BODY_BYTES:
        return JSONResponse(status_code=413, content={"error": "The voice log is too large."})
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > voice_log.MAX_BODY_BYTES:
            return JSONResponse(status_code=413, content={"error": "The voice log is too large."})
    try:
        upload = voice_log.VoiceLogUpload.model_validate_json(bytes(raw))
    except ValidationError:
        return JSONResponse(status_code=422, content={"error": "The voice log is not valid."})
    if upload.reason not in voice_log.REASONS:
        return JSONResponse(status_code=422, content={"error": "Unknown reason."})
    # Charged last, like /tts: a refused body (413, 422) never uses up the user's quota.
    if not voice_log.allow(user):
        return JSONResponse(
            status_code=429, content={"error": "Too many voice logs. Try again shortly."}
        )
    try:
        stored = await asyncio.to_thread(voice_log.append, user, upload)
    except OSError:
        _logger.warning("voice log could not be written")
        return JSONResponse(status_code=503, content={"error": "The voice log could not be kept."})
    if not stored:
        return JSONResponse(
            status_code=503, content={"error": "Voice logs are not kept on this server."}
        )
    return JSONResponse(content={"ok": True, "lines": len(upload.lines)})


@router.get("/deploy/hold", response_model=None)
async def deploy_hold_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The deploy hold in force, if any (``deploy_hold.py`` says why it exists); admins only.

    A corrupt hold file answers ``held`` false with the reason in ``error``:
    ``deploy/auto-update.sh`` deploys then too.
    """
    if (refused := await _admin_only(request, user, "see the deploy hold")) is not None:
        return refused
    reading = await asyncio.to_thread(deploy_hold.store().read)
    released = await asyncio.to_thread(deploy_hold.store().released)
    return deploy_hold.view(reading, released=released).model_dump()


@router.post(
    "/deploy/hold",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def deploy_hold_set(
    request: Request,
    body: deploy_hold.HoldRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Hold deploys for ``hours`` (1 to 3) from now, replacing any hold; admins only.

    Without ``via`` it only extends (2026-11-30): a time that ends before the hold in force is a
    409 and changes nothing, because ending a hold early takes ``POST /deploy/resume``, which
    refuses the ways an agent usually calls.

    With ``"via": "master_chat"`` (2026-11-27) the caller needs a registered master chat and a
    hold that already runs past the asked time is left as it is (answered ``changed`` false);
    a replaced hold that still ran is remembered in the new one's ``covers``.

    With ``"via": "chat"`` and a ``session_id`` (2026-12-11) the hold is bound to that chat: the
    caller must own it. It ends when the chat goes idle, closes or fails
    (:mod:`ae_omni_policies.deploy_hold_release`). An owner hold in force wins and is left as it
    is (answered ``changed`` false, ``owner_held`` true).
    """
    if (refused := await _admin_only(request, user, "hold deploys")) is not None:
        return refused
    who = (user or "").strip() or "local"
    if body.via == "chat":
        return await _deploy_hold_for_chat(body, who, user)
    via_master = body.via == deploy_hold.VIA_MASTER
    if via_master and await _find_master(user) is None:
        return _error(409, ErrorCode.CONFLICT, _NO_MASTER_FOR_HOLD)
    try:
        if via_master:
            hold, running = await asyncio.to_thread(
                deploy_hold.store().set_via_master, body.hours, who
            )
        else:
            hold, running = await asyncio.to_thread(
                deploy_hold.store().set_no_shorter, body.hours, who
            )
    except deploy_hold.DeployHoldSaveError as exc:
        _logger.warning("deploy hold for %sh by %s not saved: %s", body.hours, who, exc)
        return _error(500, deploy_hold.CODE_NOT_SAVED, deploy_hold.NOT_SAVED_MESSAGE)
    if hold is None:
        assert running is not None
        if not via_master:
            return _error(
                409,
                ErrorCode.CONFLICT,
                f"A hold already runs until {deploy_hold.clock(running.until)}, past the time "
                "asked, so nothing changed. To shorten it, press Resume in Admin Center, "
                "Deploys, then set the new hold.",
            )
        return {
            **deploy_hold.view(deploy_hold.Reading(running)).model_dump(),
            "changed": False,
            "message": f"A hold set by {running.set_by} already runs until "
            f"{deploy_hold.clock(running.until)}, past the time asked; nothing changed.",
        }
    # hold.set_by is what the store kept, so the log names the stored user.
    _logger.info(
        "deploy hold set for %sh until %s by %s%s",
        body.hours,
        deploy_hold.clock(hold.until),
        hold.set_by,
        " via the master chat" if via_master else "",
    )
    answer = deploy_hold.view(deploy_hold.Reading(hold)).model_dump()
    if not via_master:
        return answer
    covered = (
        f" It covers the hold set by {hold.covers.by} until "
        f"{deploy_hold.clock(hold.covers.until)}; ending this one puts that hold back."
        if hold.covers is not None
        else ""
    )
    return {
        **answer,
        "changed": True,
        "message": f"Deploys are held until {deploy_hold.clock(hold.until)}.{covered}",
    }


async def _deploy_hold_for_chat(
    body: deploy_hold.HoldRequest, who: str, user: str | None
) -> dict[str, Any] | JSONResponse:
    """A chat hold for ``body.session_id`` (see :func:`deploy_hold_set`)."""
    sid = (body.session_id or "").strip()
    if not sid:
        return _error(
            422, ErrorCode.INVALID_INPUT, "A chat hold needs session_id, the chat it is for."
        )
    conv = await _conversation(sid)
    if conv is None or conv.archived or not await _may_write_session(user, sid):
        return _error(
            404,
            ErrorCode.NOT_FOUND,
            f"No open chat {sid} of yours was found, so no hold was set. Use the id of a chat "
            "that is open.",
        )
    title = sessions.display_title(conv)
    try:
        hold, running = await asyncio.to_thread(
            deploy_hold.store().set_for_chat, sid, title, body.hours, who
        )
    except deploy_hold.DeployHoldSaveError as exc:
        _logger.warning("deploy hold for chat %s by %s not saved: %s", sid, who, exc)
        return _error(500, deploy_hold.CODE_NOT_SAVED, deploy_hold.NOT_SAVED_MESSAGE)
    if hold is None:
        assert running is not None
        owner = running.kind == deploy_hold.KIND_OWNER
        whose = (
            f"A hold set by {running.set_by} (an owner hold)"
            if owner
            else f"A hold for the chat {running.title or running.session_id}"
        )
        other = not owner and running.session_id != sid
        if other:
            message = (
                f"{whose} runs until {deploy_hold.clock(running.until)}; nothing changed. "
                "This chat is NOT protected by it: retry once that hold ends."
            )
        elif not owner:
            message = (
                f"{whose} already runs until {deploy_hold.clock(running.until)}; nothing "
                f"changed. A hold never gets shorter, and a chat hold cannot run past "
                f"{deploy_hold.MAX_HOURS} hours from when it first held."
            )
        else:
            message = (
                f"{whose} already runs until {deploy_hold.clock(running.until)}; nothing changed."
            )
        return {
            **deploy_hold.view(deploy_hold.Reading(running)).model_dump(),
            "changed": False,
            "owner_held": owner,
            "message": message,
        }
    _logger.info(
        "deploy hold set for %sh until %s for chat %s by %s",
        body.hours,
        deploy_hold.clock(hold.until),
        sid,
        hold.set_by,
    )
    return {
        **deploy_hold.view(deploy_hold.Reading(hold)).model_dump(),
        "changed": True,
        "message": f"Deploys are held until {deploy_hold.clock(hold.until)}, or until this "
        "chat goes idle, closes or fails; a server-only release still goes ahead.",
    }


@router.post(
    "/deploy/resume",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def deploy_hold_resume(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """End the deploy hold now; idempotent, any body is ignored; admins only, from a browser
    (:func:`~ae_omni_policies.auth.require_browser_caller`, 2026-11-30).

    A body ``{"via": "master_chat"}`` is refused (2026-11-28): the master chat ends a hold
    through ``POST /deploy/hold/end/prepare`` and the ticket, which needs the owner's click.
    """
    if (refused := await _admin_only(request, user, "resume deploys")) is not None:
        return refused
    who = (user or "").strip() or "local"
    if await _asks_master_chat(request):
        return _error(409, ErrorCode.CONFLICT, _RESUME_VIA_REFUSAL)
    try:
        before = await asyncio.to_thread(deploy_hold.store().clear)
    except deploy_hold.DeployHoldSaveError as exc:
        _logger.warning("deploy hold not cleared for %s: %s", who, exc)
        return _error(500, deploy_hold.CODE_NOT_SAVED, deploy_hold.NOT_SAVED_MESSAGE)
    was = (
        f"was until {deploy_hold.clock(before.hold.until)}"
        if before.hold is not None
        else "none was on"
    )
    _logger.info("deploy hold cleared by %s (%s)", who, was)
    return deploy_hold.view(deploy_hold.Reading(None)).model_dump()


_NO_MASTER_FOR_HOLD = (
    "Holding deploys from the master chat needs a master chat. Open it from the sidebar first."
)


async def _asks_master_chat(request: Request) -> bool:
    """Whether the body is a JSON object with ``via`` set to ``master_chat`` (else any body is
    ignored, as before)."""
    try:
        raw = json.loads(await request.body() or b"null")
    except ValueError:
        return False
    return isinstance(raw, dict) and raw.get("via") == deploy_hold.VIA_MASTER


_RESUME_VIA_REFUSAL = (
    "A hold is ended from the master chat through its pop-up, where you click to confirm: "
    "ask the master chat to end the hold. This route ends a hold only without 'via'."
)


@router.post(
    "/deploy/hold/end/prepare",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the caller is the signed-in user
)
async def deploy_hold_end_prepare(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Open a ticket to end the caller's master chat hold; see :mod:`ae_omni_policies.hold_end`.

    Admin only. The master chat comes from the registry by the signed-in user.
    """
    if (refused := await _admin_only(request, user, "end the deploy hold")) is not None:
        return refused
    status, answer = await asyncio.to_thread(
        hold_end.prepare,
        _master_key(user),
        _acl_user(user),
        _permission_store(),
        (user or "").strip() or "local",
    )
    return answer if status == 200 else _relay_refusal(status, answer)


@router.post(
    "/deploy/hold/end/{ticket}",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the ticket is the whole request
)
async def deploy_hold_end_confirm(
    request: Request, ticket: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """End the hold against the pick the server recorded; takes the ticket only."""
    if (refused := await _admin_only(request, user, "end the deploy hold")) is not None:
        return refused
    who = (user or "").strip() or "local"
    try:
        status, answer = await asyncio.to_thread(
            hold_end.confirm,
            _master_key(user),
            _acl_user(user),
            _permission_store(),
            ticket,
            who,
        )
    except deploy_hold.DeployHoldSaveError as exc:
        _logger.warning("deploy hold not ended for %s: %s", who, exc)
        return _error(500, deploy_hold.CODE_NOT_SAVED, deploy_hold.NOT_SAVED_MESSAGE)
    if status == 200:
        _logger.info("deploy hold ended from the master chat by %s", who)
        return answer
    return _relay_refusal(status, answer)


@router.post(
    "/deploy/now/prepare",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def deploy_now_prepare(
    request: Request,
    body: DeployNowPrepare,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Open a deploy ticket for the caller's master chat; see :mod:`ae_omni_policies.deploy_now`.

    Admin only, like the hold. The master chat comes from the registry by the signed-in user,
    never from the body.
    """
    if (refused := await _admin_only(request, user, "deploy now")) is not None:
        return refused
    status, answer = await asyncio.to_thread(
        deploy_now.prepare,
        _master_key(user),
        _acl_user(user),
        _permission_store(),
        body.tag,
        body.backoff,
        body.host_restart,
    )
    return answer if status == 200 else _relay_refusal(status, answer)


@router.post(
    "/deploy/now/{ticket}",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the ticket is the whole request
)
async def deploy_now_confirm(
    request: Request, ticket: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Ask the next pass to deploy, against the pick the server recorded; takes the ticket only.

    Refuses (409, a plain sentence) unless every check in :func:`deploy_now.confirm` holds.
    """
    if (refused := await _admin_only(request, user, "deploy now")) is not None:
        return refused
    who = (user or "").strip() or "local"
    status, answer = await asyncio.to_thread(
        deploy_now.confirm,
        _master_key(user),
        _acl_user(user),
        _permission_store(),
        ticket,
        who,
    )
    if status == 200:
        _logger.info("deploy of %s requested from the master chat by %s", answer["tag"], who)
        return answer
    return (
        _relay_refusal(status, answer)
        if "busy_grew" not in answer
        else _error(409, ErrorCode.CONFLICT, str(answer["message"]), busy_grew=True)
    )


@router.get("/deploy/now")
async def deploy_now_view(
    user: Annotated[str | None, Depends(require_ae_user)],  # noqa: ARG001 (the caller check)
) -> dict[str, Any]:
    """The deploy request's state: none, pending, taken, expired or held (the hold wins)."""
    return await asyncio.to_thread(deploy_now.view)


@router.get("/github-limit")
async def github_limit_view(
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any]:
    """GitHub's hourly limit as the server's own calls last saw it, and as ``/rate_limit`` says
    when that was not within the last minute (``github.read_rate_limit``; with counts at hand
    this answers from them at once and the next answer has the new ones): the header
    badge's source (``github_budget.py``). ``warn`` is off when there is no token. The numbers are
    the bot account's REST calls; ``graphql`` holds its GraphQL calls in the same fields, ``app``
    the GitHub App's own, one row per installation. ``callers`` lists who used the bot account in
    the last hour (``github_callers.py``): ``calls`` in all and the ``graphql`` part of them. A
    chat is named only to somebody who may open it."""
    settings = github.GitHubSettings.from_env()
    await github.read_rate_limit(settings.token, settings.api_url)
    await asyncio.to_thread(gh_calls.refresh)
    callers = github_callers.top(settings.token) if settings.token else []
    titles = await asyncio.to_thread(
        _open_titles, _acl_user(user), [chat for chat, _, _ in callers if chat]
    )
    return {
        **github_budget.view(settings.token),
        "graphql": github_callers.graphql_view(settings),
        "app": github_reader.app_counts(),
        "callers": [
            {
                "label": titles.get(chat or "", label),
                "calls": calls.total(),
                "graphql": calls["graphql"],
            }
            for chat, label, calls in callers
        ],
    }


def _open_titles(who: str | None, chats: Sequence[str]) -> dict[str, str]:
    """The titles of those *chats* that *who* may open (everyone's on a single-user runtime).
    One that is gone, or that cannot be checked, is left out."""
    from omnigent.server.auth import LEVEL_READ

    titles: dict[str, str] = {}
    for chat in chats:
        try:
            row = get_conversation_store().get_conversation(chat)
            if row is not None and (who is None or _has_level(who, chat, LEVEL_READ)):
                titles[chat] = labels.clip(sessions.display_title(row), _WRAPUP_TITLE_CAP)
        except Exception as exc:  # noqa: BLE001 (a chat that cannot be checked stays unnamed)
            _logger.warning("github limit: a chat was not named (%s)", type(exc).__name__)
    return titles


#: Characters of a session title the wrap-up read returns.
_WRAPUP_TITLE_CAP = 80


@router.get("/deploy/wrapup")
async def deploy_wrapup_view(
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any]:
    """The wrap-up call before a deploy: its state, deadline and who was told, by title.

    Only sessions the caller may open are listed, with whether each has stopped
    (:mod:`ae_omni_policies.deploy_wrapup`). A control file that cannot be read answers
    state ``none``.
    """
    try:
        control = await asyncio.to_thread(deploy_wrapup.read_control)
    except ValueError:
        control = None
    if control is None:
        return deploy_wrapup.view(None, {}, {})
    told = await asyncio.to_thread(deploy_wrapup.read_told, control)
    rows = await asyncio.to_thread(lambda: sessions.list_top_level(accessible_by=_acl_user(user)))
    titles = {
        row.id: (
            labels.clip(sessions.display_title(row), _WRAPUP_TITLE_CAP),
            deploy_wrapup.session_state(row) != "busy",
        )
        for row in rows
        if row.id in told
    }
    return deploy_wrapup.view(control, told, titles)


async def _box_host(request: Request) -> tuple[dict[str, Any] | None, str | None]:
    """The box host's ``/v1/hosts`` row (``AE_RESUME_HOST`` names it when set), or why not."""
    response = await _loopback(request, "GET", "/v1/hosts")
    payload = _json_or_none(response)
    if response.status_code >= 300 or not isinstance(payload, dict):
        return None, f"listing the hosts failed: {response.status_code}"
    wanted = (os.environ.get(RESUME_HOST_ENV) or "").strip() or None
    host = host_relink.pick_host(payload.get("hosts") or [], wanted)
    if host is None:
        if wanted:
            return None, f"host {wanted} ({RESUME_HOST_ENV}) is not registered"
        if host_relink.real_hosts(payload.get("hosts") or []):
            return None, f"more than one host could be the box; set {RESUME_HOST_ENV} to one"
        return None, "no host is registered"
    return host, None


def _host_reading() -> tuple[host_relink.Status | None, host_relink.Request | None, str | None]:
    """The helper's report and any pending request; a corrupt file is a reason, not a crash."""
    current = host_relink.store()
    problems: list[str] = []
    status = asked = None
    try:
        status = current.read_status()
    except ValueError as exc:
        problems.append(str(exc))
    try:
        asked = current.read_request()
    except ValueError as exc:
        problems.append(str(exc))
    return status, asked, "; ".join(problems) or None


@router.get("/host", response_model=None)
async def host_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The box host's connection and the reconnect helper's last report (``host_relink.py``).

    Admin only (2026-10-28): it is the box's sign-in state, which only an admin can act
    on. ``can_act`` is therefore true on every 200 (kept for the card, 2026-10-22).
    """
    if (refused := await _admin_only(request, user, "see the box host")) is not None:
        return refused
    host, host_error = await _box_host(request)
    status, asked, read_error = await asyncio.to_thread(_host_reading)
    error = "; ".join(item for item in (host_error, read_error) if item) or None
    answer = host_relink.view(host, status, asked, error=error).model_dump()
    return {**answer, "can_act": True}


@router.post(
    "/host/relink",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def host_relink_request(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Ask the box's helper for a reconnect link; 409 while the host is connected or a loop runs.

    The helper restarts the host once the sign-in lands, which would end every
    live session, so a connected host is refused here and not only hidden on
    the page. A request while a link is out would queue a second login loop
    after the first, so that is refused here too (2026-10-20). Any body is ignored.
    Admin only (2026-10-22, public issue 4).
    """
    if (refused := await _admin_only(request, user, "reconnect the box host")) is not None:
        return refused
    who = (user or "").strip() or "local"
    host, host_error = await _box_host(request)
    if host is None:
        return _error(502, host_relink.CODE_NO_HOST, host_error or "the box host is unknown")
    if host.get("status") == "online":
        return _error(
            409,
            host_relink.CODE_CONNECTED,
            "The box host is connected, so it needs no reconnect link.",
        )
    status, asked, _ = await asyncio.to_thread(_host_reading)
    if host_relink.view(host, status, asked).state in host_relink.BUSY_STATES:
        return _error(
            409,
            host_relink.CODE_BUSY,
            "A reconnect link is already out; sign in with it, or wait for it to lapse.",
        )
    try:
        await asyncio.to_thread(host_relink.store().request, who)
    except host_relink.HostRelinkSaveError as exc:
        _logger.warning("host relink request by %s not saved: %s", who, exc)
        return _error(500, host_relink.CODE_NOT_SAVED, str(exc))
    _logger.info("host relink requested by %s for %s", who, host.get("name"))
    status, asked, read_error = await asyncio.to_thread(_host_reading)
    # The caller passed the admin gate above, so the card keeps its button.
    answer = host_relink.view(host, status, asked, error=read_error).model_dump()
    return {**answer, "can_act": True}


@router.get("/secrets", response_model=None)
async def secrets_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Each server secret by name with whether the server has it (``secrets_health.py``).

    Admin only (2026-10-28): the names say which services the box uses.
    """
    if (refused := await _admin_only(request, user, "see the server's secrets")) is not None:
        return refused
    return secrets_health.view().model_dump()


@router.post(
    "/secrets/meta",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def secrets_meta_post(
    request: Request,
    body: secrets_meta.MetaPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Keep the box's reading of the vault's secret attributes (names and dates, no values).

    Admin only, like ``/limits``: the box's relay (``secrets_relay.py``) posts with the
    admin's stored login. Every secret of every vault posted is kept (the Key Vault
    card lists them all); a part the post marks ``failed`` keeps its previous reading.
    ``kept`` counts the secrets held afterwards, across all vaults.

    Then the expiry alerts run in the background (``secret_alerts.py``, 2026-10-23):
    the relay's answer never waits on the task store, and a failure there is kept
    in the alerts' state for the card, not returned here.
    """
    if (refused := await _admin_only(request, user, "record secret expiry dates")) is not None:
        return refused
    try:
        kept = await asyncio.to_thread(secrets_meta.store().put, body)
    except OSError as exc:
        _logger.warning("secrets meta not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the vault reading ({exc}); check that /data is writable, "
            "then rerun the relay.",
        )
    _start_alerts()
    return {"kept": kept}


async def _box_admin(request: Request, user: str | None) -> bool:
    """Whether the caller may read the box monitor: an OmniGent admin, or named in
    ``AE_BOX_ADMINS`` (sign-in logins, compared in lower case)."""
    return await shared_accounts_routes.is_admin(request, user) or box_health.is_box_admin(user)


@router.get("/access")
async def access_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, bool]:
    """What the caller may see of the Admin Center (2026-10-28). Never lists other admins."""
    admin = await shared_accounts_routes.is_admin(request, user)
    # box_on is a boolean only: a box admin's page says Box health is off instead of drawing it.
    return {
        "admin": admin,
        "box_admin": admin or box_health.is_box_admin(user),
        "box_on": admin_cards.is_on("box"),
    }


@router.get("/box-health", response_model=None)
async def box_health_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The box monitor: heat, CPU, memory, storage and bloat, for box admins.

    The relay (``box_health_relay.py``) posts every five minutes; this is the colours
    and Needs-you lines worked out from its newest reading. It carries no folder,
    project, session or file names (``box_health.py`` says why).
    """
    if not await _box_admin(request, user):
        return _error(
            403,
            shared_accounts_routes.CODE_ADMIN_ONLY,
            "Only a box admin can see the box health; ask an admin to add your login "
            "to AE_BOX_ADMINS.",
        )
    stored = await asyncio.to_thread(box_health.store().read)
    now = datetime.now(UTC)
    record = await asyncio.to_thread(box_health_cleanup.store().read)
    shown = box_health_cleanup.decorate(
        box_health.view(stored, now, box_health.config()),
        stored,
        record,
        now,
        show_login=await shared_accounts_routes.is_admin(request, user),
    )
    return shown.model_dump(mode="json")


@router.post(
    "/box-health",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def box_health_post(
    request: Request,
    body: box_health.BoxHealthPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Keep the box's newest reading and add it to the day of history.

    OmniGent admin only, like ``/limits``: the box's relay posts with the admin's
    stored login. A box admin may read the monitor but not write to it.
    """
    if (refused := await _admin_only(request, user, "record box health")) is not None:
        return refused
    if not box_health_cleanup.labels_allowed(body):
        return _error(
            422,
            box_health_cleanup.CODE_LABEL,
            "The reading names a user label that is not in AE_BOX_USER_LABELS; fix the box's "
            "AE_BOX_USERS or add the label to the server's list.",
        )
    try:
        samples = await asyncio.to_thread(box_health.store().put, body)
    except OSError as exc:
        _logger.warning("box health not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the box reading ({exc.strerror}); check that /data is writable, "
            "then rerun the relay.",
        )
    answer: dict[str, Any] = {"kept": True, "samples": samples}
    taken = await asyncio.to_thread(box_health_cleanup.store().take, datetime.now(UTC))
    if taken is not None:
        answer["cleanup"] = {
            "id": taken.id,
            "action": taken.action,
            "owner": taken.owner,
            "count": taken.count,
        }
    return answer


class CleanupBody(BaseModel):
    action: str
    owner: str
    count: int


class CleanupCancelBody(BaseModel):
    pass


@router.post(
    "/box-health/cleanup",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def box_health_cleanup_request(
    request: Request,
    body: CleanupBody,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Queue one cleanup for the box's relay to run within five minutes (box admins)."""
    if not await _box_admin(request, user):
        return _error(
            403, shared_accounts_routes.CODE_ADMIN_ONLY, "Only a box admin can run a cleanup."
        )
    if body.action not in box_health_cleanup.NAMES:
        return _error(400, ErrorCode.INVALID_INPUT, "That is not a cleanup this box offers.")
    now = datetime.now(UTC)
    stored = await asyncio.to_thread(box_health.store().read)
    view = box_health.view(stored, now, box_health.config())
    if view.state != "ok":
        return _error(
            409,
            box_health_cleanup.CODE_STALE,
            "The box has not posted a fresh reading, so it would not take a cleanup. "
            "Check that its timer is running, then try again.",
        )
    offer = box_health_cleanup.find_offer(stored, body.action, body.owner)
    if offer is None or offer.count != body.count:
        return _error(
            409,
            box_health_cleanup.CODE_CHANGED,
            "The numbers changed since you opened the confirm. Check the new numbers and "
            "try again.",
        )
    try:
        record = await asyncio.to_thread(
            box_health_cleanup.store().request,
            action=offer.action,
            owner=offer.owner,
            offer=offer,
            by=user or "unknown",
            now=now,
        )
    except OSError as exc:
        _logger.warning("box health cleanup not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the cleanup request ({exc.strerror}); check that /data is writable.",
        )
    if record is None:
        return _error(
            409,
            box_health_cleanup.CODE_BUSY,
            "Another cleanup is already queued or running. Wait for it to finish.",
        )
    box_health_cleanup.audit(user or "unknown", offer.action, offer.owner, offer.count)
    return {"queued": True, "id": record.id}


@router.post(
    "/box-health/cleanup/cancel",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def box_health_cleanup_cancel(
    request: Request,
    _body: CleanupCancelBody,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Withdraw a cleanup the box has not taken yet (box admins)."""
    if not await _box_admin(request, user):
        return _error(
            403, shared_accounts_routes.CODE_ADMIN_ONLY, "Only a box admin can cancel a cleanup."
        )
    outcome = await asyncio.to_thread(box_health_cleanup.store().cancel, datetime.now(UTC))
    if outcome == "taken":
        return _error(
            409,
            box_health_cleanup.CODE_BUSY,
            "The box has already taken it; it cannot be cancelled.",
        )
    if outcome == "none":
        return _error(404, ErrorCode.NOT_FOUND, "There is no queued cleanup to cancel.")
    return {"cancelled": True}


@router.post(
    "/box-health/cleanup/result",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def box_health_cleanup_result(
    request: Request,
    body: box_health_cleanup.Result,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The relay's report of a cleanup it ran (OmniGent admin, like the relay's post)."""
    if (refused := await _admin_only(request, user, "record a box cleanup")) is not None:
        return refused
    kept = await asyncio.to_thread(box_health_cleanup.store().finish, body, datetime.now(UTC))
    if not kept:
        return _error(
            409,
            box_health_cleanup.CODE_CHANGED,
            "That result is for a request that is not pending.",
        )
    return {"kept": True}


# Held until done: asyncio keeps only a weak reference to a created task.
_GIT_REFRESH_TASKS: set[asyncio.Task[Any]] = set()
#: How long an issue action waits for the Git reread before answering (2026-12-09): the page
#: reloads the list right after the answer, so the row should already show the new state.
#: Kept at 3 s (2026-12-30, was 8): the extension host drops a request after 10 s ("Host method
#: server.request timed out"), and the GitHub write itself takes a few seconds, so an 8 s wait
#: pushed a ticked box past the limit and the page reported a failure for a write that landed.
ISSUE_ACT_REFRESH_S = 3.0
# A task created with asyncio.create_task is only weakly held; keep it until done.
_alert_runs: set[asyncio.Task[Any]] = set()


def _start_alerts() -> None:
    async def _go() -> None:
        reading = await asyncio.to_thread(secrets_meta.store().read)
        await secret_alerts.run(reading)

    task = asyncio.create_task(_go())
    _alert_runs.add(task)
    task.add_done_callback(_alert_runs.discard)


VAULT_ROWS_PAGE = 25
"""Rows per ``/vault/rows`` page. The extension bridge refuses a body over 32,768
characters (it counts two bytes per UTF-16 unit against 64 KiB). A row is about 400
characters, and nearly 800 with an owner, an Entra rotate link and its hint, so 25
leave room (``test_secret_alerts.py`` checks the worst case)."""


async def _vault_inventory() -> vault_inventory.Inventory:
    reading = await asyncio.to_thread(secrets_meta.store().read)
    owners = secret_owners.store()
    owner_map = await asyncio.to_thread(owners.read)
    alert_state = await asyncio.to_thread(secret_alerts.store().read)
    now = datetime.now(UTC)
    inventory = vault_inventory.view(
        reading, now, owners=owner_map, alerts=secret_alerts.infos(alert_state)
    )
    inventory.owners_editable = owners.writable
    inventory.alerts = secret_alerts.summary(alert_state, secret_alerts.config(), now)
    return inventory


@router.get("/vault", response_model=None)
async def vault_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    rows: bool = True,
) -> dict[str, Any] | JSONResponse:
    """Every secret in both Key Vaults by name, with counts and groups (``vault_inventory.py``).

    Admin only, like the reading it is built from: the names say which services we use.
    ``rows=false`` leaves each vault's ``secrets`` empty: the card reads them in pages
    from ``/vault/rows``, because 116 rows (51,000 characters on 2026-10-24) passed the
    extension bridge's 32,768-character cap and the card read "Server response
    exceeds the limit".
    """
    if (refused := await _admin_only(request, user, "see the Key Vault inventory")) is not None:
        return refused
    if admin_cards.all_off("vault"):
        return admin_cards.off_answer("vault")
    inventory = await _vault_inventory()
    if not rows:
        for view in inventory.vaults:
            view.secrets = []
    return inventory.model_dump()


@router.get("/vault/rows", response_model=None)
async def vault_rows(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    vault: Annotated[str, Query(pattern=secrets_meta.VAULT_PATTERN)],
    start: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> dict[str, Any] | JSONResponse:
    """One page of one vault's rows, :data:`VAULT_ROWS_PAGE` at a time (2026-10-24).

    ``next`` is where the following page starts, ``None`` after the last. A vault the
    reading does not hold answers an empty page.
    """
    if (refused := await _admin_only(request, user, "see the Key Vault inventory")) is not None:
        return refused
    if admin_cards.all_off("vault"):
        return admin_cards.off_answer("vault")
    inventory = await _vault_inventory()
    secrets = next((view.secrets for view in inventory.vaults if view.vault == vault), [])
    page = secrets[start : start + VAULT_ROWS_PAGE]
    end = start + len(page)
    return {
        "vault": vault,
        "secrets": [row.model_dump() for row in page],
        "next": end if end < len(secrets) else None,
    }


@router.get("/vault/people", response_model=None)
async def vault_people(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """OmniGent's members, for the Key Vault card's owner picker (2026-10-23).

    The page cannot reach ``/auth/users`` (its bridge allows only ``/v1/ae``), so this
    asks it as the caller and passes the answer on. A runtime without that route, or
    one that refuses, answers an empty list: the picker then offers the owners
    already set.
    """
    if (refused := await _admin_only(request, user, "list who can own a secret")) is not None:
        return refused
    if admin_cards.all_off("vault"):
        return admin_cards.off_answer("vault")
    response = await shared_accounts_routes.ask_as_caller(request, "/auth/users")
    users: list[dict[str, Any]] = []
    if response is not None and response.status_code == 200:
        try:
            body = response.json()
        except ValueError:
            body = None
        rows = body.get("users") if isinstance(body, dict) else None
        users = [
            {"id": row["id"], "is_admin": bool(row.get("is_admin"))}
            for row in rows or []
            if isinstance(row, dict) and isinstance(row.get("id"), str)
        ]
    return {"users": users}


@router.post(
    "/vault/owner",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def vault_owner_post(
    request: Request,
    body: secret_owners.OwnerPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Set or clear the owner of one or more secrets in one vault (``secret_owners.py``).

    POST, not PUT: the extension page's bridge allows only GET and POST under ``/v1/ae``.
    """
    if (refused := await _admin_only(request, user, "set who owns a secret")) is not None:
        return refused
    owner = (body.owner or "").strip() or None
    names = list(dict.fromkeys(body.names))
    if owner is not None and not secret_owners.OWNER_PATTERN.match(owner):
        return _error(
            400,
            ErrorCode.INVALID_INPUT,
            f"owner {owner!r} is not a sign-in id (name@domain); pick one from the list.",
        )
    reading = await asyncio.to_thread(secrets_meta.store().read)
    known: set[str] = set()
    if reading is not None:
        known = set(
            reading.secrets if body.vault == reading.vault else reading.vaults.get(body.vault, {})
        )
    unknown = sorted(set(names) - known)
    if unknown:
        shown = ", ".join(unknown[:5]) + (
            f" and {len(unknown) - 5} more" if len(unknown) > 5 else ""
        )
        return _error(
            400,
            ErrorCode.INVALID_INPUT,
            f"not in {body.vault}'s latest reading: {shown}. Reload the card and try again.",
        )
    try:
        owners = await asyncio.to_thread(secret_owners.store().set, body.vault, names, owner)
    except secret_owners.OwnerSaveError as exc:
        _logger.warning("secret owners not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the owner ({exc}); check that /data is writable, then try again.",
        )
    return {
        "updated": len(names),
        "owners": {name: owners.get(secret_owners.key_of(body.vault, name)) for name in names},
    }


# A hint is the picker's current value, so it is good only for a chat young enough to have
# launched on it: two relay ticks (5 minutes each), after which the relay lists every live
# session with the account its launch-time claude_account file names.
LIMITS_HINT_WINDOW_S = 10 * 60


@router.get("/limits")
async def limits_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    session_id: Annotated[str | None, Query(max_length=120)] = None,
    account: Annotated[str | None, Query(max_length=120)] = None,
) -> dict[str, Any]:
    """The newest plan-limit snapshot per harness (``claude``, ``codex``), ``null`` if never seen.

    Posted by the box host's relay (``ae_omni_policies.limits_relay``); read by
    the composer's context-ring popover (patch P6) and the Parking Lot page's
    capacity strip. Added 2026-09-24. ``session_id`` (2026-10-17) answers the
    Claude entry as that session sees it, so a session on a backup account
    shows its own account's limits (``limits.session_view``). A session the
    caller cannot open (2026-10-21, audit A2) is answered like an unknown one:
    the box-wide view, never that session's account windows.

    ``account`` (2026-10-26) is the Claude login the caller picked for new
    chats (empty for the default login). It answers a chat the relay has not
    posted yet with that account's numbers instead of the host reading's, but
    only for a session created within :data:`LIMITS_HINT_WINDOW_S`: the pick
    is today's, not the session's, so an older session must not take it. A
    forked session's own server label (``omnigent.claude_native.account``)
    outranks the hint, is trusted as it is, and has no age limit. Both are
    ignored for a session the caller cannot open.

    The runner's live label (``ae.claude_account``, 2026-10-27) names the login
    the session's terminal last launched on, relaunches included, and outranks
    every other source: live label, then the relay's entry, the fork label, the
    hint, nothing. It must name a login the host lists, the default (``""``) or
    a ``shared:`` account (2026-11-16: the host lists a shared account only
    while it is the pick for new chats) but has no age limit.

    ``account`` with no session (none given, one the caller cannot open, or a
    new chat's ``temp:`` id; 2026-10-27) answers the Claude entry for that
    login alone, which the Usage card's subscription switcher asks for: the
    host reading for the default login, else the login's newest stored reading,
    else empty with a note. A login the host does not list gets empty windows and a note naming it.

    A signed-in non-admin (2026-10-28) is answered by :func:`limits.member_view`:
    the box host's logins and sessions are the admin's own, so only the Claude
    entry of a ``shared:`` account, or of a session the relay posted that the
    caller may open, keeps its readings; Codex is ``null``; ``contexts`` and
    ``sessions`` hold at most that one session. A single-user runtime's one user
    is an admin, so nothing changes there.
    """
    named: str | None = limits.UNSET
    live: str | None = limits.UNSET
    trusted = False
    if session_id is not None and (
        session_id.startswith("temp:") or not await _may_open_session(request, user, session_id)
    ):
        session_id = None
    if session_id is None and account is not None:
        named = account or None
    elif session_id is not None:
        conv = await _session_for_limits(session_id)
        labels = (conv.labels or {}) if conv is not None else {}
        stamped = labels.get(CLAUDE_ACCOUNT_LABEL_KEY)
        if (live_label := labels.get(limits.ACCOUNT_LIVE_LABEL)) is not None:
            live = live_label or None
        if stamped is not None:
            named, trusted = stamped or None, True
        elif account is not None and conv is not None:
            age = time.time() - conv.created_at
            if 0 <= age <= LIMITS_HINT_WINDOW_S:
                named = account or None
    answer = await asyncio.to_thread(
        limits.store().view, session_id=session_id, account=named, trusted=trusted, live=live
    )
    if await shared_accounts_routes.is_admin(request, user):
        # An admin may press "Refresh usage" (POST /limits/refresh); the UI hides the button
        # for anyone else, who gets no such field (2026-12-01).
        return {**answer, "can_refresh": True}
    relayed = session_id is not None and await asyncio.to_thread(
        limits.store().has_session_entry, session_id
    )
    return limits.member_view(answer, session_id=session_id, relayed=relayed)


async def _session_for_limits(session_id: str) -> Conversation | None:
    """The session's record, or ``None`` when it cannot be read (then no label or hint applies)."""
    try:
        return await _conversation(session_id)
    except Exception:  # noqa: BLE001 (an unreadable session has no label and no hint)
        _logger.warning("limits: could not read session %s", session_id, exc_info=True)
        return None


def _account_row(reading: limits.AccountUsage) -> dict[str, Any]:
    """One Accounts card row: labels, plan, percents and reset times; never an email or token."""
    five, week = limits.headline_windows(reading.windows)
    return {
        "harness": reading.harness,
        "account": reading.account,
        "label": reading.label,
        "plan": reading.plan,
        "five_hour": five.model_dump(mode="json") if five else None,
        "weekly": week.model_dump(mode="json") if week else None,
        "credits": reading.credits.model_dump(mode="json") if reading.credits else None,
        "observed_at": reading.observed_at.isoformat() if reading.observed_at else None,
        "live_sessions": reading.live_sessions,
    }


def _accounts_view() -> dict[str, Any]:
    rows = limits.store().accounts(shared_accounts.labels_or_none())
    return {
        "now": datetime.now(UTC).isoformat(),
        "accounts": [_account_row(row) for row in rows],
    }


@router.get("/limits/accounts")
async def limits_accounts(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any]:
    """Every signed-in account's newest 5-hour and weekly reading, Claude then Codex.

    Added 2026-10-21 for the Admin Center's Accounts card. Signed in, like
    ``GET /limits`` without ``session_id``: the box-wide numbers, no session
    named. The signed-in Claude logins come from the relay's newest post
    (``known_accounts``: the host's ``account_descriptors``, read on the host,
    since this server runs apart from it) and the shared ones from the
    server's own store, so an account with no reading yet still has a row
    with ``observed_at`` null. Codex has a row once its login has answered.

    A non-admin (2026-10-28) gets only the Claude ``shared:`` rows: every other
    login belongs to the box host's owner. That keeps the web switcher working.
    """
    answer = await asyncio.to_thread(_accounts_view)
    if await shared_accounts_routes.is_admin(request, user):
        return answer
    rows = [
        row
        for row in answer["accounts"]
        if row["harness"] == "claude"
        and str(row["account"] or "").startswith(limits.SHARED_PREFIX)
    ]
    return {**answer, "accounts": rows}


async def _may_open_session(request: Request, user: str | None, session_id: str) -> bool:
    """Whether the caller may open *session_id*, asked of ``GET /v1/sessions/{id}`` as them.

    Upstream's own access check (owner, share, admin) answers, since its
    permission store is not reachable from this router. Always true on a
    single-user runtime; any failure is a no.
    """
    if _acl_user(user) is None:
        return True
    # The four flags skip the snapshot's expensive parts; the access check still runs first.
    lean = (
        "include_items=false&include_liveness=false&include_live_status=false&include_usage=false"
    )
    try:
        response = await _loopback(
            request, "GET", f"/v1/sessions/{quote(session_id, safe='')}?{lean}"
        )
    except httpx.HTTPError as exc:
        _logger.warning("session access check failed: %s", type(exc).__name__)
        return False
    if response.status_code not in (200, 403, 404):
        _logger.warning("session access check answered %s", response.status_code)
    return response.status_code == 200


_owner_identity = merge_watch.OwnerIdentity()


def _permission_store() -> Any | None:
    """Upstream's permission store, opened on the server's own database."""
    return _owner_identity._permission_store()


def _owns_session(user: str, session_id: str) -> bool:
    from omnigent.server.auth import LEVEL_OWNER

    return _has_level(user, session_id, LEVEL_OWNER)


def _has_level(user: str, session_id: str, level: int) -> bool:
    from omnigent.server.permissions import check_session_access

    store = _permission_store()
    if store is None:
        return False
    return check_session_access(user, session_id, level, store, get_conversation_store())


async def _may_write_session(user: str | None, session_id: str) -> bool:
    """Whether the caller owns *session_id* (an admin counts), for routes that change it.

    Read access, which :func:`_may_open_session` checks, is not enough: a view-only
    collaborator must not rewrite a session's preset or lead a family under it. Always
    true on a single-user runtime; any failure is a no.
    """
    who = _acl_user(user)
    if who is None:
        return True
    try:
        return await asyncio.to_thread(_owns_session, who, session_id)
    except Exception:  # noqa: BLE001 (cannot tell, so no)
        _logger.warning("session owner check failed for %s", session_id, exc_info=True)
        return False


@router.post(
    "/limits/refresh",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def limits_refresh_now(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Run the host's plan limits relay now, so the next reading is new (2026-12-01).

    Admin only, like ``POST /limits/{harness}``: a run spends the host owner's Claude plan
    reading each login. The relay keeps a 60 second floor per login, so a repeated click is
    cheap. Answers ``{ok, status, counts}`` (``counts`` is the relay's slot counts, or null); 503
    with a short message when the host service is not set up, is down or takes over about
    130 seconds.
    """
    if (refused := await _admin_only(request, user, "refresh plan usage")) is not None:
        return refused
    try:
        ok, status, counts = await limits_refresh.refresh()
    except limits_refresh.RefreshUnavailable as exc:
        return _error(503, "refresh_unavailable", str(exc))
    body: dict[str, Any] = {"ok": ok, "status": status, "counts": counts}
    if not ok:
        body["message"] = "The refresh did not finish cleanly. Showing the last reading."
    return JSONResponse(content=body, headers={"Cache-Control": "no-store"})


@router.post(
    "/limits/{harness}",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def limits_post(
    request: Request,
    harness: limits.Harness,
    body: limits.LimitSnapshot,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Record one harness's snapshot; an older reading than the one held is ignored.

    Admin only (2026-10-22, public issue 18): the reading decides whether new
    sessions are blocked. The box's relay (``limits_relay.py``) posts JSON with
    the admin's stored login and no ``Origin``, so it passes both checks.
    """
    if (refused := await _admin_only(request, user, "record plan usage")) is not None:
        return refused
    if body.harness != harness:
        return _error(
            400,
            ErrorCode.INVALID_INPUT,
            f"the body is for {body.harness!r} but the path names {harness!r}",
        )
    kept = await asyncio.to_thread(limits.store().put, body)
    return {"kept": kept, "harness": harness}


@router.get("/sidebar")
async def sidebar_view(user: Annotated[str | None, Depends(require_ae_user)]) -> dict[str, Any]:
    """The caller's manual sidebar order and its revision (empty at 0 when never saved).

    Added 2026-10-19 so a manual session order follows the user across devices
    (``sidebar_prefs.py`` says why).
    """
    state = await asyncio.to_thread(sidebar_prefs.store().get, user or "local")
    return state.model_dump()


@router.put(
    "/sidebar",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def sidebar_put(
    body: sidebar_prefs.SidebarOrderPut, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Save the whole order when ``revision`` is the one held; 409 carries the current state."""
    try:
        order = sidebar_prefs.normalize_order(body.order)
    except ValueError as exc:
        return _error(400, ErrorCode.INVALID_INPUT, str(exc))
    try:
        result = await asyncio.to_thread(
            sidebar_prefs.store().put, user or "local", order, body.revision
        )
    except sidebar_prefs.SidebarSaveError as exc:
        return _error(503, sidebar_prefs.CODE_NOT_SAVED, str(exc))
    if result.conflict:
        return _error(
            409,
            ErrorCode.CONFLICT,
            "The sidebar order changed on another device; reload it and retry the move.",
            order=result.state.order,
            revision=result.state.revision,
        )
    return result.state.model_dump()


@router.get("/roles")
async def roles_view(user: Annotated[str | None, Depends(require_ae_user)]) -> dict[str, Any]:
    """The caller's role presets, default and revision, plus the canonical starters.

    Added 2026-10-23 (role routing): Settings > Roles edits the list and
    the lead notice reads it every turn (``role_prefs.py`` says why). A user who
    never saved reads the starters at revision 0.
    """
    state = await asyncio.to_thread(role_prefs.store().get, user or "local")
    return role_prefs.view(state)


@router.get("/roles/newer-models", response_model=None)
async def roles_newer_models(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any]:
    """The caller's preset rows that have a newer model in the same family (read only).

    Added 2026-10-26 (model nudge). Never changes a preset. With no host catalog (hosts offline,
    a catalog call failing or taking over five seconds) the answer is empty, not an error.
    """
    who = user or "local"
    empty: dict[str, Any] = {"presets": [], "models": []}
    try:
        async with _loopback_client(request) as http:
            catalog = await newer_models.catalog_soft(http, lambda: _loopback_client(request))
        state = await asyncio.to_thread(role_prefs.store().get, who)
    except Exception:  # noqa: BLE001 (this is a hint; it must never break the page)
        _logger.warning("could not read the newer-models list", exc_info=True)
        return empty
    found = newer_models.find(state.presets, catalog, known=_known_claude())
    return {"presets": found, "models": newer_models.summary(found)}


@router.put(
    "/roles",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def roles_put(
    body: role_prefs.RolesPut,
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Save the whole preset list when ``revision`` is the one held; 409 carries the state.

    Since 2026-10-24 (preset insights PR 3) the answer also carries ``insights_task``: the
    scheduled preset review is created or updated on every save with insights on, and deleted
    when insights are off (on every save, so a failed delete is retried). A task failure never
    fails the save.
    """
    who = user or "local"
    old = (await asyncio.to_thread(role_prefs.store().get, who)).insights
    try:
        result = await asyncio.to_thread(role_prefs.store().put, who, body)
    except role_prefs.RolesInvalid as exc:
        return _error(422, ErrorCode.INVALID_INPUT, str(exc))
    except role_prefs.RolesSaveError as exc:
        return _error(503, role_prefs.CODE_NOT_SAVED, str(exc))
    if result.conflict:
        return _error(
            409,
            ErrorCode.CONFLICT,
            "The role presets changed on another device; reload them and retry the save.",
            **role_prefs.view(result.state),
        )
    return role_prefs.view(result.state) | {
        "insights_task": await _sync_review_task(request, result.state, old, who)
    }


async def _sync_review_task(
    request: Request,
    state: role_prefs.RolesState,
    old: role_prefs.Insights | None,
    who: str = "local",
) -> dict[str, Any]:
    """Create, update or delete the scheduled preset review to match the saved insights."""
    on = bool(state.insights and state.insights.enabled)
    # With insights off the task is removed on every call, not only on the on-to-off save, so a
    # delete that failed once is retried by the next save (or Apply or Undo) instead of leaving
    # an orphan that keeps firing. *old* is kept for callers; the saved state alone decides.
    _ = old
    try:
        async with _loopback_client(request) as http:
            if on:
                answer = await preset_review.ensure_task(
                    http, lambda: role_prefs.store().get(who), who
                )
            else:
                answer = await preset_review.remove_task(http, who)
    except Exception as exc:  # noqa: BLE001 (a task failure never fails the save)
        _logger.warning("preset review task not synced", exc_info=True)
        return {"ok": False, "action": "none", "error": type(exc).__name__}
    if not answer.get("ok"):
        _logger.warning("preset review task not synced: %s", answer.get("error"))
    return {k: v for k, v in answer.items() if k in ("ok", "action", "error")}


class EmptyBody(BaseModel):
    """A POST that takes ``{}`` and nothing else."""

    model_config = ConfigDict(extra="forbid")


async def _reviewer_caller(
    request: Request, user: str | None, session_id: str
) -> tuple[str, bool] | JSONResponse:
    """``(owner, admin)`` for a preset-reviewer session's tool call, or the refusal.

    Checked in order: the session exists (404), the caller may write it (403), and it runs the
    ``preset-reviewer`` agent (403 ``not_reviewer``). ``admin`` is true only when the caller is
    the session's owner, an OmniGent admin, and the owner's insights scope is ``all``.

    Why this does not check how the session started (2026-10-24): any session on the
    preset-reviewer agent may call the tools. A non-admin can only target their own presets, so
    a hand-started reviewer bypasses only the 13-day gap and the cost cap, on the caller's own
    account.
    """
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can use session {session_id}")
    if await _agent_name(conv) != preset_runs.REVIEWER_AGENT:
        return _error(
            403,
            "not_reviewer",
            f"session {session_id} is not a {preset_runs.REVIEWER_AGENT} session",
        )
    who = user or "local"
    owner = await asyncio.to_thread(_owner_identity.owner, session_id) or who
    insights = (await asyncio.to_thread(role_prefs.store().get, owner)).insights
    admin = bool(
        who == owner
        and insights is not None
        and insights.scope == "all"
        and await shared_accounts_routes.is_admin(request, user)
    )
    return owner, admin


@router.post(
    "/sessions/{session_id}/preset-insights",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_preset_insights(
    session_id: Annotated[str, Path(max_length=120)],
    body: EmptyBody,  # noqa: ARG001 (the route takes {} and nothing else)
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The preset reviewer's one read (``preset_insights_read``); see :mod:`preset_review`."""
    caller = await _reviewer_caller(request, user, session_id)
    if isinstance(caller, JSONResponse):
        return caller
    owner, admin = caller
    try:
        answer = await asyncio.to_thread(preset_review.build_read, owner, admin, datetime.now(UTC))
        if answer.get("due") is True:
            found, not_moved, _checked = await _newer_for_review(request, owner)
            answer["newer_models"] = [
                {"owner": user_id, "presets": rows} for user_id, rows in found.items()
            ]
            answer["newer_models_not_moved"] = not_moved
            # Only the admin who started the model review reads its notes; the session is tied
            # to it here, and only that session's submit completes the review.
            models_new = await asyncio.to_thread(
                model_watch.review_context, datetime.now(UTC), owner
            )
            if models_new:
                answer["new_models"] = models_new
                await asyncio.to_thread(model_watch.bind_session, owner, session_id)
            # Only a session that was told its read is due may submit (post_preset_suggestions).
            await asyncio.to_thread(
                preset_suggestions.store().note_due_read, session_id, time.time()
            )
    except preset_suggestions.SuggestionError as exc:
        return _error(exc.status, exc.code, exc.message)
    return answer


def _known_claude() -> list[str]:
    """The built-in known Claude ids plus the ones the box's model watch saw answer."""
    return [*newer_models.KNOWN_CLAUDE_MODELS, *model_watch.served_ids()]


async def _newer_for_review(
    request: Request, owner: str, timeout: float = newer_models.OVERALL_TIMEOUT_S
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], bool]:
    """``(rows per user, rows not moved, checked)`` for the review.

    *checked* is False when no catalog could be read in *timeout* seconds (nothing is then
    known about newer models). Only the review owner's presets are compared, even in an admin
    run: the catalog is read through the caller's identity, so it says nothing about another
    user's hosts.
    """
    not_moved: list[dict[str, Any]] = []
    try:
        states = await asyncio.to_thread(newer_models.states_for, owner, role_prefs.store())
        async with _loopback_client(request) as http:
            catalog = await newer_models.catalog_soft(
                http, lambda: _loopback_client(request), timeout=timeout
            )
        found = newer_models.for_users(states, catalog, not_moved, known=_known_claude())
        return found, not_moved, bool(catalog)
    except Exception:  # noqa: BLE001 (the review still runs without this list)
        _logger.warning("could not read the newer-models list for the review", exc_info=True)
        return {}, [], False


SUBMIT_CATALOG_WAIT_S = 2.0


MODEL_STEP_CAP = 3


def _with_model_steps(
    body: preset_suggestions.SubmitBody,
    found: dict[str, list[dict[str, Any]]],
    states: dict[str, list[role_prefs.Preset]],
    not_moved: list[dict[str, Any]] | None = None,
) -> preset_suggestions.SubmitBody:
    """*body* with model-step suggestions first (at most :data:`MODEL_STEP_CAP`), then its own.

    The server adds the steps so the nudge does not depend on the model remembering. Steps the
    reviewer already filed are not added again. Steps held back, and rows that could not move,
    are named in the summary.
    """
    starters = {p.id: preset_suggestions._dump(p) for p in role_prefs.STARTERS}
    starter_keys = {
        (user, p.id)
        for user, ps in states.items()
        for p in ps
        if starters.get(p.id) == preset_suggestions._dump(p)
    }
    now = time.time()
    runs = preset_stats.read_log_runs(now - 14 * 86400.0, now)
    extras = newer_models.step_items(
        found,
        runs=runs,
        records=preset_suggestions.store().all_suggestions(),
        starter_keys=starter_keys,
    )
    steps = [preset_suggestions.Item.model_validate(e) for e in extras]
    own = list(body.suggestions)
    filed = {
        (i.owner or next(iter(found), ""), i.preset_id, c.path, (c.value or {}).get("model"))
        for i in own
        for c in i.changes
        if i.kind == "own" and isinstance(c.value, dict)
    }
    steps = [
        s
        for s in steps
        if (s.owner, s.preset_id, s.changes[0].path, s.changes[0].value["model"]) not in filed
    ]
    chosen = steps[:MODEL_STEP_CAP]
    held = len(steps) - len(chosen)
    room = preset_suggestions.MAX_PER_REVIEW - len(chosen)
    notes = []
    if held:
        notes.append(f"{held} more model update{'s' if held != 1 else ''} next week.")
    for row in not_moved or []:
        notes.append(f"Not moved: {row['role']} on {row['title']}, {row['reason']}.")
    summary = body.summary.strip()
    extra = (" " + " ".join(notes)) if notes else ""
    summary = summary[: max(800 - len(extra), 0)].rstrip() + extra
    return body.model_copy(
        update={"suggestions": [*chosen, *own[: max(room, 0)]], "summary": summary[:800]}
    )


@router.post(
    "/sessions/{session_id}/preset-suggestions",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_preset_suggestions(
    session_id: Annotated[str, Path(max_length=120)],
    body: preset_suggestions.SubmitBody,
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Store the reviewer's suggestions (``submit_preset_suggestions``) and rename the session."""
    caller = await _reviewer_caller(request, user, session_id)
    if isinstance(caller, JSONResponse):
        return caller
    owner, admin = caller
    if not await asyncio.to_thread(preset_suggestions.store().has_due_read, session_id):
        return _error(
            409,
            "no_due_read",
            "This session has not had a due read; call preset_insights_read first, "
            "and submit only when it answers due.",
        )
    now = datetime.now(UTC)
    roles = role_prefs.store()
    try:
        found, not_moved, checked = await _newer_for_review(request, owner, SUBMIT_CATALOG_WAIT_S)
        if not checked:
            summary = body.summary.strip()
            body = body.model_copy(
                update={"summary": summary[:780].rstrip() + " Model check skipped."}
            )
        elif found or not_moved:
            states = await asyncio.to_thread(newer_models.states_for, owner, roles)
            body = await asyncio.to_thread(_with_model_steps, body, found, states, not_moved)
    except Exception:  # noqa: BLE001 (the reviewer's own suggestions still go in)
        _logger.warning("could not add the model-step suggestions", exc_info=True)
    try:
        review = await asyncio.to_thread(
            functools.partial(
                preset_suggestions.store().submit,
                session=session_id,
                owner=owner,
                admin=admin,
                body=body,
                roles_for=roles.get,
                now=now,
            )
        )
    except preset_suggestions.SuggestionError as exc:
        return _error(exc.status, exc.code, exc.message)
    try:
        local = now.astimezone(ZoneInfo(Settings.from_env().tz))
    except Exception:  # noqa: BLE001 (a bad zone name falls back to UTC; the title still sets)
        local = now.astimezone(UTC)
    try:
        await asyncio.to_thread(
            get_conversation_store().update_conversation,
            session_id,
            title=f"Preset review {local:%b} {local.day}",
        )
    except Exception:  # noqa: BLE001 (the suggestions are stored; only the title is lost)
        _logger.warning("could not rename preset review session %s", session_id, exc_info=True)
    try:
        await model_watch.after_review(review, now, owner, session_id)
    except Exception:  # noqa: BLE001 (the suggestions are stored; only the reminder is lost)
        _logger.warning("model watch: after-review step failed", exc_info=True)
    return {"ok": True, "review_id": review["id"], "count": review["count"]}


@router.get("/preset-suggestions", response_model=None)
async def list_preset_suggestions(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    all: Annotated[bool, Query()] = False,
) -> dict[str, Any] | JSONResponse:
    """The caller's suggestions, or every user's with ``all=true`` (admins only), newest first."""
    who = user or "local"
    if all and (refused := await _admin_only(request, user, "read every user's suggestions")):
        return refused
    store = preset_suggestions.store()
    sugs, reviews = await asyncio.to_thread(store.list_for, None if all else who)
    stale = await asyncio.to_thread(store.stale_messages, sugs, role_prefs.store())
    return {
        "suggestions": [preset_suggestions.public(s, who, stale.get(s["id"])) for s in sugs],
        "reviews": reviews,
    }


async def _sync_after_change(request: Request, who: str) -> dict[str, Any]:
    """Bring the review task onto the model the changed preset now names (never fatal)."""
    state = await asyncio.to_thread(role_prefs.store().get, who)
    return await _sync_review_task(request, state, state.insights, who)


def _suggestion_failure(exc: preset_suggestions.SuggestionError) -> JSONResponse:
    return _error(exc.status, exc.code, exc.message)


async def _roles_view(who: str) -> dict[str, Any]:
    return role_prefs.view(await asyncio.to_thread(role_prefs.store().get, who))


@router.post(
    "/preset-suggestions/{suggestion_id}/apply",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def apply_preset_suggestion(
    suggestion_id: Annotated[str, Path(max_length=40)],
    body: EmptyBody,  # noqa: ARG001 (the route takes {} and nothing else)
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Apply an ``own`` suggestion to the caller's preset (409 when the preset changed)."""
    who = user or "local"
    try:
        record, _revision = await asyncio.to_thread(
            preset_suggestions.store().apply, who, suggestion_id
        )
    except preset_suggestions.SuggestionError as exc:
        return _suggestion_failure(exc)
    return {
        "ok": True,
        "suggestion": preset_suggestions.public(record, who),
        "roles": await _roles_view(who),
        "insights_task": await _sync_after_change(request, who),
    }


class ApplyAllBody(BaseModel):
    """``POST /preset-suggestions/apply-all``: the review whose open suggestions to apply."""

    model_config = ConfigDict(extra="forbid")

    review_id: str = Field(min_length=1, max_length=40)


@router.post(
    "/preset-suggestions/apply-all",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def apply_all_preset_suggestions(
    body: ApplyAllBody,
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Apply every open suggestion of the caller's from one review, one write per preset.

    Stale suggestions and any two that change the same field are skipped, each with a reason.
    """
    who = user or "local"
    try:
        applied, skipped = await asyncio.to_thread(
            preset_suggestions.store().apply_all, who, body.review_id
        )
    except preset_suggestions.SuggestionError as exc:
        return _suggestion_failure(exc)
    return {
        "ok": True,
        "applied": [preset_suggestions.public(r, who) for r in applied],
        "skipped": skipped,
        "roles": await _roles_view(who),
        "insights_task": await _sync_after_change(request, who) if applied else None,
    }


@router.post(
    "/preset-suggestions/{suggestion_id}/undo",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def undo_preset_suggestion(
    suggestion_id: Annotated[str, Path(max_length=40)],
    body: EmptyBody,  # noqa: ARG001 (the route takes {} and nothing else)
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Put the preset back as it was before Apply, when it is still what Apply wrote."""
    who = user or "local"
    try:
        record, _revision = await asyncio.to_thread(
            preset_suggestions.store().undo, who, suggestion_id
        )
    except preset_suggestions.SuggestionError as exc:
        return _suggestion_failure(exc)
    return {
        "ok": True,
        "suggestion": preset_suggestions.public(record, who),
        "roles": await _roles_view(who),
        "insights_task": await _sync_after_change(request, who),
    }


@router.post(
    "/preset-suggestions/{suggestion_id}/dismiss",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def dismiss_preset_suggestion(
    suggestion_id: Annotated[str, Path(max_length=40)],
    body: EmptyBody,  # noqa: ARG001 (the route takes {} and nothing else)
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Dismiss an open suggestion: its owner, or an admin for any."""
    who = user or "local"
    store = preset_suggestions.store()
    try:
        record = await asyncio.to_thread(store.get, suggestion_id)
        admin = record.get("owner") != who and await shared_accounts_routes.is_admin(request, user)
        record = await asyncio.to_thread(store.dismiss, who, suggestion_id, bool(admin))
    except preset_suggestions.SuggestionError as exc:
        return _suggestion_failure(exc)
    return {"ok": True, "suggestion": preset_suggestions.public(record, who)}


# The owner/repo starter suggestions are filed in. No default (2026-12-29): a built-in repo
# name only works on one server, so an unset value refuses the click and says what to set.
# The route also refuses a repo that is not private: a suggestion names internal run numbers.
PRESET_ISSUE_REPO_ENV = "AE_PRESET_ISSUE_REPO"


ISSUE_BODY_MAX = 20000
_MENTION = re.compile(r"@(?=\w)")


def _no_mentions(text: str) -> str:
    """*text* with a zero-width space after each ``@``, so GitHub notifies nobody."""
    return _MENTION.sub("@\u200b", text)


def _issue_body(record: dict[str, Any]) -> str:
    """The issue text for a starter suggestion, cut to :data:`ISSUE_BODY_MAX` characters.

    The reviewer's words (``why``, ``saving``) and the changes sit inside one code fence, so a
    link, an image or an ``org/repo#n`` reference in them renders as plain text; mentions are
    neutralized as well. Only the fixed labels and the review reference stay outside.
    """
    changes = (
        "\n".join(
            f"{c['path']} = {json.dumps(c['value'], separators=(',', ':'))}"
            for c in record["changes"]
        )
        or "none (no field)"
    )
    inside = "\n".join(
        [
            f"Preset: {_no_mentions(str(record.get('preset_title') or 'several starters'))}",
            f"Why: {_no_mentions(str(record['why']))}",
            f"Expected saving: {_no_mentions(str(record.get('saving') or 'not stated'))}",
            "Changes:",
            changes,
        ]
    )
    longest = max((len(m) for m in re.findall(r"`+", inside)), default=0)
    fence = "`" * max(3, longest + 1)
    body = "\n".join(
        [
            fence,
            inside,
            fence,
            f"From: preset review {str(record['created_at'])[:10]}, "
            f"session {record['review_session']}",
        ]
    )
    if len(body) > ISSUE_BODY_MAX:
        body = body[: ISSUE_BODY_MAX - 40] + "\n(cut: the body was over the limit)"
    return body


_REPO_PRIVATE_TTL_S = 600.0
_repo_private: dict[str, tuple[float, bool]] = {}


async def _repo_is_private(client: github.GitHubClient, repo: str) -> bool:
    """Whether *repo* is private, cached for 10 minutes."""
    held = _repo_private.get(repo)
    if held is not None and time.monotonic() - held[0] < _REPO_PRIVATE_TTL_S:
        return held[1]
    private = (await client.repository(repo)).get("private") is True
    _repo_private[repo] = (time.monotonic(), private)
    return private


@router.post(
    "/preset-suggestions/{suggestion_id}/issue",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def open_preset_suggestion_issue(
    suggestion_id: Annotated[str, Path(max_length=40)],
    body: EmptyBody,  # noqa: ARG001 (the route takes {} and nothing else)
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Open a GitHub issue for an open ``starter`` suggestion (admins only)."""
    if refused := await _admin_only(request, user, "open an issue for a starter suggestion"):
        return refused
    store = preset_suggestions.store()
    try:
        record = await asyncio.to_thread(store.get, suggestion_id)
    except preset_suggestions.SuggestionError as exc:
        return _suggestion_failure(exc)
    if record.get("kind") != "starter" or record.get("status") not in ("open", "issue_opening"):
        return _error(409, "not_applicable", "only an open starter suggestion becomes an issue")
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return _error(
            503,
            "github_off",
            "AE_GITHUB_TOKEN is not set on the server, so no issue can be opened.",
        )
    repo = (os.environ.get(PRESET_ISSUE_REPO_ENV) or "").strip()
    if not repo:
        return _error(
            503,
            "issue_repo_unset",
            f"{PRESET_ISSUE_REPO_ENV} is not set on the server, so no issue can be opened. "
            "Set it to a private owner/repo in config/server.env.",
        )
    try:
        record = await asyncio.to_thread(store.reserve_issue, suggestion_id)
    except preset_suggestions.SuggestionError as exc:
        return _suggestion_failure(exc)
    try:
        async with github.GitHubClient(settings) as client:
            if not await _repo_is_private(client, repo):
                raise _IssueRefused(
                    409,
                    "repo_not_private",
                    f"{repo} is not a private repository, and a suggestion names internal run "
                    f"numbers. Point {PRESET_ISSUE_REPO_ENV} at a private repo.",
                )
            url = await client.create_issue(
                repo,
                "Starter preset suggestion: "
                + _no_mentions(
                    f"{record['preset_title']}: {record['title']}"
                    if record.get("preset_title")
                    else record["title"]
                ),
                _issue_body(record),
            )
    except _IssueRefused as exc:
        store.release_issue(suggestion_id)
        return _error(exc.status, exc.code, exc.message)
    except github.GitHubError as exc:
        store.release_issue(suggestion_id)
        return _error(502, "github_failed", str(exc))
    except BaseException:
        # Synchronous on purpose: a cancelled request must still free the reservation.
        store.release_issue(suggestion_id)
        raise
    _logger.warning("preset suggestion %s: opened GitHub issue %s", suggestion_id, url)
    failure: preset_suggestions.SuggestionError | None = None
    for _attempt in range(2):
        try:
            record = store.mark_issue(suggestion_id, url)
            break
        except preset_suggestions.SuggestionError as exc:
            failure = exc
    else:
        _logger.warning(
            "preset suggestion %s: issue %s was created but could not be recorded",
            suggestion_id,
            url,
        )
        assert failure is not None
        return _suggestion_failure(failure)
    return {"ok": True, "suggestion": preset_suggestions.public(record, user or "local")}


class _IssueRefused(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@router.post(
    "/preset-review/run",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def run_preset_review(
    body: EmptyBody,  # noqa: ARG001 (the route takes {} and nothing else)
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> JSONResponse:
    """Run the preset review now: make sure the task exists, flag the read due, fire the task.

    Since 2026-11-11 the run also restarts the caller's model reviews that did not run
    (:func:`model_watch.rerun_not_run`), so this review covers them and its submit sends the
    follow-up phone reminder. The flip comes first, because the reviewer may read as soon as
    the task fires; a run that does not start puts the reviews back.
    """
    who = user or "local"
    flipped: dict[str, dict[str, Any]] = {}
    try:
        flipped = await asyncio.to_thread(model_watch.rerun_not_run, who, datetime.now(UTC))
    except Exception:  # noqa: BLE001 (a model-watch hiccup must never block the review)
        _logger.warning("preset review: could not restart model reviews", exc_info=True)
    async with _loopback_client(request) as http:
        result = await preset_review.run_now(http, who)
    if not result.started:
        if flipped:
            await asyncio.to_thread(model_watch.undo_rerun, flipped)
        return _error(result.status, str(result.code), str(result.message))
    return JSONResponse(status_code=202, content={"started": True})


@router.get("/model-watch", response_model=None)
async def model_watch_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any]:
    """Claude model ids the box saw answer on the plan (every picker), with notes for admins."""
    admin = await shared_accounts_routes.is_admin(request, user)
    return await asyncio.to_thread(model_watch.view, admin, datetime.now(UTC))


@router.post(
    "/model-watch",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def model_watch_post(
    request: Request,
    body: model_watch.ReportPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Keep the relay's pass; for each id that just started answering, read the release notes,
    run the preset review and file the phone reminder in the background.

    OmniGent admin only, like ``/box-health``: the relay posts with the admin's stored login.
    """
    if (refused := await _admin_only(request, user, "record the new-model watch")) is not None:
        return refused
    now = datetime.now(UTC)
    who = user or "local"
    try:
        new = await asyncio.to_thread(model_watch.record, body, now, who)
    except OSError as exc:
        _logger.warning("model watch not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the model watch ({exc.strerror}); check that /data is writable, "
            "then rerun the relay.",
        )

    async def run_review() -> preset_review.RunNow:
        async with _loopback_client(request) as http:
            return await preset_review.run_now(http, who)

    # One sweep per POST: expire stuck reviews, restart pending ones (a restart or a running weekly
    # review left them), retry unsent reminders. The new ids go first, so the review starts once.
    if new:
        model_watch.spawn(model_watch.handle_new(new, run_review, now, owner=who))
    model_watch.spawn(model_watch.sweep(now, run_review, who))
    return {"kept": True, "new": new}


_HEAL_EVERY = 60.0
_heal_at: dict[str, float] = {}


def _heal_due(who: str) -> bool:
    """True at most once per ``_HEAL_EVERY`` seconds per user; records the attempt."""
    now = time.monotonic()
    last = _heal_at.get(who)
    if last is not None and now - last < _HEAL_EVERY:
        return False
    _heal_at[who] = now
    return True


@router.get("/preset-review", response_model=None)
async def preset_review_status(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any]:
    """Settings > Roles status: the task, the last and next review, the reviewer, open count."""
    who = user or "local"
    state = await asyncio.to_thread(role_prefs.store().get, who)
    insights = state.insights
    sugs = preset_suggestions.store()
    last = await asyncio.to_thread(sugs.last_review, who)
    task = None
    zone: ZoneInfo | None = None
    try:
        async with _loopback_client(request) as http:
            row = await preset_review.find_task(http, who)
            # A frequency save whose task PATCH failed leaves the old rule firing while the
            # gap already follows the new one. Retry the sync once from this read.
            want_rule = preset_review.FREQUENCIES[preset_review.frequency_of(insights)][0]
            if (
                row is not None
                and insights
                and insights.enabled
                and row.get("rrule") != want_rule
                and _heal_due(who)
            ):
                # ensure_task cannot do a rule-only PATCH cheaply (it needs the agent id and the
                # server defaults), so the heal is throttled instead: at most once per
                # _HEAL_EVERY seconds per user, so an unpatchable row adds no extra calls to
                # every poll. The roles are re-read inside its lock, never the GET's snapshot,
                # so a PUT that changed the frequency meanwhile is not overwritten with the old
                # rule; a row that already matches the fresh rule comes back "unchanged".
                healed = await preset_review.ensure_task(
                    http, lambda: role_prefs.store().get(who), who, skip_if_disabled=True
                )
                if healed.get("ok"):
                    row = await preset_review.find_task(http, who) or row
                else:
                    _logger.warning("preset review status: heal failed: %s", healed.get("error"))
        if row is not None:
            with contextlib.suppress(Exception):
                zone = ZoneInfo(str(row.get("timezone")))
            task = {
                "id": row.get("id"),
                "state": row.get("state"),
                "next_run_at": row.get("next_run_at"),
            }
    except Exception:  # noqa: BLE001 (status still answers without the task)
        _logger.warning("preset review status: could not read the task", exc_info=True)
    next_review = task["next_run_at"] if task else None
    if next_review and last:
        try:
            when = datetime.fromisoformat(str(next_review).replace("Z", "+00:00"))
            floor = datetime.fromisoformat(str(last["at"]).replace("Z", "+00:00")) + timedelta(
                days=preset_review.gap_days(insights)
            )
            when = preset_review.next_review_after(
                when, floor, preset_review.frequency_of(insights), zone
            )
            next_review = when.isoformat()
        except ValueError:
            pass
    model, effort = preset_review.reviewer_model(state)
    default = next((p for p in state.presets if p.id == state.default_preset), None)
    return {
        "enabled": bool(insights and insights.enabled),
        "scope": insights.scope if insights else "all",
        "task": task,
        "last_review": last["at"] if last else None,
        "next_review": next_review,
        "reviewer": {
            "model": model,
            "effort": effort,
            "preset_title": default.title if default else None,
        },
        "open": await asyncio.to_thread(sugs.open_count, who),
    }


@router.get("/your-move")
async def your_move_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    fresh: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    """Everything waiting on the owner right now; see :mod:`ae_omni_policies.your_move`.

    Always a 200: a source that fails carries its own ``ok: false`` and error,
    so the page renders the rest. ``fresh=true`` skips the few-second cache.
    Sessions are those the caller may open, the stopped sessions the caller's own
    (2026-10-21, audit A2). A non-admin gets no due lot items and no pull requests
    (2026-10-28): both come from the server's own task-store and GitHub credentials.
    """
    admin = await shared_accounts_routes.admin_state(request, user)

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    answer = await your_move.build(fresh=fresh, user=_acl_user(user), admin=admin, fetch=fetch)
    try:
        answer = {**answer, "owner": await owner_counts(request, user, fresh=fresh)}
    except Exception:  # noqa: BLE001 (the rest of the answer still reads)
        _logger.warning("your-move: could not read the list counts", exc_info=True)
    return answer


@router.get("/your-move/families")
async def your_move_families_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any]:
    """The waiting and stopped sessions with each one's family (:mod:`ae_omni_policies.families`).

    Read by the ``your_move`` MCP tool, which folds them; ``/your-move`` keeps its own
    shape for the dashboard extension. Scoped like ``/your-move``: sessions the caller
    may open, stopped sessions the caller owns.
    """
    answer = await families.source(
        time.time(), _acl_user(user), Settings.from_env().tz, _permission_store()
    )
    try:
        counted = await owner_counts(request, user)
    except Exception:  # noqa: BLE001 (the rows still read)
        _logger.warning("families: could not read the list counts", exc_info=True)
        return answer
    # Each family's count is the list's own (round 4 S1.7), not the number of its waiting rows.
    # A family the legacy selection left out (a working chat with an open card and no pop-up or
    # blocked label) gets its row here, or its count would show in counts_by_session only.
    families_ = answer["families"]
    for lead in counted["counts_by_family"]:
        if lead not in families_:
            conv = await _conversation(lead)
            title = sessions.display_title(conv) if conv is not None else lead
            families_[lead] = {"title": title, "helpers": 0, "finished": 0}
    for lead, family in families_.items():
        family["on_you"] = counted["counts_by_family"].get(lead, 0)
    return {**answer, "counts_by_session": counted["counts_by_session"]}


# ── fleet state (2026-12-03) ───────────────────────────────────────────

#: Merged pull requests read per snapshot (cached cards; a settled card keeps for a while).
FLEET_MERGED_READS = 12


def _cut_source(text: object) -> str:
    """A failed source's own words, flattened and cut so they stay short and one line."""
    flat = " ".join(str(text or "failed").split())
    return flat if len(flat) <= 80 else flat[:79].rstrip() + "…"


async def _fleet_parts(
    request: Request, user: str | None, *, prune: bool = True
) -> dict[str, Any]:
    """Everything the digest needs, read in process as the caller (no HTTP loopback)."""
    who, ukey, now = _acl_user(user), _master_key(user), time.time()
    sources: list[str] = []

    async def guarded(name: str, call: Any) -> Any:
        try:
            result = await call
        except Exception as exc:  # noqa: BLE001 (one failed source must not hide the others)
            _logger.warning("fleet state: %s failed", name, exc_info=True)
            sources.append(f"{name}: {type(exc).__name__}")
            return None
        if isinstance(result, JSONResponse):
            sources.append(f"{name}: refused ({result.status_code})")
            return None
        return result

    def read_rows() -> tuple[list[dict[str, Any]], dict[str, str], int]:
        convs = sessions.list_top_level(accessible_by=who)
        convs = sessions.drop_orphan_side_chats(convs)
        # The digest's ``slots.used`` is capacity's count, over the caller's rows.
        try:
            helpers_count = slot_limit.resolve().helpers_count
        except Exception:  # noqa: BLE001 (the gather below names the failure in the digest)
            helpers_count = False
        used = sessions.slot_count(convs, helpers_count=helpers_count).used
        convs = [c for c in convs if not master_chat.is_master(c.id)]
        by_id = {c.id: c for c in convs}
        keys = sessions.family_keys(convs)
        out = []
        for conv in convs:
            item = sessions.summarize(conv, now=now)
            if item.status is None and item.live_status != "running" and not item.blocked:
                continue
            out.append(
                {
                    "id": item.id,
                    "title": item.title,
                    "status": item.status,
                    "blocked": item.blocked,
                    "failed": item.failed,
                    "elapsed_s": item.elapsed_s,
                    "next": item.next,
                    "helper": sessions.is_helper(conv, by_id),
                    "family": keys.get(conv.id, conv.id),
                }
            )
        return out, keys, used

    rows, family_of, slots_used = await asyncio.to_thread(read_rows)
    settings = Settings.from_env()

    async def slot_limits() -> Any:
        return await asyncio.to_thread(slot_limit.resolve)

    fam, pulls_part, watch_part, attention_part, move_part, limits, admin = await asyncio.gather(
        guarded("sessions", families.source(now, who, settings.tz, _permission_store())),
        guarded("pull requests", pull_requests(request, user, False)),
        guarded("what needs a look", master_chat_watch(user)),
        guarded("Admin Center counts", attention_summary(request, user)),
        guarded("the Parking Lot", your_move_view(request, user, False)),
        guarded("slot limit", slot_limits()),
        guarded("admin state", shared_accounts_routes.admin_state(request, user)),
    )
    # A source that answers 200 can still carry its own failure (GitHub in ``errors``, the
    # Parking Lot as ``ok: false``): say so, or the chat is told everything is fine.
    if isinstance(pulls_part, dict) and pulls_part.get("errors"):
        first = pulls_part["errors"][0]
        sources.append(f"pull requests: {_cut_source(first.get('message') or first)}")
    lot_part = move_part.get("lot") if isinstance(move_part, dict) else None
    if isinstance(lot_part, dict) and lot_part.get("ok") is False:
        err = lot_part.get("error")
        sources.append(
            f"the Parking Lot: {_cut_source(err.get('message') if isinstance(err, dict) else err)}"
        )
    sources[:] = sorted(set(sources))
    waiting: list[dict[str, Any]] = []
    stopped: list[dict[str, Any]] = []
    if isinstance(fam, dict):
        grouped = fam.get("families") if isinstance(fam.get("families"), dict) else {}
        waiting = families.fold_waiting((fam.get("sessions") or {}).get("items") or [], grouped)
        # A pop-up in a helper is its lead's move: find the row by the lead's id.
        waiting = [
            {**w, "lead": family_of.get(str(w.get("id")), str(w.get("id")))} for w in waiting
        ]
        stopped = families.fold_stopped((fam.get("stopped") or {}).get("items") or [], grouped)
    deploy = await asyncio.to_thread(deploy_state.snapshot, deploy_state._state_dir())
    if admin:
        reading = await asyncio.to_thread(deploy_hold.store().read)
        held = deploy_hold.view(reading)
        deploy["held"] = bool(deploy.get("held")) or bool(held.held)
        if held.held:
            deploy["hold_until"] = getattr(held, "until", None)
            deploy["pending"] = "unknown"
    asked = await asyncio.to_thread(deploy_now.view)
    if isinstance(asked, dict) and asked.get("state") not in (None, "none"):
        deploy["request"] = asked.get("state")
    cards: list[dict[str, Any]] = []
    if isinstance(pulls_part, dict):
        cards = [dict(c) for c in pulls_part.get("items") or [] if isinstance(c, dict)]
    merged = await _fleet_merged(request, who, cards, sources)
    pulls = cards + merged
    for card in pulls:
        card["sessions"] = [
            {"id": family_of.get(str(ref["id"]), str(ref["id"]))}
            for ref in card.get("sessions") or []
            if isinstance(ref, dict) and ref.get("id")
        ]
    # What the master chat re-briefed is what the server recorded when it sent one (the
    # ``rebrief`` argument of post_message), keyed by pull request and problem. A new problem
    # on the same pull request has no record and wakes the chat once.
    active = {
        (str(c.get("url")), str(fleet_state.attention_of(c)).removeprefix("rebrief_"))
        for c in cards
        if fleet_state.attention_of(c) in fleet_state.REBRIEF and c.get("url")
    }
    # A GitHub answer with errors (or any failed source) may list no pull requests at all;
    # pruning on it would forget every outstanding re-brief and re-brief each problem twice.
    if prune and isinstance(pulls_part, dict) and not pulls_part.get("errors") and not sources:
        await asyncio.to_thread(master_chat.store().prune_rebriefs, ukey, active)
    sent = await asyncio.to_thread(master_chat.store().rebriefs, ukey, now)
    rebriefed = sorted(f"{url}\u0000{kind}" for url, kind in sent & active)
    released = deploy.get("released_at")
    unreleased = (
        [c["url"] for c in merged if str(c.get("merged_at") or "") > str(released or "")]
        if admin and deploy.get("held")
        else []
    )
    if not admin:
        # The deploy hold is the admin's: GET /v1/ae/deploy/hold refuses everyone else.
        deploy = {
            k: deploy.get(k) for k in ("state", "running", "merged_unreleased") if k in deploy
        }
    counts: dict[str, Any] = {}
    if isinstance(attention_part, dict) and isinstance(attention_part.get("counts"), dict):
        counts["admin_urgent"] = attention_part["counts"].get("urgent")
        counts["admin_review"] = attention_part["counts"].get("review")
    if isinstance(move_part, dict) and isinstance(move_part.get("lot"), dict):
        counts["lot_due"] = len(move_part["lot"].get("items") or [])
        lot_items = [
            {"t": t.get("title"), "url": t.get("url") or t.get("task_url")}
            for t in (move_part["lot"].get("items") or [])[:3]
            if isinstance(t, dict)
        ]
    else:
        lot_items = []
    watch_rows = (watch_part or {}).get("rows") if isinstance(watch_part, dict) else []
    return {
        "now": now,
        "rows": rows,
        "waiting": waiting,
        "stopped": stopped,
        "pulls": pulls,
        "rebriefed": rebriefed,
        "lot_due": lot_items,
        "merged_unreleased": unreleased,
        "deploy": deploy,
        "used": slots_used,
        "limit": getattr(limits, "limit", 0),
        "counts": counts,
        "needs_look": [str(r.get("line")) for r in watch_rows or [] if isinstance(r, dict)],
        "items": await asyncio.to_thread(master_chat.store().open_items, ukey),
        "sources": sources,
    }


#: Merged pull requests older than this are never listed as unreleased.
FLEET_MERGED_DAYS = 14


async def _fleet_merged(
    request: Request,
    who: str | None,
    open_cards: list[dict[str, Any]],
    sources: list[str],
) -> list[dict[str, Any]]:
    """Merged cards of tracked pull requests from the last 14 days, whatever their session's state.

    A session whose pull request merged is set to reference at once, so the open-session filter
    cannot decide which merged pull requests no release holds (cached reads, newest first).
    """
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return []

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    try:
        tracked = await prs.scan(fetch, user=who)
        shown = {c.get("url") for c in open_cards}
        wanted = [
            (url, parsed, refs)
            for url, refs in reversed(list((tracked.get("by_url") or {}).items()))
            if url not in shown and (parsed := prs.parse_pull_url(url)) is not None
        ][:FLEET_MERGED_READS]
        cutoff = (datetime.now(UTC) - timedelta(days=FLEET_MERGED_DAYS)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        out: list[dict[str, Any]] = []
        held_back: str | None = None
        async with github.GitHubClient(settings) as client:
            for url, (repo, number), refs in wanted:
                try:
                    card = await prs.read_card(client, repo, number)
                except github.HeldBack as exc:
                    held_back = str(exc)
                    continue
                except github.GitHubError:
                    continue
                if card.get("state") == "merged" and str(card.get("merged_at") or "") >= cutoff:
                    out.append({**card, "url": card.get("url") or url, "sessions": refs})
        if held_back:
            sources.append(f"merged pull requests: {held_back}")
        return out
    except Exception as exc:  # noqa: BLE001 (merged cards are an extra; the rest still answers)
        _logger.warning("fleet state: merged pull requests not read", exc_info=True)
        sources.append(f"merged pull requests: {type(exc).__name__}")
        return []


async def _fleet_caller(user: str | None, session_id: str | None) -> bool:
    """Whether *session_id* is one of the caller's own sessions (any, on a single-user box)."""
    if not session_id:
        return False
    mine = await _own_session_ids(_acl_user(user))
    if mine is not None:
        return session_id in mine
    return await _conversation(session_id) is not None


@router.get("/fleet-state", response_model=None)
async def fleet_state_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    session_id: Annotated[str | None, Query()] = None,
    full: Annotated[bool, Query()] = False,
    since: Annotated[str | None, Query()] = None,
    view: Annotated[str | None, Query()] = None,
) -> dict[str, Any] | JSONResponse:
    """The caller's own sessions as one digest, or only what changed since this chat looked.

    ``view=card`` answers the live status card's JSON and ``view=brief`` the decisions pop-up
    (:mod:`ae_omni_policies.brief_card`). Both are built from the same digest. Unlike the
    tool's read they never prune the re-brief record (a card poll must not forget one while CI
    re-runs), and they never touch the seen store or the gate, so drawing a card cannot hide
    news from the master chat; any other ``view`` is a 422.

    ``session_id`` names the asking chat (the MCP tool sends its own); it must be one of the
    caller's sessions, and every answer is recorded as seen for that chat. Without it the whole
    digest answers and nothing is recorded. A held version that is not ``since``, no held
    version, or ``full`` answers the whole digest with ``full: true`` and why. See
    :mod:`ae_omni_policies.fleet_state`.
    """
    if session_id and not await _fleet_caller(user, session_id):
        return _error(
            404, ErrorCode.NOT_FOUND, f"No session {session_id[:80]!r} of yours; nothing was read."
        )
    if view not in (None, "card", "brief"):
        return _error(422, ErrorCode.INVALID_INPUT, "view must be card or brief.")
    digest = fleet_state.build(await _fleet_parts(request, user, prune=view is None))
    if view == "card":
        return brief_card.live_view(digest)
    if view == "brief":
        return brief_card.brief_pop_up(digest)
    seen_store, ukey = fleet_state.store(), _master_key(user)
    held = seen_store.get(ukey, session_id) if session_id else None
    quiet = int((held or {}).get("skipped") or 0)
    base: dict[str, Any] = {"v": digest["v"], "as_of": digest["as_of"]}
    if quiet:
        base["quiet_checkins"] = quiet
    old = (held or {}).get("digest")
    if full or not isinstance(old, dict):
        answer = base | {"full": True, "why": "asked for it" if full else "first look", **digest}
    elif since and since != held.get("v"):
        answer = base | {"full": True, "why": "that version is no longer held", **digest}
    elif old.get("v") == digest["v"]:
        answer = base | {"since": old["v"], "changes": None}
    else:
        answer = base | {"since": old["v"], "changes": fleet_state.diff(old, digest)}
    if session_id:
        await asyncio.to_thread(
            seen_store.update,
            ukey,
            session_id,
            protect=master_chat.store().get(ukey),
            digest=digest,
            v=digest["v"],
            at=time.time(),
            skipped=0,
        )
    return answer


@router.get("/fleet-state/gate", response_model=None)
async def fleet_state_gate(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    session_id: Annotated[str, Query()],
) -> dict[str, Any]:
    """Whether the hourly check-in should reach *session_id*: ``{"wake": false}`` means skip.

    Gates only the caller's own master chat; every other chat answers ``wake: true``, as does any
    trouble reading. Never marks anything seen (:func:`fleet_state_view` does).
    """
    ukey = _master_key(user)
    if master_chat.store().get(ukey) != session_id or not await _fleet_caller(user, session_id):
        return {"wake": True, "reason": "not your master chat"}
    if await asyncio.to_thread(master_mode.off, ukey):
        # Off: the check-in is skipped, not counted as a wake and not queued (2026-12-03).
        return {"wake": False, "reason": "the master chat is Off"}
    seen_store = fleet_state.store()
    try:
        digest = fleet_state.build(await _fleet_parts(request, user))
    except Exception:  # noqa: BLE001 (a gate that cannot read wakes the chat)
        _logger.warning("fleet state gate: could not build the digest", exc_info=True)
        return {"wake": True, "reason": "could not read"}
    held = seen_store.get(ukey, session_id) or {}
    now = time.time()
    awake, why = fleet_state.wake(held, digest, now)
    if awake:
        # Wake-ups today, for the side panel (``GET /master-chat/mode``), in the server's zone.
        day = datetime.fromtimestamp(now, ZoneInfo(Settings.from_env().tz)).date().isoformat()
        today = int(held.get("wakes") or 0) + 1 if held.get("wakes_day") == day else 1
        fields: dict[str, Any] = {"last_wake_at": now, "wakes_day": day, "wakes": today}
    else:
        fields = {"skipped": int(held.get("skipped") or 0) + 1, "last_skip_at": now}
    await asyncio.to_thread(seen_store.update, ukey, session_id, protect=session_id, **fields)
    return {"wake": awake, "reason": why}


class RebriefRequest(BaseModel):
    """``POST /fleet-state/rebriefs`` body: the master chat re-briefed *target* about a problem."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    target: str = Field(min_length=1, max_length=100)
    pr: str = Field(min_length=1, max_length=300)
    problem: Literal["conflict", "ci", "review"]


@router.post(
    "/fleet-state/rebriefs",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def fleet_state_rebriefs(
    body: RebriefRequest, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Record a re-brief the master chat sent (``post_message``'s ``rebrief`` argument).

    Only the caller's own master chat may call it, and only about one of the caller's own
    sessions and a well-formed pull request URL. The digest then shows that problem as
    ``rebriefed`` until it changes or goes away.
    """
    ukey = _master_key(user)
    if master_chat.store().get(ukey) != body.session_id:
        return _error(
            403, ErrorCode.FORBIDDEN, "Only your own master chat records re-briefs; nothing kept."
        )
    pr_url = master_mode.canonical_pr(body.pr)
    if pr_url is None or not await _fleet_caller(user, body.target):
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            "pr must be a pull request URL and target one of your sessions; nothing was kept.",
        )
    await asyncio.to_thread(
        master_chat.store().add_rebrief, ukey, pr_url, body.problem, body.target
    )
    return {"recorded": True}


class ItemRequest(BaseModel):
    """``POST /fleet-state/items`` body: add an item (``text``, ``due``) or mark one ``done``."""

    model_config = ConfigDict(extra="forbid")

    session_id: str
    text: str | None = Field(default=None, max_length=master_chat.ITEM_TEXT_CAP)
    due: str | None = Field(default=None, max_length=40)
    done: str | None = Field(default=None, max_length=40)


@router.post(
    "/fleet-state/items",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def fleet_state_items(
    body: ItemRequest, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Keep or finish one of the master chat's promises (the ``track_item`` tool).

    Only the caller's own master chat may call it (``session_id`` must be the master chat the
    server holds for the caller). ``text`` adds an item (optionally due at an ISO time), ``done``
    marks one by id; exactly one of them is given.
    """
    ukey = _master_key(user)
    if master_chat.store().get(ukey) != body.session_id:
        return _error(
            403,
            ErrorCode.FORBIDDEN,
            "Only your own master chat keeps open items; nothing was changed.",
        )
    if (body.text is None) == (body.done is None) or (
        body.text is not None and not body.text.strip()
    ):
        return _error(
            422, ErrorCode.INVALID_INPUT, "Give exactly one of text (add) or done (an item id)."
        )
    if body.due is not None:
        try:
            datetime.fromisoformat(body.due.replace("Z", "+00:00"))
        except ValueError:
            return _error(
                422,
                ErrorCode.INVALID_INPUT,
                "due must be an ISO time such as 2026-12-04T09:00:00Z.",
            )
    if body.done is not None:
        found = await asyncio.to_thread(master_chat.store().done_item, ukey, body.done)
        if not found:
            return _error(404, ErrorCode.NOT_FOUND, f"No open item {body.done[:40]!r}.")
        return {"done": body.done}
    item = await asyncio.to_thread(master_chat.store().add_item, ukey, str(body.text), body.due)
    if item is None:
        return _error(
            409,
            ErrorCode.INVALID_INPUT,
            f"{master_chat.ITEMS_CAP} items are already open; mark one done first.",
        )
    return {"item": item}


@router.get("/lot", response_model=None)
async def lot(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    status: Annotated[TaskStatus, Query()] = "open",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any] | JSONResponse:
    """The Parking Lot as the worker's ``list_parked`` returns it.

    Stale-while-revalidate for :data:`LOT_TTL_S` (2026-09-26); ``refresh_error``
    is set while a background read is failing and the held lot is served.

    Admin only, with every ``/lot`` route (2026-10-28): the task store is the box
    owner's own, readable and writable by any signed-in user before.
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)

    async def load() -> dict[str, Any]:
        async with TaskStoreClient(settings) as client:
            return await client.list_parked(status=status, limit=limit)

    key = (status, limit)
    try:
        answer = await _lot_cache.get(key, load)
    except TaskStoreError as exc:
        return _store_failure(exc)
    return _with_refresh_error(answer, _lot_cache.last_error(key))


@router.post("/lot/park", response_model=None)
async def park(
    body: ParkRequest, request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """File a parked fork; optionally mark the session parked and point it at the task.

    The session is checked before anything is filed, so a wrong id costs a 404
    and not a task nobody asked for. Order after that is the worker's: task,
    stamp, issue link. Admin only (2026-10-28).
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    if body.session_id is not None and await _conversation(body.session_id) is None:
        return _not_found(f"no session {body.session_id}")
    async with TaskStoreClient(settings) as client:
        outcome = await client.park(body.fields())
    # Before the answer, filed or not: an unfiled park may still have made a task.
    forget_lot()
    if outcome.get("outcome") != "filed":
        return _error(
            502,
            CODE_UNFILED,
            str(outcome.get("reason") or "task-store did not file the fork"),
            outcome="unfiled",
            note=outcome.get("note"),
            instruction=outcome.get("instruction"),
        )
    if body.session_id is not None:
        writes = {labels.STATUS: labels.PARKED, labels.TASK: str(outcome["task_id"])}
        await _set_labels(body.session_id, writes)
        outcome["session"] = {"id": body.session_id, "labels": writes}
    return outcome


@router.get("/lot/tags", response_model=None)
async def lot_tags(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    icons: Annotated[bool, Query()] = False,
) -> dict[str, Any] | JSONResponse:
    """The tag vocabulary as the worker's ``list_tags`` returns it, busiest first.

    Each row carries the tag's ``color`` and ``icon`` from the app; ``icons=true``
    adds the icons' path data, which the Dashboard's lot cards paint (issue 28).
    Stale-while-revalidate like ``/lot`` (2026-09-26). Admin only (2026-10-28).
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)

    async def load() -> dict[str, Any]:
        async with TaskStoreClient(settings) as client:
            return await client.tags(icons=icons)

    try:
        answer = await _tags_cache.get(icons, load)
    except TaskStoreError as exc:
        return _store_failure(exc)
    return _with_refresh_error(answer, _tags_cache.last_error(icons))


@router.post("/lot/{task_id}/link", response_model=None)
async def lot_link(
    task_id: str,
    body: LinkRequest,
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Attach a URL to a parked task: the worker's ``link_issue``.

    The outcome is the worker's, ``linked`` or ``not_linked`` with the
    instruction to hand the URL over inline; a store that refuses the link
    is a 200 with ``not_linked``, not a 502, because the task and the issue
    both exist and the caller still has a report to write. Admin only (2026-10-28).
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    async with TaskStoreClient(settings) as client:
        linked = await client.link_issue(task_id, body.url, body.label)
    forget_lot()
    return linked


# The GitHub-to-task-store bridge (sync_github.py in agents-and-automation)
# pushes a done task's close to its issue on a 15-minute timer; this names it
# when the close here could not happen.
ISSUE_FALLBACK = "The issue closes on the next task-store GitHub sync, within 15 minutes."


@router.post("/lot/{task_id}/complete", response_model=None)
async def lot_complete(
    task_id: str,
    body: CompleteRequest,
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Finish a task: mark it done (or dropped), then close its linked issue, if any.

    Why (2026-09-28): the resumed session used to rely on ``Closes <issue>``
    in its pull request, which GitHub only honours on a merge into the default
    branch; a merge into ``dev`` left both open. The task moves first because
    it is the system of record; a failed issue close is an outcome with the
    sync as its fallback, not an error. Admin only (2026-10-28). 2026-12-02: any
    task (the MCP ``complete_task`` is no longer for parked forks only), with an
    optional ``note`` appended first and the status read before and after. The
    issue closes only on outcome ``completed``: a repeating task the store rolled
    forward (``rolled_forward``) stays open and so does its issue.
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    if (body.note or "").strip() and body.summary.strip():
        return {
            "outcome": "not_completed",
            "task_id": task_id,
            "reason": (
                "Give note (appended to the task) or summary (the issue's closing comment), "
                "not both. Nothing was changed."
            ),
        }
    async with TaskStoreClient(settings) as client:
        outcome = await client.complete(task_id, body.status, body.note)
    forget_lot()
    if outcome["outcome"] not in ("completed", "rolled_forward"):
        return outcome
    issue = outcome.pop("issue_url")
    outcome["issue"] = {"url": issue, "closed": False, "note": "The task links no issue."}
    if outcome["outcome"] == "rolled_forward":
        # A repeating task stays open: its issue is still the live one.
        if issue:
            outcome["issue"]["note"] = (
                "The task repeats and stays open, so its issue was left open."
            )
        return outcome
    if issue is None:
        return outcome
    gh_settings = github.GitHubSettings.from_env()
    if not gh_settings.configured:
        outcome["issue"]["note"] = f"No GitHub token here. {ISSUE_FALLBACK}"
        return outcome
    repo, _, number = issue.removeprefix("https://github.com/").partition("/issues/")
    verb = "Completed" if body.status == "done" else "Dropped"
    comment = f"{verb} from OmniGent. {body.summary}".strip()
    reason: Literal["completed", "not_planned"] = (
        "completed" if body.status == "done" else "not_planned"
    )
    try:
        async with github.GitHubClient(gh_settings) as gh_client:
            await gh_client.close_issue(repo, int(number), reason, comment)
    except github.GitHubError as exc:
        outcome["issue"]["note"] = f"Could not close it here ({exc}). {ISSUE_FALLBACK}"
        return outcome
    outcome["issue"] = {"url": issue, "closed": True}
    return outcome


@router.get("/lot/lists", response_model=None)
async def lot_lists(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The task app's visible lists by exact name, so ``create_task`` can name one.

    Admin only, with every ``/lot`` route.
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    async with TaskStoreClient(settings) as client:
        answer = await client.list_lists()
    if "error" in answer:
        return _error(502, CODE_STORE_UNAVAILABLE, str(answer["error"]))
    return answer


@router.post("/lot/create", response_model=None)
async def lot_create(
    body: ReminderRequest, request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Create an ordinary task or reminder: the worker's ``create_task``.

    A ``due_time`` sets the alarm the task app pushes to the phone. Admin only,
    with every ``/lot`` route. The task carries this connector's origin, which is
    what lets :func:`lot_cancel` drop it later and nothing else.
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    async with TaskStoreClient(settings) as client:
        outcome = await client.create_reminder(body.fields())
    # Before the answer, created or not: a failed create may still have made a task.
    forget_lot()
    if outcome.get("outcome") != "created":
        return _error(
            502,
            CODE_NOT_CREATED,
            str(outcome.get("reason") or "task-store did not create the task"),
            outcome="not_created",
            lists=outcome.get("lists"),
            instruction=outcome.get("instruction"),
        )
    return outcome


@router.post("/lot/{task_id}/update", response_model=None)
async def lot_update(
    task_id: str,
    body: UpdateRequest,
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Edit any task: the worker's ``update_task`` (2026-12-02).

    Read first, PATCH only what was asked, read back; the answer names each field's
    before and after. A refusal (bad input, no such task, an unknown tag or list) is
    a 200 with ``not_updated`` and nothing written, like :func:`lot_cancel`. POST and
    not PATCH because the extension host sends only GET, POST and an ``ae.*`` labels
    PATCH. Admin only, with every ``/lot`` route.
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    async with TaskStoreClient(settings) as client:
        outcome = await client.update(task_id, body.fields())
    forget_lot()
    return outcome


@router.post("/lot/{task_id}/cancel", response_model=None)
async def lot_cancel(
    task_id: str, request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Cancel an open task this server created: status ``dropped``, never a delete.

    The task app refuses ``DELETE`` from a machine credential on purpose, so this
    is a PATCH the credential is already allowed. A task made by anything else, or
    no longer open, comes back ``not_cancelled`` and is left alone. Admin only.
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    async with TaskStoreClient(settings) as client:
        outcome = await client.cancel(task_id)
    forget_lot()
    return outcome


async def _resume_block(task_id: str) -> dict[str, Any] | JSONResponse:
    """The task's Resume in Claude block, or the error response that explains its absence."""
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    async with TaskStoreClient(settings) as client:
        result = await client.get_task(task_id)
    if not result.ok:
        if result.status == 404:
            return _not_found(f"no task {task_id}")
        return _store_failure(TaskStoreError(result, "read the task"))
    task = result.data if isinstance(result.data, dict) else {}
    block = resume_block_from_notes(task.get("notes"))
    if block is None:
        return _not_found(f"task {task_id} has no Resume in Claude block in its notes")
    return {
        "task_id": task.get("id", task_id),
        "title": task.get("title"),
        "block": block,
        "fenced": f"```\n{block}\n```",
        "issue_url": issue_url_of(task.get("links")),
    }


def first_message(resumed: dict[str, Any]) -> str:
    """What Resume posts: the fenced block, plus the line that says how to finish it.

    Why (2026-09-24): so lot work closes when it ships. It first asked for
    ``Closes <url>`` in the pull request; 2026-09-28 replaced that with the
    ``complete_task`` tool, because GitHub ignores ``Closes`` on a merge into
    ``dev`` and a parked task stayed open after its work merged.
    """
    issue = resumed.get("issue_url")
    closes = f" and closes {issue}" if issue else ""
    return (
        f"{resumed['fenced']}\n\nWhen this work is finished, call the `complete_task` tool "
        f"with task_id `{resumed['task_id']}`. It marks this parked task done{closes}."
    )


@router.post("/lot/{task_id}/resume", response_model=None)
async def resume(
    task_id: str, request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The task's fenced "Resume in Claude" block, to paste into a new session. Reads only.

    Admin only (2026-10-28).
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    return await _resume_block(task_id)


class _NoTarget(Exception):
    """No host, agent or workspace to start the resumed session on; the message says which."""


def _json_or_none(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


async def _resume_agent(request: Request, name: str | None = None) -> dict[str, Any]:
    """The built-in agent a resumed session binds to (``GET /v1/agents``, by name).

    :param name: The agent to find instead of the Resume default (the orchestrator's
        sessions name ``claude-native-ui`` or ``codex-native-ui`` themselves).
    """
    wanted = name or (os.environ.get(RESUME_AGENT_ENV) or "").strip() or DEFAULT_RESUME_AGENT
    response = await _loopback(request, "GET", "/v1/agents?limit=1000")
    payload = _json_or_none(response)
    if response.status_code >= 300 or not isinstance(payload, dict):
        raise _NoTarget(f"listing the agents failed: {response.status_code}")
    for agent in payload.get("data") or []:
        if isinstance(agent, dict) and agent.get("name") == wanted and agent.get("id"):
            return agent
    if name:
        raise _NoTarget(f"no built-in agent named {wanted} on this server")
    raise _NoTarget(f"no built-in agent named {wanted} (set {RESUME_AGENT_ENV} to another)")


async def _resume_host(request: Request, name: str | None = None) -> dict[str, Any]:
    """The host the composer would pick: the named one, else the only online one.

    :param name: A host id or name that wins over ``AE_RESUME_HOST``.
    """
    response = await _loopback(request, "GET", "/v1/hosts")
    payload = _json_or_none(response)
    if response.status_code >= 300 or not isinstance(payload, dict):
        raise _NoTarget(f"listing the hosts failed: {response.status_code}")
    # The same selection the Admin Center's Box host card makes (host_relink.py).
    online = [
        host
        for host in host_relink.real_hosts(payload.get("hosts") or [])
        if host.get("status") == "online"
    ]
    wanted = name or (os.environ.get(RESUME_HOST_ENV) or "").strip()
    if wanted:
        match = host_relink.named(online, wanted)
        if match is not None:
            return match
        source = "" if name else f" ({RESUME_HOST_ENV})"
        raise _NoTarget(f"host {wanted}{source} is not online")
    if len(online) == 1:
        return online[0]
    if not online:
        raise _NoTarget("no host is online: start the host service on the box, then Resume again")
    names = ", ".join(str(host.get("name") or host.get("host_id")) for host in online)
    raise _NoTarget(f"{len(online)} hosts are online ({names}); set {RESUME_HOST_ENV} to one")


async def _host_home(request: Request, host_id: str) -> str | None:
    """The host's home directory, resolved by the host the way a scheduled fire does.

    Upstream's own helper (``omnigent/server/routes/_workspace_validation.py``
    ``_ask_host_stat``, which ``scheduled/fire.py`` uses for a task that pinned
    no workspace). It is private upstream, so any failure to reach it is a
    missing workspace, not a 500; ``AE_RESUME_WORKSPACE`` skips it entirely.
    """
    try:
        from omnigent.server.routes._workspace_validation import (
            WorkspaceValidationError,
            _ask_host_stat,
        )
    except ImportError:
        _logger.warning("resume: upstream's host stat helper moved; set %s", RESUME_WORKSPACE_ENV)
        return None
    registry = getattr(request.app.state, "host_registry", None)
    conn = registry.get(host_id) if registry is not None else None
    if conn is None:
        return None
    try:
        stat = await _ask_host_stat(host_registry=registry, host_conn=conn, path="~")
    except (WorkspaceValidationError, TimeoutError, OSError) as exc:
        _logger.warning("resume: could not resolve the home directory on %s: %s", host_id, exc)
        return None
    canonical = stat.get("canonical_path")
    return canonical if stat.get("exists") and isinstance(canonical, str) else None


async def _resume_workspace(request: Request, host_id: str) -> str:
    configured = (os.environ.get(RESUME_WORKSPACE_ENV) or "").strip()
    if configured:
        return configured
    home = await _host_home(request, host_id)
    if home is None:
        raise _NoTarget(
            f"the host's home directory could not be resolved; set {RESUME_WORKSPACE_ENV}"
        )
    return home


def _message(text: str) -> dict[str, Any]:
    return {
        "type": "message",
        "data": {"role": "user", "content": [{"type": "input_text", "text": text}]},
    }


@router.post("/lot/{task_id}/session", response_model=None)
async def resume_session(
    request: Request, task_id: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Start a session for a parked task, with its Resume in Claude block as the first message.

    The message ends by asking the session to call ``complete_task`` with the
    task id when the work is finished (:func:`first_message`).

    The same two calls the web composer makes, through the loopback as the
    caller: ``POST /v1/sessions`` (agent, host, workspace, the native-wrapper
    labels and ``ae.task``), then the block as a user message on
    ``POST /v1/sessions/{id}/events``. Every failure answers with the block
    (``block``, ``fenced``) in the error body so the page can show it for a
    hand paste; a failure after the create also carries ``session_id``. Admin only (2026-10-28).
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    resumed = await _resume_block(task_id)
    if isinstance(resumed, JSONResponse):
        return resumed
    carry = {"block": resumed["block"], "fenced": resumed["fenced"]}
    rows = await asyncio.to_thread(sessions.list_top_level)
    live = _live_session(rows, labels.TASK, str(resumed["task_id"]))
    if live is not None:
        # A retry after a slow phone, or a second tap: open the session the
        # first one started instead of a duplicate (self-review 2026-09-25,
        # https://github.com/analyticendeavors/omnigent-ae/pull/41).
        return {**_existing(live), "task_id": str(resumed["task_id"]), **carry}
    try:
        agent = await _resume_agent(request)
        host = await _resume_host(request)
        workspace = await _resume_workspace(request, str(host["host_id"]))
    except _NoTarget as exc:
        return _error(503, CODE_RESUME_NO_TARGET, f"no session was started: {exc}", **carry)
    except httpx.HTTPError as exc:
        reason = _transport_failure(exc, "finding an agent, host and workspace")
        return _error(503, CODE_RESUME_NO_TARGET, f"no session was started: {reason}", **carry)

    task_ref = str(resumed["task_id"])
    session_labels = {labels.TASK: task_ref}
    wrapper = _NATIVE_WRAPPERS.get(str(agent.get("name")))
    if wrapper is not None:
        session_labels |= {_UI_MODE_LABEL: "terminal", _WRAPPER_LABEL: wrapper}
    create: dict[str, Any] = {
        "agent_id": agent["id"],
        "host_id": host["host_id"],
        "workspace": workspace,
        "labels": session_labels,
    }
    if resumed.get("title"):
        create["title"] = str(resumed["title"])[:200]
    try:
        created = await _loopback(request, "POST", "/v1/sessions", create)
    except httpx.HTTPError as exc:
        reason = _transport_failure(exc, "creating the session")
        return _error(
            502, CODE_RESUME_NOT_CREATED, f"creating the session failed: {reason}", **carry
        )
    snapshot = _json_or_none(created)
    session_id = snapshot.get("id") if isinstance(snapshot, dict) else None
    if created.status_code >= 300 or not isinstance(session_id, str):
        return _error(
            502,
            CODE_RESUME_NOT_CREATED,
            f"creating the session failed: {created.status_code} {created.text[:200]}",
            **carry,
        )
    # The task now has a live session; the lot's next read is a fresh one.
    forget_lot()

    events = f"/v1/sessions/{session_id}/events"
    try:
        posted = await _loopback(request, "POST", events, _message(first_message(resumed)))
        failure = _post_failure(posted)
    except httpx.HTTPError as exc:
        failure = _transport_failure(exc, "posting the first message")
    if failure is not None:
        return _error(
            502,
            CODE_RESUME_NOT_POSTED,
            f"session {session_id} started but the block was not posted: {failure}",
            session_id=session_id,
            **carry,
        )
    return {
        "session_id": session_id,
        "task_id": task_ref,
        "title": resumed.get("title"),
        "host": {"id": host["host_id"], "name": host.get("name")},
        "agent": {"id": agent["id"], "name": agent.get("name")},
        "workspace": workspace,
        "labels": session_labels,
        **carry,
    }


# ── the master chat (2026-11-27) ─────────────────────────────────────────

MASTER_AGENT = "orchestrator"
MASTER_TITLE = "Master chat"
# Added to the answer of a create_session made from the master chat (it leads no family).
MASTER_STANDALONE_NOTE = (
    "This session started as a chat of its own, because the master chat leads no family. "
    "Give the user its link; it does not report back here."
)
CODE_MASTER_NO_TARGET = "master_chat_no_target"
CODE_MASTER_NOT_CREATED = "master_chat_not_created"
# One server process runs (omnigent's cli.py builds a single uvicorn.Config with no workers),
# so a lock per caller is enough to keep two clicks from creating two sessions.
_MASTER_LOCKS: dict[str, asyncio.Lock] = {}
# The GET answer per caller, kept this long (the sidebar polls; a POST that creates drops it).
MASTER_VIEW_TTL_S = 5.0
_MASTER_VIEW: dict[str, tuple[float, dict[str, Any]]] = {}
# The notes answer per caller, kept as long.
_MASTER_NOTES: dict[str, tuple[float, dict[str, Any]]] = {}


def reset_master_chat_view() -> None:
    """Drop the cached GET answers and the per-caller locks (tests)."""
    _MASTER_VIEW.clear()
    _WATCH_VIEW.clear()
    _MASTER_NOTES.clear()
    _MASTER_LOCKS.clear()


def _master_key(user: str | None) -> str:
    return _acl_user(user) or master_chat.SINGLE_USER_KEY


def _master_session_ok(who: str | None, session_id: str) -> bool:
    """Whether *session_id* may be *who*'s master chat: it exists, is open and top level, and
    *who* owns it.

    Ownership is the permission store's own grant (the creator is granted owner when the
    session is created: ``upstream/omnigent/server/routes/sessions/routes_core.py:891``), read
    directly. ``check_session_access`` and ``_may_write_session`` pass an admin through, so
    neither can say whether a session is the admin's own. A single-user runtime has no owners.
    """
    conv = get_conversation_store().get_conversation(session_id)
    if conv is None or conv.archived or not sessions.is_top_level(conv):
        return False
    if who is None:
        return True
    from omnigent.server.auth import LEVEL_OWNER

    store = _permission_store()
    if store is None:
        return False
    grant = store.get(who, session_id)
    return grant is not None and grant.level >= LEVEL_OWNER


async def _find_master(user: str | None) -> str | None:
    """The caller's registered master chat id when it still qualifies, else ``None``.

    An id that no longer qualifies (deleted, archived, not top level, no longer the caller's)
    is dropped from the registry. Only :func:`master_chat_open` ever sets one.
    """
    who = _acl_user(user)
    key = _master_key(user)
    registry = master_chat.store()
    session_id = await asyncio.to_thread(lambda: registry.get(key, multi_user=who is not None))
    if session_id is None:
        return None
    if await asyncio.to_thread(_master_session_ok, who, session_id):
        return session_id
    await asyncio.to_thread(registry.clear, key)
    return None


def _relay_refusal(status: int, body: dict[str, Any]) -> JSONResponse:
    code = {400: ErrorCode.INVALID_INPUT, 403: ErrorCode.FORBIDDEN, 404: ErrorCode.NOT_FOUND}
    return _error(status, code.get(status, ErrorCode.CONFLICT), str(body["message"]))


@router.post(
    "/relay/prepare",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def relay_prepare(
    body: RelayPrepare, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Open a ticket for one waiting session's question; see :mod:`ae_omni_policies.relay`.

    The caller's master chat comes from the registry by the signed-in user, never from the
    body. Answers ``{"relayable": true, "ticket", "message", "options"}``, or ``{"relayable":
    false, "reason", "title", "path"}`` for a prompt the owner answers in the session itself.
    """
    status, answer = await asyncio.to_thread(
        relay.prepare,
        _master_key(user),
        _acl_user(user),
        _permission_store(),
        body.session_id,
        body.position,
        body.total,
        card=body.card,
    )
    return answer if status == 200 else _relay_refusal(status, answer)


@router.post(
    "/relay/{ticket}/deliver",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the ticket is the whole request
)
async def relay_deliver(
    request: Request, ticket: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Put the pick the server recorded into the session's waiting pop-up.

    Takes the ticket and nothing else: the pick was recorded when the owner clicked it in his
    master chat. Refuses (409) without a recorded pick, with a used, closed or expired ticket,
    or after the master chat changed; answers ``{"stale"}`` when the question was answered in
    its own chat or is a different one now.
    """

    async def resolve(target: str, elicitation_id: str, body: dict[str, Any]) -> tuple[int, str]:
        response = await _loopback_post(
            request, f"/v1/sessions/{target}/elicitations/{elicitation_id}/resolve", body
        )
        return response.status_code, response.text

    try:
        status, answer = await relay.deliver(
            _master_key(user), _acl_user(user), _permission_store(), ticket, resolve
        )
    except httpx.HTTPError as exc:
        reason = _transport_failure(exc, "answering the session's pop-up")
        return _error(502, ErrorCode.CONFLICT, f"The answer was not delivered: {reason}.")
    return answer if status == 200 else _relay_refusal(status, answer)


@router.post(
    "/finished/prepare",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def finished_prepare(
    request: Request, body: FinishedPrepare, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Open a ticket for the list of finished sessions; see :mod:`ae_omni_policies.finished`.

    The caller's master chat comes from the registry by the signed-in user, never from the
    body. Answers ``{"rows": 0}`` with nothing to list, else the ticket, the pop-up's message
    and schema, and the ids shown.
    """

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    settings = github.GitHubSettings.from_env()
    args = {
        "card": body.card,
        "exclude": body.exclude,
        "only": body.only,
    }
    if not settings.configured:  # no pull request chips, so no tick starts set
        status, answer = await finished.prepare(
            _master_key(user), _acl_user(user), _permission_store(), fetch, None, **args
        )
    else:
        async with github.GitHubClient(settings) as client:

            async def read_state(repo: str, number: int) -> str | None:
                return await prs.read_state(client, repo, number)

            status, answer = await finished.prepare(
                _master_key(user),
                _acl_user(user),
                _permission_store(),
                fetch,
                read_state,
                **args,
            )
    return answer if status == 200 else _relay_refusal(status, answer)


def _set_reference(request: Request) -> finished.Patch:
    """The one write both master chat lists fix a session with: ``ae.status=reference``."""

    async def patch(session_id: str) -> tuple[int, str]:
        response = await _loopback(
            request,
            "PATCH",
            f"/v1/sessions/{session_id}",
            {"labels": {labels.STATUS: labels.REFERENCE}},
        )
        return response.status_code, response.text

    return patch


@router.post(
    "/finished/{ticket}/close",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the ticket is the whole request
)
async def finished_close(
    request: Request, ticket: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Set every session the owner ticked to ``reference``, each one checked again first.

    Takes the ticket and nothing else: the ticks were recorded when the owner clicked the
    list in his master chat. Refuses (409) without a recorded ``Close ticked`` pick, with a used,
    closed or expired ticket, or after the master chat changed.
    """

    status, answer = await finished.close(
        _master_key(user), _acl_user(user), _permission_store(), ticket, _set_reference(request)
    )
    return answer if status == 200 else _relay_refusal(status, answer)


@router.get("/queue", response_model=None)
async def queue_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """What waits on the owner, sorted for the master chat's walk (read only); see
    :mod:`ae_omni_policies.walk_queue`.

    Opens no ticket and changes nothing. Refused as the relay refuses when the caller has no
    usable master chat. ``cards_per_call`` is the owner's setting (``null`` reads as all).
    """

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    cards = await asyncio.to_thread(role_prefs.store().master_cards_per_call, user or "local")
    settings = github.GitHubSettings.from_env()
    args = {"cards_per_call": cards}
    if not settings.configured:  # no pull request chips, so no merged count
        status, answer = await walk_queue.build(
            _master_key(user), _acl_user(user), _permission_store(), fetch, None, **args
        )
    else:
        async with github.GitHubClient(settings) as client:

            async def read_state(repo: str, number: int) -> str | None:
                return await prs.read_state(client, repo, number)

            status, answer = await walk_queue.build(
                _master_key(user),
                _acl_user(user),
                _permission_store(),
                fetch,
                read_state,
                **args,
            )
    return answer if status == 200 else _relay_refusal(status, answer)


@router.get("/queue/live")
async def queue_live(
    user: Annotated[str | None, Depends(require_ae_user)],
    seen: Annotated[int | None, Query(ge=0)] = None,
) -> dict[str, Any]:
    """Whether the caller's master chat is mid-turn and has not been stopped since *seen*.

    Read only. ``{"live", "status", "interrupts"}``; ``live`` is false with no master chat, a
    status other than ``running`` or an interrupt count that moved off *seen* (the run's own
    count, read at its start).
    """
    master_id = await _find_master(user)
    if master_id is None:
        return {"live": False, "status": None, "interrupts": 0}
    return await asyncio.to_thread(walk_queue.live, master_id, seen)


@router.get("/master-chat")
async def master_chat_view(
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any]:
    """The owner's master chat id and how many sessions wait on the owner (the sidebar row).

    ``waiting`` counts families (:mod:`ae_omni_policies.families`) over the listing the
    your-move route reads, and is ``None`` when that read fails. The page polls
    this route, so it reads neither the task list nor the pull requests.
    """
    key = _master_key(user)
    now = time.time()
    cached = _MASTER_VIEW.get(key)
    if cached is not None and now - cached[0] < MASTER_VIEW_TTL_S:
        return cached[1]
    session_id = await _find_master(user)
    waiting: int | None
    try:
        viewer = _acl_user(user)
        part = await your_move.sessions_source(now, viewer, with_rows=True)
        items, _held = await asyncio.to_thread(
            families.view, part["rows"], now, viewer, _permission_store()
        )
        waiting = len(families.fold_waiting(items, {}))
    except Exception:  # noqa: BLE001 (the row still renders without a count)
        _logger.warning("master chat: counting waiting sessions failed", exc_info=True)
        waiting = None
    try:
        unseen = await asyncio.to_thread(master_alerts.unseen, key)
    except Exception:  # noqa: BLE001 (no dot is better than no row)
        _logger.warning("master chat: reading whether a note is unseen failed", exc_info=True)
        unseen = False
    answer = {"session_id": session_id, "waiting": waiting, "unseen": unseen}
    _MASTER_VIEW[key] = (now, answer)
    return answer


#: Per user key: ``(when, answer)`` of the watch route.
_WATCH_VIEW: dict[str, tuple[float, dict[str, Any]]] = {}


async def _watch_read(user: str | None, now: float) -> tuple[watch.Collected, list[Any], bool]:
    """The watcher's live pass over the caller's own sessions (writes nothing)."""
    key, who = _master_key(user), _acl_user(user)
    rows, truncated = await asyncio.to_thread(lambda: sessions.list_every_top_level(owned_by=who))
    session_id = await _find_master(user)
    master = None
    if session_id is not None:
        master = await asyncio.to_thread(get_conversation_store().get_conversation, session_id)
    state = await asyncio.to_thread(
        lambda: master_notes._read(master_notes.state_path()).get(key, {}).get("watch")
    )
    since = state.get("since") if isinstance(state, dict) else None
    found = await watch.collect(
        key,
        rows,
        datetime.fromtimestamp(now, UTC),
        ZoneInfo(Settings.from_env().tz),
        host_id=getattr(master, "host_id", None),
        since=since if isinstance(since, dict) else {},
        live=False,
        truncated=truncated,
    )
    return found, rows, truncated


class WatchFixesPrepare(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card: bool = True


@router.post(
    "/watch/fixes/prepare",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def watch_fixes_prepare(
    body: WatchFixesPrepare, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Open a ticket for the watcher's fix list; see :mod:`ae_omni_policies.watch_fix`."""
    status, answer = await watch_fix.prepare(
        _master_key(user),
        _acl_user(user),
        _permission_store(),
        lambda: _watch_read(user, time.time()),
        card=body.card,
    )
    return answer if status == 200 else _relay_refusal(status, answer)


@router.post(
    "/watch/fixes/{ticket}/apply",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the ticket is the whole request
)
async def watch_fixes_apply(
    request: Request, ticket: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Run the rows the owner ticked, each checked again first. Takes the ticket and
    nothing else: the ticks were recorded when the owner clicked in the master chat."""
    status, answer = await watch_fix.apply(
        _master_key(user),
        _acl_user(user),
        _permission_store(),
        ticket,
        lambda: _watch_read(user, time.time()),
        _set_reference(request),
    )
    _WATCH_VIEW.pop(_master_key(user), None)
    return answer if status == 200 else _relay_refusal(status, answer)


@router.get("/master-chat/watch")
async def master_chat_watch(
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any]:
    """What needs a look, for the caller's own sessions (:mod:`ae_omni_policies.watch`).

    Computed when read, so a fixed fault leaves at once; read only. ``rows`` (at most 8,
    urgent first) is ``{"kind", "family", "line", "url"}``, ``line`` being a server sentence.
    """
    key = _master_key(user)
    now = time.time()
    cached = _WATCH_VIEW.get(key)
    if cached is not None and now - cached[0] < MASTER_VIEW_TTL_S:
        return cached[1]
    found, rows, _truncated = await _watch_read(user, now)
    await asyncio.to_thread(watch_fix.unmuted, found, key, now)
    shown, more = await asyncio.to_thread(watch.needs_look, found, rows)
    relay_at = found.relay_at
    tz = ZoneInfo(Settings.from_env().tz)
    answer = {
        "rows": [{k: v for k, v in row.items() if k != "ids"} for row in shown],
        "more": more,
        "relay_at": None
        if relay_at is None
        else datetime.fromtimestamp(relay_at, tz).isoformat(timespec="seconds"),
        "rules": found.rules,
    }
    _WATCH_VIEW[key] = (now, answer)
    return answer


@router.post(
    "/watch/host",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def watch_host_post(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Keep a host relay's findings under the poster's own key; the contract is in
    :mod:`ae_omni_policies.watch_host`.

    OmniGent admin only, like ``/box-health``: the relay posts with the admin's stored login.
    """
    if (refused := await _admin_only(request, user, "record host findings")) is not None:
        return refused
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > watch_host.MAX_BYTES:
            break  # parse() refuses it; the rest is never held
    try:
        body = await asyncio.to_thread(watch_host.parse, bytes(raw))
    except watch_host.Refused as exc:
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            f"the host findings were refused: {exc}; fix the relay and post again.",
        )
    key = _master_key(user)
    rules, _status = await asyncio.to_thread(watch_rules.for_user, key)
    kinds = set(rules.host_kinds) if rules is not None else set()
    now = time.time()
    try:
        # Only a finding of a kind the rules name is stored, so only one of those takes an order.
        orders, events = await asyncio.to_thread(watch_host.store_and_hand, key, body, kinds, now)
    except OSError as exc:
        _logger.warning("host findings not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the host findings ({exc.strerror}); check that /data is "
            "writable, then rerun the relay.",
        )
    await asyncio.to_thread(watch_fix.audit, key, events, now)
    _WATCH_VIEW.pop(key, None)
    return {"orders": orders}


def _note_is_stored(session_id: str, entry: Mapping[str, Any]) -> bool:
    """Whether the item *entry* records is still the assistant message the server posted:
    stored in this chat, one ``output_text`` block, and that text hashes to ``sha``. Blocking."""
    item = get_conversation_store().get_item(session_id, entry["item"])
    if item is None or item.type != "message" or getattr(item.data, "role", None) != "assistant":
        return False
    content = item.data.content
    if len(content) != 1 or content[0].get("type") != "output_text":
        return False
    text = content[0].get("text")
    return isinstance(text, str) and hashlib.sha256(text.encode()).hexdigest() == entry.get("sha")


def _master_note_cards(key: str, session_id: str) -> list[dict[str, Any]]:
    """The cards recorded in *key*'s own row for its master chat that still check out.
    Blocking."""
    raw = master_notes._read(master_notes.state_path()).get(key, {}).get("cards")
    # The loop prunes only when it adds a card, so an old entry can still be in the file.
    oldest = time.time() - master_alerts.CARD_KEEP_S
    notes: list[dict[str, Any]] = []
    for entry in raw if isinstance(raw, list) else []:
        if not (
            isinstance(entry, dict)
            and entry.get("session") == session_id
            and isinstance(entry.get("item"), str)
            and isinstance(entry.get("card"), dict)
            and master_notes._number(entry.get("ts")) > oldest
        ):
            continue
        try:
            if _note_is_stored(session_id, entry):
                notes.append({"item": entry["item"], "card": entry["card"]})
        except Exception:  # noqa: BLE001 (an unchecked note stays text)
            _logger.warning("master chat: checking a server note failed", exc_info=True)
    return notes


@router.get("/master-chat/notes")
async def master_chat_notes(
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any]:
    """The server notes in the caller's own master chat that the page may draw as cards.

    Read only: ``{"session_id", "notes": [{"item", "card"}]}``. A message says nothing about
    who wrote it, so the record is the server's: :mod:`ae_omni_policies.master_alerts` saves
    the item id the store gave its post, and each one is checked against the stored item here.
    """
    key = _master_key(user)
    now = time.time()
    cached = _MASTER_NOTES.get(key)
    if cached is not None and now - cached[0] < MASTER_VIEW_TTL_S:
        return cached[1]
    session_id = await _find_master(user)
    notes: list[dict[str, Any]] = []
    if session_id is not None:
        notes = await asyncio.to_thread(_master_note_cards, key, session_id)
    answer = {"session_id": session_id, "notes": notes}
    _MASTER_NOTES[key] = (now, answer)
    return answer


@router.post(
    "/master-chat/seen",
    dependencies=[Depends(require_trusted_origin)],  # no body, so no content type to check
)
async def master_chat_seen(
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, bool]:
    """Record that the caller opened their master chat now, which clears the red dot.

    The only writer of the seen file (:mod:`ae_omni_policies.master_seen`). The caller's cached
    ``GET`` answer is dropped so the next read already says ``unseen: false``.
    """
    key = _master_key(user)
    await asyncio.to_thread(master_seen.store().mark, key)
    _MASTER_VIEW.pop(key, None)
    return {"unseen": False}


@router.post(
    "/master-chat",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body, so no content type to check
)
async def master_chat_open(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Find the caller's master chat, or create it (agent ``orchestrator``, title "Master chat").

    The only writer of the registry. Host and workspace are chosen as :func:`resume_session`
    chooses them. A second call finds the session the first made. Answers
    ``{"session_id", "created"}``.
    """
    key = _master_key(user)
    async with _MASTER_LOCKS.setdefault(key, asyncio.Lock()):
        existing = await _find_master(
            user
        )  # looked again: the lock may have queued behind a create
        if existing is not None:
            return {"session_id": existing, "created": False}
        try:
            agent = await _resume_agent(request, MASTER_AGENT)
            host = await _resume_host(request)
            workspace = await _resume_workspace(request, str(host["host_id"]))
        except _NoTarget as exc:
            return _error(
                503,
                CODE_MASTER_NO_TARGET,
                f"No master chat was started: {exc}. Start the host service on the box, "
                "then click Master chat again.",
            )
        except httpx.HTTPError as exc:
            reason = _transport_failure(exc, "finding an agent, host and workspace")
            return _error(
                503,
                CODE_MASTER_NO_TARGET,
                f"No master chat was started: {reason}. Start the host service on the box, "
                "then click Master chat again.",
            )
        create = {
            "agent_id": agent["id"],
            "host_id": host["host_id"],
            "workspace": workspace,
            "title": MASTER_TITLE,
        }
        try:
            created = await _loopback(request, "POST", "/v1/sessions", create)
        except httpx.HTTPError as exc:
            reason = _transport_failure(exc, "creating the session")
            return _error(
                502,
                CODE_MASTER_NOT_CREATED,
                f"Creating the master chat failed: {reason}. Check that the server is up, "
                "then click Master chat again.",
            )
        snapshot = _json_or_none(created)
        session_id = snapshot.get("id") if isinstance(snapshot, dict) else None
        if created.status_code >= 300 or not isinstance(session_id, str):
            return _error(
                502,
                CODE_MASTER_NOT_CREATED,
                f"Creating the master chat failed: {created.status_code} {created.text[:200]}. "
                "Check the server log, then click Master chat again.",
            )
        await asyncio.to_thread(master_chat.store().set, key, session_id)
        _MASTER_VIEW.pop(key, None)
        return {"session_id": session_id, "created": True}


# ── master chat modes, Steer and Away merges (2026-12-03) ───────────────


async def _mode_now(user: str | None) -> dict[str, Any]:
    """The caller's mode, with Away ended by its end time or by the owner's own message.

    It never posts: the master notes loop (:func:`master_mode.away_tick`) posts the
    "While you were away" card once per window, however the window ended.
    """
    key = _master_key(user)
    registry = master_chat.store()
    held = await asyncio.to_thread(registry.mode, key)
    if held.get("mode") == "away" and (master_id := await _find_master(user)) is not None:
        since = float(held.get("since") or 0)
        if await asyncio.to_thread(master_mode.owner_wrote_since, master_id, since):
            await asyncio.to_thread(registry.end_away, key)
            held = await asyncio.to_thread(registry.mode, key)
    return {k: v for k, v in held.items() if k != "summary"}


def _wakes_today(user: str | None, master_id: str | None) -> int:
    """How many check-ins the gate let through to the master chat today (blocking)."""
    if master_id is None:
        return 0
    row = fleet_state.store().get(_master_key(user), master_id) or {}
    day = datetime.now(ZoneInfo(Settings.from_env().tz)).date().isoformat()
    return int(row.get("wakes") or 0) if row.get("wakes_day") == day else 0


def _mode_answer(
    held: dict[str, Any], browser_checked: bool, wakes_today: int = 0
) -> dict[str, Any]:
    return {
        "wakes_today": wakes_today,
        "mode": held["mode"],
        "away_until": held.get("until"),
        "merges": held.get("merges", 0),
        "merge_cap": master_chat.AWAY_MERGE_CAP,
        "away_available": browser_checked,
        # The mode an Away window returns to when it ends; only while in Away.
        **({"previous": held.get("previous", "ask")} if held["mode"] == "away" else {}),
    }


@router.get("/master-chat/mode")
async def master_chat_mode(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any]:
    """The caller's mode for the side panel (reads end an expired or interrupted Away)."""
    _, checked = await browser_problem(request, user)
    held = await _mode_now(user)
    wakes = await asyncio.to_thread(_wakes_today, user, await _find_master(user))
    return _mode_answer(held, checked, wakes)


class ModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["off", "ask", "steer", "away"]
    # Checked finite in the store: allow_inf_nan=False here makes the error answer itself fail
    # (a NaN input cannot be written as JSON), a 500 in place of a 422.
    away_until: float | None = Field(default=None, description="Epoch seconds; Away only")


@router.post(
    "/master-chat/mode",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def master_chat_set_mode(
    request: Request,
    body: ModeRequest,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Set the caller's mode. Browser click only (``require_browser_caller``, no fallback).

    Away is refused outright where the browser check is not installed (a single-user runtime has
    no cookie to check), and its end time is capped at 24 hours from now by the store.
    """
    _, checked = await browser_problem(request, user)
    if body.mode == "away" and not checked:
        return _error(
            403,
            ErrorCode.FORBIDDEN,
            "Away needs the browser sign-in check, which is not installed here. Use Steer.",
        )
    try:
        await asyncio.to_thread(
            master_chat.store().set_mode, _master_key(user), body.mode, body.away_until
        )
    except ValueError as exc:
        return _error(422, ErrorCode.INVALID_INPUT, f"{exc}. Nothing changed.")
    return _mode_answer(await _mode_now(user), checked)


class MasterToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    url: str | None = Field(default=None, max_length=300)
    action: str | None = Field(default=None, max_length=20)
    target: str | None = Field(default=None, max_length=100)
    pr: str | None = Field(default=None, max_length=300)
    problem: str | None = Field(default=None, max_length=20)
    result: str | None = Field(default=None, max_length=200)


async def _own_master_call(user: str | None, session_id: str) -> JSONResponse | None:
    """``None`` when *session_id* is the caller's own registered master chat, else the 403."""
    if master_chat.store().get(_master_key(user)) != session_id:
        return _error(
            403, ErrorCode.FORBIDDEN, "Only your own master chat may do this; nothing ran."
        )
    return None


@router.post(
    "/master-chat/merge-check",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def master_chat_merge_check(
    body: MasterToolRequest, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Whether the server backs an Away merge of ``url``; reserves one of the window's merges.

    The ``merge_pr`` tool runs ``ae-merge`` only after this answers ``ok``, then reports the
    outcome to ``/master-chat/merge-result``.
    """
    if (refused := await _own_master_call(user, body.session_id)) is not None:
        return refused
    key = _master_key(user)
    url = master_mode.canonical_pr(body.url)
    parsed = prs.parse_pull_url(url or "")
    if url is None or parsed is None:
        return _error(422, ErrorCode.INVALID_INPUT, "url must be a pull request URL; nothing ran.")
    await _mode_now(user)
    repo, number = parsed
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return {"ok": False, "reason": "GitHub is not set up on this server."}
    try:
        async with github.GitHubClient(settings, app_reads=False) as client:
            pull = await client.pull(repo, number, conditional=False)
            head_at = await _commit_time(client, repo, str((pull.get("head") or {}).get("sha")))
    except github.GitHubError as exc:
        return {"ok": False, "reason": f"Could not read the pull request: {exc}"}
    ok, reason = await asyncio.to_thread(master_mode.check_merge, key, url, pull, head_at)
    if not ok:
        await asyncio.to_thread(master_mode.log, key, "merge refused", url, reason)
        return {"ok": False, "reason": reason}
    # Logged now, so a merge whose tool dies still leaves a line.
    await asyncio.to_thread(master_mode.log, key, "merge started", url, f"head {reason[:9]}")
    return {"ok": True, "reason": "", "head_sha": reason, "url": url}


async def _commit_time(client: github.GitHubClient, repo: str, sha: str) -> float | None:
    """When commit *sha* was committed (epoch seconds), or ``None`` when unreadable."""
    if not master_mode.full_sha(sha):
        return None
    payload = await client._get(f"/repos/{repo}/commits/{sha}")
    stamp = ((payload or {}).get("commit") or {}).get("committer") or {}
    return master_mode._epoch(stamp.get("date"))


async def _read_pull(url: str) -> dict[str, Any] | None:
    """GitHub's record of canonical *url*, or ``None`` when it cannot be read."""
    return (await _read_pull_now(url, ask_now=False))[0]


async def _read_pull_now(
    url: str, *, ask_now: bool = True
) -> tuple[dict[str, Any] | None, float | None]:
    """GitHub's record of canonical *url*, read as the server's own account because a merge or an
    approval is decided on it; for a person's press it never waits out an earlier failed read.
    And, when GitHub refused it for its rate limit, when the limit resets."""
    parsed = prs.parse_pull_url(url)
    settings = github.GitHubSettings.from_env()
    if parsed is None or not settings.configured:
        return None, None
    try:
        async with github.GitHubClient(settings, app_reads=False) as client:
            return await client.pull(*parsed, conditional=False, ask_now=ask_now), None
    except github.GitHubError as exc:
        return None, exc.limited_until


@router.post(
    "/master-chat/merge-head",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def master_chat_merge_head(
    body: MasterToolRequest, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The pull request's head SHA now, read again right before ``ae-merge`` runs."""
    if (refused := await _own_master_call(user, body.session_id)) is not None:
        return refused
    url = master_mode.canonical_pr(body.url)
    if url is None:
        return _error(422, ErrorCode.INVALID_INPUT, "url must be a pull request URL; nothing ran.")
    pull = await _read_pull(url)
    sha = str(((pull or {}).get("head") or {}).get("sha") or "")
    return {"head_sha": sha if master_mode.full_sha(sha) else None}


@router.post(
    "/master-chat/merge-result",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def master_chat_merge_result(
    body: MasterToolRequest, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Log what ``ae-merge`` did, as GitHub shows it.

    The server reads the pull request itself: a merged one whose head is not the head checked
    at merge-check is logged as ``merged-unchecked-head`` (the owner's card shows it); one that
    did not merge gives the window's slot back; an ask (exit 2) goes on the morning list.
    """
    if (refused := await _own_master_call(user, body.session_id)) is not None:
        return refused
    url = master_mode.canonical_pr(body.url)
    if url is None or body.result not in master_mode.MERGE_RESULTS:
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            "url must be a pull request URL and result one of "
            f"{', '.join(master_mode.MERGE_RESULTS)}; nothing was logged.",
        )
    key = _master_key(user)
    registry = master_chat.store()
    checked = await asyncio.to_thread(registry.checked_head, key, url)
    pull = await _read_pull(url)
    merged = bool(pull and pull.get("merged"))
    head = str(((pull or {}).get("head") or {}).get("sha") or "")
    if pull is None:
        action, result = "merge", f"{body.result} (not confirmed: GitHub could not be read)"
    elif merged and checked and head != checked:
        action = master_mode.UNCHECKED_HEAD
        result = f"merged head {head[:9]}, checked {checked[:9]}"
    elif merged:
        action, result = "merge", "merged"
    else:
        action, result = "merge", "asks the owner" if body.result == "asks the owner" else "failed"
    refund = pull is not None and not merged
    await asyncio.to_thread(registry.finish_merge, key, url, refund=refund)
    if pull is not None and not merged:
        await asyncio.to_thread(registry.add_item_once, key, f"Merge waiting for your look: {url}")
    await asyncio.to_thread(master_mode.log, key, action, url, result)
    return {"logged": True, "merged": merged, "result": result}


@router.post(
    "/master-chat/steer",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def master_chat_steer(
    request: Request,
    body: MasterToolRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Resume, re-brief or close a session this master chat started, with server-written text.

    Refused unless the mode is steer or away and ``target`` is in the started-by-master set.
    Nothing the model wrote reaches the target: the text comes from :mod:`master_mode`.
    """
    if (refused := await _own_master_call(user, body.session_id)) is not None:
        return refused
    key = _master_key(user)
    await _mode_now(user)
    action, target = str(body.action), str(body.target or "")
    ok, text = await asyncio.to_thread(
        master_mode.check_steer, key, action, target, body.pr, body.problem
    )
    if ok and action in ("reference", "rebrief"):
        ok, text = await _steer_pull_ok(request, action, target, body, text)
    if not ok:
        named = action if action in master_mode.STEER_ACTIONS else "(invalid)"
        await asyncio.to_thread(master_mode.log, key, f"steer {named} refused", target, text)
        return {"ok": False, "reason": text}
    if action == "reference":
        response = await _set_reference(request)(target)
    else:
        loopback = await _loopback(
            request,
            "POST",
            f"/v1/sessions/{target}/events",
            {
                "type": "message",
                "data": {"role": "user", "content": [{"type": "input_text", "text": text}]},
            },
        )
        response = (loopback.status_code, loopback.text)
    done = 200 <= response[0] < 300
    refused = compact_queue.denied_reason(response[1]) if done and action != "reference" else None
    done = done and refused is None
    outcome = "done" if done else "refused" if refused else f"HTTP {response[0]}"
    await asyncio.to_thread(master_mode.log, key, f"steer {action}", target, outcome)
    if refused:
        return {"ok": False, "reason": f"A policy refused the message: {refused}"}
    return {"ok": done, "reason": "" if done else f"The server answered {response[0]}."}


async def _steer_pull_ok(
    request: Request, action: str, target: str, body: MasterToolRequest, text: str
) -> tuple[bool, str]:
    """A re-brief or reference names a pull request the server tracks for *target*, in the
    state the action needs: merged for reference, showing the named problem for a re-brief."""
    url = master_mode.canonical_pr(body.pr)
    conv = await _conversation(target)
    if url is None or conv is None:
        return False, "That session or pull request was not found."

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    by_url, _errors, _ = await prs.tracked_by_session([conv], fetch, waiting=True)
    tracked = {master_mode.canonical_pr(u) for u in by_url}
    if url not in tracked:
        return False, "That pull request is not one the server tracks for that session."
    settings = github.GitHubSettings.from_env()
    parsed = prs.parse_pull_url(url)
    if parsed is None or not settings.configured:
        return False, "GitHub is not set up on this server."
    try:
        async with github.GitHubClient(settings) as client:
            card = await prs.read_card(client, *parsed, fresh=True)
    except github.GitHubError:
        return False, "Could not read that pull request; nothing was sent."
    if action == "reference":
        if card.get("state") != "merged":
            return False, "reference needs that session's pull request merged."
        return True, text
    if not master_mode.rebrief_matches(body.problem, card):
        return False, f"That pull request does not show the {body.problem} problem now."
    return True, text


# ── sessions the orchestrator starts ─────────────────────────────────────

# Statuses a retry reuses instead of starting a duplicate: the session is
# still the live piece of work (unset means created a moment ago, before the
# slot cap or the create's own label placed it). Review, parked and reference
# are finished or shelved, so asking again starts a fresh session.
_LIVE_STATUSES = (None, labels.WORKING, labels.BLOCKED)


def _live_session(rows: list[Conversation], key: str, value: str) -> Conversation | None:
    """The newest top-level session labelled *key* = *value* that is still live.

    A Review all chat that released any item is passed over (2026-12-29): a re-press asks for a
    chat on those items, and it no longer is one."""
    for conv in rows:
        if (
            labels.label(conv.labels, key) == value
            and labels.status_of(conv.labels) in _LIVE_STATUSES
            and len(labels.held_attention_ids(conv.labels))
            == len(labels.attention_ids(conv.labels))
        ):
            return conv
    return None


def _existing(conv: Conversation) -> dict[str, Any]:
    """The answer for a create that found its session already there."""
    return {
        "session_id": conv.id,
        "existing": True,
        "title": sessions.display_title(conv),
        "status": labels.status_of(conv.labels),
        "blocked": sessions.is_blocked(conv),
        "failed": sessions.is_failed(conv),
        "path": f"/c/{conv.id}",
        "labels": labels.ae_labels_without_notes(conv.labels),
    }


CODE_SLOTS_FULL = "slots_full"
CODE_FAMILY_FULL = "family_full"
CODE_NEEDS_PLACE = "needs_place"
#: Read by MCP processes started before the pick existed, so it names what they can do.
NEEDS_PLACE = (
    'Nothing was started. Ask the user with ask_user: "Are we opening a child or a standalone '
    'session?" For standalone, call create_session again with separate: true. For a child, this '
    "chat's tools have to be restarted first, then create_session asks by itself."
)
CODE_SESSION_NO_TARGET = "session_no_target"
CODE_SESSION_NOT_CREATED = "session_not_created"
CODE_BRIEF_NOT_POSTED = "session_brief_not_posted"
CODE_MODEL_NOT_CHANGED = "session_model_not_changed"
# Which built-in agent each harness choice binds, the two the composer offers
# for a terminal-first session on the box.
HARNESS_AGENTS: dict[str, str] = {"claude": "claude-native-ui", "codex": "codex-native-ui"}
_KEY_MAX = 64
_TEAM_LABEL = "ae.team"


class SessionRequest(BaseModel):
    """``POST /v1/ae/sessions``: a session to start on a host, and its first message.

    ``workspace`` is the repository directory on the host: absolute, or
    relative to the host's home (``~/repos/x`` and ``repos/x`` are the same).
    ``key`` makes the create idempotent: a live session carrying the same
    ``ae.orch_key`` is returned instead of a second one. Left out, the key is
    derived from the harness, workspace and title.
    """

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    brief: str = Field(min_length=1, max_length=100_000)
    harness: Literal["claude", "codex"] = "claude"
    # Any other registered agent by name (2026-11-30); never sent with ``harness``. The two
    # native Claude and Codex names are read as that harness.
    agent: str | None = Field(default=None, min_length=1, max_length=200)
    workspace: str | None = Field(default=None, min_length=1, max_length=1024)
    host: str | None = Field(default=None, min_length=1, max_length=200)
    key: str | None = Field(default=None, min_length=1, max_length=_KEY_MAX)
    repo: str | None = Field(default=None, min_length=3, max_length=200)
    branch: str | None = Field(default=None, min_length=1, max_length=200)
    orchestrator: str | None = Field(default=None, min_length=1, max_length=100)
    # The calling session's own id, put there by the MCP tool from its environment (never the
    # model's argument). Only this decides "started by the master chat" (2026-12-03 review).
    caller: str | None = Field(default=None, min_length=1, max_length=100)
    ride_unparked: bool = False
    # Role routing (2026-10-24): the role fills model and effort from the caller's preset;
    # explicit model or effort win.
    role: Literal["lead", "planner", "reviewer", "builder", "helper"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
    # "ultra" only for a Codex session or another agent; create_session rejects it for Claude.
    effort: Literal["low", "medium", "high", "xhigh", "max", "ultra"] | None = None
    preset: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    # A chat of its own for the owner (a handoff, 2026-10-25): no family, its own slot, role
    # ``lead`` on ``preset``; ``orchestrator`` is then only the opener.
    standalone: bool = False
    # Only with ``standalone`` (2026-12-24): where the owner put the chat. ``child`` writes the
    # opener label (``ae.opened_by``); ``standalone`` or nothing writes none. The MCP tool asks
    # the owner and sends the pick; the agent never chooses it.
    place: Literal["child", "standalone"] | None = None
    # Sent by MCP processes started before ``place``: the same as ``place="standalone"``.
    separate: bool = False
    #: Keep the account's claude.ai connectors in a helper (label ``ae.connectors=on``).
    #: A family child launches without them otherwise (patch 0568, 2026-12-02).
    connectors: bool = False

    @model_validator(mode="after")
    def _separate_needs_standalone(self) -> SessionRequest:
        if self.separate and not self.standalone:
            raise ValueError(
                "separate is only for a standalone chat: send standalone true with it"
            )
        if self.place and not self.standalone:
            raise ValueError("place is only for a standalone chat: send standalone true with it")
        if self.separate and self.place == "child":
            raise ValueError("separate means standalone, so it cannot go with place child")
        return self

    @model_validator(mode="before")
    @classmethod
    def _one_way_to_name_the_agent(cls, data: Any) -> Any:
        if not isinstance(data, dict) or data.get("agent") is None:
            return data
        if "harness" in data:
            raise ValueError(
                "send agent or harness, not both: harness is for Claude or Codex, "
                "agent is a registered agent's name"
            )
        for harness, name in HARNESS_AGENTS.items():
            if data["agent"] == name:
                return {k: v for k, v in data.items() if k != "agent"} | {"harness": harness}
        return data


def _session_key(body: SessionRequest) -> str:
    """The explicit key, else a hash of the requested values that make two spawns one piece
    of work. Requested, not resolved, so a retry dedupes after the lead's preset changed."""
    if body.key:
        return body.key.strip()
    seed = "\n".join(
        (
            body.harness,
            body.workspace or "",
            " ".join(body.title.lower().split()),
            body.role or "",
            body.model or "",
            body.effort or "",
            body.preset or "",
            body.orchestrator or "",
        )
    )
    if body.standalone:
        seed += "\nstandalone"
    if body.agent:
        # Only when set, so a key derived before ``agent`` existed stays the same.
        seed += f"\nagent={body.agent}"
    return "auto-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


async def _session_workspace(request: Request, host_id: str, wanted: str | None) -> str:
    """*wanted* made absolute against the host's home, or the Resume default."""
    if not wanted:
        return await _resume_workspace(request, host_id)
    wanted = wanted.strip()
    if wanted.startswith("/"):
        return wanted.rstrip("/") or "/"
    home = await _host_home(request, host_id)
    if home is None:
        raise _NoTarget(
            f"{wanted} is relative and the host's home directory could not be resolved; "
            "give an absolute path"
        )
    rest = wanted[1:] if wanted.startswith("~") else wanted
    return f"{home.rstrip('/')}/{rest.lstrip('/')}".rstrip("/")


class PresetPut(BaseModel):
    """``PUT /v1/ae/sessions/{id}/preset``: the preset id the session now runs under."""

    model_config = ConfigDict(extra="forbid")

    preset: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")


@router.put(
    "/sessions/{session_id}/preset",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def set_session_preset(
    session_id: Annotated[str, Path(max_length=120)],
    body: PresetPut,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Set ``ae.preset`` and log the switch; a session already on it is left alone.

    Added 2026-10-24 so the web client's preset pick leaves a record (``preset_log``).
    A log failure never fails the change.
    """
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can change session {session_id}")
    try:
        await asyncio.to_thread(spawn_role.check_preset, user, body.preset)
    except spawn_role.UnknownPreset as exc:
        return _error(422, ErrorCode.INVALID_INPUT, str(exc))
    old = labels.label(conv.labels, labels.PRESET)
    if old == body.preset:
        return {"ok": True, "preset": body.preset}
    await _set_labels(session_id, {labels.PRESET: body.preset})
    await asyncio.to_thread(preset_log.append, session_id, old, body.preset, user)
    return {"ok": True, "preset": body.preset}


class VoicePost(BaseModel):
    """``POST /v1/ae/sessions/{id}/voice``: whether Voice mode is on for the chat."""

    model_config = ConfigDict(extra="forbid")

    on: bool


@router.post(
    "/sessions/{session_id}/voice",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def set_session_voice(
    session_id: Annotated[str, Path(max_length=120)],
    body: VoicePost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Write ``ae.voice`` ("on" or "") so the voice policy adds the spoken-style line."""
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can change session {session_id}")
    await _set_labels(session_id, {labels.VOICE: "on" if body.on else ""})
    return {"ok": True, "on": body.on}


class ReviewerReport(BaseModel):
    """One reviewer in a ``ReviewReportPost``."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["claude", "codex", "native"]
    session_id: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=200)
    findings: int = Field(default=0, ge=0, le=10000)
    findings_fixed: int = Field(default=0, ge=0, le=10000)

    @model_validator(mode="after")
    def _native_has_no_session(self) -> ReviewerReport:
        if self.kind == "native" and self.session_id is not None:
            raise ValueError(
                "a native subagent has no session: drop session_id (or use kind claude or "
                "codex for a child session)"
            )
        return self


class ReviewReportPost(BaseModel):
    """``POST /v1/ae/sessions/{id}/review-report``: what a lead's final review found."""

    model_config = ConfigDict(extra="forbid")

    reviewers_run: int = Field(ge=0, le=20)
    findings_returned: int = Field(ge=0, le=10000)
    findings_fixed: int = Field(ge=0, le=10000)
    call_id: str | None = Field(default=None, min_length=1, max_length=100)
    # The pull request and head commit this review covered (2026-12-03): what an Away merge is
    # checked against (``master_mode.check_merge``).
    pr: str | None = Field(default=None, max_length=300)
    head_sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    # The reviewer sessions that ran (2026-12-03). The server checks each one itself; only the
    # ones that pass count toward an Away merge, never ``reviewers_run``.
    reviewer_sessions: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(
        default=None, max_length=20
    )
    # Per reviewer (2026-12-11): what each reviewer found and fixed, so the run log can compare
    # tokens per fixed finding by reviewer kind. A named session supplies its own tokens.
    reviewers: list[ReviewerReport] | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def _reviewer_sessions_distinct(self) -> ReviewReportPost:
        ids = [r.session_id for r in self.reviewers or [] if r.session_id]
        if len(ids) != len(set(ids)):
            raise ValueError("reviewers names the same session_id twice: list each session once")
        return self

    # Reviewer persona ids this round ran (2026-11-06): labels the round in the run log.
    personas: list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]] | None = Field(
        default=None, max_length=20
    )


async def _reviewer_conv(owner: str | None, lead_id: str, sid: str) -> Any | None:
    """The session *sid* when it passes :func:`master_mode.reviewer_ok` for *lead_id* (the same
    recorded *owner*, labelled reviewer, a family child of the lead), else ``None``."""
    conv = await _conversation(sid)
    sid_owner = await asyncio.to_thread(_owner_identity.owner, sid) if conv else None
    owned = owner is not None and sid_owner is not None and sid_owner == owner
    held = conv.labels if conv is not None else None
    if master_mode.reviewer_ok(
        conv, lead_id, owned, labels.label(held, labels.ROLE), labels.orch_parent(held)
    ):
        return conv
    return None


async def _reviewer_details(
    owner: str | None, lead_id: str, reviewers: list[ReviewerReport]
) -> list[dict[str, Any]]:
    """:func:`preset_runs.reviewer_entry` per reviewer; a named session is used only when it is
    one of the lead's own reviewer children (:func:`_reviewer_conv`), else its tokens read
    ``unknown`` (a lead cannot name another session to read its usage)."""
    out: list[dict[str, Any]] = []
    for item in reviewers:
        conv = await _reviewer_conv(owner, lead_id, item.session_id) if item.session_id else None
        out.append(preset_runs.reviewer_entry(item.model_dump(), conv))
    return out


async def _checked_reviewers(
    owner: str | None, lead_id: str, session_ids: list[str]
) -> list[dict[str, object]]:
    """The named reviewer sessions that pass the server's own check, with their creation time
    (:func:`master_mode.reviewer_ok`: the same recorded *owner* as the lead, not merely shared
    with the caller, labelled reviewer and a family child of the lead; the head commit's time
    is checked at merge)."""
    out: list[dict[str, object]] = []
    for sid in dict.fromkeys(session_ids):
        conv = await _reviewer_conv(owner, lead_id, sid)
        if conv is not None:
            out.append({"id": sid, "created_at": preset_runs._time(conv, "created_at")})
    return out


@router.post(
    "/sessions/{session_id}/review-report",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_review_report(
    session_id: Annotated[str, Path(max_length=120)],
    body: ReviewReportPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Store the lead's review report until its run line is written (``preset_runs``).

    Added 2026-10-24 (the ``report_review`` tool). The caller must own the session. A family
    child reports on behalf of the lead that started it (``ae.orch``, followed up to five hops).
    Calls in one run add up, except a repeated ``call_id`` (2026-10-25). Answers the running
    totals.
    """
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(
            403, ErrorCode.FORBIDDEN, f"only the owner can report on session {session_id}"
        )
    lead_id = session_id
    for _ in range(5):
        parent = labels.orch_parent(conv.labels)
        if parent is None:
            break
        parent_conv = await _conversation(parent)
        if parent_conv is None:
            break
        lead_id, conv = parent, parent_conv
    if lead_id != session_id and not await _may_write_session(user, lead_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can report on session {lead_id}")
    # The setting that counts is the lead's owner's, not the caller's (an admin may be calling).
    owner = await asyncio.to_thread(_owner_identity.owner, lead_id) or user
    insights_on = await asyncio.to_thread(preset_runs.insights_enabled, owner)
    lead_status = "archived" if getattr(conv, "archived", False) else labels.status_of(conv.labels)
    lead_owner = await asyncio.to_thread(_owner_identity.owner, lead_id)
    # Only read the reviewers' usage when the round will be kept (insights on).
    reviewer_detail = (
        await _reviewer_details(lead_owner, lead_id, body.reviewers or []) if insights_on else []
    )
    result = await asyncio.to_thread(
        functools.partial(
            preset_runs.record_review,
            preset_runs.shared_state(),
            lead_id,
            body.reviewers_run,
            body.findings_returned,
            body.findings_fixed,
            call_id=body.call_id,
            personas=body.personas,
            pr=master_mode.canonical_pr(body.pr),
            head_sha=body.head_sha,
            reviewers=reviewer_detail,
            insights_on=insights_on,
            lead_now=(lead_status, preset_runs._time(conv, "updated_at")),
        )
    )
    pr_url = master_mode.canonical_pr(body.pr)
    if pr_url is not None and body.head_sha and not master_chat.is_master(lead_id):
        checked = await _checked_reviewers(lead_owner, lead_id, body.reviewer_sessions or [])
        kept = await asyncio.to_thread(
            master_chat.store().add_review,
            _master_key(owner),
            pr_url,
            body.head_sha,
            checked,
            lead_id,
        )
        result = {**result, "reviewers_counted": kept}
    elif pr_url is not None and body.head_sha:
        # A review the master chat reports for itself never backs its own Away merge.
        result = {**result, "reviewers_counted": 0}
    return {"ok": True, "session_id": lead_id, **result}


#: Read-time facts per session (children, helpers, cached PR cards, new messages), so a
#: page polling the progress view does not walk the store on every read. A POST drops it.
PROGRESS_FACTS_TTL_S = 5.0
_progress_facts = SwrCache[str, progress.Facts]("progress facts", PROGRESS_FACTS_TTL_S)
#: Learned checkpoint sizes, one table of minutes per kind for each viewing user.
_PROGRESS_SIZE_OWNERS = 100  # users whose learned table is held at once
_progress_sizes = SwrCache[str, dict[str, int]]("progress sizes", progress.LEARNED_TTL_S)


async def _learned_sizes(user: str | None) -> dict[str, int]:
    """:func:`progress.learned_sizes` for *user*, held per user. A failed load is held as
    the empty table (the seeds) too, so open chats' polls do not retry the log read."""
    state = progress.shared_state()
    owner = user or RESERVED_USER_LOCAL

    async def load() -> dict[str, int]:
        try:
            return await asyncio.to_thread(progress.learned_sizes, state, time.time(), owner)
        except Exception:  # noqa: BLE001 (a view on seed sizes beats no view)
            _logger.warning("progress: could not learn sizes", exc_info=True)
            return {}

    held = _progress_sizes.held_keys()
    if owner not in held and len(held) >= _PROGRESS_SIZE_OWNERS:
        _progress_sizes.forget(held[0])
    return await _progress_sizes.get(owner, load)


def _progress_family(session_id: str, user: str | None) -> Callable[[], list[Any]]:
    """The rows a lead's family children are found in: its owner's top-level sessions.

    No label query exists, so this lists up to ``sessions.MAX_ROWS`` rows (five store pages)
    inside the cached gather. ``sessions.list_top_level`` stops at its 500 newest rows, so a
    family child older than that is not found. A single-user runtime lists every row; a
    multi-user one only the owner's, so a stranger's ``ae.orch`` label cannot add a row.
    """

    def rows() -> list[Any]:
        if _acl_user(user) is None:
            return sessions.list_top_level(include_archived=True)
        owner = _owner_identity.owner(session_id)
        if not owner:
            return []
        return sessions.list_top_level(owned_by=owner, include_archived=True)

    return rows


def _gather_progress(
    session_id: str, user: str | None, since: float | None, *, answers: bool = False
) -> progress.Facts:
    return progress.gather_facts(
        get_conversation_store(),
        session_id,
        since=since,
        family_rows=_progress_family(session_id, user),
        answers=answers,
    )


async def _progress_owner(user: str | None, session_id: str) -> str | None:
    """The session's owner, whose learning pool its record's runs join; ``None`` when it
    cannot be told (never the caller instead, who may be an admin)."""
    if _acl_user(user) is None:
        return RESERVED_USER_LOCAL
    return await asyncio.to_thread(_owner_identity.owner, session_id)


async def _live_facts(
    facts: progress.Facts,
    session_id: str,
    user: str | None,
    record: Mapping[str, Any] | None = None,
    written: Iterable[str] = (),
) -> progress.Facts:
    """*facts* with what is read on every view and write, never held with them: the learned
    sizes, the chat's open questions, so a card just filed or a pop-up just closed counts at
    once, and the merge waits the owner can press (``questions.merges``, 2026-12-12), has
    said yes to at the head (``questions.merging``, 2026-12-14) or has no reason to press yet
    (``questions.getting_ready``, 2026-12-22). *record* is the stored
    progress record the caller already read; *written* are the owners of open ``pr:`` wait
    steps in a write's own body, which the record does not hold yet."""
    questions = await asyncio.to_thread(progress.open_questions, session_id)
    if questions is not None:
        merges, merging, ready_later = await _owner_merges(session_id, record, written)
        # A look card whose yes is in is as answered as a queued one: its step is on no one. So
        # is one the owner cannot act on yet, which also stops holding its merge step on them.
        none = (frozenset[str](), frozenset[str]())
        acted, resting = await _quiet_look_cards(session_id) if questions.cards else none
        questions = replace(
            questions,
            merges=merges,
            merging=merging,
            getting_ready=ready_later,
            queued=questions.queued | acted | resting,
            resting=resting,
        )
    return replace(facts, sizes=await _learned_sizes(user), questions=questions)


async def _owner_merges(
    session_id: str, record: Mapping[str, Any] | None, written: Iterable[str]
) -> tuple[frozenset[str] | None, frozenset[str], frozenset[str]]:
    """``(merges, merging, getting_ready)``: the ``owner/repo#n`` names of the chat's open
    ``pr:`` wait steps that pass :func:`_merge_on_owner`, each in one of the three. *merging*
    has the owner's Merge for me yes in at the pull request's current head
    (:func:`_yes_at_head`, 2026-12-14) and merges on its own; *getting_ready* cannot merge yet
    (:func:`_getting_ready`, 2026-12-22); *merges* is the owner's to press.
    ``(None, frozenset(), frozenset())`` when that cannot be read (any failure), so every
    reachable merge wait counts as before. Only open
    waits of *record* and *written* are read, the chat's Git mode once, and nothing at all
    when there are none."""
    named = {
        str(cp.get("owner"))[3:]
        for cp in (record or {}).get("checkpoints", [])
        if cp.get("kind") == "wait"
        and cp.get("state") not in progress.SETTLED
        and str(cp.get("owner") or "").startswith("pr:")
    }
    named |= {o[3:] for o in written if o.startswith("pr:")}
    if not named:
        return frozenset(), frozenset(), frozenset()
    try:
        lead_id = (await _git_mode_of(session_id)).lead_id
        chats = {session_id, lead_id}
        merges: set[str] = set()
        merging: set[str] = set()
        getting_ready: set[str] = set()
        for name in named:
            url = await _merge_on_owner(name, chats)
            if url is None:
                continue
            if await _yes_at_head(name, url):
                merging.add(name)
            elif await _getting_ready(name, session_id, lead_id):
                getting_ready.add(name)
            else:
                merges.add(name)
        return frozenset(merges), frozenset(merging), frozenset(getting_ready)
    except Exception:  # noqa: BLE001 (any failure counts every merge wait, as before)
        _logger.warning("progress: could not read the Git mode for merge waits", exc_info=True)
        return None, frozenset(), frozenset()


def _same_head(one: object, other: object) -> bool:
    """Whether two head SHAs name the same commit: both known, compared ignoring case."""
    return (
        isinstance(one, str)
        and isinstance(other, str)
        and bool(one)
        and one.lower() == other.lower()
    )


async def _yes_at_head(named: str, url: str) -> bool:
    """Whether the owner's stored Merge for me yes on *url* (the canonical pull request of
    *named*, ``owner/repo#n``) names the pull request's current head (2026-12-14). An unknown
    head, a yes a later push left behind, or a pull request that is not open or is a draft is
    ``False``: the merge wait stays on the owner. Failing checks or a conflict stay merging;
    the chat fixes those, and its push voids the yes. The held card is up to a minute old. A
    press held through GitHub's limit (:mod:`.kept_press`) counts the same: the owner acted.

    :raises git_mode.StoreError: The Git mode store cannot be read.
    """
    yes = await asyncio.to_thread(git_mode.yes_of, git_mode.shared_state(), url)
    kept = await asyncio.to_thread(kept_press.row_of, kept_press.shared_state(), url)
    if yes is None and kept is None:
        return False
    match = _PR_STEP_OWNER.fullmatch(named.strip())
    if match is None:
        return False
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return False
    card = prs.held_card(settings, match.group(1).lower(), int(match.group(2))) or {}
    if not card and kept_press.held_at(kept, None):
        return True
    if card.get("state") != "open" or card.get("draft") is not False:
        return False
    head = card.get("head_sha")
    return kept_press.held_at(kept, head) or (
        yes is not None and _same_head(yes.get("head"), head)
    )


async def _getting_ready(named: str, session_id: str, lead_id: str) -> bool:
    """Whether the merge wait of *session_id* on *named* (``owner/repo#n``, no yes at its head)
    cannot merge on a press yet (:func:`look_merge.step_waits`, 2026-12-24), so it is on no
    one. It is the owner's again once nothing has run for a while in the chat or its lead
    (:func:`look_merge.stalled`, the look cards' own rule), so a stuck merge never hides. The
    held card is up to a minute old."""
    match = _PR_STEP_OWNER.fullmatch(named.strip())
    settings = github.GitHubSettings.from_env()
    if match is None or not settings.configured:
        return False
    repo, number = match.group(1).lower(), int(match.group(2))
    pull = prs.step_card(settings, repo, number)
    head = (pull or {}).get("head_sha")
    # By head: a push starts a new wait, whatever the last commit's did.
    spell = f"prstep:{session_id}:{repo}#{number}:{head}"
    if not look_merge.step_waits(
        f"{repo}#{number}", pull, lambda: prs.review_awaited(settings, repo, number, head)
    ):
        look_merge.forget(spell)
        return False
    busy = await _family_busy(session_id, lead_id)
    return not look_merge.stalled(spell, look_merge.as_waited(pull), busy)


async def _family_busy(session_id: str, lead_id: str) -> bool:
    """Whether the chat or its lead is at work now."""
    chats = [await _conversation(chat) for chat in {session_id, lead_id}]
    return any(progress._busy(chat) for chat in chats if chat is not None)


async def _progress_view(
    session_id: str, user: str | None, *, now: float | None = None
) -> dict[str, Any]:
    """The view. With *now*, the facts are gathered fresh (never the held ones) and the view
    is as of *now*, which the caller took before reading anything. The fresh facts are stored
    in the held ones, so a read right after agrees with the answer."""
    state = progress.shared_state()
    record = await asyncio.to_thread(progress.read_record, state, session_id)
    since = record.get("first_write_at") if record else None
    facts = await _progress_facts.get(
        session_id,
        lambda: asyncio.to_thread(_gather_progress, session_id, user, since),
        fresh=now is not None,  # a fresh gather also refreshes the held facts
    )
    facts = await _live_facts(facts, session_id, user, record)
    now = time.time() if now is None else now
    record = await asyncio.to_thread(progress.note_busy, state, session_id, record, facts, now)
    try:  # retry a freeze that failed when its card was answered; never fail the read
        if await asyncio.to_thread(
            progress.freeze_settled_steps, state, session_id, record, facts
        ):
            record = await asyncio.to_thread(progress.read_record, state, session_id)
    except Exception:  # noqa: BLE001 (the read still ticks the step from the settled card)
        _logger.warning("progress: could not freeze steps of %s", session_id, exc_info=True)
    return progress.reconcile(record, facts, now)


@router.post(
    "/sessions/{session_id}/progress",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_progress(
    session_id: Annotated[str, Path(max_length=120)],
    body: progress.ProgressPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Replace the session's progress record (``set_progress``) and answer the view.

    Added 2026-11-30. The caller must own the session. Asks and checkpoints are replaced in
    full, replies are merged, and the server stamps every time.
    """
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(
            403, ErrorCode.FORBIDDEN, f"only the owner can set progress on session {session_id}"
        )
    now = time.time()
    _progress_facts.forget(session_id)
    state = progress.shared_state()
    record = await asyncio.to_thread(progress.read_record, state, session_id)
    since = record.get("first_write_at") if record else now
    facts = await asyncio.to_thread(_gather_progress, session_id, user, since, answers=True)
    facts = await _live_facts(
        facts,
        session_id,
        user,
        record,
        (
            c.owner
            for c in body.checkpoints
            if c.kind == "wait" and c.state not in progress.SETTLED
        ),
    )
    try:
        written = await asyncio.to_thread(
            progress.write_record,
            state,
            session_id,
            body,
            facts,
            now,
            await _progress_owner(user, session_id),
        )
    except progress.RecordInvalid as exc:
        return _error(422, ErrorCode.INVALID_INPUT, str(exc))
    finally:
        # A GET during the gather may have re-filled the cache from the old record.
        _progress_facts.forget(session_id)
    view = progress.reconcile(written, facts, now)
    if written.get("ask_for"):
        view["question_note"] = progress.question_note(written["ask_for"])
    for key in ("auto_placed", "pr_note", "chain_note"):
        if written.get(key):
            view[key] = written[key]
    return view


@router.get("/sessions/{session_id}/progress", response_model=None)
async def get_progress(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The session's progress view (``get_progress``): the record ticked from read-time facts.

    ``counts.on_you`` (and ``on_you_now``) is this chat's count in the waiting list, the one
    count rule (round 4 S1.7, 2026-12-11): what the page shows and what the agent reads are the
    same number. ``waiting`` is what is left of the open steps after it and the running ones.

    Added 2026-11-30. Without a record, rows come from the session's todos, child sessions and
    helpers. Owner only, answered 404 otherwise: the view names every child session's title,
    status and counts with no per-child check, and its readers are the owner's page and the
    lead agent.
    """
    conv = await _conversation(session_id)
    if conv is None or not await _may_write_session(user, session_id):
        return _not_found(f"no session {session_id}")
    view = await _progress_view(session_id, user)
    try:
        got = await owner_counts(request, user)
    except Exception:  # noqa: BLE001 (the view still reads, by its own step count)
        _logger.warning("progress: could not read the list counts", exc_info=True)
        return view
    counts = view.get("counts")
    if got["degraded"]:
        # A source of the list failed: its number may be short. Keep the step-based count and
        # say so, never read a short list as nothing waiting (round 1 review, item 2).
        view["counts_degraded"] = got["degraded"]
    elif isinstance(counts, dict):
        on_you = got["counts_by_session"].get(conv.id, 0)
        # ``waiting`` stays the steps' own: open steps neither on you nor running. The list's
        # on_you also holds pop-ups and cards that are no step (item 3).
        counts.update(on_you=on_you, on_you_now=on_you)
    return view


@router.post(
    "/sessions/{session_id}/progress/seen",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the caller is the signed-in user
)
async def post_progress_seen(
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The caller opened the progress timeline: stamp it and answer what changed since the
    last time (``{seen_at, since}``, see :func:`progress.mark_seen`).

    Added 2026-12-08. Owner only, answered 404 otherwise, like the GET. The stamp is per
    user and lives in its own map in the state file, so a session with no record gets no
    record from it. The page calls this once when the timeline opens, so a poll never clears
    what the page is still drawing.
    """
    conv = await _conversation(session_id)
    if conv is None or not await _may_write_session(user, session_id):
        return _not_found(f"no session {session_id}")
    # Taken before any read: a write or a finish after it is reported again next time, never lost.
    now = time.time()
    state = progress.shared_state()
    record = await asyncio.to_thread(progress.read_record, state, session_id)
    view = await _progress_view(session_id, user, now=now) if record else None
    return await asyncio.to_thread(
        progress.mark_seen, state, session_id, user or RESERVED_USER_LOCAL, view, record, now
    )


# ── question cards (2026-12-09) ────────────────────────────────────────

CARD_KIND_ORDER = ("decide", "vote", "task", "run", "look")
CARD_COUNT_KINDS = waiting.COUNTED_KINDS


class _CardLocks:
    """One ``asyncio.Lock`` per card id, held through an answer's post and settle, so two taps
    on one card post one message. A lock is forgotten once nobody holds or waits for it."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @contextlib.asynccontextmanager
    async def hold(self, card_id: str) -> AsyncIterator[None]:
        lock, users = self._locks.get(card_id) or (asyncio.Lock(), 0)
        self._locks[card_id] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self._locks[card_id]
            if users <= 1:
                del self._locks[card_id]
            else:
                self._locks[card_id] = (lock, users - 1)

    def __len__(self) -> int:
        return len(self._locks)


_card_locks = _CardLocks()


class LookPull(BaseModel):
    """The pull request a look card's approval is bound to: checked as GitHub's head at filing."""

    model_config = ConfigDict(extra="forbid")

    repo: str = Field(max_length=200)
    number: StrictInt = Field(ge=1)
    sha: str = Field(max_length=64)


class CardPost(BaseModel):
    """``POST /sessions/{id}/cards`` (``ask_later``): the shape is checked by :mod:`cards`."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(max_length=20)
    question: str = Field(max_length=2000)
    choices: list[str] | None = Field(default=None, max_length=20)
    pictures: list[str] | None = Field(default=None, max_length=20)
    message_id: str | None = Field(default=None, max_length=300)
    choice_details: list[str] | None = Field(default=None, max_length=20)
    more: str | None = Field(default=None, max_length=20_000)
    page: str | None = Field(default=None, max_length=2000)
    tag: str | None = Field(default=None, max_length=200)
    # Strict: ``true`` and ``"1"`` must not quietly become the second choice.
    recommended: StrictInt | None = None
    # Strict as well: ``"true"`` must not quietly turn on checkboxes.
    multi_select: StrictBool | None = None
    choice_pictures: list[str] | None = Field(default=None, max_length=20)
    supersedes: list[Annotated[str, Field(max_length=64)]] | None = Field(
        default=None, max_length=cards.MAX_SUPERSEDES
    )
    # A look card's Approve, bound to this pull request at this head (2026-12-11).
    pr: LookPull | None = None
    # The open user step of this chat this card is the question for (2026-12-11): the step then
    # ticks done when the card settles. Never guessed by the server.
    step_id: str | None = Field(default=None, max_length=120)


class CardRestore(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CardAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(max_length=20_000)
    # ``client``: settle only and hand the line back, for the page to send through its queue.
    # ``queue`` (round 4, 2026-12-11): record the answer now and post it with the chat's other
    # queued acts as one message when the chat is idle; Undo while it is queued.
    deliver: Literal["client", "queue"] | None = None


class CardExplain(BaseModel):
    model_config = ConfigDict(extra="forbid")


DismissReason = Literal["already_done", "not_needed", "wrong_ask"]


class CardDismiss(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: DismissReason
    deliver: Literal["queue"] | None = None


class StepDismiss(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=120)
    step_id: str = Field(min_length=1, max_length=120)
    reason: DismissReason
    # ``done``: the owner finished the step. It stays done through the agent's next
    # ``set_progress`` (the tombstone), where a plain dismissal stays dropped (2026-12-11).
    as_: Literal["done", "dropped"] = Field(default="dropped", alias="as")
    deliver: Literal["queue"] | None = None


def _card_url(session_id: str, message_id: str | None) -> str:
    url = f"/c/{quote(session_id, safe='')}"
    return f"{url}?message={quote(message_id, safe='')}" if message_id else url


async def _card_session(
    user: str | None, session_id: str, held: dict[str, Any]
) -> Conversation | None:
    """The session a card or step belongs to when the caller may answer in it (the write
    check, as the answer route uses) and it takes new messages (not archived, not parked);
    ``None`` otherwise. Held per call in *held*."""
    if session_id not in held:
        conv = await _conversation(session_id)
        ok = (
            conv is not None
            and not conv.archived
            and (conv.labels or {}).get(labels.STATUS) != labels.PARKED
            and await _may_write_session(user, session_id)
        )
        held[session_id] = conv if ok else None
    return held[session_id]


async def _merge_items(request: Request, user: str | None) -> list[dict[str, Any]]:
    """Open pull requests ready to merge (not draft, CI passing), as the your-move pulls read
    them. Admins only, like ``/your-move``: the read uses the server's own GitHub token."""
    who = _acl_user(user)

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    # No guard here: the caller treats a raise as "this source is down" and says so in
    # ``degraded``, rather than showing no merges as if there were none.
    if await shared_accounts_routes.admin_state(request, user) is not True:
        return []
    try:
        part = await your_move.pulls_source()
        if part.get("ok"):
            part = await your_move.with_tracked(part, fetch, who)
    except Exception as exc:
        raise _SourceDown("merges") from exc
    if not part.get("ok"):
        raise _SourceDown("merges")
    items: list[dict[str, Any]] = []
    for pull in part.get("items") or []:
        if pull.get("draft") or pull.get("ci") != "passing" or not pull.get("url"):
            continue
        try:
            asked = datetime.fromisoformat(str(pull.get("updated_at")).replace("Z", "+00:00"))
            asked_at = asked.timestamp()
        except ValueError:
            asked_at = 0.0
        items.append(
            {
                "id": f"merge:{pull.get('repo')}#{pull.get('number')}",
                "kind": "merge",
                "text": str(pull.get("title") or ""),
                "choices": [],
                "pictures": [],
                "session_id": None,
                "session_title": None,
                "asked_at": asked_at,
                "url": pull["url"],
            }
        )
    return sorted(items, key=lambda i: i["asked_at"], reverse=True)


#: A last-error code as upstream writes them (``transient_upstream_error``).
_ERROR_CODE_SHAPE = re.compile(r"[a-z0-9_]{1,64}")


async def _stopped_items(user: str | None) -> list[dict[str, Any]]:
    who = _acl_user(user)

    def read() -> list[Conversation]:
        # One thread job: the listing and the dismissal store, never a file read on the loop.
        return your_move.stopped_conversations(sessions.list_top_level(owned_by=who))

    found = await asyncio.to_thread(read)
    items: list[dict[str, Any]] = []
    for conv in found[: your_move.STOPPED_ITEMS]:
        title = question_shape.clean_title(sessions.display_title(conv))
        # The code and its fixed phrase let the row draw the cause and pick Retry; the error's
        # own message text stays withheld, as your_move says. `text` stays for older pages.
        code = your_move.stopped_code(conv)
        reason = your_move.reason_for_code(code)
        if not _ERROR_CODE_SHAPE.fullmatch(code):
            code = ""  # a label is free text: only a plain code reaches the page
        items.append(
            {
                "id": f"stopped:{conv.id}",
                "kind": "stopped",
                "text": f"{title}: {reason}",
                "code": code,
                "reason": reason,
                "choices": [],
                "pictures": [],
                "session_id": conv.id,
                "session_title": title,
                "asked_at": preset_runs._time(conv, "updated_at"),
                "url": _card_url(conv.id, None),
            }
        )
    return items


def _takes_a_fix(conv: Conversation) -> bool:
    """A chat Fix conflicts may wake: not closed, not shelved, not a review or helper chat."""
    held = conv.labels or {}
    return (
        not conv.archived
        and labels.status_of(held) not in (labels.REFERENCE, labels.PARKED)
        and labels.label(held, labels.ROLE) not in merge_watch.FINISHED_ROLES
    )


def _chat_busy(conv: Conversation) -> bool:
    """Whether a chat is on something now: running, waiting on a pop-up, or labelled working."""
    return conv.live_status in ("running", "waiting") or (
        labels.status_of(conv.labels) == labels.WORKING
    )


async def _conflict_items(user: str | None, held: dict[str, Any]) -> list[dict[str, Any]]:
    """Conflicting pull requests of chats the caller may answer in, from the first moment, so
    every surface can offer Fix conflicts (2026-12-23). One whose chat is busy, or that is still
    inside the grace, is ``with_chat``: listed and never counted as the owner's."""
    watcher = merge_watch.current
    if watcher is None:
        return []
    now = watcher._clock()
    due = [(key, entry) for key, entry in list(watcher.conflicts.items()) if entry.get("conflict")]
    if not due:
        return []
    authors = await watcher.own_authors()
    items: list[dict[str, Any]] = []
    for key, entry in due:
        record = watcher.records.get(key)
        for session_id in record.sessions if record is not None else []:
            conv = await _card_session(user, session_id, held)
            if conv is None or not _takes_a_fix(conv):
                continue
            fixing = pr_conflicts.fixing(entry, now)
            item = {
                "id": f"conflict:{key}",
                "kind": "conflict",
                "text": f"PR #{record.number} ({record.repo}) conflicts with "
                f"{entry.get('base') or 'its base'}: {record.title or ''}".rstrip(": "),
                "choices": [],
                "pictures": [],
                "session_id": conv.id,
                "session_title": question_shape.clean_title(sessions.display_title(conv)),
                "asked_at": entry.get("since"),
                "url": record.url,
                "can_fix": pr_conflicts.ours(entry, authors),
                "fix_sent_at": entry.get("sent_at")
                if entry.get("sent_head") == entry.get("head")
                else None,
            }
            if fixing:
                # Sent and not yet past FIX_WAIT_S at this head: shown as the chat's, never
                # counted as the owner's (2026-12-17).
                sent_to = str(entry.get("sent_to") or "") or None
                target = await _card_session(user, sent_to, held) if sent_to else None
                # A chat the caller may not open is named by nothing: no id, title or state.
                seen = target is not None
                item["fixing"] = True
                item["fix_sent_to"] = sent_to if seen else None
                item["fix_sent_to_title"] = (
                    question_shape.clean_title(sessions.display_title(target)) if seen else None
                )
                item["fix_chat_busy"] = _chat_busy(target) if seen else None
            elif _chat_busy(conv) or now - (entry.get("since") or now) < pr_conflicts.GRACE_S:
                item["with_chat"] = True
            items.append(item)
            break  # one row per pull request
    return sorted(items, key=lambda i: i["asked_at"])


async def _prompt_items(user: str | None, held: dict[str, Any]) -> list[dict[str, Any]]:
    """Live pop-ups from the in-memory elicitation index (Claude-native hooks, AskUserQuestion
    and Codex approvals alike), one item per ``elicitation_id``, under the chat that owns it.
    The persisted pending count is never read: it lags the index (the larger of the two after
    a restart). A pop-up whose chat the caller may not answer in is left out."""
    try:
        found = waiting.popups(
            pending_elicitations.pending_session_ids(), pending_elicitations.snapshot_for
        )
    except Exception as exc:
        raise _SourceDown("prompts") from exc
    items: list[dict[str, Any]] = []
    for popup in found:
        conv = None
        # The named owner first; a target the caller may not see falls back to the streams that
        # carried the pop-up, so it is not lost.
        for named in (popup["owner"], *sorted(popup["streams"])):
            bare = named.removeprefix("conv_")
            for spelling in dict.fromkeys((named, bare, f"conv_{bare}")):
                conv = await _card_session(user, spelling, held)
                if conv is not None:
                    break
            if conv is not None:
                break
        if conv is None:
            continue
        title = question_shape.clean_title(sessions.display_title(conv))
        item = waiting.prompt_item(popup, conv, title, _card_url(conv.id, None))
        # Every chat that carried the pop-up is explained by it, so none lists as stuck.
        item["_streams"] = sorted(popup["streams"])
        items.append(item)
    return sorted(items, key=lambda i: i["asked_at"], reverse=True)


def _bare_id(session_id: str) -> str:
    return session_id.removeprefix("conv_")


#: How long one user's walk of every chat is reused (every open page polls the list every 5 s,
#: and a 304 still read the whole list first). Only a complete walk is kept, never a failure.
STUCK_ROWS_TTL_S = 5.0
#: user key -> (monotonic time of the walk, rows)
_stuck_cache: dict[str | None, tuple[float, list[Conversation]]] = {}


async def _stuck_rows(user: str | None) -> list[Conversation]:
    """Every open top-level chat the user owns, paged to the end (not the newest 500: the box
    has over 1,100 chats and an older waiting one must still show). Past the hard cap the
    source is reported down in ``degraded`` rather than cut silently. The walk is reused for
    :data:`STUCK_ROWS_TTL_S` per user; a failed or cut-short walk is not kept."""
    who = _acl_user(user)
    now = time.monotonic()
    for key in [k for k, (at, _rows) in _stuck_cache.items() if now - at >= STUCK_ROWS_TTL_S]:
        del _stuck_cache[key]  # an expired walk is never read again; do not keep its rows
    held = _stuck_cache.get(who)
    if held is not None:
        return held[1]
    rows, truncated = await asyncio.to_thread(lambda: sessions.list_every_top_level(owned_by=who))
    if truncated:
        _stuck_cache.pop(who, None)
        raise _SourceDown("stuck")
    _stuck_cache[who] = (time.monotonic(), rows)
    return rows


async def _stuck_items(
    user: str | None, held: dict[str, Any], prompted: set[str]
) -> list[dict[str, Any]]:
    """Chats whose status says they wait on input while the index holds no pop-up for them (the
    after-restart case: the parked prompt died with the old process). Open chat only."""
    items: list[dict[str, Any]] = []
    for row in await _stuck_rows(user):
        if row.live_status != "waiting" or row.id in prompted or _bare_id(row.id) in prompted:
            continue
        conv = await _card_session(user, row.id, held)
        if conv is None:
            continue
        title = question_shape.clean_title(sessions.display_title(conv))
        items.append(
            {
                "id": f"stuck:{conv.id}",
                "kind": "stuck",
                "text": f"{title} waits for your input but its pop-up is gone; open the chat",
                "choices": [],
                "pictures": [],
                "session_id": conv.id,
                "session_title": title,
                "asked_at": preset_runs._time(conv, "updated_at"),
                "url": _card_url(conv.id, None),
            }
        )
    return items


async def _family_roots(user: str | None, ids: Iterable[str]) -> dict[str, str]:
    """``{chat id: root of its family}``, by the families resolver (not the ``ae.orch`` label an
    agent can write); a chat it cannot place is its own root."""
    ids = list(dict.fromkeys(ids))
    roots = {sid: sid for sid in ids}
    try:
        convs = [c for c in [await _conversation(sid) for sid in ids] if c is not None]
        who = _acl_user(user)
        permissions = None if who is None else _permission_store()

        def place() -> dict[str, str]:
            # The resolver reads parents and owners from the store; keep it off the event loop.
            resolver = families.Resolver(convs, get_conversation_store(), who, permissions)
            return {conv.id: resolver.lead_of(conv).lead for conv in convs}

        roots.update(await asyncio.to_thread(place))
    except Exception:  # noqa: BLE001 (counts by family fall back to one family per chat)
        _logger.warning("cards: could not place the chats in their families", exc_info=True)
    return roots


class _SourceDown(Exception):
    """One source of the waiting list could not be read; its name goes in ``degraded``."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def _card_item(card: dict[str, Any], conv: Conversation) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": card["id"],
        "kind": card["kind"],
        "text": card["text"],
        "choices": card["choices"],
        "choice_details": card.get("choice_details") or [],
        "more": card.get("more"),
        "page": card.get("page"),
        "tag": card.get("tag"),
        "explain_asked": card.get("explain_asked_at") is not None,
        "pictures": [{"path": p, "session_id": conv.id} for p in card["pictures"]],
        "recommended": card.get("recommended"),
        "multi_select": bool(card.get("multi_select")),
        "choice_pictures": [
            {"path": p, "session_id": conv.id} for p in card.get("choice_pictures") or []
        ],
        "session_id": conv.id,
        "session_title": question_shape.clean_title(sessions.display_title(conv)),
        "asked_at": card["asked_at"],
        "url": _card_url(conv.id, card.get("message_id")),
    }
    # A look card's Approve (2026-12-11): repo, number, head SHA and title as GitHub answered
    # when the card was filed, never only the agent's text.
    if card.get("merge_pr"):
        item["merge_pr"] = card["merge_pr"]
    return item


_FAILED = "\0failed"  # key in the per-call chat cache: chats that could not be read


async def _question_items(
    user: str | None, held: dict[str, Any], degraded: list[str]
) -> list[dict[str, Any]]:
    """Open cards the caller can answer, ``decide`` then ``task`` then ``look`` (any other
    kind last), newest first inside a kind. A chat that cannot be read is skipped alone and
    ``cards`` goes in *degraded*."""
    open_cards = await asyncio.to_thread(cards.open_cards, cards.shared_state())
    rank = {kind: i for i, kind in enumerate(CARD_KIND_ORDER)}
    open_cards.sort(key=lambda c: rank.get(c.get("kind"), len(rank)))  # stable: newest first
    items = []
    for card in open_cards:
        try:
            conv = await _card_session(user, card["session_id"], held)
        except Exception:  # noqa: BLE001 (one chat's failure must not hide the other chats)
            _logger.warning("cards: could not read chat %s", card["session_id"], exc_info=True)
            held[card["session_id"]] = None
            held.setdefault(_FAILED, set()).add(card["session_id"])
            if "cards" not in degraded:
                degraded.append("cards")
            continue
        if conv is not None:
            items.append(_card_item(card, conv) | await _look_merge_facts(card, conv))
    return items


async def _look_merge_facts(card: Mapping[str, Any], conv: Conversation) -> dict[str, Any]:
    """What a look card's merge adds to its item (:mod:`.look_merge`, 2026-12-16): ``merging``
    when the owner's yes is in (listed, never counted), ``merge_stalled`` when that yes has had
    nothing running for a while (counted again), ``getting_ready`` while the card has no button
    the owner can use (listed, never counted, 2026-12-23), and ``own_press``, the changed file
    the gate always sends to the owner. Empty for any other card, and when a source cannot be
    read: the card then counts, as before. Nothing here waits on GitHub."""
    bound = card.get("merge_pr")
    settings = github.GitHubSettings.from_env()
    if not isinstance(bound, Mapping) or not settings.configured:
        return {}
    repo, number, sha = bound["repo"], bound["number"], bound["sha"]
    facts: dict[str, Any] = {}
    try:
        # The head GitHub has now (the merge watcher feeds it every 10 s), so the card can say
        # commits arrived since its pictures before a press is refused (2026-12-17). Only a
        # fresh read counts; a cached card can be older than the push.
        live = prs.noted_head(repo, number)
        if live:
            facts["live_head"] = live
        url = _yes_url(*repo.split("/", 1), number)
        prs.needs_look(settings, repo, number, sha, git_mode.look_policy(repo))  # reads the files
        paths = prs.changed_paths(repo, number, sha)
        globs = look_merge.ask_globs(repo)
        if paths is not None and globs is not None:
            file = look_merge.own_press_file(globs, *paths)
            if file is not None:
                facts["own_press"] = file
        yes = await asyncio.to_thread(git_mode.yes_of, git_mode.shared_state(), url)
        kept = await asyncio.to_thread(kept_press.row_of, kept_press.shared_state(), url)
        waits = kept_press.held_at(kept, sha) and kept is not None and kept["covers_look"]
        if kept is not None and kept["ended"] is not None:
            facts["kept_ended"] = kept["ended"]
        if (yes is None and not waits) or "own_press" in facts:
            # Files not read yet may hold an own-press one: the card can wait a little for them.
            own = "own_press" in facts or (
                paths is None and look_merge.files_pending(card["id"], sha, globs)
            )
            return facts | await _look_waits_facts(settings, card, conv, own)
        look = await asyncio.to_thread(git_mode.approval_of, git_mode.shared_state(), url)
        # As _yes_at_head: a pull request that is not read yet stays on the owner.
        pull = prs.held_card(settings, repo, number) or {}
        ready = (waits and not pull) or (
            _same_head(pull.get("head_sha"), sha)
            and pull.get("state") == "open"
            and pull.get("draft") is False
        )
        if not ready or not (waits or look_merge.yes_covers(bound, yes, look)):
            return facts | await _look_waits_facts(settings, card, conv, False)
        lead_id = (await _git_mode_of(conv.id)).lead_id
        step = await _pr_step_facts(settings, f"{repo}#{number}", {conv.id, lead_id})
        if step is None:  # not on Ask me to merge: no yes is waited on
            return facts
        lead = conv if lead_id == conv.id else await _conversation(lead_id)
        busy = any(progress._busy(c) for c in (conv, lead) if c is not None)
        if waits:  # nothing can run before GitHub's limit resets, so it never counts as idle
            look_merge.forget(card["id"])
            facts |= {"merging": True, "pr": step}
        elif look_merge.stalled(card["id"], pull, busy):
            facts["merge_stalled"] = True
        else:  # the timeline's merging row draws from the same facts as a merge step's
            facts |= {"merging": True, "pr": step}
    except Exception:  # noqa: BLE001 (the card still lists, and counts)
        _logger.warning("cards: could not read the merge of card %s", card["id"], exc_info=True)
    return facts


async def _look_waits_facts(
    settings: github.GitHubSettings, card: Mapping[str, Any], conv: Conversation, own_press: bool
) -> dict[str, Any]:
    """``getting_ready`` and the pull request's facts for a look card the owner cannot act on yet
    (:func:`look_merge.look_waits`), else empty. Once nothing has run for a while in the chat or
    its lead it is empty too, so the card comes back and its own Merge says why it is off."""
    repo, number = card["merge_pr"]["repo"], card["merge_pr"]["number"]
    pull = prs.held_card(settings, repo, number)
    look_merge.forget(card["id"])  # the wait of a yes, which is not in
    # By head, as a merge step's: a push starts a new wait, whatever the last commit's did.
    spell = f"{card['id']}:{(pull or {}).get('head_sha')}"
    # A card with choices is a question the owner can answer now, whatever the checks say.
    if card.get("choices") or pull is None or not look_merge.look_waits(pull, own_press):
        look_merge.forget(spell)
        return {}
    lead_id = (await _git_mode_of(conv.id)).lead_id
    busy = await _family_busy(conv.id, lead_id)
    if look_merge.stalled(spell, look_merge.as_waited(pull), busy):
        return {}
    url = _yes_url(*repo.split("/", 1), number)
    facts = await _pull_facts(settings, url, repo.lower(), number)
    return {"getting_ready": True, "pr": facts | {"refused": look_merge.merge_refused(pull)}}


async def _quiet_look_cards(session_id: str) -> tuple[frozenset[str], frozenset[str]]:
    """``(merging, getting_ready)``: the ids of the chat's open look cards that are on no one
    (:func:`_look_merge_facts`), so a progress step on one follows the waiting list."""
    conv = await _conversation(session_id)
    if conv is None:
        return frozenset(), frozenset()
    mine = [
        card
        for card in await asyncio.to_thread(cards.open_cards, cards.shared_state())
        if card["session_id"] == session_id and card.get("merge_pr")
    ]
    facts = [(card["id"], await _look_merge_facts(card, conv)) for card in mine]
    merging = frozenset(card_id for card_id, fact in facts if fact.get("merging"))
    return merging, frozenset(card_id for card_id, fact in facts if fact.get("getting_ready"))


async def _step_items(
    user: str | None, held: dict[str, Any], degraded: list[str]
) -> list[dict[str, Any]]:
    """Steps a progress record holds for the caller, by the progress counts' own rule (a user
    step reachable now with a real question behind it), leaving out one whose ``card_id`` names
    an open card of its chat. A chat whose record cannot be read is skipped alone and ``steps``
    goes in *degraded*."""
    state = progress.shared_state()
    open_by_session: dict[str, set[str]] = {}
    try:
        state_cards = cards.shared_state()
        for chat in {
            c["session_id"] for c in await asyncio.to_thread(cards.open_cards, state_cards)
        }:
            open_by_session[chat] = await asyncio.to_thread(cards.covered_ids, state_cards, chat)
    except Exception:  # noqa: BLE001 (the counts then call every user step on you, so list them)
        _logger.warning("cards: could not read the open cards for the steps", exc_info=True)
    items: list[dict[str, Any]] = []
    for session_id in await asyncio.to_thread(progress.user_step_sessions, state):
        if session_id in held.get(_FAILED, ()):
            if "steps" not in degraded:
                degraded.append("steps")
            continue
        try:
            conv = await _card_session(user, session_id, held)
            if conv is None:
                continue
            view = await _progress_view(session_id, user)
        except Exception:  # noqa: BLE001 (one chat's failure must not hide the other chats)
            _logger.warning("cards: could not read progress of %s", session_id, exc_info=True)
            held[session_id] = None
            if "steps" not in degraded:
                degraded.append("steps")
            continue
        for step in progress.actionable_user_steps(view, open_by_session.get(session_id, ())):
            items.append(
                {
                    "id": f"step:{conv.id}:{step['id']}",
                    "step_id": step["id"],
                    "kind": "task",
                    "text": step["name"],
                    "choices": [],
                    "pictures": [],
                    "session_id": conv.id,
                    "session_title": question_shape.clean_title(sessions.display_title(conv)),
                    "asked_at": step["at"],
                    "url": _card_url(conv.id, None),
                }
            )
    items.extend(await _pr_step_items(user, held, degraded))
    return sorted(items, key=lambda i: i["asked_at"], reverse=True)


async def _pr_step_items(
    user: str | None, held: dict[str, Any], degraded: list[str]
) -> list[dict[str, Any]]:
    """Pull request merge waits (a ``pr:`` owned ``wait`` step) the owner can answer with Merge
    for me (2026-12-11): listed only when the store says the pull request merges on Ask and the
    step's chat, or its lead, tracks it or is in its floor. Each carries a ``pr`` object of
    facts the server read itself (the cached card, the store's yes and look approval, the
    ae-review record), never from the step's text; nothing here waits on GitHub."""
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return []
    items: list[dict[str, Any]] = []
    try:
        sessions_ = await asyncio.to_thread(progress.pr_step_sessions, progress.shared_state())
    except Exception:  # noqa: BLE001 (the other items still list)
        _logger.warning("cards: could not read the pull request steps", exc_info=True)
        if "steps" not in degraded:
            degraded.append("steps")
        return []
    for session_id in sessions_:
        if session_id in held.get(_FAILED, ()):
            continue
        try:
            conv = await _card_session(user, session_id, held)
            if conv is None:
                continue
            view = await _progress_view(session_id, user)
            lead_id = (await _git_mode_of(session_id)).lead_id
        except Exception:  # noqa: BLE001 (one chat's failure must not hide the other chats)
            _logger.warning("cards: could not read pr steps of %s", session_id, exc_info=True)
            if "steps" not in degraded:
                degraded.append("steps")
            continue
        for step in progress.pr_merge_steps(view):
            facts = await _pr_step_facts(settings, step["pr"], {session_id, lead_id})
            if facts is None:
                continue
            item: dict[str, Any] = {}
            if step["merging"]:
                # Listed for the timeline's merging row; never counted (2026-12-14).
                item["merging"] = True
            elif step["getting_ready"]:
                # Listed for the timeline's quiet line; never counted (2026-12-22).
                item["getting_ready"] = True
                pull = prs.step_card(settings, facts["repo"], facts["number"]) or {}
                if not pull.get("draft"):  # the line names a conflict once the checks pass
                    facts = facts | {"refused": look_merge.merge_refused(pull)}
            items.append(
                {
                    "id": f"prstep:{conv.id}:{step['id']}",
                    "step_id": step["id"],
                    "kind": "task",
                    "text": step["name"],
                    "choices": [],
                    "pictures": [],
                    "session_id": conv.id,
                    "session_title": question_shape.clean_title(sessions.display_title(conv)),
                    "asked_at": step["at"],
                    "url": _card_url(conv.id, None),
                    "pr": facts,
                    **item,
                }
            )
    return items


_PR_STEP_OWNER = progress.PR_NAME


async def _merge_on_owner(named: str, chats: set[str]) -> str | None:
    """The canonical pull request URL when the merge wait on *named* (``owner/repo#n``) is the
    owner's to press, else ``None`` (2026-12-12): a pull request inside the ``ae-merge``
    policy that one of *chats* tracks or is in the floor of, with every tracking lead on Ask me
    to merge. The one rule the waiting list (:func:`_pr_step_facts`) and a chat's progress
    record (:func:`_live_facts`) share, so they cannot drift.

    :raises git_mode.StoreError: The Git mode store cannot be read.
    """
    match = _PR_STEP_OWNER.fullmatch(named.strip())
    if match is None:
        return None
    url = master_mode.canonical_pr(
        f"https://github.com/{match.group(1).lower()}/pull/{int(match.group(2))}"
    )
    if url is None or not git_mode.policy_covers(url):
        return None
    floor_leads, leads = await asyncio.to_thread(
        git_mode.floor_of, git_mode.shared_state(), get_conversation_store(), url
    )
    if not chats & {*floor_leads, *leads}:
        return None
    if git_mode.strictest([*floor_leads.values(), *leads.values()]) != "ask":
        return None
    return url


async def _pr_step_facts(
    settings: github.GitHubSettings, named: str, chats: set[str]
) -> dict[str, Any] | None:
    """The server's facts about the pull request *named* (``owner/repo#n``) for a merge step of
    *chats* (the step's chat and its lead), or ``None`` when the step is not the owner's to
    answer (:func:`_merge_on_owner`: not a pull request, outside the ``ae-merge`` policy, no
    Ask in its store record, or none of *chats* tracks it or is in its floor)."""
    try:
        url = await _merge_on_owner(named, chats)
        if url is None:
            return None
        match = _PR_STEP_OWNER.fullmatch(named.strip())
        assert match is not None
        return await _pull_facts(settings, url, match.group(1).lower(), int(match.group(2)))
    except git_mode.StoreError:
        return None


async def _pull_facts(
    settings: github.GitHubSettings, url: str, repo: str, number: int
) -> dict[str, Any]:
    """The server's own facts about one pull request, for a row that shows it.

    :raises git_mode.StoreError: The Git mode store cannot be read.
    """
    yes = await asyncio.to_thread(git_mode.yes_of, git_mode.shared_state(), url)
    approved = await asyncio.to_thread(git_mode.approval_of, git_mode.shared_state(), url)
    kept = await asyncio.to_thread(kept_press.row_of, kept_press.shared_state(), url)
    card = prs.step_card(settings, repo, number) or {}
    head = card.get("head_sha")
    ci = card.get("ci") or {}
    reviewed = prs.review_recorded_head(settings, repo, number)
    return {
        "url": url,
        "repo": repo,
        "number": number,
        "title": card.get("title"),
        "head": head,
        "state": card.get("state"),
        "draft": card.get("draft"),
        "checks_passed": ci.get("passing"),
        "checks_total": ci.get("total"),
        "review_recorded": head is not None and reviewed == head,
        "needs_look": prs.needs_look(settings, repo, number, head, git_mode.look_policy(repo)),
        "yes": (
            {"at": yes["at"], "head": yes["head"], "covers_look": yes["covers_look"]}
            if yes is not None and _same_head(yes["head"], head)
            else None
        ),
        "look_approved": head is not None and approved == head,
        # A press held through GitHub's limit, and why the last one ended without a yes.
        "kept": (
            {"at": kept["at"], "head": kept["head"], "until": kept["until"]}
            if kept is not None and kept_press.held_at(kept, head)
            else None
        ),
        "kept_ended": kept["ended"] if kept is not None else None,
    }


async def _secret_items(
    request: Request, user: str | None, held: dict[str, Any]
) -> list[dict[str, Any]]:
    """Open secret requests of chats the caller owns, for admins (2026-12-16). No marker and no
    choices: a value typed into a chat must never be taken as the answer."""
    if not secret_request.is_on():
        return []
    items: list[dict[str, Any]] = []
    for rec in await asyncio.to_thread(
        secret_request.records, secret_request.shared_state(), time.time()
    ):
        if rec["state"] != "open":
            continue
        conv = await _card_session(user, rec["session_id"], held)
        if conv is None or not await _owns_by_grant(user, conv.id):
            continue
        items.append(
            {
                "id": f"secret:{rec['id']}",
                "kind": "secret",
                "text": f"Paste {rec['name']}",
                "choices": [],
                "pictures": [],
                "session_id": conv.id,
                "session_title": question_shape.clean_title(sessions.display_title(conv)),
                "asked_at": rec["asked_at"],
                "url": _card_url(conv.id, None),
            }
        )
    if items and await shared_accounts_routes.admin_state(request, user) is not True:
        return []
    return items


async def _access_items(
    request: Request, user: str | None, held: dict[str, Any]
) -> list[dict[str, Any]]:
    """Open access requests of chats the caller owns, for admins (2026-12-24)."""
    if not access_broker.is_on():
        return []
    items: list[dict[str, Any]] = []
    for rec in await asyncio.to_thread(
        access_request.records, access_request.shared_state(), time.time()
    ):
        if rec["state"] != "open":
            continue
        conv = await _card_session(user, rec["session_id"], held)
        if conv is None or not await _owns_by_grant(user, conv.id):
            continue
        what = rec["params"].get("secret") or rec["params"].get("setting")
        items.append(
            {
                "id": f"access:{rec['id']}",
                "kind": "access",
                "text": {
                    "store_key": f"Store {what}",
                    "set_limit": f"Change {what}",
                    "restart": "Allow restarts",
                }[rec["job"]],
                "choices": [],
                "pictures": [],
                "session_id": conv.id,
                "session_title": question_shape.clean_title(sessions.display_title(conv)),
                "asked_at": rec["asked_at"],
                "url": _card_url(conv.id, None),
            }
        )
    if items and await shared_accounts_routes.admin_state(request, user) is not True:
        return []
    return items


async def _rabbit_items(user: str | None, held: dict[str, Any]) -> list[dict[str, Any]]:
    """Rabbit hole checks nobody answered yet (2026-12-17): one per chat past its hours of work
    or its messages. No marker and no choices: nothing typed into the chat answers one."""
    if not work_check.is_on():
        return []
    items: list[dict[str, Any]] = []
    for rec in await asyncio.to_thread(work_check.open_asks):
        conv = await _card_session(user, rec["session_id"], held)
        if conv is None or labels.status_of(conv.labels) == labels.REFERENCE:
            continue
        work_s, messages = float(rec.get("asked_work_s") or 0), int(rec.get("asked_messages") or 0)
        items.append(
            {
                "id": f"rabbit:{conv.id}",
                "kind": "rabbit",
                "text": work_check.ask_text(work_s, messages),
                "choices": [],
                "pictures": [],
                "session_id": conv.id,
                "session_title": question_shape.clean_title(sessions.display_title(conv)),
                "asked_at": rec["asked_at"],
                "url": _card_url(conv.id, None),
                "work_s": work_s,
                "messages": messages,
                "can_hand_off": _handoff_refusal(conv) is None,
            }
        )
    return items


async def _start_items(
    request: Request, user: str | None, held: dict[str, Any]
) -> list[dict[str, Any]]:
    """Start cards waiting in the chats that asked for them (session limit step 7, 2026-12-18):
    one per saved ``create_session``, listed only to the person who asked. Nothing typed answers
    one; the card's buttons do.

    PR 964 fix round 1: a start whose asking chat was archived or deleted, or that waited
    :data:`start_requests.EXPIRE_S`, is declined without a note, so a later ``create_session``
    files a fresh card; and owed server notes are tried again (at most once a minute)."""
    state = cards.shared_state()
    try:
        await retry_start_notes(request.app)
    except Exception:  # noqa: BLE001 (the list must not fail on a note)
        _logger.warning("start card: the pass over owed notes failed", exc_info=True)
    items: list[dict[str, Any]] = []
    now = time.time()
    for rec in await asyncio.to_thread(start_requests.waiting, state):
        try:
            asking = await _conversation(rec["session_id"])
        except Exception:  # noqa: BLE001 (cannot tell: keep the card)
            continue
        if asking is None or asking.archived or now - rec["asked_at"] > start_requests.EXPIRE_S:
            await asyncio.to_thread(start_requests.expire, state, rec["id"])
            continue
        if _acl_user(user) != _acl_user(rec.get("user")):
            continue
        conv = await _card_session(user, rec["session_id"], held)
        if conv is None:
            continue
        items.append(
            {
                "id": f"start:{rec['id']}",
                "kind": "start",
                "text": f"Start '{rec['title']}'? Every slot is taken.",
                "choices": [],
                "pictures": [],
                "session_id": conv.id,
                "session_title": question_shape.clean_title(sessions.display_title(conv)),
                "asked_at": rec["asked_at"],
                "url": _card_url(conv.id, None),
                "start_id": rec["id"],
                "start_title": rec["title"],
            }
        )
    return items


def _complete_item(item: dict[str, Any]) -> None:
    """Give an item of any source every field of the list (see :func:`list_cards`)."""
    item["choice_details"] = item.get("choice_details") or [""] * len(item["choices"])
    for key in ("more", "page", "tag", "recommended"):
        item.setdefault(key, None)
    item.setdefault("choice_pictures", [])
    item["multi_select"] = bool(item.get("multi_select"))
    item.setdefault("pr", None)
    for key in ("explain_asked", "answered_pending", "session_stopped"):
        item.setdefault(key, False)


def _markers(item: dict[str, Any]) -> list[str]:
    """What a user message carries when it answers *item*; none for a merge or a stop."""
    if item["kind"] in (
        "merge",
        "conflict",
        "stopped",
        "prompt",
        "stuck",
        "secret",
        "access",
        "rabbit",
    ):
        return []
    if "step_id" in item:
        return [f"[step {item['step_id']}]"]
    markers = [f"[card {item['id']}]"]
    if item["kind"] == "vote" and item["tag"]:
        markers.append(f"[vote {item['tag']}]")
    return markers


MAX_TEXT_CACHE = 256
#: session id -> (newest message id, read back to, items); the list is polled by every tab.
_text_cache: dict[str, tuple[str | None, float, list[Any]]] = {}


def _delivered_items(session_id: str, since: float) -> list[Any]:
    """:func:`progress.delivered_items`, read again only when the chat has a new message or a
    caller needs older ones."""
    store = get_conversation_store()
    page = store.list_items(session_id, limit=1, order="desc", type="message")
    newest = page.data[0].id if page.data else None
    held = _text_cache.get(session_id)
    if held and held[0] == newest and held[1] <= since:
        return held[2]
    items = progress.delivered_items(store, session_id, since)
    if len(_text_cache) >= MAX_TEXT_CACHE:
        _text_cache.clear()
    _text_cache[session_id] = (newest, since, items)
    return items


def _delivered_texts(session_id: str, since: float) -> list[tuple[float, str]]:
    return progress.texts_of(_delivered_items(session_id, since))


# ── a delivered message that answers a card (2026-12-10) ───────────────
#
# Why: an answer pasted into the composer reached the chat and left its card open, because only
# the page's own buttons posted the card's answer. The server now settles from the message
# itself: at once for native chats (item observer), and on read for the other harnesses.

SETTLE_KINDS = ("vote", "run", "decide")
HANDOFF_HOPS = 5


async def _owners_words(session_id: str, item: Any) -> bool:
    """The one test for whether a stored item may settle a card: a user message, not written
    by the harness, from someone who may write the chat. An item with no author counts only on
    a single-user server."""
    data = getattr(item, "data", None)
    if getattr(item, "type", "message") != "message" or getattr(data, "role", None) != "user":
        return False
    if _is_injected(data):
        return False
    author = getattr(item, "created_by", None)
    if author is None or author == RESERVED_USER_LOCAL:
        return local_single_user_enabled()
    return await _may_write_session(author, session_id)


async def _handoff_chain(conv: Conversation, forward: bool = False) -> list[str]:
    """*conv* and the chats it took over from (or, *forward*, handed off to), nearest first,
    up to :data:`HANDOFF_HOPS`. Both chats' labels must name each other."""
    near, far = (labels.HANDOFF_TO, labels.HANDOFF_FROM)
    if not forward:
        near, far = far, near
    found = [conv.id]
    current = conv
    for _ in range(HANDOFF_HOPS):
        other_id = labels.label(current.labels, near)
        if not other_id or other_id in found:
            break
        other = await _conversation(other_id)
        if other is None or labels.label(other.labels, far) != current.id:
            break
        found.append(other.id)
        current = other
    return found


async def settle_from_message(session_id: str, item: Any, also: Collection[str] = ()) -> list[str]:
    """Settle the vote, run and decide cards a delivered message of the owner's answers, in
    this chat and the chats that handed off to it, as ``POST /cards/{id}/answer`` with
    ``deliver: "client"`` would. Returns the card ids settled; a repeat settles nothing.
    The cards in *also* settle whatever their kind: they are about to be replaced."""
    text = progress.message_text(getattr(item, "data", None))
    marks = card_markers.markers_in(text)
    if not marks:
        return []
    conv = await _conversation(session_id)
    if conv is None or _takes_no_messages(conv, session_id, owner_answer=True) is not None:
        return []
    if not await _owners_words(session_id, item):
        return []
    state = cards.shared_state()
    chain = set(await _handoff_chain(conv))
    arrived = float(getattr(item, "created_at", 0) or 0)
    done: list[str] = []
    for card, marker in card_markers.answered_cards(
        await asyncio.to_thread(cards.answerable_cards, state), marks
    ):
        if card["session_id"] not in chain or not (
            card["kind"] in SETTLE_KINDS or card["id"] in also
        ):
            continue
        if card["asked_at"] > arrived:
            continue
        async with _card_locks.hold(card["id"]):
            outcome = await asyncio.to_thread(
                cards.settle,
                state,
                card["id"],
                answer=card_markers.answer_from(text, card, marker) or marker,
                delivery="chat",
                session_id=card["session_id"],
            )
            await _freeze_steps(card["session_id"], card["id"], outcome)
        if outcome == "ok":
            done.append(card["id"])
            _progress_facts.forget(card["session_id"])
    return done


async def settle_delivered(session_id: str, also: Collection[str] = ()) -> list[str]:
    """Run :func:`settle_from_message` over the messages that arrived since *session_id*'s
    oldest card that can still be answered, here and in the chats it handed off to. Every
    reader of the cards calls this before acting, which is how chats with no item observer
    settle. Never raises."""
    done: list[str] = []
    try:
        own = [
            card
            for card in await asyncio.to_thread(cards.answerable_cards, cards.shared_state())
            if card["session_id"] == session_id
        ]
        # Only a card of this chat can be about to be replaced from it.
        also = [card["id"] for card in own if card["id"] in also]
        waiting = [card for card in own if card["kind"] in SETTLE_KINDS or card["id"] in also]
        if not waiting:
            return done
        since = min(card["asked_at"] for card in waiting)
        conv = await _conversation(session_id)
        if conv is None:
            return done
        for chat in await _handoff_chain(conv, forward=True):
            for item in reversed(await asyncio.to_thread(_delivered_items, chat, since)):
                done.extend(await settle_from_message(chat, item, also))
    except Exception:  # noqa: BLE001 (the card stays open and the reader carries on)
        _logger.warning("cards: could not settle from %s's messages", session_id, exc_info=True)
    return done


async def _settle_observer(session_id: str, items: Sequence[Any]) -> None:
    """Item observer: settle as soon as a native chat stores the owner's message."""
    for item in items:
        data = getattr(item, "data", None)
        if getattr(data, "role", None) != "user" or "[" not in progress.message_text(data):
            continue
        try:
            await settle_from_message(session_id, item)
        except Exception:  # noqa: BLE001 (the next read of the cards tries again)
            _logger.warning(
                "cards: could not settle from a message in %s", session_id, exc_info=True
            )


def register_card_observer() -> bool:
    """Register :func:`_settle_observer`; ``False`` without patch P3's registry."""
    try:
        from omnigent.server import item_observers
    except ImportError:
        return False
    item_observers.register_item_observer(_settle_observer)
    return True


register_card_observer()


async def _mark_items(items: list[dict[str, Any]], held: dict[str, Any]) -> None:
    """Set ``session_stopped`` and ``answered_pending``, one message read per chat."""
    by_session: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        _complete_item(item)
        if item["kind"] == "stopped":
            item["session_stopped"] = True
            continue
        conv = held.get(item["session_id"]) if item["session_id"] else None
        if conv is None:
            continue
        try:
            item["session_stopped"] = bool(your_move.failed_conversations([conv]))
        except Exception:  # noqa: BLE001 (a mark is a hint; the item still lists)
            _logger.warning("cards: could not tell if %s stopped", conv.id, exc_info=True)
        if _markers(item):
            by_session.setdefault(conv.id, []).append(item)
    for session_id, rows in by_session.items():
        since = min((row["asked_at"] for row in rows if row["asked_at"]), default=0)
        if not since:
            continue  # no time to count answers from
        try:
            texts = await asyncio.to_thread(_delivered_texts, session_id, since)
        except Exception:  # noqa: BLE001 (a tick is a hint; the items still list)
            _logger.warning("cards: could not read %s's messages", session_id, exc_info=True)
            continue
        for row in rows:
            row["answered_pending"] = progress.answered_by(texts, _markers(row), row["asked_at"])


async def _settle_before_listing(user: str | None) -> None:
    try:
        chats = {
            c["session_id"]
            for c in await asyncio.to_thread(cards.answerable_cards, cards.shared_state())
        }
        for session_id in chats:
            if await _may_write_session(user, session_id):
                await settle_delivered(session_id)
    except Exception:  # noqa: BLE001 (the list still reads; its own source reports trouble)
        _logger.warning("cards: could not settle before listing", exc_info=True)


async def _replaced_rows(
    user: str | None,
    held: dict[str, Any],
    items: list[dict[str, Any]],
    degraded: list[str],
) -> list[dict[str, Any]]:
    """The replaced cards the caller can still restore; each listed card that replaced one
    names it in ``replaces``. Not counted: nothing here waits on anyone."""
    rows: list[dict[str, Any]] = []
    try:
        state = cards.shared_state()
        for card in await asyncio.to_thread(cards.recently_replaced, state):
            conv = await _card_session(user, card["session_id"], held)
            if conv is None:
                continue
            newer = await asyncio.to_thread(cards.get_card, state, card["replaced_by"])
            rows.append(
                {
                    "id": card["id"],
                    "kind": card["kind"],
                    "text": card["text"],
                    "session_id": card["session_id"],
                    "session_title": question_shape.clean_title(sessions.display_title(conv)),
                    "replaced_by": card["replaced_by"],
                    "replaced_by_text": (newer or {}).get("text"),
                    "replaced_at": card["replaced_at"],
                    "undo_until": card["replaced_at"] + cards.REPLACED_UNDO_S,
                }
            )
    except Exception:  # noqa: BLE001 (the open items still list)
        _logger.warning("cards: could not read the replaced cards", exc_info=True)
        if "cards" not in degraded:
            degraded.append("cards")
    for item in items:
        item["replaces"] = [r["id"] for r in rows if r["replaced_by"] == item["id"]]
    return rows


#: How long one user's built list is reused by the readers that only need its counts
#: (``get_progress``, ``/your-move``, the families): the page's own poll never reads it.
WAITING_TTL_S = 2.0
#: user key -> (monotonic time, generation it was built at, body)
_waiting_cache: dict[str | None, tuple[float, int, dict[str, Any]]] = {}
#: user key -> the lock that coalesces concurrent builds for that user
_waiting_locks: dict[str | None, asyncio.Lock] = {}


#: The marks of an item that is on the list and on no one, so no count holds it.
_LISTED_ONLY = ("merging", "getting_ready", "fixing", "with_chat", "answered_pending")


async def _waiting_view(request: Request, user: str | None) -> dict[str, Any]:
    """The one waiting list body: items, counts, counts by chat and by family (round 4 S1.7)."""
    held: dict[str, Any] = {}
    items: list[dict[str, Any]] = []
    degraded: list[str] = []
    await _settle_before_listing(user)
    sources = (
        ("secrets", lambda: _secret_items(request, user, held)),
        ("access", lambda: _access_items(request, user, held)),
        ("rabbit", lambda: _rabbit_items(user, held)),
        ("starts", lambda: _start_items(request, user, held)),
        ("cards", lambda: _question_items(user, held, degraded)),
        ("prompts", lambda: _prompt_items(user, held)),
        ("steps", lambda: _step_items(user, held, degraded)),
        ("merges", lambda: _merge_items(request, user)),
        ("conflicts", lambda: _conflict_items(user, held)),
        ("stopped", lambda: _stopped_items(user)),
    )
    for name, read in sources:
        try:
            items.extend(await read())
        except Exception:  # noqa: BLE001 (a source that fails must not hide the others)
            _logger.warning("cards: could not read %s", name, exc_info=True)
            if name not in degraded:
                degraded.append(name)
    try:
        prompted = {i["session_id"] for i in items if i["kind"] == "prompt"}
        prompted.update(s for i in items if i["kind"] == "prompt" for s in i.get("_streams", ()))
        items.extend(await _stuck_items(user, held, prompted))
    except Exception:  # noqa: BLE001 (a source that fails must not hide the others)
        _logger.warning("cards: could not read stuck chats", exc_info=True)
        degraded.append("stuck")
    for item in items:
        item.pop("_streams", None)
    await _mark_items(items, held)
    items.sort(key=lambda i: not i["session_stopped"])  # stable: otherwise as read
    roots = await _family_roots(user, {i["session_id"] for i in items if i["session_id"]})
    for item in items:
        item["family_root"] = roots.get(item["session_id"], item["session_id"])
    queued: list[dict[str, Any]] = []
    try:
        items, queued = await asyncio.to_thread(_split_queued, items)
    except Exception:  # noqa: BLE001 (the list still reads, every item open)
        _logger.warning("cards: could not read the answer queue", exc_info=True)
        degraded.append("queue")
    # A merge wait whose yes is in merges on its own, one whose checks have not passed (or a look
    # card with nothing to press yet) is not ready, a conflict its chat has first turn at, a
    # sent fix, and an item whose answer the chat already holds: listed, not on the owner.
    counted = [i for i in items if not any(i.get(mark) for mark in _LISTED_ONLY)]
    counts, by_session, by_family = waiting.owner_counts(counted, CARD_COUNT_KINDS)
    replaced = await _replaced_rows(user, held, items + queued, degraded)
    return {
        "items": items,
        "queued": queued,
        "counts": counts,
        "counts_by_session": by_session,
        "counts_by_family": by_family,
        "total": len(counted),
        "degraded": degraded,
        "replaced": replaced,
    }


async def owner_counts(
    request: Request, user: str | None, *, fresh: bool = False
) -> dict[str, Any]:
    """The one count rule on the server: ``{counts, counts_by_session, counts_by_family, total,
    degraded}`` of the waiting list. Every server reader of "on the owner" (``get_progress``,
    ``/your-move``, ``/your-move/families``) reads this, never its own rule.

    Reused for :data:`WAITING_TTL_S` while no write request has run since it was built (the
    generation in :func:`_note_writes`), so freshness never needs a rebuild per call. A build
    that raced a write, or came back degraded, is never reused that way.

    Builds for one user run one at a time. A caller that waited takes any build that *started*
    after it asked, raced by a write or degraded all the same: it read everything written before
    the question, as the caller's own build would. So a caller waits for two builds at most.
    Without it each waiter built its own while writes kept coming, and on a loaded box (6 to 8
    seconds a build, 2026-12-16) every chat's timeline went minutes without a read. *fresh*
    skips a body built before the question, never one built after it.
    """
    asked = time.monotonic()
    key = _acl_user(user)
    lock = _waiting_locks.setdefault(key, asyncio.Lock())
    async with lock:
        held = _waiting_cache.get(key)
        now = time.monotonic()
        if held is not None and (
            held[0] > asked
            or (
                not fresh
                and held[1] == _waiting_gen
                and now - held[0] < WAITING_TTL_S
                and not held[2]["degraded"]
            )
        ):
            body = held[2]
        else:
            built_at = _waiting_gen
            body = await _waiting_view(request, user)
            _waiting_cache[key] = (now, built_at, body)
    return {
        k: body[k]
        for k in ("counts", "counts_by_session", "counts_by_family", "total", "degraded")
    }


@router.get("/cards/waiting", response_model=None)
async def list_cards(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    conflicts: Annotated[bool, Query()] = True,  # noqa: ARG001 (kept so an old page's ?conflicts=1 works)
) -> Response:
    """Everything that waits on the owner, one list (the sidebar's question card marker reads it).

    Added 2026-12-09. Items of stopped chats come first (``session_stopped``, 2026-12-10), then
    in order: open question cards (``decide``, ``vote``, ``task``, ``run``, ``look``,
    newest first), steps a progress record holds for the user that the progress counts call on
    you now and no open card covers (``task``), pull requests ready to merge (``merge``), then
    stopped chats (``stopped``). Cards and steps are those of chats the caller may answer in
    that take messages; the stopped chats are the caller's own and the merges are shown to
    admins, as ``/your-move`` does. Each source fails alone, and inside cards and steps each
    chat does: ``degraded`` names a source that could not be read in full (``cards``,
    ``steps``, ``merges``, ``stopped``) and only what failed is left out.
    ``pictures`` are ``{path, session_id}``: the web reads the file through the same
    bounded file read the chat's inline images use.

    ``recommended`` is the 0-based index of the choice the agent recommends, or null, and
    ``choice_pictures`` has the shape of ``pictures``, one per choice in order, or ``[]``.

    Every item also carries ``multi_select`` (true: tick several choices, the answer is
    them joined by commas), ``choice_details``, ``more``, ``page``, ``tag``,
    ``explain_asked``, ``answered_pending`` (a delivered user message carried the item's
    marker and the chat has not settled it) and ``session_stopped``.

    ``conflicts=1`` adds a ``conflict`` item per pull request that conflicts with its base
    (``can_fix``, ``fix_sent_at``), for chats that are not working, ten minutes after it was
    first seen. Only a page that knows the kind asks: an older one would draw it as a question.
    """
    body = await _waiting_view(request, user)
    tag = waiting.etag(body)
    if waiting.etag_matches(request.headers.get("if-none-match"), tag):
        return Response(status_code=304, headers={"ETag": tag})
    return JSONResponse(body, headers={"ETag": tag})


@router.post(
    "/cards/{card_id}/answer",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def answer_card(
    request: Request,
    card_id: Annotated[str, Path(max_length=64)],
    body: CardAnswer,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Answer a question card from the page: post the answer into the asking chat as a user
    message (which wakes it), then mark the card answered.

    Added 2026-12-09. Browser callers only, like the other writes that speak as the owner: an
    agent must never answer its own question. The post comes first, so a failed post leaves
    the card open; an unknown card is 404, an answered or closed one 409, an empty or over-long
    answer 422, an archived chat 409 (a parked one takes the owner's answer). A post a policy
    refused is a 502 and the card stays open.

    With ``deliver: "client"`` (2026-12-10) nothing is posted: the card is settled and the
    line comes back as ``message`` for the page to send through the chat's queue, so it keeps
    its place among queued messages. The same answer again is a 200 with the same line.
    """
    answer = body.answer.strip()
    if not 1 <= len(answer) <= cards.ANSWER_MAX:
        return _error(
            422, ErrorCode.INVALID_INPUT, f"the answer must be 1 to {cards.ANSWER_MAX} characters"
        )
    state = cards.shared_state()
    async with _card_locks.hold(card_id):
        # Read inside the lock: a second tap that waited sees the first one's settled card.
        card = await asyncio.to_thread(cards.get_card, state, card_id)
        if card is None:
            return _not_found(f"no question card {card_id}")
        session_id = card["session_id"]
        conv = await _conversation(session_id)
        if conv is None or not await _may_write_session(user, session_id):
            return _not_found(f"no question card {card_id}")
        line = cards.answer_text(card, answer)
        handed = f"{line} [card {card_id}]"
        if not cards.can_answer(card):
            if (
                body.deliver == "client"
                and card.get("delivery") in ("client", "chat")
                and card["answer"] == answer
            ):
                return {"ok": True, "message": handed}
            return _settled_card()
        refused = await _owner_answer_refusal(conv, session_id, user)
        if refused is not None:
            return refused
        if body.deliver == "queue":
            return await _queue_act(
                session_id,
                card_id,
                "answer",
                handed,
                {"answer": answer, "card_text": card["text"]},
                same=lambda held: held.get("answer") == answer,
            )
        if body.deliver is None:
            posted = await _loopback_post(
                request, f"/v1/sessions/{session_id}/events", _message(line)
            )
            if not 200 <= posted.status_code < 300:
                return _error(
                    502,
                    ErrorCode.INTERNAL_ERROR,
                    f"Could not post the answer into the chat (the server answered "
                    f"{posted.status_code}); the question stays open, try again.",
                )
            if denied := compact_queue.denied_reason(posted.text):
                return _error(
                    502,
                    ErrorCode.INTERNAL_ERROR,
                    f"The chat refused your answer ({denied}); the question stays open, "
                    "try again.",
                )
        outcome = await asyncio.to_thread(
            cards.settle, state, card_id, answer=answer, delivery=body.deliver
        )
        if body.deliver == "client" and outcome != "ok":  # closed meanwhile: hand nothing back
            return _settled_card()
        note = await _freeze_steps(session_id, card_id, outcome)
    _progress_facts.forget(session_id)
    done: dict[str, Any] = {
        "ok": True,
        "card_id": card_id,
        "session_id": session_id,
        "recorded": outcome == "ok",
    }
    if body.deliver == "client":
        done["message"] = handed
    if note:
        done["progress_note"] = note
    return done


class RabbitChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choice: Literal["keep", "park", "handoff"]


@router.post(
    "/sessions/{session_id}/rabbit",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def answer_rabbit(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    body: RabbitChoice,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Answer the chat's rabbit hole check (2026-12-17). ``keep`` only records it; ``park`` sets
    the chat's status, as the status menu does; ``handoff`` posts one line as the owner that asks
    the chat to hand off. Browser callers only, like the other answers.

    One press at a time per chat: a second one finds the check answered and is a 200 that does
    nothing (``recorded: false``). A refused handoff line is a 502 and the card stays.
    """
    async with _card_locks.hold(f"rabbit:{session_id}"):
        conv = await _conversation(session_id)
        if conv is None or not await _may_write_session(user, session_id):
            return _not_found(f"no chat {session_id}")
        rec = await asyncio.to_thread(work_check.record, conv.id)
        if not rec or not rec.get("asked_at"):
            return _not_found(f"no rabbit hole check waits in {session_id}")
        done = {"ok": True, "session_id": conv.id, "choice": body.choice}
        if rec.get("settled_at"):
            return {**done, "choice": rec.get("choice"), "recorded": False}
        if body.choice == "park":
            await _set_labels(conv.id, {labels.STATUS: labels.PARKED})
        elif body.choice == "handoff":
            refused = _handoff_refusal(conv)
            if refused is not None:
                return refused
            posted = await _loopback_post(
                request, f"/v1/sessions/{conv.id}/events", _message(RABBIT_HANDOFF_TEXT)
            )
            failure = _post_failure(posted)
            if failure is not None:
                return _error(
                    502,
                    ErrorCode.INTERNAL_ERROR,
                    f"Could not ask the chat to hand off ({failure}); the check stays, try again.",
                )
        recorded = await asyncio.to_thread(work_check.settle, conv.id, body.choice)
    return {**done, "recorded": recorded}


def _takes_no_messages(
    conv: Conversation, session_id: str, *, owner_answer: bool = False
) -> JSONResponse | None:
    """The 409 for a chat that takes no message, else ``None``: an archived one always, a
    parked one unless the message is the owner's own act on a card or step
    (*owner_answer*). Agents and server notes never wake a parked chat."""
    status = (conv.labels or {}).get(labels.STATUS)
    if not conv.archived and (owner_answer or status != labels.PARKED):
        return None
    title = question_shape.clean_title(sessions.display_title(conv)) or session_id
    why = "archived" if conv.archived else status
    return _error(
        409,
        ErrorCode.CONFLICT,
        f"{title} is {why}, so it takes no new messages from you; nothing was posted. "
        "Tell the user, who can reopen it from its own page.",
    )


async def _owner_answer_refusal(
    conv: Conversation, session_id: str, user: str | None, *, bring_back: bool = True
) -> JSONResponse | None:
    """:func:`_takes_no_messages` for the owner's own act on a card or step: an archived chat
    its owner answers in comes back first (``archived_return``), and the 409 stays when it does
    not. *bring_back* is true only where a line goes into the chat, so a turn follows: the card
    answer, and a dismiss or step dismiss that queues. Explain, restore and a dismiss that only
    settles leave an archived chat archived (the 409)."""
    if conv.archived and bring_back:
        back = archived_return.current()
        if back is not None and await back.revive(session_id, user):
            conv = await _conversation(session_id) or conv
    return _takes_no_messages(conv, session_id, owner_answer=True)


@router.post(
    "/cards/{card_id}/explain",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def explain_card(
    card_id: Annotated[str, Path(max_length=64)],
    body: CardExplain,  # noqa: ARG001 (validated so only an empty JSON object passes)
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Record that the owner wants more words on a card, and hand back the line that asks
    (2026-12-10). Nothing is posted here; the guards are the answer route's."""
    state = cards.shared_state()
    async with _card_locks.hold(card_id):
        card = await asyncio.to_thread(cards.get_card, state, card_id)
        if card is None:
            return _not_found(f"no question card {card_id}")
        session_id = card["session_id"]
        conv = await _conversation(session_id)
        if conv is None or not await _may_write_session(user, session_id):
            return _not_found(f"no question card {card_id}")
        if card["answered_at"] is not None or card["closed_by"] is not None:
            return _settled_card()
        refused = _takes_no_messages(conv, session_id, owner_answer=True)
        if refused is not None:
            return refused
        await asyncio.to_thread(cards.stamp_explain, state, card_id)
    return {"ok": True, "message": cards.explain_text(card)}


@router.post(
    "/cards/{card_id}/dismiss",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def dismiss_card(
    card_id: Annotated[str, Path(max_length=64)],
    body: CardDismiss,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Close a card as the owner, with why, and hand back the line that tells the chat
    (2026-12-10). The same reason again is a 200."""
    state = cards.shared_state()
    async with _card_locks.hold(card_id):
        card = await asyncio.to_thread(cards.get_card, state, card_id)
        if card is None:
            return _not_found(f"no question card {card_id}")
        session_id = card["session_id"]
        conv = await _conversation(session_id)
        if conv is None or not await _may_write_session(user, session_id):
            return _not_found(f"no question card {card_id}")
        done: dict[str, Any] = {"ok": True, "message": cards.dismiss_text(card, body.reason)}
        if card["answered_at"] is not None or card["closed_by"] is not None:
            if card["closed_by"] == "user" and card.get("dismiss_reason") == body.reason:
                return done
            return _settled_card()
        refused = await _owner_answer_refusal(
            conv, session_id, user, bring_back=body.deliver == "queue"
        )
        if refused is not None:
            return refused
        if body.deliver == "queue":
            return await _queue_act(
                session_id,
                card_id,
                "dismiss",
                done["message"],
                {"reason": body.reason},
                same=lambda held: held.get("reason") == body.reason,
            )
        outcome = await asyncio.to_thread(
            cards.settle, state, card_id, closed_by="user", reason=body.reason
        )
        if outcome != "ok":
            return _settled_card()
        note = await _freeze_steps(session_id, card_id, outcome)
    _progress_facts.forget(session_id)
    if note:
        done["progress_note"] = note
    return done


# ---------------------------------------------------------------------------
# Secret requests (2026-12-16): the request_secret tool files one, the owner types the value,
# the host service writes it to Key Vault; see secret_request.py. Only the save route takes a
# value, and it is in no record, log, answer or error. Admins only: every agent on the box can
# read that vault.

# 4096 characters that JSON escapes to twelve bytes each (a surrogate pair), and the rest.
SECRET_BODY_MAX = 64 * 1024


class SecretRequestPost(BaseModel):
    """``POST /sessions/{id}/secret-requests``: the name and why, never a value."""

    model_config = ConfigDict(extra="forbid")

    name: StrictStr = Field(min_length=1, max_length=127)
    reason: StrictStr = Field(min_length=1, max_length=secret_request.REASON_MAX)


@router.get("/sessions/{session_id}/secret-requests", response_model=None)
async def list_secret_requests(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The chat's secret requests, newest first. Owner only (the owner grant), 404 otherwise;
    for an owner who is no admin the feature reads as off."""
    conv = await _conversation(session_id)
    if conv is None or not await _owns_by_grant(user, conv.id):
        return _not_found(f"no session {session_id}")
    if not secret_request.is_on():
        return {"on": False, "requests": []}
    refused = await _admin_only(request, user, "see secret requests")
    if refused is not None:
        # "Could not check" stays a 503, so a hiccup does not take an admin's card away.
        return {"on": False, "requests": []} if refused.status_code == 403 else refused
    rows = await asyncio.to_thread(
        secret_request.records, secret_request.shared_state(), time.time()
    )
    mine = [r for r in rows if conv.id in (r["session_id"], r.get("told_in"))]
    return {
        "on": True,
        "requests": [secret_request.public(r) for r in secret_request.listed(mine)],
    }


@router.post(
    "/sessions/{session_id}/secret-requests",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_secret_request(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    body: SecretRequestPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Ask the owner for one secret by name (``request_secret``). The same name while one is
    open in the chat answers that one (``already_filed``); at most 3 are open per chat. Admins
    only, before the vault is asked: a check would tell whether a name exists."""
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(
            403, ErrorCode.FORBIDDEN, f"only the owner can ask for a secret in {session_id}"
        )
    if (refused := await _admin_only(request, user, "ask for a secret")) is not None:
        return refused
    if not secret_request.is_on():
        return _error(503, "secret_requests_off", secret_request.NOT_SET_UP)
    refused = _takes_no_messages(conv, session_id)
    if refused is not None:
        return refused
    try:
        name = secret_rules.check_name(body.name)
    except secret_rules.Refused as exc:
        return _error(422, ErrorCode.INVALID_INPUT, f"{exc} Nothing was filed.")
    reason = secret_request.one_line(body.reason)
    state = secret_request.shared_state()
    async with _card_locks.hold(f"secret:{conv.id}"):
        rows = await asyncio.to_thread(secret_request.records, state, time.time())
        open_here = [
            r for r in rows if r["session_id"] == conv.id and r["state"] in secret_request.OPEN
        ]
        rec = next((r for r in open_here if r["name"] == name), None)
        already = rec is not None
        if rec is None:
            if len(open_here) >= secret_request.MAX_OPEN_PER_CHAT:
                return _error(
                    409,
                    ErrorCode.CONFLICT,
                    f"This chat already has {secret_request.MAX_OPEN_PER_CHAT} open secret "
                    "requests; wait for the owner. Nothing was filed.",
                )
            try:
                seen = await secret_request.check(name)
            except secret_request.HostError as exc:
                return _error(
                    502,
                    exc.code,
                    f"The vault could not be asked about that name ({exc.code}). "
                    "Nothing was filed.",
                )
            owner = await asyncio.to_thread(_owner_identity.owner, conv.id)
            rec = await asyncio.to_thread(
                functools.partial(
                    secret_request.add,
                    state,
                    session_id=conv.id,
                    owner=owner,
                    name=name,
                    reason=reason,
                    seen=seen,
                    now=time.time(),
                )
            )
            secret_request.wake()
    shown = secret_request.public(rec)
    return {
        **{key: shown[key] for key in ("id", "name", "state", "replaces")},
        "already_filed": already,
    }


async def _secret_for_owner(
    request: Request, request_id: str, user: str | None
) -> dict[str, Any] | JSONResponse:
    """The record, only for a checked browser sign-in of an admin with its chat's owner grant."""
    if (unchecked := await _cookie_unchecked(request, user)) is not None:
        return unchecked
    state = secret_request.shared_state()
    rec = await asyncio.to_thread(secret_request.find, state, request_id, time.time())
    if rec is None:
        return _not_found(f"no secret request {request_id}")
    # Marked before the owner check, so a refused press is logged too (press_log).
    request.state.press = {"secret": rec["name"], "session_id": rec["session_id"]}
    if not await _owns_by_grant(user, rec["session_id"]):
        return _not_found(f"no secret request {request_id}")
    if (refused := await _admin_only(request, user, "answer a secret request")) is not None:
        return refused
    return rec


async def _capped_body(request: Request, limit: int) -> bytes | None:
    """The body, or ``None`` as soon as it is over *limit* bytes."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            return None
    return bytes(body)


def _not_open(rec: Mapping[str, Any] | None) -> JSONResponse:
    state = rec["state"] if rec is not None else "gone"
    return _error(409, "not_open", f"This request is {state}; nothing changed.")


_HOST_STATUS = {
    "changed": 409,
    "soft_deleted": 409,
    "refused": 502,
    "not_reachable": 503,
    "too_long": 422,
    "invalid": 422,
    "timeout": 504,
}


@router.post(
    "/secret-requests/{request_id}/save",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@_pressed("secret_save")
async def save_secret(
    request: Request,
    request_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Hand the typed value to the host service, in this call. ``{name, value, confirm_replace}``
    is parsed here and not by a model: a validation error would echo the value."""
    rec = await _secret_for_owner(request, request_id, user)
    if isinstance(rec, JSONResponse):
        return rec
    raw = await _capped_body(request, SECRET_BODY_MAX)
    if raw is None:
        return _error(413, ErrorCode.INVALID_INPUT, "The request is too large; nothing changed.")
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        body = None
    if not (
        isinstance(body, dict)
        and set(body) <= {"name", "value", "confirm_replace"}
        and isinstance(body.get("name"), str)
        and isinstance(body.get("value"), str)
    ):
        return _error(
            400, ErrorCode.INVALID_INPUT, "Send {name, value, confirm_replace}; nothing changed."
        )
    if rec["state"] != "open":
        return _not_open(rec)
    if body["name"] != rec["name"]:
        return _error(409, "name_mismatch", "That is not this request's name; nothing changed.")
    if rec["exists"] and body.get("confirm_replace") is not True:
        return _error(
            409, "confirm_replace", "This replaces a secret; confirm it. Nothing changed."
        )
    state = secret_request.shared_state()
    try:
        value = secret_rules.clean_value(body["value"])
    except secret_rules.Refused as exc:
        await asyncio.to_thread(
            secret_request.move, state, request_id, "open", "open", time.time(), str(exc)
        )
        return _error(422, "value_refused", str(exc))
    claimed = await asyncio.to_thread(
        secret_request.move, state, request_id, "open", "saving", time.time()
    )
    if claimed is None:
        return _not_open(
            await asyncio.to_thread(secret_request.find, state, request_id, time.time())
        )
    code, seen = None, None
    try:
        await secret_request.store(claimed["name"], value, claimed["version"])
    except secret_request.HostError as exc:
        # After `changed` the record holds what the host saw, so the next save is about that.
        code, seen = exc.code, exc.seen
    except BaseException:
        # Cancelled or broken mid write: whether it landed is not known.
        secret_request.move(
            state, request_id, "saving", "unknown", time.time(), secret_request.NOT_SURE
        )
        secret_request.wake()
        raise
    to = "stored" if code is None else "unknown" if code == "timeout" else "open"
    words = None if code is None else secret_request.HOST_WORDS[code]
    done = await asyncio.to_thread(
        secret_request.move, state, request_id, "saving", to, time.time(), words, seen
    )
    secret_request.wake()
    if code is not None:
        return _error(_HOST_STATUS[code], "unknown" if code == "timeout" else code, words or "")
    _press_wrote(request)
    return secret_request.public(done or {**claimed, "state": "stored"})


@router.post(
    "/secret-requests/{request_id}/decline",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the caller is the signed-in user
)
@_pressed("secret_decline")
async def decline_secret(
    request: Request,
    request_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """The owner will not give it: the request ends and the chat is told."""
    rec = await _secret_for_owner(request, request_id, user)
    if isinstance(rec, JSONResponse):
        return rec
    state = secret_request.shared_state()
    done = await asyncio.to_thread(
        secret_request.move, state, request_id, "open", "declined", time.time()
    )
    if done is None:
        return _not_open(rec)
    _press_wrote(request)
    secret_request.wake()
    return secret_request.public(done)


# ---------------------------------------------------------------------------
# Access requests (2026-12-24): the request_access tool files one listed job, the owner says yes
# on a card, the off-box broker does it; see access_request.py. No key value comes here. Admins
# only, and only a browser answers.

#: How long approve and a restart wait for the broker before answering "running".
ACCESS_WAIT_S = 25.0
_ACCESS_TASKS: set[asyncio.Task[None]] = set()


class AccessRequestPost(BaseModel):
    """``POST /sessions/{id}/access-requests``: one listed job."""

    model_config = ConfigDict(extra="forbid")

    job: StrictStr = Field(max_length=20)
    secret: StrictStr | None = Field(default=None, min_length=1, max_length=127)
    setting: StrictStr | None = Field(default=None, min_length=1, max_length=127)
    value: StrictInt | None = None
    reason: StrictStr = Field(min_length=1, max_length=access_request.REASON_MAX)


async def _access_chat(
    request: Request, session_id: str, user: str | None, action: str
) -> Conversation | JSONResponse:
    """The chat an agent acts for: writable, an admin's, and the feature on."""
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can {action} in {session_id}")
    if (refused := await _admin_only(request, user, action)) is not None:
        return refused
    if not access_broker.is_on():
        return _error(503, "access_requests_off", access_request.NOT_SET_UP)
    return _takes_no_messages(conv, session_id) or conv


def _broker_said(exc: access_broker.BrokerError, words: str | None = None) -> JSONResponse:
    code = exc.code if exc.code in access_broker.CODES else "azure_down"
    return _error(502, code, f"{words or access_request.why(exc.code)} ({exc.code})")


def _close_said(exc: access_broker.BrokerError) -> JSONResponse:
    unsure = exc.code == access_broker.UNSURE
    return _broker_said(exc, access_request.CLOSE_NOT_SURE if unsure else None)


async def _access_wait(job: Any) -> None:
    """Run *job* to its end even when the caller stops waiting."""
    task = asyncio.get_running_loop().create_task(job)
    _ACCESS_TASKS.add(task)
    task.add_done_callback(_ACCESS_TASKS.discard)
    await asyncio.wait({task}, timeout=ACCESS_WAIT_S)


@router.get("/sessions/{session_id}/access-requests", response_model=None)
async def list_access_requests(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The chat's access requests, newest first. Owner only, 404 otherwise; off for no admin."""
    conv = await _conversation(session_id)
    if conv is None or not await _owns_by_grant(user, conv.id):
        return _not_found(f"no session {session_id}")
    if not access_broker.is_on():
        return {"on": False, "requests": []}
    refused = await _admin_only(request, user, "see access requests")
    if refused is not None:
        return {"on": False, "requests": []} if refused.status_code == 403 else refused
    rows = await asyncio.to_thread(
        access_request.records, access_request.shared_state(), time.time()
    )
    mine = [r for r in rows if conv.id in (r["session_id"], r.get("told_in"))]
    return {
        "on": True,
        "requests": [access_request.public(r) for r in access_request.listed(mine)],
    }


@router.get("/sessions/{session_id}/access-lists", response_model=None)
async def get_access_lists(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """What a chat may ask for (``request_access`` without a job)."""
    conv = await _access_chat(request, session_id, user, "see the listed jobs")
    if isinstance(conv, JSONResponse):
        return conv
    try:
        return await access_request.lists()
    except access_broker.BrokerError as exc:
        return _broker_said(exc)


@router.post(
    "/sessions/{session_id}/access-requests",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_access_request(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    body: AccessRequestPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """File one listed job for the owner to answer. The same job while one is live in the chat
    answers that one; at most 3 are live per chat."""
    conv = await _access_chat(request, session_id, user, "ask for access")
    if isinstance(conv, JSONResponse):
        return conv
    wanted = {
        "store_key": ("secret",),
        "set_limit": ("setting", "value"),
        "restart": (),
    }.get(body.job)
    params = body.model_dump(exclude={"job", "reason"}, exclude_none=True)
    if wanted is None or set(params) != set(wanted):
        return _error(
            422,
            "bad_request",
            "Give job store_key with secret, set_limit with setting and value, or restart "
            "alone. Nothing was filed.",
        )
    reason = secret_request.one_line(body.reason)
    state = access_request.shared_state()
    async with _card_locks.hold(f"access:{conv.id}"):
        rows = await asyncio.to_thread(access_request.records, state, time.time())
        live = [
            r for r in rows if r["session_id"] == conv.id and r["state"] in access_request.LIVE
        ]
        rec = next((r for r in live if r["job"] == body.job and r["params"] == params), None)
        already = rec is not None
        if rec is None:
            if len(live) >= access_request.MAX_OPEN_PER_CHAT:
                return _error(
                    409,
                    ErrorCode.CONFLICT,
                    f"This chat already has {access_request.MAX_OPEN_PER_CHAT} open access "
                    "requests; wait for the owner. Nothing was filed.",
                )
            try:
                listed = await access_request.lists()
                limit = access_request.limit_of(listed, params.get("setting"))
                if (body.job == "store_key" and params["secret"] not in listed["secrets"]) or (
                    body.job == "set_limit" and limit is None
                ):
                    return _error(422, "not_listed", "That is not listed. Nothing was filed.")
                if limit and not limit["min"] <= params["value"] <= limit["max"]:
                    return _error(
                        422,
                        "out_of_range",
                        f"Give a value from {limit['min']} to {limit['max']}. Nothing was filed.",
                    )
                seen = await access_request.check(body.job, params)
            except access_broker.BrokerError as exc:
                return _broker_said(exc)
            owner = await asyncio.to_thread(_owner_identity.owner, conv.id)
            rec = await asyncio.to_thread(
                functools.partial(
                    access_request.add,
                    state,
                    session_id=conv.id,
                    owner=owner,
                    job=body.job,
                    params=params,
                    reason=reason,
                    lists=listed,
                    seen=seen,
                    now=time.time(),
                )
            )
            access_request.wake()
    return {"id": rec["id"], "job": rec["job"], "state": rec["state"], "already_filed": already}


@router.post(
    "/sessions/{session_id}/access-window/restart",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body
)
async def use_access_window(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """One restart inside the open window (``use_access``); any admin's chat may use it."""
    conv = await _access_chat(request, session_id, user, "restart the app")
    if isinstance(conv, JSONResponse):
        return conv
    state = access_request.shared_state()
    rec = await asyncio.to_thread(access_request.open_window, state, time.time())
    run_id = None
    if rec is not None:
        try:
            run_id = await asyncio.to_thread(
                access_request.add_use, state, rec["id"], conv.id, time.time()
            )
        except access_request.NotSaved:
            return _error(503, "not_saved", access_request.NOT_SAVED)
    if rec is None or run_id is None:
        return _error(409, "window_closed", "No restart window is open; ask with request_access.")
    ended = False
    try:
        await _access_wait(access_request.run_restart(state, rec, run_id))
        done = await asyncio.to_thread(access_request.find, state, rec["id"], time.time())
        use = next(u for u in done["uses"] if u["run_id"] == run_id)
        ended = use["state"] != "running"
    finally:
        # A dropped call leaves the line to the loop.
        access_request.route_done(state, rec["id"], run_id, ended)
    return {
        "state": use["state"],
        "code": use["code"],
        "error": access_request.use_words(use),
        "window": done["window"],
    }


@router.post(
    "/sessions/{session_id}/access-window/end",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body
)
async def end_access_window(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Give the open window back (``end_access``)."""
    conv = await _access_chat(request, session_id, user, "end the restart window")
    if isinstance(conv, JSONResponse):
        return conv
    state = access_request.shared_state()
    rec = await asyncio.to_thread(access_request.open_window, state, time.time())
    if rec is None:
        return _error(409, "window_closed", "No restart window is open.")
    try:
        done = await access_request.close_window(state, rec)
    except access_broker.BrokerError as exc:
        return _close_said(exc)
    return {"state": done["state"], "window": done["window"]}


async def _access_for_owner(
    request: Request, request_id: str, user: str | None
) -> dict[str, Any] | JSONResponse:
    """The record, only for a checked browser sign-in of an admin with its chat's owner grant."""
    if (unchecked := await _cookie_unchecked(request, user)) is not None:
        return unchecked
    state = access_request.shared_state()
    rec = await asyncio.to_thread(access_request.find, state, request_id, time.time())
    if rec is None:
        return _not_found(f"no access request {request_id}")
    # Marked before the owner check, so a refused press is logged too (press_log).
    what = rec["params"].get("secret") or rec["params"].get("setting")
    request.state.press = {"access": rec["job"], "target": what, "session_id": rec["session_id"]}
    if not await _owns_by_grant(user, rec["session_id"]):
        return _not_found(f"no access request {request_id}")
    if (refused := await _admin_only(request, user, "answer an access request")) is not None:
        return refused
    if not access_broker.is_on():
        return _error(503, "access_requests_off", access_request.NOT_SET_UP)
    return rec


@router.post(
    "/access-requests/{request_id}/approve",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@_pressed("access_approve")
async def approve_access(
    request: Request,
    request_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """The owner's yes: the job runs once."""
    rec = await _access_for_owner(request, request_id, user)
    if isinstance(rec, JSONResponse):
        return rec
    state = access_request.shared_state()
    claimed, refused = await asyncio.to_thread(
        access_request.claim, state, request_id, time.time()
    )
    if claimed is None:
        if refused == "window_open":
            return _error(
                409, "not_open", "Another restart window is open; end it first. Nothing changed."
            )
        if refused == "not_saved":
            return _error(503, "not_saved", access_request.NOT_SAVED)
        return _not_open(
            await asyncio.to_thread(access_request.find, state, request_id, time.time())
        )
    _press_wrote(request)
    await _access_wait(access_request.run_job(state, claimed))
    done = await asyncio.to_thread(access_request.find, state, request_id, time.time())
    return access_request.public(done or claimed)


@router.post(
    "/access-requests/{request_id}/decline",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@_pressed("access_decline")
async def decline_access(
    request: Request,
    request_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """The owner's no: nothing runs and the chat is told."""
    rec = await _access_for_owner(request, request_id, user)
    if isinstance(rec, JSONResponse):
        return rec
    done = await asyncio.to_thread(
        functools.partial(
            access_request.change,
            access_request.shared_state(),
            request_id,
            "open",
            state="declined",
            ended_at=time.time(),
        )
    )
    if done is None:
        return _not_open(rec)
    _press_wrote(request)
    access_request.wake()
    return access_request.public(done)


@router.post(
    "/access-requests/{request_id}/end",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@_pressed("access_end")
async def end_access_request(
    request: Request,
    request_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """The owner closes the open window from the card."""
    rec = await _access_for_owner(request, request_id, user)
    if isinstance(rec, JSONResponse):
        return rec
    state = access_request.shared_state()
    async with _card_locks.hold("access-end"):  # so a second press finds it ended
        rec = await asyncio.to_thread(access_request.find, state, request_id, time.time())
        if rec is None or rec["state"] != "active":
            return _not_open(rec)
        try:
            done = await access_request.close_window(state, rec)
        except access_broker.BrokerError as exc:
            return _close_said(exc)
    _press_wrote(request)
    return access_request.public(done)


# ---------------------------------------------------------------------------
# One-time wake-ups held by the server (2026-12-15): set by the schedule_wakeup tool, listed and
# cancelled in the rail, fired by wakeups.WakeupLoop


class WakeupPost(BaseModel):
    """``POST /sessions/{id}/wakeups``: exactly one of ``at`` (ISO 8601) or ``in_minutes``."""

    model_config = ConfigDict(extra="forbid")

    at: StrictStr | None = Field(default=None, max_length=64)
    in_minutes: StrictInt | None = None
    note: StrictStr = Field(max_length=2000)


_WAKEUP_CODES = {422: ErrorCode.INVALID_INPUT, 409: ErrorCode.CONFLICT, 429: "rate_limited"}


@router.get("/sessions/{session_id}/wakeups", response_model=None)
async def list_wakeups(
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The chat's one-time wake-ups: waiting ones by time, then the ones cancelled or failed in
    the last day. Owner only, 404 otherwise (another owner's chat looks absent)."""
    conv = await _conversation(session_id)
    if conv is None or not await _may_write_session(user, session_id):
        return _not_found(f"no session {session_id}")
    rows = await asyncio.to_thread(wakeups.list_for, wakeups.shared_state(), conv.id)
    return {"wakeups": [wakeups.public(row) for row in rows]}


@router.post(
    "/sessions/{session_id}/wakeups",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_wakeup(
    session_id: Annotated[str, Path(max_length=120)],
    body: WakeupPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Set one wake-up in the chat (``schedule_wakeup``). Repeats every check the tool makes:
    the caller owns the chat (404 otherwise), the chat is not archived or handed off (409), the
    time and note pass :func:`wakeups.due_at` and :func:`wakeups.clean_note` (422), and the caps
    hold (409, or 429 for the daily create cap). Answers the record plus ``pending``, the
    chat's waiting wake-ups."""
    conv = await _conversation(session_id)
    if conv is None or not await _may_write_session(user, session_id):
        return _not_found(f"no session {session_id}")
    if conv.archived:
        return _error(409, ErrorCode.CONFLICT, f"This chat is archived. {wakeups.NOTHING}")
    if labels.label(conv.labels, labels.HANDOFF_TO):
        return _error(
            409,
            ErrorCode.CONFLICT,
            "This chat has handed off to a new lead; its waiting wake-ups moved there and the "
            f"new lead sets its own. {wakeups.NOTHING}",
        )
    now = time.time()
    zone = Settings.from_env().tz
    state = wakeups.shared_state()
    try:
        note = wakeups.clean_note(body.note)
        at = wakeups.due_at(body.at, body.in_minutes, now, zone)
        owner = await asyncio.to_thread(_owner_identity.owner, conv.id)
        rec = await asyncio.to_thread(
            functools.partial(
                wakeups.create,
                state,
                session_id=conv.id,
                owner=owner,
                at=at,
                note=note,
                zone=zone,
                now=now,
            )
        )
    except wakeups.WakeupRefused as exc:
        return _error(exc.status, _WAKEUP_CODES.get(exc.status, ErrorCode.CONFLICT), str(exc))
    wakeups.wake()
    rows = await asyncio.to_thread(wakeups.list_for, state, conv.id, now)
    return wakeups.public(rec) | {
        "pending": [wakeups.public(r) for r in rows if r["state"] in wakeups.OPEN]
    }


@router.delete(
    "/wakeups/{wake_id}",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the caller is the signed-in user
)
async def delete_wakeup(
    wake_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Cancel a waiting wake-up: it will not fire. Cancelling one already cancelled is a 200;
    one being posted (``posting``), fired or failed is a 409 naming its state; a cancel that
    cannot be saved is a 503. Unknown, and
    not the caller's to change, are the same 404."""
    state = wakeups.shared_state()
    rec = await asyncio.to_thread(wakeups.find, state, wake_id)
    if rec is None or not await _may_write_session(user, rec["session_id"]):
        return _not_found(f"no wake-up {wake_id}")
    outcome, now_rec = await asyncio.to_thread(wakeups.cancel, state, wake_id)
    if outcome == "missing" or now_rec is None:
        return _not_found(f"no wake-up {wake_id}")
    if outcome == "cancelled":
        return wakeups.public(now_rec)
    if outcome == "unsaved":
        return _error(
            503,
            ErrorCode.INTERNAL_ERROR,
            "The server could not save the cancel, so the wake-up still stands. Try again.",
            state="pending",
        )
    if outcome == "posting":
        message = "It is being posted now and cannot be stopped."
    elif outcome == "fired":
        message = "It already fired, so there is nothing to cancel."
    else:
        why = now_rec.get("reason") or "no reason given"
        message = f"It already failed ({why}), so it will not fire."
    return _error(409, ErrorCode.CONFLICT, message, state=outcome)


# ---------------------------------------------------------------------------
# The answer queue (round 4 S1.2, 2026-12-11): acts recorded now, posted as one message later


async def _queue_act(
    session_id: str,
    item_id: str,
    kind: str,
    line: str,
    extra: dict[str, Any],
    *,
    same: Callable[[dict[str, Any]], bool],
) -> dict[str, Any] | JSONResponse:
    """Queue one act of the owner and answer ``queued``. The same act again is a 200 with the
    same entry; a different act on an item already queued is a 409 (Undo it first)."""
    try:
        # The state file's lock and JSON stay off the event loop, as every other state touch.
        entry, created = await asyncio.to_thread(
            answer_queue.enqueue,
            cards.shared_state(),
            session_id=session_id,
            item_id=item_id,
            kind=kind,
            line=line,
            extra=extra,
        )
    except answer_queue.QueueFull as exc:
        return _error(409, ErrorCode.CONFLICT, f"{exc}; wait for the chat to take them.")
    if not created and not same(entry):
        return _error(
            409,
            ErrorCode.CONFLICT,
            "that item already has a queued act; undo it before changing it",
        )
    answer_queue.wake()
    return {
        "ok": True,
        "queued": True,
        "queue_id": entry["id"],
        "session_id": session_id,
        "item_id": item_id,
        "message": line,
    }


@router.post(
    "/queue/{queue_id}/undo",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def undo_queued(
    queue_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Take a queued answer, dismissal or step Done back: the item is open again at once.

    Browser callers only, in a chat the caller may write. 404 for an unknown or already
    delivered act, 409 while its message is being posted."""
    state = cards.shared_state()
    entry = await asyncio.to_thread(answer_queue.find, state, queue_id)
    if entry is None or not await _may_write_session(user, entry["session_id"]):
        return _not_found(f"no queued act {queue_id}")
    outcome, _ = await asyncio.to_thread(answer_queue.undo, state, queue_id)
    if outcome == "sending":
        return _error(409, ErrorCode.CONFLICT, "that act is being sent now and cannot be undone")
    if outcome != "ok":
        return _not_found(f"no queued act {queue_id}")
    return {"ok": True, "item_id": entry["item_id"], "session_id": entry["session_id"]}


async def _may_type_in(user: str | None, session_id: str) -> bool:
    """Whether the caller may send messages in *session_id* (edit access, as upstream's events
    route asks). Always true on a single-user runtime; any failure is a no."""
    from omnigent.server.auth import LEVEL_EDIT

    who = _acl_user(user)
    if who is None:
        return True
    try:
        return await asyncio.to_thread(_has_level, who, session_id, LEVEL_EDIT)
    except Exception:  # noqa: BLE001 (cannot tell, so no)
        _logger.warning("session edit check failed for %s", session_id, exc_info=True)
        return False


_HELD_NOT_SAVED = "the server could not save that (its disk refused the write); try again"


@router.get("/held", response_model=None)
async def held_messages_of(
    session_id: Annotated[str, Query(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
    sent: Annotated[list[str] | None, Query(max_length=held_messages.MAX_LINES)] = None,
) -> dict[str, Any] | JSONResponse:
    """The caller's own messages the server keeps for a chat
    (:mod:`ae_omni_policies.held_messages`), oldest first: ``held`` waits for the owner's press,
    ``releasing`` goes out now, ``returned`` waits for a message box. Browser callers only, in a
    chat the caller may type in; nobody, the owner and an admin included, sees another person's.
    ``delivered`` names those of the stable ids in *sent* that went in: gone from ``held`` can
    also mean taken back or dismissed."""
    if not await _may_type_in(user, session_id):
        return _not_found(f"no chat {session_id}")
    held = await asyncio.to_thread(held_messages.for_session, session_id, user)
    # Read after the lines: one that goes in between is in both, never in neither.
    return {"held": held, "delivered": held_messages.delivered(sent or [])}


class HeldTakeBody(BaseModel):
    """``POST /held/{id}/take``: nothing to claim, or the claim to renew."""

    take_id: str | None = Field(default=None, max_length=64)


class HeldAckBody(BaseModel):
    """``POST /held/{id}/ack``: the lines to delete, and the claim they belong to. Without
    ``take_id`` only unsure lines go, the ones a person dismissed."""

    line_ids: list[Annotated[str, Field(max_length=64)]] = Field(
        min_length=1, max_length=held_messages.MAX_LINES + 1
    )
    take_id: str | None = Field(default=None, max_length=64)


@router.post(
    "/held/{hold_id}/take",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def take_held(
    hold_id: Annotated[str, Path(max_length=64)],
    body: HeldTakeBody,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Claim the caller's lines of a returned message for this device, for one minute, or renew
    the claim ``take_id``. ``{"hold", "take_id", "taken_before"}``; ``taken_before`` is true when
    an earlier claim was never acknowledged. 404 when the caller has no line there, 409 while it
    still waits, another claim is younger than a minute or ``take_id`` is no longer the claim, 503
    when the disk refused the write."""
    hold = await asyncio.to_thread(held_messages.get, cards.shared_state(), hold_id)
    if (
        hold is None
        or not any(line["user"] == user for line in hold["lines"])
        or not await _may_type_in(user, hold["session_id"])
    ):
        return _not_found(f"no held message {hold_id}")
    try:
        taken = await asyncio.to_thread(
            held_messages.take, cards.shared_state(), hold_id, user, body.take_id
        )
    except held_messages.NotSaved:
        return _error(503, "not_saved", _HELD_NOT_SAVED)
    if taken is None:
        return _error(409, ErrorCode.CONFLICT, "that message is not free to take back now")
    return taken


@router.post(
    "/held/{hold_id}/ack",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def ack_held(
    hold_id: Annotated[str, Path(max_length=64)],
    body: HeldAckBody,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """The caller's lines ``line_ids`` are in a message box, or were dismissed: delete them.
    Repeating it is harmless, and lines that are not the caller's are left alone. 404 when the
    caller may not type in the chat, 409 when the claim is another's or the message still waits,
    503 when the disk refused the write and the lines are still there."""
    hold = await asyncio.to_thread(held_messages.get, cards.shared_state(), hold_id)
    if hold is None:
        return {"ok": True}
    if not await _may_type_in(user, hold["session_id"]):
        return _not_found(f"no held message {hold_id}")
    try:
        done = await asyncio.to_thread(
            held_messages.ack,
            cards.shared_state(),
            hold_id,
            user,
            body.line_ids,
            body.take_id,
        )
    except held_messages.NotSaved:
        return _error(503, "not_saved", _HELD_NOT_SAVED)
    if not done:
        return _error(409, ErrorCode.CONFLICT, "that message is not this device's to delete")
    return {"ok": True}


@router.get("/start-card", response_model=None)
async def start_card_of(
    session_id: Annotated[str, Query(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """What the swap card above the message box shows while the slot limit asks about a chat's
    first message (session limit step 6, 2026-12-18): ``on`` (the ``AE_START_CARD`` switch),
    ``limit`` and ``used`` from the one count, and ``chats``, the caller's chats at work, oldest
    first, as ``{id, title, why}``. ``others`` counts the ones of other users, never named."""
    if not await _may_type_in(user, session_id):
        return _not_found(f"no chat {session_id}")
    if not start_card.enabled():
        return {"on": False}
    who = _acl_user(user)
    rows, rules, mine = await asyncio.gather(
        asyncio.to_thread(sessions.list_top_level),
        asyncio.to_thread(slot_limit.resolve),
        _own_session_ids(who),
    )
    rows = await asyncio.to_thread(sessions.drop_orphan_side_chats, rows)
    count = await asyncio.to_thread(sessions.slot_count, rows, helpers_count=rules.helpers_count)
    shown, others = await asyncio.to_thread(start_card.chats, rows, count, mine)
    return {
        "on": True,
        "limit": rules.limit,
        "used": count.used,
        "others": others,
        "chats": shown,
    }


class StartPress(BaseModel):
    """``POST /held/{id}/start``: the swap card's press."""

    model_config = ConfigDict(extra="forbid")

    answer: Literal["start", "park", "not_now"]
    park_id: str | None = Field(default=None, max_length=64)


@router.post(
    "/held/{hold_id}/start",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def press_start_card(
    request: Request,
    hold_id: Annotated[str, Path(max_length=64)],
    body: StartPress,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Answer the swap card (2026-12-18). ``start`` lets the held message in past the limit;
    ``park`` first sets ``park_id`` to parked through ``PATCH /v1/sessions/{id}``, as the caller,
    then lets it in; ``not_now`` gives the words back to the box of whoever typed them.

    Once per card: a second press, from this device or another, is a 409 that changes nothing,
    and no second chat is parked. The chat to park is written on the hold, on disk, before the
    park, so a press after a restart reuses it instead of parking another (2026-12-18, review).
    A 409 carries ``same: true`` when the card was already answered the way this press asks
    (the page takes it as done); any other 409 is a refusal and the page shows its message.
    404 when the caller may not type in the chat or may not set ``park_id``'s status, 409 when
    the card no longer waits, the switch is off or ``park_id`` holds no slot now, 502 when the
    park did not take (the card stays), 503 when the record of the park did not reach the disk."""
    if not start_card.enabled():
        return _error(409, ErrorCode.CONFLICT, "The start card is switched off on the server.")
    state = cards.shared_state()
    hold = await asyncio.to_thread(held_messages.get, state, hold_id)
    # A delivered message's hold is gone; its recorded answer still tells a repeat press.
    book = (
        None
        if hold is not None
        else await asyncio.to_thread(held_messages.answered_as, state, hold_id)
    )
    chat = hold["session_id"] if hold is not None else (book or {}).get("session_id")
    if not isinstance(chat, str) or not await _may_type_in(user, chat):
        return _not_found(f"no held message {hold_id}")
    park = body.park_id if body.answer == "park" else None
    if body.answer == "park" and (not park or park == chat):
        return _error(422, ErrorCode.INVALID_INPUT, "Park it needs another chat's id")
    if park is not None and (
        await _conversation(park) is None or not await _may_write_session(user, park)
    ):
        return _not_found(f"no chat {park}")
    async with _card_locks.hold(f"start:{hold_id}"):
        hold = await asyncio.to_thread(held_messages.get, state, hold_id)
        book = await asyncio.to_thread(held_messages.answered_as, state, hold_id)
        if hold is None:
            if book is not None and book["key"] == (f"park:{park}" if park else body.answer):
                return _error(
                    409,
                    ErrorCode.CONFLICT,
                    "This message was answered that way already.",
                    same=True,
                )
            return _error(409, ErrorCode.CONFLICT, "This message was answered already.")
        recorded = hold.get("park_id")
        reused = park is not None and bool(recorded)
        if reused and not await _still_parkable(str(recorded)):
            # It left work another way since (2026-12-18, fix check): parking it frees nothing.
            await asyncio.to_thread(held_messages.forget_park, state, hold_id, str(recorded))
            reused = False
        if reused:
            park = str(recorded)
        key = f"park:{park}" if park else body.answer
        # The answer is on the hold too, so a restart still tells a repeat from another answer.
        earlier = start_card.pressed_as(hold_id) or (book or {}).get("key") or hold.get("answered")
        if earlier is not None or hold["state"] != held_messages.HELD:
            if earlier == key:
                return _error(
                    409,
                    ErrorCode.CONFLICT,
                    "This message was answered that way already.",
                    same=True,
                )
            return _error(409, ErrorCode.CONFLICT, "This message was answered already.")
        if not held_messages.card_open(hold_id):
            return _error(409, ErrorCode.CONFLICT, "This message is not waiting for a start now.")
        if park is not None and not reused and park not in await _slot_holders():
            return _error(
                409,
                ErrorCode.CONFLICT,
                "That chat is no longer at work; the card has been refreshed.",
            )
        if not start_card.press(hold_id, key):
            return _error(409, ErrorCode.CONFLICT, "This message was answered already.")
        note = None
        if park is not None:
            parked = await _park_for_start(request, state, hold_id, park, reused)
            if isinstance(parked, JSONResponse):
                return parked
            if reused:
                note = "The chat parked for this message before was kept; no other was parked."
        action = "decline" if body.answer == "not_now" else "accept"
        # Recorded before the card is settled: delivering the message drops the hold
        # (PR 964 fix round 1).
        await asyncio.to_thread(held_messages.note_answer, state, hold_id, key)
        if not held_messages.settle_card(hold_id, action):
            # Taken back either way: the card did not take this answer, and a parked chat's
            # press must still finish after a restart.
            await asyncio.to_thread(held_messages.forget_answer, state, hold_id)
            if park is None:
                start_card.unpress(hold_id)
                return _error(409, ErrorCode.CONFLICT, "This message was answered already.")
            # The chat is parked: the press stands, so no second device parks another. The card
            # was answered meanwhile (the count dropped, say), so the message goes in anyway.
            note = "The message was let in already; the chat stays parked."
    answer: dict[str, Any] = {"ok": True, "answer": body.answer, "parked": park}
    if note is not None:
        answer["note"] = note
    return answer


async def _slot_holders() -> set[str]:
    """Ids of the chats holding a slot now, by the one count the start card shows."""
    rows, rules = await asyncio.gather(
        asyncio.to_thread(sessions.list_top_level), asyncio.to_thread(slot_limit.resolve)
    )
    rows = await asyncio.to_thread(sessions.drop_orphan_side_chats, rows)
    count = await asyncio.to_thread(sessions.slot_count, rows, helpers_count=rules.helpers_count)
    return {row.id for row in count.working if row.id in count.held}


async def _still_parkable(session_id: str) -> bool:
    """Whether a chat recorded for Park it may still be reused: it holds a slot, or it is parked
    already (the park took before an error, so parking it again changes nothing)."""
    if session_id in await _slot_holders():
        return True
    conv = await _conversation(session_id)
    return conv is not None and labels.status_of(conv.labels) == labels.PARKED


async def _park_for_start(
    request: Request,
    state: cards.CardsState,
    hold_id: str,
    park: str,
    reused: bool,
    *,
    store: Any = held_messages,
    press_id: str | None = None,
) -> JSONResponse | None:
    """Write the park on the hold, then park the chat; a response when it failed (the press is
    taken back). A park already recorded is set again, which changes nothing when it took.
    *store* keeps the record (:mod:`held_messages`, or :mod:`start_requests` for a start card
    from a chat, whose press is *press_id*)."""
    pid = press_id or hold_id
    if not reused:
        try:
            before = await asyncio.to_thread(store.note_park, state, hold_id, park)
        except held_messages.NotSaved:
            start_card.unpress(pid)
            return _error(503, "not_saved", _HELD_NOT_SAVED)
        if before is not None and before != park:
            start_card.unpress(pid)
            return _error(409, ErrorCode.CONFLICT, "Another chat was parked for this message.")
    path = f"/v1/sessions/{quote(park, safe='')}"
    try:
        patched = await _loopback(
            request, "PATCH", path, {"labels": {labels.STATUS: labels.PARKED}}
        )
    except httpx.HTTPError as exc:
        # The park may have taken: keep its record, so a retry parks this chat again, no other.
        start_card.unpress(pid)
        reason = _transport_failure(exc, "parking a chat for the start card")
        return _error(502, ErrorCode.INTERNAL_ERROR, f"Not parked: {reason}")
    if patched.status_code >= 300:
        start_card.unpress(pid)
        if not reused:
            await asyncio.to_thread(store.forget_park, state, hold_id, park)
        return _error(
            502,
            ErrorCode.INTERNAL_ERROR,
            f"Not parked: the server answered {patched.status_code}. Try again.",
        )
    return None


async def _may_press_start(user: str | None, record: dict[str, Any]) -> bool:
    """Whether *user* may see and answer a start card: only the person who asked, and only while
    they own the asking chat (PR 964 fix round 1). The saved start runs as whoever presses, so
    an edit collaborator or an admin pressing it would start the asker's brief under their own
    hosts, workspaces and logins. Always true on a single-user runtime."""
    return _acl_user(user) == _acl_user(record.get("user")) and await _may_write_session(
        user, record["session_id"]
    )


@router.get("/start-requests/{request_id}", response_model=None)
async def start_request_facts(
    request_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """What the start card in the asking chat shows (session limit step 7, 2026-12-18): the
    chat to start by ``title``, ``waiting`` (``false`` once answered), and ``limit``, ``used``,
    ``others`` and ``chats`` as ``GET /v1/ae/start-card`` gives them, without the asking chat
    (it cannot be parked for its own start). 404 for anyone but the asker who owns that chat."""
    record = await asyncio.to_thread(start_requests.get, cards.shared_state(), request_id)
    if record is None or not await _may_press_start(user, record):
        return _not_found(f"no start card {request_id}")
    if record["state"] != start_requests.WAITING:
        return {"waiting": False, "title": record["title"]}
    who = _acl_user(user)
    rows, rules, mine = await asyncio.gather(
        asyncio.to_thread(sessions.list_top_level),
        asyncio.to_thread(slot_limit.resolve),
        _own_session_ids(who),
    )
    rows = await asyncio.to_thread(sessions.drop_orphan_side_chats, rows)
    count = await asyncio.to_thread(sessions.slot_count, rows, helpers_count=rules.helpers_count)
    shown, others = await asyncio.to_thread(start_card.chats, rows, count, mine)
    return {
        "waiting": True,
        "title": record["title"],
        "limit": rules.limit,
        "used": count.used,
        "others": others,
        "chats": [chat for chat in shown if chat["id"] != record["session_id"]],
    }


@router.post(
    "/start-requests/{request_id}/press",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def press_start_request(
    request: Request,
    request_id: Annotated[str, Path(max_length=64)],
    body: StartPress,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Answer a start card from a chat (session limit step 7, 2026-12-18). ``start`` starts the
    saved ``create_session`` past the limit; ``park`` first parks ``park_id`` as
    ``POST /held/{id}/start`` does; ``not_now`` drops it. Each leaves a server note for the
    asking chat (the new chat's link, or that it was declined) on the record until it posted.

    Once per card, the swap card's rules: one press under a lock, a repeat of the settled answer
    is a 409 with ``same: true``, any other a plain 409. The start keeps its session key, so a
    retry after a failure or a restart finds the chat it started instead of a second, and posts
    its brief when the first try made the chat but not the brief. 404 for anyone but the asker
    who owns the asking chat, or when ``park_id``'s status may not be set; 409 when the card no
    longer waits or ``park_id`` holds no slot; 502 when the park, the start or the brief did not
    take (the card stays); 503 when a record did not reach the disk."""
    state = cards.shared_state()
    record = await asyncio.to_thread(start_requests.get, state, request_id)
    if record is None or not await _may_press_start(user, record):
        return _not_found(f"no start card {request_id}")
    park = body.park_id if body.answer == "park" else None
    if body.answer == "park" and (not park or park == record["session_id"]):
        return _error(422, ErrorCode.INVALID_INPUT, "Park it needs another chat's id")
    if park is not None and (
        await _conversation(park) is None or not await _may_write_session(user, park)
    ):
        return _not_found(f"no chat {park}")
    press_id = start_requests.PRESS_PREFIX + request_id
    async with _card_locks.hold(f"start:{press_id}"):
        record = await asyncio.to_thread(start_requests.get, state, request_id)
        if record is None:
            return _error(409, ErrorCode.CONFLICT, "This start was answered already.")
        recorded = record.get("park_id")
        reused = park is not None and bool(recorded)
        if reused and not await _still_parkable(str(recorded)):
            await asyncio.to_thread(start_requests.forget_park, state, request_id, str(recorded))
            reused = False
        if reused:
            park = str(recorded)
        key = f"park:{park}" if park else body.answer
        earlier = start_card.pressed_as(press_id) or record.get("answered")
        if earlier is not None or record["state"] != start_requests.WAITING:
            if earlier == key:
                return _error(
                    409, ErrorCode.CONFLICT, "This start was answered that way already.", same=True
                )
            return _error(409, ErrorCode.CONFLICT, "This start was answered already.")
        if park is not None and not reused and park not in await _slot_holders():
            return _error(
                409,
                ErrorCode.CONFLICT,
                "That chat is no longer at work; the card has been refreshed.",
            )
        if not start_card.press(press_id, key):
            return _error(409, ErrorCode.CONFLICT, "This start was answered already.")
        if body.answer == "not_now":
            text = start_requests.declined_note(record["title"])
            if not await asyncio.to_thread(
                start_requests.settle, state, request_id, key, note=text
            ):
                # Undone in the store: the card stays, and the chat is told nothing yet.
                start_card.unpress(press_id)
                return _error(503, "not_saved", _HELD_NOT_SAVED)
            _note_start_card(request.app, request_id)
            return {"ok": True, "answer": body.answer, "parked": None}
        if park is not None:
            parked = await _park_for_start(
                request, state, request_id, park, reused, store=start_requests, press_id=press_id
            )
            if isinstance(parked, JSONResponse):
                return parked
        started = await _start_for_card(request, state, record, user)
        if isinstance(started, JSONResponse):
            start_card.unpress(press_id)
            return started
        session_id, path = started
        try:
            saved = await asyncio.to_thread(
                start_requests.settle,
                state,
                request_id,
                key,
                started_id=session_id,
                note=start_requests.started_note(record["title"], session_id, path),
            )
            if not saved:
                # The chat exists and memory holds the answer; after a restart the session key
                # finds the chat, so nothing starts twice.
                _logger.warning("start card %s: the start did not reach the disk", request_id)
            _note_start_card(request.app, request_id)
        except Exception:  # noqa: BLE001 (the chat exists; the next press settles the card)
            _logger.warning("start card %s: settling failed", request_id, exc_info=True)
            start_card.unpress(press_id)
            return _error(
                503,
                "not_saved",
                f"Started as {path}, but the card was not updated. Press Start it again.",
            )
    return {
        "ok": True,
        "answer": body.answer,
        "parked": park,
        "session_id": session_id,
        "path": path,
    }


async def _start_for_card(
    request: Request, state: cards.CardsState, record: dict[str, Any], user: str | None
) -> tuple[str, str] | JSONResponse:
    """Start a start card's saved ``create_session`` past the limit, and see its brief in:
    ``(session_id, path)``, or the 502 for the card. The chat is written on the record before
    its brief, so a retry that finds the chat through its session key posts a brief the first
    try did not get through, once (PR 964 fix round 1)."""
    request_id = record["id"]

    async def remember(session_id: str) -> None:
        try:
            await asyncio.to_thread(start_requests.note_started, state, request_id, session_id)
        except Exception:  # noqa: BLE001 (raising here would keep the brief back)
            _logger.warning("start card %s: could not record its chat", request_id, exc_info=True)

    try:
        asked = SessionRequest.model_validate({**record["body"], "ride_unparked": True})
        started = await _start_session(request, asked, user, on_created=remember)
    except Exception:  # noqa: BLE001 (the card must stay pressable after any failure)
        _logger.warning("start card %s: the start failed", request_id, exc_info=True)
        started = None
    session_id = started.get("session_id") if isinstance(started, dict) else None
    if not isinstance(session_id, str):
        made = await asyncio.to_thread(start_requests.get, state, request_id)
        if made is not None and made.get("started_id") and not made.get("brief_posted"):
            # The chat exists without its brief: the next press finds it and sends the brief.
            return _error(
                502,
                CODE_BRIEF_NOT_POSTED,
                f"The chat was made (/c/{made['started_id']}) but its brief did not go in. "
                "Press Start it again to send it.",
            )
        reason = _start_failure(started)
        return _error(502, ErrorCode.INTERNAL_ERROR, f"Not started: {reason}")
    path = str(started.get("path") or f"/c/{session_id}")
    if not started.get("existing"):
        await asyncio.to_thread(start_requests.note_brief, state, request_id)
        return session_id, path
    now = await asyncio.to_thread(start_requests.get, state, request_id)
    if now is None or now.get("started_id") != session_id or now.get("brief_posted", True):
        return session_id, path
    try:
        posted = await _loopback(
            request, "POST", f"/v1/sessions/{session_id}/events", _message(asked.brief)
        )
        failure = _post_failure(posted)
    except httpx.HTTPError as exc:
        failure = _transport_failure(exc, "posting the brief")
    if failure is not None:
        return _error(
            502,
            CODE_BRIEF_NOT_POSTED,
            f"The chat was made ({path}) but its brief did not go in: {failure}. "
            "Press Start it again to send it.",
        )
    await asyncio.to_thread(start_requests.note_brief, state, request_id)
    return session_id, path


def _start_failure(started: Any) -> str:
    """The words of a start that did not take, for the card."""
    if isinstance(started, JSONResponse):
        try:
            error = json.loads(bytes(started.body)).get("error") or {}
        except ValueError:
            error = {}
        message = error.get("message") if isinstance(error, dict) else None
        if isinstance(message, str) and message:
            return message
        return f"the server answered {started.status_code}. Try again."
    return "the server could not start it. Try again."


# A task created with asyncio.create_task is only weakly held; keep it until done.
_start_card_notes: set[asyncio.Task[Any]] = set()
# Records whose note is being posted now, so one process never posts one twice at once.
_start_notes_flying: set[str] = set()
# When the waiting list last looked for owed notes, and the least time between two looks.
_start_notes_pass = {"at": 0.0}
START_NOTES_PASS_S = 60.0


async def _send_start_note(app: Any, request_id: str) -> None:
    """Post a start card's owed server note into the asking chat, once per try window; the
    record keeps it owed until it posted (PR 964 fix round 1)."""
    if request_id in _start_notes_flying:
        return
    _start_notes_flying.add(request_id)
    try:
        state = cards.shared_state()
        record = await asyncio.to_thread(start_requests.claim_note, state, request_id)
        if record is None:
            return
        chat = record["session_id"]
        try:
            said = await merge_watch.post_live(app, _owner_identity, chat, record["note_text"])
        except Exception:  # noqa: BLE001 (a later pass tries again)
            _logger.warning("start card: the note into %s failed", chat, exc_info=True)
            return
        if said == "retry":
            _logger.warning("start card: the note into %s did not post; tried again later", chat)
            return
        if said != "posted":
            _logger.info("start card: the note into %s was dropped (%s)", chat, said)
        await asyncio.to_thread(start_requests.note_done, state, request_id)
    finally:
        _start_notes_flying.discard(request_id)


def _note_start_card(app: Any, request_id: str) -> None:
    """Post a start card's server note after the answer: a chat that has to start its runner
    first may take minutes."""
    task = asyncio.create_task(_send_start_note(app, request_id))
    _start_card_notes.add(task)
    task.add_done_callback(_start_card_notes.discard)


async def retry_start_notes(app: Any, *, force: bool = False) -> int:
    """Try every owed start card note again (at boot, and from the waiting list at most once a
    :data:`START_NOTES_PASS_S`); the number tried."""
    now = time.monotonic()
    if not force and now - _start_notes_pass["at"] < START_NOTES_PASS_S:
        return 0
    _start_notes_pass["at"] = now
    owed = await asyncio.to_thread(start_requests.notes_owed, cards.shared_state())
    for request_id in owed:
        _note_start_card(app, request_id)
    return len(owed)


@contextlib.asynccontextmanager
async def _start_notes_lifespan(app: Any) -> AsyncIterator[None]:
    """At boot, post the start card notes a restart cut off (after a pause, so the server is up
    to take them)."""

    async def later() -> None:
        await asyncio.sleep(30)
        try:
            await retry_start_notes(app, force=True)
        except Exception:  # noqa: BLE001 (the waiting list tries again)
            _logger.warning("start card: the boot pass over owed notes failed", exc_info=True)

    task = asyncio.create_task(later())
    try:
        yield
    finally:
        task.cancel()


#: No routes: included for its lifespan, which posts owed start card notes at boot.
start_notes_lifespan_router = APIRouter(lifespan=_start_notes_lifespan)


async def queue_still_open(entry: dict[str, Any]) -> bool:
    """Whether a queued act's item still waits (the chat, a typed line or a close may have
    settled it meanwhile); the driver leaves a settled item's line out of the message.

    An answer still goes out when the chat itself closed the card after it was given
    (2026-12-16): the chat never saw that answer, and dropping it lost the owner's words without
    a trace."""
    try:
        if entry["kind"] == "step":
            step, _ = await asyncio.to_thread(
                progress.find_step,
                progress.shared_state(),
                entry["session_id"],
                entry["step_id"],
            )
            return step is not None and step["state"] not in ("done", "dropped", "parked")
        card = await asyncio.to_thread(cards.get_card, cards.shared_state(), entry["item_id"])
        if card is None:
            return False
        unseen = entry["kind"] == "answer" and card["closed_by"] == "agent"
        return cards.can_answer(card) or (unseen and card["answered_at"] is None)
    except Exception:  # noqa: BLE001 (send it: a repeated line is harmless, a lost one is not)
        _logger.warning("queue: could not check %s", entry.get("item_id"), exc_info=True)
        return True


async def queue_apply(entry: dict[str, Any]) -> None:
    """Record a queued act on its card or step after its line went out."""
    session_id = entry["session_id"]
    if entry["kind"] == "step":
        async with _card_locks.hold(f"step:{session_id}:{entry['step_id']}"):
            await asyncio.to_thread(
                progress.dismiss_step,
                progress.shared_state(),
                session_id,
                entry["step_id"],
                entry["step_name"],
                entry["reason"],
                time.time(),
                done=entry.get("as") == "done",
            )
        _progress_facts.forget(session_id)
        return
    card_id = entry["item_id"]
    state = cards.shared_state()
    async with _card_locks.hold(card_id):
        if entry["kind"] == "answer":
            outcome = await asyncio.to_thread(
                cards.settle, state, card_id, answer=entry["answer"], delivery="queue"
            )
        else:
            outcome = await asyncio.to_thread(
                cards.settle, state, card_id, closed_by="user", reason=entry["reason"]
            )
        await _freeze_steps(session_id, card_id, outcome)
    _progress_facts.forget(session_id)


async def queue_chat_stopped(session_id: str) -> bool:
    """Whether the chat is stopped (failed), for the 30 minute return of queued acts."""
    conv = await _conversation(session_id)
    return conv is not None and bool(
        await asyncio.to_thread(your_move.failed_conversations, [conv])
    )


def _split_queued(
    items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(open items, queued items)``: an item whose act sits in the answer queue is listed apart
    as ``state: "queued"`` and counts nowhere; an open one that came back carries
    ``queue_error``.

    The items were read earlier, and a slow list takes seconds: a card answered since then still
    reads open here. So the cards are read again, after the queue (an entry leaves the queue only
    once its card is settled), and a card that is no longer open is dropped."""
    state = cards.shared_state()
    queued_by_item, notes = answer_queue.by_item(state)
    still_open = {c["id"] for c in cards.open_cards(state)}
    open_items: list[dict[str, Any]] = []
    queued: list[dict[str, Any]] = []
    for item in items:
        if ":" not in item["id"] and item["id"] not in still_open:  # every other id has a prefix
            continue
        entry = queued_by_item.get(item["id"])
        if entry is not None and item["kind"] not in ("prompt", "stuck", "merge", "stopped"):
            item["state"] = "queued"
            item["queue_id"] = entry["id"]
            item["queued_line"] = entry["line"]
            item["queued_at"] = entry["queued_at"]
            item["queued_act"] = entry["kind"]
            queued.append(item)
            continue
        item["state"] = "open"
        note = notes.get(item["id"])
        if note:
            item["queue_error"] = note["text"]
        open_items.append(item)
    return open_items, queued


@router.post(
    "/steps/dismiss",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def dismiss_step(
    body: StepDismiss, user: Annotated[str | None, Depends(require_browser_caller)]
) -> dict[str, Any] | JSONResponse:
    """Clear a progress step from the waiting list, with why, and hand back the line that
    tells the chat (2026-12-10). The step stays dropped through later ``set_progress`` writes
    until its id or name changes. The same reason again is a 200."""
    session_id, step_id = body.session_id, body.step_id
    state = progress.shared_state()
    missing = f"no step {step_id} in session {session_id}"
    async with _card_locks.hold(f"step:{session_id}:{step_id}"):
        conv = await _conversation(session_id)
        if conv is None or not await _may_write_session(user, session_id):
            return _not_found(missing)
        step, tomb = await asyncio.to_thread(progress.find_step, state, session_id, step_id)
        if step is None:
            return _not_found(missing)
        done = {"ok": True, "message": cards.step_dismiss_text(step["name"], step_id, body.reason)}
        settled = _error(409, ErrorCode.CONFLICT, "that step was already settled", settled=True)
        if step["state"] in ("done", "dropped", "parked"):
            held_as = (tomb or {}).get("state") or "dropped"
            same = (
                step["state"] == held_as
                and held_as == body.as_
                and tomb
                and tomb.get("reason") == body.reason
            )
            return done if same else settled
        refused = await _owner_answer_refusal(
            conv, session_id, user, bring_back=body.deliver == "queue"
        )
        if refused is not None:
            return refused
        if body.deliver == "queue":
            return await _queue_act(
                session_id,
                f"step:{session_id}:{step_id}",
                "step",
                done["message"],
                {
                    "step_id": step_id,
                    "step_name": step["name"],
                    "reason": body.reason,
                    "as": body.as_,
                },
                same=lambda held: (held.get("reason"), held.get("as")) == (body.reason, body.as_),
            )
        if not await asyncio.to_thread(
            progress.dismiss_step,
            state,
            session_id,
            step_id,
            step["name"],
            body.reason,
            time.time(),
            done=body.as_ == "done",
        ):
            return _error(409, ErrorCode.CONFLICT, "that step was settled or renamed; reload")
    _progress_facts.forget(session_id)
    return done


class StoppedDismiss(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=120)


@router.post(
    "/stopped/dismiss",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def dismiss_stopped(
    body: StoppedDismiss, user: Annotated[str | None, Depends(require_browser_caller)]
) -> dict[str, Any] | JSONResponse:
    """The owner clears a stopped chat from the list, the brief and the master alerts
    (round 4 S1.6, 2026-12-11). Kept in the server's own store (:mod:`stop_dismissals`), keyed by
    the chat and this failure, so a chat that fails again shows again. Browser callers only, the
    same checks as the step dismiss: an agent cannot clear its own failure. A chat that is not
    stopped is a 409; one the caller may not write to is a 404."""
    session_id = body.session_id
    conv = await _conversation(session_id)
    if conv is None or not await _may_write_session(user, session_id):
        return _not_found(f"no session {session_id}")
    if not await asyncio.to_thread(sessions.is_failed, conv):
        return _error(409, ErrorCode.CONFLICT, "that chat is not stopped")
    episode = await asyncio.to_thread(your_move.episode_key, conv)
    await asyncio.to_thread(
        stop_dismissals.dismiss,
        cards.shared_state(),
        conv.id,
        episode,
        conv.updated_at or conv.created_at,
    )
    your_move.forget_answer()
    _waiting_cache.clear()
    return {"ok": True, "session_id": conv.id}


PROGRESS_NOTE = (
    "the answer is posted and the card is settled, but the step that waits on it could not be "
    "updated now; it ticks done on the next progress read"
)


async def _freeze_steps(session_id: str, card_id: str, outcome: str) -> str | None:
    """Keep the progress steps that name a just-settled card done in the stored record, so the
    tick outlives the card record (dropped after 48 hours or by the cap). Never raises: the
    answer is already posted, so a failure answers :data:`PROGRESS_NOTE` (the next progress
    read still ticks the step from the settled card) and the route stays a 200."""
    if outcome != "ok":
        return None
    try:
        settled = await asyncio.to_thread(
            cards.settled_cards, cards.shared_state(), None, session_id
        )
        when = settled.get(card_id) or time.time()
        card = await asyncio.to_thread(cards.get_card, cards.shared_state(), card_id) or {}
        ids = await asyncio.to_thread(cards.leading_to, cards.shared_state(), card_id)
        # An answer to a replaced card reached the card carrying it (:func:`cards.settle`),
        # however long the chain X to Y to Z: follow it to the last card (2026-12-11).
        hops = 0
        answered = bool(card.get("answered_at"))
        while answered and card.get("replaced_by") and hops < cards.MAX_CHAIN:
            hops += 1
            newer = card["replaced_by"]
            ids += await asyncio.to_thread(cards.leading_to, cards.shared_state(), newer)
            card = await asyncio.to_thread(cards.get_card, cards.shared_state(), newer) or {}
        for named in dict.fromkeys(ids):
            await asyncio.to_thread(
                progress.freeze_card_steps, progress.shared_state(), session_id, named, when
            )
    except Exception:  # noqa: BLE001 (the answer is posted; do not turn it into a 500)
        _logger.warning("cards: could not freeze the steps of card %s", card_id, exc_info=True)
        return PROGRESS_NOTE
    return None


OPEN_HERE_TEXT = 80


async def _answered_before_filing(session_id: str, card: Mapping[str, Any]) -> bool:
    """Whether the owner already wrote this vote card's line. Only a vote tag can be written
    before its card exists. Nothing closes: the agent reads the message and decides."""
    if card["kind"] != "vote" or not card["tag"]:
        return False
    marker = f"[vote {card['tag']}]"
    try:
        # A line that answered an earlier card of this tag is not about this one.
        settled = await asyncio.to_thread(
            cards.settled_cards, cards.shared_state(), None, session_id
        )
        since = card["asked_at"] - cards.SETTLED_KEEP_S
        for held_id, when in settled.items():
            held = await asyncio.to_thread(cards.get_card, cards.shared_state(), held_id)
            if held and held.get("tag") == card["tag"] and held.get("answered_at"):
                since = max(since, when)
        for item in await asyncio.to_thread(_delivered_items, session_id, since):
            if float(item.created_at or 0) <= since:
                continue
            if marker in card_markers.markers_in(progress.message_text(item.data)):
                if await _owners_words(session_id, item):
                    return True
    except Exception:  # noqa: BLE001 (a hint; the card is filed either way)
        _logger.warning("cards: could not look back in %s", session_id, exc_info=True)
    return False


@router.post(
    "/cards/{card_id}/restore",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def restore_card(
    card_id: Annotated[str, Path(max_length=64)],
    body: CardRestore,  # noqa: ARG001 (validated so only an empty JSON object passes)
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Reopen a card the agent replaced, within 10 minutes, and hand back the line that tells
    the chat the question still stands. Browser callers only, owner of the card's chat."""
    state = cards.shared_state()
    async with _card_locks.hold(card_id):
        card = await asyncio.to_thread(cards.get_card, state, card_id)
        if card is None:
            return _not_found(f"no question card {card_id}")
        session_id = card["session_id"]
        conv = await _conversation(session_id)
        if conv is None or not await _may_write_session(user, session_id):
            return _not_found(f"no question card {card_id}")
        refused = _takes_no_messages(conv, session_id, owner_answer=True)
        if refused is not None:
            return refused
        if await asyncio.to_thread(cards.restore, state, card_id) == "refused":
            return _error(
                409,
                ErrorCode.CONFLICT,
                "that question cannot be restored: it was not replaced, was answered, or was "
                "replaced more than 10 minutes ago",
            )
    _progress_facts.forget(session_id)
    return {"ok": True, "message": cards.restored_text(card)}


@router.post(
    "/sessions/{session_id}/cards",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_card(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    body: CardPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """File a question card for the session (``ask_later``). Owner only, like the progress one.

    A look card may carry ``pr`` (``{repo, number, sha}``, 2026-12-11): its Approve button
    then records the owner's look approval of that pull request at that head, which the merge
    gate reads (``look_approved``); it never merges. Filing is refused with 409 unless the pull
    request is open, ``sha`` is its head on GitHub now, and this session tracks it; the card
    stores GitHub's title, so the card shows what the server read, not the agent's words.
    """
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(
            403, ErrorCode.FORBIDDEN, f"only the owner can file a card in session {session_id}"
        )
    named = sorted(set(body.supersedes or []))
    if named:
        refused = _takes_no_messages(conv, session_id)
        if refused is not None:
            return refused
    # An answer already in the chat settles its card as answered, so it is not replaced.
    await settle_delivered(session_id, also=named)
    pictures, pictures_note = cards.usable_pictures(body.pictures)
    choice_pictures, choice_pictures_note = cards.usable_pictures(body.choice_pictures)
    pictures_note = pictures_note or choice_pictures_note
    page, page_note = cards.usable_page(body.page)
    merge_pr = None
    if body.pr is not None:
        try:
            merge_pr = cards.clean_merge_pr(body.pr.model_dump(), body.kind)
        except cards.CardInvalid as exc:
            return _error(422, ErrorCode.INVALID_INPUT, str(exc))
        checked = await _look_pull_refusal(request, session_id, merge_pr)
        if isinstance(checked, JSONResponse):
            return checked
        merge_pr["title"] = str(checked.get("title") or "")[:300]
        url = f"https://github.com/{merge_pr['repo']}/pull/{merge_pr['number']}"
        relationship = str(checked.get("_ae_relationship") or "inferred")
        read_at = checked.get("_ae_read_at")
        # A created claim widens a new floor only with GitHub's confirmation, passed to the
        # store as evidence; a definite no seeds Ask. An undecided claim (None: GitHub or the
        # scan budget could not answer) on an unseeded PR files no tracker here, so the scan
        # decides it next pass (no floor reads Ask meanwhile).
        answer = (
            await git_mode_created.confirm(
                session_id, url, git_mode_created.github_pull, pull=checked
            )
            if relationship == "created"
            else False
        )
        proven = answer is True
        undecided = False
        if answer is None:
            # Leave it for the scan only while the PR has no floor leads; an existing floor
            # takes the tracker now, undecided read as a no (the strict direction).
            try:
                undecided = url in await asyncio.to_thread(
                    git_mode.unseeded, git_mode.shared_state(), [url]
                )
            except git_mode.StoreError:
                return _git_mode_store_down("no card was filed")
        refiled_yeses: dict[str, dict[str, Any]] = {}
        try:
            _floors, refiled = await asyncio.to_thread(
                git_mode.record_tracking,
                git_mode.shared_state(),
                get_conversation_store(),
                {} if undecided else {url: {session_id: relationship}},
                seen={url: (merge_pr["sha"], "open")},
                confirmed={url: {session_id}} if proven else None,
                # An approval newer than this read (a newer head approved meanwhile) stays.
                observed_at=read_at if isinstance(read_at, float) else None,
                yes_out=refiled_yeses,
            )
        except git_mode.StoreError:
            return _git_mode_store_down("no card was filed")
        # A card refiled at a newer head voided the approval (and any owner's yes) of the old
        # one: say so, after the store has saved.
        for voided_url, approval in refiled.items():
            await _tell_look_withdrawn(request, voided_url, approval)
        for voided_url, gone in refiled_yeses.items():
            await _tell_yes_withdrawn(request, voided_url, gone)
    try:
        async with contextlib.AsyncExitStack() as held:
            for old_id in named:  # sorted, so two filings cannot hold each other up
                await held.enter_async_context(_card_locks.hold(old_id))
            card = await asyncio.to_thread(
                cards.file_card,
                cards.shared_state(),
                session_id,
                kind=body.kind,
                text=body.question,
                choices=body.choices,
                pictures=pictures,
                message_id=body.message_id,
                choice_details=body.choice_details,
                more=body.more,
                page=page,
                tag=body.tag,
                recommended=body.recommended,
                multi_select=body.multi_select,
                choice_pictures=choice_pictures,
                supersedes=body.supersedes,
                merge_pr=merge_pr,
            )
    except cards.CardsFull as exc:
        return _error(409, ErrorCode.CONFLICT, str(exc))
    except cards.CardInvalid as exc:
        return _error(422, ErrorCode.INVALID_INPUT, str(exc))
    _progress_facts.forget(session_id)
    filed: dict[str, Any] = {"card_id": card["id"], "asked_at": card["asked_at"]}
    for key in ("superseded", "not_superseded"):
        if key in card:
            filed[key] = card[key]
    others = await asyncio.to_thread(cards.open_cards, cards.shared_state())
    filed["open_here"] = [
        {"card_id": c["id"], "kind": c["kind"], "text": c["text"][:OPEN_HERE_TEXT]}
        for c in others
        if c["session_id"] == session_id and c["id"] != card["id"]
    ]
    if await _answered_before_filing(session_id, card):
        filed["answered_here"] = True
        filed["answered_note"] = (
            f"The user already wrote [vote {card['tag']}] in this chat before this card was "
            "filed. Read that message and close the card with close_card."
        )
    if pictures_note:
        filed["pictures_note"] = pictures_note
    if page_note:
        filed["page_note"] = page_note
    await _link_note(session_id, card["id"], body.step_id, filed)
    return filed


async def _link_note(
    session_id: str, card_id: str, step_id: str | None, filed: dict[str, Any]
) -> None:
    """Link the card to *step_id* when one was named, and tell the agent which open user steps
    of the chat still name no card (``link_note``), so a step and its card are not both listed
    by accident. Nothing is linked on a guess. Never raises: the card is already filed."""
    try:
        state = progress.shared_state()
        if step_id:
            linked = await asyncio.to_thread(
                progress.link_step_card, state, session_id, step_id, card_id
            )
            filed["step_linked"] = linked
            if not linked:
                filed["link_note"] = (
                    f"step_id {step_id} was not linked: this chat has no open user step with "
                    "that id and no card yet. Name card_id on the step in set_progress instead."
                )
        loose = [
            s
            for s in await asyncio.to_thread(progress.unlinked_user_steps, state, session_id)
            if s["id"] != step_id
        ]
        if loose and "link_note" not in filed:
            names = "; ".join(f"{s['id']} ({s['name'][:60]})" for s in loose[:5])
            filed["link_note"] = (
                f"Open user steps with no card: {names}. If this card is the question for one "
                "of them, name card_id on that step in set_progress (or pass step_id to "
                "ask_later); otherwise the step and the card are listed apart."
            )
        _progress_facts.forget(session_id)
    except Exception:  # noqa: BLE001 (the card is filed; the note is a hint)
        _logger.warning("cards: could not link a step for %s", session_id, exc_info=True)


async def _follow_head(repo: str, number: int, pull: dict[str, Any], head: str) -> None:
    """After a press refused for a moved head: note GitHub's read and move the pull request's
    open look cards to *head*, so the next list shows the head a second press acts on
    (2026-12-17). A cards-store error is logged; the refusal still answers."""
    prs.note_pull(repo, number, pull)
    if not head:
        return
    try:
        await asyncio.to_thread(
            cards.rebind_look_cards_for, cards.shared_state(), repo, number, head
        )
    except Exception:  # noqa: BLE001 (the refusal answers even when the store is down)
        _logger.warning("cards: could not move look cards of %s#%s", repo, number)


async def _look_pull_refusal(
    request: Request, session_id: str, bound: dict[str, Any]
) -> dict[str, Any] | JSONResponse:
    """GitHub's pull request when *bound* names an open pull request whose head is ``sha`` now
    and that *session_id* tracks, with the registry relationship under ``_ae_relationship``
    and the wall-clock time GitHub was read under ``_ae_read_at``; else the refusal. The look
    card is bound to that head."""
    repo, number, sha = bound["repo"], bound["number"], bound["sha"]
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return _github_not_configured()
    read_at = time.time()
    try:
        async with github.GitHubClient(settings, app_reads=False) as client:
            pull = await client.pull(repo, number, conditional=False)
    except github.GitHubError as exc:
        return _error(502, prs.CODE_GITHUB_FAILED, f"Could not read {repo}#{number}: {exc}")
    url = f"https://github.com/{repo}/pull/{number}"
    git_mode_pulls.remember(master_mode.canonical_pr(url) or url, pull, read_at)
    # The card's live head starts from this read, never an older held card.
    prs.note_pull(repo, number, pull)
    head = str((pull.get("head") or {}).get("sha") or "").lower()
    if prs.pull_state(pull) != "open":
        return _error(409, ErrorCode.CONFLICT, f"{repo}#{number} is not open; no card was filed.")
    if head != sha:
        return _error(
            409,
            prs.CODE_HEAD_MOVED,
            f"{sha[:9]} is not the head of {repo}#{number} (GitHub has {head[:9] or 'none'}); "
            "file the card with the current head SHA. No card was filed.",
        )

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    relationship = await prs.session_track(fetch, session_id, repo, number)
    if relationship is None:
        return _error(
            409,
            ErrorCode.CONFLICT,
            f"This chat does not track {repo}#{number}; attach it to the chat first. "
            "No card was filed.",
        )
    return pull | {"_ae_relationship": relationship, "_ae_read_at": read_at}


async def _look_leads_refusal(user: str | None, url: str, session_id: str) -> JSONResponse | None:
    """Why *user* may not approve the look of open pull request *url*, else ``None``: the store
    must hold a record of it, and *user* must hold the owner grant on every live lead that
    tracks it or is in its floor, and on the card chat's lead (:func:`_owns_every_lead`; a lead
    another user owns refuses, so a second user can never approve the owner's pull request).
    From the store only, as the gate's read (a deleted or ownerless lead is skipped)."""
    try:
        floor_leads, leads = await asyncio.to_thread(
            git_mode.floor_of, git_mode.shared_state(), get_conversation_store(), url
        )
        lead_id = (await _git_mode_of(session_id)).lead_id
    except git_mode.StoreError:
        return _git_mode_store_down("nothing was approved")
    if not floor_leads and not leads:
        return _error(
            409,
            ErrorCode.CONFLICT,
            "The server has no tracking record of this pull request yet, so it cannot tell "
            "whose it is. Try again in a minute. Nothing was approved.",
        )
    if not await _owns_every_lead(user, {*leads, *floor_leads, lead_id}):
        return _error(
            403,
            ErrorCode.FORBIDDEN,
            "Only the owner of every chat that tracks this pull request, or tracked it before, "
            "can approve its look; nothing was approved.",
        )
    return None


class ApproveLookRequest(BaseModel):
    """``POST /v1/ae/cards/{card_id}/approve-look``: the head the card showed when pressed.
    Optional only so a page from before 2026-12-17 gets a reload sentence, not a 422."""

    model_config = ConfigDict(extra="forbid")

    sha: str | None = Field(default=None, min_length=40, max_length=40, pattern=r"^[0-9a-f]{40}$")


@router.post(
    "/cards/{card_id}/approve-look",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@_pressed("approve_look")
async def approve_look_card(
    request: Request,
    card_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_browser_caller)],
    body: ApproveLookRequest | None = None,
) -> dict[str, Any] | JSONResponse:
    """The look card's Approve (2026-12-11): record the owner's look approval of its bound pull
    request at the head SHA the card was filed with, settle the card, and tell the lead chat to
    rerun ``ae-merge``. Never merges: the merge still goes through every ``ae-merge`` gate, which
    reads the approval as ``look_approved`` for that exact head (:mod:`.git_mode`).

    Browser click only (``require_browser_caller``: no bearer, no machine token, and refused
    where the check has no session cookie to look at) by a user who holds the owner grant (an
    admin or a share does not count) on the card's chat AND on every live lead that tracks the
    pull request or is in its floor (read from the store; a deleted or ownerless lead is
    skipped), so a second signed-in user can never approve the owner's pull request. The
    approval stores that user (``by_user``). Refused with 409 when the head moved since filing
    or the pull request is not open (either void is saved first), the card is settled, or the
    store holds no tracking record of the pull request; 404 for an unknown card or one with no
    bound pull request; 503 when the store cannot be read or the approval cannot be saved. The
    body is ``{"sha": "<40-hex head the card showed>"}`` (2026-12-17): the merge watcher moves
    a card to a new head in the background, so the press approves only the head the owner saw
    named, refused with ``merge_head_moved`` unless it is both the card's head and GitHub's.
    A body without it (a page from before) is refused with a reload sentence.
    """
    if (unchecked := await _cookie_unchecked(request, user)) is not None:
        return unchecked
    state = cards.shared_state()
    async with _card_locks.hold(card_id):
        card = await asyncio.to_thread(cards.get_card, state, card_id)
        bound = (card or {}).get("merge_pr")
        if card is None or not isinstance(bound, dict):
            return _not_found(f"no look card {card_id} with a pull request to approve")
        session_id = card["session_id"]
        conv = await _conversation(session_id)
        if conv is None or not await _may_open_session(request, user, session_id):
            return _not_found(f"no look card {card_id} with a pull request to approve")
        if not await _owns_by_grant(user, session_id):
            return _error(
                403,
                ErrorCode.FORBIDDEN,
                "Only the chat's owner can approve its look card; nothing changed.",
            )
        # After the owner check, as on the yes route: a non-owner's refused presses would
        # otherwise fill the log and push real entries out of it (2026-12-13).
        _press_mark(request, bound["repo"], bound["number"], bound["sha"], session_id)
        if card["answered_at"] is not None or card["closed_by"] is not None:
            return _settled_card()
        full, number, sha = bound["repo"], bound["number"], bound["sha"]
        shown = body.sha if body is not None else None
        if shown is None:
            return _error(
                409,
                ErrorCode.CONFLICT,
                "This page is older than the look card's Approve; reload and press again. "
                "Nothing was approved.",
            )
        url = f"https://github.com/{full}/pull/{number}"
        read_at = time.time()
        pull, _limited = await _read_pull_now(url)
        if pull is None:
            return _error(
                502, prs.CODE_GITHUB_FAILED, f"Could not read {full}#{number}; nothing changed."
            )
        git_mode_pulls.remember(master_mode.canonical_pr(url) or url, pull, read_at)
        head = str((pull.get("head") or {}).get("sha") or "").lower()
        if prs.pull_state(pull) != "open" or head != sha:
            # Saved before answering, so a force-push back to this head cannot revive an
            # approval the gate already voided.
            proof = await look_carry.prove(url, pull)
            look_yeses: dict[str, dict[str, Any]] = {}
            try:
                voided = await asyncio.to_thread(
                    git_mode.observe,
                    git_mode.shared_state(),
                    url,
                    head or None,
                    prs.pull_state(pull),
                    observed_at=read_at,
                    yes_out=look_yeses,
                    merged_at=git_mode.merged_at_of(url, pull),
                    proof=proof,
                    needs_look=look_carry.asks_look(pull),
                )
            except git_mode.StoreError:
                return _git_mode_store_down("nothing was approved")
            if voided is not None:
                await _tell_look_withdrawn(request, url, voided)
            for gone in look_yeses.values():
                await _tell_yes_withdrawn(request, url, gone)
        if prs.pull_state(pull) != "open":
            gone = prs.look_settled_line(pull)
            outcome_note = await asyncio.to_thread(cards.settle, state, card_id, answer=gone)
            await _freeze_steps(session_id, card_id, outcome_note)
            _progress_facts.forget(session_id)
            return _error(
                409, ErrorCode.CONFLICT, f"{gone} This card is now closed.", settled=True
            )
        if head != sha:
            await _follow_head(full, number, pull, head)
            return _error(
                409,
                prs.CODE_HEAD_MOVED,
                f"New commits arrived since this look card was filed (GitHub has {head[:9]}); "
                "the card now shows that head, so look again and press again. Nothing was "
                "approved.",
                head=head,
            )
        if shown != sha:
            # The watcher moved the card after the page drew it: approve only what was shown.
            return _error(
                409,
                prs.CODE_HEAD_MOVED,
                f"The card moved to {sha[:9]} since this page showed {shown[:9]}; look again "
                "and press again. Nothing was approved.",
                head=sha,
            )
        refused = await _look_leads_refusal(user, url, session_id)
        if refused is not None:
            return refused
        who = _acl_user(user) or RESERVED_USER_LOCAL
        try:
            await asyncio.to_thread(
                git_mode.approve_look,
                git_mode.shared_state(),
                url,
                sha,
                who,
                card_id,
                session=session_id,
            )
        except git_mode.StoreError:
            return _git_mode_store_down("nothing was approved")
        _press_wrote(request)
        answer = f"Approved the look at {full}#{number}, head {sha[:9]}"
        outcome_note = await asyncio.to_thread(cards.settle, state, card_id, answer=answer)
        note = await _freeze_steps(session_id, card_id, outcome_note)
    _progress_facts.forget(session_id)
    try:
        lead_id = (await _git_mode_of(session_id)).lead_id
    except git_mode.StoreError:
        lead_id = session_id
    told = "skipped"
    lead_conv = conv if lead_id == session_id else await _conversation(lead_id)
    if lead_conv is not None and _takes_no_messages(lead_conv, lead_id) is None:
        text = look_approved_text(url)
        try:
            posted = await _loopback_post(
                request, f"/v1/sessions/{quote(lead_id, safe='')}/events", _message(text)
            )
            told = _told(posted)
        except httpx.HTTPError as exc:
            told = _transport_failure(exc, "telling the lead chat about the approval")
    done: dict[str, Any] = {
        "approved": True,
        "repo": full,
        "number": number,
        "sha": sha,
        "card_id": card_id,
        "lead_id": lead_id,
        "recorded": outcome_note == "ok",
        "told": told,
    }
    if note:
        done["progress_note"] = note
    return done


@router.post(
    "/sessions/{session_id}/cards/{card_id}/close",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the path names the card
)
async def close_card(
    session_id: Annotated[str, Path(max_length=120)],
    card_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Close one of the session's own open cards (``close_card``), for an answer given in chat."""
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(
            403, ErrorCode.FORBIDDEN, f"only the owner can close a card in session {session_id}"
        )
    async with _card_locks.hold(card_id):
        outcome = await asyncio.to_thread(
            cards.settle, cards.shared_state(), card_id, closed_by="agent", session_id=session_id
        )
        note = await _freeze_steps(session_id, card_id, outcome)
    if outcome == "missing":
        return _not_found(f"no question card {card_id}")
    if outcome == "other_session":
        return _error(403, ErrorCode.FORBIDDEN, "that card belongs to another chat; not closed")
    if outcome == "settled":
        return _settled_card()
    _progress_facts.forget(session_id)
    closed: dict[str, Any] = {"closed": True, "card_id": card_id}
    if note:
        closed["progress_note"] = note
    return closed


ADVISE_MESSAGE_PAGES = 100  # pages of 100 items read for the no-passthrough check
#: Wall-clock budget for the whole copy-check read of one call (lead, children, ancestors).
#: Past it the call fails closed with ``no_transcript``. Raised with the page caps 2026-11-18,
#: when the longest leads (4,300 messages, 550 sub-agent mirrors) never got an answer.
JUDGE_READ_BUDGET_S = 8.0
_ADVISE_TASKS: set[asyncio.Task[Any]] = set()


class _TranscriptUnreadable(Exception):
    """The user's messages could not all be read, so passthrough cannot be ruled out."""


MAX_JUDGE_CHILDREN = (
    300  # direct children (family and sub-agent) read for the copy check; more fails closed
)


def _over(deadline: float | None) -> None:
    """Raise :class:`_TranscriptUnreadable` once the read *deadline* (monotonic) has passed."""
    if deadline is not None and time.monotonic() > deadline:
        raise _TranscriptUnreadable


def _is_injected(data: Any) -> bool:
    """True for a stored user item the bridge stamped as harness-written (2026-11-06).

    A subagent hand-back or task notification carries ``is_meta`` (set from Claude's origin
    field) or a ``subagent_return_id``. Text is never trusted for this: an owner can paste or
    type any prefix, so only the stamp counts.
    """
    return getattr(data, "is_meta", None) is True or bool(
        getattr(data, "subagent_return_id", None)
    )


def _user_texts(
    session_id: str, *, allow_empty: bool = False, deadline: float | None = None
) -> list[str]:
    """Every user message text in the session except harness-stamped ones, queued ones included.

    A message sits in ``pending_inputs`` (memory) until the harness takes it, and only then
    becomes a ``role="user"`` item, so both are read; pending inputs are always counted. A
    stored item stamped by the bridge (:func:`_is_injected`) is skipped: it is not the owner's
    words. Raises :class:`_TranscriptUnreadable` when the page cap is hit with more items
    left, or when nothing is left (a session of only stamped messages fails closed) unless
    ``allow_empty``.
    """
    store = get_conversation_store()
    texts: list[str] = []
    after: str | None = None
    for _ in range(ADVISE_MESSAGE_PAGES):
        _over(deadline)
        page = store.list_items(session_id, limit=100, after=after, order="desc", type="message")
        _over(deadline)  # a slow page read counts against the budget too
        for item in page.data:
            data = getattr(item, "data", None)
            if getattr(data, "role", None) != "user" or _is_injected(data):
                continue
            texts.extend(
                block["text"]
                for block in getattr(data, "content", None) or []
                if isinstance(block, dict)
                and isinstance(block.get("text"), str)
                and not is_child_report(block["text"])  # a pushed report is not the owner's words
            )
        if not page.has_more:
            break
        if not page.last_id:
            raise _TranscriptUnreadable
        after = page.last_id
    else:
        raise _TranscriptUnreadable  # the cap ended the loop with items left
    for pending in pending_inputs.snapshot_for(session_id):
        texts.extend(
            block["text"]
            for block in pending.get("content") or []
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    _over(deadline)
    if not texts and not allow_empty:
        raise _TranscriptUnreadable
    return texts


# Wrapper label upstream stamps on a Claude Code Agent-tool sub-agent's mirror row. It is
# client-writable, so it only picks which child cap a row counts toward, never what is read.
CLAUDE_SUBAGENT_WRAPPER = "claude-code-native-ui-subagent"
MAX_JUDGE_MIRRORS = 2000  # sub-agent mirror children read for the copy check; more fails closed
LEAD_SENT_PAGES = 100  # pages of 100 tool calls read for the lead's own outgoing text
LEAD_SENT_MIN = 20  # shorter tool-call strings are never treated as the lead's own text


def _norm(text: str) -> str:
    return " ".join(text.split())


def _is_mirror(row: Any) -> bool:
    return getattr(row, "kind", None) == "sub_agent" and (
        (getattr(row, "labels", None) or {}).get("omnigent.wrapper") == CLAUDE_SUBAGENT_WRAPPER
    )


# Tools whose string arguments land in a child as a user message (a sub-agent prompt, a brief,
# a follow-up). Matched on the name's last part, so MCP prefixes from any harness match too.
DELIVERY_TOOLS = frozenset(
    {"Agent", "Task", "SendMessage", "create_session", "post_message", "sys_session_send"}
)


def _delivers(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    return re.split(r"__|\.", name)[-1] in DELIVERY_TOOLS


def _lead_sent(session_id: str, deadline: float | None = None) -> collections.Counter[str]:
    """How many times the lead delivered each text to a child (2026-11-06).

    Only :data:`DELIVERY_TOOLS` count, and each delivery cancels one equal child message, so
    an owner message typed into a child stays counted even when the lead echoes it: the echo
    adds its own copy. Reading too few pages only leaves more text counted (safe).
    """
    store = get_conversation_store()
    sent: collections.Counter[str] = collections.Counter()
    after: str | None = None
    for _ in range(LEAD_SENT_PAGES):
        _over(deadline)
        page = store.list_items(
            session_id, limit=100, after=after, order="desc", type="function_call"
        )
        _over(deadline)
        for item in page.data:
            data = getattr(item, "data", None)
            if not _delivers(getattr(data, "name", None)):
                continue
            try:
                args = json.loads(getattr(data, "arguments", "") or "{}")
            except ValueError:
                continue
            if isinstance(args, dict):
                sent.update(  # a set: one delivery cancels at most one copy of each text
                    {
                        _norm(v)
                        for v in args.values()
                        if isinstance(v, str) and len(v) >= LEAD_SENT_MIN
                    }
                )
        if not page.has_more or not page.last_id:
            break
        after = page.last_id
    return sent


def _child_texts(session_id: str, deadline: float | None = None) -> list[str]:
    """Owner texts of the session's direct children (2026-11-06).

    The owner can type into a child chat, and the child's hand-back quoting it is skipped in
    the lead, so the child's own transcript is read too. Each text the lead delivered to a
    child (a sub-agent prompt, a brief, a follow-up; :func:`_lead_sent`) cancels one equal
    child message; everything else, queued inputs included, is counted. No label decides
    what is read. Raises :class:`_TranscriptUnreadable` past
    :data:`MAX_JUDGE_CHILDREN` other children or :data:`MAX_JUDGE_MIRRORS` sub-agent mirrors,
    or when any child cannot be read.
    """
    store = get_conversation_store()
    me = store.get_conversation(session_id)
    if me is None:
        raise _TranscriptUnreadable
    bare = session_id.removeprefix("conv_")
    try:
        # Archived children and every owner's rows count; a child is never older than its lead.
        rows = sessions.list_since(getattr(me, "created_at", 0) or 0, store)
    except sessions.ScanTooLong:
        raise _TranscriptUnreadable from None
    _over(deadline)
    kids = [
        row
        for row in rows
        if row.id.removeprefix("conv_") != bare
        and (
            (labels.orch_parent(row.labels) or "").removeprefix("conv_") == bare
            or (getattr(row, "parent_conversation_id", None) or "").removeprefix("conv_") == bare
        )
    ]
    mirrors = sum(1 for row in kids if _is_mirror(row))
    if len(kids) - mirrors > MAX_JUDGE_CHILDREN or mirrors > MAX_JUDGE_MIRRORS:
        raise _TranscriptUnreadable
    if not kids:
        return []
    budget = _lead_sent(session_id, deadline)
    texts: list[str] = []
    for kid in kids:
        _over(deadline)
        for text in _user_texts(kid.id, allow_empty=True, deadline=deadline):
            key = _norm(text)
            if budget[key] > 0:
                budget[key] -= 1  # the lead's own delivered copy
            else:
                texts.append(text)
        _over(deadline)
    return texts


async def _log_advice(session_id: str, owner: str | None, entry: dict[str, Any]) -> None:
    """Best effort: never delays the reply, never raises."""
    try:
        insights_on = await asyncio.to_thread(preset_runs.insights_enabled, owner)
        await asyncio.to_thread(
            preset_runs.record_advice,
            preset_runs.shared_state(),
            session_id,
            entry,
            insights_on=insights_on,
        )
    except Exception:  # noqa: BLE001 (the lead has its answer; a missed log line is fine)
        _logger.warning("advisor: could not log the entry for %s", session_id, exc_info=True)


@router.post(
    "/sessions/{session_id}/advise",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_advise(
    session_id: Annotated[str, Path(max_length=120)],
    body: decision_advisor.AdviseRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Ask the judge model which preset fits the task (``advise_preset``). Added 2026-11-06.

    Only the session's owner, only in a lead-picks session. Every failure answers 200 with
    ``decide_yourself`` and a reason code; the lead goes on and picks itself.
    """
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can advise session {session_id}")
    owner = await asyncio.to_thread(_owner_identity.owner, session_id) or user
    if ae_roles._is_child(conv):  # a helper is not a lead, whatever its label says
        return {"verdict": decision_advisor.DECIDE_YOURSELF, "reason": "helper"}
    try:
        resolved = await asyncio.to_thread(ae_roles.resolve_roles, conv, get_conversation_store())
    except Exception:  # noqa: BLE001 (a turn is never blocked)
        resolved = {}
    if resolved.get("lead_picks") is not True:
        return {"verdict": decision_advisor.DECIDE_YOURSELF, "reason": "not_lead_picks"}
    presets = [p for p in resolved.get("presets") or [] if isinstance(p, dict)]
    deadline = time.monotonic() + JUDGE_READ_BUDGET_S
    try:
        texts = await asyncio.to_thread(_user_texts, session_id, deadline=deadline)
        texts += await asyncio.to_thread(_child_texts, session_id, deadline)
    except Exception:  # noqa: BLE001 (cannot prove no passthrough, so send nothing)
        return {"verdict": decision_advisor.DECIDE_YOURSELF, "reason": "no_transcript"}
    reply, entry = await decision_advisor.advise(
        body, presets, texts, owner=owner, session=session_id
    )
    task = asyncio.create_task(_log_advice(session_id, owner, entry))
    _ADVISE_TASKS.add(task)
    task.add_done_callback(_ADVISE_TASKS.discard)
    return reply


# One entry per session: [lock, users], where users counts calls that hold or wait for the lock.
_JUDGE_READ_LOCKS: dict[str, list[Any]] = {}
MAX_JUDGE_READ_LOCKS = 512


@contextlib.asynccontextmanager
async def _judge_read_slot(session_id: str) -> AsyncIterator[None]:
    """One transcript read at a time per session. The lock only saves duplicate reads; it is
    not a security control, so when the table is full of busy entries the read runs unlocked.
    An entry is dropped only when no call holds or waits for it (users is zero)."""
    entry = _JUDGE_READ_LOCKS.get(session_id)
    if entry is None:
        if len(_JUDGE_READ_LOCKS) >= MAX_JUDGE_READ_LOCKS:
            for key in [k for k, v in _JUDGE_READ_LOCKS.items() if v[1] == 0]:
                del _JUDGE_READ_LOCKS[key]
        if len(_JUDGE_READ_LOCKS) >= MAX_JUDGE_READ_LOCKS:
            yield
            return
        entry = _JUDGE_READ_LOCKS[session_id] = [asyncio.Lock(), 0]
    entry[1] += 1
    try:
        async with entry[0]:
            yield
    finally:
        entry[1] -= 1


@router.post(
    "/sessions/{session_id}/judge",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def post_judge(
    session_id: Annotated[str, Path(max_length=120)],
    body: agent_judge.JudgeRequest | agent_judge.JudgeBatch,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """A guarded typed judgment for any session (``ask_judge``). Added 2026-11-06.

    Same owner check as ``post_advise``, but every role may ask (lead, helper, builder,
    reviewer, planner). Every failure answers 200 with ``error`` and ``low_confidence``.
    """
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can ask for session {session_id}")
    owner = await asyncio.to_thread(_owner_identity.owner, session_id) or user
    role = labels.label(conv.labels, labels.ROLE)
    # The cheap checks first (judge on, rate, denylist): a refused or rate-limited call must
    # never pay for a transcript read.
    early, cfg, deny = await asyncio.to_thread(
        functools.partial(agent_judge.precheck, body, session=session_id, owner=owner, role=role)
    )
    if early is not None or cfg is None:
        return early or agent_judge.fail_reply(body, "error")
    n = len(body.questions) if isinstance(body, agent_judge.JudgeBatch) else 1
    try:
        # One transcript read at a time per session; a second call from it waits its turn, and
        # its own read budget starts only once it holds the lock.
        async with _judge_read_slot(session_id):
            deadline = time.monotonic() + JUDGE_READ_BUDGET_S
            texts = await asyncio.to_thread(_user_texts, session_id, deadline=deadline)
            texts += await asyncio.to_thread(_child_texts, session_id, deadline)
            # A helper's own transcript is a brief; the user's words are in its lead's. Read
            # every ancestor (up to five hops) and fail closed if one cannot be read.
            hop, up = conv, 0
            while up < 5 and (
                ae_roles._is_child(hop)
                or labels.orch_parent(hop.labels)
                or getattr(hop, "parent_conversation_id", None)
            ):
                parent = labels.orch_parent(hop.labels) or getattr(
                    hop, "parent_conversation_id", None
                )
                if not parent:
                    raise _TranscriptUnreadable
                texts += await asyncio.to_thread(_user_texts, parent, deadline=deadline)
                parent_conv = await _conversation(parent)
                _over(deadline)
                if parent_conv is None:
                    raise _TranscriptUnreadable
                hop, up = parent_conv, up + 1
            _over(deadline)  # once more right before the judge is called
    except Exception:  # noqa: BLE001 (cannot prove no passthrough, so send nothing)
        agent_judge._log_refusal("refused_no_transcript", role, session_id, n)
        agent_judge.refund_call(session_id, questions=n)  # a failed read costs no rate budget
        return agent_judge.fail_reply(body, "no_transcript")
    return await agent_judge.run_prepared(
        body, cfg, deny, session=session_id, role=role, user_messages=texts
    )


class ModelPost(BaseModel):
    """``POST /v1/ae/sessions/{id}/model``: change a session's model or effort."""

    model_config = ConfigDict(extra="forbid")

    model: str | None = Field(default=None, min_length=1, max_length=200)
    # "ultra" only for a Codex session; the change is rejected for any other.
    effort: Literal["low", "medium", "high", "xhigh", "max", "ultra"] | None = None
    reason: str | None = Field(default=None, min_length=1, max_length=200)
    caller: str | None = Field(default=None, min_length=1, max_length=100)
    confirmed: bool = False
    undo: bool = False


# One lock per target session (see set_session_model); a few bytes each, never pruned.
_MODEL_LOCKS: dict[str, asyncio.Lock] = {}
MODEL_CHANGE_WINDOW = 24 * 3600  # how long a change stays on the band
ULTRA_ONLY_CODEX = "ultra effort is only for a Codex session; use max"
# What _agent_name answers when the agent could not be read.
AGENT_UNKNOWN = "?"


async def _agent_name(conv: Conversation) -> str | None:
    """The registered name of the session's agent (``codex-native-ui`` for Codex), if known."""
    if not conv.agent_id:
        return None
    if conv.agent_id == role_prefs.CODEX_AGENT_ID:
        return role_prefs.CODEX_AGENT_NAME
    try:
        agent = await asyncio.to_thread(get_agent_store().get, conv.agent_id)
    except Exception:  # noqa: BLE001 (cannot tell, so no model change)
        _logger.warning("model change: could not read agent %s", conv.agent_id, exc_info=True)
        return AGENT_UNKNOWN
    return agent.name if agent is not None else None


def _current_model(conv: Conversation) -> tuple[str | None, str | None]:
    """The session's ``(model, effort)``. ``model_override`` is the request and is empty on a
    session running its agent's default, so the model the harness last reported stands in."""
    model = getattr(conv, "model_override", None) or getattr(conv, "reported_model", None)
    return model or None, getattr(conv, "reasoning_effort", None) or None


def _model_answer(
    conv: Conversation,
    status: str,
    *,
    old: tuple[str | None, str | None],
    new: tuple[str | None, str | None],
    kind: str,
    is_lead: bool,
    raises: int,
    cap: int | None,
    counted: bool = False,
    approved: str | None = None,
    reason: str = "",
    refusal: str | None = None,
    ask: bool = False,
    warning: str | None = None,
) -> dict[str, Any]:
    role = labels.label(conv.labels, labels.ROLE)
    title = sessions.display_title(conv)
    return {
        "status": status,
        "session_id": conv.id,
        "title": title,
        "role": role,
        "is_lead": is_lead,
        "from": {"model": old[0], "effort": old[1]},
        "to": {"model": new[0], "effort": new[1]},
        "kind": kind,
        "raises": raises,
        "cap": cap,
        "counted": counted,
        "approved": approved,
        "reason": reason,
        "refusal": refusal,
        "question": escalation.question(kind, role, title, *new) if ask else None,
        "options": escalation.options(kind, *new) if ask else None,
        "undo": (
            # The raw override, not the resolved display value: Undo must not pin one.
            {
                "model": getattr(conv, "model_override", None) or None,
                "effort": getattr(conv, "reasoning_effort", None) or None,
            }
            if status == "changed"
            else None
        ),
        **({"warning": warning} if warning else {}),
    }


@router.post(
    "/sessions/{session_id}/model",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def set_session_model(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    body: ModelPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Change a session's model and effort under the lead's preset rules (2026-10-24, PR 4).

    Two paths. Without ``caller`` (the browser, for example Undo) the owner's change always
    applies, with no rules and no count. With ``caller`` (the ``set_session_model`` tool) the
    user must own both sessions, the target must be the caller or one it started
    (``ae.orch``), and :mod:`escalation` applies the caller's preset rules. Answers 200 with
    the status in the body; a change patches the session through the loopback, stamps the
    labels and appends a line to the model log.
    """
    if body.model is None and body.effort is None and not body.undo:
        return _error(422, ErrorCode.INVALID_INPUT, "set model, effort or both")
    if not body.undo and not body.reason:
        return _error(422, ErrorCode.INVALID_INPUT, "reason is required (1 to 200 characters)")
    # One change at a time per session: two parallel raises must not both read the same
    # count, and the count is only written after the PATCH.
    async with _MODEL_LOCKS.setdefault(session_id, asyncio.Lock()):
        return await _change_model(request, session_id, body, user)


async def _change_model(
    request: Request, session_id: str, body: ModelPost, user: str | None
) -> dict[str, Any] | JSONResponse:
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can change session {session_id}")
    lead_conv: Conversation | None = None
    if body.caller:
        lead_conv = conv if body.caller == session_id else await _conversation(body.caller)
        if lead_conv is None:
            return _not_found(f"no session {body.caller}")
        if not await _may_write_session(user, body.caller):
            return _error(
                403, ErrorCode.FORBIDDEN, f"only the owner can change session {body.caller}"
            )
        if body.caller != session_id and labels.orch_parent(conv.labels) != body.caller:
            return _error(
                403,
                ErrorCode.FORBIDDEN,
                f"session {session_id} was not started by {body.caller}, so it cannot change it",
            )
    harness = await asyncio.to_thread(spawn_role._harness_of, conv)
    if harness == spawn_role.OTHER_HARNESS:
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            "model changes are not supported for this session's agent; only Claude and Codex "
            "sessions can change model or effort",
        )
    unknown = harness == spawn_role.UNKNOWN_HARNESS
    if body.effort == "ultra" and harness != "codex" and not unknown:
        return _error(422, ErrorCode.INVALID_INPUT, ULTRA_ONLY_CODEX)
    old = _current_model(conv)
    # Undo restores exact values, so null clears; any other change keeps what it leaves out.
    new = (body.model, body.effort) if body.undo else (body.model or old[0], body.effort or old[1])
    kind = escalation.classify(*old, *new)
    has_parent = labels.orch_parent(conv.labels) is not None
    # A session with a parent is a child even when it changes itself: the lead path is for
    # the top of a family only.
    is_lead = body.caller == session_id and not has_parent if body.caller else not has_parent
    raises = labels.count(conv.labels, labels.RAISES)
    reason = body.reason or "undo"
    common = {"old": old, "new": new, "kind": kind, "is_lead": is_lead, "raises": raises}
    if unknown:
        # The browser and the tool alike: a Claude or Codex value must not land blind.
        return _model_answer(
            conv,
            "refused",
            **common,
            cap=None,
            reason=reason,
            refusal="The session's agent could not be read, so nothing was changed. Try again.",
        )
    counted = False
    approved: str | None = "user"
    cap: int | None = None
    if body.caller:
        assert lead_conv is not None
        rules_conv = lead_conv
        parent = labels.orch_parent(lead_conv.labels)
        if body.caller == session_id and parent is not None:
            # A helper changing itself answers to its parent's preset, not its own default.
            rules_conv = await _conversation(parent) or lead_conv
        effective = await asyncio.to_thread(spawn_role._effective, rules_conv, user or "local")
        preset = effective.get("preset")
        given = preset.get("rules") if isinstance(preset, dict) else None
        rules = escalation.DEFAULT_RULES | {
            key: value for key, value in (given or {}).items() if value is not None
        }
        cap = int(rules.get("auto_raises") or 0)
        start = escalation.parse_start(labels.label(conv.labels, labels.MODEL_START))
        start_kind = escalation.classify(*start, *new) if start and is_lead else None
        agent = await _agent_name(conv)
        decision = escalation.decide(
            rules,
            kind=kind,
            is_lead=is_lead,
            raises=raises,
            start_kind=start_kind,
            codex=agent == role_prefs.CODEX_AGENT_NAME,
            agent_unknown=agent == AGENT_UNKNOWN,
            model_changes=new[0] != old[0],
            confirmed=body.confirmed,
        )
        if decision.status != "changed":
            return _model_answer(
                conv,
                decision.status,
                **common,
                cap=cap,
                reason=reason,
                refusal=decision.refusal,
                ask=decision.status == "needs_approval",
            )
        counted, approved = decision.counted, decision.approved
    elif kind == "same":
        return _model_answer(conv, "unchanged", **common, cap=None, reason=reason)
    # Upstream's PATCH reads null as "leave alone"; "default" is its clear value.
    patch: dict[str, str] = {}
    if new[0] != old[0]:
        patch["model_override"] = str(new[0] or "default")
    if new[1] != old[1]:
        patch["reasoning_effort"] = str(new[1] or "default")
    response = await _loopback(request, "PATCH", f"/v1/sessions/{session_id}", patch)
    if response.status_code >= 300:
        _logger.warning("model change on %s failed: %s", session_id, response.status_code)
        return _error(
            502,
            CODE_MODEL_NOT_CHANGED,
            f"the session was not changed: the server answered {response.status_code}. "
            "Try again, or change it in the model picker.",
        )
    updates: dict[str, str] = {}
    last = escalation.last_change_label(
        old=old,
        new=new,
        kind=kind,
        reason=reason,
        at=int(time.time()),
        caller=body.caller,
        approved=approved,
        # The raw override, as Undo needs it (see _model_answer).
        undo=(
            getattr(conv, "model_override", None) or None,
            getattr(conv, "reasoning_effort", None) or None,
        ),
        undone=body.undo,
    )
    if last is None:
        _logger.warning("model change on %s: ae.model_last would not fit, not written", session_id)
    else:
        updates[labels.MODEL_LAST] = last
    if labels.label(conv.labels, labels.MODEL_START) is None:
        updates[labels.MODEL_START] = escalation.start_value(*old)
    if counted:
        raises += 1
        updates[labels.RAISES] = str(raises)
        updates[labels.RAISE_CAP] = str(cap)
    warning: str | None = None
    # The PATCH already happened: a failed bookkeeping write must not hide that.
    try:
        if updates:
            await _set_labels(session_id, updates)
    except Exception:  # noqa: BLE001
        _logger.warning("model change on %s: labels not written", session_id, exc_info=True)
        warning = "The change applied but its count and start value were not saved."
    try:
        await asyncio.to_thread(
            model_log.append,
            {
                "session": session_id,
                "caller": body.caller,
                "by": user,
                "from": {"model": old[0], "effort": old[1]},
                "to": {"model": new[0], "effort": new[1]},
                "kind": kind,
                "reason": reason,
                "approved": approved,
            },
        )
    except Exception:  # noqa: BLE001
        _logger.warning("model change on %s: log not written", session_id, exc_info=True)
    return _model_answer(
        conv,
        "changed",
        **(common | {"raises": raises}),
        cap=cap,
        counted=counted,
        approved=approved,
        reason=reason,
        warning=warning,
    )


@router.get("/sessions/{lead_id}/model-changes", response_model=None)
async def model_changes(
    lead_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The lead's and its helpers' model changes from the last 24 hours, newest first.

    Feeds the change band in every chat. Reads only the ``ae.model_last`` labels, never the log.
    """
    lead = await _conversation(lead_id)
    if lead is None:
        return _not_found(f"no session {lead_id}")
    if not await _may_write_session(user, lead_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can read session {lead_id}")
    who = _acl_user(user)
    rows = await asyncio.to_thread(lambda: sessions.list_top_level(accessible_by=who))
    members = [lead] + [
        conv for conv in rows if conv.id != lead_id and labels.orch_parent(conv.labels) == lead_id
    ]
    cutoff = time.time() - MODEL_CHANGE_WINDOW
    items = []
    for conv in members:
        change = escalation.parse_last(labels.label(conv.labels, labels.MODEL_LAST))
        if change is None or change["at"] < cutoff:
            continue
        # accessible_by also lets a viewer-grant session through; only the owner's helpers
        # belong on the band. Checked after the label test so most rows cost nothing.
        if conv.id != lead_id and not await _may_write_session(user, conv.id):
            continue
        items.append(
            {
                "session_id": conv.id,
                "title": sessions.display_title(conv),
                "role": labels.label(conv.labels, labels.ROLE),
                "is_lead": conv.id == lead_id,
                "change": change,
            }
        )
    items.sort(key=lambda item: item["change"]["at"], reverse=True)
    return {"changes": items}


@router.get("/sessions")
async def orchestrated_sessions(
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any]:
    """Every live top-level session the orchestrator started, with repo, branch and key.

    What the orchestrator reads on each check-in to find the session that owns a
    pull request (by ``ae.repo`` and ``ae.branch``) and the ones to close out.
    Only the sessions the caller may open (2026-10-28); ``slots_used`` is still the box's.
    """
    who = _acl_user(user)
    rows, rules, mine = await asyncio.gather(
        asyncio.to_thread(sessions.list_top_level),
        asyncio.to_thread(slot_limit.resolve),
        _own_session_ids(who),
    )
    limit, helpers = rules.limit, rules.helpers_count
    now = time.time()
    items = []
    for conv in rows:
        if labels.label(conv.labels, labels.ORCH) is None:
            continue
        if mine is not None and conv.id not in mine:
            continue
        summary = sessions.summarize(conv, now=now).as_dict()
        items.append(
            summary
            | {
                "orchestrator": labels.label(conv.labels, labels.ORCH),
                "key": labels.label(conv.labels, labels.ORCH_KEY),
                "repo": labels.label(conv.labels, labels.REPO),
                "branch": labels.label(conv.labels, labels.BRANCH),
                "workspace": conv.workspace,
                "path": f"/c/{conv.id}",
            }
        )
    # The count, like /capacity, leaves out side chats whose source is gone (2026-12-17).
    live = await asyncio.to_thread(sessions.drop_orphan_side_chats, rows)
    count = await asyncio.to_thread(sessions.slot_count, live, helpers_count=helpers)
    working = count.working
    return {
        "limit": limit,
        "slots_used": count.used,
        "others_working": (
            0 if mine is None else sum(1 for conv in working if conv.id not in mine)
        ),
        "items": items,
    }


@router.post(
    "/sessions",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def start_session(
    request: Request,
    body: SessionRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Start a top-level session on a host and post its brief, holding a slot first.

    The orchestrator agent's ``create_session`` tool (2026-09-25). The calls are
    Resume's: agent, host and workspace resolved the composer's way, then
    ``POST /v1/sessions`` and the brief on ``POST /v1/sessions/{id}/events``,
    through the loopback as the caller. Before that, two checks:

    - Idempotent: a live session with the same ``ae.orch_key`` is returned as
      it is (``existing: true``) and nothing is posted.
    - The slots: the same count the slot cap makes (blocked and failed sessions
      hold none), taken under its lock. Full answers 409 with who holds them,
      unless ``ride_unparked``, which the owner chooses; the session then carries
      ``ae.overflow=1``. The session is created already ``working``, so the
      slot cap passes its first prompt without counting it twice.
    - The family (2026-10-23): a session started by ``orchestrator`` joins its
      family, which holds one slot however many of it work. Past
      ``family_children`` of them working at once it answers 409
      ``family_full`` instead, counting creates still in flight. An
      ``orchestrator`` the caller does not own leads nothing: the session is
      recorded with ``ae.orch=1`` and needs a slot of its own.
    - ``standalone`` (2026-10-25) records ``ae.orch=1`` the same way, whoever
      opened it, and resolves its role (``lead`` when none is given) from the
      preset it opens on rather than the opener's.
    """
    return await _start_session(request, body, user, card_from=body.caller, ask_place=True)


class PairNoteRequest(BaseModel):
    """``POST /v1/ae/pair-notes``: the sending chat and the chat it writes to."""

    model_config = ConfigDict(extra="forbid")

    caller: str = Field(min_length=1, max_length=100)
    target: str = Field(min_length=1, max_length=100)


@router.post(
    "/pair-notes",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def pair_note(
    body: PairNoteRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Whether one note between a chat and its child may go without the Send card
    (2026-12-24). ``{"free": true}`` counts it against the pair's hourly and daily caps;
    ``{"free": false, "why": "not_pair" | "limit" | "unavailable"}`` counts nothing. Anything
    that cannot be read is ``unavailable``, never free."""
    for session_id in (body.caller, body.target):
        if not await _may_write_session(user, session_id):
            return _error(403, ErrorCode.FORBIDDEN, "you may not write in both of these chats")
    try:
        why = await _pair_note_why(body.caller, body.target)
    except Exception:  # noqa: BLE001 (cannot tell, so the Send card)
        _logger.warning("pair note check failed", exc_info=True)
        why = "unavailable"
    return {"free": True} if why is None else {"free": False, "why": why}


async def pair_latest() -> Callable[[str], str]:
    """A chat id as its newest successor, without a ``conv_`` prefix (the server's own handoff
    links). Raises when the links cannot be read."""
    links = await asyncio.to_thread(git_mode.shared_state().snapshot)
    return lambda sid: git_mode.latest_successor(links, chat_pairs.bare(sid))


async def chat_gone(session_id: str) -> bool:
    """Whether the chat is archived or no longer there."""
    conv = await _conversation(session_id)
    return conv is None or conv.archived


async def pair_chats_problem(user: str, caller: str, target: str) -> tuple[int, str] | None:
    """Why *user* may not allow free notes between these two chats, or ``None``."""
    latest = await pair_latest()
    caller, target = chat_pairs.bare(caller), chat_pairs.bare(target)
    if caller == target:
        return 409, "a chat cannot be paired with itself"
    for session_id in (caller, target):
        if not await _may_write_session(user, session_id):
            return 403, "you may not write in both of these chats"
    for session_id in (caller, target):
        if await chat_gone(session_id):
            return 409, "one of the two chats is archived or gone"
        if latest(session_id) != session_id:
            return 409, "one of the two chats has handed off to a new chat"
        if await asyncio.to_thread(master_chat.is_master, session_id):
            return 409, "the master chat is never paired"
    return None


async def _child_pair_open(found: list[tuple[str, str]], latest: Callable[[str], str]) -> bool:
    """Whether one of these child records still counts."""
    for child_id, opener_id in found:
        conv = await _conversation(latest(child_id))
        under = labels.label(conv.labels, labels.OPENED_BY) if conv is not None else None
        # The label only narrows: cleared or changed, the pair is over.
        if under and latest(under) == latest(opener_id):
            return True
    return False


async def _pair_open(caller: str, target: str, latest: Callable[[str], str]) -> bool | None:
    """Whether notes between the two (newest ids) are free now; ``None``: cannot tell."""
    state = chat_pairs.shared_state()
    found = await asyncio.to_thread(chat_pairs.find, state, caller, target, latest)
    if found is None:
        return None
    if await _child_pair_open(found, latest):
        return True
    keys = await asyncio.to_thread(chat_pairs.allowed, state, caller, target, latest)
    if not keys:
        return False
    if await chat_gone(caller) or await chat_gone(target):
        await asyncio.to_thread(chat_pairs.drop_allowed, state, keys)
        return False
    return True


async def _pair_note_why(caller: str, target: str) -> str | None:
    """Why this note is not free, or ``None`` after counting it."""
    latest = await pair_latest()
    caller, target = chat_pairs.bare(caller), chat_pairs.bare(target)
    is_open = await _pair_open(caller, target, latest)
    if is_open is None:
        return "unavailable"
    if not is_open:
        return "not_pair"
    state = chat_pairs.shared_state()
    # take looks for the record or row once more, under its lock, so a Stop since then counts.
    taken = await asyncio.to_thread(chat_pairs.take, state, caller, target, latest)
    return None if taken == "free" else taken


@router.get("/pair-notes", response_model=None)
async def pair_note_others(
    request: Request,
    session_id: Annotated[str, Query(min_length=1, max_length=100)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Every chat id *session_id* may get free notes from now, earlier ids of a handed-off
    chat included (2027-01-01). Empty when that cannot be told."""
    if not await _may_open_session(request, user, session_id):
        return _error(403, ErrorCode.FORBIDDEN, "you may not read this chat")
    others: set[str] = set()
    try:
        links = await asyncio.to_thread(git_mode.shared_state().snapshot)
        latest = await pair_latest()
        mine = chat_pairs.bare(session_id)
        state = chat_pairs.shared_state()
        if latest(mine) == mine:
            for other in await asyncio.to_thread(chat_pairs.partners, state, mine, latest):
                if await _pair_open(mine, other, latest):
                    others.add(other)
                    others.update(old for old in links["successors"] if latest(old) == other)
    except Exception:  # noqa: BLE001 (cannot tell, so no footer)
        _logger.warning("pair note list failed", exc_info=True)
        others = set()
    return {"others": sorted(others)}


class PairStopRequest(BaseModel):
    """``POST /v1/ae/pair-notes/stop``."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=100)
    other: str = Field(min_length=1, max_length=100)


@router.post(
    "/pair-notes/stop",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def pair_note_stop(
    body: PairStopRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """End the free notes between two chats (2027-01-01). It only narrows, so it does not ask
    for the browser: that check could lock the owner out of stopping."""
    if not await _may_write_session(user, body.session_id):
        return _error(403, ErrorCode.FORBIDDEN, "you may not write in this chat")
    try:
        latest = await pair_latest()
        stopped = await asyncio.to_thread(
            chat_pairs.stop,
            chat_pairs.shared_state(),
            latest(body.session_id),
            latest(body.other),
            latest,
        )
    except Exception:  # noqa: BLE001 (say so; never claim a stop)
        _logger.warning("pair stop failed", exc_info=True)
        stopped = False
    if not stopped:
        return _error(
            503,
            "pair_not_stopped",
            "the stop could not be saved, so the two chats may still message each other; "
            "try again",
        )
    return {"stopped": True}


class PairAskRequest(BaseModel):
    """``POST /v1/ae/pair-notes/asks``: the note the Send card is about to show."""

    model_config = ConfigDict(extra="forbid")

    caller: str = Field(min_length=1, max_length=100)
    target: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=chat_pairs.NOTE_MAX_CHARS)


#: The harnesses whose pop-up names the asking MCP server. A claude-sdk pop-up names none.
_PAIR_CARD_WRAPPERS = (CLAUDE_NATIVE_WRAPPER_VALUE, CODEX_NATIVE_WRAPPER_VALUE)
#: How long the result of a card waits for the observer before it says "not known yet".
PAIR_WAIT_S = 5.0


@router.post(
    "/pair-notes/asks",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def pair_note_ask(
    body: PairAskRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The three-button Send card, built here (2027-01-01). This allows nothing: only the
    owner's own click on the card it returns does (``chat_pairs.on_resolved``)."""

    def refuse(status: int, why: str) -> JSONResponse:
        return _error(status, ErrorCode.FORBIDDEN if status == 403 else "pair_ask_refused", why)

    if user is None or not browser_click.installed() or not chat_pairs.observers_available():
        return refuse(409, "this server cannot tell your own click from an agent's answer")
    caller, target = chat_pairs.bare(body.caller), chat_pairs.bare(body.target)
    try:
        problem = await pair_chats_problem(user, caller, target)
        if problem is not None:
            return refuse(*problem)
        sender = await _conversation(caller)
        # Only narrows (any agent can write a label); the observer's server check is the guard.
        wrapper = (sender.labels or {}).get(_WRAPPER_LABEL) if sender is not None else None
        if wrapper not in _PAIR_CARD_WRAPPERS:
            return refuse(409, "this chat's pop-ups do not say which server asks")
        conv = await _conversation(target)
    except Exception:  # noqa: BLE001 (cannot tell, so today's card)
        _logger.warning("pair ask failed", exc_info=True)
        return refuse(409, "the two chats could not be checked")
    title = question_shape.clean_title(str((conv.title if conv else "") or "")) or body.target
    message, schema = chat_pairs.send_card(title, body.text, always=True)
    ask, why = await asyncio.to_thread(
        chat_pairs.add_ask,
        chat_pairs.shared_state(),
        caller=caller,
        target=target,
        user=user,
        message=message,
        schema=schema,
    )
    if ask is None:
        return refuse(409, why)
    return {"ask": ask, "message": message, "schema": schema}


@router.get("/pair-notes/asks/{ask}", response_model=None)
async def pair_note_ask_result(
    ask: Annotated[str, Path(min_length=1, max_length=100)],
    caller: Annotated[str, Query(min_length=1, max_length=100)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Whether the card of *ask* turned the pair on: ``on`` true or false, or null with a why
    when that is not known yet. Read only."""
    if not await _may_write_session(user, caller):
        return _error(403, ErrorCode.FORBIDDEN, "you may not write in this chat")
    state = chat_pairs.shared_state()
    # The observer runs beside the resolve request, so give it a moment.
    tries = max(int(PAIR_WAIT_S / relay.PICK_WAIT_S), 1)
    for attempt in range(tries + 1):
        row = await asyncio.to_thread(chat_pairs.read_ask, state, ask)
        if row is None or (row["user"], row["caller"]) != (user, chat_pairs.bare(caller)):
            return {
                "on": False,
                "why": "the two chats were stopped, or this card is no longer waiting",
            }
        if row.get("on") or "why" in row:
            return {"on": bool(row.get("on")), "why": row.get("why")}
        if attempt < tries:
            await asyncio.sleep(relay.PICK_WAIT_S)
    return {"on": None, "why": "not known yet: the answer to the card has not been recorded"}


async def _start_session(
    request: Request,
    body: SessionRequest,
    user: str | None,
    *,
    handoff_from: str | None = None,
    extra_labels: dict[str, str] | None = None,
    on_created: Callable[[str], Awaitable[None]] | None = None,
    card_from: str | None = None,
    brief_for_id: Callable[[str], str] | None = None,
    ask_place: bool = False,
) -> dict[str, Any] | JSONResponse:
    """:func:`start_session`'s work.

    :param ask_place: A standalone start with an opener and no ``place`` answers 422
        ``needs_place``, so the owner is asked first (2026-12-24). Only the public route asks;
        the server's own starts write no opener label when none is said.

    :param brief_for_id: Builds the brief once the new chat's id is known (a Review chat needs
        its own id to set its status, 2026-12-21); it replaces ``body.brief`` in the post.

    :param card_from: The chat that called ``create_session`` (its ``caller``). At a full count
        a start of its own (no family) then waits on a start card in that chat and answers 202
        ``waiting_on_card`` instead of ``slots_full`` (session limit step 7, 2026-12-18).

    :param extra_labels: More labels for the new session (the Needs you item it works on,
        2026-11-03); they never override the ``ae.*`` labels the create sets itself.

    :param handoff_from: The lead this session takes over from (lead handoff, 2026-10-29). Its
        family (the lead and the sessions it started) is left out of the slot count, because the
        handoff frees those slots in the same step, and the new session starts on its Claude login
        before the brief is posted.

    :param on_created: Called with the new session's id before its brief is posted; when it
        raises, the brief is not posted and the start answers 500.
    """
    asked = body.model_dump(exclude_unset=True) if card_from else None
    if _issues_outside_reviewer(body, extra_labels):
        # The one backstop under every route (2026-12-12): issue text never reaches a chat with a
        # shell, so an issues item starts only the confined reviewer.
        return _error(422, CODE_ATTENTION_NO_ACTION, ISSUES_REVIEWER_ONLY)
    rows = await asyncio.to_thread(sessions.list_top_level)
    # A side chat whose source was archived or deleted holds no slot (2026-11-17).
    rows = await asyncio.to_thread(sessions.drop_orphan_side_chats, rows)
    # The rows count the box's slots; only the caller's own are looked up or listed
    # (2026-10-28): a guessed key must not return another user's session.
    mine = await _own_session_ids(_acl_user(user))
    visible = rows if mine is None else [row for row in rows if row.id in mine]
    # The master chat leads no family (2026-11-27): a create from it starts a chat of its own.
    # Flipped before the key is made, so a retry with the same key finds the live session.
    from_master = master_chat.is_master(body.orchestrator)
    if from_master:
        body = body.model_copy(update={"standalone": True})
    note = {"note": MASTER_STANDALONE_NOTE} if from_master else {}
    key = _session_key(body)
    live = _live_session(visible, labels.ORCH_KEY, key)
    if live is not None and (who := _acl_user(user)) is not None:
        # Only a chat the caller owns (2026-12-31, review): anyone can make one with a key they
        # work out and share it, and the caller would then go on in a chat that is not theirs.
        own_rows = await asyncio.to_thread(lambda: sessions.list_top_level(owned_by=who))
        owned = {row.id for row in own_rows}
        live = _live_session([row for row in visible if row.id in owned], labels.ORCH_KEY, key)
    if live is not None:
        return _existing(live) | {"key": key} | note
    parent = labels.orch_parent({labels.ORCH: body.orchestrator} if body.orchestrator else None)
    # A family rides in its lead's slot, so only a session the caller owns can lead it.
    if parent is not None and not await _may_write_session(user, parent):
        parent = None
    # A standalone chat leads its own family; its opener only lends a session-role model.
    opener = parent
    # The opener label (``ae.opened_by``) is written only when the owner picked "child". The
    # opener passed ``_may_write_session`` above; the master chat writes none.
    may_be_child = (
        body.standalone
        and opener is not None
        and not from_master
        and not master_chat.is_master(body.caller)
    )
    place = body.place or ("standalone" if body.separate else None)
    if ask_place and may_be_child and place is None:
        # 422, not 409: an older MCP tool reads any other 409 as "slots_full".
        return _error(422, CODE_NEEDS_PLACE, NEEDS_PLACE)
    opened_by = opener if may_be_child and place == "child" else None
    if body.standalone:
        parent = None
        body = body.model_copy(update={"role": body.role or "lead"})
    parent_conv = None
    if opener is not None:
        try:
            parent_conv = await _conversation(opener)
        except Exception:  # noqa: BLE001 (an unknown lead means the owner's default preset)
            _logger.warning("create_session: could not read lead %s", opener)
    try:
        spawn = await asyncio.to_thread(
            spawn_role.resolve,
            parent=parent_conv,
            user=user,
            role=body.role,
            model=body.model,
            effort=body.effort,
            preset=body.preset,
            harness=body.harness if "harness" in body.model_fields_set else None,
            agent=body.agent,
            standalone=body.standalone,
        )
    except spawn_role.UnknownPreset as exc:
        return _error(422, ErrorCode.INVALID_INPUT, str(exc))
    except Exception:  # noqa: BLE001 (presets unreadable: start as if no role was given)
        _logger.warning(
            "create_session: role resolution failed; starting without it", exc_info=True
        )
        spawn = spawn_role.Spawn(
            harness=body.harness,
            agent=body.agent,
            model=body.model,
            effort=body.effort,
            preset=body.preset or role_prefs.DEFAULT_PRESET,
        )
    # A named agent is judged in _create_briefed, once it is resolved.
    if spawn.effort == "ultra" and spawn.harness != "codex" and not spawn.agent:
        if body.effort == "ultra":
            return _error(422, ErrorCode.INVALID_INPUT, ULTRA_ONLY_CODEX)
        # Not asked for by name (a role's setting carried it): start at max instead of failing.
        spawn.effort = "max"
    body = body.model_copy(update={"harness": spawn.harness, "agent": spawn.agent})
    family = _family_of_parent(rows, parent)
    if handoff_from is not None:
        rows = [
            row
            for row in rows
            if row.id != handoff_from and labels.orch_parent(row.labels) != handoff_from
        ]
    hold = f"orch:{key}"
    rules = await asyncio.to_thread(slot_limit.resolve)
    cap = rules.family_children if family is not None else 0
    limit, helpers = rules.limit, rules.helpers_count
    try:
        held, full, working, pending = await asyncio.to_thread(
            slot_cap.reserve,
            hold,
            rows,
            limit,
            riding=body.ride_unparked,
            family=family,
            family_cap=cap,
            helpers_count=helpers,
        )
    except slot_cap.FamilyFull as exc:
        now = time.time()
        return _error(
            409,
            CODE_FAMILY_FULL,
            f"Nothing was started: {len(exc.children)} of this family's sessions are already "
            f"working, the most one lead may run at once ({exc.cap}). Wait for one to finish "
            "or set it to review, then start this one.",
            working=[
                sessions.summarize(conv, now=now).as_dict()
                for conv in exc.children
                if mine is None or conv.id in mine
            ],
            limit=exc.cap,
        )
    if not held:
        if asked is not None and card_from and family is None and handoff_from is None:
            waiting_card = await _file_start_card(asked, body.title, key, user, card_from)
            if waiting_card is not None:
                return waiting_card
        now = time.time()
        shown = [conv for conv in working if mine is None or conv.id in mine]
        others = len(working) - len(shown)
        count = await asyncio.to_thread(sessions.slot_count, rows, helpers_count=helpers)
        holders = count.held
        # The card names slots, so "another user's" counts their slot holders only.
        others_held = len([conv for conv in working if conv.id in holders]) - len(
            [conv for conv in shown if conv.id in holders]
        )
        return _error(
            409,
            CODE_SLOTS_FULL,
            slot_cap.reason_text(
                [sessions.summarize(conv, now=now) for conv in shown if conv.id in holders],
                limit,
                "block",
                None,
                pending=pending,
                used=count.used,
                others=others_held,
            ),
            working=[sessions.summarize(conv, now=now).as_dict() for conv in shown],
            others_working=others,
            limit=limit,
        )
    try:
        created = await _create_briefed(
            request,
            body,
            key,
            overflow=full,
            parent=parent,
            spawn=spawn,
            user=user,
            account_from=handoff_from,
            extra_labels=extra_labels,
            on_created=on_created,
            opened_by=opened_by,
            brief_for_id=brief_for_id,
        )
        # Work reports back (2026-12-03): remember a chat that the caller's OWN master chat
        # started. Never ``is_master`` (any user's master chat matches it), never a label (any
        # session can set ``ae.*`` labels on itself) and never the model-supplied
        # ``orchestrator``: the MCP tool's own ``caller`` id against this user's store entry.
        if (
            isinstance(created, dict)
            and not created.get("existing")
            and isinstance(created.get("session_id"), str)
            and body.caller
            and master_chat.store().get(_master_key(user)) == body.caller
        ):
            master_chat.store().add_started(_master_key(user), created["session_id"])
        if body.standalone and isinstance(created, dict) and not created.get("existing"):
            under = opened_by or (extra_labels or {}).get(labels.OPENED_BY)
            created = created | {"place": "child" if under else "standalone"}
        return created | note if isinstance(created, dict) else created
    finally:
        slot_cap.release(hold)


async def _file_start_card(
    asked: dict[str, Any], title: str, key: str, user: str | None, chat: str
) -> JSONResponse | None:
    """Save a start from *chat* for the owner's start card and answer 202 at once; ``None``
    (today's ``slots_full``) when the switch is off, the caller may not write in *chat*, *chat*
    is not a top-level lead or the master chat (a helper's action bar is not watched, PR 964
    fix round 1), or the disk refused the record."""
    if not start_requests.enabled() or not await _may_write_session(user, chat):
        return None
    if not await _files_start_cards(chat):
        return None
    try:
        record = await asyncio.to_thread(
            start_requests.file, cards.shared_state(), chat, user, title, key, asked
        )
    except held_messages.NotSaved:
        _logger.warning("create_session: the start card for %s was not saved", chat)
        return None
    return JSONResponse(
        status_code=202,
        content={
            "waiting_on_card": True,
            "card_id": record["id"],
            "title": record["title"],
            "key": key,
            "message": start_requests.WAITING_TEXT,
        },
    )


async def _files_start_cards(chat: str) -> bool:
    """Whether a start from *chat* may wait on a card in it: the master chat, or a top-level
    chat that leads (no ``ae.orch`` parent, role ``lead`` or none). Any failure is a no."""
    if master_chat.is_master(chat):
        return True
    try:
        conv = await _conversation(chat)
    except Exception:  # noqa: BLE001 (cannot tell, so slots_full as before)
        return False
    if conv is None or labels.orch_parent(conv.labels) is not None:
        return False
    return (labels.label(conv.labels, labels.ROLE) or "lead") == "lead"


def _family_of_parent(rows: list[Any], parent: str | None) -> str | None:
    """The family a session started by *parent* joins, or ``None`` without a parent."""
    if parent is None:
        return None
    by_id = {row.id: row for row in rows}
    row = by_id.get(parent)
    return sessions.family_key(row, by_id) if row is not None else parent


async def _create_briefed(
    request: Request,
    body: SessionRequest,
    key: str,
    *,
    overflow: bool,
    parent: str | None,
    spawn: spawn_role.Spawn,
    user: str | None = None,
    account_from: str | None = None,
    extra_labels: dict[str, str] | None = None,
    on_created: Callable[[str], Awaitable[None]] | None = None,
    opened_by: str | None = None,
    brief_for_id: Callable[[str], str] | None = None,
) -> dict[str, Any] | JSONResponse:
    try:
        agent = await _resume_agent(request, body.agent or HARNESS_AGENTS[body.harness])
        host = await _resume_host(request, body.host)
        workspace = await _session_workspace(request, str(host["host_id"]), body.workspace)
    except _NoTarget as exc:
        return _error(503, CODE_SESSION_NO_TARGET, f"no session was started: {exc}")
    except httpx.HTTPError as exc:
        reason = _transport_failure(exc, "finding an agent, host and workspace")
        return _error(503, CODE_SESSION_NO_TARGET, f"no session was started: {reason}")
    wrapper = _wrapper_labels(agent).get(_WRAPPER_LABEL)
    runs = (
        spawn_role.wrapper_harness(wrapper)
        if wrapper
        else spawn_role.declared_harness(agent.get("harness"), agent.get("name"))
    )
    # Another agent's effort passes through as stored; the catalogs here are not its own. One
    # that runs Claude, or may (unknown), keeps Claude's rule.
    if spawn.agent and spawn.effort == "ultra" and runs not in ("codex", spawn_role.OTHER_HARNESS):
        # ``body.effort`` is the request's own; a role's setting leaves it unset.
        if body.effort == "ultra":
            return _error(422, ErrorCode.INVALID_INPUT, ULTRA_ONLY_CODEX)
        spawn.effort = "max"
    session_labels = {
        labels.STATUS: labels.WORKING,
        labels.STARTED: str(int(time.time())),
        labels.ORCH: parent or labels.ORCH_UNKNOWN,
        labels.ORCH_KEY: key,
        **_wrapper_labels(agent),
    }
    if body.repo:
        session_labels[labels.REPO] = body.repo.strip().lower()
    if body.branch:
        session_labels[labels.BRANCH] = body.branch.strip()
    if overflow:
        session_labels[labels.OVERFLOW] = "1"
    if body.role:
        session_labels[labels.ROLE] = body.role
    session_labels[labels.PRESET] = spawn.preset
    if opened_by:
        session_labels[labels.OPENED_BY] = opened_by
    if body.connectors:
        session_labels[labels.CONNECTORS] = labels.CONNECTORS_ON
    if body.preset:
        session_labels[_TEAM_LABEL] = spawn_role.team_label(spawn.preset)
    for name, value in (extra_labels or {}).items():
        session_labels.setdefault(name, value)
    create = {
        "agent_id": agent["id"],
        "host_id": host["host_id"],
        "workspace": workspace,
        "labels": session_labels,
        "title": body.title.strip(),
    }
    if spawn.model:
        create["model_override"] = spawn.model
    if spawn.effort:
        create["reasoning_effort"] = spawn.effort
    try:
        created = await _loopback(request, "POST", "/v1/sessions", create)
    except httpx.HTTPError as exc:
        reason = _transport_failure(exc, "creating the session")
        return _error(502, CODE_SESSION_NOT_CREATED, f"creating the session failed: {reason}")
    snapshot = _json_or_none(created)
    session_id = snapshot.get("id") if isinstance(snapshot, dict) else None
    if created.status_code >= 300 or not isinstance(session_id, str):
        # A 4xx is a refusal: nothing exists. Anything else may have made the chat (2026-12-23).
        refused = 400 <= created.status_code < 500
        return _error(
            502,
            CODE_SESSION_NOT_CREATED,
            f"creating the session failed: {created.status_code} {created.text[:200]}",
            **({"nothing_written": True} if refused else {}),
        )
    if opened_by and body.caller == opened_by:
        # The server's own record that the two chats may message each other (``chat_pairs``),
        # only when the chat that asked is the opener. A direct POST naming another one gets
        # the label and no record.
        try:
            kept = await asyncio.to_thread(
                chat_pairs.record, chat_pairs.shared_state(), session_id, opened_by
            )
        except Exception:  # noqa: BLE001 (a pair record never fails a create)
            _logger.warning("create_session: pair record failed", exc_info=True)
            kept = False
        if not kept:
            _logger.warning(
                "create_session: %s and %s are not recorded as a pair", session_id, opened_by
            )
    if on_created is not None:
        try:
            await on_created(session_id)
        except Exception:  # noqa: BLE001 (any failure leaves the chat without a brief)
            _logger.warning("create_session: setup of %s failed; brief not posted", session_id)
            return _error(
                500,
                CODE_BRIEF_NOT_POSTED,
                f"session {session_id} started but could not be set up, so no brief was "
                "posted. Archive it and start again.",
                session_id=session_id,
                path=f"/c/{session_id}",
            )
    if parent is not None:
        # The server's own record of the family (2026-12-11): Git mode resolves a child through
        # it, not through the agent-writable ``ae.orch`` label alone. The MCP tool sends the
        # runner-bound calling session as ``caller`` (mcp._caller_session) and names it as the
        # lead, so a child whose caller is the lead the request named, a session this user may
        # write, inherits that lead's mode (owner's choice, 2026-12-11). Any other child (a
        # direct POST naming a lead it is not) is recorded as unverified: Ask, its chip pointing
        # at the named lead.
        verified = bool(body.caller) and body.caller == parent
        try:
            await asyncio.to_thread(
                git_mode.record_child,
                git_mode.shared_state(),
                session_id,
                caller=parent if verified else None,
                named=None if verified else parent,
            )
        except git_mode.StoreError:
            _logger.warning("git mode: could not record %s as %s's child", session_id, parent)
    if body.repo and body.branch:
        # The chat's own branch, claimed before its first commit (2026-12-14): the same checks
        # as the claim route, best effort; a refusal never blocks the create.
        try:
            claimed = await git_mode_guard.claim_branch(
                request.scope, session_id, body.repo, body.branch
            )
        except Exception:  # noqa: BLE001 (a claim never blocks a create)
            _logger.warning("git mode: branch claim for %s failed", session_id, exc_info=True)
        else:
            if claimed.status != 200:
                _logger.info(
                    "git mode: branch claim for %s not kept: %s", session_id, claimed.detail
                )
    # The resolved agent's wrapper says which CLI runs (``body.harness`` is unused with
    # ``agent``): only Claude has a login to inherit, and an SDK or third agent gets none.
    inherited = (
        await _inherit_lead_account(request, user, account_from or parent, session_id, "claude")
        if wrapper and runs == "claude"
        else {}
    )
    try:
        posted = await _loopback(
            request,
            "POST",
            f"/v1/sessions/{session_id}/events",
            _message(brief_for_id(session_id) if brief_for_id else body.brief),
        )
        failure = _post_failure(posted)
    except httpx.HTTPError as exc:
        failure = _transport_failure(exc, "posting the brief")
    if failure is not None:
        return _error(
            502,
            CODE_BRIEF_NOT_POSTED,
            f"session {session_id} started but the brief was not posted: {failure}. "
            "Post it with post_message, or set the session to review.",
            session_id=session_id,
            path=f"/c/{session_id}",
        )
    await asyncio.to_thread(preset_log.append, session_id, None, spawn.preset, user)
    return {
        "session_id": session_id,
        "existing": False,
        "key": key,
        "model": spawn.model,
        "effort": spawn.effort,
        "title": create["title"],
        "path": f"/c/{session_id}",
        "host": {"id": host["host_id"], "name": host.get("name")},
        "agent": {"id": agent["id"], "name": agent.get("name")},
        "workspace": workspace,
        "overflow": overflow,
        "labels": session_labels,
        **inherited,
    }


async def _inherit_lead_account(
    request: Request, user: str | None, parent: str | None, session_id: str, harness: str
) -> dict[str, Any]:
    """Start a new Claude child on its lead's current login (2026-10-28).

    Only a child (``parent`` set; a standalone chat has none) of a lead that is pinned
    to a login (``""``, the host default, counts as pinned). The move goes through
    :func:`claude_account.switch` on the new child, because ``POST /v1/sessions``
    refuses the account label. A refusal does not stop the brief: the answer carries
    ``claude_account`` (the login the child really got, ``None`` if unset) and
    ``claude_account_note`` saying why. Nothing is added when there is nothing to inherit.
    """
    from ae_omni_policies import claude_account

    if parent is None or harness != "claude":
        return {}
    try:
        lead = await _conversation(parent)
        account = claude_account.current_account(lead.labels if lead else None)
        if account is None:
            return {}
        child = await _conversation(session_id)
        if child is None:
            return {}
        await claude_account.switch(request, user, child, account)
    except (claude_account.Refused, OmnigentError) as exc:
        return {
            "claude_account": await _child_account(session_id),
            "claude_account_note": f"The new chat is not on its lead's login: {exc}",
        }
    except Exception:  # noqa: BLE001 (the brief must still be posted)
        _logger.warning("create_session: could not move %s to its lead's login", session_id)
        return {
            "claude_account": await _child_account(session_id),
            "claude_account_note": "The new chat is not on its lead's login: the switch failed.",
        }
    return {"claude_account": account}


async def _child_account(session_id: str) -> str | None:
    try:
        child = await _conversation(session_id)
    except Exception:  # noqa: BLE001 (best effort for a note)
        return None
    from ae_omni_policies import claude_account

    return claude_account.current_account(child.labels if child else None)


# ── lead handoff (2026-10-29, lead_handoff.py) ───────────────────────────

CODE_HANDOFF_REFUSED = "handoff_refused"
CODE_HANDOFF_NOT_COMMITTED = "handoff_not_committed"
_EFFORTS = ("low", "medium", "high", "xhigh", "max")
_PRESET_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


class HandoffPost(BaseModel):
    """``POST /v1/ae/sessions/{id}/handoff``: the packet the new lead starts from."""

    model_config = ConfigDict(extra="forbid")

    packet: str = Field(min_length=1, max_length=lead_handoff.PACKET_MAX)
    title: str | None = Field(default=None, min_length=1, max_length=200)


def _handoff_request(old: Conversation, body: HandoffPost) -> SessionRequest:
    """The create for the new lead: the old lead's host, workspace, model, effort and preset."""
    held = old.labels or {}
    preset = labels.label(held, labels.PRESET)
    repo = labels.label(held, labels.REPO)
    effort = old.reasoning_effort
    model = lead_handoff.strip_long_context(old.model_override or old.reported_model)
    return SessionRequest(
        title=body.title or old.title or "Lead",
        brief=body.packet,
        harness="claude",
        workspace=old.workspace,
        host=old.host_id,
        key=f"handoff:{old.id}",
        repo=repo if repo and len(repo) >= 3 else None,
        branch=labels.label(held, labels.BRANCH),
        role="lead",
        model=model,
        effort=effort if effort in _EFFORTS else None,
        preset=preset if preset and _PRESET_ID.match(preset) else None,
        standalone=True,
    )


@router.post(
    "/sessions/{session_id}/handoff",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def hand_off_session(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    body: HandoffPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Move a lead's family to a fresh lead that starts from *body.packet*.

    The order is the point (plan of 2026-10-29): (a) the new lead is created, on the same host,
    workspace, model (a ``[1m]`` suffix dropped), effort, preset and Claude login, under the key
    ``handoff:<old id>``; (b) ``ae.handoff_to`` is written on the old lead, the commit point;
    (c) the children's ``ae.orch``, the scheduled tasks that name the old lead and the old
    lead's status follow, each step idempotent (:func:`lead_handoff.finish`). A create that
    fails changes nothing. A repeat call on a lead that carries ``ae.handoff_to`` resumes (c) and
    returns the same new lead. The whole thing runs under one lock per lead, so the button and
    the tool at once start one new lead. The caller must own the old lead and every child.
    """
    old = await _conversation(session_id)
    if old is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(
            403, ErrorCode.FORBIDDEN, f"only the owner can hand off session {session_id}"
        )
    # The packet is the new chat's first message, where a marker would answer a card.
    if card_markers.answers(body.packet):
        return _error(422, ErrorCode.INVALID_INPUT, card_markers.REFUSED)
    async with lead_handoff.lead_lock(session_id):
        old = await _conversation(session_id)  # read again: a call that held the lock may be done
        if old is None:
            return _not_found(f"no session {session_id}")
        target = lead_handoff.handoff_target(old)
        resumed = target is not None
        if resumed and labels.label(old.labels, labels.HANDOFF_DONE):
            return {
                "ok": True,
                "session_id": target,
                "old_session_id": session_id,
                "existing": True,
                "path": f"/c/{target}",
                "done": True,
            }
        rows = await asyncio.to_thread(sessions.list_top_level)
        for child in lead_handoff.children_of(rows, session_id):
            if not await _may_write_session(user, child.id):
                return _error(
                    403,
                    ErrorCode.FORBIDDEN,
                    f"only the owner can hand off session {session_id}: it does not own "
                    f"its child {child.id}",
                )

        async def same_owner(other: str) -> bool | None:
            who = _acl_user(user)
            if who is None:
                return True
            if _permission_store() is None:
                return None  # no store to ask: unknown, never "not yours"
            try:
                return await asyncio.to_thread(_owns_session, who, other)
            except Exception:  # noqa: BLE001 (cannot tell: unknown, never "not yours")
                return None

        verdict = (
            await lead_handoff.target_ok(_conversation, same_owner, target)
            if target is not None
            else lead_handoff.TARGET_OK
        )
        if verdict == lead_handoff.TARGET_UNKNOWN:
            return _error(
                503,
                CODE_HANDOFF_REFUSED,
                f"could not tell whether the new lead {target} is still live (a lookup "
                "failed). Nothing was changed; call hand_off again in a minute.",
            )
        if verdict == lead_handoff.TARGET_GONE:
            async with _loopback_client(request) as http:
                undone = await lead_handoff.clear_commit(
                    get_conversation_store(), http, session_id, target
                )
            if undone.problems:
                return _error(
                    502,
                    CODE_HANDOFF_REFUSED,
                    f"the new lead {target} is gone, archived or not yours, and putting the "
                    f"family back on this chat did not finish: {'; '.join(undone.problems)}. "
                    "Call hand_off again to retry.",
                )
            return _error(
                409,
                CODE_HANDOFF_REFUSED,
                f"the new lead {target} is gone, archived or not yours. The children, tasks and "
                "status were put back and the handoff mark was cleared; call hand_off again to "
                "start a fresh lead.",
            )
        started: dict[str, Any] = {}
        if target is None:
            refused = _handoff_refusal(old)
            if refused is not None:
                return refused
            # A handoff chat that hands off stays under its opener (display only).
            opener_label = labels.label(old.labels, labels.OPENED_BY)
            result = await _start_session(
                request,
                _handoff_request(old, body),
                user,
                handoff_from=session_id,
                extra_labels={labels.OPENED_BY: opener_label} if opener_label else None,
            )
            if isinstance(result, JSONResponse):
                return result
            started = result
            target = str(result["session_id"])
            # The one place two leads are linked in the Git mode store. A new lead this call made
            # is recorded as pending and linked; one found by its agent-writable ``ae.orch_key``
            # is linked only when that pending record names it (a retry after a failed brief).
            # Before the commit, so a failure here commits nothing.
            try:
                linked = await asyncio.to_thread(
                    functools.partial(
                        git_mode.link_handoff,
                        git_mode.shared_state(),
                        get_conversation_store(),
                        session_id,
                        target,
                        created=not result.get("existing"),
                    )
                )
            except git_mode.StoreError:
                return _git_mode_store_down(
                    f"the new lead {target} was started but nothing was committed; call "
                    "hand_off again and it finishes with the same new lead, which then keeps "
                    "its own Git mode (Ask unless the owner sets one)"
                )
            if not linked and result.get("existing"):
                _logger.warning(
                    "git mode: handoff %s reused %s, which it has no record of creating; "
                    "not linked, so %s keeps its own mode",
                    session_id,
                    target,
                    target,
                )
            # A retry after a failed brief finds the new lead by its key: post the packet now,
            # and never commit while the brief is unconfirmed.
            failure = await _confirm_handoff_brief(
                request, target, body.packet, delivered=not result.get("existing")
            )
            if failure is not None:
                return failure
            try:
                await _set_labels(
                    session_id,
                    {
                        labels.HANDOFF_TO: target,
                        labels.HANDOFF_PREV_STATUS: labels.status_of(old.labels) or labels.WORKING,
                        labels.HANDOFF: "",
                        labels.HANDOFF_AT: "",
                    },
                )
            except Exception as exc:  # noqa: BLE001 (the retry finds the same key and commits)
                _logger.warning("handoff: could not commit %s -> %s", session_id, target)
                return _error(
                    500,
                    CODE_HANDOFF_NOT_COMMITTED,
                    f"the new lead {target} was started but the old lead was not marked "
                    f"({exc.__class__.__name__}). Nothing else changed; call hand_off again "
                    "and it finishes with the same new lead.",
                    session_id=target,
                )
        with contextlib.suppress(Exception):
            await _set_labels(target, {labels.HANDOFF_FROM: session_id})
        async with _loopback_client(request) as http:
            finished = await lead_handoff.finish(
                get_conversation_store(), http, session_id, target
            )
        return {
            "ok": finished.done,
            "session_id": target,
            "old_session_id": session_id,
            "existing": resumed,
            "path": f"/c/{target}",
            "model": started.get("model"),
            "effort": started.get("effort"),
            "claude_account": started.get("claude_account"),
            "claude_account_note": started.get("claude_account_note"),
            **finished.as_dict(),
        }


async def _confirm_handoff_brief(
    request: Request, target: str, packet: str, *, delivered: bool
) -> JSONResponse | None:
    """Make sure the new lead has its brief, then label it ``ae.handoff_brief=posted``.

    *delivered* is true for a lead this call just created (the create posted the brief). For a
    lead found by key, the label says whether an earlier try got the brief there; without it
    the packet is posted now. The label is written only after the post succeeded.
    """
    if not delivered:
        conv = await _conversation(target)
        if conv is None:
            return _error(409, CODE_HANDOFF_REFUSED, f"the new lead {target} is gone; retry")
        if not labels.label(conv.labels, labels.HANDOFF_BRIEF):
            try:
                posted = await _loopback(
                    request, "POST", f"/v1/sessions/{target}/events", _message(packet)
                )
                failure = _post_failure(posted)
            except httpx.HTTPError as exc:
                failure = _transport_failure(exc, "posting the brief")
            if failure is not None:
                return _error(
                    502,
                    CODE_BRIEF_NOT_POSTED,
                    f"session {target} started but the brief was not posted: {failure}. "
                    "Nothing else changed; call hand_off again.",
                    session_id=target,
                )
    with contextlib.suppress(Exception):
        await _set_labels(target, {labels.HANDOFF_BRIEF: "posted"})
    return None


def _handoff_refusal(old: Conversation) -> JSONResponse | None:
    """Why *old* cannot hand off, or ``None``."""
    held = old.labels or {}
    if old.parent_conversation_id is not None or old.kind != "default" or old.archived:
        return _error(
            422, CODE_HANDOFF_REFUSED, "only a top-level chat can hand off; this one is not"
        )
    if labels.label(held, lead_handoff.WRAPPER_LABEL) != lead_handoff.CLAUDE_WRAPPER:
        return _error(422, CODE_HANDOFF_REFUSED, "only a Claude chat can hand off")
    if labels.orch_parent(held) is not None:
        return _error(
            422,
            CODE_HANDOFF_REFUSED,
            "this chat is a child of another lead; hand off that lead instead",
        )
    if labels.status_of(held) == labels.REFERENCE:
        return _error(409, CODE_HANDOFF_REFUSED, "this chat is already a reference")
    if not old.workspace or not old.host_id:
        return _error(
            409,
            CODE_HANDOFF_REFUSED,
            "this chat has no host and workspace to start the new lead on",
        )
    return None


@router.post(
    "/sessions/{session_id}/handoff/snooze",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def snooze_handoff(
    session_id: Annotated[str, Path(max_length=120)],
    body: EmptyBody,  # noqa: ARG001 (the route takes {} and nothing else)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """ "Not now" and Compact: no new suggestion until the context grew another 100k tokens."""
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return _error(403, ErrorCode.FORBIDDEN, f"only the owner can change session {session_id}")
    result = await lead_handoff.snooze(session_id)
    if isinstance(result, tuple):
        status, code, message = result
        return _error(status, code, message)
    return {"ok": True, "session_id": session_id, "snoozed_at": result}


# ── queued Compact (2026-11-06): the server saves the chat's notes, then compacts ──

CODE_COMPACT_UNSUPPORTED = "ae_compact_unsupported"
CODE_COMPACT_QUEUED = "ae_compact_queued"
CODE_COMPACT_SENDING = "ae_compact_sending"
CODE_COMPACT_OFF = "ae_compact_off"


class CompactQueueBody(BaseModel):
    """Queue a Compact; ``snooze`` also snoozes the dock card's suggestion after it ran."""

    model_config = ConfigDict(extra="forbid")

    snooze: bool = False


class CompactSeenBody(BaseModel):
    """The page showed a stored failure."""

    model_config = ConfigDict(extra="forbid")

    failure_id: Annotated[str, Field(max_length=64)]


def _compact_view(session_id: str) -> dict[str, Any]:
    driver = compact_queue.current()
    phase, failure = driver.state(session_id) if driver is not None else (None, None)
    return {
        "session_id": session_id,
        "phase": phase,
        "failure": (
            {"id": failure.id, "message": failure.message, "at": failure.at} if failure else None
        ),
    }


async def _compact_session(
    session_id: str, user: str | None
) -> tuple[Conversation | None, JSONResponse | None]:
    """The chat, or the 404 / 403 answer."""
    conv = await _conversation(session_id)
    if conv is None:
        return None, _not_found(f"no session {session_id}")
    if not await _may_write_session(user, session_id):
        return None, _error(
            403, ErrorCode.FORBIDDEN, f"only the owner can change session {session_id}"
        )
    return conv, None


@router.get("/sessions/{session_id}/compact", response_model=None)
async def get_compact(
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Where the chat's queued Compact stands, and a failure the page has not shown yet."""
    _, refused = await _compact_session(session_id, user)
    if refused is not None:
        return refused
    return _compact_view(session_id)


@router.post(
    "/sessions/{session_id}/compact",
    response_model=None,
    status_code=202,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def queue_compact(
    session_id: Annotated[str, Path(max_length=120)],
    body: CompactQueueBody,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Queue a Compact: at the end of a real turn the chat saves its notes, then compacts."""
    conv, refused = await _compact_session(session_id, user)
    if refused is not None or conv is None:
        return refused or _not_found(f"no session {session_id}")
    if labels.label(conv.labels or {}, lead_handoff.WRAPPER_LABEL) != lead_handoff.CLAUDE_WRAPPER:
        return _error(
            422,
            CODE_COMPACT_UNSUPPORTED,
            "Queued Compact runs only in Claude Code chats. "
            "Send /compact from the composer instead.",
        )
    driver = compact_queue.current()
    if driver is None:
        return _error(
            503,
            CODE_COMPACT_OFF,
            f"Queued Compact is off on this server ({compact_queue.ENABLED_ENV}=0).",
        )
    try:
        driver.queue(session_id, snooze=body.snooze)
    except compact_queue.AlreadyQueued as exc:
        return _error(
            409, CODE_COMPACT_QUEUED, "A compact is already queued for this chat.", phase=exc.phase
        )
    return {"session_id": session_id, "phase": "queued"}


@router.delete(
    "/sessions/{session_id}/compact",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],
)
async def cancel_compact(
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Cancel the chat's queued Compact (also fine when there is none)."""
    _, refused = await _compact_session(session_id, user)
    if refused is not None:
        return refused
    driver = compact_queue.current()
    if driver is not None:
        try:
            driver.cancel(session_id)
        except compact_queue.CompactSending:
            return _error(
                409,
                CODE_COMPACT_SENDING,
                "The compact is already going out and cannot be cancelled.",
                phase="compacting",
            )
    return {"session_id": session_id, "phase": None}


@router.post(
    "/sessions/{session_id}/compact/seen",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def compact_seen(
    session_id: Annotated[str, Path(max_length=120)],
    body: CompactSeenBody,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The page showed the stored failure: forget it."""
    _, refused = await _compact_session(session_id, user)
    if refused is not None:
        return refused
    driver = compact_queue.current()
    if driver is not None:
        driver.ack(session_id, body.failure_id)
    return {"ok": True}


@router.post("/gate/{session_id}/reply", response_model=None)
async def gate_reply(
    request: Request,
    session_id: str,
    body: GateReply,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Answer an open gate: post the letter as the session's next user turn.

    The agent wrote the gate and waits for the call; the call is one word. It
    goes through ``POST /v1/sessions/{id}/events`` as the caller, the same way
    a typed reply would, then the session's ``ae.gate`` flips to ``answered``.
    A session the caller cannot open answers like one that does not exist
    (2026-10-28), so the route is no oracle for another user's sessions.
    """
    conv = await _conversation(session_id)
    if conv is None or not await _may_open_session(request, user, session_id):
        return _not_found(f"no session {session_id}")
    gate = labels.label(conv.labels, labels.GATE)
    if gate != labels.GATE_OPEN:
        # A stale button or a double click must not drop a bare letter into a
        # session with nothing to answer.
        return _error(
            409,
            ErrorCode.CONFLICT,
            f"no open gate on session {session_id}: ae.gate is {gate or 'unset'}",
        )
    text = GATE_REPLY_TEXT[body.route]
    event = {
        "type": "message",
        "data": {"role": "user", "content": [{"type": "input_text", "text": text}]},
    }
    try:
        response = await _loopback_post(request, f"/v1/sessions/{session_id}/events", event)
    except httpx.HTTPError as exc:
        reason = _transport_failure(exc, "posting the reply")
        return _error(502, CODE_REPLY_NOT_POSTED, f"posting the reply failed: {reason}")
    if response.status_code >= 300:
        return _error(
            502,
            CODE_REPLY_NOT_POSTED,
            f"posting the reply failed: {response.status_code} {response.text[:200]}",
        )
    if denied := compact_queue.denied_reason(response.text):
        return _error(502, CODE_REPLY_NOT_POSTED, f"posting the reply failed: refused: {denied}")
    await _set_labels(session_id, {labels.GATE: labels.GATE_ANSWERED})
    your_move.forget_answer()
    return {"posted": True, "route": body.route, "text": text, "status": response.status_code}


# One lock per session marked done; a few bytes each, never pruned.
_DONE_LOCKS: dict[str, asyncio.Lock] = {}


@router.post(
    "/sessions/{session_id}/done",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the id is the whole request
)
async def session_done(
    request: Request,
    session_id: str,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Mark a session done and ask it about cleanup (2026-11-30).

    ``ae.status`` goes to ``review`` through ``PATCH /v1/sessions/{id}`` as the
    caller, the write the button made before, so its checks and side effects
    stay. Then :data:`DONE_CLEANUP_TEXT` is posted as the session's next user
    turn. It is a server note (:mod:`ae_omni_policies.continuation`), so the
    slot cap passes it without a claim and the session stays in ``review``. A
    session already in ``review`` or ``reference`` is left alone, so a second
    click (the other card, a stale one) sends no second turn. Once the status
    is set it stands: a question that did not send answers 200 with ``asked``
    false and why. A session the caller cannot open answers like one that does
    not exist.
    """
    missing = f"no session {session_id}"
    if await _conversation(session_id) is None or not await _may_open_session(
        request, user, session_id
    ):
        return _not_found(missing)
    path = f"/v1/sessions/{quote(session_id, safe='')}"
    # The server is one process, so a process-local lock stops two clicks both reading "working".
    async with _DONE_LOCKS.setdefault(session_id, asyncio.Lock()):
        conv = await _conversation(session_id)
        if conv is None:
            return _not_found(missing)
        current = labels.status_of(conv.labels)
        if current in (labels.REVIEW, labels.REFERENCE):
            return {"status": current, "asked": False, "reason": "already-done"}
        try:
            patched = await _loopback(
                request, "PATCH", path, {"labels": {labels.STATUS: labels.REVIEW}}
            )
        except httpx.HTTPError as exc:
            reason = _transport_failure(exc, "marking the session done")
            return _error(502, CODE_DONE_NOT_SET, f"marking the session done failed: {reason}")
        if patched.status_code >= 300:
            return _error(
                502,
                CODE_DONE_NOT_SET,
                f"marking the session done failed: {patched.status_code} {patched.text[:200]}",
            )
    your_move.forget_answer()

    def not_asked(reason: str) -> dict[str, Any]:
        return {"status": labels.REVIEW, "asked": False, "reason": reason}

    event = {
        "type": "message",
        "data": {"role": "user", "content": [{"type": "input_text", "text": DONE_CLEANUP_TEXT}]},
    }
    try:
        response = await _loopback_post(request, f"{path}/events", event)
    except httpx.HTTPError as exc:
        return not_asked(_transport_failure(exc, "posting the cleanup question"))
    if response.status_code >= 300:
        _logger.warning("posting the cleanup question answered %s", response.status_code)
        return not_asked(f"posting the cleanup question failed: {response.status_code}")
    # A policy refusal is a 2xx with ``denied``: the turn never reached the session.
    try:
        answer = response.json()
    except ValueError:
        answer = None
    if isinstance(answer, dict) and answer.get("denied"):
        return not_asked("a policy refused the cleanup question")
    return {"status": labels.REVIEW, "asked": True}


# ── Git mode: how a chat's pull requests merge (2026-12-11, :mod:`.git_mode`) ──────────────

_GITHUB_PULL_URL = re.compile(r"https://github\.com/[^/\s]+/[^/\s]+/pull/[1-9][0-9]*/?")


class GitModeRequest(BaseModel):
    """``PUT /v1/ae/sessions/{id}/git-mode``: the mode, nothing else."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["ask", "ready", "main"]


class BranchClaimRequest(BaseModel):
    """``POST /v1/ae/sessions/{id}/branch-claim``: the repository and the new branch."""

    model_config = ConfigDict(extra="forbid")

    repo: str = Field(min_length=3, max_length=200)
    branch: str = Field(min_length=1, max_length=200)


_CLAIM_CODES = {
    400: ErrorCode.INVALID_INPUT,
    401: ErrorCode.UNAUTHORIZED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    409: ErrorCode.CONFLICT,
    422: ErrorCode.INVALID_INPUT,
}


class GitModeClearLead(BaseModel):
    """``POST /v1/ae/git-mode/clear-lead``: a pull request and the dead lead to take out."""

    model_config = ConfigDict(extra="forbid")

    pr: str = Field(max_length=300)
    lead_id: str = Field(min_length=1, max_length=120)


async def _git_mode_of(session_id: str) -> git_mode.Resolved:
    """The session's resolved mode. :raises git_mode.StoreError: The store cannot be read."""
    return await asyncio.to_thread(git_mode.resolve, session_id, get_conversation_store())


def _git_mode_store_down(what: str) -> JSONResponse:
    return _error(
        503,
        ErrorCode.INTERNAL_ERROR,
        f"The server's Git mode file cannot be read or saved, so {what}; pull requests ask you "
        "until it is repaired. Check the server log.",
    )


def _git_mode_view(held: git_mode.Resolved) -> dict[str, Any]:
    return {
        "session_id": held.session_id,
        "mode": held.mode,
        "label": git_mode.LABELS[held.mode],
        "default": held.default,
        "lead_id": held.lead_id if held.is_child else None,
    }


async def _owns_by_grant(user: str | None, session_id: str) -> bool:
    """Whether *user* holds the session's owner grant (``owner_only=True``: a share or an admin
    does not count); true on a single-user runtime; any failure is a no."""
    who = _acl_user(user)
    if who is None:
        return True
    try:
        owner = await asyncio.to_thread(
            get_conversation_store().get_session_owner, session_id, owner_only=True
        )
    except Exception:  # noqa: BLE001 (cannot tell, so no)
        _logger.warning("git mode: owner lookup failed for %s", session_id, exc_info=True)
        return False
    return isinstance(owner, str) and owner == who


_LOOKUP_FAILED = object()


async def _lead_owner(session_id: str) -> object:
    """The owner of *session_id* by grant; ``None`` for a deleted session or one with no owner
    grant (a dead lead); :data:`_LOOKUP_FAILED` when the store could not be asked."""
    store = get_conversation_store()
    try:
        if await asyncio.to_thread(store.get_conversation, session_id) is None:
            return None
        owner = await asyncio.to_thread(store.get_session_owner, session_id, owner_only=True)
    except Exception:  # noqa: BLE001 (cannot tell, which the caller treats as no)
        _logger.warning("git mode: owner lookup failed for %s", session_id, exc_info=True)
        return _LOOKUP_FAILED
    return owner if isinstance(owner, str) and owner else None


def reset_gate_pull_cache() -> None:
    """Forget the gate's cached pull request reads and confirmed created claims (tests)."""
    git_mode_pulls.reset()
    git_mode_created.reset()


async def _tell_look_withdrawn(request: Request, url: str, approval: Mapping[str, Any]) -> None:
    """One server note into the lead chat: the owner's look approval of *url* was voided."""
    post = functools.partial(merge_watch.post_live, request.app, _owner_identity)
    await merge_watch.tell_look_withdrawn(post, url, approval)


async def _tell_yes_withdrawn(request: Request, url: str, yes: Mapping[str, Any]) -> None:
    """One server note into the lead chat: the owner's Merge for me yes for *url* was voided."""
    post = functools.partial(merge_watch.post_live, request.app, _owner_identity)
    await merge_watch.tell_yes_withdrawn(post, url, yes)


#: Issue events that void the owner's Merge for me yes when GitHub shows one after the press:
#: the head cannot be trusted to be the one the owner said yes to (a force-push back to the
#: same SHA), or the pull request was closed, reopened, drafted or moved to another base.
_YES_VOIDING_EVENTS = frozenset(
    {
        "head_ref_force_pushed",
        "head_ref_deleted",
        "head_ref_restored",
        "closed",
        "reopened",
        "convert_to_draft",
        "ready_for_review",
        "base_ref_changed",
        "base_ref_force_pushed",
    }
)


def _event_at(row: Mapping[str, Any]) -> float | None:
    raw = row.get("created_at")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


async def _no_change_since_yes(request: Request, url: str, yes: Mapping[str, Any]) -> bool:
    """Whether GitHub's issue events show nothing since the owner's yes that voids it
    (:data:`_YES_VOIDING_EVENTS`). GitHub stamps events in whole seconds, so anything in the
    press's own second counts as after it (the press time is taken before the route's reads),
    and an event with no readable time counts as after. One that does deletes the yes for good
    and tells the lead chat. The read is shared and cached with the gate's pull reads and has a
    budget of its own (:func:`git_mode_pulls.read_events`); a failed read, a spent budget, or a
    cached read taken before the press answers ``False`` without deleting it (``owner_yes``
    stays false until a read succeeds). Read only when an otherwise valid yes is stored."""
    parsed = prs.parse_pull_url(url)
    settings = github.GitHubSettings.from_env()
    if parsed is None or not settings.configured:
        return False

    async def fetch(_key: str) -> dict[str, Any] | None:
        try:
            async with github.GitHubClient(settings, app_reads=False) as client:
                return {"events": await client.issue_events(*parsed)}
        except github.GitHubError:
            _logger.warning("git mode: could not read the events of %s", url)
            return None

    pressed = float(yes["at"])
    since = float(math.floor(pressed))
    got = await git_mode_pulls.read_events(url, fetch)
    if got.pull is None or got.read_at is None or got.read_at < pressed:
        return False
    for row in got.pull.get("events") or []:
        if not isinstance(row, Mapping) or row.get("event") not in _YES_VOIDING_EVENTS:
            continue
        at = _event_at(row)
        if at is not None and at < since:
            continue
        try:
            gone = await asyncio.to_thread(void_yes_now, url, pressed)
        except git_mode.StoreError:
            return False
        if gone is not None:
            await _tell_yes_withdrawn(request, url, gone)
        return False
    return True


def void_yes_now(url: str, at: float) -> dict[str, Any] | None:
    """:func:`git_mode.void_yes` on the shared store (a seam for tests)."""
    return git_mode.void_yes(git_mode.shared_state(), url, at)


async def _owns_every_lead(user: str | None, leads: Iterable[str]) -> bool:
    """Whether *user* holds the owner grant on every live one of *leads* (none at all is a no).

    A deleted lead, or one with no owner grant, is skipped: its mode stays in the floor, and
    the owner of the others can still approve (or clear it with ``clear-lead``). A lead another
    user owns is a no (the round 5 skip was reverted on 2026-12-11: it let a second user's
    look card approve the owner's pull request). A lookup that fails is a no. True on a
    single-user runtime.
    """
    wanted = sorted(set(leads))
    if not wanted:
        return False
    who = _acl_user(user)
    if who is None:
        return True
    for lead in wanted:
        owner = await _lead_owner(lead)
        if owner is _LOOKUP_FAILED or (owner is not None and owner != who):
            return False
    return True


async def _owns_any(user: str | None, sessions: Iterable[str]) -> bool:
    """Whether *user* holds the owner grant on at least one of *sessions* (a failed lookup is a
    no for that one). True on a single-user runtime."""
    who = _acl_user(user)
    if who is None:
        return True
    for sid in sorted(set(sessions)):
        if await _lead_owner(sid) == who:
            return True
    return False


async def _cookie_unchecked(request: Request, user: str | None) -> JSONResponse | None:
    """A 403 when the browser check could not look at a session cookie (a single-user runtime
    or a provider without one), where ``require_browser_caller`` alone proves nothing; the same
    refusal as Away and :func:`browser_click.installed`. ``None`` when the cookie was checked."""
    _, checked = await browser_problem(request, user)
    if checked:
        return None
    return _error(
        403,
        ErrorCode.FORBIDDEN,
        "This needs the browser sign-in check, which is not installed here (no session cookie "
        "to check); nothing changed.",
    )


class QuietRunRequest(BaseModel):
    """``PUT /v1/ae/scheduled-tasks/{id}/run-settings``: whether the task's runs go quiet, the
    Git mode they start in, and what the run's pull request must look like (2026-12-14). With
    ``quiet`` false the other fields are stored but inert: nothing is applied to a run."""

    model_config = ConfigDict(extra="forbid")

    quiet: bool
    mode: Literal["ask", "ready", "main"]
    branch: str = Field(min_length=1, max_length=200)
    repo: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
    bot: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}(\[bot\])?$")


def _quiet_view(row: scheduled_quiet.TaskRow | None, current: str) -> dict[str, Any]:
    if row is None:
        return {"configured": False}
    return {
        "configured": True,
        "quiet": row.quiet,
        "mode": row.mode,
        "branch": row.branch,
        "repo": row.repo,
        "bot": row.bot,
        "set_by": row.set_by,
        "set_at": row.set_at,
        # False after the task was edited: its runs stay visible until the owner saves again.
        "current": row.fingerprint == current,
    }


async def _quiet_task(user: str | None, task_id: str) -> tuple[Any, Any] | JSONResponse:
    """The task store and the task, or the 404 or 403 answer: the task must exist and, with
    accounts on, belong to the caller."""
    tasks = scheduled_quiet.task_store(get_conversation_store())
    task = await asyncio.to_thread(tasks.get, task_id)
    if task is None or task.state == "deleted":
        return _not_found(f"no scheduled task {task_id}")
    who = _acl_user(user)
    if who is not None and task.user_id != who:
        return _error(
            403,
            ErrorCode.FORBIDDEN,
            "Only the task's owner can change its quiet-run settings; nothing changed.",
        )
    return tasks, task


@router.get("/scheduled-tasks/{task_id}/run-settings", response_model=None)
async def get_quiet_run_settings(
    task_id: Annotated[str, Path(max_length=64)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """A task's quiet-run setting, or ``configured: false``. The task's owner only."""
    found = await _quiet_task(user, task_id)
    if isinstance(found, JSONResponse):
        return found
    tasks, task = found
    try:
        row = await asyncio.to_thread(scheduled_quiet.get_task, tasks, task_id)
        current = await asyncio.to_thread(scheduled_quiet.fingerprint, tasks, task)
    except scheduled_quiet.StoreError:
        return _error(503, ErrorCode.INTERNAL_ERROR, "The quiet-run table cannot be read.")
    return _quiet_view(row, current)


@router.put(
    "/scheduled-tasks/{task_id}/run-settings",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def set_quiet_run_settings(
    request: Request,
    task_id: Annotated[str, Path(max_length=64)],
    body: QuietRunRequest,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Save a task's quiet-run setting, fingerprinted from the task as it is now. The owner's
    browser click only (``require_browser_caller``: no bearer, no machine token), and only the
    task's owner. Editing the task afterwards switches quiet off until this is saved again."""
    if (unchecked := await _cookie_unchecked(request, user)) is not None:
        return unchecked
    found = await _quiet_task(user, task_id)
    if isinstance(found, JSONResponse):
        return found
    tasks, task = found
    who = _acl_user(user) or RESERVED_USER_LOCAL
    try:
        row = await asyncio.to_thread(
            lambda: scheduled_quiet.set_task(tasks, task, owner=who, **body.model_dump())
        )
    except scheduled_quiet.StoreError:
        return _error(503, ErrorCode.INTERNAL_ERROR, "The quiet-run table cannot be saved.")
    _logger.info("quiet-run settings of task %s saved by %s (quiet=%s)", task_id, who, body.quiet)
    return _quiet_view(row, row.fingerprint)


@router.get("/sessions/{session_id}/git-mode", response_model=None)
async def get_git_mode(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The chat's Git mode for the composer chip: ``mode``, its ``label``, whether it is the
    ``default`` (nothing stored) and ``lead_id`` when the chat is a family child, whose mode is
    its lead's, and ``may_run_bridge`` (:func:`_may_run_bridge`, GET only). Any caller who may
    open the session. 503 when the store cannot be read."""
    if await _conversation(session_id) is None or not await _may_open_session(
        request, user, session_id
    ):
        return _not_found(f"no session {session_id}")
    try:
        view = _git_mode_view(await _git_mode_of(session_id))
    except git_mode.StoreError:
        return _git_mode_store_down("the chat's Git mode is not shown")
    return {**view, "may_run_bridge": await _may_run_bridge(session_id)}


async def _may_run_bridge(session_id: str) -> bool:
    """:func:`git_mode.may_run_bridge` for this chat; false when anything cannot be read."""

    def read() -> bool:
        store = get_conversation_store()
        return git_mode.may_run_bridge(
            git_mode.shared_state(),
            store,
            session_id,
            lambda: scheduled_quiet.fired_by_schedule(store, session_id),
        )

    try:
        return await asyncio.to_thread(read)
    except Exception:  # noqa: BLE001 (the mode is still answered)
        _logger.warning(
            "git mode: could not tell whether %s may run a bridge", session_id, exc_info=True
        )
        return False


@router.put(
    "/sessions/{session_id}/git-mode",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def set_git_mode(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    body: GitModeRequest,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Set a lead chat's Git mode. The owner's browser click only: ``require_browser_caller``
    (no bearer, no machine token) and the session's owner grant, as the master chat's mode.

    A family child is refused with 409 and its ``lead_id``: it uses its lead's mode. A change
    posts one fixed server note into the chat (:data:`git_mode.NUDGE_TEXTS`) so an idle chat
    learns of it; an archived, parked or closed chat, a master chat set to Off, and a chat
    created moments ago with no message yet get none.
    Refused (403) where the browser check has no session cookie to look at.
    """
    if (unchecked := await _cookie_unchecked(request, user)) is not None:
        return unchecked
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found(f"no session {session_id}")
    if not await _owns_by_grant(user, session_id):
        return _error(
            403,
            ErrorCode.FORBIDDEN,
            "Only the chat's owner can set its Git mode, from the chat's own page; "
            "nothing changed.",
        )
    try:
        held = await _git_mode_of(session_id)
    except git_mode.StoreError:
        return _git_mode_store_down("nothing was changed")
    if held.is_child:
        return _error(
            409,
            ErrorCode.CONFLICT,
            "This chat is a helper in a family and uses its lead's Git mode; set it on the "
            "lead chat. Nothing changed.",
            lead_id=held.lead_id,
        )
    who = _acl_user(user) or RESERVED_USER_LOCAL
    try:
        previous = await asyncio.to_thread(
            git_mode.set_mode, git_mode.shared_state(), session_id, body.mode, who
        )
    except git_mode.StoreError:
        return _git_mode_store_down("nothing was changed")
    _logger.info("git mode of %s set to %s by %s", session_id, body.mode, who)
    try:
        view = _git_mode_view(await _git_mode_of(session_id))
    except git_mode.StoreError:
        view = {**_git_mode_view(held), "mode": body.mode, "label": git_mode.LABELS[body.mode]}
    answer: dict[str, Any] = {
        **view,
        "previous": previous,
        "nudged": False,
    }
    if (previous or git_mode.DEFAULT_MODE) == body.mode:
        return {**answer, "nudge": "unchanged"}
    answer["nudge"] = await _git_mode_nudge(request, conv, session_id, body.mode)
    answer["nudged"] = answer["nudge"] == "posted"
    return answer


#: How long after its creation an empty chat still counts as waiting for its first message; a
#: sandbox can take over a minute between the two.
_NOT_STARTED_S = 120


async def _not_started(conv: Conversation, session_id: str) -> bool:
    """Whether the chat was just created and holds no message yet. The New session screen sets
    the mode before the first message (2026-12-31), and a note then would wake the chat ahead of
    it. An older empty chat may have started: a native terminal chat mirrors its first web
    message late. A missing or odd creation time, or a failed read, is a no, so the note still
    goes out."""
    born = getattr(conv, "created_at", None)
    if not isinstance(born, int | float) or not 0 <= time.time() - born < _NOT_STARTED_S:
        return False
    try:
        page = await asyncio.to_thread(
            get_conversation_store().list_items, session_id, limit=1, order="desc", type="message"
        )
    except Exception:  # noqa: BLE001 (cannot tell, so the chat is told)
        _logger.warning("git mode: message read failed for %s", session_id, exc_info=True)
        return False
    return not page.data


async def _git_mode_nudge(request: Request, conv: Conversation, session_id: str, mode: str) -> str:
    """Post the mode's fixed note into the chat as the owner; answers ``posted`` or why not."""
    status = labels.status_of(conv.labels)
    if conv.archived or status in (labels.PARKED, labels.REFERENCE):
        return f"skipped: the chat is {'archived' if conv.archived else status}"
    if await asyncio.to_thread(master_mode.master_off, session_id):
        return "skipped: the master chat is Off"
    if await _not_started(conv, session_id):
        return "skipped: the chat has not started"
    try:
        posted = await _loopback_post(
            request,
            f"/v1/sessions/{quote(session_id, safe='')}/events",
            _message(git_mode.NUDGE_TEXTS[mode]),
        )
    except httpx.HTTPError as exc:
        return f"not posted: {_transport_failure(exc, 'posting the Git mode note')}"
    if not 200 <= posted.status_code < 300:
        return f"not posted: the server answered {posted.status_code}"
    try:
        parsed = posted.json()
    except ValueError:
        parsed = None
    if isinstance(parsed, dict) and parsed.get("denied"):
        return "not posted: a policy refused it"
    return "posted"


@router.post(
    "/sessions/{session_id}/branch-claim",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def claim_session_branch(
    request: Request,
    session_id: Annotated[str, Path(max_length=120)],
    body: BranchClaimRequest,
) -> dict[str, Any] | JSONResponse:
    """Claim a new branch for the chat, first claim wins (2026-12-14, ``claim_branch``).

    A lead calls it after ``git worktree add -b`` and before the branch's first commit. The
    server stamps the claim with its own clock (:func:`git_mode.put_claim`); a pull request
    later opened from that branch by the chat counts as the chat's own (:mod:`.git_mode_created`),
    which can lift the chat's own Ask seed on it. Needs edit access to the session; 409 when the
    branch already exists on GitHub or another chat claimed it first (that claim is then
    contested and counts for nobody); 422 for a bad or automation branch name or a repository
    outside the ``ae-merge`` policy; 429 past a rate limit; 503 when GitHub, the policy or the
    store cannot be read (nothing is written). Every check lives in
    :func:`git_mode_guard.claim_branch`.
    """
    if await _conversation(session_id) is None:
        return _not_found(f"no session {session_id}")
    answer = await git_mode_guard.claim_branch(request.scope, session_id, body.repo, body.branch)
    if answer.status != 200:
        code = _CLAIM_CODES.get(answer.status, ErrorCode.INTERNAL_ERROR)
        return _error(answer.status, code, answer.detail)
    return {
        "ok": True,
        "outcome": answer.outcome,
        "repo": body.repo.strip().lower(),
        "branch": body.branch.strip(),
        "message": answer.detail,
    }


async def _carried_look_needs_read(
    url: str, pulled: git_mode_pulls.PullRead, asked_at: float
) -> bool:
    """Whether *pulled* is older than this request (*asked_at*) while canonical *url*'s stored
    look approval has carried, or would carry to the head it shows: that answer needs a read of
    its own (:func:`git_mode.gate_read`)."""
    if pulled.pull is None or pulled.read_at is None or pulled.read_at >= asked_at:
        return False
    try:
        look = await asyncio.to_thread(git_mode.look_approval, git_mode.shared_state(), url)
    except git_mode.StoreError:
        return False  # the gate's own read of the store asks
    head = str((pulled.pull.get("head") or {}).get("sha") or "").lower()
    return look is not None and ("seen" in look or look["head"] != head)


@router.get("/git-mode", response_model=None)
async def git_mode_for_pull(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    pr: Annotated[str, Query(max_length=300)],
) -> dict[str, Any] | JSONResponse:
    """The Git mode ``ae-merge`` applies to one pull request, read by its URL (2026-12-11).

    Any signed-in caller: the gate runs as the box user with the normal bearer token. Exactly
    ``{"pr", "mode", "reason", "ask_reason", "sessions", "head", "away", "look_approved"}`` with
    a 200, ``mode`` always ``ask``, ``ready`` or ``main``, ``ask_reason`` one of
    :data:`git_mode.ASK_REASONS` when ``mode`` is ``ask`` and ``null`` otherwise; a 400 for a
    URL that is not ``https://github.com/<owner>/<repo>/pull/<n>``.

    Threat model: no agent can write a mode, but any agent with edit access can change which
    chats track a pull request (upstream's tracked-PR route checks nothing more), a runner's
    tracked list can be unreadable, and reading a thousand chats cannot finish inside the
    gate's curl. So this read touches no chat: the Git mode store is the authority
    (:mod:`.git_mode`). Each pull request keeps its trackers (the sessions last seen tracking
    it) and its floor (every lead the server ever saw tracking it, at the strictest mode it
    held), recorded by the background scan of every chat (:mod:`.git_mode_scan`), every attach
    or remove (:mod:`.git_mode_guard`), the other tracked pull request scans, look cards and
    the merge watcher. The answer is the stricter of the current trackers' lead modes and the
    floor; moving the pull request lowers nothing. Only the owner changing a chat's mode, the
    owner clearing a deleted lead, or the pull request merging lowers it.

    Fails closed (``ask``): GitHub naming another repository for the URL, a store that cannot be
    read or saved, GitHub unread or with no head (``github``), or no record of the pull request
    (``untracked``: no tracker and no floor lead, or a repository outside the ``ae-merge``
    policy, answered without reading GitHub; a floor with no current tracker reads the floor's
    mode).

    ``away`` is true when the caller's Away is on, the master chat's own merge check passed
    this head in the current window and the mode already allows a merge; it never changes
    ``mode``, so Away cannot merge a pull request whose chat is set to Ask (the merge check's
    caller is named by the agent and cannot be verified by the server).
    ``look_approved`` is true only when a look approval is stored for exactly ``head``, the user
    who approved it holds the owner grant on every live tracking and floor lead (a deleted or
    ownerless lead is skipped), and ``ask_reason`` is ``mode`` or ``null``. The first read that
    sees another head or a closed pull request deletes the approval for good, unless GitHub shows
    that the new commits touch no screen (:mod:`.look_carry`): then it moves to the new head.
    A look approval that moved counts only on a read of GitHub made for this request.
    ``head`` is GitHub's head SHA now, ``null`` when unread.
    """
    raw = pr.strip()
    url = master_mode.canonical_pr(raw) if _GITHUB_PULL_URL.fullmatch(raw) else None
    parsed = prs.parse_pull_url(url or "")
    if url is None or parsed is None:
        return _error(
            400,
            ErrorCode.INVALID_INPUT,
            "pr must be a pull request URL of the form https://github.com/<owner>/<repo>/pull/<n>.",
        )
    repo, _number = parsed
    found = git_mode.Tracking()
    if not git_mode.policy_covers(url):
        # No floor is ever kept outside the ae-merge policy: answer before spending the
        # GitHub read budget on it (2026-12-11).
        found.outside_policy = True
        return git_mode.gate_answer(url, found)
    # The pull request first, so the store is read after every await (one store lock).
    asked_at = time.time()
    pulled = await git_mode_pulls.read(url, _read_pull)
    if await _carried_look_needs_read(url, pulled, asked_at):
        again = await git_mode_pulls.read(url, _read_pull, fresh=True)
        if again.pull is not None:
            pulled = again  # else the older read answers, and a carried look does not count
    pull = pulled.pull
    sha = str(((pull or {}).get("head") or {}).get("sha") or "").lower()
    found.head = sha if master_mode.full_sha(sha) else None
    if pulled.over_budget:
        found.github_problem = (
            "The server's budget of GitHub reads for this check is spent for the minute, so "
            "it asks. Try again in a minute."
        )
    elif pull is None:
        found.github_problem = "GitHub could not be read for this pull request, so it asks."
    named = str((((pull or {}).get("base") or {}).get("repo") or {}).get("full_name") or "")
    if pull is not None and named.lower() != repo:
        found.alias_problem = (
            f"GitHub names this pull request's repository {named or 'nothing'}, not {repo}, "
            "so it asks the owner."
        )
    pull_state = prs.pull_state(pull) if pull is not None else None
    found.pull_state = pull_state
    proof = await look_carry.prove(url, pull) if pull is not None else None
    try:
        read = await asyncio.to_thread(
            git_mode.gate_read,
            git_mode.shared_state(),
            get_conversation_store(),
            url,
            pull_state,
            found.head,
            observed_at=pulled.read_at,
            merged_at=git_mode.merged_at_of(url, pull),
            proof=proof,
            needs_look=pull is not None and look_carry.asks_look(pull),
            asked_at=asked_at,
        )
    except git_mode.StoreError:
        _logger.warning("git mode: the store could not be read or saved", exc_info=True)
        found.store_problem = (
            "The stored Git modes could not be read or saved, so this asks the owner."
        )
    else:
        found.leads, found.floor, found.floor_leads = read.leads, read.floor, read.floor_leads
        found.floor_seeds = read.floor_seeds
        found.approved_head, found.approved_by = read.approved_head, read.approved_by
        if read.withdrawn is not None:
            await _tell_look_withdrawn(request, url, read.withdrawn)
        if found.approved_by is not None and found.approved_head == found.head:
            found.approver_owns = await _owns_every_lead(
                found.approved_by, {*found.leads, *found.floor_leads}
            )
        if read.yes_withdrawn is not None:
            await _tell_yes_withdrawn(request, url, read.yes_withdrawn)
        yes = read.yes
        if yes is not None and yes["head"] == found.head and pull_state == "open":
            found.yes = yes
            found.yes_owner_owns = await _owns_every_lead(
                yes["by_user"], {*found.leads, *found.floor_leads}
            )
            if found.yes_owner_owns:
                found.yes_events_ok = await _no_change_since_yes(request, url, yes)
                if not found.yes_events_ok and yes.get("covers_look"):
                    # The events check deleted the yes (and the look approval its press wrote),
                    # or could not verify it (a failed read or a spent budget, the yes kept).
                    # Either way a look approval that press wrote does not count in this
                    # answer; a look card's own approval does (a store error asks).
                    try:
                        still = await asyncio.to_thread(
                            git_mode.look_approval, git_mode.shared_state(), url
                        )
                    except git_mode.StoreError:
                        still = None
                    if still is None or still["card"] == git_mode.MERGE_FOR_ME_CARD:
                        found.approved_head, found.approver_owns = None, False
                    elif still["head"] != found.approved_head:
                        found.approved_head, found.approver_owns = still["head"], False
    held = await _mode_now(user)
    if held.get("mode") == "away" and found.head is not None:
        checked = await asyncio.to_thread(
            master_chat.store().checked_in_window, _master_key(user), url
        )
        found.away_head_ok = checked == found.head
    return git_mode.gate_answer(url, found)


@router.get("/git-mode/merged", response_model=None, dependencies=[Depends(require_ae_user)])
async def git_mode_of_merged_pull(
    pr: Annotated[str, Query(max_length=300)],
) -> dict[str, Any] | JSONResponse:
    """The Git mode a pull request merged under, from the store alone (2026-12-31): exactly
    ``{"pr", "merged", "mode"}``. ``merged`` is true only once the server noted the merge;
    ``mode`` is the strictest its chats held then, or ``null`` when that is unknown. Any
    signed-in caller, as ``GET /v1/ae/git-mode``; a 400 for any other URL, a 503 when the store
    cannot be read."""
    raw = pr.strip()
    url = master_mode.canonical_pr(raw) if _GITHUB_PULL_URL.fullmatch(raw) else None
    if url is None or prs.parse_pull_url(url) is None:
        return _error(
            400,
            ErrorCode.INVALID_INPUT,
            "pr must be a pull request URL of the form https://github.com/<owner>/<repo>/pull/<n>.",
        )
    merged, mode = False, None
    if git_mode.policy_covers(url):
        try:
            merged, mode = await asyncio.to_thread(
                git_mode.merged_record, git_mode.shared_state(), url
            )
        except git_mode.StoreError:
            return _error(
                503,
                ErrorCode.INTERNAL_ERROR,
                "The server's Git mode file cannot be read, so the mode this pull request "
                "merged under is not known. Check the server log.",
            )
    return {"pr": url, "merged": merged, "mode": mode}


@router.post(
    "/git-mode/clear-lead",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def clear_git_mode_lead(
    request: Request,
    body: GitModeClearLead,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Take a deleted or ownerless lead out of a pull request's floor and trackers (2026-12-11).

    The owner's browser click only (``require_browser_caller``, refused where the check has no
    session cookie to look at). Refused with 409 while the lead still exists with an owner,
    whoever owns it (its mode is that owner's to change on the chat itself); 403 unless the
    caller holds the owner grant on every other live lead of the pull request or, with no other
    lead, on a chat that tracks it or on its look card's chat; 404 when the pull request has no
    record, 503 when the store cannot be read or saved. Answers ``{"pr", "lead_id",
    "cleared"}``.
    """
    if (unchecked := await _cookie_unchecked(request, user)) is not None:
        return unchecked
    url = master_mode.canonical_pr(body.pr.strip())
    if url is None:
        return _error(
            400,
            ErrorCode.INVALID_INPUT,
            "pr must be a pull request URL of the form https://github.com/<owner>/<repo>/pull/<n>.",
        )
    owner = await _lead_owner(body.lead_id)
    if owner is _LOOKUP_FAILED:
        return _error(
            503, ErrorCode.INTERNAL_ERROR, "Could not look up that chat; nothing was cleared."
        )
    if owner is not None:
        return _error(
            409,
            ErrorCode.CONFLICT,
            "That chat still exists and has an owner; change its Git mode on the chat itself. "
            "Nothing was cleared.",
        )
    try:
        floor_leads, leads = await asyncio.to_thread(
            git_mode.floor_of, git_mode.shared_state(), get_conversation_store(), url
        )
        holders = await asyncio.to_thread(git_mode.holders_of, git_mode.shared_state(), url)
    except git_mode.StoreError:
        return _git_mode_store_down("nothing was cleared")
    others = ({*floor_leads, *leads}) - {body.lead_id}
    if body.lead_id not in floor_leads and body.lead_id not in leads:
        return _not_found(f"{body.lead_id} is not recorded for {url}")
    # The caller owns every other live lead of the pull request, or, with no other lead, a
    # chat that tracks it or its look card's chat.
    allowed = (
        await _owns_every_lead(user, others)
        if others
        else await _owns_any(user, holders - {body.lead_id})
    )
    if not allowed:
        return _error(
            403,
            ErrorCode.FORBIDDEN,
            "Only the owner of every other chat that tracks this pull request (or, with none, "
            "of a chat that tracks it or its look card's chat) can clear a lead from it; "
            "nothing was cleared.",
        )
    try:
        cleared = await asyncio.to_thread(
            git_mode.clear_lead,
            git_mode.shared_state(),
            get_conversation_store(),
            url,
            body.lead_id,
        )
    except git_mode.StoreError:
        return _git_mode_store_down("nothing was cleared")
    _logger.info("git mode: %s cleared dead lead %s from %s", _acl_user(user), body.lead_id, url)
    return {"pr": url, "lead_id": body.lead_id, "cleared": cleared}


def _github_not_configured() -> JSONResponse:
    return _error(503, prs.CODE_NOT_CONFIGURED, prs.NOT_CONFIGURED)


def _bad_repo(owner: str, repo: str) -> JSONResponse | None:
    if prs.valid_repo(owner, repo):
        return None
    return _error(400, ErrorCode.INVALID_INPUT, f"{owner}/{repo} is not a GitHub repository name")


class FixConflictsPost(BaseModel):
    """``POST /v1/ae/prs/fix-conflicts``: the chat to ask and the pull request."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=200)
    pr: str = Field(min_length=1, max_length=300)


async def _fresh_pull(repo: str, number: int) -> dict[str, Any]:
    settings = github.GitHubSettings.from_env()
    async with github.GitHubClient(settings, app_reads=False) as client:
        return await client.pull(repo, number, conditional=False)


async def _session_body(request: Request, session_id: str) -> dict[str, Any] | None:
    response = await _loopback(request, "GET", f"/v1/sessions/{session_id}")
    body = response.json() if response.status_code < 300 else None
    return body if isinstance(body, dict) else None


@router.post(
    "/prs/fix-conflicts",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def fix_conflicts(
    request: Request,
    body: FixConflictsPost,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """The line that asks a chat to resolve its pull request's conflicts.

    Added 2026-12-10. Nothing is posted here: the page sends ``message`` through the chat's
    own queue, so it never lands in the middle of a turn. The pull request is read again
    first, and one head is asked about at most once in 5 minutes (429).
    """
    conv = await _conversation(body.session_id)
    if conv is None:
        return _not_found(f"no session {body.session_id}")
    if not await _may_write_session(user, body.session_id):
        return _error(403, ErrorCode.FORBIDDEN, "only the chat's owner can ask it for a fix")

    def refuse(why: str, status: int = 409) -> JSONResponse:
        code = ErrorCode.FORBIDDEN if status == 403 else ErrorCode.CONFLICT
        return _error(status, code, f"{why}; nothing was sent")

    watcher = merge_watch.current
    if watcher is None:
        return refuse("the merge watcher is off, so conflicts are not tracked here")
    if not _takes_a_fix(conv):
        return refuse("that chat is closed, parked or a review chat; open it and ask there")
    url = master_mode.canonical_pr(body.pr)
    parsed = prs.parse_pull_url(url) if url else None
    if parsed is None:
        return _error(422, ErrorCode.INVALID_INPUT, "pr must be a pull request URL")

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    try:
        session = await _session_body(request, body.session_id)
        by_url, _errors, _ = await prs.tracked_by_session([conv], fetch, waiting=True)
        if session is None:
            return refuse("that chat could not be read")
        if merge_watch._not_notified(session) or merge_watch._workspace_gone(session):
            return refuse("that chat no longer takes work (finished, or its workspace is gone)")
        if url not in {master_mode.canonical_pr(u) for u in by_url}:
            return refuse("that chat does not track this pull request")
        pull = await _fresh_pull(*parsed)
    except (github.GitHubError, httpx.HTTPError, ValueError):
        return refuse("the pull request could not be read, try again")
    if prs.pull_state(pull) != "open" or pr_conflicts.reading(pull) is not True:
        return refuse("GitHub does not show a conflict on that pull request now")
    entry = pr_conflicts.entry({}, pull, time.time())
    if not pr_conflicts.ours(entry, await watcher.own_authors()):
        return refuse("that branch is a fork's or another author's", 403)
    repo, number = parsed
    now = time.time()
    sent = watcher.claim_fix(f"{repo}#{number}", str(entry["head"]), now, body.session_id)
    if sent is not None:
        return _error(
            429,
            ErrorCode.CONFLICT,
            f"already asked at {datetime.fromtimestamp(sent, UTC):%H:%M} UTC; "
            "wait 5 minutes or for a new push",
        )
    return {
        "ok": True,
        "message": pr_conflicts.fix_text(repo, number, str(entry["base"]), url),
        "session_id": body.session_id,
        "session_title": question_shape.clean_title(sessions.display_title(conv)),
        "sent_at": now,
    }


@router.get("/prs")
async def pull_requests(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    fresh: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    """Every open pull request a session tracks, as a card; see :mod:`ae_omni_policies.prs`.

    ``fresh=true`` re-reads which sessions track what; the cards keep their
    minute-long cache either way (GitHub's rate limit). The sessions read, and the
    map kept, are the caller's own (2026-10-28).
    """

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    return await prs.open_pull_requests(fetch, fresh=fresh, user=_acl_user(user))


async def _any_open(request: Request, user: str | None, ids: list[str]) -> bool:
    """Whether the caller may open at least one of the sessions *ids*."""
    for session_id in ids:
        if await _may_open_session(request, user, session_id):
            return True
    return False


async def _untracked_pull(
    request: Request,
    user: str | None,
    owner: str,
    repo: str,
    number: int,
    session_id: str | None = None,
) -> JSONResponse | None:
    """The refusal for a non-admin asking about a pull request none of their sessions tracks.

    These routes read any repo with the server's GitHub token (2026-10-28), so a
    non-admin is answered only for a pull request a session they may open tracks, with
    that access checked now. *session_id* (the chat asking) is checked first and alone
    when it tracks the pull request; else the caller's per-user scan names the tracking
    sessions, re-read at most once per 30 seconds when it lacks the pull request. An
    admin, and a single-user runtime's one user, get any.
    """
    verdict = await shared_accounts_routes.admin_state(request, user)
    if verdict is None:
        return _error(
            503,
            CODE_ADMIN_UNKNOWN,
            "Could not check whether you may see this pull request: the server's own "
            "sign-in check did not answer. Retry in a few seconds.",
        )
    if verdict:
        return None

    async def fetch(path: str) -> httpx.Response:
        return await _loopback(request, "GET", path)

    who = _acl_user(user)
    full = f"{owner}/{repo}"
    if (
        session_id is not None
        and await _may_open_session(request, user, session_id)
        and await prs.session_tracks(fetch, session_id, full, number)
    ):
        return None
    ids = await prs.tracking_sessions(fetch, full, number, user=who)
    if await _any_open(request, user, ids):
        return None
    # Nothing listed, or none still open to the caller: the scan may be behind. One re-read.
    if prs.fresh_scan_allowed(who):
        ids = await prs.tracking_sessions(fetch, full, number, user=who, fresh=True)
        prs.note_fresh_scan(who)  # only a finished scan uses up the gap
        if await _any_open(request, user, ids):
            return None
    return _error(
        403,
        ErrorCode.FORBIDDEN,
        f"No session you can open tracks {full}#{number}, so its card is not shown to you; "
        "ask an admin.",
    )


@router.get("/prs/{owner}/{repo}/{number}", response_model=None)
async def pull_request(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    owner: str,
    repo: str,
    number: Annotated[int, Path(ge=1)],
    fresh: Annotated[bool, Query()] = False,
    session_id: Annotated[str | None, Query(max_length=120)] = None,
) -> dict[str, Any] | JSONResponse:
    """One pull request's card (the session's GitHub panel reads this per tracked PR).

    A non-admin is answered only for a pull request a session they may open tracks
    (:func:`_untracked_pull`, 2026-10-28).
    """
    if (bad := _bad_repo(owner, repo)) is not None:
        return bad
    if (
        refused := await _untracked_pull(request, user, owner, repo, number, session_id)
    ) is not None:
        return refused
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return _github_not_configured()
    async with github.GitHubClient(settings) as client:
        try:
            return await prs.read_card(client, f"{owner}/{repo}", number, fresh=fresh, follow=True)
        except github.GitHubError as exc:
            return _error(502, prs.CODE_GITHUB_FAILED, str(exc))


@router.get("/prs/{owner}/{repo}/{number}/compliance", response_model=None)
async def pull_request_compliance(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    owner: str,
    repo: str,
    number: Annotated[int, Path(ge=1)],
    fresh: Annotated[bool, Query()] = False,
    session_id: Annotated[str | None, Query(max_length=120)] = None,
) -> dict[str, Any] | JSONResponse:
    """The latest trusted compliance comment, loaded only when requested.

    Scoped like the card (:func:`_untracked_pull`, 2026-10-28).
    """
    if (bad := _bad_repo(owner, repo)) is not None:
        return bad
    if (
        refused := await _untracked_pull(request, user, owner, repo, number, session_id)
    ) is not None:
        return refused
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return _github_not_configured()
    async with github.GitHubClient(settings) as client:
        try:
            report = await pr_compliance.read_report(
                client, f"{owner}/{repo}", number, fresh=fresh
            )
            return {"report": report}
        except github.GitHubError as exc:
            return _error(502, prs.CODE_GITHUB_FAILED, str(exc))


@router.post(
    "/prs/{owner}/{repo}/{number}/update-branch",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def update_pull_request_branch(
    request: Request,
    owner: str,
    repo: str,
    number: Annotated[int, Path(ge=1)],
    body: UpdateBranchRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Request an update of a known behind branch. A 202 means pending only."""
    if user is None:
        return _error(401, ErrorCode.UNAUTHORIZED, "Updating a branch needs a signed-in user.")
    if (refused := await _admin_only(request, user, "update a pull request branch")) is not None:
        return refused
    if (bad := _bad_repo(owner, repo)) is not None:
        return bad
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return _github_not_configured()
    full = f"{owner}/{repo}"
    async with github.GitHubClient(settings) as client:
        try:
            # A write's gate reads GitHub's newest answer, never a 304 (2026-11-08).
            pull = await client.pull(full, number, conditional=False, ask_now=True)
        except github.GitHubError as exc:
            return _error(502, prs.CODE_GITHUB_FAILED, str(exc))
        if (pull.get("head") or {}).get("sha") != body.sha:
            prs.forget(full, number)
            card = await _ready_error_card(client, full, number)
            return _error(
                409,
                prs.CODE_HEAD_MOVED,
                "New commits arrived since the card was read; refresh before updating.",
                **({"card": card} if card is not None else {}),
            )
        gate = prs.update_branch_gate(pull)
        if not gate["allowed"]:
            prs.forget(full, number)
            return _error(409, prs.CODE_UPDATE_BLOCKED, gate["reason"])
        try:
            outcome = await client.update_branch(full, number, body.sha)
        except github.GitHubError as exc:
            return _error(502, prs.CODE_GITHUB_FAILED, str(exc))
        finally:
            # Even a timeout can follow a successful write on GitHub's side.
            prs.forget(full, number)
            your_move.reset_cache()
        if not outcome.accepted:
            card = await _ready_error_card(client, full, number)
            hint = f"; {prs.MERGE_SCOPES_HINT}" if outcome.status in (403, 404) else ""
            code = prs.CODE_UPDATE_REFUSED
            if card is not None and card.get("head_sha") != body.sha:
                code = prs.CODE_HEAD_MOVED
            status = 409 if outcome.status in (405, 409, 422) else 502
            return _error(
                status,
                code,
                f"GitHub did not accept the branch update: {outcome.message}{hint}",
                **({"card": card} if card is not None else {}),
            )
    _logger.info("branch update accepted %s#%s for %s", full, number, user)
    return JSONResponse(
        status_code=202,
        content={"accepted": True, "message": outcome.message, "head_sha": body.sha},
    )


@router.post(
    "/prs/{owner}/{repo}/{number}/ready",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@_pressed("ready")
async def ready_pull_request(
    request: Request,
    owner: str,
    repo: str,
    number: Annotated[int, Path(ge=1)],
    body: ReadyRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Mark an open draft ready after checking the displayed head on a fresh read."""
    if user is None:
        return _error(401, ErrorCode.UNAUTHORIZED, "Review needs a signed-in user.")
    if (refused := await _admin_only(request, user, "mark a pull request ready")) is not None:
        return refused
    if (bad := _bad_repo(owner, repo)) is not None:
        return bad
    _press_mark(request, f"{owner}/{repo}", number, body.sha)
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return _github_not_configured()
    full = f"{owner}/{repo}"
    async with github.GitHubClient(settings) as client:
        try:
            # A write's gate reads GitHub's newest answer, never a 304 (2026-11-08).
            pull = await client.pull(full, number, conditional=False, ask_now=True)
        except github.GitHubError as exc:
            return _error(502, prs.CODE_GITHUB_FAILED, str(exc))
        head_sha = (pull.get("head") or {}).get("sha")
        if head_sha != body.sha:
            card = await _ready_error_card(client, full, number)
            return _error(
                409,
                prs.CODE_HEAD_MOVED,
                "New commits arrived since the card was read; look again, then mark ready.",
                **({"card": card} if card is not None else {}),
            )
        if prs.pull_state(pull) != "open":
            return _error(
                409, prs.CODE_READY_BLOCKED, "Only an open pull request can be marked ready."
            )
        if pull.get("draft"):
            node_id = pull.get("node_id")
            if not isinstance(node_id, str) or not node_id:
                return _error(
                    502, prs.CODE_GITHUB_FAILED, "GitHub did not provide the pull request ID."
                )
            try:
                await client.mark_ready(node_id)
            except github.GitHubError as exc:
                return _error(502, prs.CODE_READY_REFUSED, str(exc))
            _press_wrote(request)
        prs.forget(full, number)
        try:
            card = await prs.read_card(client, full, number, fresh=True)
        except github.GitHubError as exc:
            return _error(502, prs.CODE_GITHUB_FAILED, str(exc))
    _logger.info("marked ready %s#%s for %s", full, number, user)
    return card


async def _ready_error_card(
    client: github.GitHubClient, repo: str, number: int
) -> dict[str, Any] | None:
    try:
        return await prs.read_card(client, repo, number, fresh=True)
    except github.GitHubError:
        return None


async def _settle_looks_after_merge(full: str, number: int) -> None:
    """After a direct merge button succeeds, answer the pull request's open look cards and
    freeze their steps. Never raises: the merge already happened."""
    try:
        line = (
            f"Merged by you at {datetime.now(UTC).strftime('%H:%MZ')} from a merge button; "
            "no look approval was needed."
        )
        state = cards.shared_state()
        settled = await asyncio.to_thread(cards.settle_look_cards_for, state, full, number, line)
        for card_id in settled:
            card = await asyncio.to_thread(cards.get_card, state, card_id) or {}
            session_id = card.get("session_id")
            if session_id:
                await _freeze_steps(session_id, card_id, "ok")
                _progress_facts.forget(session_id)
    except Exception:  # noqa: BLE001 (the merge succeeded; a card failure must not turn it into an error)
        _logger.warning("cards: could not settle look cards of %s#%s", full, number, exc_info=True)


@router.post(
    "/prs/{owner}/{repo}/{number}/merge",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@_pressed("merge")
async def merge_pull_request(
    request: Request,
    owner: str,
    repo: str,
    number: Annotated[int, Path(ge=1)],
    body: MergeRequest,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Merge one pull request, after re-checking the gate on a fresh read.

    Refused with a 409 and the fresh card when the gate is shut (CI red or
    running, conflicted, blocked, changes requested) or the head moved past
    ``sha``; GitHub's own refusal is a 409 with its sentence. Never retried.

    The owner's browser click only (2026-12-11, Merge for me plan S6):
    ``require_browser_caller``, so an agent's bearer token cannot press it, and refused
    (403) where the browser check has no session cookie to look at. This is a direct merge
    of a ready pull request: it does not run ``ae-merge`` and never reads the owner's Merge
    for me yes (an accepted gap: the person pressing it is the owner).
    """
    if (unchecked := await _cookie_unchecked(request, user)) is not None:
        return unchecked
    if user is None:
        return _error(401, ErrorCode.UNAUTHORIZED, "Merging needs a signed-in user.")
    if (refused := await _admin_only(request, user, "merge pull requests")) is not None:
        return refused
    if (bad := _bad_repo(owner, repo)) is not None:
        return bad
    _press_mark(request, f"{owner}/{repo}", number, body.sha, body.session_id)
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return _github_not_configured()
    full = f"{owner}/{repo}"
    async with github.GitHubClient(settings) as client:
        try:
            card = await prs.read_card(client, full, number, fresh=True)
        except github.GitHubError as exc:
            # No merge was sent, so this is a plain no and the page says it at once.
            return _error(502, prs.CODE_MERGE_REFUSED, f"GitHub could not be read first: {exc}")
        if not card["merge"]["allowed"]:
            return _error(409, prs.CODE_MERGE_BLOCKED, str(card["merge"]["reason"]), card=card)
        if card["head_sha"] != body.sha:
            return _error(
                409,
                prs.CODE_HEAD_MOVED,
                "New commits arrived since the card was read; look again, then merge.",
                card=card,
            )
        method = body.method or card["merge"]["default_method"]
        if method not in card["merge"]["methods"]:
            return _error(
                400,
                ErrorCode.INVALID_INPUT,
                f"{full} does not allow {method} merges; it allows "
                f"{', '.join(card['merge']['methods'])}.",
            )
        try:
            outcome = await client.merge(full, number, method, body.sha)
        except github.GitHubError as exc:
            # GitHub may have merged: the card read before that says nothing now (2026-12-23).
            prs.forget(full, number)
            return _error(502, prs.CODE_GITHUB_FAILED, str(exc))
    prs.forget(full, number)
    your_move.reset_cache()
    if outcome.merged:
        _press_wrote(request)
        # Needs you reads the held Git lists; reread them so the merged card leaves (2026-11-24).
        task = asyncio.create_task(git_center.refresh_now(user or RESERVED_USER_LOCAL))
        _GIT_REFRESH_TASKS.add(task)
        task.add_done_callback(_GIT_REFRESH_TASKS.discard)
    if not outcome.merged:
        hint = f"; {prs.MERGE_SCOPES_HINT}" if outcome.status in (403, 404) else ""
        if not 400 <= outcome.status < 500:
            # A redirect or a GitHub that failed half way refused nothing: the page checks first.
            return _error(502, prs.CODE_GITHUB_FAILED, f"GitHub failed: {outcome.message}")
        code = 409 if outcome.status in (405, 409, 422) else 502
        return _error(
            code, prs.CODE_MERGE_REFUSED, f"GitHub did not merge: {outcome.message}{hint}"
        )
    _logger.info("merged %s#%s (%s) for %s", full, number, method, user)
    await _settle_looks_after_merge(full, number)
    answer: dict[str, Any] = {
        "merged": True,
        "repo": full.lower(),
        "number": number,
        "method": method,
        "sha": outcome.sha,
        "message": outcome.message,
        "session": None,
    }
    if body.session_id is not None:
        conv = await _conversation(body.session_id)
        if conv is not None:
            status = labels.status_of(conv.labels)
            answer["session"] = {
                "id": conv.id,
                "status": status,
                # Where upstream's labels PATCH can take it: anything not already
                # in review or closed as reference.
                "offer_review": status not in (labels.REVIEW, labels.REFERENCE),
            }
    return answer


class OwnerYesRequest(BaseModel):
    """``POST /v1/ae/prs/{owner}/{repo}/{number}/yes``: the head the step showed, the chat whose
    step was pressed, and whether the press also approves the look ("Looks good, merge for
    me")."""

    model_config = ConfigDict(extra="forbid")

    sha: str = Field(min_length=40, max_length=40, pattern=r"^[0-9a-f]{40}$")
    session_id: str = Field(min_length=1, max_length=120)
    covers_look: bool = False


def _yes_url(owner: str, repo: str, number: int) -> str:
    url = f"https://github.com/{owner.lower()}/{repo.lower()}/pull/{number}"
    return master_mode.canonical_pr(url) or url


async def _yes_leads(
    user: str | None, url: str, session_id: str
) -> tuple[set[str], JSONResponse | None]:
    """The live tracking leads of *url* and why *user* may not say yes to merging it from
    *session_id*'s step, else ``None``: the store must hold a record of it, the chat (or its
    lead) must track it or be in its floor, and *user* must hold the owner grant on every live
    tracking and floor lead and on the chat's lead (a second user can never say yes to the
    owner's pull request). From the store only, as the gate's read."""
    try:
        floor_leads, leads = await asyncio.to_thread(
            git_mode.floor_of, git_mode.shared_state(), get_conversation_store(), url
        )
        lead_id = (await _git_mode_of(session_id)).lead_id
    except git_mode.StoreError:
        return set(), _git_mode_store_down("nothing was recorded")
    if not floor_leads and not leads:
        return set(), _error(
            409,
            ErrorCode.CONFLICT,
            "The server has no tracking record of this pull request yet, so it cannot tell "
            "whose it is. Try again in a minute. Nothing was recorded.",
        )
    if not {session_id, lead_id} & {*leads, *floor_leads}:
        return set(), _error(
            409,
            ErrorCode.CONFLICT,
            "This chat does not track this pull request, so its step cannot say yes to "
            "merging it. Nothing was recorded.",
        )
    if not await _owns_every_lead(user, {*leads, *floor_leads, lead_id}):
        return set(), _error(
            403,
            ErrorCode.FORBIDDEN,
            "Only the owner of every chat that tracks this pull request, or tracked it before, "
            "can say yes to merging it; nothing was recorded.",
        )
    return {*leads, lead_id}, None


def _told(posted: httpx.Response) -> str:
    """How a note posted into a lead chat went: ``posted``, or why it did not arrive."""
    if not 200 <= posted.status_code < 300:
        return f"HTTP {posted.status_code}"
    denied = compact_queue.denied_reason(posted.text)
    return f"refused: {denied}" if denied else "posted"


async def _tell_leads(request: Request, leads: Iterable[str], text: str) -> dict[str, str]:
    """Post the server note *text* into each live lead of *leads* that takes messages."""
    told: dict[str, str] = {}
    for lead in sorted(set(leads)):
        conv = await _conversation(lead)
        if conv is None or _takes_no_messages(conv, lead) is not None:
            told[lead] = "skipped"
            continue
        try:
            posted = await _loopback_post(
                request, f"/v1/sessions/{quote(lead, safe='')}/events", _message(text)
            )
            told[lead] = _told(posted)
        except httpx.HTTPError as exc:
            told[lead] = _transport_failure(exc, "telling the lead chat about the owner's yes")
    return told


@router.post(
    "/prs/{owner}/{repo}/{number}/yes",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@_pressed("yes")
async def say_owner_yes(
    request: Request,
    owner: str,
    repo: str,
    number: Annotated[int, Path(ge=1)],
    body: OwnerYesRequest,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """The owner's "Merge for me" (2026-12-11): a one-time yes to merging one pull request at
    the head ``sha``, pressed on a chat's step. Never merges: it records the yes and tells each
    tracking lead chat, in a server note, to run ``ae-merge``; the gate reads it as
    ``owner_yes`` for exactly that head, and it clears only the Ask mode stop (CI, review,
    conflicts and every other gate still apply). With ``covers_look`` the same press approves
    the look of that head.

    The owner's browser click only (``require_browser_caller``, and refused where the check has
    no session cookie to look at) by a user who holds the owner grant on the chat and on every
    live lead that tracks the pull request or is in its floor. Refused: 400 for a bad
    repository name; 409 outside the ``ae-merge`` policy, when GitHub names another
    repository, when the pull request is not open, is a draft, or its head is not ``sha`` (a
    stale yes is voided first), when the store has no record of it or the chat does not track
    it; 403 for anyone else; 404 for a chat the caller cannot open; 502 when GitHub cannot be
    read; 503 when the store cannot be read or saved. When GitHub refuses the read for its rate
    limit the press is held and answers ``kept`` (:func:`_keep_press`). A new press replaces
    the last one; the
    yes lapses 24 hours after the press, on any new commit, force-push, close or reopen.
    """
    if (unchecked := await _cookie_unchecked(request, user)) is not None:
        return unchecked
    if (bad := _bad_repo(owner, repo)) is not None:
        return bad
    url = _yes_url(owner, repo, number)
    full = f"{owner}/{repo}".lower()
    if not git_mode.policy_covers(url):
        return _error(
            409,
            ErrorCode.CONFLICT,
            f"{full} is outside the ae-merge policy, so a yes would do nothing; nothing was "
            "recorded.",
        )
    session_id = body.session_id
    if not await _may_open_session(request, user, session_id):
        return _not_found(f"no chat {session_id}")
    if (refused := await _chat_may_say_yes(user, session_id)) is not None:
        return refused
    _press_mark(request, full, number, body.sha, body.session_id)
    read_at = time.time()
    pull, limited_until = await _read_pull_now(url)
    if pull is None:
        # A page from before 2026-12-22 would show a held press as a yes, so it gets the error.
        keeps = request.headers.get(KEEP_PRESS_HEADER) == "1"
        if keeps and limited_until is not None and merge_watch.current is not None:
            answer = await _keep_press(user, url, full, number, body, read_at, limited_until)
            if not isinstance(answer, JSONResponse):
                _press_kept(request)
            return answer
        return _error(
            502, prs.CODE_GITHUB_FAILED, f"Could not read {full}#{number}; nothing was recorded."
        )
    got = await _record_yes(
        request,
        user,
        url,
        sha=body.sha,
        session_id=session_id,
        covers_look=body.covers_look,
        pull=pull,
        read_at=read_at,
        # The press counts from before GitHub was read, so an event in between voids it.
        store=functools.partial(
            _store_press, url, _acl_user(user) or RESERVED_USER_LOCAL, now=read_at
        ),
    )
    if isinstance(got, JSONResponse):
        return got
    row, leads = got
    _press_wrote(request)
    told = await _tell_leads(request, leads, owner_yes_text(url, body.sha))
    return {
        "yes": True,
        "pr": url,
        "repo": full,
        "number": number,
        "sha": body.sha,
        "covers_look": body.covers_look,
        "at": row["at"],
        "expires_at": row["at"] + git_mode.YES_KEEP_S,
        "told": told,
    }


#: The page sends this with a press when it can show one that is only held.
KEEP_PRESS_HEADER = "X-AE-Keep-Press"


async def _chat_may_say_yes(user: str | None, session_id: str) -> JSONResponse | None:
    """Why *user* may not say yes from the chat *session_id*, else ``None``. Asked at the press,
    and again when a held press runs: the chat or the grant can be gone by then."""
    if await _conversation(session_id) is None:
        return _not_found(f"no chat {session_id}")
    if not await _owns_by_grant(user, session_id):
        return _error(
            403, ErrorCode.FORBIDDEN, "Only the chat's owner can say yes; nothing was recorded."
        )
    return None


def _press_taken_back() -> JSONResponse:
    return _error(
        409,
        ErrorCode.CONFLICT,
        "This press was already taken back or replaced by a later one. Nothing was recorded.",
    )


async def _keep_press(
    user: str | None,
    url: str,
    full: str,
    number: int,
    body: OwnerYesRequest,
    pressed_at: float,
    until: float,
) -> dict[str, Any] | JSONResponse:
    """Hold a Merge for me press GitHub's rate limit kept from being checked (2026-12-22): every
    check that needs no GitHub runs now, the rest in :func:`release_kept_presses` once the limit
    resets at *until*. Nothing is a yes before that. Refused when the server already knows the
    commit, the state or the draft flag is no longer what the owner saw."""
    seen = prs.last_seen(full, number)
    if seen is not None:
        if seen.get("state") not in (None, "open") or seen.get("draft"):
            return _error(
                409,
                ErrorCode.CONFLICT,
                f"{full}#{number} was not open and ready when the server last read it, and "
                "GitHub's hourly limit is used up now. Nothing was recorded; press again later.",
            )
        if seen.get("head_sha") and not _same_head(seen["head_sha"], body.sha):
            return _error(
                409,
                prs.CODE_HEAD_MOVED,
                f"New commits arrived since the step was shown (GitHub had "
                f"{str(seen['head_sha'])[:9]}); look again before saying yes. Nothing was "
                "recorded.",
                head=seen["head_sha"],
            )
    _leads, refused = await _yes_leads(user, url, body.session_id)
    if refused is not None:
        return refused
    try:
        row = await asyncio.to_thread(
            kept_press.keep,
            kept_press.shared_state(),
            url,
            head=body.sha,
            by_user=_acl_user(user) or RESERVED_USER_LOCAL,
            session=body.session_id,
            covers_look=body.covers_look,
            at=pressed_at,
            until=until,
        )
    except kept_press.TakenBack:
        return _press_taken_back()
    except OSError:
        _logger.warning("kept presses: could not hold the press on %s", url, exc_info=True)
        return _error(
            502, prs.CODE_GITHUB_FAILED, f"Could not read {full}#{number}; nothing was recorded."
        )
    _progress_facts.forget(body.session_id)
    return {
        "yes": False,
        "kept": True,
        "pr": url,
        "repo": full,
        "number": number,
        "sha": body.sha,
        "covers_look": body.covers_look,
        "at": row["at"],
        "until": row["until"],
    }


async def _record_yes(
    request: Request,
    user: str | None,
    url: str,
    *,
    sha: str,
    session_id: str,
    covers_look: bool,
    pull: dict[str, Any],
    read_at: float,
    store: Callable[..., dict[str, Any]],
) -> tuple[dict[str, Any], set[str]] | JSONResponse:
    """The half of a Merge for me press that needs *pull*, GitHub's record read at *read_at*:
    check it, then store the yes with *store* (:func:`git_mode.say_yes` with its time bound).
    A press and one held through GitHub's limit both end here. Answers the stored yes and the
    lead chats to tell, or the refusal."""
    parsed = prs.parse_pull_url(url)
    assert parsed is not None  # every caller built *url* with :func:`_yes_url`
    full, number = parsed[0].lower(), parsed[1]
    git_mode_pulls.remember(url, pull, read_at)
    head = str((pull.get("head") or {}).get("sha") or "").lower()
    pull_state = prs.pull_state(pull)
    named = str(((pull.get("base") or {}).get("repo") or {}).get("full_name") or "").lower()
    if named != full:
        return _error(
            409,
            ErrorCode.CONFLICT,
            f"GitHub names this pull request's repository {named or 'nothing'}, not {full}; "
            "nothing was recorded.",
        )
    if pull_state != "open" or head != sha:
        # Saved before answering, so a force-push back to this head cannot revive a yes or a
        # look approval the gate already voided.
        proof = await look_carry.prove(url, pull)
        yeses: dict[str, dict[str, Any]] = {}
        try:
            voided = await asyncio.to_thread(
                git_mode.observe,
                git_mode.shared_state(),
                url,
                head or None,
                pull_state,
                observed_at=read_at,
                yes_out=yeses,
                merged_at=git_mode.merged_at_of(url, pull),
                proof=proof,
                needs_look=look_carry.asks_look(pull),
            )
        except git_mode.StoreError:
            return _git_mode_store_down("nothing was recorded")
        if voided is not None:
            await _tell_look_withdrawn(request, url, voided)
        for gone in yeses.values():
            await _tell_yes_withdrawn(request, url, gone)
        if pull_state != "open":
            return _error(
                409, ErrorCode.CONFLICT, f"{full}#{number} is not open; nothing was recorded."
            )
        await _follow_head(full, number, pull, head)
        return _error(
            409,
            prs.CODE_HEAD_MOVED,
            f"New commits arrived since the step was shown (GitHub has {head[:9] or 'none'}); "
            "look again before saying yes. Nothing was recorded.",
            head=head or None,
        )
    if pull.get("draft"):
        return _error(
            409,
            ErrorCode.CONFLICT,
            f"{full}#{number} is still a draft, so nothing was recorded. Mark it ready, then "
            "press again.",
        )
    leads, refused = await _yes_leads(user, url, session_id)
    if refused is not None:
        return refused
    who = _acl_user(user) or RESERVED_USER_LOCAL
    try:
        row = await asyncio.to_thread(
            store,
            git_mode.shared_state(),
            url,
            sha,
            who,
            session_id,
            covers_look=covers_look,
        )
    except kept_press.TakenBack:
        return _press_taken_back()
    except git_mode.StoreError:
        return _git_mode_store_down("nothing was recorded")
    # The step facts read the held card: give it the head this press just read.
    prs.note_pull(full, number, pull)
    _progress_facts.forget(session_id)
    git_mode_pulls.forget_events(url)
    return row, leads


def _store_press(url: str, who: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """:func:`git_mode.say_yes` for a press GitHub was read for. It replaces a held one under
    the same lock, so the older press can never be stored over it. Blocking.

    :raises kept_press.TakenBack: *who* took it back while GitHub was read for it.
    """
    state = kept_press.shared_state()
    # Held for the whole write: a take back lands before it or after it, never in between, also
    # when the file of held presses cannot be read.
    with state.lock:
        row: dict[str, Any] | None = None
        try:
            with state.locked() as rows:
                if state.is_taken_back(url, who, kwargs["now"]):
                    raise kept_press.TakenBack
                row = git_mode.say_yes(*args, **kwargs)
                rows.pop(url, None)
        except git_mode.StoreError:
            raise
        except OSError:  # _store_kept finds the newer yes and leaves it
            _logger.warning(
                "kept presses: could not drop the held press on %s", url, exc_info=True
            )
        if row is None and state.is_taken_back(url, who, kwargs["now"]):
            raise kept_press.TakenBack
        return git_mode.say_yes(*args, **kwargs) if row is None else row


class _PressGone(Exception):
    """The held press was taken back or replaced while GitHub was read for it, or (*voided*)
    its yes was voided before any chat was told of it."""

    def __init__(self, voided: bool = False) -> None:
        super().__init__()
        self.voided = voided


def _store_kept(url: str, at: float, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """:func:`git_mode.say_yes` for the held press made at *at*, only while it is still held:
    Take it back drops the held press first, so a yes never appears after it. Stored once: a
    later round, there only to tell the chat, never brings back a yes that is gone. A newer
    yes stays. Blocking."""
    state = kept_press.shared_state()
    with state.locked() as rows:
        held = rows.get(url)
        if held is None or held["at"] != at or held["ended"] is not None:
            raise _PressGone
        yes = git_mode.yes_of(git_mode.shared_state(), url)
        if yes is not None and yes["at"] == at:
            return yes
        taken_back = state.is_taken_back(url, held["by_user"], at)
        if not taken_back and (yes is None or yes["at"] < at):
            if held.get("stored"):
                raise _PressGone(voided=True)
            held["stored"] = True
            return git_mode.say_yes(*args, now=at, **kwargs)
        del rows[url]
    raise _PressGone


async def release_kept_presses(app: FastAPI) -> None:
    """Run each Merge for me press held through GitHub's limit once the limit has reset
    (2026-12-22): the merge watcher calls this on every round. One fresh read and the same
    checks as a press; the yes is stored with the time of the press. Then the lead chats are
    told. A pull request that changed since ends the press; any other failure is tried again
    for :data:`kept_press.GIVE_UP_S`, so a held press always merges or comes back to the
    owner."""
    state = kept_press.shared_state()
    try:
        held = await asyncio.to_thread(kept_press.due, state)
    except OSError:
        _logger.warning("kept presses: cannot read them; trying again", exc_info=True)
        return
    for url, row in held.items():
        try:
            await _release_kept_press(app, state, url, row)
        except Exception:  # noqa: BLE001 (one press never holds up the others)
            _logger.warning("kept presses: could not run the press on %s", url, exc_info=True)
            with contextlib.suppress(OSError):
                if await asyncio.to_thread(kept_press.failed, state, url, row["at"], time.time()):
                    await _end_kept_press(state, url, row, "unconfirmed")
        _progress_facts.forget(row["session"])


async def _end_kept_press(
    state: kept_press.KeptPresses, url: str, row: Mapping[str, Any], why: kept_press.Ended
) -> None:
    """End a held press, first withdrawing the yes it may have stored: the page says there is
    none, so there must be none. A store that is down leaves both for the next round."""
    await asyncio.to_thread(git_mode.void_yes, git_mode.shared_state(), url, row["at"])
    await asyncio.to_thread(kept_press.end, state, url, row["at"], why)
    await _log_kept_press(url, row, why)


async def _log_kept_press(url: str, row: Mapping[str, Any], outcome: str) -> None:
    """The press log's second line for a held press: ``done`` once its yes is stored, else why
    it ended. The press itself logged ``kept`` with its client."""
    parsed = prs.parse_pull_url(url)
    entry = {
        "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "route": "yes_release",
        "pr": f"{parsed[0]}#{parsed[1]}".lower() if parsed else url,
        "head": row["head"],
        "session_id": row["session"],
        "user": row["by_user"],
        "outcome": outcome,
        "pressed_at": row["at"],
    }
    try:
        await asyncio.to_thread(press_log.record, entry)
    except Exception:  # noqa: BLE001 (a log write never changes what happened to the press)
        _logger.warning("press log entry for the held press on %s not written", url)


async def _release_kept_press(
    app: FastAPI, state: kept_press.KeptPresses, url: str, row: Mapping[str, Any]
) -> None:
    at, now = row["at"], time.time()
    refused = await _chat_may_say_yes(row["by_user"], row["session"])
    if refused is not None or not git_mode.policy_covers(url):
        # A lookup that failed also reads as "not the owner", so that is asked again for a while.
        asks_again = refused is not None and refused.status_code == 403
        if not asks_again or await asyncio.to_thread(kept_press.failed, state, url, at, now):
            await _end_kept_press(state, url, row, "unconfirmed")
        return
    pull, limited_until = await _read_pull_now(url)
    if pull is None and limited_until is not None:
        await asyncio.to_thread(kept_press.wait, state, url, at, limited_until)
        return
    if pull is not None:
        try:
            got = await _record_yes(
                Request({"type": "http", "app": app, "headers": []}),
                row["by_user"],
                url,
                sha=row["head"],
                session_id=row["session"],
                covers_look=row["covers_look"],
                pull=pull,
                read_at=now,
                store=functools.partial(_store_kept, url, at),
            )
        except _PressGone as gone:
            if gone.voided:
                await _end_kept_press(state, url, row, "changed")
            return
        if not isinstance(got, JSONResponse):
            _yes, leads = got
            post = functools.partial(merge_watch.post_live, app, _owner_identity)
            text = owner_yes_text(url, row["head"])
            told = [await post(lead, text) for lead in sorted(leads)]
            if "posted" in told:
                await asyncio.to_thread(kept_press.drop, state, url, at)
                await _log_kept_press(url, row, "done")
                return
            # No chat knows of the yes. When none ever will, it goes back to the owner.
            if "retry" not in told or await asyncio.to_thread(
                kept_press.failed, state, url, at, now
            ):
                await _end_kept_press(state, url, row, "unconfirmed")
            return
        if (
            prs.pull_state(pull) != "open"
            or pull.get("draft")
            or not _same_head((pull.get("head") or {}).get("sha"), row["head"])
        ):
            await _end_kept_press(state, url, row, "changed")
            return
        # 403 is also what an owner lookup that failed once answers, so it is tried again below.
        if got.status_code < 500 and got.status_code != 403:
            await _end_kept_press(state, url, row, "unconfirmed")
            return
    if await asyncio.to_thread(kept_press.failed, state, url, at, now):
        await _end_kept_press(state, url, row, "unconfirmed")


@router.delete(
    "/prs/{owner}/{repo}/{number}/yes",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],
)
@_pressed("yes_back")
async def take_back_owner_yes(
    request: Request,
    owner: str,
    repo: str,
    number: Annotated[int, Path(ge=1)],
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """The owner's Take it back (2026-12-11): delete the owner's Merge for me yes for this pull
    request (and the look approval a "Looks good, merge for me" press wrote), and tell the lead
    chat. Safe to repeat. Needs no GitHub read and no tracking record, so it works while
    GitHub or the scan is down; only the user who said yes can take it back.

    The owner's browser click only (``require_browser_caller``, refused where the check has no
    session cookie to look at). A merge ``ae-merge`` already started may still land: taking
    the yes back stops the next gate read, not one in flight. 403 for another user's yes, 503
    when the store cannot be read or saved.
    """
    if (unchecked := await _cookie_unchecked(request, user)) is not None:
        return unchecked
    if (bad := _bad_repo(owner, repo)) is not None:
        return bad
    url = _yes_url(owner, repo, number)
    who = _acl_user(user) or RESERVED_USER_LOCAL
    kept, kept_unread = None, False
    try:
        # First the press held through GitHub's limit, so its release cannot store a yes after
        # the one below is gone (:func:`_store_kept`). No chat was told of it yet.
        kept = await asyncio.to_thread(kept_press.take_back, kept_press.shared_state(), url, who)
    except OSError:  # the yes below is taken back all the same
        _logger.warning("kept presses: could not take back the one on %s", url, exc_info=True)
        kept_unread = True
    try:
        gone = await asyncio.to_thread(git_mode.take_back, git_mode.shared_state(), url, who)
    except PermissionError:
        return _error(
            403,
            ErrorCode.FORBIDDEN,
            "Another user said yes to this pull request; only they can take it back.",
        )
    except git_mode.StoreError:
        return _git_mode_store_down("nothing changed")
    if kept is not None:
        _progress_facts.forget(str(kept["session"]))
    if gone is not None or kept is not None:
        # Marked only once a real take back happened: no ownership check comes before the
        # store call, so marking earlier would let any signed-in account fill the log.
        _press_mark(request, f"{owner}/{repo}", number, None)
        _press_wrote(request)
    answer: dict[str, Any] = {
        "taken_back": gone is not None or (kept is not None and kept["ended"] is None),
        "pr": url,
        "note": "A merge already under way may still land; the next gate read asks again.",
    }
    unread = _error(
        503,
        ErrorCode.INTERNAL_ERROR,
        f"{'Your yes was taken back, but the' if gone else 'The'} list of presses kept through "
        "GitHub's limit could not be read, so one may still be there. Try again in a minute.",
    )
    if gone is None:
        return unread if kept_unread else answer
    session_id = str(gone["session"])
    _progress_facts.forget(session_id)
    try:
        lead_id = (await _git_mode_of(session_id)).lead_id
    except git_mode.StoreError:
        lead_id = session_id
    answer["told"] = await _tell_leads(request, {lead_id}, owner_yes_taken_back_text(url))
    return unread if kept_unread else answer


def _fabric_failure(exc: fabric.FabricError) -> JSONResponse:
    # The message is built from the capacity's name and status only (fabric.py).
    return _error(exc.status, exc.code, str(exc))


@router.get("/fabric", response_model=None)
async def fabric_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Every Fabric capacity the environment names, with its state (:mod:`.fabric`).

    Always a 200: a capacity whose Logic App fails carries ``error`` on its own
    row. With none configured, ``note`` says how to turn the page on.
    Admin only (2026-10-28): subscriptions, SKUs and spend. ``can_act`` is true on
    every 200 (kept for the page, 2026-10-22; the action routes refuse a non-admin too).
    """
    if (refused := await _admin_only(request, user, "see the Fabric capacities")) is not None:
        return refused
    if admin_cards.all_off("compute"):
        return admin_cards.off_answer("compute")
    return {**await fabric.overview(), "can_act": True}


_FABRIC_ACTION_WORDS = {
    "wake": "wake a Fabric capacity",
    "suspend": "turn off a Fabric capacity",
    "keepawake": "keep a Fabric capacity awake",
    "scale": "resize a Fabric capacity",
}


async def _fabric_action(
    request: Request,
    name: str,
    action: Literal["wake", "suspend", "keepawake", "scale"],
    user: str | None,
    hours: int | None = None,
    sku: str | None = None,
) -> dict[str, Any] | JSONResponse:
    if user is None:
        return _error(
            401,
            ErrorCode.UNAUTHORIZED,
            "Waking or turning off a Fabric capacity needs a signed-in user. "
            "Sign in again, then retry.",
        )
    # Every action changes the bill, so admin only (2026-10-22, public issues 4 and 19).
    if (refused := await _admin_only(request, user, _FABRIC_ACTION_WORDS[action])) is not None:
        return refused
    if action != "keepawake":
        # Pause, Start and resize go through the shared Logic App when it is set
        # up (fabric.py, 2026-10-21); keep awake stays on the capacity's own.
        shared = fabric.fleet()
        try:
            if action == "scale":
                fabric.check_sku(name, sku)
                if shared is None:
                    return _error(
                        409, fabric.CODE_FLEET_NOT_CONFIGURED, fabric.FLEET_NOT_CONFIGURED
                    )
            if shared is not None:
                answer = await fabric.fleet_act(shared, name, action, sku=sku)
                _logger.info(
                    "fabric %s%s on %s through the fleet: %s (changed %s) for %s",
                    action,
                    f" to {sku}" if action == "scale" else "",
                    answer["name"],
                    answer["state"],
                    answer["changed"],
                    user,
                )
                return answer
        except fabric.FabricError as exc:
            # When nothing can have been written (the list failed or missed the
            # capacity, or the fleet refused the key or the capacity first), a
            # capacity with its own wake Logic App still starts and pauses
            # through that, as GET still shows its row from it. A write that
            # timed out or answered 502 may have gone out: never a second try.
            own = fabric.find(name)
            fallback = (
                exc.unsent
                and action != "scale"
                and own is not None
                and (action == "wake" or own.can_suspend)
            )
            if not fallback:
                _logger.warning("fabric %s on %s failed for %s: %s", action, name, user, exc)
                if exc.status == 404:
                    return _not_found(str(exc))
                return _fabric_failure(exc)
            _logger.warning(
                "fabric %s on %s: the fleet failed before writing (%s); "
                "using the capacity's own Logic App for %s",
                action,
                name,
                exc,
                user,
            )
    capacity = fabric.find(name)
    if capacity is None:
        return _not_found(
            f"No Fabric capacity is called {name!r} here; the page lists the ones the "
            "server has a wake URL for."
        )
    if action == "suspend" and not capacity.can_suspend:
        return _error(
            409, fabric.CODE_SUSPEND_NOT_CONFIGURED, fabric.suspend_not_configured(capacity)
        )
    if action == "keepawake" and not capacity.can_keep_awake:
        return _error(
            409,
            fabric.CODE_SUSPEND_NOT_CONFIGURED,
            fabric.suspend_not_configured(capacity, "Keep awake"),
        )
    try:
        answer = await fabric.act(capacity, action, hours=hours)
    except fabric.FabricError as exc:
        _logger.warning("fabric %s on %s failed for %s: %s", action, capacity.name, user, exc)
        return _fabric_failure(exc)
    _logger.info(
        "fabric %s on %s: %s (changed %s) for %s",
        action,
        capacity.name,
        answer["state"],
        answer["changed"],
        user,
    )
    return answer


@router.post(
    "/fabric/{name}/wake",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def fabric_wake(
    request: Request, name: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Wake one capacity (the Logic App resumes it only when Paused); never retried.

    404 for a name the environment does not configure; a Logic App failure is a
    502, its timeout a 504, each with a sentence that names no secret.
    """
    return await _fabric_action(request, name, "wake", user)


@router.post(
    "/fabric/{name}/suspend",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def fabric_suspend(
    request: Request, name: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Turn one capacity off (the Logic App suspends it only when Active); never retried.

    409 when the capacity has no suspend key, so holders of the shared wake
    link alone can never turn it off; otherwise as :func:`fabric_wake`.
    """
    return await _fabric_action(request, name, "suspend", user)


@router.post(
    "/fabric/{name}/keepawake",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def fabric_keep_awake(
    request: Request,
    name: str,
    body: KeepAwakeRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Keep one capacity up for ``hours`` more (the Logic App acts only when Active).

    Needs the suspend key like Off (409 without it); ``hours`` outside 1 to 12
    is a 422; otherwise as :func:`fabric_wake`. Like Wake and Off, it answers
    the capacity's full row as ``GET`` shows it, with the new ``keepAwakeUntil``,
    ``sleepsAt`` and ``keepAwakeOptions`` (fabric.py ``act``).
    """
    return await _fabric_action(request, name, "keepawake", user, body.hours)


@router.post(
    "/fabric/{name}/scale",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def fabric_scale(
    request: Request,
    name: str,
    body: ScaleRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Resize one capacity to ``sku`` through the shared capacities Logic App; never retried.

    A size outside ``fabric.SKU_CHOICES`` is a 400 before any call; without
    the fleet's URL and key a 409 that says how to add them; a name the list
    does not have is a 404, and one two capacities share a 409. Billing
    changes at once, so the page asks first. Answers the full row like Wake.
    """
    return await _fabric_action(request, name, "scale", user, sku=body.sku)


def _databricks_failure(exc: databricks.DatabricksError) -> JSONResponse:
    # The message is scrubbed of the client id, the secret and the tokens (databricks.py).
    return _error(exc.status, exc.code, str(exc))


def _databricks_not_configured() -> JSONResponse:
    return _error(409, databricks.CODE_NOT_CONFIGURED, databricks.not_configured_note())


@router.get("/home-security", response_model=None)
async def home_security_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The home app's security status in one compact object; admins only (2026-11-08).

    Reads the home app's ``/api/security?lite=1`` at most once a minute and never raises
    (:mod:`.home_security`); without ``AE_HOME_SECURITY_URL`` the card is off.
    """
    if (refused := await _admin_only(request, user, "see home security")) is not None:
        return refused
    if admin_cards.all_off("home-security"):
        return admin_cards.off_answer("home-security")
    return await home_security.overview()


@router.get("/azure-cost", response_model=None)
async def azure_cost_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """This month's Azure spend across the configured subscriptions; admins only.

    Never waits on Azure: it answers the cache and starts a background reading
    when the cache is over an hour old (:mod:`.azure_cost`). Without a service
    principal, ``note`` says how to turn the card on. Admins only since
    2026-10-22: tenant spend and resource names are not for every signed-in user.
    """
    if (refused := await _admin_only(request, user, "see Azure spend")) is not None:
        return refused
    if admin_cards.all_off("azure"):
        return admin_cards.off_answer("azure")
    return await azure_cost.overview()


@router.get("/azure-cost/targets", response_model=None)
async def azure_cost_targets_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The cost targets, each with its status, and the names a scope can take; admins only.

    Added 2026-10-25. Reads the Azure card's cache and the last Fabric tick; it never asks
    Azure or Fabric anything and never writes to either.
    """
    if (refused := await _admin_only(request, user, "see cost targets")) is not None:
        return refused
    if admin_cards.all_off("azure"):
        return admin_cards.off_answer("azure")
    try:
        data = await asyncio.to_thread(cost_targets.load_rules)
    except cost_targets.RulesFileError as exc:
        return _error(503, "cost_targets_unreadable", str(exc))
    return cost_targets.view_now(data)


@router.put(
    "/azure-cost/targets/{target_id}",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@router.post(
    "/azure-cost/targets/{target_id}",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def azure_cost_target_put(
    request: Request,
    target_id: Annotated[str, Path(max_length=60)],
    body: cost_targets.RuleBody,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Create or replace one cost target; admins only. 422 says what to change.

    ``POST`` is the same call: the extension host's ``server.request`` sends only GET, POST
    and PATCH, so the card cannot use ``PUT``.
    """
    if (refused := await _admin_only(request, user, "change cost targets")) is not None:
        return refused
    try:
        rule = await asyncio.to_thread(cost_targets.put_rule, target_id, body)
    except cost_targets.RuleError as exc:
        return _error(422, ErrorCode.INVALID_INPUT, str(exc))
    except cost_targets.RulesFileError as exc:
        return _error(503, "cost_targets_unreadable", str(exc))
    except OSError:
        return _error(
            503,
            "cost_targets_not_saved",
            "The target could not be saved (the targets file is not writable). "
            "Check AE_COST_TARGETS_FILE and the /data volume.",
        )
    _logger.info("cost target %s saved by %s", rule.id, user)
    row = cost_targets.row_now(rule)
    return {"rule": row}


@router.delete(
    "/azure-cost/targets/{target_id}",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],
)
@router.post(
    "/azure-cost/targets/{target_id}/delete",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],
)
async def azure_cost_target_delete(
    request: Request,
    target_id: Annotated[str, Path(max_length=60)],
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Delete one cost target; admins only. Its open alert task is closed at the next check.

    ``POST .../delete`` is the same call, for the extension host (GET, POST and PATCH only).
    """
    if (refused := await _admin_only(request, user, "change cost targets")) is not None:
        return refused
    try:
        found = await asyncio.to_thread(cost_targets.delete_rule, target_id)
    except cost_targets.RulesFileError as exc:
        return _error(503, "cost_targets_unreadable", str(exc))
    except OSError:
        return _error(
            503,
            "cost_targets_not_saved",
            "The target could not be deleted (the targets file is not writable). "
            "Check AE_COST_TARGETS_FILE and the /data volume.",
        )
    if not found:
        return _not_found(f"no cost target {target_id}")
    _logger.info("cost target %s deleted by %s", target_id, user)
    return {"ok": True, "deleted": target_id}


@router.get("/presets", response_model=None)
async def presets_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    days: Annotated[int, Query()] = 30,
) -> dict[str, Any] | JSONResponse:
    """Preset insights for the last 7 or 30 days; admins only.

    Never waits on the run log: it answers the cache and recomputes in a thread when the
    cache is over five minutes old; with no cache yet it answers ``{"state": "warming"}``
    (:mod:`.preset_stats`). Admin only because it lists every user's session titles. Both
    cost and token totals are always in the answer; ``show`` is the caller's own pick.
    """
    if days not in preset_stats.WINDOWS:
        return _error(422, "invalid_days", "days must be 7 or 30.")
    if (refused := await _admin_only(request, user, "see preset insights")) is not None:
        return refused
    answer = preset_stats.overview(days)
    # The cache is shared; what to show is the caller's own setting (cost, tokens or both).
    state = await asyncio.to_thread(role_prefs.store().get, user or "local")
    show = state.insights.show if state.insights else "both"
    return {**answer, "show": show}


@router.get("/family-cost", response_model=None)
async def family_cost_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    days: Annotated[int, Query()] = 7,
) -> dict[str, Any] | JSONResponse:
    """What each session family spent in the last 7 or 30 days (:mod:`.family_cost`).

    An OmniGent admin sees every family on every host; anyone else only their own. Never waits on
    the store: it answers the last sweep (every 15 min), or ``{"state": "warming"}`` before the
    first one finishes. The answer stays under 30,000 characters (``truncated: true`` when the
    tail of the ranking was cut). ``unit_default`` and each family's ``flagged`` come from the
    caller's own settings: a family is flagged when its spend today passes either runaway amount.
    """
    if days not in family_cost.WINDOWS:
        return _error(422, "invalid_days", "days must be 7 or 30.")
    verdict = await shared_accounts_routes.admin_state(request, user)
    if verdict is None:
        return _error(
            503,
            CODE_ADMIN_UNKNOWN,
            "Could not check whether you can see every family: the server's own sign-in check "
            "did not answer. Retry in a few seconds.",
        )
    who = user or "local"
    prefs = await asyncio.to_thread(role_prefs.store().family_cost_settings, who)
    return family_cost.view(
        days,
        viewer=user,
        admin=verdict is True,
        unit=prefs.unit,
        runaway_tokens=prefs.runaway_tokens,
        runaway_usd=prefs.runaway_usd,
        flag_on=prefs.flag_on,
        settings=prefs._asdict(),
    )


@router.post(
    "/family-cost/settings",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def family_cost_settings_post(
    body: role_prefs.FamilyCostSettings,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Save the caller's "Show cost as" and "Runaway family" (any subset); the card's own save.

    The extension's host request cannot PUT, so this merges the fields into the caller's saved
    role state (a retry or two when another device saves in between) instead of the card
    resending the whole preset list.
    """
    who = user or "local"
    fields = {name: getattr(body, name) for name in body.model_fields_set}
    for _ in range(3):
        current = await asyncio.to_thread(role_prefs.store().get, who)
        put = role_prefs.RolesPut.model_validate({**current.model_dump(), **fields})
        try:
            result = await asyncio.to_thread(role_prefs.store().put, who, put)
        except role_prefs.RolesInvalid as exc:
            return _error(422, ErrorCode.INVALID_INPUT, str(exc))
        except role_prefs.RolesSaveError as exc:
            return _error(503, role_prefs.CODE_NOT_SAVED, str(exc))
        if not result.conflict:
            prefs = await asyncio.to_thread(role_prefs.store().family_cost_settings, who)
            return prefs._asdict()
    return _error(
        409,
        ErrorCode.CONFLICT,
        "The role presets kept changing on another device; try the save again.",
    )


@router.get("/git", response_model=None)
async def git_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    fresh: bool = False,
    scope: Annotated[Literal["company", "mine", "all"], Query()] = "all",
) -> dict[str, Any] | JSONResponse:
    """Every configured repo's open PRs, Dependabot alerts and stray branches; admins only.

    Read only (:mod:`.git_center`), cached 300 s; ``?fresh=true`` awaits a new load.
    Admins only (2026-10-24): it carries repo names and security alerts.

    ``?scope=`` (2026-11-08): ``company`` is the server's list, read with company tokens;
    ``mine`` is the caller's own list, read only with their own tokens; ``all`` (the default)
    merges the two, a repo in both shown once under Company. Every row carries its ``scope``.
    """
    if (refused := await _admin_only(request, user, "see the Git repos")) is not None:
        return refused
    if admin_cards.all_off("git"):
        return admin_cards.off_answer("git")
    if scope == "company":
        return git_center.page(await git_center.overview(fresh=fresh))
    login = _git_login(user)
    if isinstance(login, JSONResponse):
        return login
    await asyncio.to_thread(git_personal.store().touch, login)
    if scope == "mine":
        mine = await git_center.overview(fresh=fresh, scope=git_center.SCOPE_MINE, login=login)
        # The card tells "your own list is empty" from "Git is not set up here" with this
        # (2026-12-18): an empty personal list alone must not mark the whole card Needs setup.
        return {
            **git_center.page(mine, git_center.cache_key(git_center.SCOPE_MINE, login)),
            "company_configured": git_center.Settings().configured,
        }
    mine, company = await asyncio.gather(
        git_center.overview(fresh=fresh, scope=git_center.SCOPE_MINE, login=login),
        git_center.overview(fresh=fresh),
    )
    return git_center.page(git_center.merge(company, mine), None)


# ── Git: company tokens and each admin's own list (2026-11-08, card setup PR 3) ─────────────


def _git_login(user: str | None) -> str | JSONResponse:
    """The caller's sign-in id as a personal-list key, or the refusal when it cannot be one."""
    login = (user or "").strip() or RESERVED_USER_LOCAL
    if not card_secrets.valid_login(login):
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            "Your sign-in id cannot name a personal Git list (it holds a slash or a control "
            "character).",
        )
    return login


async def _git_gate(request: Request, user: str | None, action: str) -> JSONResponse | None:
    """The admin check, then the Git-card-off check, every route below starts with."""
    if (refused := await _admin_only(request, user, action)) is not None:
        return refused
    if admin_cards.all_off("git"):
        return JSONResponse(admin_cards.off_answer("git"))
    return None


#: The fields each token-carrying or personal Git POST takes, by kind. The body is read as raw
#: JSON and checked in :func:`_git_body`, never by pydantic: FastAPI's stock 422 carries the
#: offending ``input`` (a pasted token with a missing neighbour field would come straight back),
#: and no check below ever puts a value, or an unknown field's name, in an answer.
_GIT_FIELDS: dict[str, dict[str, str]] = {
    "check": {"token": "any"},
    "save": {"token": "any", "repos": "names", "revision": "revision"},
    "repos": {"repos": "picks", "revision": "revision"},
    "account": {"account": "name"},
    "login": {"login": "login"},
    "company_token": {"owner": "name", "token": "any"},
    "owner": {"owner": "name"},
    "app": {"app_id": "name", "private_key": "pem"},
    "app_clear": {},
}
_GIT_REPOS_MAX = 300


def _git_field_problem(kind: str, value: Any) -> str | None:
    """What is wrong with *value* for a field of *kind* (a sentence with no value in it)."""
    if kind == "any":
        return None
    if kind == "name":
        return None if isinstance(value, str) and len(value) <= 60 else "a short text"
    if kind == "pem":
        return None if isinstance(value, str) and len(value) <= 20000 else "a text"
    if kind == "login":
        return None if isinstance(value, str) and len(value) <= 200 else "a short text"
    if kind == "revision":
        ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        return None if ok else "a whole number, 0 or more"
    if kind == "names":
        ok = (
            isinstance(value, list)
            and len(value) <= _GIT_REPOS_MAX
            and all(isinstance(x, str) and len(x) <= 140 for x in value)
        )
        return None if ok else f"a list of at most {_GIT_REPOS_MAX} owner/name texts"
    if kind == "picks":
        ok = (
            isinstance(value, list)
            and len(value) <= _GIT_REPOS_MAX
            and all(
                isinstance(x, dict)
                and set(x) == {"repo", "account"}
                and isinstance(x["repo"], str)
                and len(x["repo"]) <= 140
                and isinstance(x["account"], str)
                and len(x["account"]) <= 60
                for x in value
            )
        )
        return None if ok else f"a list of at most {_GIT_REPOS_MAX} objects with repo and account"
    return "valid"


async def _git_body(request: Request, route: str) -> dict[str, Any] | JSONResponse:
    """The JSON object a Git POST sent, checked field by field, or the 422 to answer with.

    Answers name only the route's own field names, never a value or a name the caller made up.
    """
    spec = _GIT_FIELDS[route]
    try:
        body = json.loads(await request.body())
    except (ValueError, UnicodeDecodeError):
        return _error(422, ErrorCode.INVALID_INPUT, "The body must be a JSON object.")
    if not isinstance(body, dict):
        return _error(422, ErrorCode.INVALID_INPUT, "The body must be a JSON object.")
    missing = [name for name in spec if name not in body]
    if missing:
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            f"Missing field: {', '.join(missing)}. Nothing was saved.",
        )
    if set(body) - set(spec):
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            f"The body may only hold: {', '.join(spec)}. Nothing was saved.",
        )
    for name, kind in spec.items():
        if (problem := _git_field_problem(kind, body[name])) is not None:
            return _error(
                422, ErrorCode.INVALID_INPUT, f"{name} must be {problem}. Nothing was saved."
            )
    return body


_GITHUB_ACCOUNT = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


def _git_mine_state(login: str) -> dict[str, Any]:
    """``GET /git/mine``'s answer: the caller's accounts (never a token) and repo picks."""
    revision, repos = git_personal.store().get(login)
    metas = card_secrets.list_meta(card_secrets.user_prefix(login))
    accounts = []
    for record_id, meta in metas.items():
        account = record_id.rsplit("/", 1)[1]
        accounts.append(
            {
                "account": account,
                "github_login": meta.get("github_login"),
                "saved_at": meta.get("saved_at"),
                "expires_at": meta.get("expires_at"),
                "unreadable": bool(meta.get("unreadable")),
                "repos": sum(1 for r in repos if r["account"] == account),
            }
        )
    return {
        "key_configured": card_secrets.key_configured(),
        "revision": revision,
        "accounts": accounts,
        "repos": repos,
    }


def _git_secrets_failure(exc: card_secrets.CardSecretsError) -> JSONResponse:
    return _error(exc.status_code, exc.code, str(exc))


def _git_mine_answer(login: str) -> dict[str, Any] | JSONResponse:
    try:
        return _git_mine_state(login)
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)


def _git_conflict(login: str) -> JSONResponse:
    current = _git_mine_answer(login)
    if isinstance(current, JSONResponse):
        return current  # the stores could not be read: answer that error, not a 500
    return _error(
        409,
        ErrorCode.CONFLICT,
        "Your Git list was changed on another device; the list below is what is saved now.",
        current=current,
    )


@router.get("/git/mine", response_model=None)
async def git_mine_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The caller's own GitHub accounts and repo picks; admins only, and only their own.

    Never a token. ``accounts`` lists each saved account with its GitHub login, saved and expiry
    dates, whether it can still be decrypted and how many repos use it. Also notes that the
    caller opened the Git card (the background refresh reads the lists of recent callers), and
    clears the lists of people who are no longer members.
    """
    if (refused := await _git_gate(request, user, "see your own Git list")) is not None:
        return refused
    login = _git_login(user)
    if isinstance(login, JSONResponse):
        return login
    await git_personal.sync_roster(request, caller=login)
    await asyncio.to_thread(git_personal.store().touch, login)
    return await asyncio.to_thread(_git_mine_answer, login)


@router.post(
    "/git/mine/check",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def git_mine_check(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Check a pasted token with GitHub and list what it can see. Saves nothing.

    Answers ``{github_login, expires_at, repos: [{repo, private}], already: [repo]}``: the
    account the token belongs to, when it expires, the repos it can read (at most 300) and
    which of them the caller already has under that account. No answer or log line holds any
    part of the token.
    """
    if (refused := await _git_gate(request, user, "check a GitHub token")) is not None:
        return refused
    login = _git_login(user)
    if isinstance(login, JSONResponse):
        return login
    body = await _git_body(request, "check")
    if isinstance(body, JSONResponse):
        return body
    try:
        token = git_tokens.check_token(body["token"])
        github_login, expires = await git_tokens.verify(token)
        visible = await git_tokens.visible_repos(token)
    except git_tokens.TokenError as exc:
        return _error(exc.status_code, exc.code, str(exc))
    account = github_login.lower()
    held = git_personal.store().get(login)[1]
    return {
        "github_login": github_login,
        "expires_at": expires,
        "repos": visible,
        "already": [r["repo"] for r in held if r["account"] == account],
    }


@router.post(
    "/git/mine/save",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def git_mine_save(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Save a token (encrypted) and the repos picked for its account; replaces that account's
    earlier picks and keeps the other accounts' repos.

    The account is the GitHub login GitHub reports for the token, lower-cased. 409
    ``card_secrets_key_missing`` without ``AE_CARD_SECRETS_KEY``; 409 with the current list on a
    stale ``revision``; 422 past 30 personal repos, or for a name that is not ``owner/name``.
    The list is written first (its revision check decides), then the token; a token that cannot
    be written puts the old list back, so a refused save never changes the saved token.
    """
    if (refused := await _git_gate(request, user, "save a GitHub token")) is not None:
        return refused
    login = _git_login(user)
    if isinstance(login, JSONResponse):
        return login
    body = await _git_body(request, "save")
    if isinstance(body, JSONResponse):
        return body
    try:
        card_secrets.require_key()
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    try:
        token = git_tokens.check_token(body["token"])
        github_login, expires = await git_tokens.verify(token)
    except git_tokens.TokenError as exc:
        return _error(exc.status_code, exc.code, str(exc))
    account = github_login.lower()
    record = card_secrets.user_id(login, account)
    async with git_personal.login_lock(login):
        revision, held = git_personal.store().get(login)
        if revision != body["revision"]:
            return _git_conflict(login)
        picks = [{"repo": repo, "account": account} for repo in body["repos"]]
        try:
            merged = git_personal.normalize([r for r in held if r["account"] != account] + picks)
        except ValueError as exc:
            return _error(422, ErrorCode.INVALID_INPUT, f"Your repos: {exc}.")
        try:
            result = await asyncio.to_thread(
                git_personal.store().put, login, merged, body["revision"]
            )
        except git_personal.PersonalSaveError as exc:
            return _error(500, git_personal.CODE_NOT_SAVED, str(exc))
        if result.conflict:
            return _git_conflict(login)
        try:
            await asyncio.to_thread(
                card_secrets.put,
                record,
                token,
                saved_by=login,
                github_login=github_login,
                expires_at=expires,
            )
        except card_secrets.CardSecretsError as exc:
            # The token did not change; put the list back so no pick points at a token that
            # was never saved.
            with contextlib.suppress(git_personal.PersonalSaveError):
                await asyncio.to_thread(git_personal.store().put, login, held, result.revision)
            git_center.invalidate(login)
            return _git_secrets_failure(exc)
    git_center.invalidate(login)
    _logger.info("ae git: %s saved GitHub account %s (%d repos)", login, account, len(picks))
    return await asyncio.to_thread(_git_mine_answer, login)


@router.post(
    "/git/mine/repos",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def git_mine_repos(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Replace the caller's whole repo list (remove some, or add a typed ``owner/name`` under an
    account they have saved). An account with no saved token for the caller is 422."""
    if (refused := await _git_gate(request, user, "change your Git list")) is not None:
        return refused
    login = _git_login(user)
    if isinstance(login, JSONResponse):
        return login
    body = await _git_body(request, "repos")
    if isinstance(body, JSONResponse):
        return body
    try:
        repos = git_personal.normalize(body["repos"])
        metas = card_secrets.list_meta(card_secrets.user_prefix(login))
    except ValueError as exc:
        return _error(422, ErrorCode.INVALID_INPUT, f"Your repos: {exc}.")
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    saved = {record_id.rsplit("/", 1)[1] for record_id in metas}
    missing = sorted({r["account"] for r in repos} - saved)
    if missing:
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            f"You have no saved token for {', '.join(missing)[:120]}: connect that account first.",
        )
    async with git_personal.login_lock(login):
        try:
            result = await asyncio.to_thread(
                git_personal.store().put, login, repos, body["revision"]
            )
        except git_personal.PersonalSaveError as exc:
            return _error(500, git_personal.CODE_NOT_SAVED, str(exc))
        if result.conflict:
            return _git_conflict(login)
    git_center.invalidate(login)
    _logger.info("ae git: %s changed their repo list (%d repos)", login, len(repos))
    return await asyncio.to_thread(_git_mine_answer, login)


@router.post(
    "/git/mine/clear",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def git_mine_clear(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Delete the caller's token for one GitHub account and that account's repos.

    The repos go first and the token after, so a list that could not be written keeps its token.
    A list that keeps conflicting (three tries) answers 409 and removes nothing.
    """
    if (refused := await _git_gate(request, user, "remove a GitHub account")) is not None:
        return refused
    login = _git_login(user)
    if isinstance(login, JSONResponse):
        return login
    body = await _git_body(request, "account")
    if isinstance(body, JSONResponse):
        return body
    account = body["account"].strip().lower()
    if not _GITHUB_ACCOUNT.fullmatch(account):
        return _error(422, ErrorCode.INVALID_INPUT, "That is not a GitHub account name.")
    record = card_secrets.user_id(login, account)
    try:
        async with git_personal.login_lock(login):
            had_repos = False
            for _attempt in range(3):
                revision, held = git_personal.store().get(login)
                rest = [r for r in held if r["account"] != account]
                if len(rest) == len(held):
                    break
                had_repos = True
                result = await asyncio.to_thread(git_personal.store().put, login, rest, revision)
                if not result.conflict:
                    break
            else:
                return _git_conflict(login)
            had_token = await asyncio.to_thread(card_secrets.delete, record)
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    except git_personal.PersonalSaveError as exc:
        return _error(500, git_personal.CODE_NOT_SAVED, str(exc))
    git_center.invalidate(login)
    if not had_token and not had_repos:
        return _not_found("You have no saved GitHub account with that name.")
    _logger.info("ae git: %s removed GitHub account %s", login, account)
    return await asyncio.to_thread(_git_mine_answer, login)


def _git_users_answer(me: str) -> dict[str, Any]:
    """Other admins' personal lists as counts only: login, accounts connected, repos listed."""
    counts = git_personal.store().counts()
    accounts: dict[str, int] = {}
    for record_id in card_secrets.list_meta("user/"):
        accounts[record_id.split("/")[1]] = accounts.get(record_id.split("/")[1], 0) + 1
    rows = []
    for login in sorted({*counts, *accounts}):
        if login == me:
            continue
        rows.append(
            {
                "login": login,
                "accounts": accounts.get(login, 0),
                "repos": counts.get(login, (0, 0))[1],
            }
        )
    return {"users": rows}


@router.get("/git/users", response_model=None)
async def git_users_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Who else has a personal Git list, for offboarding: counts only, never a repo name, an
    account or a token. Admins only."""
    if (refused := await _git_gate(request, user, "see who has a personal Git list")) is not None:
        return refused
    login = _git_login(user)
    if isinstance(login, JSONResponse):
        return login
    await git_personal.sync_roster(request, caller=login)
    try:
        return await asyncio.to_thread(_git_users_answer, login)
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)


@router.post(
    "/git/users/clear",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def git_users_clear(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Offboarding: drop another person's personal list and every token saved under their id.

    Not for yourself (use ``/git/mine/clear`` per account)."""
    if (refused := await _git_gate(request, user, "clear someone's Git tokens")) is not None:
        return refused
    me = _git_login(user)
    if isinstance(me, JSONResponse):
        return me
    body = await _git_body(request, "login")
    if isinstance(body, JSONResponse):
        return body
    target = body["login"].strip()
    if target == me:
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            "That is you: remove your own accounts under My GitHub accounts.",
        )
    if not card_secrets.valid_login(target):
        return _error(422, ErrorCode.INVALID_INPUT, "That is not a sign-in id.")
    try:
        before = await asyncio.to_thread(_git_users_answer, me)
        if target not in {row["login"] for row in before["users"]}:
            return _not_found("No one by that sign-in id has a personal Git list.")
        await asyncio.to_thread(git_personal.clear_user, target)
        answer = await asyncio.to_thread(_git_users_answer, me)
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    except git_personal.PersonalSaveError as exc:
        return _error(500, git_personal.CODE_NOT_SAVED, str(exc))
    git_center.invalidate(target)
    _logger.info("ae git: %s cleared the personal Git tokens of %s", me, target)
    return answer


def _company_owner(owner: str) -> str | JSONResponse:
    """*owner* as the company list spells it, or the refusal."""
    name = owner.strip()
    if not _GITHUB_ACCOUNT.fullmatch(name):
        return _error(422, ErrorCode.INVALID_INPUT, "That is not a GitHub account name.")
    known = {o.lower(): o for o in git_center.company_owners()}
    if name.lower() not in known:
        return _error(
            422,
            ErrorCode.INVALID_INPUT,
            "That account is not in the company repo list: add one of its repos under "
            "Repositories first.",
        )
    return known[name.lower()]


def _company_tokens_answer() -> dict[str, Any]:
    owners = admin_cards.token_owners()
    return {
        "key_configured": card_secrets.key_configured(),
        "owners": owners,
        "app": github_app.status([row["owner"] for row in owners]),
    }


@router.post(
    "/git/company/token",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def git_company_token(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Save the company's read-only token for one GitHub account (encrypted); admins only.

    The account must be in the company repo list. 409 ``set_in_environment`` when
    ``AE_GIT_TOKEN_<OWNER>`` is set (the environment wins); 409 ``card_secrets_key_missing``
    without ``AE_CARD_SECRETS_KEY``. Company tokens typed here follow the personal rule
    (fine-grained only); the environment still takes any kind.
    """
    if (refused := await _git_gate(request, user, "save a company GitHub token")) is not None:
        return refused
    who = _git_login(user)
    if isinstance(who, JSONResponse):
        return who
    body = await _git_body(request, "company_token")
    if isinstance(body, JSONResponse):
        return body
    owner = _company_owner(body["owner"])
    if isinstance(owner, JSONResponse):
        return owner
    if (os.environ.get(git_center.owner_env_name(owner)) or "").strip():
        return _error(
            409,
            "set_in_environment",
            f"{git_center.owner_env_name(owner)} is set in the server's environment; change "
            "it there.",
        )
    try:
        card_secrets.require_key()
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    try:
        token = git_tokens.check_token(body["token"])
        github_login, expires = await git_tokens.verify(token)
    except git_tokens.TokenError as exc:
        return _error(exc.status_code, exc.code, str(exc))
    try:
        await asyncio.to_thread(
            card_secrets.put,
            card_secrets.company_id(owner),
            token,
            saved_by=who,
            github_login=github_login,
            expires_at=expires,
        )
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    git_center.invalidate()
    _logger.info("ae git: %s saved the company token for %s", who, owner)
    return await asyncio.to_thread(_company_tokens_answer)


@router.post(
    "/git/company/clear",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def git_company_clear(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Delete the saved company token for one GitHub account; admins only."""
    if (refused := await _git_gate(request, user, "clear a company GitHub token")) is not None:
        return refused
    who = _git_login(user)
    if isinstance(who, JSONResponse):
        return who
    body = await _git_body(request, "owner")
    if isinstance(body, JSONResponse):
        return body
    owner = body["owner"].strip().lower()
    if not _GITHUB_ACCOUNT.fullmatch(owner):
        return _error(422, ErrorCode.INVALID_INPUT, "That is not a GitHub account name.")
    try:
        gone = await asyncio.to_thread(card_secrets.delete, card_secrets.company_id(owner))
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    if not gone:
        return _not_found("No company token is saved for that account.")
    git_center.invalidate()
    _logger.info("ae git: %s cleared the company token for %s", who, owner)
    return await asyncio.to_thread(_company_tokens_answer)


@router.post(
    "/git/company/app",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def git_company_app(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Save the GitHub App (ID and private key, encrypted) the Git card reads with; admins only.

    GitHub is asked about the pair first (``GET /app``); a refusal saves nothing. The answer
    carries the App's status and never the key.
    """
    if (refused := await _git_gate(request, user, "save the Git card GitHub App")) is not None:
        return refused
    who = _git_login(user)
    if isinstance(who, JSONResponse):
        return who
    body = await _git_body(request, "app")
    if isinstance(body, JSONResponse):
        return body
    app_id = body["app_id"].strip()
    if not github_app.valid_app_id(app_id):
        return _error(
            422, ErrorCode.INVALID_INPUT, "app_id must be the App's numeric ID (digits only)."
        )
    try:
        pem = github_app.normalize_pem(body["private_key"])
    except ValueError as exc:
        return _error(422, ErrorCode.INVALID_INPUT, str(exc))
    try:
        card_secrets.require_key()
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    # GitHub is asked first and no cache is touched: a refused pair leaves the old App's
    # tokens and names exactly as they were.
    try:
        slug, app_name = await github_app.fetch_info(
            app_id, pem, api_url=git_center.Settings().api_url
        )
    except ValueError as exc:
        return _error(422, ErrorCode.INVALID_INPUT, str(exc))
    try:
        for record, value in (
            (card_secrets.app_id_record(), app_id),
            (card_secrets.app_key_record(), pem),
        ):
            await asyncio.to_thread(
                card_secrets.put,
                record,
                value,
                saved_by=who,
                github_login="",
                expires_at=None,
            )
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    # Both records are saved: forget the old App's caches, then name the new App.
    github_app.clear_caches()
    github_app.remember_info(app_id, pem, slug, app_name, api_url=git_center.Settings().api_url)
    owners = git_center.company_owners()
    await github_app.probe_owners(owners, api_url=git_center.Settings().api_url)
    git_center.invalidate()
    _logger.info("ae git: %s saved the Git card GitHub App", who)
    return {"app": github_app.status(owners, api_url=git_center.Settings().api_url)}


@router.post(
    "/git/company/app/clear",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def git_company_app_clear(
    request: Request,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Delete the saved GitHub App (ID and key) and forget its tokens; admins only."""
    if (refused := await _git_gate(request, user, "clear the Git card GitHub App")) is not None:
        return refused
    body = await _git_body(request, "app_clear")
    if isinstance(body, JSONResponse):
        return body
    who = _git_login(user)
    if isinstance(who, JSONResponse):
        return who
    try:
        for record in (card_secrets.app_id_record(), card_secrets.app_key_record()):
            await asyncio.to_thread(card_secrets.delete, record)
    except card_secrets.CardSecretsError as exc:
        return _git_secrets_failure(exc)
    github_app.clear_caches()
    git_center.invalidate()
    _logger.info("ae git: %s cleared the Git card GitHub App", who)
    return {"app": github_app.status(git_center.company_owners())}


# ── Social (2026-11-06, Admin Center Social card; social.py) ───────────────────────────────


class _SocialId(BaseModel):
    """A body that names one slot; ids go in the body because the bridge refuses ``:``/``/``/``#``
    in a path."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=social.SLOT_ID)


class _SocialPosted(_SocialId):
    url: str | None = Field(default=None, pattern=r"^https://\S{1,490}$")
    edit_link: bool = False
    """Change only the link of a post that is posted; without ``url`` the link goes."""


class _SocialReschedule(_SocialId):
    due: datetime


class _SocialDraftEdit(_SocialId):
    text: str = Field(min_length=1, max_length=social.MAX_DRAFT)
    topic: str | None = Field(default=None, max_length=social.MAX_TOPIC)
    rev: str | None = Field(default=None, pattern=r"^(?:[0-9a-f]{8})?$")
    """The ``draft_rev`` the edit started from, empty for no draft; a 409 when it moved on."""


class _SocialExpert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date_type


class _SocialDrafts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    drafts: list[social.DraftIn] = Field(default_factory=list, max_length=60)
    errors: list[social.DraftErrorIn] = Field(default_factory=list, max_length=60)


async def _social_mutate(change: Any) -> dict[str, Any] | JSONResponse:
    """Run *change* on the social state; its refusals and a file that will not save as answers."""
    try:
        return await asyncio.to_thread(social.store().mutate, change)
    except social.SocialError as exc:
        code = {404: ErrorCode.NOT_FOUND, 409: ErrorCode.CONFLICT}.get(
            exc.status, ErrorCode.INVALID_INPUT
        )
        return _error(exc.status, code, exc.message)
    except OSError as exc:
        _logger.warning("social state not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the social state ({exc}); check that /data is writable and retry.",
        )


async def _social_read() -> social.State | JSONResponse:
    try:
        return await asyncio.to_thread(social.store().read)
    except OSError as exc:
        _logger.warning("social state not read: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not read the social state ({exc}); fix or remove the file and retry.",
        )


class LivestreamTickIn(BaseModel):
    """One tick on a livestream slot; ``value`` null takes it back."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(max_length=40)
    field: str = Field(max_length=40)
    value: Any


def _livestreams_error(exc: livestreams.LivestreamsError) -> JSONResponse:
    code = {400: ErrorCode.INVALID_INPUT, 404: ErrorCode.NOT_FOUND}.get(
        exc.status, "livestreams_unavailable"
    )
    return _error(exc.status, code, str(exc))


@router.get("/livestreams", response_model=None)
async def livestreams_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The livestream schedule from the guest pipeline's gist, with the human ticks on top."""
    if (refused := await _admin_only(request, user, "see the livestream schedule")) is not None:
        return refused
    if not livestreams.enabled():
        return admin_cards.off_answer(livestreams.CARD_ID)
    return await livestreams.overview()


@router.get("/livestreams/slot/{key}", response_model=None)
async def livestreams_slot(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)], key: str
) -> dict[str, Any] | JSONResponse:
    """One stream in full: ticks, drafts, templates and the guest mail, under the bridge cap."""
    if (refused := await _admin_only(request, user, "see a livestream slot")) is not None:
        return refused
    if not livestreams.enabled():
        return admin_cards.off_answer(livestreams.CARD_ID)
    try:
        return await livestreams.detail(key)
    except livestreams.LivestreamsError as exc:
        return _livestreams_error(exc)


@router.post(
    "/livestreams/slot",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def livestreams_tick(
    request: Request,
    body: LivestreamTickIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Set or take back one tick, saved under the caller's login; answers the new detail."""
    if (refused := await _admin_only(request, user, "tick a livestream slot")) is not None:
        return refused
    if not livestreams.enabled():
        return admin_cards.off_answer(livestreams.CARD_ID)
    try:
        return await livestreams.set_field(
            body.key, body.field, body.value, user or RESERVED_USER_LOCAL
        )
    except livestreams.LivestreamsError as exc:
        return _livestreams_error(exc)


class ShortsTickIn(BaseModel):
    """One "linked" tick on a Short; ``linked`` null takes it back."""

    model_config = ConfigDict(extra="forbid")

    short: str = Field(max_length=40)
    linked: Any


class ShortsEpisodeIn(BaseModel):
    """A Short's corrected episode; ``episode`` null clears the correction."""

    model_config = ConfigDict(extra="forbid")

    short: str = Field(max_length=40)
    episode: Any


class ShortsRetryIn(BaseModel):
    """One Short whose last "not offered" result is to be forgotten (Retry)."""

    model_config = ConfigDict(extra="forbid")

    short: str = Field(max_length=40)


class ShortsDismissIn(BaseModel):
    """One Short to leave out of the tracker for good; ``dismissed`` null takes that back."""

    model_config = ConfigDict(extra="forbid")

    short: str = Field(max_length=40)
    dismissed: Any


class ShortsResultIn(BaseModel):
    """The result table pasted back from the desktop run."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=shorts_related.RESULT_TEXT_MAX)


_SHORTS_CODES = {
    400: ErrorCode.INVALID_INPUT,
    404: ErrorCode.NOT_FOUND,
    500: ErrorCode.INTERNAL_ERROR,
}


async def _shorts(
    request: Request, user: str | None, action: str, call: Callable[[], dict[str, Any]]
) -> dict[str, Any] | JSONResponse:
    """The tracker's routes alike: admins only, the off answer, then *call* off the loop."""
    if (refused := await _admin_only(request, user, action)) is not None:
        return refused
    if not shorts_related.enabled():
        return admin_cards.off_answer(shorts_related.CARD_ID)
    try:
        return await asyncio.to_thread(call)
    except shorts_related.ShortsError as exc:
        code = _SHORTS_CODES.get(exc.status, "shorts_related_unavailable")
        return _error(exc.status, code, str(exc))


@router.get("/shorts-related", response_model=None)
async def shorts_related_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The Shorts "Related video" tracker: episodes, their Shorts and the desktop prompts."""
    return await _shorts(request, user, "see the Shorts tracker", shorts_related.overview)


@router.post(
    "/shorts-related/tick",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def shorts_related_tick(
    request: Request,
    body: ShortsTickIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Mark one Short linked, or take that back."""
    by = user or RESERVED_USER_LOCAL
    return await _shorts(
        request, user, "tick a Short", lambda: shorts_related.set_tick(body.short, body.linked, by)
    )


@router.post(
    "/shorts-related/episode",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def shorts_related_episode(
    request: Request,
    body: ShortsEpisodeIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Correct which episode a Short belongs to, or clear the correction."""
    by = user or RESERVED_USER_LOCAL
    return await _shorts(
        request,
        user,
        "change a Short's episode",
        lambda: shorts_related.set_episode(body.short, body.episode, by),
    )


@router.post(
    "/shorts-related/retry",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def shorts_related_retry(
    request: Request,
    body: ShortsRetryIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Forget a Short's "not offered" result, so it is back in the next prompt."""
    by = user or RESERVED_USER_LOCAL
    return await _shorts(
        request, user, "retry a Short", lambda: shorts_related.retry(body.short, by)
    )


@router.post(
    "/shorts-related/dismiss",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def shorts_related_dismiss(
    request: Request,
    body: ShortsDismissIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Leave a Short that can never be matched out of the tracker, or take that back."""
    by = user or RESERVED_USER_LOCAL
    return await _shorts(
        request,
        user,
        "dismiss a Short",
        lambda: shorts_related.set_dismissed(body.short, body.dismissed, by),
    )


@router.post(
    "/shorts-related/result",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def shorts_related_result(
    request: Request,
    body: ShortsResultIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Apply a pasted result table: rows that say linked are ticked."""
    by = user or RESERVED_USER_LOCAL
    return await _shorts(
        request, user, "paste a Studio result", lambda: shorts_related.apply_result(body.text, by)
    )


@router.get("/social", response_model=None)
async def social_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The Social card: score, gaps, rules, tools and the slots from last Monday to four weeks
    out, each with a draft preview (under the bridge's 32,768-character cap; ``truncated``)."""
    if (refused := await _admin_only(request, user, "see the Social card")) is not None:
        return refused
    if admin_cards.all_off("social"):
        return admin_cards.off_answer("social")
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    now = social.utcnow()
    return social.view(state, now, drafter_live=social.store().is_live(now))


@router.get("/social/week", response_model=None)
async def social_week(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Open slots due within a week with no draft, with their context, for the weekly drafter."""
    if (refused := await _admin_only(request, user, "read the Social drafting list")) is not None:
        return refused
    if admin_cards.all_off("social"):
        return admin_cards.off_answer("social")
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    return social.week_context(state, social.utcnow())


@router.get("/social/recent-posts", response_model=None)
async def social_recent_posts(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """LinkedIn posts already out or planned, so the drafter does not repeat one."""
    if (refused := await _admin_only(request, user, "read the Social drafting list")) is not None:
        return refused
    if admin_cards.all_off("social"):
        return admin_cards.off_answer("social")
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    return social.recent_posts(state, social.utcnow())


@router.get("/social/week-redraft", response_model=None)
async def social_week_redraft(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """``/social/week`` plus the open slots whose draft is the drafter's own and unedited
    (``redraft: true``), for a rewrite after the starter rules change (2026-11-07)."""
    if (refused := await _admin_only(request, user, "read the Social drafting list")) is not None:
        return refused
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    return social.week_context(state, social.utcnow(), redraft=True)


@router.get("/social/visual/{slot_id}/{part}", response_model=None)
async def social_visual_part(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    slot_id: Annotated[str, Path(pattern=social.SLOT_ID)],
    part: Annotated[int, Path(ge=0, le=1000)],
    c: Annotated[str | None, Query(pattern=social.SHOWN_ID)] = None,
    preview: Annotated[bool, Query()] = False,
    motion: Annotated[bool, Query()] = False,
    sha: Annotated[str | None, Query(pattern=r"^[0-9a-f]{16}$")] = None,
    thumb: Annotated[Literal["short", "video"] | None, Query()] = None,
) -> dict[str, Any] | JSONResponse:
    """One base64 piece of the picture a post shares (a public upload's thumbnail, or a tool's
    image), at most 24,000 characters so the answer stays under the bridge's cap. The frame
    cannot fetch images, so the server does, from a short allowlist (``social_visual.py``).

    A post with made pictures (2026-11-15) serves the chosen one from the server's own files;
    ``c`` asks for another candidate and ``preview`` for its small picker tile. ``motion=1``
    asks for candidate ``c``'s animated GIF and must name its still's ``sha``. ``thumb`` asks for
    a thumbnail of the post's video instead (2026-12-29), alone; the server finds the video."""
    if (refused := await _admin_only(request, user, "read a Social post image")) is not None:
        return refused
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    if motion and (c is None or sha is None or preview):
        return _error(
            400, ErrorCode.INVALID_INPUT, "motion needs c and sha, and has no preview; reload"
        )
    if thumb is not None and (c is not None or sha is not None or motion or preview):
        return _error(
            400, ErrorCode.INVALID_INPUT, "thumb goes without c, sha, motion or preview; reload"
        )
    try:
        if thumb is not None:
            video_id = await asyncio.to_thread(
                social.thumbnail_target, state, slot_id, thumb, social.utcnow()
            )
            picture = await social_visual.fetch_thumbnail(video_id, tall=thumb == "short")
            # The tracker can change the video between two parts: each part names its own.
            return {**social_visual.chunk(picture, part), "video_id": video_id}
        if motion:
            assert c is not None and sha is not None
            target = social.motion_target(state, slot_id, c, sha)
            made = social_made.store(social.state_file())
            picture = await asyncio.to_thread(made.read, slot_id, target, motion=True)
            return social_visual.chunk(picture, part)
        # The post's own picture has no smaller copy: its preview is the picture itself.
        if not social.serves_own(state, slot_id, c):
            sha = social.made_target(state, slot_id, c)
            made = social_made.store(social.state_file())
            picture = await asyncio.to_thread(made.read, slot_id, sha, preview=preview)
            return social_visual.chunk(picture, part)
        key, urls, hosts = social.visual_source(state, slot_id, social.utcnow())
        picture = await social_visual.fetch(key, urls, hosts)
        return social_visual.chunk(picture, part)
    except social.SocialError as exc:
        return _error(exc.status, ErrorCode.NOT_FOUND, exc.message)
    except social_made.MadeError as exc:
        code = {404: ErrorCode.NOT_FOUND, 400: ErrorCode.INVALID_INPUT}.get(
            exc.status, ErrorCode.INTERNAL_ERROR
        )
        return _error(exc.status, code, exc.message)
    except social_visual.VisualError as exc:
        code = {404: ErrorCode.NOT_FOUND, 400: ErrorCode.INVALID_INPUT}.get(
            exc.status, ErrorCode.INTERNAL_ERROR
        )
        return _error(exc.status, code, exc.message)


_SOCIAL_POST = {
    "response_model": None,
    "dependencies": [Depends(require_json_content_type), Depends(require_trusted_origin)],
}


@router.post("/social/slot", **_SOCIAL_POST)
async def social_slot(
    request: Request,
    body: _SocialId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """One slot with its full draft."""
    if (refused := await _admin_only(request, user, "read a social post")) is not None:
        return refused
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    try:
        return await asyncio.to_thread(social.slot_detail, state, body.id)
    except social.SocialError as exc:
        return _not_found(exc.message)


@router.post("/social/uploads", **_SOCIAL_POST)
async def social_uploads(
    request: Request,
    body: social.UploadsPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The box relay's YouTube reading (``social_relay.py``); a failed channel keeps its items."""
    if (refused := await _admin_only(request, user, "record the YouTube reading")) is not None:
        return refused
    now = social.utcnow()

    def change(state: social.State) -> dict[str, Any]:
        social.apply_uploads(state, body, now)
        return {}

    if isinstance(result := await _social_mutate(change), JSONResponse):
        return result
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    return {
        "slots": len(state.slots),
        "uploads": {ch: len(r.items) for ch, r in state.uploads.items()},
    }


@router.post("/social/posted", **_SOCIAL_POST)
async def social_posted(
    request: Request,
    body: _SocialPosted,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    if (refused := await _admin_only(request, user, "mark a social post posted")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(
        lambda s: (
            social.mark_posted(s, body.id, body.url, now, edit_link=body.edit_link) or {"ok": True}
        )
    )


@router.post("/social/reopen", **_SOCIAL_POST)
async def social_reopen(
    request: Request,
    body: _SocialId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    if (refused := await _admin_only(request, user, "reopen a social post")) is not None:
        return refused
    return await _social_mutate(lambda s: social.reopen(s, body.id) or {"ok": True})


@router.post("/social/skip", **_SOCIAL_POST)
async def social_skip(
    request: Request,
    body: _SocialId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    if (refused := await _admin_only(request, user, "skip a social post")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(lambda s: social.skip(s, body.id, now) or {"ok": True})


@router.post("/social/delete", **_SOCIAL_POST)
async def social_delete(
    request: Request,
    body: _SocialId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Remove a post Reid added, for good (2026-12-22); its pictures go once the state is saved."""
    if (refused := await _admin_only(request, user, "delete a social post")) is not None:
        return refused
    now = social.utcnow()
    answer = await _social_mutate(lambda s: social.delete(s, body.id, now) or {"ok": True})
    if not isinstance(answer, JSONResponse):
        await _social_drop_files(body.id)
    return answer


async def _social_drop_files(slot_id: str) -> None:
    """The held upload parts and the stored pictures of a post that is gone."""
    social_made.upload_parts().drop(slot_id)
    made = social_made.store(social.state_file())
    await asyncio.to_thread(made.drop_post, slot_id)


@router.post("/social/reschedule", **_SOCIAL_POST)
async def social_reschedule(
    request: Request,
    body: _SocialReschedule,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    if (refused := await _admin_only(request, user, "move a social post")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(
        lambda s: social.reschedule(s, body.id, body.due, now) or {"ok": True}
    )


@router.post("/social/draft", **_SOCIAL_POST)
async def social_draft(
    request: Request,
    body: _SocialDraftEdit,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Reid's edit of a draft: kept by the weekly drafter from then on."""
    if (refused := await _admin_only(request, user, "edit a social draft")) is not None:
        return refused
    now = social.utcnow()

    def change(state: social.State) -> dict[str, Any]:
        rev = social.edit_draft(state, body.id, body.text, body.topic, now, body.rev)
        return {"ok": True, "draft_rev": rev}

    return await _social_mutate(change)


@router.post("/social/visuals", **_SOCIAL_POST)
async def social_visuals(
    request: Request,
    body: social.VisualsIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The weekly drafter's made pictures for one post, best first (the box relay's
    ``put-visuals``). The first is preselected; a post that already has a set is refused, unless
    ``replace`` asks for the swap (2026-12-24): one state change once every new file is stored,
    so anything that fails before it leaves the old set whole. The sweep then drops the old files.
    ``made`` says how many of the sent pictures are in the set: Reid's upload may take a place."""
    if (refused := await _admin_only(request, user, "upload Social post pictures")) is not None:
        return refused
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    made = social_made.store(social.state_file())
    try:
        social.visuals_allowed(state, body.id, body.request, social.utcnow(), replace=body.replace)
        decoded = [
            (
                item.kind,
                item.label,
                item.diagram_url,
                social_made.decode_jpeg(
                    item.full, limit=social_made.MAX_FULL_BYTES, what=f"picture {n}"
                ),
                social_made.decode_jpeg(
                    item.preview, limit=social_made.MAX_PREVIEW_BYTES, what=f"preview {n}"
                ),
            )
            for n, item in enumerate(body.candidates, 1)
        ]
        stored = [
            (kind, label, await asyncio.to_thread(made.put, body.id, full, small), url)
            for kind, label, url, full, small in decoded
        ]
        styles = [item.style for item in body.candidates]
    except social.SocialError as exc:
        code = {404: ErrorCode.NOT_FOUND, 409: ErrorCode.CONFLICT}.get(
            exc.status, ErrorCode.INVALID_INPUT
        )
        return _error(exc.status, code, exc.message)
    except social_made.MadeError as exc:
        code = ErrorCode.INVALID_INPUT if exc.status == 400 else ErrorCode.INTERNAL_ERROR
        return _error(exc.status, code, exc.message)
    now = social.utcnow()

    def record(current: social.State) -> dict[str, Any]:
        kept = social.apply_visuals(
            current, body.id, stored, now, body.request, styles, replace=body.replace
        )
        answer = {"ok": True, "id": body.id, "candidates": len(kept.candidates)}
        if body.replace:
            answer["made"] = len(kept.candidates) - (social.own_upload(kept) is not None)
        return answer

    answer = await _social_mutate(record)
    if isinstance(answer, JSONResponse) and answer.status_code == 404:
        await _social_drop_files(body.id)  # deleted while its pictures were being stored
    # Sweep either way: a refused set's files are fresh, so the grace keeps them until a later
    # upload's sweep, which then removes them with any post that left the state.
    fresh = await _social_read()
    if not isinstance(fresh, JSONResponse):
        keep = social.kept_shas(fresh)
        await asyncio.to_thread(made.keep_only, set(keep), keep)
    return answer


@router.post("/social/visual-motion", **_SOCIAL_POST)
async def social_visual_motion(
    request: Request,
    body: social.VisualMotionIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The animated GIF of one stored picture (the relay's ``put-visuals``, 2026-12-01). It has
    its own guard: ``/social/visuals`` refuses a post once it has a set."""
    if (refused := await _admin_only(request, user, "upload a Social post GIF")) is not None:
        return refused
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    made = social_made.store(social.state_file())
    try:
        social.motion_allowed(state, body.id, body.c, body.sha)
        data = await asyncio.to_thread(social_made.decode_gif, body.gif)

        def record(current: social.State) -> dict[str, Any]:
            # Checked and written under the state lock: a second upload cannot replace the file.
            found = social.motion_allowed(current, body.id, body.c, body.sha)
            made.put_gif(body.id, found.sha, data)
            found.motion = True
            return {"ok": True, "id": body.id, "c": body.c}

        return await _social_mutate(record)
    except social.SocialError as exc:
        code = {404: ErrorCode.NOT_FOUND, 409: ErrorCode.CONFLICT}.get(
            exc.status, ErrorCode.INVALID_INPUT
        )
        return _error(exc.status, code, exc.message)
    except social_made.MadeError as exc:
        code = ErrorCode.INVALID_INPUT if exc.status == 400 else ErrorCode.INTERNAL_ERROR
        return _error(exc.status, code, exc.message)


@router.post("/social/visual-choice", **_SOCIAL_POST)
async def social_visual_choice(
    request: Request,
    body: social.VisualChoiceIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Reid's pick among a post's made pictures, or ``none``."""
    if (refused := await _admin_only(request, user, "pick a Social post picture")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(
        lambda s: social.choose_visual(s, body.id, body.choice, now, body.sha) or {"ok": True}
    )


@router.post("/social/expert", **_SOCIAL_POST)
async def social_expert(
    request: Request,
    body: _SocialExpert,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Add one expert-post slot on a day."""
    if (refused := await _admin_only(request, user, "add a social post")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(lambda s: {"id": social.add_expert(s, body.date, now)})


@router.post("/social/new", **_SOCIAL_POST)
async def social_new(
    request: Request,
    body: social.NewPostIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Reid's own post (2026-12-04): a planned slot the week's planning keeps as it is. The
    answer is the new slot as ``/social/slot`` gives it."""
    if (refused := await _admin_only(request, user, "add a social post")) is not None:
        return refused
    now = social.utcnow()
    added = await _social_mutate(lambda s: {"id": social.add_post(s, body, now)})
    if isinstance(added, JSONResponse):
        return added
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    try:
        return await asyncio.to_thread(social.slot_detail, state, added["id"])
    except social.SocialError as exc:
        return _not_found(exc.message)


class _SocialDraftRequest(social.RequestOptions, _SocialId):
    topic: social.OptionalTopic = ""
    pictures: bool = False
    again: bool = False
    """Try again: the last ended request once more, as it was asked (2026-12-22)."""

    @model_validator(mode="after")
    def _again_stands_alone(self) -> Self:
        if self.again and (more := self.model_fields_set - {"id", "again"}):
            raise ValueError(
                f"again repeats the last request as it was; leave out {', '.join(sorted(more))}"
            )
        return self


@router.post("/social/draft-request", **_SOCIAL_POST)
async def social_draft_request(
    request: Request,
    body: _SocialDraftRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Draft it for me on a planned post of any kind, or Try again (2026-12-04); the slot as
    ``/social/slot`` gives it. 409 while one is active, on a closed post, on Reid's own text, or
    at the cap; 422 for an own post with no topic or idea, for either on a video or tool post, and
    for a pasted picture that is gone or used. With ``again`` the last ended request is queued once
    more with all it asked for; 409 when there is none."""
    if (refused := await _admin_only(request, user, "ask for a social draft")) is not None:
        return refused
    now = social.utcnow()
    queued = await _social_mutate(
        lambda s: (
            (
                social.queue_again(s, body.id, now)
                if body.again
                else social.queue_request(s, body.id, body.topic, body.pictures, now, body)
            )
            or {}
        )
    )
    if isinstance(queued, JSONResponse):
        return queued
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    try:
        return await asyncio.to_thread(social.slot_detail, state, body.id)
    except social.SocialError as exc:
        return _not_found(exc.message)


@router.post("/social/draft-request/cancel", **_SOCIAL_POST)
async def social_draft_request_cancel(
    request: Request,
    body: _SocialId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Cancel a draft request the box has not picked up yet (409 once it has)."""
    if (refused := await _admin_only(request, user, "cancel a social draft")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(lambda s: social.cancel_request(s, body.id, now) or {"ok": True})


class _SocialTake(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _SocialRequestsTake(_SocialTake):
    checks: bool = False
    """The box knows checks (2026-12-22); without it a queued check is never named to it."""


@router.post("/social/requests/take", **_SOCIAL_POST)
async def social_requests_take(
    request: Request,
    body: _SocialRequestsTake,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The box's request timer: the oldest queued draft request, handed over once with its
    run token, then with ``checks`` the oldest queued check, or ``{}`` (``take-request``)."""
    if (refused := await _admin_only(request, user, "take a social draft request")) is not None:
        return refused
    if admin_cards.all_off("social"):
        return {}
    now = social.utcnow()
    return await _social_mutate(
        lambda s: social.take_request(s, now) or (social.take_check(s, now) if body.checks else {})
    )


async def _social_long_poll(request: Request, inbox: Any, takeable: Any) -> dict[str, bool]:
    """Hold *request* until *takeable* says a job of *inbox* can be taken, 25 seconds at most.

    It takes nothing, marks the worker live, holds no lock and no thread while it waits, and ends
    on a closed client or a shutting-down server. With the Social card off it still waits, then
    answers false."""

    async def _halted() -> bool:
        from omnigent.server.shutdown_state import server_shutting_down

        return await request.is_disconnected() or server_shutting_down()

    inbox.touch_live(social.utcnow())
    ready = await social_comments.wait_for_job(
        inbox,
        takeable=takeable,
        timeout=social_comments.WAIT_SECONDS,
        stop=_halted,
        enabled=not admin_cards.all_off("social"),
        clock=social.utcnow,
    )
    inbox.touch_live(social.utcnow())
    return {"ready": ready}


@router.post("/social/requests/wait", **_SOCIAL_POST)
async def social_requests_wait(
    request: Request,
    body: _SocialRequestsTake,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The drafter's long poll (``wait-request``, 2026-12-22): ``{"ready": true}`` as soon as a
    draft request, or with ``checks`` a check, can be taken; false after at most 25 seconds."""
    if (refused := await _admin_only(request, user, "wait for a draft request")) is not None:
        return refused
    return await _social_long_poll(
        request,
        social.store(),
        lambda state, now: social.takeable(state, now, checks=body.checks),
    )


class _SocialRefRead(_SocialId):
    run: str = Field(min_length=1, max_length=64)
    ref: str = Field(pattern=social_refs.REF_ID)


@router.post("/social/requests/ref", **_SOCIAL_POST)
async def social_requests_ref(
    request: Request,
    body: _SocialRefRead,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """One pasted picture as base64 JPEG, only for the live claim of the request that owns it
    (``ref-picture``, 2026-12-22); 409 for a stale or foreign run."""
    if (refused := await _admin_only(request, user, "read a pasted picture")) is not None:
        return refused
    try:
        data = await asyncio.to_thread(
            social.store().read_ref, body.id, body.run, body.ref, now=social.utcnow()
        )
    except (social.SocialError, social_made.MadeError) as exc:
        return _social_refusal(exc)
    except OSError as exc:
        return _error(500, ErrorCode.INTERNAL_ERROR, f"could not read the social state ({exc}).")
    return {"data": base64.b64encode(data).decode("ascii")}


def _social_refusal(exc: social.SocialError | social_made.MadeError) -> JSONResponse:
    code = {
        400: ErrorCode.INVALID_INPUT,
        404: ErrorCode.NOT_FOUND,
        409: ErrorCode.CONFLICT,
        422: ErrorCode.INVALID_INPUT,
    }.get(exc.status, ErrorCode.INTERNAL_ERROR)
    return _error(exc.status, code, exc.message)


@router.post("/social/check", **_SOCIAL_POST)
async def social_check(
    request: Request,
    body: _SocialId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Queue a check of a planned post's saved text (2026-12-22); the slot as ``/social/slot``
    gives it. 409 on a closed post, with no text, while one is active, or at the cap."""
    if (refused := await _admin_only(request, user, "check a social post")) is not None:
        return refused
    now = social.utcnow()
    queued = await _social_mutate(lambda s: social.queue_check(s, body.id, now) or {})
    if isinstance(queued, JSONResponse):
        return queued
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    try:
        return await asyncio.to_thread(social.slot_detail, state, body.id)
    except social.SocialError as exc:
        return _not_found(exc.message)


@router.post("/social/requests/check-done", **_SOCIAL_POST)
async def social_requests_check_done(
    request: Request,
    body: social.CheckDoneIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """What a claimed check found (``put-check``, 2026-12-22); 409 for a stale run. A check that
    failed ends with ``/social/requests/done``. The post's text is never changed."""
    if (refused := await _admin_only(request, user, "finish a social check")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(lambda s: social.finish_check(s, body, now) or {"ok": True})


@router.post("/social/requests/done", **_SOCIAL_POST)
async def social_requests_done(
    request: Request,
    body: social.RequestDoneIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The box's word that a claimed request ended (``finish-request``); 409 for a stale run."""
    if (refused := await _admin_only(request, user, "finish a social draft request")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(lambda s: social.finish_request(s, body, now) or {"ok": True})


@router.post("/social/dbx", **_SOCIAL_POST)
async def social_dbx(
    request: Request,
    body: _SocialId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """DBX Tracker (2026-12-05): queue a matching, aired post's video for the Databricks MVP
    Content Tracker. 422 not a match; 409 not aired yet, or already queued or done."""
    if (refused := await _admin_only(request, user, "send a post to the DBX Tracker")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(lambda s: social.queue_dbx(s, body.id, now) or {"ok": True})


@router.post("/social/dbx/take", **_SOCIAL_POST)
async def social_dbx_take(
    request: Request,
    body: _SocialTake,  # noqa: ARG001 (the empty body is still checked: extra keys are 422)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The box's tracker worker: the oldest queued submit, handed over once with its run token,
    or ``{}`` (the relay's ``dbx-take``)."""
    if (refused := await _admin_only(request, user, "take a DBX Tracker submit")) is not None:
        return refused
    if admin_cards.all_off("social"):
        return {}
    now = social.utcnow()
    return await _social_mutate(lambda s: social.take_dbx(s, now))


@router.post("/social/dbx/done", **_SOCIAL_POST)
async def social_dbx_done(
    request: Request,
    body: social.DbxDoneIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The box's word that a claimed submit ended (``dbx-finish``); 409 for a stale run."""
    if (refused := await _admin_only(request, user, "finish a DBX Tracker submit")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(lambda s: social.finish_dbx(s, body, now) or {"ok": True})


@router.post("/social/dbx/known", **_SOCIAL_POST)
async def social_dbx_known(
    request: Request,
    body: social.DbxKnownIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Video ids already in the tracker (``dbx-known``): each marked done; idempotent."""
    if (refused := await _admin_only(request, user, "record DBX Tracker videos")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(
        lambda s: {"ok": True, "marked": social.mark_dbx_known(s, body.ids, now)}
    )


# ── Shorts review (2026-12-19, Admin Center Social tab; shorts_review.py) ──────────────────────
#
# Server side only for now: the page comes later. Box routes (packet, media, take, finish,
# status) are admin only like the DBX queue; decide, publish and fix also need a browser click,
# so an agent holding a token cannot approve or publish.


async def _shorts_run(call: Callable[[], Any]) -> Any:
    """Run a store call off the event loop; refusals and a failed save become answers."""
    try:
        return await asyncio.to_thread(call)
    except shorts_review.ShortsError as exc:
        extra = {"state": exc.state} if exc.state is not None else {}
        code = {404: ErrorCode.NOT_FOUND, 409: ErrorCode.CONFLICT}.get(
            exc.status, ErrorCode.INVALID_INPUT if exc.status < 500 else ErrorCode.INTERNAL_ERROR
        )
        return _error(exc.status, code, exc.message, **extra)
    except OSError as exc:
        _logger.warning("shorts review state not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the Shorts review state ({exc}); check /data is writable and retry.",
        )


def _shorts_off() -> JSONResponse:
    return _error(
        404,
        ErrorCode.NOT_FOUND,
        "Shorts review is not turned on here; list shorts_review in AE_PRIVATE_CARDS.",
    )


class _ShortsTake(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _ShortsStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video: str = Field(pattern=shorts_review.VIDEO_ID)
    text: str = Field(min_length=1, max_length=shorts_review.MAX_STATUS)


class _ShortsDecide(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rev: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]  # true is not a rev
    set: dict[str, Any] = Field(min_length=1, max_length=2)


class _ShortsPublish(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rev: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]  # true is not a rev
    date: date_type | None = None
    retry: list[Annotated[str, Field(pattern=shorts_review.CLIP_ID)]] = Field(
        default_factory=list, max_length=shorts_review.MAX_CLIPS
    )


class _ShortsFix(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rev: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]  # true is not a rev
    fix: shorts_review.FixSpec


@router.get("/shorts-review", response_model=None)
async def shorts_review_list(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Streams with an open review and closed ones from the last 14 days."""
    if (refused := await _admin_only(request, user, "see the Shorts review")) is not None:
        return refused
    if not shorts_review.enabled():
        return admin_cards.off_answer(shorts_review.CARD_ID)
    return await _shorts_run(shorts_review.list_streams)


@router.get("/shorts-review/{video}", response_model=None)
async def shorts_review_detail(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    video: Annotated[str, Path(pattern=shorts_review.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """One stream: the packet, the decisions, the job history and the ``rev`` a save quotes."""
    if (refused := await _admin_only(request, user, "see the Shorts review")) is not None:
        return refused
    if not shorts_review.enabled():
        return admin_cards.off_answer(shorts_review.CARD_ID)
    return await _shorts_run(lambda: shorts_review.detail(video))


@router.get("/shorts-review/{video}/part/{part}", response_model=None)
async def shorts_review_detail_part(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    video: Annotated[str, Path(pattern=shorts_review.VIDEO_ID)],
    part: Annotated[int, Path(ge=0, le=100)],
) -> dict[str, Any] | JSONResponse:
    """The same answer as ``/shorts-review/{video}`` in base64 parts of at most 24,000
    characters, for the Admin Center, whose bridge refuses an answer over its cap."""
    if (refused := await _admin_only(request, user, "see the Shorts review")) is not None:
        return refused
    if not shorts_review.enabled():
        return admin_cards.off_answer(shorts_review.CARD_ID)
    return await _shorts_run(lambda: shorts_review.detail_part(video, part))


@router.get("/shorts-review/{video}/media/{cid}/{kind}/{part}", response_model=None)
async def shorts_review_media(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    video: Annotated[str, Path(pattern=shorts_review.VIDEO_ID)],
    cid: Annotated[str, Path(pattern=shorts_review.CLIP_ID)],
    kind: Literal["preview", "stills"],
    part: Annotated[int, Path(ge=0, le=2000)],
) -> dict[str, Any] | JSONResponse:
    """One base64 piece (at most 24,000 characters, the bridge's cap) of a clip's preview or
    stills, as ``/social/visual/{slot}/{part}`` serves a picture."""
    if (refused := await _admin_only(request, user, "see a Shorts preview")) is not None:
        return refused
    if not shorts_review.enabled():
        return admin_cards.off_answer(shorts_review.CARD_ID)
    return await _shorts_run(lambda: shorts_review.media_part(video, cid, kind, part))


@router.post("/shorts-review/packet", **_SOCIAL_POST)
async def shorts_review_packet(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The box's review packet for one stream (``shorts_relay put-packet``); re-sending keeps
    every decision. The answer lists the media still needed."""
    if (refused := await _admin_only(request, user, "send a Shorts review packet")) is not None:
        return refused
    if not shorts_review.enabled():
        return _shorts_off()
    raw = await request.body()
    return await _shorts_run(lambda: shorts_review.put_packet(raw))


@router.post("/shorts-review/media", **_SOCIAL_POST)
async def shorts_review_media_put(
    request: Request,
    body: shorts_review.MediaIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """One base64 part of a clip's preview or stills; the last part checks the sha256."""
    if (refused := await _admin_only(request, user, "send Shorts review media")) is not None:
        return refused
    if not shorts_review.enabled():
        return _shorts_off()
    return await _shorts_run(lambda: shorts_review.put_media(body))


@router.post("/shorts-review/take", **_SOCIAL_POST)
async def shorts_review_take(
    request: Request,
    body: _ShortsTake,  # noqa: ARG001 (the empty body is still checked: extra keys are 422)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The box's next job, handed over once with its run token, or ``{}`` (``take``)."""
    if (refused := await _admin_only(request, user, "take a Shorts review job")) is not None:
        return refused
    if not shorts_review.enabled():
        return {}
    return await _shorts_run(shorts_review.take)


@router.post("/shorts-review/finish", **_SOCIAL_POST)
async def shorts_review_finish(
    request: Request,
    body: shorts_review.FinishIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The box's word that a taken job ended; 409 for a stale run."""
    if (refused := await _admin_only(request, user, "finish a Shorts review job")) is not None:
        return refused
    if not shorts_review.enabled():
        return _shorts_off()
    return await _shorts_run(lambda: shorts_review.finish(body))


@router.post("/shorts-review/status", **_SOCIAL_POST)
async def shorts_review_status(
    request: Request,
    body: _ShortsStatus,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """A later note on a stream (the archive result, a failure note)."""
    if (refused := await _admin_only(request, user, "note on a Shorts review")) is not None:
        return refused
    if not shorts_review.enabled():
        return _shorts_off()
    return await _shorts_run(lambda: shorts_review.set_note(body.video, body.text))


_SHORTS_CLICK = {
    "response_model": None,
    "dependencies": [Depends(require_json_content_type), Depends(require_trusted_origin)],
}


@router.post("/shorts-review/{video}/decide", **_SHORTS_CLICK)
async def shorts_review_decide(
    request: Request,
    body: _ShortsDecide,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=shorts_review.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """One save of the decisions, as the Admin Center's owner (``by`` is ``reid``). Browser
    click only: an agent holding a token cannot approve. 409 with the current state when
    ``rev`` is stale."""
    if (refused := await _admin_only(request, user, "save a Shorts review decision")) is not None:
        return refused
    if not shorts_review.enabled():
        return _shorts_off()
    return await _shorts_run(lambda: shorts_review.decide(video, body.rev, body.set, "reid"))


@router.post("/shorts-review/{video}/publish", **_SHORTS_CLICK)
async def shorts_review_publish(
    request: Request,
    body: _ShortsPublish,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=shorts_review.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """Check the watcher's rules, then queue one publish job. Browser click only."""
    if (refused := await _admin_only(request, user, "publish Shorts")) is not None:
        return refused
    if not shorts_review.enabled():
        return _shorts_off()
    return await _shorts_run(
        lambda: shorts_review.publish(video, body.rev, body.date, body.retry, "reid")
    )


@router.post("/shorts-review/{video}/fix", **_SHORTS_CLICK)
async def shorts_review_fix(
    request: Request,
    body: _ShortsFix,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=shorts_review.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """Queue a fix job (row, swap or banner); at most three per clip per stream. Browser
    click only."""
    if (refused := await _admin_only(request, user, "fix a Short")) is not None:
        return refused
    if not shorts_review.enabled():
        return _shorts_off()
    return await _shorts_run(lambda: shorts_review.fix(video, body.rev, body.fix, "reid"))


# ── Videos and blog post approval (2026-12-31, videos.py) ──────────────────────────────────────
#
# Box routes (packet, picture, take, finish) are admin only like the Shorts ones; the answer also
# needs a browser click, so an agent holding a token cannot publish or skip a post.


async def _videos_run(call: Callable[[], Any]) -> Any:
    """Run a store call off the event loop; refusals and a failed save become answers."""
    try:
        return await asyncio.to_thread(call)
    except videos.VideosError as exc:
        code = {404: ErrorCode.NOT_FOUND, 409: ErrorCode.CONFLICT}.get(
            exc.status, ErrorCode.INVALID_INPUT if exc.status < 500 else ErrorCode.INTERNAL_ERROR
        )
        content: dict[str, Any] = {"error": {"code": code, "message": exc.message}}
        if exc.state is not None:
            content["state"] = exc.state  # top level, as the streams site sends it
        return JSONResponse(status_code=exc.status, content=content)
    except OSError as exc:
        _logger.warning("videos state not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the Videos state ({exc}); check /data is writable and retry.",
        )


def _videos_off() -> JSONResponse:
    return _error(
        404, ErrorCode.NOT_FOUND, "Videos is not turned on here; list videos in AE_PRIVATE_CARDS."
    )


# Video checks (2026-12-31, video_checks.py). Registered before /videos/{slug}, so "checks" is
# never read as a post. Ticks and the HC blog request need a browser click.


@router.get("/videos/checks", response_model=None)
async def video_checks_list(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Coming and recent videos with their squares, under the extension bridge's size cap."""
    if (refused := await _admin_only(request, user, "see the video checks")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    return await _videos_run(video_checks.list_checks)


@router.get("/videos/checks/older", response_model=None)
async def video_checks_older(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    channel: Literal["ae", "hc"] | None = None,
) -> dict[str, Any] | JSONResponse:
    """The older videos that miss something."""
    if (refused := await _admin_only(request, user, "see the video checks")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    return await _videos_run(lambda: video_checks.list_older(page, channel))


@router.get("/videos/checks/jobs", response_model=None)
async def video_checks_jobs(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Every job behind the videos."""
    if (refused := await _admin_only(request, user, "see the video jobs")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    return await _videos_run(lambda: video_checks.list_jobs(reminders.job_rows()))


@router.get("/videos/checks/{video}", response_model=None)
async def video_checks_detail(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """One video's checks, ticks and blog state."""
    if (refused := await _admin_only(request, user, "see a video's checks")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    return await _videos_run(lambda: video_checks.detail(video))


@router.get("/videos/checks/{video}/thumb/{part}", response_model=None)
async def video_checks_thumb(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
    part: Annotated[int, Path(ge=0, le=1000)],
) -> dict[str, Any] | JSONResponse:
    """One base64 part of a thumbnail."""
    if (refused := await _admin_only(request, user, "see a video's thumbnail")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    return await _videos_run(lambda: video_checks.picture_part(video, part))


@router.post("/videos/checks/packet", **_SOCIAL_POST)
async def video_checks_packet(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The box's read (``video_checks_relay put``); ticks are kept."""
    if (refused := await _admin_only(request, user, "send the video checks")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    raw = await _capped_body(request, video_checks.MAX_PACKET_BYTES)
    if raw is None:
        return _error(413, ErrorCode.INVALID_INPUT, "The video checks packet is over 256 KB.")
    return await _videos_run(lambda: video_checks.put_packet(raw))


@router.post("/videos/checks/picture", **_SOCIAL_POST)
async def video_checks_picture_put(
    request: Request,
    body: video_checks.PictureIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """One part of a thumbnail the packet asked for."""
    if (refused := await _admin_only(request, user, "send a video's thumbnail")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: video_checks.put_picture(body))


@router.post("/videos/checks/blog/take", **_SOCIAL_POST)
async def video_checks_take(
    request: Request,
    body: _ShortsTake,  # noqa: ARG001 (an empty body, so a stray field is refused)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The next HC blog draft for the box to start, ``{}`` when none."""
    if (refused := await _admin_only(request, user, "take a blog request")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(video_checks.take)


@router.post("/videos/checks/blog/finish", **_SOCIAL_POST)
async def video_checks_finish(
    request: Request,
    body: video_checks.FinishIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """How a taken blog request ended, or which run is working on it. 409 for a stale run."""
    if (refused := await _admin_only(request, user, "finish a blog request")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: video_checks.finish(body))


@router.post("/videos/checks/{video}/tick", **_SHORTS_CLICK)
async def video_checks_tick(
    request: Request,
    body: video_checks.TickIn,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """Reid's own tick for one Studio step. Browser click only."""
    if (refused := await _admin_only(request, user, "tick a Studio step")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: video_checks.tick(video, body))


@router.post("/videos/checks/{video}/blog", **_SHORTS_CLICK)
async def video_checks_blog(
    request: Request,
    body: _ShortsTake,  # noqa: ARG001 (an empty body)
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """Put an HC video on the AE blog (queue its draft). Browser click only."""
    if (refused := await _admin_only(request, user, "put a video on the blog")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: video_checks.ask_blog(video))


# Drafts of chapters, captions and the first comment (2026-12-31, video_drafts.py). Registered
# before /videos/{slug} like the checks. An answer and its undo need a browser click.


@router.post("/videos/drafts/packet", **_SOCIAL_POST)
async def video_drafts_packet(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The box's drafts (``video_drafts_relay put``)."""
    if (refused := await _admin_only(request, user, "send the video drafts")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    raw = await _capped_body(request, video_drafts.MAX_PACKET_BYTES)
    if raw is None:
        return _error(413, ErrorCode.INVALID_INPUT, "The video drafts packet is over 256 KB.")
    return await _videos_run(lambda: video_drafts.put_packet(raw))


@router.post("/videos/drafts/take", **_SOCIAL_POST)
async def video_drafts_take(
    request: Request,
    body: _ShortsTake,  # noqa: ARG001 (an empty body, so a stray field is refused)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The next answered draft for the box to publish, ``{}`` when none."""
    if (refused := await _admin_only(request, user, "take a video draft")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(video_drafts.take)


@router.post("/videos/drafts/finish", **_SOCIAL_POST)
async def video_drafts_finish(
    request: Request,
    body: video_drafts.FinishIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """How a taken draft ended. 409 for a stale run."""
    if (refused := await _admin_only(request, user, "finish a video draft")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: video_drafts.finish(body))


@router.post("/videos/checks/{video}/drafts/{part}", **_SHORTS_CLICK)
async def video_drafts_answer(
    request: Request,
    body: video_drafts.AnswerIn,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
    part: Literal["chapters", "captions", "comment"],
) -> dict[str, Any] | JSONResponse:
    """Publish or skip one draft. Browser click only."""
    if (refused := await _admin_only(request, user, "answer a video draft")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: video_drafts.answer(video, part, body))


@router.post("/videos/checks/{video}/drafts/{part}/undo", **_SHORTS_CLICK)
async def video_drafts_undo(
    request: Request,
    body: video_drafts.UndoIn,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
    part: Literal["chapters", "captions", "comment"],
) -> dict[str, Any] | JSONResponse:
    """Take a skip back. Browser click only."""
    if (refused := await _admin_only(request, user, "take back a skipped draft")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: video_drafts.undo(video, part, body))


# A stream's YouTube details and the channel report (2026-12-31, stream_details.py). Also before
# /videos/{slug}. The presses need a browser click. The stream list is read before the store is.


@router.get("/videos/streams", response_model=None)
async def stream_details_list(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    ids: Annotated[str, Query(max_length=300)] = "",
) -> dict[str, Any] | JSONResponse:
    """``{video: {state, needs}}`` for the stream list's rows."""
    if (refused := await _admin_only(request, user, "see the stream details")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    known = await stream_details.streams(stale=True)
    return await _videos_run(lambda: stream_details.summary(ids, known))


@router.get("/videos/streams/{video}", response_model=None)
async def stream_details_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """One stream's draft and state."""
    if (refused := await _admin_only(request, user, "see a stream's details")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    known = await stream_details.streams(stale=True)
    return await _videos_run(lambda: stream_details.view(video, known))


@router.post("/videos/streams/take", **_SOCIAL_POST)
async def stream_details_take(
    request: Request,
    body: _ShortsTake,  # noqa: ARG001 (an empty body, so a stray field is refused)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The next job for the box, ``{}`` when none."""
    if (refused := await _admin_only(request, user, "take a stream job")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    known = await stream_details.streams()
    return await _videos_run(lambda: stream_details.take(known))


@router.post("/videos/streams/finish", **_SOCIAL_POST)
async def stream_details_finish(
    request: Request,
    body: stream_details.FinishIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """How a taken job ended. 409 for a stale run."""
    if (refused := await _admin_only(request, user, "finish a stream job")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: stream_details.finish(body))


@router.post("/videos/streams/{video}/draft", **_SHORTS_CLICK)
async def stream_details_draft(
    request: Request,
    body: stream_details.RevIn,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """Browser click only."""
    if (refused := await _admin_only(request, user, "ask for a stream draft")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    known = await stream_details.streams()
    return await _videos_run(lambda: stream_details.ask_draft(video, known, body))


@router.post("/videos/streams/{video}/publish", **_SHORTS_CLICK)
async def stream_details_publish(
    request: Request,
    body: stream_details.PublishIn,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """Browser click only."""
    if (
        refused := await _admin_only(request, user, "put a stream's details on YouTube")
    ) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    known = await stream_details.streams()
    return await _videos_run(lambda: stream_details.publish(video, known, body))


@router.post("/videos/streams/{video}/dismiss", **_SHORTS_CLICK)
async def stream_details_dismiss(
    request: Request,
    body: stream_details.RevIn,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """Browser click only."""
    if (refused := await _admin_only(request, user, "dismiss a stream draft")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    known = await stream_details.streams()
    return await _videos_run(lambda: stream_details.dismiss(video, known, body))


@router.post("/videos/streams/{video}/reopen", **_SHORTS_CLICK)
async def stream_details_reopen(
    request: Request,
    body: stream_details.RevIn,
    user: Annotated[str | None, Depends(require_browser_caller)],
    video: Annotated[str, Path(pattern=video_checks.VIDEO_ID)],
) -> dict[str, Any] | JSONResponse:
    """Browser click only."""
    if (refused := await _admin_only(request, user, "open a stream draft again")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    known = await stream_details.streams()
    return await _videos_run(lambda: stream_details.reopen(video, known, body))


@router.post("/videos/report", **_SOCIAL_POST)
async def channel_report_put(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The box's channel report (``stream_details_relay report``)."""
    if (refused := await _admin_only(request, user, "send the channel report")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    raw = await _capped_body(request, stream_details.MAX_REPORT_BYTES)
    if raw is None:
        return _error(413, ErrorCode.INVALID_INPUT, "The channel report is over 256 KB.")
    return await _videos_run(lambda: stream_details.put_report(raw))


@router.get("/videos/report", response_model=None)
async def channel_report_get(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    date: Annotated[str | None, Query(max_length=10)] = None,
    part: Annotated[int, Query(ge=1, le=100)] = 1,
) -> dict[str, Any] | JSONResponse:
    """One report and the dates there are; a long text comes in parts."""
    if (refused := await _admin_only(request, user, "see the channel report")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    return await _videos_run(lambda: stream_details.report(date, part))


@router.get("/videos", response_model=None)
async def videos_list(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The rows, waiting first, under the extension bridge's size cap."""
    if (refused := await _admin_only(request, user, "see the videos")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    return await _videos_run(videos.list_videos)


@router.get("/videos/{slug}", response_model=None)
async def videos_detail(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    slug: Annotated[str, Path(pattern=videos.SLUG)],
) -> dict[str, Any] | JSONResponse:
    """One row in full."""
    if (refused := await _admin_only(request, user, "see a video")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    return await _videos_run(lambda: videos.detail(slug))


@router.get("/videos/{slug}/picture/{kind}/{part}", response_model=None)
async def videos_picture(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    slug: Annotated[str, Path(pattern=videos.SLUG)],
    kind: Literal["thumb", "wide", "phone"],
    part: Annotated[int, Path(ge=0, le=1000)],
) -> dict[str, Any] | JSONResponse:
    """One base64 part of a picture, at most 24,000 characters."""
    if (refused := await _admin_only(request, user, "see a video's picture")) is not None:
        return refused
    if not videos.enabled():
        return admin_cards.off_answer(videos.CARD_ID)
    return await _videos_run(lambda: videos.picture_part(slug, kind, part))


@router.post("/videos/packet", **_SOCIAL_POST)
async def videos_packet(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The box's rows (``videos_relay put``); answers are kept. Lists the pictures needed."""
    if (refused := await _admin_only(request, user, "send the videos")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    raw = await _capped_body(request, videos.MAX_PACKET_BYTES)
    if raw is None:
        return _error(413, ErrorCode.INVALID_INPUT, "The videos packet is over 256 KB.")
    return await _videos_run(lambda: videos.put_packet(raw))


@router.post("/videos/picture", **_SOCIAL_POST)
async def videos_picture_put(
    request: Request,
    body: videos.PictureIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """One part of a picture the packet asked for."""
    if (refused := await _admin_only(request, user, "send a video's picture")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: videos.put_picture(body))


@router.post("/videos/take", **_SOCIAL_POST)
async def videos_take(
    request: Request,
    body: _ShortsTake,  # noqa: ARG001 (an empty body, so a stray field is refused)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The next answer for the box to publish or skip, ``{}`` when none."""
    if (refused := await _admin_only(request, user, "take a video answer")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(videos.take)


@router.post("/videos/finish", **_SOCIAL_POST)
async def videos_finish(
    request: Request,
    body: videos.FinishIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """How a taken answer ended, or which run is working on it. 409 for a stale run."""
    if (refused := await _admin_only(request, user, "finish a video answer")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    return await _videos_run(lambda: videos.finish(body))


@router.post("/videos/{slug}/answer", **_SHORTS_CLICK)
async def videos_answer(
    request: Request,
    body: videos.AnswerIn,
    user: Annotated[str | None, Depends(require_browser_caller)],
    slug: Annotated[str, Path(pattern=videos.SLUG)],
) -> dict[str, Any] | JSONResponse:
    """Publish or skip one post, as the Admin Center's owner. Browser click only; the first
    answer wins and a second or stale one is 409 with the current row."""
    if (refused := await _admin_only(request, user, "answer a blog post")) is not None:
        return refused
    if not videos.enabled():
        return _videos_off()
    result = await _videos_run(lambda: videos.answer(slug, body, "reid", "Reid"))
    return result if isinstance(result, JSONResponse) else {"video": result}


# ── YouTube comments inbox (2026-12-09, Social full view Comments tab; social_comments.py) ───


async def _comments_mutate(change: Any) -> dict[str, Any] | JSONResponse:
    """Run *change* on the comments inbox; refusals and a file that will not save as answers."""
    try:
        return await asyncio.to_thread(social_comments.store().mutate, change)
    except social_comments.CommentsError as exc:
        code = {404: ErrorCode.NOT_FOUND, 409: ErrorCode.CONFLICT}.get(
            exc.status, ErrorCode.INVALID_INPUT
        )
        return _error(exc.status, code, exc.message)
    except OSError as exc:
        _logger.warning("comments inbox not saved: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not save the comments inbox ({exc}); check that /data is writable and retry.",
        )


def _social_zone() -> ZoneInfo | None:
    """The Social card's time zone, for this month's tally; None (UTC) when it cannot be read."""
    try:
        return ZoneInfo(social.store().read().rules.tz)
    except (OSError, ValueError, KeyError):
        return None


class _CommentId(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=social_comments.COMMENT_ID)


class _CommentSend(_CommentId):
    text: str = Field(min_length=1, max_length=social_comments.MAX_DRAFT + 200)
    close: bool = False


class _CommentSendMany(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[Any] = Field(min_length=1, max_length=social_comments.MAX_BATCH)
    """``{"id", "text"}`` each; one that is malformed is refused alone, never the whole call."""


class _CommentCancelMany(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[Any] = Field(min_length=1, max_length=social_comments.MAX_BATCH)


@router.get("/social/comments", response_model=None)
async def social_comments_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    after: Annotated[str | None, Query(max_length=400)] = None,
) -> dict[str, Any] | JSONResponse:
    """The Comments tab: open and queued YouTube comments (questions first, then oldest),
    counts by kind, each channel's last check and this month's replied and skipped. Over the
    bridge cap the answer holds whole rows and ``next``; ``?after=<next>`` is the next page."""
    if (refused := await _admin_only(request, user, "see the YouTube comments")) is not None:
        return refused
    if admin_cards.all_off("social"):
        return admin_cards.off_answer("social")
    try:
        state = await asyncio.to_thread(social_comments.store().read)
    except OSError as exc:
        _logger.warning("comments inbox not read: %s", exc)
        return _error(
            500,
            ErrorCode.INTERNAL_ERROR,
            f"could not read the comments inbox ({exc}); fix or remove the file and retry.",
        )
    zone = await asyncio.to_thread(_social_zone)
    now = social.utcnow()
    try:
        return social_comments.view(
            state, now, zone, after=after, live=social_comments.store().is_live(now)
        )
    except social_comments.CommentsError as exc:
        return _error(exc.status, ErrorCode.INVALID_INPUT, exc.message)


@router.post("/social/comments/send", **_SOCIAL_POST)
async def social_comments_send(
    request: Request,
    body: _CommentSend,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Queue Reid's reply for the worker to post; a generic comment always closes its thread.
    409 when the comment is not open (already queued, sending, done or skipped)."""
    if (refused := await _admin_only(request, user, "reply to a YouTube comment")) is not None:
        return refused
    now = social.utcnow()
    return await _comments_mutate(
        lambda s: {
            "ok": True,
            "hold_until": social_comments.iso(
                social_comments.queue_send(s, body.id, body.text, body.close, now)
            ),
        }
    )


@router.post("/social/comments/send-many", **_SOCIAL_POST)
async def social_comments_send_many(
    request: Request,
    body: _CommentSendMany,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Quick thanks: queue up to 100 ticked replies, each checked on its own (it must still be
    quick); one bad item never stops the rest. The accepted ones share one undo window."""
    if (refused := await _admin_only(request, user, "reply to YouTube comments")) is not None:
        return refused
    now = social.utcnow()
    return await _comments_mutate(lambda s: social_comments.send_many(s, body.items, now))


@router.post("/social/comments/cancel-many", **_SOCIAL_POST)
async def social_comments_cancel_many(
    request: Request,
    body: _CommentCancelMany,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Undo for Quick thanks: take back up to 100 queued replies the worker has not taken."""
    if (refused := await _admin_only(request, user, "cancel YouTube replies")) is not None:
        return refused
    return await _comments_mutate(lambda s: social_comments.cancel_many(s, body.ids))


@router.post("/social/comments/cancel", **_SOCIAL_POST)
async def social_comments_cancel(
    request: Request,
    body: _CommentId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Cancel send: take back a queued reply the worker has not taken yet; the answer carries
    its text for the reply box. 409 when the worker already took it (it may be posting)."""
    if (refused := await _admin_only(request, user, "cancel a YouTube reply")) is not None:
        return refused
    return await _comments_mutate(lambda s: social_comments.cancel_send(s, body.id))


@router.post("/social/comments/skip", **_SOCIAL_POST)
async def social_comments_skip(
    request: Request,
    body: _CommentId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Skip a comment: done with no reply, counted in this month's skipped."""
    if (refused := await _admin_only(request, user, "skip a YouTube comment")) is not None:
        return refused
    now = social.utcnow()
    return await _comments_mutate(lambda s: social_comments.skip(s, body.id, now) or {"ok": True})


@router.post("/social/comments/redraft", **_SOCIAL_POST)
async def social_comments_redraft(
    request: Request,
    body: _CommentId,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """New suggestion: queue a redraft that avoids the draft or options shown now."""
    if (refused := await _admin_only(request, user, "redraft a YouTube reply")) is not None:
        return refused
    now = social.utcnow()
    return await _comments_mutate(
        lambda s: social_comments.queue_redraft(s, body.id, now) or {"ok": True}
    )


@router.post("/social/comments/sync", **_SOCIAL_POST)
async def social_comments_sync(
    request: Request,
    body: social_comments.SyncIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """One chunk of the box worker's read of one channel (``yt-sync``): upserted items, the ids
    answered in Studio, replies found posted, and the check time (final chunk only). Bodies up
    to the 200 KB the worker sends pass every layer (measured 2026-12-09: no limit up to 16 MB
    through tailscale serve and uvicorn)."""
    if (refused := await _admin_only(request, user, "sync YouTube comments")) is not None:
        return refused
    now = social.utcnow()
    return await _comments_mutate(lambda s: social_comments.sync(s, body, now))


@router.post("/social/comments/take", **_SOCIAL_POST)
async def social_comments_take(
    request: Request,
    body: _SocialTake,  # noqa: ARG001 (the empty body is still checked: extra keys are 422)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The worker's next send or redraft job with its run token, or ``{}`` (``yt-take``)."""
    if (refused := await _admin_only(request, user, "take a YouTube comment job")) is not None:
        return refused
    now = social.utcnow()
    social_comments.store().touch_live(now)
    if admin_cards.all_off("social"):
        return {}
    return await _comments_mutate(lambda s: social_comments.take(s, now))


@router.post("/social/comments/wait", **_SOCIAL_POST)
async def social_comments_wait(
    request: Request,
    body: _SocialTake,  # noqa: ARG001 (the empty body is still checked: extra keys are 422)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The worker's long poll (``yt-wait``): ``{"ready": true}`` as soon as a job can be taken,
    else ``{"ready": false}`` after at most 25 seconds. It takes nothing and marks the worker
    live. It holds no lock and no thread while it waits, and ends on a closed client or a
    shutting-down server. With the Social card off it still waits, then answers false."""
    if (refused := await _admin_only(request, user, "wait for a YouTube comment job")) is not None:
        return refused
    return await _social_long_poll(request, social_comments.store(), social_comments.takeable)


@router.post("/social/comments/done", **_SOCIAL_POST)
async def social_comments_done(
    request: Request,
    body: social_comments.DoneIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The worker's word that a taken job ended (``yt-finish``); 409 for a stale run."""
    if (refused := await _admin_only(request, user, "finish a YouTube comment job")) is not None:
        return refused
    now = social.utcnow()
    return await _comments_mutate(lambda s: social_comments.finish(s, body, now) or {"ok": True})


@router.post("/social/comments/sent", **_SOCIAL_POST)
async def social_comments_sent(
    request: Request,
    body: _SocialTake,  # noqa: ARG001 (the empty body is still checked: extra keys are 422)
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The last generic lines Reid sent, newest first (``yt-sent``, the rotation input)."""
    if (refused := await _admin_only(request, user, "read the sent YouTube replies")) is not None:
        return refused
    try:
        state = await asyncio.to_thread(social_comments.store().read)
    except OSError as exc:
        return _error(500, ErrorCode.INTERNAL_ERROR, f"could not read the comments inbox ({exc}).")
    return social_comments.sent_lines(state)


class _PicturePart(BaseModel):
    """One base64 part of a picture on its way up (see ``UploadParts``)."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(pattern=social_made.UPLOAD_TOKEN.pattern)
    """The card's random id for this upload, the same on every part (see ``UploadParts``)."""
    part: int = Field(ge=0, lt=social_made.UPLOAD_MAX_PARTS)
    parts: int = Field(ge=1, le=social_made.UPLOAD_MAX_PARTS)
    data: str = Field(min_length=4, max_length=social_made.UPLOAD_PART_CHARS)

    @model_validator(mode="after")
    def _part_in_range(self) -> Self:
        if self.part >= self.parts:
            raise ValueError("part must be less than parts")
        return self


class _SocialPicturePart(_PicturePart, _SocialId):
    pass


@router.post("/social/ref-picture", **_SOCIAL_POST)
async def social_ref_picture(
    request: Request,
    body: _PicturePart,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """One base64 part of a picture pasted into an idea (2026-12-22), sent as the parts of
    ``/social/upload-picture`` are, for no post yet. The last part answers its ``ref``, which a
    draft request then names. No route serves it to a screen or a public page."""
    if (refused := await _admin_only(request, user, "add a picture to an idea")) is not None:
        return refused
    parts = social_refs.upload_parts()
    try:
        whole = parts.add(body.token, body.token, body.part, body.parts, body.data)
        if whole is None:
            return {"ok": True, "received": body.part + 1, "parts": body.parts}
        data = await asyncio.to_thread(social_made.ref_from_upload, whole)
        ref = await asyncio.to_thread(social.store().add_ref, data, now=social.utcnow())
    except social_made.MadeError as exc:
        return _social_refusal(exc)
    except OSError as exc:
        _logger.warning("pasted picture not kept: %s", exc)
        return _error(500, ErrorCode.INTERNAL_ERROR, f"could not keep the picture ({exc}).")
    parts.done(body.token, body.token)
    return {"ref": ref}


@router.post("/social/upload-picture", **_SOCIAL_POST)
async def social_upload_picture(
    request: Request,
    body: _SocialPicturePart,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """One base64 part of Reid's own picture for a post (2026-12-04), in order from part 0, at
    most 24,000 characters each so a request stays under the bridge's cap. The last part
    stores it (``social_made.py``) as the post's chosen picture, ``Your picture``."""
    if (refused := await _admin_only(request, user, "upload a Social post picture")) is not None:
        return refused
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    parts = social_made.upload_parts()
    try:
        social.picture_allowed(state, body.id)
        whole = parts.add(body.id, body.token, body.part, body.parts, body.data)
        if whole is None:
            return {"ok": True, "id": body.id, "received": body.part + 1, "parts": body.parts}
        full, preview = await asyncio.to_thread(social_made.picture_from_upload, whole)
        made = social_made.store(social.state_file())
        sha = await asyncio.to_thread(made.put, body.id, full, preview)
    except social.SocialError as exc:
        code = {404: ErrorCode.NOT_FOUND, 409: ErrorCode.CONFLICT}.get(
            exc.status, ErrorCode.INVALID_INPUT
        )
        return _error(exc.status, code, exc.message)
    except social_made.MadeError as exc:
        code = {400: ErrorCode.INVALID_INPUT, 409: ErrorCode.CONFLICT}.get(
            exc.status, ErrorCode.INTERNAL_ERROR
        )
        return _error(exc.status, code, exc.message)
    now = social.utcnow()
    replaced: list[str] = []

    def change(s: social.State) -> dict[str, Any]:
        if (old := social.own_upload(s.visuals.get(body.id))) is not None:
            replaced.append(old.sha)
        return {
            "ok": True,
            "id": body.id,
            "c": social.apply_upload(s, body.id, sha, now),
            "sha": sha,
        }

    answer = await _social_mutate(change)
    if isinstance(answer, JSONResponse):
        if answer.status_code == 404:  # deleted while this upload was on its way
            await _social_drop_files(body.id)
        return answer  # else the parts stay held: the card may send the last part again
    parts.done(body.id, body.token)
    # An upload is a still: no GIF of the old picture or of these bytes stays with it.
    for old in {*replaced, sha}:
        with contextlib.suppress(social_made.MadeError):
            await asyncio.to_thread(made.drop_gif, body.id, old)
    # The same sweep as /social/visuals: a replaced upload's file goes after the grace.
    fresh = await _social_read()
    if not isinstance(fresh, JSONResponse):
        keep = social.kept_shas(fresh)
        await asyncio.to_thread(made.keep_only, set(keep), keep)
    return answer


@router.post("/social/rules", **_SOCIAL_POST)
async def social_rules(
    request: Request,
    body: social.RulesPatch,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    if (refused := await _admin_only(request, user, "change the Social rules")) is not None:
        return refused

    def change(state: social.State) -> dict[str, Any]:
        try:
            social.apply_rules(state, body)
        except ValueError as exc:
            raise social.SocialError(422, f"those rules are not valid: {exc}") from exc
        return {"rules": state.rules.model_dump(mode="json")}

    return await _social_mutate(change)


@router.post("/social/tools", **_SOCIAL_POST)
async def social_tools(
    request: Request,
    body: social.ToolsPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    if (refused := await _admin_only(request, user, "change the Social tools")) is not None:
        return refused

    def change(state: social.State) -> dict[str, Any]:
        state.tools = list(body.tools)
        return {"tools": len(state.tools)}

    return await _social_mutate(change)


@router.post("/social/drafts", **_SOCIAL_POST)
async def social_drafts(
    request: Request,
    body: _SocialDrafts,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The weekly drafter's drafts; one by Reid, or edited, is never overwritten."""
    if (refused := await _admin_only(request, user, "write social drafts")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(lambda s: social.apply_drafts(s, body.drafts, body.errors, now))


@router.post("/social/media", **_SOCIAL_POST)
async def social_media(
    request: Request,
    body: social.MediaPost,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The box's per-Short LinkedIn file and full episode id (collaborator reminder)."""
    if (refused := await _admin_only(request, user, "write social media")) is not None:
        return refused
    now = social.utcnow()
    return await _social_mutate(lambda s: social.apply_media(s, body, now))


# ── Needs you (2026-11-03, Admin Center v1.5; attention.py) ─────────────────────────────────


#: Most ids one bulk dismiss or snooze takes (2026-11-16, D2 phase 2).
BULK_MAX = 50

#: Item ids hold ":", "/" and "#", which the extension bridge's route pattern refuses in a
#: path, so every attention action takes its id in the body (2026-11-03, review round 1).
_ATTENTION_ID = Field(min_length=3, max_length=300)


class AttentionDismiss(BaseModel):
    """``POST /v1/ae/attention/dismiss``: the item's id and an optional reason (Box items:
    a fixed list)."""

    model_config = ConfigDict(extra="forbid")

    id: str = _ATTENTION_ID
    reason: str | None = Field(default=None, max_length=attention_dismissals.REASON_MAX)


class AttentionRestore(BaseModel):
    """``POST /v1/ae/attention/restore``: the id of a dismissed item."""

    model_config = ConfigDict(extra="forbid")

    id: str = _ATTENTION_ID


class AttentionIssueAct(BaseModel):
    """``POST /v1/ae/attention/issue-act``: an issue row's in-place action (2026-12-09).

    Only the item's id: the repo and the issue number are the server's own cached read's.
    ``filed`` (with an optional ``reference``), ``step`` (with the step's index) and ``draft``
    are an area's (2026-12-30).
    """

    model_config = ConfigDict(extra="forbid")

    id: str = _ATTENTION_ID
    action: Literal["reviewed", "approve", "prune", "filed", "step", "draft"]
    fingerprint: str = Field(pattern=r"^[0-9a-f]{16}$")
    reference: str | None = Field(default=None, max_length=200)
    step: int | None = Field(default=None, ge=0, lt=areas.STEPS_MAX, strict=True)

    @model_validator(mode="after")
    def _own_fields(self) -> AttentionIssueAct:
        if self.reference is not None and self.action != "filed":
            raise ValueError("reference goes only with the action filed")
        if (self.step is not None) != (self.action == "step"):
            raise ValueError("step goes with the action step, and only with it")
        return self


class AttentionTakeOn(BaseModel):
    """``POST /v1/ae/attention/take-on``: file a community issue in the Parking Lot (2026-12-11).

    Only the item's id: the repository, number and address are the server's own list's.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = _ATTENTION_ID


class AttentionSession(BaseModel):
    """``POST /v1/ae/attention/session``: open a Review or a Fix chat on one item."""

    model_config = ConfigDict(extra="forbid")

    id: str = _ATTENTION_ID
    action: Literal["review", "fix", "draft"]
    ride_unparked: bool = False


class AttentionBatch(BaseModel):
    """``POST /v1/ae/attention/batch``: one Review chat on every item of one kind line, or of one
    whole source (``source``; the line key "host" equals the source key "host", so a source batch
    needs its own field). Exactly one of the two."""

    model_config = ConfigDict(extra="forbid")

    line: str | None = Field(default=None, min_length=1, max_length=40)
    source: str | None = Field(default=None, min_length=1, max_length=40)
    ids: list[str] = Field(min_length=1, max_length=attention.BATCH_MAX)
    ride_unparked: bool = False

    @model_validator(mode="after")
    def _one_group_key(self) -> AttentionBatch:
        if (self.line is None) == (self.source is None):
            raise ValueError("give exactly one of line and source")
        return self

    @field_validator("ids")
    @classmethod
    def _ids_valid(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("ids must not repeat")
        if any(not 3 <= len(item) <= 300 for item in value):
            raise ValueError("each id must be 3 to 300 characters")
        return value


class AttentionSnooze(BaseModel):
    """``POST /v1/ae/attention/snooze``: hide one item until a preset slot on the home clock
    (``until``) or a picked time (``until`` pick plus ``at``), or sooner if it gets worse.

    ``until`` is a plain string and ``at`` is ``Any`` so a wrong value gets the page's
    ``{"error": {...}}`` text from :func:`attention_dismissals.resolve_snooze`, not pydantic's."""

    model_config = ConfigDict(extra="forbid")

    id: str = _ATTENTION_ID
    until: str = Field(max_length=20)
    at: Any = None


class AttentionBulk(BaseModel):
    """``POST /v1/ae/attention/bulk``: dismiss or snooze up to 50 items; each id gets its own
    result. ``reason`` applies only where the item's source takes one."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["dismiss", "snooze"]
    ids: list[Annotated[str, Field(min_length=3, max_length=300)]] = Field(
        min_length=1, max_length=BULK_MAX
    )
    reason: str | None = Field(default=None, max_length=attention_dismissals.REASON_MAX)
    until: str | None = Field(default=None, max_length=20)
    at: Any = None

    @model_validator(mode="after")
    def _snooze_needs_until(self) -> AttentionBulk:
        if self.action == "snooze" and self.until is None:
            raise ValueError(
                "a snooze needs until: "
                + ", ".join(attention_dismissals.SNOOZE_CHOICES)
                + " (tomorrow, monday or week still work)"
            )
        return self


class AttentionReview(BaseModel):
    """``POST /v1/ae/attention/review``: one Review chat on items from any sources."""

    model_config = ConfigDict(extra="forbid")

    ids: list[Annotated[str, Field(min_length=3, max_length=300)]] = Field(
        min_length=1, max_length=attention.BATCH_MAX
    )
    ride_unparked: bool = False


class AttentionAssign(BaseModel):
    """``POST /v1/ae/attention/assign``: give one item to an admin (``to``), or ``null`` to take
    the assignment off."""

    model_config = ConfigDict(extra="forbid")

    id: str = _ATTENTION_ID
    to: str | None = Field(default=None, min_length=1, max_length=200)


CODE_ATTENTION_NOT_DISMISSIBLE = "attention_not_dismissible"
CODE_ATTENTION_SNOOZE_TIME = attention_dismissals.CODE_SNOOZE_TIME
CODE_ATTENTION_SNOOZE_PAST = attention_dismissals.CODE_SNOOZE_PAST
CODE_ATTENTION_UNREADABLE = "attention_dismissals_unreadable"
CODE_ATTENTION_NO_ACTION = "attention_no_such_action"
CODE_ATTENTION_BATCH_EMPTY = "attention_batch_empty"


async def _attention_viewer(
    request: Request, user: str | None
) -> tuple[str, tuple[str, ...], bool]:
    """(login, sources, may start chats) for the caller.

    An OmniGent admin sees every source and may start chats; a box admin (``AE_BOX_ADMINS``)
    sees Box health only and starts none; anyone else sees nothing and nothing is read for them.
    """
    login = user or RESERVED_USER_LOCAL
    if await shared_accounts_routes.is_admin(request, user):
        # A source whose card is off is not the viewer's to read (2026-11-07, card setup).
        off = admin_cards.off_sources()
        return login, tuple(s for s in attention.SOURCES if s not in off), True
    if box_health.is_box_admin(user):
        # Box health switched off by an admin takes its Needs you items from a box admin too.
        return login, tuple(s for s in ("box",) if s not in admin_cards.off_sources()), False
    return login, (), False


def _assign_rules(
    request: Request, user: str | None, can_chat: bool
) -> attention.AssignRules | None:
    """How assignments apply to the caller: ``None`` for anyone who is not an OmniGent admin.

    A box admin sees no assignee and loses no count to one, since they cannot assign
    (2026-11-16, D2 phase 3 fix round 1). The admin list is asked lazily, only when an item in the
    read has an assignment, and a demoted assignee's assignment does not apply.
    """
    if not can_chat:
        return None

    async def load() -> frozenset[str] | None:
        admins = await attention_assign.current_admins(request, user)
        return None if admins is None else frozenset(a["id"] for a in admins)

    return attention.AssignRules(load)


async def _owns(conv: Conversation, who: str | None) -> bool:
    """Whether *who* OWNS the session (an owner check, not a grant check); true on a
    single-user runtime. Another user can grant the admin a session they made, so a grant must
    not let that session hold a Needs you item (2026-11-04, review)."""
    if who is None:
        return True
    return await asyncio.to_thread(_owner_identity.owner, conv.id) == who


# A chat that finished its review (status review) still holds the item, but the answer is waiting
# on the owner, so it counts in Needs you (2026-11-08). Working and unset statuses do not count.
_HOLDING_STATUSES = (*_LIVE_STATUSES, labels.REVIEW)


async def _attention_holders(
    user: str | None, *, finished: bool = False
) -> dict[str, Conversation]:
    """Needs you id to the caller's own live chat on it (a single Review or a Review all).

    *finished* also takes chats that reached review: the list shows them (as waiting on the
    owner), but they must not stop a new Review or Fix from starting."""
    who = _acl_user(user)
    mine = await _own_session_ids(who)
    rows = await asyncio.to_thread(sessions.list_top_level)
    held: dict[str, Conversation] = {}
    for conv in rows:
        if mine is not None and conv.id not in mine:
            continue
        if labels.status_of(conv.labels) not in (
            _HOLDING_STATUSES if finished else _LIVE_STATUSES
        ):
            continue
        item_ids = labels.held_attention_ids(conv.labels)
        if not item_ids or not await _owns(conv, who):
            continue
        for item_id in item_ids:
            # A chat still working wins over a blocked one, and both over a finished one, so a
            # new Review started after an old one finished shows as working, not waiting.
            ahead = held.get(item_id)
            if ahead is None or _holder_rank(conv) < _holder_rank(ahead):
                held[item_id] = conv
    return held


def _holder_rank(conv: Conversation) -> int:
    status = labels.status_of(conv.labels)
    return 2 if status == labels.REVIEW else 1 if status == labels.BLOCKED else 0


def _held_view(conv: Conversation) -> dict[str, Any]:
    status = labels.status_of(conv.labels)
    waiting = status in (labels.BLOCKED, labels.REVIEW)
    view = {
        "session_id": conv.id,
        "title": conv.title,
        "path": f"/c/{conv.id}",
        # "working": the chat is still on it (not counted). "waiting": it blocked or finished,
        # so the owner has to act (counted).
        "status": "waiting" if waiting else "working",
    }
    if waiting and (conv.labels or {}).get(labels.ATTENTION_ACTION) == issues_review.ACTION:
        # A finished issues Review says, in the server's words, what its report came from.
        view["note"] = issues_review.FINISHED_NOTE
    return view


async def _attention_working(user: str | None) -> dict[str, dict[str, Any]]:
    """Needs you id to the caller's chat on it, working or waiting on them (see _held_view)."""
    return {
        k: _held_view(conv) for k, conv in (await _attention_holders(user, finished=True)).items()
    }


@router.get("/reminders", response_model=None)
async def reminders_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The reminders loop's state: mode, tasks, what is held or paused, and its log (admins)."""
    if (refused := await _admin_only(request, user, "see the reminders")) is not None:
        return refused
    return await asyncio.to_thread(reminders.view)


@router.get("/attention", response_model=None)
async def attention_list(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    fresh: Annotated[bool, Query()] = False,
) -> dict[str, Any] | JSONResponse:
    """Everything that needs the caller, across the cards they may see (admins; box admins).

    Reads caches only. A caller who may see no source gets an empty list and nothing is read.
    ``fresh=true`` (the panel's refresh icon) first rereads the Git lists the caller may see, so
    a pull request merged or closed elsewhere drops off (2026-11-24). It waits for that reread
    at most ``git_center.REFRESH_WAIT_S``; ``rereading: true`` says the reread still runs and
    this list is the held one (2026-12-23).
    """
    login, sources, can_chat = await _attention_viewer(request, user)
    company, mine = "git" in sources, "git-mine" in sources
    if fresh and (company or mine):
        await git_center.refresh_within(login, company=company, mine=mine)
    # Asked before the lists are read: a reread that ends in between must not leave an old list
    # marked as final.
    rereading = git_center.rereading(login, company=company, mine=mine)
    held = await _attention_working(user) if sources else {}
    now = datetime.now(UTC)
    rules = _assign_rules(request, user, can_chat)
    answer = await attention.listing(login, sources, now, working=held, assign=rules)
    # Draft reply posts in the owner's name, so only the owner sees its button (2026-12-11).
    # The drafter check must say ok too: otherwise the launch gate refuses the chat anyway.
    # A reply ticket books only a browser click, so without the browser check no click can ever
    # be marked and the button would lead nowhere.
    can_draft = (
        can_chat
        and git_issues.owner_person(login) is not None
        and deploy_state.drafter_check()["state"] == "ok"
        and browser_click.installed()
    )
    # Take it on files in the Parking Lot: an admin's, on an issue, with task-store set up.
    can_take_on = can_chat and Settings.from_env().configured
    # Review on GitHub issues starts the confined reviewer: the owner's, with its check ok.
    can_review_issues = can_chat and _review_refused(login) is None
    for row in answer.get("items") or []:
        if isinstance(row, dict) and row.get("source") == "community":
            row["can_draft"] = can_draft
            row["can_take"] = can_take_on and "/pull/" not in str(row.get("url") or "")
        elif isinstance(row, dict) and row.get("source") == "issues" and not can_review_issues:
            row["actions"] = [a for a in row.get("actions") or [] if a != "review"]
    extra = {"rereading": True} if rereading else {}
    return {**answer, "can_chat": can_chat, "me": login, **extra}


@router.get("/attention/summary", response_model=None)
async def attention_summary(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The sidebar badge's counts and what could not be read (no item text). Caches only."""
    login, sources, can_chat = await _attention_viewer(request, user)
    held = await _attention_working(user) if sources else {}
    rules = _assign_rules(request, user, can_chat)
    answer = await attention.summary(login, sources, datetime.now(UTC), working=held, assign=rules)
    return {**answer, "can_chat": can_chat}


async def _attention_note(
    login: str, entries: list[tuple[str, str]], now: datetime, chat: str | None = None
) -> None:
    """Record ``(item id, what)`` events by *login*; a log that cannot be read or saved is
    logged and never fails the action (history is a record, not a gate). *chat* is the session a
    ``chat-started`` event started."""
    try:
        # Never an issue only its owner may know of (2026-12-30, attention.loggable).
        ids = await attention.loggable([i for i, _what in entries])
        await attention_log.store().add_events(
            [(attention_log.key_for(i, login), what, login) for i, what in entries if i in ids],
            now,
            chat,
        )
    except (attention_log.LogUnreadable, OSError) as exc:
        _logger.warning("attention: event not recorded (%s)", type(exc).__name__)


def _attention_missing(item_id: str) -> JSONResponse:
    return _not_found(
        f"No Needs you item {item_id[:80]!r} is open for you. It may be fixed already; reload "
        "the list."
    )


@router.post(
    "/attention/dismiss",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_dismiss(
    request: Request,
    body: AttentionDismiss,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Hide one item for the caller until it gets worse or expires (``returns_at``)."""
    item_id = body.id
    login, sources, _ = await _attention_viewer(request, user)
    now = datetime.now(UTC)
    item, _reading = await attention.find(item_id, sources, now, login=login)
    if item is None:
        return _attention_missing(item_id)
    if not item["dismissible"]:
        return _error(
            409,
            CODE_ATTENTION_NOT_DISMISSIBLE,
            "A stale or unreadable reading cannot be dismissed: it says the other lines may be "
            "out of date. Fix the box's timer or relay instead.",
        )
    try:
        reason = attention_dismissals.clean_reason(item["source"], body.reason)
    except attention_dismissals.ReasonRefused as exc:
        return _error(422, ErrorCode.INVALID_INPUT, str(exc))
    try:
        record = await attention_dismissals.store().dismiss(
            login,
            item_id,
            source=item["source"],
            scope=item["scope"],
            tone=item["tone"],
            state=item["state"],
            reason=reason,
            now=now,
            expires=attention_dismissals.returns_at(item, now),
        )
    except attention_dismissals.DismissalsUnreadable as exc:
        return _error(503, CODE_ATTENTION_UNREADABLE, str(exc))
    await _attention_note(login, [(item_id, "dismissed")], now)
    return {"id": item_id, "expires_at": record["expires_at"], "reason": reason}


@router.post(
    "/attention/restore",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_restore(
    request: Request,
    body: AttentionRestore,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Show a dismissed item again (the Undo toast and the Dismissed fold's Restore)."""
    item_id = body.id
    login, sources, _ = await _attention_viewer(request, user)
    if item_id.split(":", 1)[0] not in sources:
        return _attention_missing(item_id)
    try:
        found = await attention_dismissals.store().restore(login, item_id)
    except attention_dismissals.DismissalsUnreadable as exc:
        return _error(503, CODE_ATTENTION_UNREADABLE, str(exc))
    if not found:
        return _not_found(f"{item_id[:80]!r} is not dismissed; it may have come back already.")
    await _attention_note(login, [(item_id, "restored")], datetime.now(UTC))
    return {"id": item_id, "restored": True}


@router.post(
    "/attention/issue-act",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
@_pressed("issue_act")
async def attention_issue_act(
    request: Request,
    body: AttentionIssueAct,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Mark reviewed, Approve or Run prune on one GitHub issue row (2026-12-09, phase 2), and
    the actions an area adds for its own rows (2026-12-30).

    Admins only, from a browser click (:func:`~ae_omni_policies.auth.require_browser_caller`):
    these write to GitHub with the server's token. The item is looked up in the caller's own
    list, so only an issue the server read and offered the action on can be acted on; the guards
    and the GitHub calls are :func:`ae_omni_policies.git_issue_actions.act`'s. A change waits for
    a fresh Git read (at most :data:`ISSUE_ACT_REFRESH_S`) and marks the action done, so the next
    list shows it either way.
    """
    if (refused := await _admin_only(request, user, "act on a GitHub issue")) is not None:
        return refused
    item_id = body.id
    login, sources, _ = await _attention_viewer(request, user)
    area = areas.for_action(body.action)
    # An area's action with no such area loaded has no row to act on.
    source = area.id if area else "issues" if body.action in git_issues.ACT_LABELS else None
    if source is None or not item_id.startswith(f"{source}:"):
        return _attention_missing(item_id)
    item, _reading = await attention.find(item_id, sources, datetime.now(UTC), login=login)
    if item is None:
        return _attention_missing(item_id)
    # The press log had no line for these GitHub writes (2026-12-18).
    state = item.get("state") or {}
    request.state.press = {
        # A private issue of an area is not named in it (2026-12-30).
        "issue": "private"
        if item.get("private")
        else f"{state.get('repo')}#{state.get('number')}".lower(),
        "action": body.action,
    }
    try:
        answer = await git_issue_actions.act(
            item, body.action, body.fingerprint, login, reference=body.reference, step=body.step
        )
    except git_issue_actions.ActError as exc:
        # nothing_written tells the page whether it may say "Nothing changed on GitHub".
        return _error(exc.status, exc.code, exc.message, nothing_written=not exc.unsure)
    _press_wrote(request)
    if area:
        try:
            behind = area.acted(body.action)
        except Exception as exc:  # noqa: BLE001 (the write is made; the lists are read again)
            _logger.warning(
                "issue action: %s did not take the news (%s)", source, type(exc).__name__
            )
            behind = True
        if not behind:
            return answer
    # Done or already done on GitHub: the held list is behind. The row's action is marked done
    # so no list offers it again, and the Git read is awaited (up to ISSUE_ACT_REFRESH_S) so the
    # page's reload right after this answer shows the new state; a slower read finishes in the
    # background (review fix, 2026-12-09).
    git_issue_actions.mark_done(body.fingerprint)
    task = _reread_git(login)
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(asyncio.shield(task), ISSUE_ACT_REFRESH_S)
    return answer


def _reread_git(login: str | None) -> asyncio.Task[Any]:
    """Start a background read of the Git card for *login*, kept until it ends."""
    task = asyncio.create_task(git_center.refresh_now(login, mine=False))
    _GIT_REFRESH_TASKS.add(task)
    task.add_done_callback(_GIT_REFRESH_TASKS.discard)
    return task


async def _issue_item(
    request: Request, user: str | None, item_id: str, sources: tuple[str, ...]
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    """The caller's own ``issues`` or ``community`` item for *item_id*, else the 404 to send.

    Admins only (:func:`_admin_only` is asked first by every caller). The id is resolved in the
    caller's own list, so a repository, number or address never comes from the request.
    """
    login, viewer_sources, _ = await _attention_viewer(request, user)
    if item_id.split(":", 1)[0] not in sources:
        return None, _attention_missing(item_id)
    item, _reading = await attention.find(item_id, viewer_sources, datetime.now(UTC), login=login)
    if item is None:
        return None, _attention_missing(item_id)
    return item, None


def _reader_error(exc: issue_reader.ReaderError) -> JSONResponse:
    code = {400: ErrorCode.INVALID_INPUT, 404: ErrorCode.NOT_FOUND}.get(
        exc.status, ErrorCode.INTERNAL_ERROR
    )
    return _error(exc.status, code, exc.message)


@router.get("/attention/issue", response_model=None)
async def attention_issue(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    id: Annotated[str, Query(min_length=3, max_length=300)],
) -> dict[str, Any] | JSONResponse:
    """One GitHub issue or pull request as the opened Needs you row shows it (2026-12-11).

    Admins only; sources ``issues``, ``community`` and an area's only. The text is raw
    markdown with the pictures taken out (``pictures`` lists up to four by index;
    ``/attention/issue/picture`` serves them), the last three replies, and a task-list count. One
    read of GitHub per item per minute (``issue_reader.py``). The answer stays under 30,000
    characters.
    """
    if (refused := await _admin_only(request, user, "read a GitHub issue here")) is not None:
        return refused
    item, missing = await _issue_item(request, user, id, ("issues", "community", *areas.ids()))
    if missing is not None or item is None:
        return missing or _attention_missing(id)
    try:
        found = await issue_reader.read_for(item, user or RESERVED_USER_LOCAL)
        return found.answer if found is not None else _attention_missing(id)
    except issue_reader.ReaderError as exc:
        return _reader_error(exc)


async def _start_area_chat(
    request: Request, user: str | None, **fields: Any
) -> dict[str, Any] | JSONResponse:
    """A standalone chat an area starts for the caller, who passed the area's own checks."""
    return await _start_session(request, SessionRequest(standalone=True, **fields), user)


_AREA_HOST = areas.Host(
    admin_only=_admin_only,
    viewer=_attention_viewer,
    missing=_attention_missing,
    error=_error,
    not_found=_not_found,
    reread=_reread_git,
    start_chat=_start_area_chat,
)
_mounted: set[str] = set()


def _mount_area(area: areas.Area) -> None:
    """An area's own routes, here so the route order does not depend on the area."""
    if area.id not in _mounted:
        area.mount(router, _AREA_HOST)
        _mounted.add(area.id)


areas.on_area(_mount_area)


@router.get("/attention/issue/picture", response_model=None)
async def attention_issue_picture(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    id: Annotated[str, Query(min_length=3, max_length=300)],
    n: Annotated[int, Query(ge=0, le=issue_reader.PICTURES_MAX)],
    part: Annotated[int, Query(ge=0, le=1000)] = 0,
) -> dict[str, Any] | JSONResponse:
    """One base64 piece of picture *n* of an issue row, in ``/social/visual``'s part format.

    The address is the one the server's own read of the issue kept; the request names none.
    Admins only. Allowed hosts, at most three redirects, 3 MB, jpeg and png only.
    """
    if (refused := await _admin_only(request, user, "read a GitHub issue here")) is not None:
        return refused
    item, missing = await _issue_item(request, user, id, ("issues", "community", *areas.ids()))
    if missing is not None or item is None:
        return missing or _attention_missing(id)
    try:
        found = await issue_reader.read_for(item, user or RESERVED_USER_LOCAL)
        if found is None:
            return _attention_missing(id)
        return await issue_reader.picture(item, n, part, found)
    except issue_reader.ReaderError as exc:
        return _reader_error(exc)
    except social_visual.VisualError as exc:
        code = {404: ErrorCode.NOT_FOUND, 400: ErrorCode.INVALID_INPUT}.get(
            exc.status, ErrorCode.INTERNAL_ERROR
        )
        return _error(exc.status, code, exc.message)


@router.post(
    "/attention/take-on",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_take_on(
    request: Request,
    body: AttentionTakeOn,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """File a community issue in the Parking Lot with the issue linked (2026-12-11).

    Admins only, from a browser click, as ``/attention/issue-act``. Source ``community`` only,
    issues only (a pull request is a 400). A task already linked to the issue answers
    ``exists`` and files nothing; two quick clicks file one task (``issue_reader.take_on``).
    """
    if (
        refused := await _admin_only(request, user, "file a request in the Parking Lot")
    ) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    item, missing = await _issue_item(request, user, body.id, ("community",))
    if missing is not None or item is None:
        return missing or _attention_missing(body.id)
    try:
        answer = await issue_reader.take_on(item, settings)
    except issue_reader.ReaderError as exc:
        return _reader_error(exc)
    forget_lot()
    return answer


@router.post(
    "/attention/session",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_session(
    request: Request,
    body: AttentionSession,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Open a Review or Fix chat on one item: standalone, briefed on the server, one per item.

    The key is ``attn-<hash of the id>-<action>``, so a second click returns the live chat, even
    after the item's state changed. An item held by any live chat of the caller's (a Review, a
    Review all or a Fix) returns that chat: a Fix never starts beside a running Review. A Fix on
    a kind without ``fix`` in its actions answers 422. Slots full answers 409 with the holders
    and the brief (for Copy brief); ``ride_unparked`` is set only by the explicit "Start anyway"
    click. Admins only: a box admin who is not an OmniGent admin gets Dismiss and Clean up, not
    chats.
    """
    item_id = body.id
    _login, sources, can_chat = await _attention_viewer(request, user)
    if item_id.split(":", 1)[0] not in sources:
        return _attention_missing(item_id)
    if item_id.startswith("git-mine:"):
        # Personal items take Dismiss only: a chat or a merge acts as the box's GitHub login.
        return _error(422, CODE_ATTENTION_NO_ACTION, attention.PERSONAL_REFUSAL)
    if not can_chat:
        return _error(
            403,
            shared_accounts_routes.CODE_ADMIN_ONLY,
            "Only an OmniGent admin can start a chat on a Needs you item; ask an admin to "
            "start it.",
        )
    drafting = body.action == "draft"
    if drafting and (refused := _draft_refused(_login)) is not None:
        return refused
    now = datetime.now(UTC)
    item, reading = await attention.find(item_id, sources, now, login=_login)
    if item is None or (
        reading is not None
        and item_id not in {i["id"] for i in await attention.open_items(_login, [reading], now)}
    ):
        # Gone, or dismissed by this caller: a chat is not started on what the list hides.
        return _attention_missing(item_id)
    if body.action not in item["actions"]:
        return _error(
            422,
            CODE_ATTENTION_NO_ACTION,
            f"This item has no {body.action} chat: use the button on its row.",
        )
    if item["source"] == "issues":
        # Issue text reaches only the confined reviewer, whatever the page sent (2026-12-12).
        if body.action != "review":
            return _error(422, CODE_ATTENTION_NO_ACTION, ISSUES_REVIEWER_ONLY)
        started = await _start_issues_review(
            request, user, _login, [item], ride_unparked=body.ride_unparked, now=now
        )
        return started if isinstance(started, JSONResponse) else {**started, "item_id": item_id}
    holder = (await _attention_holders(user)).get(item_id)
    if holder is not None:
        # One chat per item, however it was started (2026-11-04): a second click, or a Review
        # all that already took this item, gets that chat back.
        # ``holder_action`` says which button started that chat, so a Fix click that met a
        # running Review is not shown as a started Fix (2026-11-05).
        return {
            **_existing(holder),
            "item_id": item_id,
            "holder_action": _public_action(holder),
        }
    read_at = next(
        (s.read_at for s in (reading.scopes if reading else []) if s.id == item["scope"]), None
    )
    fixing = body.action == "fix"
    action_labels: dict[str, str] = {labels.ATTENTION_ACTION: "fix"} if fixing else {}
    if drafting:
        # Draft reply (2026-12-11): the confined community-drafter agent, no repo label, no team
        # notice, and no post from a Diagram Tool form item.
        held, _age, _why = await git_center.cached(kick=False)
        thread = community_draft.thread_of(
            held, str(item["state"].get("repo") or ""), item["state"].get("number")
        )
        form = community_draft.form_item(
            held, str(item["state"].get("repo") or ""), item["state"].get("number")
        )
        author = community_draft.login_of(thread.get("author") if thread else None)
        brief = attention.draft_brief(item, read_at, form=form, author=author)
        action_labels = {
            labels.ATTENTION_ACTION: "draft",
            labels.NOTICE: labels.NOTICE_OFF,
            **({labels.DRAFT_POST: labels.DRAFT_POST_OFF} if form else {}),
        }
    elif fixing:
        brief = attention.fix_brief(item, read_at)
    else:
        brief = attention.brief_for(item, read_at)
    model, effort = attention.model_for(item["kind"])
    # Only a plain Review needs its own id (it sets its status); Fix and Draft stay as built.
    review_id = (
        None
        if fixing or drafting or item["source"] == "home"
        else lambda sid: attention.with_session_id(brief, sid)
    )
    # A Fix chat gets no ``repo``: that label only names the owner of a PR for the orchestrator,
    # and a Fix finds or clones the repository itself (2026-11-05, plan review).
    repo = "" if fixing or drafting else str(item["state"].get("repo") or "").lower()
    request_body = SessionRequest(
        title=attention.chat_title(item, body.action),
        brief=brief,
        standalone=True,
        key=attention.session_key(item_id, body.action),
        model=model,
        effort=effort,
        repo=repo if len(repo) >= 3 else None,
        ride_unparked=body.ride_unparked,
        agent=community_draft.AGENT if drafting else None,
    )
    result = await _start_session(
        request,
        request_body,
        user,
        brief_for_id=review_id,
        extra_labels={
            labels.ATTENTION: item_id,
            labels.ATTENTION_FP: item["fingerprint"],
            **action_labels,
        },
    )
    if isinstance(result, JSONResponse):
        if result.status_code == 409:
            payload = json.loads(result.body)
            # A Draft reply's brief is never handed out for Copy brief: it runs only as the
            # confined drafter, never pasted into an ordinary chat.
            if (payload.get("error") or {}).get("code") == CODE_SLOTS_FULL and not drafting:
                payload["error"]["brief"] = brief
                return JSONResponse(status_code=409, content=payload)
        return result
    if not result.get("existing"):
        await _attention_note(_login, [(item_id, "chat-started")], now, result.get("session_id"))
    return {**result, "item_id": item_id}


DRAFT_OWNER_ONLY = "Only the owner can start Draft reply; it posts in his name."
DRAFT_OFF = "Draft reply is off: the drafter context check failed or has not run"
DRAFT_NO_CLICK = (
    "Draft reply is off on this server: it has no browser sign-in check, so no Post it click "
    "could be recorded. Turn the browser check on (it needs https) and try again."
)
CODE_DRAFT_OFF = "draft_reply_off"


def _draft_refused(login: str) -> JSONResponse | None:
    """Draft reply's start conditions: the caller is the owner, the server has the browser check
    (a reply ticket books only a browser click), and the drafter check is ok."""
    if git_issues.owner_person(login) is None:
        return _error(403, ErrorCode.FORBIDDEN, DRAFT_OWNER_ONLY)
    if not browser_click.installed():
        return _error(503, CODE_DRAFT_OFF, DRAFT_NO_CLICK)
    if deploy_state.drafter_check()["state"] != "ok":
        return _error(503, CODE_DRAFT_OFF, DRAFT_OFF)
    return None


def _draft_error(exc: community_draft.DraftError) -> JSONResponse:
    code = {
        400: ErrorCode.INVALID_INPUT,
        403: ErrorCode.FORBIDDEN,
        404: ErrorCode.NOT_FOUND,
        503: CODE_DRAFT_OFF,
    }.get(exc.status, ErrorCode.CONFLICT)
    return _error(exc.status, code, exc.message)


def _session_owner_grant(who: str | None, session_id: str) -> bool:
    """Whether *who* holds *session_id*'s own owner grant, read directly from the permission
    store (an admin passing through does not count). A single-user runtime has no owners."""
    if who is None:
        return True
    from omnigent.server.auth import LEVEL_OWNER

    store = _permission_store()
    grant = store.get(who, session_id) if store is not None else None
    return grant is not None and grant.level >= LEVEL_OWNER


def _drafter_id() -> str | None:
    """The id of the server-registered ``community-drafter`` agent, if there is one."""
    agent = get_agent_store().get_by_name(community_draft.AGENT)
    return agent.id if agent is not None else None


async def _draft_session(
    session_id: str, user: str | None
) -> tuple[community_draft.Item, Conversation] | JSONResponse:
    """Every draft route's guard: the owner, the drafter check, the chat's own owner grant, the
    registered drafter agent by id, an open chat and a label naming a watched item."""
    login = user or RESERVED_USER_LOCAL
    if (refused := _draft_refused(login)) is not None:
        return refused
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found("No such chat.")
    if not await asyncio.to_thread(_session_owner_grant, _acl_user(user), session_id):
        return _error(403, ErrorCode.FORBIDDEN, "Only this chat's own owner can use its draft.")
    if conv.archived:
        return _error(409, ErrorCode.CONFLICT, "This chat is archived; start Draft reply again.")
    drafter = await asyncio.to_thread(_drafter_id)
    if drafter is None or conv.agent_id != drafter:
        return _error(409, ErrorCode.CONFLICT, "This chat is not a Draft reply chat.")
    held, _age, _why = await git_center.cached(kick=False)
    try:
        item = community_draft.session_item(dict(conv.labels or {}), held)
    except community_draft.DraftError as exc:
        return _draft_error(exc)
    return item, conv


# ── the confined issues Review (2026-12-12, :mod:`ae_omni_policies.issues_review`) ─────────

REVIEW_OWNER_ONLY = (
    "Only the owner can start a Review on GitHub issues for now; ask the owner to start it."
)
REVIEW_OFF = (
    "Review on GitHub issues is off: the reviewer's empty-context check failed or has not run. "
    "Run deploy/drafter-context-check.py on the box and try again."
)
ISSUES_REVIEWER_ONLY = (
    "GitHub issues are reviewed only by the confined issues reviewer; start the Review from the "
    "issue rows in the Admin Center."
)
REVIEW_NOTHING = (
    "This chat has nothing to review: the server holds no issue list for it. Start the Review "
    "again from the Admin Center."
)
CODE_REVIEW_OFF = "issues_review_off"


def _issues_outside_reviewer(body: SessionRequest, extra_labels: Mapping[str, str] | None) -> bool:
    """Whether a start would put an ``issues:`` item in a chat other than the reviewer."""
    if body.agent == issues_review.AGENT:
        return False
    return any(
        (key == labels.ATTENTION or key.startswith(f"{labels.ATTENTION}."))
        and issues_review.is_issue_id(value)
        for key, value in (extra_labels or {}).items()
    )


def _review_refused(login: str) -> JSONResponse | None:
    """An issues Review's start conditions: the owner, and the reviewer's context check ok."""
    if git_issues.owner_person(login) is None:
        return _error(403, ErrorCode.FORBIDDEN, REVIEW_OWNER_ONLY)
    if not deploy_state.reviewer_check_ok():
        return _error(503, CODE_REVIEW_OFF, REVIEW_OFF)
    return None


def _reviewer_id() -> str | None:
    """The id of the server-registered ``issues-reviewer`` agent, if there is one."""
    agent = get_agent_store().get_by_name(issues_review.AGENT)
    return agent.id if agent is not None else None


def _public_action(conv: Conversation) -> str:
    """The button that started *conv*, as the page names it: the confined reviewer's internal
    action is the page's Review."""
    action = (conv.labels or {}).get(labels.ATTENTION_ACTION) or "review"
    return "review" if action == issues_review.ACTION else action


def _recordless(conv: Conversation) -> bool:
    """A reviewer chat whose server record is gone: it can read nothing, so it holds nothing."""
    return (conv.labels or {}).get(
        labels.ATTENTION_ACTION
    ) == issues_review.ACTION and issues_review.store().get(conv.id) is None


async def _start_issues_review(
    request: Request,
    user: str | None,
    login: str,
    eligible: list[dict[str, Any]],
    *,
    ride_unparked: bool,
    now: datetime,
) -> dict[str, Any] | JSONResponse:
    """Every Review start on ``issues:`` items ends here: the confined reviewer, never a chat
    with a shell. The brief names items by number only; the item list is the server's record,
    written before the brief is posted. Slots full answers 409 without a brief."""
    if (refused := _review_refused(login)) is not None:
        return refused
    ids = [i["id"] for i in eligible]
    key = issues_review.review_key(ids)
    holders = await _attention_holders(user)
    # A reviewer chat that lost its record reads nothing: start a new chat, under a new key.
    lost = {c.id for c in holders.values() if await asyncio.to_thread(_recordless, c)}
    holders = {i: c for i, c in holders.items() if c.id not in lost}
    rows_now = await asyncio.to_thread(sessions.list_top_level)
    stale = _live_session(rows_now, labels.ORCH_KEY, key)
    # The salt comes from the lost chat's id, so a retry or a double click lands on one key.
    for _ in range(3):
        if stale is None or not await asyncio.to_thread(_recordless, stale):
            break
        salt = hashlib.sha256(stale.id.encode()).hexdigest()[:6]
        key = issues_review.review_key(ids, salt=salt)
        stale = _live_session(rows_now, labels.ORCH_KEY, key)
    held_by = {holders[i["id"]].id: holders[i["id"]] for i in eligible if i["id"] in holders}
    kept = [i for i in eligible if i["id"] not in holders][: issues_review.ISSUES_MAX]
    if not kept:
        rows = await asyncio.to_thread(sessions.list_top_level)
        who = _acl_user(user)
        mine = await _own_session_ids(who)
        visible = rows if mine is None else [row for row in rows if row.id in mine]
        live = _live_session(visible, labels.ORCH_KEY, key)
        if live is not None and await _owns(live, who):
            return {**_existing(live), "key": key}
        if len(held_by) == 1:
            holder = next(iter(held_by.values()))
            return {
                **_existing(holder),
                "key": key,
                "holder_action": _public_action(holder),
            }
        return _error(
            409,
            CODE_ATTENTION_BATCH_EMPTY,
            "Every issue already has a chat on it; open those chats instead.",
        )
    model, effort = attention.batch_model(kept)
    extra = {labels.attention_key(n): item["id"] for n, item in enumerate(kept, start=1)}
    extra[labels.ATTENTION_BATCH] = str(len(kept))
    extra[labels.ATTENTION_ACTION] = issues_review.ACTION
    extra[labels.NOTICE] = labels.NOTICE_OFF
    request_body = SessionRequest(
        title=attention.batch_title(kept),
        brief=issues_review.brief(len(kept)),
        standalone=True,
        key=key,
        model=model,
        effort=effort,
        ride_unparked=ride_unparked,
        agent=issues_review.AGENT,
    )

    async def record(session_id: str) -> None:
        await asyncio.to_thread(issues_review.store().put, session_id, kept, now)

    result = await _start_session(
        request, request_body, user, extra_labels=extra, on_created=record
    )
    # A slots-full answer carries no brief: this one runs only in the confined reviewer.
    if isinstance(result, JSONResponse):
        return result
    if not result.get("existing"):
        await _attention_note(
            login, [(i["id"], "chat-started") for i in kept], now, result.get("session_id")
        )
    return {**result, "item_ids": [i["id"] for i in kept], "agent": issues_review.AGENT}


async def _review_session(
    request: Request, session_id: str, user: str | None
) -> tuple[list[dict[str, Any]], dict[str, Any]] | JSONResponse:
    """Every reviewer route's guard, after ``_draft_session``: the owner, the reviewer check,
    the chat's own owner grant, not archived, the registered reviewer agent by id, and the
    server's record. Answers (the record's items still open and watched, in order, each with
    its recorded fingerprint as ``recorded_fp``; the record)."""
    login = user or RESERVED_USER_LOCAL
    if (refused := _review_refused(login)) is not None:
        return refused
    conv = await _conversation(session_id)
    if conv is None:
        return _not_found("No such chat.")
    if not await asyncio.to_thread(_session_owner_grant, _acl_user(user), session_id):
        return _error(403, ErrorCode.FORBIDDEN, "Only this chat's own owner can use its review.")
    if conv.archived:
        return _error(409, ErrorCode.CONFLICT, "This chat is archived; start the Review again.")
    reviewer = await asyncio.to_thread(_reviewer_id)
    if reviewer is None or conv.agent_id != reviewer:
        return _error(409, ErrorCode.CONFLICT, "This chat is not an issues Review chat.")
    record = await asyncio.to_thread(issues_review.store().get, session_id)
    if record is None:
        return _error(409, ErrorCode.CONFLICT, REVIEW_NOTHING)
    _login, sources, _can_chat = await _attention_viewer(request, user)
    now = datetime.now(UTC)
    readings = (
        await attention.read_sources(["issues"], now, login=login) if ("issues" in sources) else []
    )
    opened = {i["id"]: i for i in await attention.open_items(login, readings, now)}
    watched = {s.id for r in readings for s in r.scopes}
    items: list[dict[str, Any]] = []
    for entry in record["items"]:
        item = opened.get(entry.get("id"))
        if (
            item is None
            or item.get("source") != "issues"
            or item.get("kind") not in issues_review.KINDS
            or item.get("scope") not in watched
        ):
            items.append({"id": entry.get("id"), "gone": True})
            continue
        items.append({**item, "recorded_fp": entry.get("fp") or ""})
    return items, record


def _review_item(
    items: list[dict[str, Any]], k: int
) -> tuple[dict[str, Any], str, int] | JSONResponse:
    """Item *k* (1-based) of a review, with its server-checked repository and number."""
    if not 1 <= k <= len(items):
        return _error(
            400, ErrorCode.INVALID_INPUT, f"There is no item {k}: this review has {len(items)}."
        )
    item = items[k - 1]
    if item.get("gone"):
        return _error(
            409,
            ErrorCode.CONFLICT,
            f"Item {k} is no longer open on the list (closed, dismissed or not watched); say so "
            "in the report and go on.",
        )
    try:
        repo, number = issues_review.place(item)
    except issues_review.ReviewError as exc:
        return _error(exc.status, ErrorCode.CONFLICT, exc.message)
    return item, repo, number


@router.get("/issues-review/{session_id}/items", response_model=None)
async def issues_review_items(
    request: Request, session_id: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The reviewer's item list: server-built lines only (number, kind, repo#number, link),
    then each item's numbered actions (:func:`review_act.build_all`), which are recorded so
    ``act/prepare`` may pick only from them (2026-12-18)."""
    guarded = await _review_session(request, session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    items, record = guarded
    # A chat asking again within minutes gets what it was shown: each build reads GitHub
    # several times per item, and the token is shared.
    built = review_act.recorded(record, items)
    if built is None:
        held, _age, _why = await git_center.cached(kick=False)
        built = await review_act.build_all(items, held)
        offered = review_act.to_record(items, built)
        if not await asyncio.to_thread(issues_review.store().set_options, session_id, offered):
            built = dict.fromkeys(built, "the server could not save them")
    return {
        "count": len(items),
        "items": issues_review.item_lines(items),
        "actions": review_act.option_lines(items, built),
    }


@router.get("/issues-review/{session_id}/issue", response_model=None)
async def issues_review_issue(
    request: Request,
    session_id: str,
    user: Annotated[str | None, Depends(require_ae_user)],
    k: Annotated[int, Query(ge=1, le=issues_review.ISSUES_MAX)],
) -> dict[str, Any] | JSONResponse:
    """Item *k*'s issue, read live, inside one fence with the data note; caps per chat."""
    guarded = await _review_session(request, session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    items, _record = guarded
    found = _review_item(items, k)
    if isinstance(found, JSONResponse):
        return found
    item, repo, number = found
    # Reserved under one lock before the read and settled after, so overlapping reads can
    # never pass the chat's cap together.
    granted, fresh = await asyncio.to_thread(issues_review.store().reserve, session_id, k)
    if granted <= 0:
        return _error(
            409,
            ErrorCode.CONFLICT,
            "This chat has read all it may: write the report from what it has read.",
        )
    used = 0
    try:
        # One read for the check and the text: a second could be newer, and private by then.
        read = await issue_reader.read_for(item, user or RESERVED_USER_LOCAL)
        if read is None:
            return _not_found(f"Issue {k} is not open for you any more; leave it out.")
        answer = read.answer
        changed = str(item.get("fingerprint") or "") != item["recorded_fp"]
        text, used = issues_review.issue_text(
            k,
            repo,
            number,
            issues_review.issue_body(answer),
            left=granted,
            changed=changed,
            reader_cut=issues_review.reader_cuts(answer),
        )
    except issue_reader.ReaderError as exc:
        return _reader_error(exc)
    finally:
        await asyncio.to_thread(
            issues_review.store().settle, session_id, k, granted, used, fresh=fresh
        )
    return {"k": k, "text": text}


@router.post(
    "/issues-review/{session_id}/ready",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],
)
async def issues_review_ready(
    request: Request, session_id: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Set the reviewer chat to review; nothing else."""
    guarded = await _review_session(request, session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    await _set_labels(session_id, {labels.STATUS: labels.REVIEW})
    return {"status": labels.REVIEW}


class ReviewActPrepare(BaseModel):
    """``POST /v1/ae/issues-review/{session_id}/act/prepare``: item *k*'s option *pick*."""

    model_config = ConfigDict(extra="forbid")

    k: int = Field(ge=1, le=issues_review.ISSUES_MAX, strict=True)
    pick: int = Field(ge=1, le=review_act.PICKS_MAX, strict=True)


def _review_act_error(exc: git_issue_actions.ActError) -> JSONResponse:
    return _error(exc.status, exc.code, exc.message, nothing_written=not exc.unsure)


def _review_press(
    request: Request, session_id: str, verb: str | None, repo: Any, number: Any
) -> None:
    """Mark the press for :func:`_pressed`: the chat, the issue and the verb."""
    request.state.press = {
        "issue": f"{repo}#{number}".lower() if repo and number else None,
        "action": verb,
        "session_id": session_id,
    }


@router.post(
    "/issues-review/{session_id}/act/prepare",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def issues_review_act_prepare(
    request: Request,
    session_id: str,
    body: ReviewActPrepare,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Open the pop-up's ticket for one server-built action (``review_act.prepare``). The
    model calls this, not the owner, so it is no press-log line; the chat's record counts it."""
    guarded = await _review_session(request, session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    items, _record = guarded
    found = _review_item(items, body.k)
    if isinstance(found, JSONResponse):
        return found
    item, _repo, _number = found
    held, _age, _why = await git_center.cached(kick=False)
    try:
        return await review_act.prepare(
            _master_key(user), session_id, body.k, body.pick, item, held
        )
    except git_issue_actions.ActError as exc:
        return _review_act_error(exc)


@router.post(
    "/issues-review/{session_id}/act/{ticket}",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the ticket is the whole request
)
@_pressed("review_act")
async def issues_review_act(
    request: Request,
    session_id: str,
    ticket: str,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Do the ticket's action after the owner's click (``review_act.act``); the item list is
    read again only to verify the item is still open and unchanged."""
    guarded = await _review_session(request, session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    items, _record = guarded
    login = user or RESERVED_USER_LOCAL
    key = _master_key(user)
    if (target := review_act.target(ticket, key, session_id)) is not None:
        _review_press(request, session_id, target["verb"], target["repo"], target["number"])
    try:
        answer = await review_act.act(key, login, session_id, ticket, items)
    except git_issue_actions.ActError as exc:
        if exc.unsure:
            _press_unsure(request)
        return _review_act_error(exc)
    _press_wrote(request)
    _logger.info("issues review act %s from session=%s", answer.get("verb"), session_id)
    task = asyncio.create_task(git_center.refresh_now(login, mine=False))
    _GIT_REFRESH_TASKS.add(task)
    task.add_done_callback(_GIT_REFRESH_TASKS.discard)
    return answer


@router.post(
    "/issues-review/{session_id}/act/{ticket}/cancel",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],
)
async def issues_review_act_cancel(
    request: Request,
    session_id: str,
    ticket: str,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Close this chat's open, unclaimed ticket whose pop-up could not be shown, so it does not
    hold the chat's next proposal for its whole life. Never acts; not a press."""
    guarded = await _review_session(request, session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    return {"closed": review_act.cancel(_master_key(user), session_id, ticket)}


class DraftPostPrepare(BaseModel):
    """``POST /v1/ae/community/draft/{session_id}/post/prepare``: the reply to show."""

    model_config = ConfigDict(extra="forbid")

    # The route's own check names the rule a text breaks; this only bounds the request.
    text: str = Field(max_length=4 * community_draft.TEXT_MAX)


@router.get("/community/draft/{session_id}/thread", response_model=None)
async def community_draft_thread(
    session_id: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The Draft reply chat's thread, fenced, read live (``community_draft.read_thread``)."""
    guarded = await _draft_session(session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    item, _conv = guarded
    try:
        return {"thread": await community_draft.read_thread(session_id, item)}
    except community_draft.DraftError as exc:
        return _draft_error(exc)


@router.post(
    "/community/draft/{session_id}/ready",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],
)
async def community_draft_ready(
    session_id: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Set the Draft reply chat to review; nothing else."""
    guarded = await _draft_session(session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    await _set_labels(session_id, {labels.STATUS: labels.REVIEW})
    return {"status": labels.REVIEW}


@router.post(
    "/community/draft/{session_id}/post/prepare",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def community_draft_prepare(
    session_id: str,
    body: DraftPostPrepare,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Open the post pop-up's ticket (``community_draft.prepare``)."""
    guarded = await _draft_session(session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    item, _conv = guarded
    try:
        return await community_draft.prepare(
            _master_key(user), user or RESERVED_USER_LOCAL, session_id, item, body.text
        )
    except community_draft.DraftError as exc:
        return _draft_error(exc)


@router.post(
    "/community/draft/{session_id}/post/{ticket}",
    response_model=None,
    dependencies=[Depends(require_trusted_origin)],  # no body: the ticket is the whole request
)
async def community_draft_post(
    session_id: str, ticket: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Post the ticket's text after the owner's click (``community_draft.post``)."""
    guarded = await _draft_session(session_id, user)
    if isinstance(guarded, JSONResponse):
        return guarded
    try:
        answer = await community_draft.post(
            _master_key(user), user or RESERVED_USER_LOCAL, session_id, ticket
        )
    except community_draft.DraftError as exc:
        return _draft_error(exc)
    _logger.info("draft reply posted from session=%s", session_id)
    return answer


@router.post(
    "/attention/batch",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_batch(
    request: Request,
    body: AttentionBatch,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Review all (2026-11-04): one chat briefed on every item of one kind line.

    The ids must share one source and each item's kind must belong to ``line``. The source is
    read once; the eligible items are the ones found, with a Review, and not dismissed by the
    caller. The key hashes the sorted eligible ids before any held item is dropped, so the same
    click twice returns the live chat; items another live chat already holds are left out of the
    brief (one chat per item). Nothing eligible answers 409 ``attention_batch_empty``. Slots full
    answers 409 with the brief, as ``/attention/session`` does. Admins only.
    """
    if body.source == "git-mine" or any(i.startswith("git-mine:") for i in body.ids):
        # Review all leaves personal items out: they only take Dismiss.
        return _error(422, CODE_ATTENTION_NO_ACTION, attention.PERSONAL_REFUSAL)
    if body.source is not None:
        if body.source not in attention.SOURCES:
            return _error(
                422,
                CODE_ATTENTION_NO_ACTION,
                f"{body.source[:40]!r} is not a source of the Needs you list.",
            )
        line_source = body.source
        line_name = attention.SOURCE_NAMES[body.source]
        line_kinds = tuple(
            kind for _name, kinds in attention.LINES[body.source].values() for kind in kinds
        )
    else:
        found_line = next(
            (
                (src, attention.line_of(src, body.line or ""))
                for src in attention.SOURCES
                if attention.line_of(src, body.line or "")
            ),
            None,
        )
        if found_line is None or found_line[1] is None:
            return _error(
                422,
                CODE_ATTENTION_NO_ACTION,
                f"{(body.line or '')[:40]!r} is not a line of the Needs you list.",
            )
        line_source, (line_name, line_kinds) = found_line[0], found_line[1]
    where = line_name if body.source is not None else f"the {line_name} line"
    where_this = f"{line_name}" if body.source is not None else "this line"
    _login, sources, can_chat = await _attention_viewer(request, user)
    prefixes = {item_id.split(":", 1)[0] for item_id in body.ids}
    if len(prefixes) != 1 or next(iter(prefixes)) not in sources:
        return _attention_missing(body.ids[0])
    prefix = next(iter(prefixes))
    if not can_chat:
        return _error(
            403,
            shared_accounts_routes.CODE_ADMIN_ONLY,
            "Only an OmniGent admin can start a chat on Needs you items; ask an admin to "
            "start it.",
        )
    if prefix != line_source:
        return _error(
            422,
            CODE_ATTENTION_NO_ACTION,
            f"These items are not in {where}; use the button on that line.",
        )
    now = datetime.now(UTC)
    reading = await attention.read_sources([prefix], now, login=_login)
    if not reading:
        # The line's card was switched off between the page and this call.
        return _attention_missing(body.ids[0])
    reading_one = reading[0]
    wanted = set(body.ids)
    in_reading = {i["id"]: i for i in reading_one.items if i["id"] in wanted}
    stray = [i for i in in_reading.values() if i["kind"] not in line_kinds]
    if stray:
        return _error(
            422,
            CODE_ATTENTION_NO_ACTION,
            f"Some items are not in {where}; reload the list and try again.",
        )
    # An item assigned to another admin is theirs: Review all leaves it out, like its count.
    open_ = {
        i["id"]
        for i in await attention.open_items(
            _login, [reading_one], now, assign=_assign_rules(request, user, can_chat)
        )
        if i["id"] in wanted and not attention.assigned_elsewhere(i, _login)
    }
    # Body order stands: the page sends the line's rows worst first.
    eligible = [
        in_reading[item_id]
        for item_id in body.ids
        if item_id in open_ and "review" in in_reading[item_id]["actions"]
    ]
    if not eligible:
        return _error(
            409,
            CODE_ATTENTION_BATCH_EMPTY,
            f"Every item in {where_this} is dismissed, gone or has no Review; refresh the list.",
        )
    if prefix == "issues":
        # The line and the source form alike: issue text reaches only the confined reviewer.
        return await _start_issues_review(
            request, user, _login, eligible, ride_unparked=body.ride_unparked, now=now
        )
    key = attention.batch_key([i["id"] for i in eligible])
    holders = await _attention_holders(user)
    held_by = {holders[i["id"]].id: holders[i["id"]] for i in eligible if i["id"] in holders}
    kept = [i for i in eligible if i["id"] not in holders]
    if not kept:
        # The chat a first click started on part of this set carries the full set's key.
        rows = await asyncio.to_thread(sessions.list_top_level)
        who = _acl_user(user)
        mine = await _own_session_ids(who)
        visible = rows if mine is None else [row for row in rows if row.id in mine]
        live = _live_session(visible, labels.ORCH_KEY, key)
        if live is not None and await _owns(live, who):
            return {**_existing(live), "key": key}
        if len(held_by) == 1:
            return {**_existing(next(iter(held_by.values()))), "key": key}
        return _error(
            409,
            CODE_ATTENTION_BATCH_EMPTY,
            f"Every item in {where_this} already has a chat on it; open those chats instead.",
        )
    read_ats = [
        next((s.read_at for s in reading_one.scopes if s.id == item["scope"]), None)
        for item in kept
    ]
    brief = attention.batch_brief(
        kept, read_ats, line_name, prefix, whole_source=body.source is not None
    )
    model, effort = attention.batch_model(kept)
    extra = {labels.attention_key(n): item["id"] for n, item in enumerate(kept, start=1)}
    extra[labels.ATTENTION_BATCH] = str(len(kept))
    request_body = SessionRequest(
        title=attention.batch_title(kept),
        brief=brief,
        standalone=True,
        key=key,
        model=model,
        effort=effort,
        ride_unparked=body.ride_unparked,
    )
    result = await _start_session(
        request,
        request_body,
        user,
        extra_labels=extra,
        brief_for_id=None
        if prefix == "home"
        else lambda sid: attention.with_session_id(brief, sid),
    )
    if isinstance(result, JSONResponse):
        if result.status_code == 409:
            payload = json.loads(result.body)
            if (payload.get("error") or {}).get("code") == CODE_SLOTS_FULL:
                payload["error"]["brief"] = brief
                return JSONResponse(status_code=409, content=payload)
        return result
    if not result.get("existing"):
        await _attention_note(
            _login, [(i["id"], "chat-started") for i in kept], now, result.get("session_id")
        )
    return {**result, "item_ids": [i["id"] for i in kept]}


def _snooze_refusal(item: Mapping[str, Any]) -> tuple[int, str, str] | None:
    """(status, code, message) when *item* cannot be snoozed, else ``None``."""
    if item["source"] == "git-mine":
        return (
            422,
            CODE_ATTENTION_NO_ACTION,
            "Items from your own Git repos only take Dismiss. Use Dismiss on this row.",
        )
    if not attention_dismissals.dismissible(item["kind"]):
        return (
            422,
            CODE_ATTENTION_NO_ACTION,
            "This kind of item cannot be snoozed: there is no rule for when it gets worse, so "
            "it could stay hidden while it did. Open it and act on it instead.",
        )
    if not item["dismissible"]:
        return (
            409,
            CODE_ATTENTION_NOT_DISMISSIBLE,
            "A stale or unreadable reading cannot be snoozed: it says the other lines may be "
            "out of date. Refresh the list or fix the source first.",
        )
    return None


@router.post(
    "/attention/snooze",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_snooze(
    request: Request,
    body: AttentionSnooze,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Hide one item for the caller until a preset slot on the home clock or a picked time, or
    sooner when it gets worse. Replaces a dismissal of it."""
    item_id = body.id
    login, sources, _ = await _attention_viewer(request, user)
    now = datetime.now(UTC)
    try:
        until = attention_dismissals.resolve_snooze(body.until, body.at, now)
    except attention_dismissals.SnoozeRefused as exc:
        return _error(exc.status, exc.code, exc.message)
    item, _reading = await attention.find(item_id, sources, now, login=login)
    if item is None:
        return _attention_missing(item_id)
    if (refused := _snooze_refusal(item)) is not None:
        return _error(*refused)
    try:
        record = await attention_dismissals.store().snooze(
            login,
            item_id,
            source=item["source"],
            scope=item["scope"],
            tone=item["tone"],
            state=item["state"],
            until=until,
            now=now,
        )
    except attention_dismissals.DismissalsUnreadable as exc:
        return _error(503, CODE_ATTENTION_UNREADABLE, str(exc))
    await _attention_note(login, [(item_id, "snoozed")], now)
    return {"id": item_id, "until": record["until"]}


@router.post(
    "/attention/wake",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_wake(
    request: Request,
    body: AttentionRestore,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """End a snooze early (the Snoozed fold's Wake)."""
    item_id = body.id
    login, sources, _ = await _attention_viewer(request, user)
    if item_id.split(":", 1)[0] not in sources:
        return _attention_missing(item_id)
    try:
        found = await attention_dismissals.store().wake(login, item_id)
    except attention_dismissals.DismissalsUnreadable as exc:
        return _error(503, CODE_ATTENTION_UNREADABLE, str(exc))
    if not found:
        return _not_found(f"{item_id[:80]!r} is not snoozed; it may have come back already.")
    await _attention_note(login, [(item_id, "woke")], datetime.now(UTC))
    return {"id": item_id, "woke": True}


@router.post(
    "/attention/bulk",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_bulk(
    request: Request,
    body: AttentionBulk,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Dismiss or snooze up to 50 items at once, each with its own result.

    The ids are deduped, each source is read once and every accepted record lands in one locked
    write. Partial success is the normal case: a result per id (``ok``, ``status`` 200, 404, 409
    or 422, ``error``), never all or nothing. A reason applies only where the source takes one
    (Box health takes only its fixed list; any other reason is left off). The one exception: a bad
    ``until`` or ``at`` on a snooze refuses the whole request (nothing written).
    """
    login, sources, _ = await _attention_viewer(request, user)
    now = datetime.now(UTC)
    ids = list(dict.fromkeys(body.ids))
    wanted = sorted({i.split(":", 1)[0] for i in ids} & set(sources))
    readings = await attention.read_sources(wanted, now, login=login) if wanted else []
    found = {item["id"]: item for reading in readings for item in reading.items}
    until: datetime | None = None
    if body.action == "snooze":
        # Resolved once; a bad until or at refuses the whole request, nothing written.
        try:
            until = attention_dismissals.resolve_snooze(body.until or "", body.at, now)
        except attention_dismissals.SnoozeRefused as exc:
            return _error(exc.status, exc.code, exc.message)
    results: list[dict[str, Any]] = []
    records: dict[str, dict[str, Any]] = {}
    for item_id in ids:
        item = found.get(item_id)
        refusal: tuple[int, str, str] | None = None
        if item is None:
            refusal = (
                404,
                "",
                "No longer on the list; it may be fixed already. Reload the list.",
            )
        elif body.action == "snooze":
            refusal = _snooze_refusal(item)
        elif not item["dismissible"]:
            refusal = (
                409,
                "",
                "A stale or unreadable reading cannot be dismissed. Refresh the list first.",
            )
        if refusal is not None:
            results.append({"id": item_id, "ok": False, "status": refusal[0], "error": refusal[2]})
            continue
        assert item is not None  # refusal is set whenever the item is missing
        if body.action == "snooze":
            records[item_id] = attention_dismissals.snooze_record(
                item["source"], item["scope"], item["tone"], item["state"], until, now
            )
        else:
            if item["source"] == "box":
                reason = body.reason if body.reason in attention_dismissals.BOX_REASONS else ""
            else:
                try:
                    reason = attention_dismissals.clean_reason(item["source"], body.reason)
                except attention_dismissals.ReasonRefused as exc:
                    results.append({"id": item_id, "ok": False, "status": 422, "error": str(exc)})
                    continue
            records[item_id] = attention_dismissals.dismissal_record(
                item["source"],
                item["scope"],
                item["tone"],
                item["state"],
                reason,
                now,
                attention_dismissals.returns_at(item, now),
            )
        results.append({"id": item_id, "ok": True, "status": 200})
    if records:
        try:
            await attention_dismissals.store().put_many(login, records, now)
        except attention_dismissals.DismissalsUnreadable as exc:
            return _error(503, CODE_ATTENTION_UNREADABLE, str(exc))
        what = "snoozed" if body.action == "snooze" else "dismissed"
        await _attention_note(login, [(i, what) for i in records], now)
    ok = sum(1 for r in results if r["ok"])
    out: dict[str, Any] = {"results": results, "succeeded": ok, "failed": len(results) - ok}
    if until is not None:
        out["until"] = attention_dismissals.iso(until)
    return out


@router.post(
    "/attention/review",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_review(
    request: Request,
    body: AttentionReview,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Review N: one chat on items from any sources (``/attention/batch`` stays one line).

    Per id: a personal Git item is refused, an item that is gone, dismissed, snoozed or has no
    Review is skipped, and an item another live chat holds is skipped and named (``skipped``).
    The key hashes the sorted eligible ids, so a second click returns the live chat. Nothing
    eligible answers 409 ``attention_batch_empty``; slots full answers 409 with the brief.
    Admins only.
    """
    _login, sources, can_chat = await _attention_viewer(request, user)
    if not can_chat:
        return _error(
            403,
            shared_accounts_routes.CODE_ADMIN_ONLY,
            "Only an OmniGent admin can start a chat on Needs you items; ask an admin to "
            "start it.",
        )
    ids = list(dict.fromkeys(body.ids))
    now = datetime.now(UTC)
    skipped: list[dict[str, Any]] = []
    candidates: list[str] = []
    for item_id in ids:
        if item_id.startswith("git-mine:"):
            skipped.append({"id": item_id, "why": attention.PERSONAL_REFUSAL})
        elif item_id.split(":", 1)[0] not in sources:
            skipped.append({"id": item_id, "why": "Not on the list for you; reload it."})
        else:
            candidates.append(item_id)
    if not candidates and all(i.startswith("git-mine:") for i in ids):
        return _error(422, CODE_ATTENTION_NO_ACTION, attention.PERSONAL_REFUSAL)
    readings = (
        await attention.read_sources(
            sorted({i.split(":", 1)[0] for i in candidates}), now, login=_login
        )
        if candidates
        else []
    )
    found = {item["id"]: (item, r) for r in readings for item in r.items}
    opened = await attention.open_items(
        _login, readings, now, assign=_assign_rules(request, user, can_chat)
    )
    open_ids = {i["id"] for i in opened}
    elsewhere = {i["id"] for i in opened if attention.assigned_elsewhere(i, _login)}
    eligible: list[dict[str, Any]] = []
    read_of: dict[str, attention.Reading] = {}
    for item_id in candidates:
        entry = found.get(item_id)
        if item_id in elsewhere:
            skipped.append({"id": item_id, "why": "Assigned to another admin."})
        elif entry is None or item_id not in open_ids:
            skipped.append({"id": item_id, "why": "Gone, dismissed or snoozed; reload the list."})
        elif "review" not in entry[0]["actions"]:
            skipped.append({"id": item_id, "why": "This kind has no Review chat."})
        else:
            eligible.append(entry[0])
            read_of[item_id] = entry[1]
    # A home brief and a failed-units rule never share a chat with text a stranger typed.
    clash = attention.review_conflicts(eligible)
    skipped += [{"id": i, "why": why} for i, why in clash.items()]
    eligible = [i for i in eligible if i["id"] not in clash]
    if not eligible:
        return _error(
            409,
            CODE_ATTENTION_BATCH_EMPTY,
            "None of these items can be reviewed (gone, dismissed, snoozed, no Review chat, or "
            "kept apart from the others); refresh the list.",
        )
    if any(i["source"] == "issues" for i in eligible):
        # review_conflicts left issues only when every item is one: the confined reviewer.
        started = await _start_issues_review(
            request, user, _login, eligible, ride_unparked=body.ride_unparked, now=now
        )
        return started if isinstance(started, JSONResponse) else {**started, "skipped": skipped}
    key = attention.review_key([i["id"] for i in eligible])
    holders = await _attention_holders(user)
    held_by = {holders[i["id"]].id: holders[i["id"]] for i in eligible if i["id"] in holders}
    kept = [i for i in eligible if i["id"] not in holders]
    skipped += [
        {
            "id": i["id"],
            "why": "A chat is already working on it.",
            "session_id": holders[i["id"]].id,
            "path": f"/c/{holders[i['id']].id}",
        }
        for i in eligible
        if i["id"] in holders
    ]
    if not kept:
        rows = await asyncio.to_thread(sessions.list_top_level)
        who = _acl_user(user)
        mine = await _own_session_ids(who)
        visible = rows if mine is None else [row for row in rows if row.id in mine]
        live = _live_session(visible, labels.ORCH_KEY, key)
        if live is not None and await _owns(live, who):
            return {**_existing(live), "key": key, "skipped": skipped}
        if len(held_by) == 1:
            return {**_existing(next(iter(held_by.values()))), "key": key, "skipped": skipped}
        return _error(
            409,
            CODE_ATTENTION_BATCH_EMPTY,
            "Every item already has a chat on it; open those chats instead.",
        )
    read_ats = [
        next((s.read_at for s in read_of[i["id"]].scopes if s.id == i["scope"]), None)
        for i in kept
    ]
    brief = attention.review_brief(kept, read_ats)
    model, effort = attention.batch_model(kept)
    extra = {labels.attention_key(n): item["id"] for n, item in enumerate(kept, start=1)}
    extra[labels.ATTENTION_BATCH] = str(len(kept))
    request_body = SessionRequest(
        title=attention.review_title(kept),
        brief=brief,
        standalone=True,
        key=key,
        model=model,
        effort=effort,
        ride_unparked=body.ride_unparked,
    )
    result = await _start_session(
        request,
        request_body,
        user,
        extra_labels=extra,
        brief_for_id=lambda sid: attention.with_session_id(brief, sid),
    )
    if isinstance(result, JSONResponse):
        if result.status_code == 409:
            payload = json.loads(result.body)
            if (payload.get("error") or {}).get("code") == CODE_SLOTS_FULL:
                payload["error"]["brief"] = brief
                return JSONResponse(status_code=409, content=payload)
        return result
    if not result.get("existing"):
        await _attention_note(
            _login, [(i["id"], "chat-started") for i in kept], now, result.get("session_id")
        )
    return {**result, "item_ids": [i["id"] for i in kept], "skipped": skipped}


@router.get("/attention/admins", response_model=None)
async def attention_admins(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The current OmniGent admins an item can be assigned to (the picker's list).

    OmniGent admins only: a box admin or anyone else gets 403. A list that cannot be read
    answers 503 and never a guess.
    """
    if refused := await _admin_only(request, user, "see who an item can be assigned to"):
        return refused
    admins = await attention_assign.current_admins(request, user)
    if admins is None:
        return _error(
            503, attention_assign.CODE_ADMINS_UNREADABLE, attention_assign.ADMINS_UNREADABLE
        )
    return {"admins": admins}


@router.post(
    "/attention/assign",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def attention_assign_post(
    request: Request,
    body: AttentionAssign,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Assign one open item to a current admin, or unassign it (``to`` null).

    OmniGent admins only, and the check is the server's own (a box admin gets 403), so a
    hidden button is not the gate. 404 when the item is not open in the caller's view (gone,
    dismissed or snoozed by them); 422 for a personal Git item and for an assignee who is not a
    current admin; 503 when the admins cannot be read or the log cannot be saved. Assigning to
    yourself is allowed. The answer is the item's new ``assigned`` value (``null`` after an
    unassign). The assignment ends by itself when the item is logged Done or leaves the list.
    """
    item_id = body.id
    if (refused := await _admin_only(request, user, "assign a Needs you item")) is not None:
        return refused
    login, sources, _ = await _attention_viewer(request, user)
    if item_id.split(":", 1)[0] not in sources:
        return _attention_missing(item_id)
    if item_id.startswith("git-mine:"):
        return _error(
            422,
            CODE_ATTENTION_NO_ACTION,
            "Items from your own Git repos are yours alone and cannot be assigned. Use Dismiss "
            "on this row.",
        )
    now = datetime.now(UTC)
    item, reading = await attention.find(item_id, sources, now, login=login)
    if item is None or (
        reading is not None
        and item_id not in {i["id"] for i in await attention.open_items(login, [reading], now)}
    ):
        return _attention_missing(item_id)
    if item.get("private"):
        return _error(
            422,
            CODE_ATTENTION_NO_ACTION,
            "This item is yours alone and cannot be assigned. Use Dismiss or Snooze on its row.",
        )
    if body.to is not None:
        admins = await attention_assign.current_admins(request, user)
        if admins is None:
            return _error(
                503, attention_assign.CODE_ADMINS_UNREADABLE, attention_assign.ADMINS_UNREADABLE
            )
        if body.to not in {a["id"] for a in admins}:
            return _error(
                422,
                ErrorCode.INVALID_INPUT,
                f"{body.to[:80]!r} is not a current OmniGent admin. Pick a name from the "
                "picker, or reload the list of admins.",
            )
    info = {
        "source": item["source"],
        "kind": item["kind"],
        "title": attention.log_title(item),
        "scope": item["scope"],
    }
    try:
        assigned = await attention_log.store().set_assigned(
            attention_log.key_for(item_id, login), body.to, login, now, info
        )
    except (attention_log.LogUnreadable, OSError) as exc:
        _logger.warning("attention: assignment not saved (%s)", type(exc).__name__)
        return _error(
            503,
            CODE_ATTENTION_UNREADABLE,
            "The assignment could not be saved: the activity log cannot be read or written. "
            "Ask an admin to check the server's data volume, then try again.",
        )
    _logger.info(
        "attention: %s %s %s%s",
        login,
        "assigned" if body.to else "unassigned",
        item_id[:120],
        f" to {body.to}" if body.to else "",
    )
    return {"id": item_id, "assigned": assigned}


@router.get("/attention/done", response_model=None)
async def attention_done(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    days: Annotated[int, Query(ge=1, le=7)] = 1,
) -> dict[str, Any]:
    """The Done log: items that left the list in the last *days* days (1 to 7).

    "Done" means no longer reported, which is not proof of a fix. Scoped like the list: a box
    admin sees Box health rows only, and a source whose card is off is left out. A log that
    cannot be read answers with ``unknown`` and no items, never an empty list that looks quiet.
    """
    login, sources, can_chat = await _attention_viewer(request, user)
    now = datetime.now(UTC)
    answer: dict[str, Any] = {
        "items": [],
        "events": [],
        "unknown": [],
        "read_at": attention_dismissals.iso(now),
    }
    if not sources:
        return answer
    snap = await attention_log.store().snapshot()
    if not snap.ok:
        answer["unknown"].append("The activity log could not be read")
        return answer
    snap = snap.without(await attention.private_ids())
    cutoff = now - timedelta(days=days)
    rows = [
        {k: d.get(k) for k in ("id", "source", "kind", "title", "done_at", "first_seen")}
        for d in snap.done
        if d.get("source") in sources and (attention_log.parse(d.get("done_at")) or now) >= cutoff
    ]
    rows.sort(key=lambda d: str(d["done_at"]), reverse=True)
    answer["items"] = rows[:ACTIVITY_ITEMS_MAX]
    answer["events"] = _attention_events(snap, login, sources, cutoff, now, assignments=can_chat)
    answer["more_items"], answer["more_events"] = _fit_done(
        answer, len(rows) - len(answer["items"])
    )
    return answer


#: Most Done rows one answer lists, whatever the window.
ACTIVITY_ITEMS_MAX = 300


def _fit_done(answer: dict[str, Any], already: int = 0) -> tuple[int, int]:
    """Drop events, then Done rows, from the tail until the answer fits the bridge.

    Returns ``(more_items, more_events)``: Done rows left out (*already* counts the ones the row
    cap took) and actions left out, kept apart because the page words them differently. Rows are
    newest first, so the tail is the oldest."""
    budget = git_center.SIZE_BUDGET
    cut = {"items": already, "events": 0}
    room = {"more_items": 1_000_000, "more_events": 1_000_000}
    for key in ("events", "items"):
        rows = answer[key]
        while rows and attention._units({**answer, **room}) > budget:
            rows.pop()
            cut[key] += 1
    return cut["items"], cut["events"]


#: Most actions the Done answer lists beside its Done entries.
ACTIVITY_EVENTS_MAX = 100


def _attention_events(
    snap: attention_log.Snapshot,
    login: str,
    sources: tuple[str, ...],
    cutoff: datetime,
    now: datetime,
    *,
    assignments: bool = True,
) -> list[dict[str, Any]]:
    """Newest-first events of the viewer's own sources since *cutoff*: ``{id, source, what, at,
    by, title}``. A personal Git item's events are the viewer's own only; the title is the one
    the log kept for the item, or empty."""
    titles = {i: row.get("title") or "" for i, row in snap.tracked.items()}
    titles.update({d["id"]: d.get("title") or "" for d in snap.done if d.get("id")})
    out = [
        {
            "id": item_id,
            "source": source,
            "what": event["what"],
            "at": event["at"],
            "by": event.get("by"),
            "title": titles.get(item_id, ""),
            **({"to": event["to"]} if event.get("to") else {}),
        }
        for item_id, source, at, event in attention_days.person_events(
            snap, login, sources, assignments=assignments
        )
        if cutoff <= at <= now
    ]
    out.sort(key=lambda e: str(e["at"]), reverse=True)
    return out[:ACTIVITY_EVENTS_MAX]


#: A viewer's time zone as the browser names it (``Europe/Berlin``).
_Zone = Annotated[str | None, Query(max_length=64)]
#: How many rows from the old end a follow-up read asks for (the ``more`` of the answer before).
_Oldest = Annotated[int | None, Query(ge=1, le=100_000)]


async def _activity_read(
    request: Request, user: str | None, tz: str | None
) -> tuple[dict[str, Any], attention_log.Snapshot | None, str, tuple[str, ...], bool, datetime]:
    """What the three Activity reads share: (the answer's frame, the log or ``None`` when there is
    nothing to read or it cannot be read, login, sources, may see assignments, now)."""
    login, sources, can_chat = await _attention_viewer(request, user)
    now = datetime.now(UTC)
    frame: dict[str, Any] = {
        "tz": attention_days.zone_of(tz)[1],
        "unknown": [],
        "read_at": attention_dismissals.iso(now),
    }
    if not sources:
        return frame, None, login, sources, can_chat, now
    snap = await attention_log.store().snapshot()
    if not snap.ok:
        frame["unknown"].append("The activity log could not be read")
        return frame, None, login, sources, can_chat, now
    snap = snap.without(await attention.private_ids())
    return frame, snap, login, sources, can_chat, now


@router.get("/attention/days", response_model=None)
async def attention_days_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    tz: _Zone = None,
) -> dict[str, Any]:
    """How much happened on each of the last 7 days (:mod:`ae_omni_policies.attention_days`).

    ``days``, newest first: ``{day, things: {source: n}, left, you, others}``. ``tz`` names the
    zone the days are in: the one asked for, or UTC when that is missing or unknown. A log that
    cannot be read answers ``unknown`` and no days, never seven quiet ones. ``me`` is the caller,
    so the page can say "You" in an item's history, and ``view`` changes with what the caller may
    see, so it never keeps rows read under other rules when the totals happen to be equal.
    """
    frame, snap, login, sources, can_chat, now = await _activity_read(request, user, tz)
    zone = attention_days.zone_of(tz)[0]
    days = (
        attention_days.counts(snap, login, sources, now, zone, assignments=can_chat)
        if snap
        else []
    )
    view = " ".join([*sorted(sources), *(["assignments"] if can_chat else [])])
    return {**frame, "me": login, "view": view, "days": days}


@router.get("/attention/days/rows", response_model=None)
async def attention_day_rows(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    day: Annotated[date_type, Query()],
    tz: _Zone = None,
    oldest: _Oldest = None,
) -> dict[str, Any] | JSONResponse:
    """The things that left the list on one of those days, one row each, newest first.

    ``more`` counts the rows that did not fit; ``oldest=<more>`` reads them, as long as ``rev``
    stays the same.
    """
    frame, snap, login, sources, _can_chat, now = await _activity_read(request, user, tz)
    zone = attention_days.zone_of(tz)[0]
    if day.isoformat() not in attention_days.window(now, zone):
        return _error(
            422,
            "attention_day_out_of_range",
            "That day is not one of the last 7. Read the days again and pick one of them.",
        )
    rows = attention_days.day_rows(snap, login, sources, day, zone) if snap else []
    return attention_days.fit({**frame, "day": day.isoformat()}, rows, oldest)


@router.get("/attention/days/actions", response_model=None)
async def attention_day_actions(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    tz: _Zone = None,
    oldest: _Oldest = None,
) -> dict[str, Any]:
    """What people did to items on the last 7 days, newest first; ``mine`` marks the caller's own.

    ``chat`` names the session a "chat started" row started, on a chat the caller may open.
    ``more`` counts the rows that did not fit; ``oldest=<more>`` reads them.
    """
    frame, snap, login, sources, can_chat, now = await _activity_read(request, user, tz)
    zone = attention_days.zone_of(tz)[0]
    rows = (
        attention_days.action_rows(snap, login, sources, now, zone, assignments=can_chat)
        if snap
        else []
    )
    answer = attention_days.fit(frame, rows, oldest)
    return {**answer, "rows": await _own_chats_only(answer["rows"], user)}


async def _openable_chats(ids: set[str], user: str | None) -> set[str]:
    """Those of the sessions *ids* the caller may open, by the rule the list's "chat on it" uses
    (:func:`_attention_holders`): they own it, and a grant somebody else gave does not count. An
    archived chat still opens, so it stays in; a deleted one, or one that cannot be looked up, is
    out, and the history it stands in is still answered."""
    who = _acl_user(user)

    def may_open(sid: str) -> bool:
        try:
            if who is not None and _owner_identity.owner(sid) != who:
                return False
            return get_conversation_store().get_conversation(sid) is not None
        except Exception as exc:  # noqa: BLE001 (no button, never a failed history)
            _logger.warning("attention: chat %s could not be looked up (%r)", sid[:80], exc)
            return False

    return await asyncio.to_thread(lambda: {sid for sid in ids if may_open(sid)}) if ids else set()


async def _own_chats_only(rows: list[dict[str, Any]], user: str | None) -> list[dict[str, Any]]:
    """*rows* (events) without the ``chat`` of a session the caller may not open."""
    mine = await _openable_chats({str(r["chat"]) for r in rows if r.get("chat")}, user)
    return [
        r if r.get("chat") in mine else {k: v for k, v in r.items() if k != "chat"} for r in rows
    ]


@router.get("/attention/history", response_model=None)
async def attention_history(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    id: Annotated[str, Query(min_length=3, max_length=300)],
) -> dict[str, Any] | JSONResponse:
    """One item's events (first seen, dismissed, snoozed, woke, restored, chat started, done)
    (assigned and unassigned too, an assignment's event naming its ``to``) and ``first_seen``. A
    started chat's event names it as ``chat`` to whoever may open it. ``more`` counts the older
    events that did not fit.
    404 for an id outside the caller's sources; ``unknown`` when the log
    cannot be read."""
    login, sources, can_chat = await _attention_viewer(request, user)
    if id.split(":", 1)[0] not in sources:
        return _attention_missing(id)
    if id.split(":", 1)[0] in admin_cards.off_sources():
        return _attention_missing(id)  # a card now off leaves its items out here as in /done
    snap = (await attention_log.store().snapshot()).without(await attention.private_ids())
    key = attention_log.key_for(id, login)
    # Only an item the caller can see: with a row in the log under a key that is theirs (a Done
    # item keeps its history), else in their current read (open, dismissed or snoozed). The log is
    # checked first so most calls start no source read. An invented id, or another login's
    # personal item, is a 404, never an empty history.
    if not (snap.ok and key in snap.items):
        listed, _reading = await attention.find(id, sources, datetime.now(UTC), login=login)
        if listed is None:
            return _attention_missing(id)
    if not snap.ok:
        return {"id": id, "first_seen": None, "events": [], "unknown": True}
    events = snap.events(key)
    if not can_chat:
        events = [
            e for e in events if e.get("what") not in attention_days.ASSIGN_EVENTS
        ]  # no assignee for a box admin
    events = await _own_chats_only(events, user)
    return attention_days.fit_history({"id": id, "first_seen": snap.first_seen(key)}, events)


@router.get("/decision", response_model=None)
async def decision_view(
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any]:
    """Whether the Decision-1 judge model is on for the caller, and why not (``decision_status``).

    Added 2026-11-07 for the Admin Center's Decision model card and for the MCP server, which
    hides ``advise_preset`` and ``ask_judge`` unless ``available`` is true. Signed in, not
    admin only: an owner's agents read it as that owner. Numbers and labels only, cached 60 s.
    """
    return await asyncio.to_thread(decision_status.status, user)


@router.get("/decision/report", response_model=None)
async def decision_report_view(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    days: Annotated[int, Query(ge=1, le=30)] = 7,
) -> dict[str, Any] | JSONResponse:
    """Counts and ratios from the Decision-1 shadow log (``decision_report``), admin only.

    Added 2026-11-13. Shadow lines carry a session id but no owner, so the route is limited to
    OmniGent admins instead of looking up each session's owner. The answer holds numbers and
    enum labels only: no session id, title, hash or text.
    """
    denied = await _admin_only(request, user, "read the Decision-1 report")
    if denied is not None:
        return denied
    return await asyncio.to_thread(decision_report.report, days)


@router.get("/databricks", response_model=None)
async def databricks_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """The Databricks workspace's warehouses and spend (:mod:`.databricks`).

    Always a 200: a listing that fails rides in ``error``. With no credential,
    ``note`` says how to turn the section on. Starts a background spend
    reading only when the warehouse it runs on is already RUNNING and the last
    attempt is stale; it never starts a warehouse. Admin only (2026-10-28), a read
    can wake billing; ``can_act`` as on ``/fabric``.
    """
    if (refused := await _admin_only(request, user, "see the Databricks warehouses")) is not None:
        return refused
    if admin_cards.all_off("compute", "credit"):
        return admin_cards.off_answer("compute")
    return {**await databricks.overview(), "can_act": True}


async def _databricks_action(
    request: Request, warehouse_id: str, action: databricks.Action, user: str | None
) -> dict[str, Any] | JSONResponse:
    if user is None:
        return _error(
            401,
            ErrorCode.UNAUTHORIZED,
            "Starting or stopping a Databricks warehouse needs a signed-in user. "
            "Sign in again, then retry.",
        )
    # A running warehouse bills, so admin only (2026-10-22, public issue 4).
    if (
        refused := await _admin_only(request, user, f"{action} a Databricks warehouse")
    ) is not None:
        return refused
    ws = databricks.workspace()
    if ws is None:
        return _databricks_not_configured()
    if not databricks.WAREHOUSE_ID.match(warehouse_id):
        return _not_found(
            f"No Databricks warehouse has the id {warehouse_id!r} here; an id is 16 hex "
            "characters, as the page lists them."
        )
    try:
        row = await databricks.act(ws, warehouse_id, action)
    except databricks.DatabricksError as exc:
        _logger.warning("databricks %s on %s failed for %s: %s", action, warehouse_id, user, exc)
        return _databricks_failure(exc)
    _logger.info("databricks %s on %s: %s for %s", action, warehouse_id, row["state"], user)
    return row


@router.post(
    "/databricks/warehouses/{warehouse_id}/start",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def databricks_start(
    request: Request, warehouse_id: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Start one warehouse; it bills until it auto stops. Never retried.

    404 for an id the workspace does not list, 409 without a credential, a
    Databricks failure 502 and its timeout 504, each with a sentence that names
    no secret. Answers the warehouse's row after the call.
    """
    return await _databricks_action(request, warehouse_id, "start", user)


@router.post(
    "/databricks/warehouses/{warehouse_id}/stop",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def databricks_stop(
    request: Request, warehouse_id: str, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Stop one warehouse; otherwise as :func:`databricks_start`."""
    return await _databricks_action(request, warehouse_id, "stop", user)


@router.post(
    "/databricks/spend/refresh",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def databricks_refresh(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Read spend now, in the background; a query on a stopped warehouse wakes it.

    Answers the ``spend`` object (``reading`` while it runs; a refresh during a
    reading joins it). 409 without a credential or a serverless warehouse to
    read on; the listing's failure 502 or 504.
    """
    if user is None:
        return _error(
            401,
            ErrorCode.UNAUTHORIZED,
            "Reading Databricks spend needs a signed-in user. Sign in again, then retry.",
        )
    # The read can wake a stopped warehouse, so admin only (2026-10-22, public issue 4).
    if (refused := await _admin_only(request, user, "refresh Databricks spend")) is not None:
        return refused
    ws = databricks.workspace()
    if ws is None:
        return _databricks_not_configured()
    try:
        spend = await databricks.refresh(ws, databricks.credit())
    except databricks.DatabricksError as exc:
        _logger.warning("databricks spend refresh failed for %s: %s", user, exc)
        return _databricks_failure(exc)
    _logger.info("databricks spend refresh on %s for %s", spend["warehouseId"], user)
    return spend


# ── Admin Center cards (2026-11-07, card setup; admin_cards.py) ─────────────────────────────


class _CardSwitch(BaseModel):
    """The body of ``POST /cards/state``: one card, on or off, and the revision it was based on."""

    model_config = ConfigDict(extra="forbid")

    id: StrictStr = Field(max_length=40)
    on: bool
    revision: StrictInt = Field(ge=0)


@router.get("/cards", response_model=None)
async def cards_view(
    request: Request, user: Annotated[str | None, Depends(require_ae_user)]
) -> dict[str, Any] | JSONResponse:
    """Every card this server shows, whether it is on, and what is set up; admins only.

    Setup status is presence only ("set" or "missing"): no value of any field, secret or not,
    is ever returned. A damaged state file reads as ``state_ok`` false with the defaults.
    """
    if (refused := await _admin_only(request, user, "see the card settings")) is not None:
        return refused
    # The Git setup shows whether the GitHub App is installed on each company account; ask
    # GitHub for any not cached yet (bounded, never raising) before the answer is built.
    await github_app.warm(
        await asyncio.to_thread(git_center.company_owners), api_url=git_center.Settings().api_url
    )
    return await asyncio.to_thread(admin_cards.view)


@router.post(
    "/cards/state",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def cards_switch(
    request: Request,
    body: _CardSwitch,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Turn a card on or off for everyone on this server; an admin in a browser only.

    A stale ``revision`` answers 409 with the current state. A private card the server did not
    opt in to answers 404, as an id that does not exist.
    """
    if (refused := await _admin_only(request, user, "turn a card on or off")) is not None:
        return refused
    if not admin_cards.exists(body.id):
        return _error(404, admin_cards.CODE_UNKNOWN_CARD, "No card has that id.")
    who = (user or "").strip() or "local"
    try:
        snapshot = await asyncio.to_thread(
            admin_cards.store().set_on, body.id, body.on, who, body.revision
        )
    except admin_cards.CardsConflict as conflict:
        return _error(
            409,
            admin_cards.CODE_CONFLICT,
            "The cards were changed elsewhere; the list below is what is saved now.",
            current=admin_cards.view(snap=conflict.state),
        )
    except admin_cards.CardsUnreadable as exc:
        return _error(503, admin_cards.CODE_UNREADABLE, str(exc))
    except admin_cards.CardsSaveError as exc:
        return _error(500, admin_cards.CODE_NOT_SAVED, str(exc))
    return admin_cards.view(snap=snapshot)


class _CardSettings(BaseModel):
    """The body of ``POST /cards/settings``: values typed for one card, and the revision.

    ``values`` maps a variable name to its new text, or ``null`` to clear the saved value. Its
    members are checked in the handler, not by pydantic, because pydantic's own 422 echoes the
    offending input and a pasted value must never be echoed back (2026-11-07).
    """

    model_config = ConfigDict(extra="forbid")

    id: StrictStr
    values: dict[str, Any]
    revision: StrictInt = Field(ge=0)


_SETTINGS_FIELDS_MAX = 20


def _settings_problems(
    card: admin_cards.Card, values: dict[str, Any]
) -> tuple[dict[str, admin_cards.Field_], dict[str, str | None], JSONResponse | None]:
    """Check each name and value; the first problem comes back as the answer to send."""
    by_env = {item.env: item for item in card.fields}
    items: dict[str, admin_cards.Field_] = {}
    changes: dict[str, str | None] = {}
    if not values or len(values) > _SETTINGS_FIELDS_MAX:
        return items, changes, _error(422, "invalid_settings", "Send between 1 and 20 settings.")
    for name, raw in values.items():
        shown = name[:60]
        item = by_env.get(name)
        if item is None:
            return (
                items,
                changes,
                _error(422, "unknown_setting", f"{shown!r} is not a setting of this card."),
            )
        if not item.editable:
            where = (
                "Set on the host, in config/host.env."
                if item.host
                else "Set it in the server's environment."
            )
            return (
                items,
                changes,
                _error(422, "not_editable", f"{name} cannot be changed here. {where}"),
            )
        if raw is not None and not isinstance(raw, str):
            return items, changes, _error(422, "invalid_setting", f"{name} must be text or null.")
        items[name] = item
        try:
            changes[name] = None if raw is None else card_config.normalize(item, raw)
        except card_config.InvalidValue as exc:
            return items, changes, _error(422, "invalid_setting", f"{name} {exc}")
    return items, changes, None


@router.post(
    "/cards/settings",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def cards_settings(
    request: Request,
    body: _CardSettings,
    user: Annotated[str | None, Depends(require_browser_caller)],
) -> dict[str, Any] | JSONResponse:
    """Save or clear the non-secret settings of one card; an admin in a browser only.

    Refused: an unknown card or a private one this server did not name (404); a field that is
    not editable (422, naming it); a field the server's environment sets (409, the environment
    wins); a bad value (422, stating the rule). A stale ``revision`` answers 409 with the
    current state. The log line names the card, the variables and the login, never a value.
    """
    if (refused := await _admin_only(request, user, "change a card's settings")) is not None:
        return refused
    if not admin_cards.exists(body.id):
        return _error(404, admin_cards.CODE_UNKNOWN_CARD, "No card has that id.")
    card = admin_cards.BY_ID[body.id]
    items, changes, problem = _settings_problems(card, body.values)
    if problem is not None:
        return problem
    for name, item in items.items():
        if admin_cards.field_source(item, os.environ, None) == "env":
            return _error(
                409,
                "set_in_environment",
                f"{name} is set in the server's environment; change it there.",
            )
    # An area may keep a setting that guards its private issues to one login.
    if why := areas.setting_refusal(items, user):
        return _error(403, ErrorCode.FORBIDDEN, why)
    if body.id == "credit":
        # The window is checked on the values that would be in effect after this save.
        def effective(name: str) -> str | None:
            return changes[name] if name in changes else card_config.value(name)

        try:
            card_config.check_credit_window(
                effective("AE_DATABRICKS_CREDIT_START"), effective("AE_DATABRICKS_CREDIT_END")
            )
        except card_config.InvalidValue as exc:
            return _error(422, "invalid_setting", f"AE_DATABRICKS_CREDIT_START {exc}")
    who = (user or "").strip() or "local"
    try:
        snapshot = await asyncio.to_thread(
            admin_cards.store().set_settings, body.id, changes, who, body.revision
        )
    except admin_cards.CardsConflict as conflict:
        return _error(
            409,
            admin_cards.CODE_CONFLICT,
            "The cards were changed elsewhere; the list below is what is saved now.",
            current=admin_cards.view(snap=conflict.state),
        )
    except admin_cards.CardsUnreadable as exc:
        return _error(503, admin_cards.CODE_UNREADABLE, str(exc))
    except admin_cards.CardsSaveError as exc:
        return _error(500, admin_cards.CODE_NOT_SAVED, str(exc))
    if snapshot["revision"] != body.revision:  # a no-op save changed nothing to forget
        await asyncio.to_thread(card_config.invalidate, body.id)
    return admin_cards.view(snap=snapshot)


# Consumed by ``create_app(debug_router_modules=...)``. The shared Claude accounts
# (2026-10-20) are a router of their own: their token route reads identity itself,
# without the cookie, so it cannot sit behind this router's blanket dependency.
DEBUG_ROUTERS: list[tuple[APIRouter, str, list[str]]] = [
    (router, "/v1/ae", ["ae"]),
    # No routes: its lifespan guards upstream's tracked pull request route and runs the
    # one-time Git mode default for existing chats (2026-12-11).
    (git_mode_guard.lifespan_router, "", ["ae"]),
    (shared_accounts_routes.router, "/v1/ae", ["ae"]),
    # Switch a chat's Claude login in place, or every open chat's (2026-10-27).
    (claude_account.router, "/v1/ae", ["ae"]),
    # The co-host's livestream schedule page, on its own host and sign-in (2026-12-11).
    (streams_site.router, streams_site.PREFIX, ["ae-streams"]),
    # No routes: included for its lifespan, which runs the merge watcher (2026-10-21).
    (merge_watch.lifespan_router, "", ["ae"]),
    # No routes: runs the queued Compact on the server (2026-11-06).
    (compact_queue.lifespan_router, "", ["ae"]),
    # No routes: posts the answers the owner queued, one message per chat, when it is idle
    # (round 4, 2026-12-11).
    (answer_queue.lifespan_router, "", ["ae"]),
    # No routes: keeps the card of each message the slot limit asked about and releases it once
    # (2026-12-17).
    (held_messages.lifespan_router, "", ["ae"]),
    # No routes: posts the start card notes a restart cut off (PR 964 fix round 1, 2026-12-18).
    (start_notes_lifespan_router, "", ["ae"]),
    # No routes: turns waiting Social items into tasks, or logs what it would (2026-12-31).
    (reminders.lifespan_router, "", ["ae"]),
    # No routes: fires the one-time wake-ups chats set with schedule_wakeup (2026-12-15).
    (wakeups.lifespan_router, "", ["ae"]),
    # No routes: expires secret requests and tells each chat how its own ended (2026-12-16).
    (secret_request.lifespan_router, "", ["ae"]),
    # No routes: expires access requests, looks up running jobs, checks the broker's log
    # (2026-12-24).
    (access_request.lifespan_router, "", ["ae"]),
    # No routes: included for its lifespan, which wakes an idle lead
    # when its child's prompt is answered (2026-10-28).
    (child_wake.lifespan_router, "", ["ae"]),
    # No routes: records the owner's pick on a master chat pop-up, the proof a relayed answer
    # was his own click (2026-11-27).
    (owner_confirm.lifespan_router, "", ["ae"]),
    # No routes: writes an allowed chat pair on the owner's own click on the Send card, and
    # drops the pairs of archived chats (2027-01-01).
    (chat_pairs.lifespan_router, "", ["ae"]),
    # No routes: keeps a Stop's background shell count as a label, and posts the note
    # auto-resume sends when a host restart killed those shells (2026-11-23).
    (background_shells.lifespan_router, "", ["ae"]),
    # No routes: adds up the time each chat's own turns ran, and files the rabbit hole card at
    # a turn end (2026-12-17).
    (work_check.lifespan_router, "", ["ae"]),
    # No routes: pushes a finished child's report into its lead (2026-12-02).
    (report_push.lifespan_router, "", ["ae"]),
    # No routes: loads the Azure card's saved reading at boot (2026-10-22).
    (azure_cost.lifespan_router, "", ["ae"]),
    # No routes: seeds the cost targets and runs their hourly check (2026-10-25).
    (cost_targets.lifespan_router, "", ["ae"]),
    # No routes: the five-minute cleanup of Needs you dismissals (2026-11-03).
    (attention.lifespan_router, "", ["ae"]),
    # No routes: looks every 30 s whether the box host is connected, for its Needs you card
    # (2026-12-23).
    (host_presence.lifespan_router, "", ["ae"]),
    # No routes: archives chats left in reference for ten minutes (2026-10-24).
    (auto_archive.lifespan_router, "", ["ae"]),
    (checkin_sweep.lifespan_router, "", ["ae"]),
    # No routes: writes the preset run log when a lead's run ends (2026-10-24).
    (preset_runs.lifespan_router, "", ["ae"]),
    # No routes: nudges a top-level chat past its context threshold to hand off (2026-10-29).
    (lead_handoff.lifespan_router, "", ["ae"]),
    # No routes: sums each family's spend every 15 minutes for the Family cost card (2026-10-29).
    (family_cost.lifespan_router, "", ["ae"]),
    # No routes: tells working native sessions about a coming deploy and wakes the ones that
    # stopped for it afterwards (2026-11-27).
    (deploy_wrapup.lifespan_router, "", ["ae"]),
    # No routes: ends a chat's deploy hold when that chat goes idle, closes or fails (2026-12-11).
    (deploy_hold_release.lifespan_router, "", ["ae"]),
    # No routes: asks a chat once whether a step it has held for the user a day is still
    # needed (2026-12-10).
    (waiting_nudge.lifespan_router, "", ["ae"]),
    # No routes: tells a chat once when its last reply lists more questions than it has open
    # cards and pop-ups (2026-12-21).
    (question_guard.lifespan_router, "", ["ae"]),
    # No routes: posts the morning brief prompt into each master chat on weekdays (2026-11-28).
    (master_notes.lifespan_router, "", ["ae"]),
]

__all__ = [
    "DEBUG_ROUTERS",
    "GATE_REPLY_TEXT",
    "GateReply",
    "KeepAwakeRequest",
    "LinkRequest",
    "MergeRequest",
    "ParkRequest",
    "router",
]
