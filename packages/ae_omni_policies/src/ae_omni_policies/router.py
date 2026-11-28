"""The ``/v1/ae`` routes: health, capacity, the Parking Lot, gate replies, Your move, plan limits,
pull request cards, Fabric capacities, Databricks warehouses and spend, the deploy hold, the box
host's reconnect, the server's secrets by name.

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
import collections
import contextlib
import functools
import hashlib
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime, timedelta
from datetime import date as date_type
from typing import Annotated, Any, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, Response
from omnigent.entities.conversation import Conversation
from omnigent.errors import ErrorCode, OmnigentError
from omnigent.inner import ae_roles
from omnigent.onboarding.claude_accounts import CLAUDE_ACCOUNT_LABEL_KEY
from omnigent.runtime import get_agent_store, get_conversation_store, pending_inputs
from omnigent.server.auth import RESERVED_USER_LOCAL, resolve_auth_header
from omnigent.server.routes._content_type import require_json_content_type
from omnigent.server.routes._origin import require_trusted_origin
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from ae_omni_policies import (
    __version__,
    admin_cards,
    agent_judge,
    approval_summary,
    attention,
    attention_assign,
    attention_dismissals,
    attention_log,
    auto_archive,
    azure_cost,
    background_shells,
    box_health,
    box_health_cleanup,
    card_config,
    card_secrets,
    child_wake,
    claude_account,
    compact_queue,
    cost_targets,
    databricks,
    decision_advisor,
    decision_report,
    decision_status,
    deploy_hold,
    deploy_now,
    deploy_wrapup,
    escalation,
    fabric,
    family_cost,
    git_center,
    git_personal,
    git_tokens,
    github,
    hold_end,
    home_security,
    host_relink,
    labels,
    lead_handoff,
    limits,
    master_alerts,
    master_chat,
    master_notes,
    master_seen,
    merge_watch,
    model_log,
    model_watch,
    newer_models,
    owner_confirm,
    pr_compliance,
    pr_deploy,
    preset_log,
    preset_review,
    preset_runs,
    preset_stats,
    preset_suggestions,
    prs,
    relay,
    release,
    role_prefs,
    secret_alerts,
    secret_owners,
    secrets_health,
    secrets_meta,
    sessions,
    shared_accounts,
    shared_accounts_routes,
    sidebar_prefs,
    slot_cap,
    slot_limit,
    social,
    social_made,
    social_visual,
    spawn_role,
    tts,
    vault_inventory,
    voice_log,
    your_move,
)
from ae_omni_policies.auth import require_ae_user, require_browser_caller
from ae_omni_policies.notes import resume_block_from_notes
from ae_omni_policies.swr import SwrCache
from ae_omni_policies.taskstore import (
    ParkFields,
    ReminderFields,
    Settings,
    TaskStoreClient,
    TaskStoreError,
    issue_url_of,
)

_logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_ae_user)])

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


class DeployNowPrepare(BaseModel):
    """``POST /v1/ae/deploy/now/prepare``: the tag, and whether a failure backoff may apply."""

    model_config = ConfigDict(extra="forbid")

    tag: str = Field(min_length=1, max_length=60)
    #: Read on the host by the connector; ``True`` (the default) opens a ticket.
    backoff: bool = True


class LinkRequest(BaseModel):
    """``POST /v1/ae/lot/{task_id}/link``: the worker's ``link_issue`` inputs, minus the id."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1)
    label: str = "GitHub issue"


class CompleteRequest(BaseModel):
    """``POST /v1/ae/lot/{task_id}/complete``: how the work ended, and what to say on the issue."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["done", "dropped"] = "done"
    summary: str = ""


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
    holds a slot, 2026-09-25). ``unlabelled_running`` catches sessions the slot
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
    by_status: dict[str, list[dict[str, Any]]] = {
        "working": [],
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
            by_status["working" if held else "blocked"].append(row)
        elif item.status in by_status:
            by_status[item.status].append(item.as_dict())
        elif item.status is None and item.live_status == "running":
            by_status["unlabelled_running"].append(item.as_dict())
    # The counts above are the box's; the rows are the caller's (2026-10-28): a title and a
    # NEXT line say what someone is working on, which another user must not read.
    slots_used = sum(1 for row in by_status["working"] if helpers or not row["helper"])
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
        "now": local_now.isoformat(timespec="seconds"),
        "today": local_now.date().isoformat(),
        "timezone": settings.tz,
        **by_status,
    }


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
    return deploy_hold.view(reading).model_dump()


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

    With ``"via": "master_chat"`` (2026-11-27) the caller needs a registered master chat and a
    hold that already runs past the asked time is left as it is (answered ``changed`` false);
    a replaced hold that still ran is remembered in the new one's ``covers``.
    """
    if (refused := await _admin_only(request, user, "hold deploys")) is not None:
        return refused
    who = (user or "").strip() or "local"
    via_master = body.via == deploy_hold.VIA_MASTER
    if via_master and await _find_master(user) is None:
        return _error(409, ErrorCode.CONFLICT, _NO_MASTER_FOR_HOLD)
    try:
        if via_master:
            hold, running = await asyncio.to_thread(
                deploy_hold.store().set_via_master, body.hours, who
            )
        else:
            hold, running = await asyncio.to_thread(deploy_hold.store().set, body.hours, who), None
    except deploy_hold.DeployHoldSaveError as exc:
        _logger.warning("deploy hold for %sh by %s not saved: %s", body.hours, who, exc)
        return _error(500, deploy_hold.CODE_NOT_SAVED, str(exc))
    if hold is None:
        assert running is not None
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


@router.post(
    "/deploy/resume",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def deploy_hold_resume(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """End the deploy hold now; idempotent, any body is ignored; admins only.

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
        return _error(500, deploy_hold.CODE_NOT_SAVED, str(exc))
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
        return _error(500, deploy_hold.CODE_NOT_SAVED, str(exc))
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
        return answer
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
    from omnigent.server.permissions import check_session_access

    store = _permission_store()
    if store is None:
        return False
    return check_session_access(user, session_id, LEVEL_OWNER, store, get_conversation_store())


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
    sugs, reviews = await asyncio.to_thread(
        preset_suggestions.store().list_for, None if all else who
    )
    return {"suggestions": [preset_suggestions.public(s, who) for s in sugs], "reviews": reviews}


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


PRESET_ISSUE_REPO_ENV = "AE_PRESET_ISSUE_REPO"
# Private on purpose: a suggestion names internal run numbers, never the public repo.
DEFAULT_PRESET_ISSUE_REPO = "analyticendeavors/omnigent-ae"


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
    repo = (os.environ.get(PRESET_ISSUE_REPO_ENV) or "").strip() or DEFAULT_PRESET_ISSUE_REPO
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
    return await your_move.build(fresh=fresh, user=_acl_user(user), admin=admin)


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
    """Finish a parked task: mark it done (or dropped), then close its linked issue.

    Why (2026-09-28): the resumed session used to rely on ``Closes <issue>``
    in its pull request, which GitHub only honours on a merge into the default
    branch; a merge into ``dev`` left both open. The task moves first because
    it is the system of record; a failed issue close is an outcome with the
    sync as its fallback, not an error. Admin only (2026-10-28).
    """
    if (refused := await _admin_only(request, user, "use the Parking Lot")) is not None:
        return refused
    settings = Settings.from_env()
    if not settings.configured:
        return _not_configured(settings)
    async with TaskStoreClient(settings) as client:
        outcome = await client.complete(task_id, body.status)
    forget_lot()
    if outcome["outcome"] != "completed":
        return outcome
    issue = outcome.pop("issue_url")
    outcome["issue"] = {"url": issue, "closed": False, "note": "The task links no issue."}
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
        failure = None if posted.status_code < 300 else f"{posted.status_code} {posted.text[:200]}"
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


def reset_master_chat_view() -> None:
    """Drop the cached GET answers and the per-caller locks (tests)."""
    _MASTER_VIEW.clear()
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


@router.get("/master-chat")
async def master_chat_view(
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any]:
    """The owner's master chat id and how many sessions wait on the owner (the sidebar row).

    ``waiting`` comes from the same function the your-move route uses for its sessions part
    (:func:`your_move.sessions_source`), and is ``None`` when that read fails. The page polls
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
        part = await your_move.sessions_source(now, _acl_user(user))
        waiting = len(part["items"])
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


# ── sessions the orchestrator starts ─────────────────────────────────────

# Statuses a retry reuses instead of starting a duplicate: the session is
# still the live piece of work (unset means created a moment ago, before the
# slot cap or the create's own label placed it). Review, parked and reference
# are finished or shelved, so asking again starts a fresh session.
_LIVE_STATUSES = (None, labels.WORKING, labels.BLOCKED)


def _live_session(rows: list[Conversation], key: str, value: str) -> Conversation | None:
    """The newest top-level session labelled *key* = *value* that is still live."""
    for conv in rows:
        if labels.label(conv.labels, key) == value and labels.status_of(conv.labels) in (
            _LIVE_STATUSES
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
    workspace: str | None = Field(default=None, min_length=1, max_length=1024)
    host: str | None = Field(default=None, min_length=1, max_length=200)
    key: str | None = Field(default=None, min_length=1, max_length=_KEY_MAX)
    repo: str | None = Field(default=None, min_length=3, max_length=200)
    branch: str | None = Field(default=None, min_length=1, max_length=200)
    orchestrator: str | None = Field(default=None, min_length=1, max_length=100)
    ride_unparked: bool = False
    # Role routing (2026-10-24): the role fills model and effort from the caller's preset;
    # explicit model or effort win.
    role: Literal["lead", "planner", "reviewer", "builder", "helper"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=200)
    # "ultra" only for a Codex session; create_session rejects it for any other harness.
    effort: Literal["low", "medium", "high", "xhigh", "max", "ultra"] | None = None
    preset: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    # A chat of its own for the owner (a handoff, 2026-10-25): no family, its own slot, role
    # ``lead`` on ``preset``; ``orchestrator`` is then only the opener.
    standalone: bool = False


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


class ReviewReportPost(BaseModel):
    """``POST /v1/ae/sessions/{id}/review-report``: what a lead's final review found."""

    model_config = ConfigDict(extra="forbid")

    reviewers_run: int = Field(ge=0, le=20)
    findings_returned: int = Field(ge=0, le=10000)
    findings_fixed: int = Field(ge=0, le=10000)
    call_id: str | None = Field(default=None, min_length=1, max_length=100)
    # Reviewer persona ids this round ran (2026-11-06): labels the round in the run log.
    personas: list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]] | None = Field(
        default=None, max_length=20
    )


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
            insights_on=insights_on,
            lead_now=(lead_status, preset_runs._time(conv, "updated_at")),
        )
    )
    return {"ok": True, "session_id": lead_id, **result}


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
                if isinstance(block, dict) and isinstance(block.get("text"), str)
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
    if body.effort == "ultra" and spawn_role._harness_of(conv) != "codex":
        return _error(
            422, ErrorCode.INVALID_INPUT, "ultra effort is only for a Codex session; use max"
        )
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
    working = sessions.working_sessions(rows)
    return {
        "limit": limit,
        "slots_used": sessions.slots_held(
            working, helpers_count=helpers, by_id={row.id: row for row in rows}
        ),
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
    return await _start_session(request, body, user)


async def _start_session(
    request: Request,
    body: SessionRequest,
    user: str | None,
    *,
    handoff_from: str | None = None,
    extra_labels: dict[str, str] | None = None,
) -> dict[str, Any] | JSONResponse:
    """:func:`start_session`'s work.

    :param extra_labels: More labels for the new session (the Needs you item it works on,
        2026-11-03); they never override the ``ae.*`` labels the create sets itself.

    :param handoff_from: The lead this session takes over from (lead handoff, 2026-10-29). Its
        family (the lead and the sessions it started) is left out of the slot count, because the
        handoff frees those slots in the same step, and the new session starts on its Claude login
        before the brief is posted.
    """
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
    if live is not None:
        return _existing(live) | {"key": key} | note
    parent = labels.orch_parent({labels.ORCH: body.orchestrator} if body.orchestrator else None)
    # A family rides in its lead's slot, so only a session the caller owns can lead it.
    if parent is not None and not await _may_write_session(user, parent):
        parent = None
    # A standalone chat leads its own family; its opener only lends a session-role model.
    opener = parent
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
            model=body.model,
            effort=body.effort,
            preset=body.preset or role_prefs.DEFAULT_PRESET,
        )
    if spawn.effort == "ultra" and spawn.harness != "codex":
        if body.effort == "ultra":
            return _error(
                422, ErrorCode.INVALID_INPUT, "ultra effort is only for a Codex session; use max"
            )
        # Not asked for by name (a role's setting carried it): start at max instead of failing.
        spawn.effort = "max"
    body = body.model_copy(update={"harness": spawn.harness})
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
        held, full, working, pending = slot_cap.reserve(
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
        now = time.time()
        shown = [conv for conv in working if mine is None or conv.id in mine]
        others = len(working) - len(shown)
        holders = sessions.held_keys(
            working, helpers_count=helpers, by_id={row.id: row for row in rows}
        )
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
                used=sessions.slots_held(
                    working, helpers_count=helpers, by_id={row.id: row for row in rows}
                ),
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
        )
        return created | note if isinstance(created, dict) else created
    finally:
        slot_cap.release(hold)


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
) -> dict[str, Any] | JSONResponse:
    try:
        agent = await _resume_agent(request, HARNESS_AGENTS[body.harness])
        host = await _resume_host(request, body.host)
        workspace = await _session_workspace(request, str(host["host_id"]), body.workspace)
    except _NoTarget as exc:
        return _error(503, CODE_SESSION_NO_TARGET, f"no session was started: {exc}")
    except httpx.HTTPError as exc:
        reason = _transport_failure(exc, "finding an agent, host and workspace")
        return _error(503, CODE_SESSION_NO_TARGET, f"no session was started: {reason}")
    session_labels = {
        labels.STATUS: labels.WORKING,
        labels.STARTED: str(int(time.time())),
        labels.ORCH: parent or labels.ORCH_UNKNOWN,
        labels.ORCH_KEY: key,
        _UI_MODE_LABEL: "terminal",
        _WRAPPER_LABEL: _NATIVE_WRAPPERS[str(agent["name"])],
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
        return _error(
            502,
            CODE_SESSION_NOT_CREATED,
            f"creating the session failed: {created.status_code} {created.text[:200]}",
        )
    inherited = await _inherit_lead_account(
        request, user, account_from or parent, session_id, body.harness
    )
    try:
        posted = await _loopback(
            request, "POST", f"/v1/sessions/{session_id}/events", _message(body.brief)
        )
        failure = None if posted.status_code < 300 else f"{posted.status_code} {posted.text[:200]}"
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
            result = await _start_session(
                request, _handoff_request(old, body), user, handoff_from=session_id
            )
            if isinstance(result, JSONResponse):
                return result
            started = result
            target = str(result["session_id"])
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
                failure = (
                    None
                    if posted.status_code < 300
                    else f"{posted.status_code} {posted.text[:200]}"
                )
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
    await _set_labels(session_id, {labels.GATE: labels.GATE_ANSWERED})
    your_move.forget_answer()
    return {"posted": True, "route": body.route, "text": text, "status": response.status_code}


def _github_not_configured() -> JSONResponse:
    return _error(503, prs.CODE_NOT_CONFIGURED, prs.NOT_CONFIGURED)


def _bad_repo(owner: str, repo: str) -> JSONResponse | None:
    if prs.valid_repo(owner, repo):
        return None
    return _error(400, ErrorCode.INVALID_INPUT, f"{owner}/{repo} is not a GitHub repository name")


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
            return await prs.read_card(client, f"{owner}/{repo}", number, fresh=fresh)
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
            pull = await client.pull(full, number, conditional=False)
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
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return _github_not_configured()
    full = f"{owner}/{repo}"
    async with github.GitHubClient(settings) as client:
        try:
            # A write's gate reads GitHub's newest answer, never a 304 (2026-11-08).
            pull = await client.pull(full, number, conditional=False)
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


@router.post(
    "/prs/{owner}/{repo}/{number}/merge",
    response_model=None,
    dependencies=[Depends(require_json_content_type), Depends(require_trusted_origin)],
)
async def merge_pull_request(
    request: Request,
    owner: str,
    repo: str,
    number: Annotated[int, Path(ge=1)],
    body: MergeRequest,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """Merge one pull request, after re-checking the gate on a fresh read.

    Refused with a 409 and the fresh card when the gate is shut (CI red or
    running, conflicted, blocked, changes requested) or the head moved past
    ``sha``; GitHub's own refusal is a 409 with its sentence. Never retried.
    """
    if user is None:
        return _error(401, ErrorCode.UNAUTHORIZED, "Merging needs a signed-in user.")
    if (refused := await _admin_only(request, user, "merge pull requests")) is not None:
        return refused
    if (bad := _bad_repo(owner, repo)) is not None:
        return bad
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return _github_not_configured()
    full = f"{owner}/{repo}"
    async with github.GitHubClient(settings) as client:
        try:
            card = await prs.read_card(client, full, number, fresh=True)
        except github.GitHubError as exc:
            return _error(502, prs.CODE_GITHUB_FAILED, str(exc))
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
            return _error(502, prs.CODE_GITHUB_FAILED, str(exc))
    prs.forget(full, number)
    your_move.reset_cache()
    if outcome.merged:
        # Needs you reads the held Git lists; reread them so the merged card leaves (2026-11-24).
        task = asyncio.create_task(git_center.refresh_now(user or RESERVED_USER_LOCAL))
        _GIT_REFRESH_TASKS.add(task)
        task.add_done_callback(_GIT_REFRESH_TASKS.discard)
    if not outcome.merged:
        hint = f"; {prs.MERGE_SCOPES_HINT}" if outcome.status in (403, 404) else ""
        code = 409 if outcome.status in (405, 409, 422) else 502
        return _error(
            code, prs.CODE_MERGE_REFUSED, f"GitHub did not merge: {outcome.message}{hint}"
        )
    _logger.info("merged %s#%s (%s) for %s", full, number, method, user)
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
        return git_center.page(mine, git_center.cache_key(git_center.SCOPE_MINE, login))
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
}
_GIT_REPOS_MAX = 300


def _git_field_problem(kind: str, value: Any) -> str | None:
    """What is wrong with *value* for a field of *kind* (a sentence with no value in it)."""
    if kind == "any":
        return None
    if kind == "name":
        return None if isinstance(value, str) and len(value) <= 60 else "a short text"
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
    return {"key_configured": card_secrets.key_configured(), "owners": admin_cards.token_owners()}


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


# ── Social (2026-11-06, Admin Center Social card; social.py) ───────────────────────────────


class _SocialId(BaseModel):
    """A body that names one slot; ids go in the body because the bridge refuses ``:``/``/``/``#``
    in a path."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=social.SLOT_ID)


class _SocialPosted(_SocialId):
    url: str | None = Field(default=None, pattern=r"^https://\S{1,490}$")


class _SocialReschedule(_SocialId):
    due: datetime


class _SocialDraftEdit(_SocialId):
    text: str = Field(min_length=1, max_length=social.MAX_DRAFT)
    topic: str | None = Field(default=None, max_length=social.MAX_TOPIC)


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
    return social.view(state, social.utcnow())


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
    c: Annotated[str | None, Query(pattern=social.CANDIDATE_ID)] = None,
    preview: Annotated[bool, Query()] = False,
) -> dict[str, Any] | JSONResponse:
    """One base64 piece of the picture a post shares (a public upload's thumbnail, or a tool's
    image), at most 24,000 characters so the answer stays under the bridge's cap. The frame
    cannot fetch images, so the server does, from a short allowlist (``social_visual.py``).

    A post with made pictures (2026-11-15) serves the chosen one from the server's own files;
    ``c`` asks for another candidate and ``preview`` for its small picker tile."""
    if (refused := await _admin_only(request, user, "read a Social post image")) is not None:
        return refused
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    try:
        if c is not None or preview or slot_id in state.visuals:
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
        return social.slot_detail(state, body.id)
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
        lambda s: social.mark_posted(s, body.id, body.url, now) or {"ok": True}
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
    return await _social_mutate(lambda s: social.skip(s, body.id) or {"ok": True})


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
    return await _social_mutate(
        lambda s: social.edit_draft(s, body.id, body.text, body.topic, now) or {"ok": True}
    )


@router.post("/social/visuals", **_SOCIAL_POST)
async def social_visuals(
    request: Request,
    body: social.VisualsIn,
    user: Annotated[str | None, Depends(require_ae_user)],
) -> dict[str, Any] | JSONResponse:
    """The weekly drafter's made pictures for one post, best first (the box relay's
    ``put-visuals``). The first is preselected; a post that already has a set is refused."""
    if (refused := await _admin_only(request, user, "upload Social post pictures")) is not None:
        return refused
    state = await _social_read()
    if isinstance(state, JSONResponse):
        return state
    made = social_made.store(social.state_file())
    try:
        social.visuals_allowed(state, body.id)
        decoded = [
            (
                item.kind,
                item.label,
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
            (kind, label, await asyncio.to_thread(made.put, body.id, full, small))
            for kind, label, full, small in decoded
        ]
    except social.SocialError as exc:
        code = {404: ErrorCode.NOT_FOUND, 409: ErrorCode.CONFLICT}.get(
            exc.status, ErrorCode.INVALID_INPUT
        )
        return _error(exc.status, code, exc.message)
    except social_made.MadeError as exc:
        code = ErrorCode.INVALID_INPUT if exc.status == 400 else ErrorCode.INTERNAL_ERROR
        return _error(exc.status, code, exc.message)
    now = social.utcnow()
    answer = await _social_mutate(
        lambda s: {
            "ok": True,
            "id": body.id,
            "candidates": len(social.apply_visuals(s, body.id, stored, now).candidates),
        }
    )
    # Sweep either way: a refused set's files are fresh, so the grace keeps them until a later
    # upload's sweep, which then removes them with any post that left the state.
    fresh = await _social_read()
    if not isinstance(fresh, JSONResponse):
        keep = social.kept_shas(fresh)
        await asyncio.to_thread(made.keep_only, set(keep), keep)
    return answer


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
        lambda s: social.choose_visual(s, body.id, body.choice, now) or {"ok": True}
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


class AttentionSession(BaseModel):
    """``POST /v1/ae/attention/session``: open a Review or a Fix chat on one item."""

    model_config = ConfigDict(extra="forbid")

    id: str = _ATTENTION_ID
    action: Literal["review", "fix"]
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
    """``POST /v1/ae/attention/snooze``: hide one item until tomorrow 09:00, next Monday 09:00 or
    seven days from now (the home clock), or sooner if it gets worse."""

    model_config = ConfigDict(extra="forbid")

    id: str = _ATTENTION_ID
    until: Literal["tomorrow", "monday", "week"]


class AttentionBulk(BaseModel):
    """``POST /v1/ae/attention/bulk``: dismiss or snooze up to 50 items; each id gets its own
    result. ``reason`` applies only where the item's source takes one."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["dismiss", "snooze"]
    ids: list[Annotated[str, Field(min_length=3, max_length=300)]] = Field(
        min_length=1, max_length=BULK_MAX
    )
    reason: str | None = Field(default=None, max_length=attention_dismissals.REASON_MAX)
    until: Literal["tomorrow", "monday", "week"] | None = None

    @model_validator(mode="after")
    def _snooze_needs_until(self) -> AttentionBulk:
        if self.action == "snooze" and self.until is None:
            raise ValueError("a snooze needs until: tomorrow, monday or week")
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
        item_ids = labels.attention_ids(conv.labels)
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
    return {
        "session_id": conv.id,
        "title": conv.title,
        "path": f"/c/{conv.id}",
        # "working": the chat is still on it (not counted). "waiting": it blocked or finished,
        # so the owner has to act (counted).
        "status": "waiting" if status in (labels.BLOCKED, labels.REVIEW) else "working",
    }


async def _attention_working(user: str | None) -> dict[str, dict[str, Any]]:
    """Needs you id to the caller's chat on it, working or waiting on them (see _held_view)."""
    return {
        k: _held_view(conv) for k, conv in (await _attention_holders(user, finished=True)).items()
    }


@router.get("/attention", response_model=None)
async def attention_list(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    fresh: Annotated[bool, Query()] = False,
) -> dict[str, Any] | JSONResponse:
    """Everything that needs the caller, across the cards they may see (admins; box admins).

    Reads caches only. A caller who may see no source gets an empty list and nothing is read.
    ``fresh=true`` (the panel's refresh icon) first rereads the Git lists the caller may see, so
    a pull request merged or closed elsewhere drops off (2026-11-24).
    """
    login, sources, can_chat = await _attention_viewer(request, user)
    if fresh and ("git" in sources or "git-mine" in sources):
        await git_center.refresh_now(login, company="git" in sources, mine="git-mine" in sources)
    held = await _attention_working(user) if sources else {}
    now = datetime.now(UTC)
    rules = _assign_rules(request, user, can_chat)
    answer = await attention.listing(login, sources, now, working=held, assign=rules)
    return {**answer, "can_chat": can_chat, "me": login}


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


async def _attention_note(login: str, entries: list[tuple[str, str]], now: datetime) -> None:
    """Record ``(item id, what)`` events by *login*; a log that cannot be read or saved is
    logged and never fails the action (history is a record, not a gate)."""
    try:
        await attention_log.store().add_events(
            [(attention_log.key_for(i, login), what, login) for i, what in entries], now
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
    """Hide one item for the caller until it gets worse or expires (3 days urgent, 14 review)."""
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
    holder = (await _attention_holders(user)).get(item_id)
    if holder is not None:
        # One chat per item, however it was started (2026-11-04): a second click, or a Review
        # all that already took this item, gets that chat back.
        # ``holder_action`` says which button started that chat, so a Fix click that met a
        # running Review is not shown as a started Fix (2026-11-05).
        return {
            **_existing(holder),
            "item_id": item_id,
            "holder_action": holder.labels.get(labels.ATTENTION_ACTION) or "review",
        }
    read_at = next(
        (s.read_at for s in (reading.scopes if reading else []) if s.id == item["scope"]), None
    )
    fixing = body.action == "fix"
    brief = attention.fix_brief(item, read_at) if fixing else attention.brief_for(item, read_at)
    model, effort = attention.model_for(item["kind"])
    # A Fix chat gets no ``repo``: that label only names the owner of a PR for the orchestrator,
    # and a Fix finds or clones the repository itself (2026-11-05, plan review).
    repo = "" if fixing else str(item["state"].get("repo") or "").lower()
    request_body = SessionRequest(
        title=attention.chat_title(item, body.action),
        brief=brief,
        standalone=True,
        key=attention.session_key(item_id, body.action),
        model=model,
        effort=effort,
        repo=repo if len(repo) >= 3 else None,
        ride_unparked=body.ride_unparked,
    )
    result = await _start_session(
        request,
        request_body,
        user,
        extra_labels={
            labels.ATTENTION: item_id,
            labels.ATTENTION_FP: item["fingerprint"],
            **({labels.ATTENTION_ACTION: "fix"} if fixing else {}),
        },
    )
    if isinstance(result, JSONResponse):
        if result.status_code == 409:
            payload = json.loads(result.body)
            if (payload.get("error") or {}).get("code") == CODE_SLOTS_FULL:
                payload["error"]["brief"] = brief
                return JSONResponse(status_code=409, content=payload)
        return result
    if not result.get("existing"):
        await _attention_note(_login, [(item_id, "chat-started")], now)
    return {**result, "item_id": item_id}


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
    result = await _start_session(request, request_body, user, extra_labels=extra)
    if isinstance(result, JSONResponse):
        if result.status_code == 409:
            payload = json.loads(result.body)
            if (payload.get("error") or {}).get("code") == CODE_SLOTS_FULL:
                payload["error"]["brief"] = brief
                return JSONResponse(status_code=409, content=payload)
        return result
    if not result.get("existing"):
        await _attention_note(_login, [(i["id"], "chat-started") for i in kept], now)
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
    """Hide one item for the caller until tomorrow 09:00, next Monday 09:00 or seven days from
    now (home clock), or sooner when it gets worse. Replaces a dismissal of it."""
    item_id = body.id
    login, sources, _ = await _attention_viewer(request, user)
    now = datetime.now(UTC)
    item, _reading = await attention.find(item_id, sources, now, login=login)
    if item is None:
        return _attention_missing(item_id)
    if (refused := _snooze_refusal(item)) is not None:
        return _error(*refused)
    until = attention_dismissals.snooze_until(body.until, now)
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
    (Box health takes only its fixed list; any other reason is left off).
    """
    login, sources, _ = await _attention_viewer(request, user)
    now = datetime.now(UTC)
    ids = list(dict.fromkeys(body.ids))
    wanted = sorted({i.split(":", 1)[0] for i in ids} & set(sources))
    readings = await attention.read_sources(wanted, now, login=login) if wanted else []
    found = {item["id"]: item for reading in readings for item in reading.items}
    until = attention_dismissals.snooze_until(body.until, now) if body.until else None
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
            assert until is not None  # the model refuses a snooze without it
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
                item["source"], item["scope"], item["tone"], item["state"], reason, now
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
    result = await _start_session(request, request_body, user, extra_labels=extra)
    if isinstance(result, JSONResponse):
        if result.status_code == 409:
            payload = json.loads(result.body)
            if (payload.get("error") or {}).get("code") == CODE_SLOTS_FULL:
                payload["error"]["brief"] = brief
                return JSONResponse(status_code=409, content=payload)
        return result
    if not result.get("existing"):
        await _attention_note(_login, [(i["id"], "chat-started") for i in kept], now)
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


#: The events the Activity tab lists beside the Done entries (what a person did to an item).
ACTIVITY_WHAT = (
    "dismissed",
    "snoozed",
    "woke",
    "restored",
    "chat-started",
    "assigned",
    "unassigned",
)
ACTIVITY_EVENTS_MAX = 100


_ASSIGN_EVENTS = ("assigned", "unassigned")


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
    out: list[dict[str, Any]] = []
    for key, row in snap.items.items():
        item_id = key
        if "|" in key and key.split("|", 1)[1].startswith("git-mine:"):
            owner, item_id = key.split("|", 1)
            if owner != login:
                continue
        source = item_id.split(":", 1)[0]
        if source not in sources:
            continue
        for event in row.get("events") or []:
            at = attention_log.parse(event.get("at"))
            if event.get("what") not in ACTIVITY_WHAT or at is None or not cutoff <= at <= now:
                continue
            if not assignments and event["what"] in _ASSIGN_EVENTS:
                continue  # a box admin never reads who an item was given to
            out.append(
                {
                    "id": item_id,
                    "source": source,
                    "what": event["what"],
                    "at": event["at"],
                    "by": event.get("by"),
                    "title": titles.get(item_id, ""),
                    **({"to": event["to"]} if event.get("to") else {}),
                }
            )
    out.sort(key=lambda e: str(e["at"]), reverse=True)
    return out[:ACTIVITY_EVENTS_MAX]


@router.get("/attention/history", response_model=None)
async def attention_history(
    request: Request,
    user: Annotated[str | None, Depends(require_ae_user)],
    id: Annotated[str, Query(min_length=3, max_length=300)],
) -> dict[str, Any] | JSONResponse:
    """One item's events (first seen, dismissed, snoozed, woke, restored, chat started, done)
    (assigned and unassigned too, an assignment's event naming its ``to``) and ``first_seen``.
    404 for an id outside the caller's sources; ``unknown`` when the log
    cannot be read."""
    login, sources, can_chat = await _attention_viewer(request, user)
    if id.split(":", 1)[0] not in sources:
        return _attention_missing(id)
    if id.split(":", 1)[0] in admin_cards.off_sources():
        return _attention_missing(id)  # a card now off leaves its items out here as in /done
    snap = await attention_log.store().snapshot()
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
            e for e in events if e.get("what") not in _ASSIGN_EVENTS
        ]  # no assignee for a box admin
    return {"id": id, "first_seen": snap.first_seen(key), "events": events}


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
    (shared_accounts_routes.router, "/v1/ae", ["ae"]),
    # Switch a chat's Claude login in place, or every open chat's (2026-10-27).
    (claude_account.router, "/v1/ae", ["ae"]),
    # No routes: included for its lifespan, which runs the merge watcher (2026-10-21).
    (merge_watch.lifespan_router, "", ["ae"]),
    # No routes: runs the queued Compact on the server (2026-11-06).
    (compact_queue.lifespan_router, "", ["ae"]),
    # No routes: included for its lifespan, which wakes an idle lead
    # when its child's prompt is answered (2026-10-28).
    (child_wake.lifespan_router, "", ["ae"]),
    # No routes: records the owner's pick on a master chat pop-up, the proof a relayed answer
    # was his own click (2026-11-27).
    (owner_confirm.lifespan_router, "", ["ae"]),
    # No routes: keeps a Stop's background shell count as a label, and posts the note
    # auto-resume sends when a host restart killed those shells (2026-11-23).
    (background_shells.lifespan_router, "", ["ae"]),
    # No routes: loads the Azure card's saved reading at boot (2026-10-22).
    (azure_cost.lifespan_router, "", ["ae"]),
    # No routes: seeds the cost targets and runs their hourly check (2026-10-25).
    (cost_targets.lifespan_router, "", ["ae"]),
    # No routes: the five-minute cleanup of Needs you dismissals (2026-11-03).
    (attention.lifespan_router, "", ["ae"]),
    # No routes: archives chats left in reference for ten minutes (2026-10-24).
    (auto_archive.lifespan_router, "", ["ae"]),
    # No routes: writes the preset run log when a lead's run ends (2026-10-24).
    (preset_runs.lifespan_router, "", ["ae"]),
    # No routes: nudges a top-level chat past its context threshold to hand off (2026-10-29).
    (lead_handoff.lifespan_router, "", ["ae"]),
    # No routes: sums each family's spend every 15 minutes for the Family cost card (2026-10-29).
    (family_cost.lifespan_router, "", ["ae"]),
    # No routes: tells working native sessions about a coming deploy and wakes the ones that
    # stopped for it afterwards (2026-11-27).
    (deploy_wrapup.lifespan_router, "", ["ae"]),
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
