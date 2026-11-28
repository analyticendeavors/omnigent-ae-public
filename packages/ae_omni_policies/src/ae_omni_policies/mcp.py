"""The stdio MCP server a scheduled agent gets as its ``tools``.

``python -m ae_omni_policies.mcp`` speaks MCP over stdin and stdout and
exposes the tools in :data:`TOOLS`. Four are the task-store worker's, names, input schemas
and output shapes unchanged (``task-store-worker/src/index.ts`` in
analyticendeavors/ae-claude-skills): ``park_fork``, ``link_issue``,
``list_tags``, ``list_parked``. ``complete_task`` (2026-09-28) finishes a
parked task and closes its issue in one call. ``create_task``, ``list_lists`` and
``cancel_task`` (2026-11-03) are the worker's reminder tools, ported so a box session can set a
phone alarm; ``cancel_task`` is this fork's own, a drop and never a delete, because the task app
refuses DELETE from a machine credential. Three are this fork's: ``omni_capacity`` (the
slots), ``omni_set_status`` (``ae.status`` on a session) and
``omni_transcript`` (a session's newest messages). Written 2026-09-23
(Phase 5).

2026-09-25 added the orchestrator agent's five: ``create_session``,
``post_message``, ``schedule_checkin``, ``list_prs`` (the server's cards plus
``gh`` on the host, :mod:`ae_omni_policies.gh`) and ``ask_user`` (an MCP
elicitation, which OmniGent shows as a pop-up). The first three write and sit
on :data:`WRITING_TOOLS`. ``report_review`` (2026-10-24) records a lead's final review counts
for the preset run log (:mod:`ae_omni_policies.preset_runs`) and is a writer too.
``preset_insights_read`` and ``submit_preset_suggestions`` (2026-10-24) are the scheduled
preset reviewer's pair; the second writes. ``hand_off`` (2026-10-29) is the lead's call to move
its family to a fresh lead (:mod:`ae_omni_policies.lead_handoff`); it writes, and
``post_message`` and ``schedule_checkin`` follow ``ae.handoff_to`` to the new lead.

2026-11-27 added ``your_move`` and ``deploy_status``, the master chat's two read-only tools: what
waits on the owner (the your-move route and the Admin Center counts) and where the automatic
deploy stands (the host's auto-update state files, read here, plus the deploy hold and who is
mid-turn).

``relay_question`` (2026-11-27) is the master chat's way to answer one waiting session's pop-up
question: the server builds the pop-up and records the owner's pick itself, and the tool's
deliver call carries a ticket and nothing else (:mod:`ae_omni_policies.relay`).

``deploy_now`` and ``deploy_hold`` (2026-11-27) are the master chat's deploy controls. A forced
deploy acts only on a pick the server recorded from its own pop-up
(:mod:`ae_omni_policies.deploy_now`), and the tool passes the ticket and nothing else. A hold
set here is marked ``via master_chat`` so ending it never touches a hold set another way.

Every tool is a thin HTTP call to the OmniGent server with the token
``omnigent login`` stored (or ``OMNIGENT_TOKEN``), through
:mod:`ae_omni_policies.omni`: ``OMNIGENT_SERVER_URL`` when it arrives, else
the server that login recorded under ``~/.omnigent/`` (a host launches this
with little more than ``HOME``; the module docstring there says why). The worker tools go
to the ``/v1/ae/lot`` routes, the session tools to upstream's own session
routes; nothing here holds the Cloudflare Access token, so the agent's host
never sees ``AE_CF_*``. A failure of any kind comes back as the tool's text
(the worker's ``{"error": ...}`` and ``{"outcome": "unfiled", ...}`` shapes),
never as a crash: a scheduled run has nobody to read a traceback.

What the agent may call is not decided here. The server offers every tool;
the agent YAML's ``tools:`` allowlist under its MCP entry filters them
(``docs/AGENT_YAML_SPEC.md``, ``MCPServerConfig.tools``), which is how the
steward and the shutdown agent are kept propose-only: neither lists
``park_fork``, ``link_issue`` or ``omni_set_status``. ``tests/test_mcp.py``
checks the allowlists against :data:`TOOL_NAMES`.

The schemas below are hand-written copies of the worker's zod definitions,
not derived from Python signatures, so ``from`` can keep its name and the
descriptions the worker gives the model arrive unchanged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from ae_omni_policies import gh, labels, prs, schedules
from ae_omni_policies.notes import (
    ACCEPTED_ESTIMATES,
    TASK_QUADRANT_AXES,
    NoteFields,
    build_notes,
    repo_slug,
    summary_for,
    task_estimate,
)
from ae_omni_policies.omni import Settings, http_client
from ae_omni_policies.question_shape import answer_content, plain_question
from ae_omni_policies.question_shape import clean_title as _clean_title
from ae_omni_policies.question_shape import link_safe_title as _link_safe_title
from ae_omni_policies.schedules import CHECKIN_TEXT
from ae_omni_policies.taskstore import UNFILED_INSTRUCTION

_logger = logging.getLogger(__name__)

SERVER_NAME = "ae-omni"
DEFAULT_TRANSCRIPT_ITEMS = 20
MAX_TRANSCRIPT_ITEMS = 200
# The items route caps a page at 1000; a transcript is mostly messages but
# tool calls sit between them, so ask for a few times what is wanted.
_ITEMS_PER_MESSAGE = 4

NOT_LINKED_INSTRUCTION = (
    "The task and the issue both exist, but nothing joins them. Report the task as "
    "filed and give the user the issue URL inline."
)

# ── the worker's schemas, verbatim ───────────────────────────────────────

PARK_FORK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "description": (
                "The gate's FORK: clause, naming the fork in one line. It becomes the bold "
                "line at the top of the note, which is what the user reads when scanning the "
                "lot weeks later. Defaults to the first sentence of state."
            ),
        },
        "thread": {
            "type": "string",
            "description": (
                "THREAD short-name. Becomes the task title, so keep it a name, not a sentence."
            ),
        },
        "state": {
            "type": "string",
            "description": ("STATE: where it stands in one line (what exists, what is decided)."),
        },
        "next": {
            "type": "string",
            "description": (
                "NEXT: one physical action that resumes it (a command, a file, a sentence "
                "to finish). 'Look into X' is not a physical action."
            ),
        },
        "slot": {
            "type": "string",
            "enum": ["never opened", "freed", "swapped-back"],
            "description": "SLOT: the gate's slot outcome.",
        },
        "quadrant": {
            "type": "string",
            "enum": ["hotfix", "feature", "admin"],
            "description": (
                "QUADRANT from the gate's urgent x important call: both is hotfix, "
                "important only is feature, urgent only is admin. Mapped to the app's "
                "lanes here; do not send a priority."
            ),
        },
        "est": {
            "type": "string",
            "description": (
                "EST: the rough size in the gate's own words ('minutes', 'about an hour', "
                "'a block', 'multi-block'). Stored verbatim on the note; the app's estimate "
                "field is derived from it."
            ),
        },
        "from": {
            "type": "string",
            "description": "FROM: this thread's task, surface and date.",
        },
        "checklist": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Optional resume steps, rendered as a checklist at the top of the note. "
                "Supply one only for 2+ discrete steps; a single step belongs in NEXT."
            ),
        },
        "repo": {
            "type": "string",
            "description": (
                "The repository the fork belongs to, as owner/name (a full GitHub URL is "
                "accepted and reduced). Renders as a link at the top of the note and as a "
                "REPO: line in the resume block. Same signal that decides whether an issue "
                "is opened at all: a fork belonging to no repository sends nothing here."
            ),
        },
        "tags": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Domain tags beyond `parked`, which is always added here and never needs "
                "sending. Propose these in the gate's own message so the user sees them before "
                "anything is written, and take them from the vocabulary list_tags returns "
                "rather than inventing near-duplicates. Lowercased and deduped here."
            ),
        },
        "due_date": {
            "type": "string",
            "description": (
                "Override the resurface date, as YYYY-MM-DD, or the literal 'none' to file "
                "with no date at all. Left out, the date defaults by quadrant: hotfix 3 "
                "days out, admin 14, feature 30. The date means come back and decide, not "
                "do it by then."
            ),
        },
        "issue_url": {
            "type": "string",
            "description": (
                "The linked GitHub issue, for a repo-scoped fork only. Pass the URL the "
                "issue creation returned. A fork that belongs to no repository gets no issue."
            ),
        },
    },
    "required": ["thread", "state", "next", "slot", "quadrant", "est", "from"],
    "additionalProperties": False,
}

LIST_TAGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}

LINK_ISSUE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "task_id": {"type": "string", "description": "The task id park_fork returned."},
        "issue_url": {
            "type": "string",
            "description": "The URL the GitHub issue creation returned. Never one you composed.",
        },
        "label": {"type": "string", "description": "Link label. Defaults to 'GitHub issue'."},
    },
    "required": ["task_id", "issue_url"],
    "additionalProperties": False,
}

COMPLETE_TASK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "task_id": {
            "type": "string",
            "description": "The parked task's id, as Resume or list_parked gives it.",
        },
        "status": {
            "type": "string",
            "enum": ["done", "dropped"],
            "description": "done when the work shipped; dropped when it was decided against.",
        },
        "summary": {
            "type": "string",
            "description": "One sentence for the issue comment: what shipped, with its PR URL.",
        },
    },
    "required": ["task_id"],
    "additionalProperties": False,
}

LIST_PARKED_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {
            "type": "string",
            "enum": ["open", "active", "blocked", "done", "dropped", "all"],
            "description": "Status to list. Defaults to open, which is what a parked fork is.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 100,
            "description": "How many to return. Defaults to 20.",
        },
    },
    "additionalProperties": False,
}

# ── this fork's schemas ──────────────────────────────────────────────────

OMNI_CAPACITY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "detail": {
            "type": "string",
            "enum": ["summary", "full"],
            "description": (
                "summary (the default): slots used and free, who holds them, who is blocked "
                "and a count per other status. full: every session in every status, "
                "several thousand tokens."
            ),
        },
    },
    "additionalProperties": False,
}

NO_ARGUMENTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}

OMNI_SET_STATUS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "session_id": {
            "type": "string",
            "description": "The OmniGent session id, e.g. conv_... as omni_capacity lists it.",
        },
        "status": {
            "type": "string",
            "enum": list(labels.STATUS_VALUES),
            "description": (
                "The new ae.status: working (holds a slot), blocked (waiting on a person), "
                "review (done, handoff written), parked (not now, the note is in the lot), "
                "reference (closed, lookup only)."
            ),
        },
    },
    "required": ["session_id", "status"],
    "additionalProperties": False,
}

OMNI_TRANSCRIPT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "session_id": {
            "type": "string",
            "description": "The OmniGent session id, e.g. conv_... as omni_capacity lists it.",
        },
        "last_n": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_TRANSCRIPT_ITEMS,
            "description": f"How many of the newest messages to return. Defaults to "
            f"{DEFAULT_TRANSCRIPT_ITEMS}.",
        },
    },
    "required": ["session_id"],
    "additionalProperties": False,
}

# ── the orchestrator's schemas (2026-09-25) ─────────────────────────────

CREATE_SESSION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {
            "type": "string",
            "description": "The session title the user sees: a name for the work, not a sentence.",
        },
        "brief": {
            "type": "string",
            "description": (
                "The first message: everything the session needs to start with zero shared "
                "context (goal, repo, branch, finish line, how to report back)."
            ),
        },
        "harness": {
            "type": "string",
            "enum": ["claude", "codex"],
            "description": "claude starts claude-native-ui, codex starts codex-native-ui.",
        },
        "workspace": {
            "type": "string",
            "description": (
                "The repository directory on the host, absolute or relative to its home "
                "(~/repos/omnigent-ae). Defaults to the host's home."
            ),
        },
        "host": {
            "type": "string",
            "description": "Host name or id. Defaults to the one online host.",
        },
        "key": {
            "type": "string",
            "description": (
                "Idempotency key, up to 64 characters: a retry with the same key returns the "
                "live session it started instead of a second one. Use one key per piece of "
                "work, e.g. the branch name."
            ),
        },
        "repo": {
            "type": "string",
            "description": "owner/name of the repository its pull request will be opened on.",
        },
        "branch": {
            "type": "string",
            "description": "The branch the session pushes, so its pull request can be matched.",
        },
        "orchestrator": {
            "type": "string",
            "description": (
                "Your own session id, recorded on the new session (filled in when left out). "
                "It joins your family: the sidebar groups it under you, and you and the "
                "sessions you start hold one slot between you, up to 3 of them working at once."
            ),
        },
        "role": {
            "type": "string",
            "enum": ["lead", "planner", "reviewer", "builder", "helper"],
            "description": (
                "The role this session plays; it gets the model and effort your preset sets "
                "for that role."
            ),
        },
        "model": {
            "type": "string",
            "description": "A model catalog id for the session; wins over the role's model.",
        },
        "effort": {
            "type": "string",
            "enum": ["low", "medium", "high", "xhigh", "max", "ultra"],
            "description": (
                "Reasoning effort for the session; wins over the role's effort. "
                "ultra is only for a Codex session."
            ),
        },
        "preset": {
            "type": "string",
            "description": "A preset id the new session opens on, for the helpers it starts.",
        },
        "ride_unparked": {
            "type": "boolean",
            "description": (
                "Start it past the slot limit. Only after the user picked that in ask_user; the "
                "session is marked overflow."
            ),
        },
        "standalone": {
            "type": "boolean",
            "description": (
                "Open a chat of its own for the user instead of a helper (a handoff): it joins "
                "no family, holds its own slot, and runs as lead on preset (your default "
                "preset when left out). Pass key (or a distinct title) for each handoff, or "
                "a live chat with the same title is returned. Give its link to the user."
            ),
        },
    },
    "required": ["title", "brief"],
    "additionalProperties": False,
}

HAND_OFF_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "packet": {
            "type": "string",
            "description": (
                "The handoff packet the new lead starts from: project state, decisions and why, "
                "files and their status, the exact next step, open questions, a START ON line."
            ),
        },
        "title": {
            "type": "string",
            "description": "The new chat's title. Defaults to this chat's title.",
        },
    },
    "required": ["packet"],
    "additionalProperties": False,
}

POST_MESSAGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "session_id": {"type": "string", "description": "The session to message (conv_...)."},
        "text": {
            "type": "string",
            "description": "The message, posted as the session's next user turn.",
        },
    },
    "required": ["session_id", "text"],
    "additionalProperties": False,
}

ANSWER_CHILD_QUESTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "child_session_id": {
            "type": "string",
            "description": "The session that asked the question (conv_...).",
        },
        "elicitation_id": {
            "type": "string",
            "description": "The pending question's id, from the child's prompt.",
        },
        "answers": {
            "type": "object",
            "description": (
                "One entry per question, keyed by the question's id or, when it has none, its "
                "text exactly. The value is the chosen option label or free text; a "
                "multi-select question takes a list of them."
            ),
            "additionalProperties": {
                "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]
            },
        },
        "cancel": {
            "type": "boolean",
            "description": "True to decline the question instead of answering it.",
        },
    },
    "required": ["child_session_id", "elicitation_id"],
    "additionalProperties": False,
}

SCHEDULE_CHECKIN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "every_hours": {
            "type": "integer",
            "minimum": 1,
            "maximum": schedules.MAX_CHECKIN_HOURS,
            "description": "Hours between check-ins; one is the server's floor. Defaults to 1.",
        },
        "until": {
            "type": "string",
            "description": "Last day to check in, YYYY-MM-DD in the server's timezone. Optional.",
        },
        "session_id": {
            "type": "string",
            "description": (
                "Your own session id (conv_...): each check-in is handed to this session so "
                "the conversation carries on."
            ),
        },
        "note": {"type": "string", "description": "What the check-ins should focus on."},
        "stop": {
            "type": "boolean",
            "description": "Pause the check-ins instead (nothing left in flight).",
        },
    },
    "additionalProperties": False,
}

LIST_PRS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "repos": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "owner/name repositories to read with gh on the host, besides the ones the "
                "orchestrated sessions name."
            ),
        },
        "urls": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Pull request URLs the sessions reported. Each one not among the open cards is "
                "read by itself from the server, so a merge is seen even without gh."
            ),
        },
        "include_merged": {
            "type": "boolean",
            "description": "Also the ten most recently merged per repository, for close-out.",
        },
        "fresh": {"type": "boolean", "description": "Re-scan which sessions track what."},
    },
    "additionalProperties": False,
}

RELAY_QUESTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "session_id": {"type": "string", "description": "The waiting session (conv_...)."},
        "position": {"type": "integer", "minimum": 1, "description": "Which one this is, from 1."},
        "total": {"type": "integer", "minimum": 1, "description": "How many are waiting."},
    },
    "required": ["session_id", "position", "total"],
}

DEPLOY_HOLD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["set", "end"]},
        "hours": {
            "type": "integer",
            "minimum": 1,
            "maximum": 3,
            "description": "For set: how many hours to hold deploys, 1 to 3.",
        },
    },
    "required": ["action"],
    "additionalProperties": False,
}

ASK_USER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "question": {"type": "string", "description": "One decision, one line."},
        "options": {
            "type": "array",
            "minItems": 2,
            "maxItems": 4,
            "items": {"type": "string"},
            "description": (
                "Two to four answers in plain English, each saying what will happen. The "
                "first is the recommended one and is shown with (Recommended)."
            ),
        },
        "relay_to": {
            "type": "string",
            "description": (
                "A session id (conv_...). When the user picks one of relay_options, those exact "
                "words are sent to that session, and the question tells the user so."
            ),
        },
        "relay_options": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "The options (each also in options) that are sent to relay_to when picked. Each "
                "is a short plain label: 80 characters at most, one line, no command, link or "
                "code. Offer anything else as 'Answer it in chat'."
            ),
        },
    },
    "required": ["question", "options"],
    "additionalProperties": False,
}

ADVISE_PRESET_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "minLength": 10,
            "maxLength": 160,
            "description": (
                "One line describing the task in neutral words. No client, person or product "
                "names, no quoted text, no paths, links or numbers."
            ),
        },
        "files": {"type": "integer", "minimum": 0, "maximum": 10000},
        "repos": {"type": "integer", "minimum": 0, "maximum": 20},
        "kind": {"type": "string", "enum": ["code", "docs", "data", "ops", "research", "other"]},
        "needs_design": {"type": "boolean"},
        "has_tests": {"type": "boolean"},
    },
    "required": ["summary"],
    "additionalProperties": False,
}

_JUDGE_QUESTION_PROPERTIES: dict[str, Any] = {
    "kind": {"type": "string", "enum": ["yes_no", "choice", "score"]},
    "question": {
        "type": "string",
        "minLength": 5,
        "maxLength": 160,
        "description": (
            "One or two short sentences in plain words of your own, lower case apart from a "
            "common first word (should, is, pick, use, where) or a tech acronym in capitals "
            "(API, SSH, CLI). Never the user's message, names, client or company names, paths "
            "or slashes (write pass or fail, not pass/fail), dotted names such as file names, "
            "links, quotes, secrets or numbers of 4 or more digits."
        ),
    },
    "options": {
        "type": "array",
        "maxItems": 6,
        "description": (
            "For choice: two to six options, each a lower_snake_case key label and a one-line "
            "text in plain lower-case words (same rules as the question)."
        ),
        "items": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,31}$"},
                "description": {"type": "string", "maxLength": 100},
            },
            "required": ["key", "description"],
            "additionalProperties": False,
        },
    },
    "levels": {
        "type": "array",
        "maxItems": 8,
        "items": {"type": "string", "maxLength": 40},
        "description": (
            "For score: two to eight ordered levels in lower case, lowest first (small, "
            "medium, large)."
        ),
    },
    "facts": {
        "type": "object",
        "maxProperties": 12,
        "description": (
            "Optional context: lower_snake_case keys with number, boolean or short neutral "
            "word values."
        ),
        "additionalProperties": {"type": ["integer", "number", "boolean", "string"]},
    },
    "context": {
        "type": "string",
        "minLength": 10,
        "maxLength": 160,
        "description": (
            "Optional: one neutral line saying what the choice is about, in your own words "
            "(for example: third test run failed on the same check after two fixes). Same "
            "rules as the question: plain lower-case words, no names, paths, slashes, dotted "
            "names, links or quotes."
        ),
    },
}

ASK_JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        **_JUDGE_QUESTION_PROPERTIES,
        "questions": {
            "type": "array",
            "minItems": 1,
            "maxItems": 5,
            "description": (
                "One to five questions answered in one call (preferred: gather the open "
                "choices and ask them together). Each has the same fields as a single "
                "question; when you send questions, leave the top-level kind and question "
                "out. The answers come back in order."
            ),
            "items": {
                "type": "object",
                "properties": _JUDGE_QUESTION_PROPERTIES,
                "required": ["kind", "question"],
                "additionalProperties": False,
            },
        },
    },
    "additionalProperties": False,
}

REPORT_REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reviewers_run": {
            "type": "integer",
            "minimum": 0,
            "description": "How many reviewers ran in this review.",
        },
        "findings_returned": {
            "type": "integer",
            "minimum": 0,
            "description": "How many findings the reviewers returned after you merged them.",
        },
        "findings_fixed": {
            "type": "integer",
            "minimum": 0,
            "description": "How many of those findings you fixed.",
        },
        "call_id": {
            "type": "string",
            "minLength": 1,
            "maxLength": 100,
            "description": (
                "A name for this review round, e.g. 'final review' or 'fix check 2'. A second "
                "call with a name already counted in this run is ignored, so a repeated call "
                "never counts twice."
            ),
        },
        "personas": {
            "type": "array",
            "maxItems": 20,
            "items": {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]{0,39}$"},
            "description": (
                "The reviewer persona ids this round ran, e.g. ['general', 'security'] or "
                "['codex']. Optional; ids only."
            ),
        },
    },
    "required": ["reviewers_run", "findings_returned", "findings_fixed"],
    "additionalProperties": False,
}

PRESET_INSIGHTS_READ_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}

_PRESET_CHANGE_PATHS = (
    "roles.(lead|planner|builder|helper|reviewer), roles.reviewer.reviewers.(0|1|2) or "
    "rules.(raise_or_lower|lead_steps_down|auto_raises|helpers|review_merge|"
    "reviewer_unavailable)"
)
SUBMIT_PRESET_SUGGESTIONS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "minLength": 1,
            "maxLength": 800,
            "description": "One paragraph on what the review found.",
        },
        "suggestions": {
            "type": "array",
            "maxItems": 5,
            "description": "At most five suggestions, or no_change items for what you checked.",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["own", "starter", "no_change"]},
                    "owner": {
                        "type": ["string", "null"],
                        "description": "The preset's owner. Omit for your own; others need admin.",
                    },
                    "preset_id": {
                        "type": ["string", "null"],
                        "description": "Required for own and no_change.",
                    },
                    "title": {"type": "string", "minLength": 1, "maxLength": 120},
                    "why": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 800,
                        "description": "Run count and the numbers it rests on.",
                    },
                    "saving": {
                        "type": ["string", "null"],
                        "maxLength": 200,
                        "description": "Expected saving, such as 'about $5 per run'. "
                        "Required for own and starter.",
                    },
                    "changes": {
                        "type": "array",
                        "maxItems": 6,
                        "description": "own needs at least one; no_change none.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "path": {
                                    "type": "string",
                                    "description": f"One of {_PRESET_CHANGE_PATHS}.",
                                },
                                "value": {
                                    "description": "The new JSON value for that path, in the "
                                    "preset's own shape."
                                },
                            },
                            "required": ["path", "value"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["kind", "title", "why"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "suggestions"],
    "additionalProperties": False,
}

SET_SESSION_MODEL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "session_id": {
            "type": "string",
            "description": "The session to change: your own, or one you started.",
        },
        "model": {
            "type": "string",
            "description": "The model catalog id, such as claude-opus-5-5. Omit to keep it.",
        },
        "effort": {
            "type": "string",
            "enum": ["low", "medium", "high", "xhigh", "max", "ultra"],
            "description": (
                "The reasoning effort; ultra is only for a Codex session. Leave out to keep it."
            ),
        },
        "reason": {
            "type": "string",
            "maxLength": 200,
            "description": (
                "One plain sentence on why, shown to the user in the notice and the log."
            ),
        },
    },
    "required": ["session_id", "reason"],
    "additionalProperties": False,
}

CREATE_TASK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {
            "type": "string",
            "description": (
                "The task's title, as the user will scan it in a list. A name, not a paragraph."
            ),
        },
        "list": {
            "type": "string",
            "description": (
                "Name of an existing list (list_lists shows them), matched case-insensitively. "
                "Left out, the task lands in no list."
            ),
        },
        "due_date": {
            "type": "string",
            "description": "YYYY-MM-DD, the day on the user's home clock.",
        },
        "due_time": {
            "type": "string",
            "description": (
                "HH:MM on a 24-hour clock, the user's home time (the server's AE_TASK_STORE_TZ). "
                "Needs due_date. Makes the task timed and sets its alarm to the same moment, "
                "which pushes to their phone. Leave it out for an all-day date with no push."
            ),
        },
        "notes": {
            "type": "string",
            "description": (
                "Markdown under the title: what to do and anything needed to do it, such as a "
                "command or a link."
            ),
        },
        "checklist": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Optional steps, rendered as a checklist at the top of the note. Supply one "
                "only for 2+ discrete steps."
            ),
        },
        "tags": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Tags from the vocabulary list_tags returns, never new near-duplicates. "
                "Lowercased and deduped here."
            ),
        },
        "quadrant": {
            "type": "string",
            "enum": ["hotfix", "feature", "admin", "neither"],
            "description": (
                "Required. The urgent x important call: hotfix is urgent and important, feature "
                "is important only, admin is urgent only, neither is neither (Q4). Pick neither "
                "on purpose when that is the answer; there is no default."
            ),
        },
        "est": {
            "type": "string",
            "description": (
                "Required. The size: 'minutes' (15), 'about an hour', 'a block' or 'multi-block' "
                "(60plus), or the store's own 15, 30, 45 or 60plus. A value that maps to none "
                "of these is refused."
            ),
        },
    },
    "required": ["title", "quadrant", "est"],
    "additionalProperties": False,
}

LIST_LISTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {},
    "additionalProperties": False,
}

CANCEL_TASK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "task_id": {
            "type": "string",
            "description": "The id create_task returned for the reminder or task to cancel.",
        },
    },
    "required": ["task_id"],
    "additionalProperties": False,
}

TOOLS: list[types.Tool] = [
    types.Tool(
        name="park_fork",
        description=(
            "Route C of the fork-triage gate: file a parked fork as a task in the Parking Lot "
            "list of the user's task-store. Call it only after the user answers C at the "
            "gate, and "
            "call it FIRST: task, then the GitHub issue (repo-scoped forks only), then "
            "link_issue to point the task back at it. That order is load-bearing. A failed "
            "issue leaves a visible task; the reverse leaves an issue pointing at nothing. "
            "Pass issue_url here only when the issue somehow already exists. Returns the "
            "task id and a URL that opens it in the app; report those, never a URL you "
            "composed yourself."
        ),
        inputSchema=PARK_FORK_SCHEMA,
    ),
    types.Tool(
        name="list_tags",
        description=(
            "The user's existing tag vocabulary, with how many tasks carry each one. Read this "
            "BEFORE proposing tags in a fork-triage gate message, so the suggestion comes "
            "from tags they already use instead of minting a near-duplicate nobody can "
            "filter on. `parked` is added by park_fork and never needs proposing."
        ),
        inputSchema=LIST_TAGS_SCHEMA,
    ),
    types.Tool(
        name="link_issue",
        description=(
            "Point an already-parked task at the GitHub issue opened for it. This is the "
            "third and last step of route C for a repo-scoped fork: park_fork, then the "
            "issue, then this. Pass the task id park_fork returned and the URL the issue "
            "creation returned. If it fails, hand the user the issue URL inline rather than "
            "leaving the two silently unconnected."
        ),
        inputSchema=LINK_ISSUE_SCHEMA,
    ),
    types.Tool(
        name="list_parked",
        description=(
            "Read the Parking Lot, so 'offer the top of the parking lot as the next pull' "
            "works from any surface. Returns each parked task's id, title, lane, size and "
            "its NEXT: line."
        ),
        inputSchema=LIST_PARKED_SCHEMA,
    ),
    types.Tool(
        name="complete_task",
        description=(
            "Finish a parked task the moment its work is done: marks it done (or dropped) "
            "in task-store, then closes its linked GitHub issue with a comment, so the lot, "
            "the task app and the issue all agree at once. Call it once the work has "
            "shipped; never rely on a Closes line in a pull request, which GitHub ignores "
            "on a merge into dev. Report the task and issue URLs it returns."
        ),
        inputSchema=COMPLETE_TASK_SCHEMA,
    ),
    types.Tool(
        name="create_task",
        description=(
            'Create a task or reminder the user asks for directly ("remind me to...", "make a '
            'task for...") in any existing list of their task app. Use this for those, not '
            "park_fork, which is only for route C of the fork gate and files into the Parking "
            "Lot with no time. A due_time sets the alarm, which is what pushes a reminder to "
            "their phone; a date alone is an all-day task with no push. Lists are matched by "
            "exact name, case aside, and never created here: an unknown name comes back with "
            "the real names so you can ask them. Returns the task id and a URL that opens it "
            "in the app; report those, never a URL you composed yourself."
        ),
        inputSchema=CREATE_TASK_SCHEMA,
    ),
    types.Tool(
        name="list_lists",
        description=(
            "The lists in the user's task app by exact name, so create_task can name one. "
            "Hidden lists are left out."
        ),
        inputSchema=LIST_LISTS_SCHEMA,
    ),
    types.Tool(
        name="cancel_task",
        description=(
            "Cancel a task or reminder this server created with create_task, the way "
            '"delete that reminder" is meant. It marks the task dropped: it leaves the '
            "user's lists and its phone alarm stops, and they can reopen it in the app. "
            "Nothing is erased; the task app refuses deletes from this credential on purpose. "
            "It refuses a task the user made themselves, a parked fork (complete_task finishes "
            "those and closes their issue), or one that is no longer open, and says so."
        ),
        inputSchema=CANCEL_TASK_SCHEMA,
    ),
    types.Tool(
        name="omni_capacity",
        description=(
            "The slots as the OmniGent server sees them: the limit and every top-level session by "
            "ae.status (working, blocked, review, parked, reference, unlabelled_running) "
            "with its title, elapsed time, NEXT line and open gate, plus the current date "
            "and time in the lot's timezone. A working session waiting on an approval "
            "(blocked: true) or whose last turn failed (failed: true) is listed under blocked "
            "and holds no slot. Answers a short summary (slots, who holds them, who is "
            "blocked, a count per other status) unless detail is full. Read only."
        ),
        inputSchema=OMNI_CAPACITY_SCHEMA,
    ),
    types.Tool(
        name="your_move",
        description=(
            "Everything waiting on the user, compact: the sessions that are blocked, hold an "
            "open gate, await an approval or are to review (title, kind, how long, NEXT line, "
            "url), the sessions that stopped with an error (title, url, a fixed reason, the time, "
            "with the date too when not today), "
            "the Parking Lot items due (title, due date, url), the open pull requests with "
            "their CI (full URLs "
            "as the route has them) and the Admin Center's urgent and to-review counts. A source "
            "that could not be read says so in its own key and the others still fill. Read only."
        ),
        inputSchema=NO_ARGUMENTS_SCHEMA,
    ),
    types.Tool(
        name="deploy_status",
        description=(
            "Where the box's automatic deploy stands: the running release, the pending one and "
            "why it waits, the time a deferred deploy goes ahead anyway, the Admin Center hold "
            "(held, until, seconds left), the last real deploy, the sessions that are "
            "mid-turn now and, while a wrap-up call is out or just ended, who was told and who "
            "has stopped. Read only."
        ),
        inputSchema=NO_ARGUMENTS_SCHEMA,
    ),
    types.Tool(
        name="omni_set_status",
        description=(
            "Set a session's ae.status label on the OmniGent server: the status field that "
            "replaces the title glyph. A scheduled agent never calls this; a person or an "
            "interactive session does, after the human's call. To flip the session you are "
            "running in, read its id (conv_...) from the omnigent session-info tool first."
        ),
        inputSchema=OMNI_SET_STATUS_SCHEMA,
    ),
    types.Tool(
        name="omni_transcript",
        description=(
            "A session's newest messages (role and text, oldest first) from the OmniGent "
            "server, for drafting a THREAD / STATE / NEXT note about where it stands. "
            "Read only."
        ),
        inputSchema=OMNI_TRANSCRIPT_SCHEMA,
    ),
    types.Tool(
        name="create_session",
        description=(
            "Start an OmniGent session on the box (claude-native or codex-native, in a "
            "repository directory) and post its brief as the first message. Holds a slot: at "
            "the limit it answers slots_full with who holds them (blocked and failed sessions "
            "hold none). Idempotent by key: a retry returns the live session (existing: true). "
            "Pass role (planner, reviewer, builder, helper) for the model and effort your "
            "preset sets for that role, or standalone to open a handoff chat for the user. "
            "Returns the session id and its URL."
        ),
        inputSchema=CREATE_SESSION_SCHEMA,
    ),
    types.Tool(
        name="post_message",
        description=(
            "Post a user message into a session: a re-brief on a merge conflict or red CI, a "
            "nudge, or a check-in handed to the orchestrator. Posting to a session you did not "
            "start (and that is not your lead) asks the user first, showing the exact words, and "
            "may answer posted: false. The answer says whether the message was delivered."
        ),
        inputSchema=POST_MESSAGE_SCHEMA,
    ),
    types.Tool(
        name="hand_off",
        description=(
            "Hand this chat off to a fresh lead that starts from your handoff packet. The new "
            "chat gets this chat's host, workspace, model, effort, preset and Claude login; "
            "its children, check-in and slot move to it, and this chat becomes a reference. "
            "Call it only when the user asks for a new chat, after the packet is written. A "
            "repeat call returns the same new chat."
        ),
        inputSchema=HAND_OFF_SCHEMA,
    ),
    types.Tool(
        name="answer_child_question",
        description=(
            "Pass the user's answer to a question (AskUserQuestion) that a session you started is "
            "waiting on. Ask the user first with ask_user. Never for tool permissions, plan "
            "approval, commands or MCP prompts: those are the user's to answer in the dock. "
            "Refuses when the user turned relaying off, the session is not yours, or the question "
            "is no longer pending."
        ),
        inputSchema=ANSWER_CHILD_QUESTION_SCHEMA,
    ),
    types.Tool(
        name="schedule_checkin",
        description=(
            "Create, change or pause the one recurring orchestrator check-in (a scheduled task "
            "on the OmniGent server). Hourly at most; each fire hands the check-in to "
            "session_id when given."
        ),
        inputSchema=SCHEDULE_CHECKIN_SCHEMA,
    ),
    types.Tool(
        name="list_prs",
        description=(
            "Pull requests with CI, mergeability and review, and the session that owns each: "
            "the server's cards (GET /v1/ae/prs) plus gh on the host. Says plainly when either "
            "source is missing. Also lists the orchestrated sessions. Read only."
        ),
        inputSchema=LIST_PRS_SCHEMA,
    ),
    types.Tool(
        name="relay_question",
        description=(
            "Show the user one waiting session's pop-up question and put his pick into that "
            "session. One session per call. The server builds the pop-up and refuses what cannot "
            "be relayed (then the user is told to answer in the session). Answers with answered, "
            "skipped or stopped, plus the session's name and link."
        ),
        inputSchema=RELAY_QUESTION_SCHEMA,
    ),
    types.Tool(
        name="deploy_now",
        description=(
            "Deploy the pending release now, over the sessions that are mid-turn. The server "
            "builds a pop-up naming who gets cut and any hold it ends; only the user's click "
            "on it starts the deploy. Takes no arguments: the tag is the pending one. Answers "
            "requested, waiting (the user chose to wait), by_itself (nothing to cut) or why "
            "it was refused."
        ),
        inputSchema=NO_ARGUMENTS_SCHEMA,
    ),
    types.Tool(
        name="deploy_hold",
        description=(
            "Hold the box's automatic deploys for 1 to 3 hours (set), or end a hold you set "
            "(end: the server builds a pop-up and only the user's click ends it). A hold that "
            "already runs longer is left alone, and a hold set any other way, in Admin Center "
            "for one, is reported and left alone. Only the master chat may call it."
        ),
        inputSchema=DEPLOY_HOLD_SCHEMA,
    ),
    types.Tool(
        name="ask_user",
        description=(
            "Ask the user one decision as a pop-up (an elicitation) and wait for the answer. "
            "Recommended option first. Answers with their pick, or with how to ask in chat "
            "when pop-ups are not available."
        ),
        inputSchema=ASK_USER_SCHEMA,
    ),
    types.Tool(
        name="set_session_model",
        description=(
            "Change the model or effort of your own session or one you started, under your "
            "preset's rules. It may apply at once and tell the user, ask them first in a "
            "pop-up, or "
            "be refused; the answer says which. A Codex helper takes effort changes only."
        ),
        inputSchema=SET_SESSION_MODEL_SCHEMA,
    ),
    types.Tool(
        name="report_review",
        description=(
            "After the final review of your work, record what it found: reviewers run, "
            "findings returned and findings fixed. Counts only; it feeds the preset run log. "
            "Calls in one run add up; pass call_id so a repeat of the same round is not "
            "counted twice."
        ),
        inputSchema=REPORT_REVIEW_SCHEMA,
    ),
    types.Tool(
        name="advise_preset",
        description=(
            "Lead-picks sessions only: ask the Decision-1 advisor which preset fits the task. "
            "Send a one-line neutral summary (no client, person or product names, no quoted "
            "text) and rough counts. Answers use (with the preset id) or decide_yourself."
        ),
        inputSchema=ADVISE_PRESET_SCHEMA,
    ),
    types.Tool(
        name="ask_judge",
        description=(
            "Ask the Decision-1 judge model for a quick typed judgment, any role. Use it to pick "
            "between named options (kind choice, 2 to 6 options), for a yes/no gate such as "
            "running the full suite or only scoped tests, asking for review now or fixing more, "
            "or being ready to hand off (kind yes_no), or to score a size or risk on ordered "
            "levels (kind score). Write the question in neutral words of your own: never paste "
            "the user's message, and never include names, client or company names, paths, links "
            "or secrets; the server refuses the question and names a reason code with a hint. "
            "Accepted shape: plain lower-case words, one or two short sentences, capitals only "
            "on the first word or tech acronyms (API, SSH), no slashes (write pass or fail), no "
            "dotted names, no quotes, no numbers of 4 or more digits, keys as lower_snake_case "
            "labels. In a batch each question is answered or refused on its own. Put numbers "
            "and booleans in facts and a one-line context saying what the choice is about. "
            "Send one question (kind, question, ...) or one to five in questions; a call is a "
            "full model step for you, so gather the open choices and ask them together. It "
            "returns answer and probs (probabilities, not reasons), or answers in order for "
            "questions. low_confidence true, or an error, means decide yourself; rate_limited "
            "carries retry_after_s, so decide yourself and do not retry sooner. Limits apply per "
            "call, per session, per hour and per minute."
        ),
        inputSchema=ASK_JUDGE_SCHEMA,
    ),
    types.Tool(
        name="preset_insights_read",
        description=(
            "Preset reviewer only: read how role presets performed since the last review "
            "(runs, model changes, preset switches, the presets). Answers due false with a "
            "reason when no review is due. Call it once."
        ),
        inputSchema=PRESET_INSIGHTS_READ_SCHEMA,
    ),
    types.Tool(
        name="submit_preset_suggestions",
        description=(
            "Preset reviewer only: submit the review's summary and at most five suggestions. "
            "The server checks them and answers an error naming what to fix. Call it once."
        ),
        inputSchema=SUBMIT_PRESET_SUGGESTIONS_SCHEMA,
    ),
]
TOOL_NAMES: tuple[str, ...] = tuple(tool.name for tool in TOOLS)
# The tools that change something. A propose-only agent's allowlist must not
# name any of these; ``tests/test_mcp.py`` holds the shipped YAMLs to it.
WRITING_TOOLS: frozenset[str] = frozenset(
    {
        "park_fork",
        "link_issue",
        "complete_task",
        "create_task",
        "cancel_task",
        "omni_set_status",
        "create_session",
        "post_message",
        "hand_off",
        "answer_child_question",
        "relay_question",
        "deploy_now",
        "deploy_hold",
        "schedule_checkin",
        "set_session_model",
        "report_review",
        "advise_preset",
        "ask_judge",
        "submit_preset_suggestions",
    }
)


def _text(payload: Any) -> list[types.TextContent]:
    """One JSON text block, indented like the worker's ``ok()``."""
    return [types.TextContent(type="text", text=json.dumps(payload, indent=2))]


def _message(status: int, data: Any) -> str:
    """The most useful sentence in a failed answer."""
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict) and error.get("message"):
            return f"{status} {error['message']}"
        if isinstance(error, str):
            return f"{status} {error}"
        detail = data.get("detail")
        if detail:
            return f"{status} {json.dumps(detail) if not isinstance(detail, str) else detail}"
    if isinstance(data, str) and data.strip():
        flat = " ".join(data.split())
        return f"{status} {flat[:200]}"
    return f"{status} (no body)"


class OmniClient:
    """The HTTP side of every tool: one call, one ``(status, body)`` answer.

    :param settings: Where the server is and the token to send.
    :param http: An ``httpx.AsyncClient`` to use instead of one built from
        *settings* (tests point it at the app through ``ASGITransport``).
    """

    def __init__(self, settings: Settings, *, http: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._http = http
        #: (expires at monotonic time, answer) of the last judge availability read.
        self.judge_seen: tuple[float, bool] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = http_client(self.settings)
        return self._http

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def call(
        self,
        method: str,
        path: str,
        *,
        json_body: Any | None = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        """Send one request. ``0`` and an error string when it never arrived."""
        if not self.settings.configured:
            return 0, {"error": {"message": self.settings.problem}}
        try:
            response = await self._client().request(method, path, json=json_body, params=params)
        except httpx.HTTPError as exc:
            # The class name only: an httpx error's text can carry the request
            # URL and its query, and this answer goes to the agent.
            reason = exc.__class__.__name__
            return 0, {
                "error": {"message": f"{self.settings.server_url} did not answer: {reason}"}
            }
        text = response.text
        data: Any = text
        if text.strip():
            try:
                data = json.loads(text)
            except ValueError:
                data = text
        else:
            data = None
        return response.status_code, data


# ── the tools ────────────────────────────────────────────────────────────


async def park_fork(client: OmniClient, args: dict[str, Any]) -> Any:
    status, data = await client.call("POST", "/v1/ae/lot/park", json_body=args)
    if status == 200 and isinstance(data, dict):
        return data
    error = data.get("error") if isinstance(data, dict) else None
    error = error if isinstance(error, dict) else {}
    note = error.get("note")
    if not note:
        # The server did not get as far as building the note (unreachable, not
        # configured, refused the body), so the agent still gets one to file
        # by hand: the same lines the worker would have written.
        note = build_notes(
            NoteFields(
                summary=summary_for(args.get("summary"), str(args.get("state", ""))),
                thread=str(args.get("thread", "")),
                repo=repo_slug(args.get("repo")),
                state=str(args.get("state", "")),
                next=str(args.get("next", "")),
                slot=str(args.get("slot", "")),
                quadrant=str(args.get("quadrant", "")),
                est=str(args.get("est", "")),
                from_=str(args.get("from", "")),
            ),
            args.get("checklist"),
        )
    return {
        "outcome": "unfiled",
        "reason": _message(status, data),
        "note": note,
        "instruction": error.get("instruction") or UNFILED_INSTRUCTION,
    }


async def list_tags(client: OmniClient, args: dict[str, Any]) -> Any:  # noqa: ARG001
    status, data = await client.call("GET", "/v1/ae/lot/tags")
    if status == 200 and isinstance(data, dict):
        return data
    return {"error": f"Could not read the tags: {_message(status, data)}"}


async def link_issue(client: OmniClient, args: dict[str, Any]) -> Any:
    task_id = str(args["task_id"])
    issue_url = str(args["issue_url"])
    body = {"url": issue_url, "label": args.get("label") or "GitHub issue"}
    status, data = await client.call("POST", f"/v1/ae/lot/{task_id}/link", json_body=body)
    if status == 200 and isinstance(data, dict):
        return data
    return {
        "outcome": "not_linked",
        "reason": _message(status, data),
        "issue_url": issue_url,
        "instruction": NOT_LINKED_INSTRUCTION,
    }


async def list_parked(client: OmniClient, args: dict[str, Any]) -> Any:
    params = {"status": args.get("status") or "open", "limit": int(args.get("limit") or 20)}
    status, data = await client.call("GET", "/v1/ae/lot", params=params)
    if status == 200 and isinstance(data, dict):
        return data
    return {"error": f"Could not read the lists: {_message(status, data)}"}


async def complete_task(client: OmniClient, args: dict[str, Any]) -> Any:
    task_id = str(args["task_id"])
    body = {"status": args.get("status") or "done", "summary": str(args.get("summary") or "")}
    status, data = await client.call("POST", f"/v1/ae/lot/{task_id}/complete", json_body=body)
    if status == 200 and isinstance(data, dict):
        return data
    return {"outcome": "not_completed", "task_id": task_id, "reason": _message(status, data)}


def _task_input_refusal(args: dict[str, Any]) -> str | None:
    """Why ``create_task`` cannot run, or ``None``: quadrant and est are both required."""
    valid = ", ".join(TASK_QUADRANT_AXES)
    quadrant = args.get("quadrant")
    if not isinstance(quadrant, str) or not quadrant.strip():
        return f"quadrant is required: one of {valid}."
    if quadrant not in TASK_QUADRANT_AXES:
        return f'quadrant "{quadrant}" is not one of {valid}.'
    est = args.get("est")
    if not isinstance(est, str) or not est.strip():
        return f"est is required: {ACCEPTED_ESTIMATES}."
    if task_estimate(est) is None:
        return f'est "{est}" maps to no estimate. Use {ACCEPTED_ESTIMATES}.'
    return None


async def create_task(client: OmniClient, args: dict[str, Any]) -> Any:
    # Refused here, before any request, so the agent is told what to supply.
    if refusal := _task_input_refusal(args):
        return {
            "outcome": "not_created",
            "reason": refusal,
            "instruction": (
                "Call create_task again with quadrant and est both set. Nothing was created."
            ),
        }
    status, data = await client.call("POST", "/v1/ae/lot/create", json_body=args)
    if status == 200 and isinstance(data, dict):
        return data
    error = data.get("error") if isinstance(data, dict) else None
    error = error if isinstance(error, dict) else {}
    return {
        "outcome": "not_created",
        "reason": _message(status, data),
        "lists": error.get("lists"),
        "instruction": error.get("instruction")
        or (
            "Tell the user the task was not created, and give them the title, list, date and time "
            "to add by hand."
        ),
    }


async def list_lists(client: OmniClient, args: dict[str, Any]) -> Any:  # noqa: ARG001
    status, data = await client.call("GET", "/v1/ae/lot/lists")
    if status == 200 and isinstance(data, dict):
        return data
    return {"error": f"Could not read the lists: {_message(status, data)}"}


async def cancel_task(client: OmniClient, args: dict[str, Any]) -> Any:
    task_id = str(args["task_id"])
    status, data = await client.call("POST", f"/v1/ae/lot/{quote(task_id, safe='')}/cancel")
    if status == 200 and isinstance(data, dict):
        return data
    return {"outcome": "not_cancelled", "task_id": task_id, "reason": _message(status, data)}


#: Statuses the summary reports as a count only; the rows are in ``detail: full``.
_CAPACITY_COUNTED = ("review", "parked", "reference", "unlabelled_running")
_CAPACITY_TITLE_CHARS = 40


def capacity_summary(data: dict[str, Any], settings: Settings | None = None) -> dict[str, Any]:
    """The few fields a lead reads from the capacity answer: slots, holders, blocked, counts.

    Holders are the working leads that hold a slot (helpers too when the Settings count them);
    the other working sessions are a count. Titles are cut and the NEXT and gate lines left
    out; ``detail: full`` has them.
    """

    def short(row: Any, *keep: str) -> dict[str, Any]:
        row = row if isinstance(row, dict) else {}
        out: dict[str, Any] = {
            "id": row.get("id"),
            "title": _link_safe_title(str(row.get("title") or "")),
        }
        if settings is not None and row.get("id"):
            out["url"] = session_url(settings, f"/c/{row['id']}")
        if len(out["title"]) > _CAPACITY_TITLE_CHARS:
            out["title"] = out["title"][: _CAPACITY_TITLE_CHARS - 3] + "..."
        out.update({key: row[key] for key in keep if row.get(key) not in (None, False)})
        return out

    limit = data.get("limit")
    used = data.get("slots_used")
    free = limit - used if isinstance(limit, int) and isinstance(used, int) else None
    counts_helpers = data.get("helpers_count") is True
    working = [row for row in data.get("working") or [] if isinstance(row, dict)]
    holders = [row for row in working if counts_helpers or not row.get("helper")]
    return {
        "limit": limit,
        "slots_used": used,
        "slots_free": max(0, free) if free is not None else None,
        "helpers_count": data.get("helpers_count"),
        "others_working": data.get("others_working"),
        "now": data.get("now"),
        "timezone": data.get("timezone"),
        "holders": [short(row, "elapsed") for row in holders],
        "helpers_working": len(working) - len(holders),
        "blocked": [short(row, "failed") for row in data.get("blocked") or []],
        "counts": {
            name: len(data.get(name) or [])
            for name in _CAPACITY_COUNTED
            if isinstance(data.get(name), list)
        },
        "detail": 'Call omni_capacity with detail "full" for every session, NEXT line and gate.',
    }


def _clean_capacity_titles(data: dict[str, Any]) -> dict[str, Any]:
    """The full capacity answer with every session title made link safe."""
    return {
        key: [
            {**row, "title": _link_safe_title(str(row["title"]))}
            if isinstance(row, dict) and row.get("title") is not None
            else row
            for row in value
        ]
        if isinstance(value, list)
        else value
        for key, value in data.items()
    }


async def omni_capacity(client: OmniClient, args: dict[str, Any]) -> Any:
    status, data = await client.call("GET", "/v1/ae/capacity")
    if status == 200 and isinstance(data, dict):
        if args.get("detail") == "full":
            return _clean_capacity_titles(data)
        return capacity_summary(data, client.settings)
    return {"error": f"Could not read the capacity: {_message(status, data)}"}


#: Rows the master chat's brief carries; the rest is a count.
YOUR_MOVE_LOT_ITEMS = 5
YOUR_MOVE_PULL_ITEMS = 10
MID_TURN_ITEMS = 15


def _failed(label: str, status: int, data: Any) -> dict[str, str]:
    return {"error": f"Could not read {label}: {_message(status, data)}"}


def _part_error(label: str, part: Any) -> dict[str, str] | None:
    """The plain sentence for a your-move part that is missing or has ``ok`` false."""
    if isinstance(part, dict) and part.get("ok") is True:
        return None
    error = part.get("error") if isinstance(part, dict) else None
    why = error.get("message") if isinstance(error, dict) else None
    return {"error": f"Could not read {label}: {why or 'no answer from the server'}"}


def _your_move_sessions(settings: Settings, part: Any) -> list[dict[str, Any]] | dict[str, str]:
    if (failed := _part_error("the sessions", part)) is not None:
        return failed
    return [
        {
            "id": row.get("id"),
            "title": _link_safe_title(str(row.get("title") or "")),
            "kind": row.get("kind"),
            "waiting": row.get("since"),
            "next": row.get("next"),
            "url": session_url(settings, f"/c/{row['id']}") if row.get("id") else None,
        }
        for row in part.get("items") or []
        if isinstance(row, dict)
    ]


def _nothing_read(label: str, part: dict[str, Any], items: list[Any]) -> dict[str, str] | None:
    """An ``ok`` part that read nothing: not set up, every repo failed, or not the caller's to see.

    A part with items passes its ``errors`` and ``note`` through beside them instead.
    """
    errors = [error for error in part.get("errors") or [] if isinstance(error, dict)]
    note = str(part.get("note") or "").strip()
    why = None
    if part.get("configured") is False:
        why = note or "it is not set up"
    elif not items and errors:
        why = f"{errors[0].get('repo')}: {errors[0].get('message')}"
    elif not items and note:
        why = note
    return {"error": f"Could not read {label}: {why}"} if why else None


def _your_move_lot(part: Any) -> dict[str, Any]:
    if (failed := _part_error("the Parking Lot", part)) is not None:
        return failed
    items = [task for task in part.get("items") or [] if isinstance(task, dict)]
    if (empty := _nothing_read("the Parking Lot", part, items)) is not None:
        return empty
    answer: dict[str, Any] = {
        "due": len(items),
        "items": [
            {
                "title": _link_safe_title(str(task.get("title") or "")),
                "due": task.get("resurfaces"),
                "url": task.get("url"),
            }
            for task in items[:YOUR_MOVE_LOT_ITEMS]
        ],
    }
    if part.get("note"):
        answer["note"] = part["note"]
    return answer


def _your_move_pulls(part: Any) -> dict[str, Any]:
    if (failed := _part_error("the pull requests", part)) is not None:
        return failed
    items = [pull for pull in part.get("items") or [] if isinstance(pull, dict)]
    if (empty := _nothing_read("the pull requests", part, items)) is not None:
        return empty
    answer: dict[str, Any] = {
        "open": len(items),
        "items": [
            {"url": pull.get("url"), "title": pull.get("title"), "ci": pull.get("ci")}
            for pull in items[:YOUR_MOVE_PULL_ITEMS]
        ],
    }
    for key in ("errors", "note"):
        if part.get(key):
            answer[key] = part[key]
    return answer


def _your_move_stopped(settings: Settings, part: Any) -> dict[str, Any]:
    """The failed sessions: cleaned title, link, a fixed reason phrase, the time; no error text."""
    if (failed := _part_error("the stopped sessions", part)) is not None:
        return failed
    return {
        "items": [
            {
                "title": _link_safe_title(str(row.get("title") or "")),
                "url": session_url(settings, f"/c/{row['id']}") if row.get("id") else None,
                "reason": row.get("reason"),
                "at": row.get("at"),
            }
            for row in part.get("items") or []
            if isinstance(row, dict)
        ],
        "more": part.get("more") or 0,
    }


async def your_move(client: OmniClient, args: dict[str, Any]) -> Any:  # noqa: ARG001
    """Everything waiting on the owner, from the your-move route and the attention counts."""
    (status, data), (a_status, a_data) = await asyncio.gather(
        client.call("GET", "/v1/ae/your-move"),
        client.call("GET", "/v1/ae/attention/summary"),
    )
    answer: dict[str, Any] = {}
    if status == 200 and isinstance(data, dict):
        answer["now"] = data.get("now")
        answer["timezone"] = data.get("timezone")
        rows = _your_move_sessions(client.settings, data.get("sessions"))
        answer["sessions"] = rows
        answer["counts"] = (
            dict(Counter(str(row["kind"]) for row in rows)) if isinstance(rows, list) else rows
        )
        answer["lot"] = _your_move_lot(data.get("lot"))
        answer["pulls"] = _your_move_pulls(data.get("pulls"))
        answer["stopped"] = _your_move_stopped(client.settings, data.get("stopped"))
    else:
        failed = _failed("what is waiting", status, data)
        answer |= {"sessions": failed, "lot": failed, "pulls": failed, "stopped": failed}
    counts = a_data.get("counts") if isinstance(a_data, dict) else None
    if a_status == 200 and isinstance(counts, dict):
        answer["admin"] = {"urgent": counts.get("urgent"), "review": counts.get("review")}
    else:
        answer["admin"] = _failed("the Admin Center counts", a_status, a_data)
    return answer


#: One pass line of the auto-update: ``<time> from=<tag> to=<tag> result=<r> [detail=...]``.
_PASS_LINE = re.compile(
    r"^(?P<at>\S+) from=(?P<from>\S+) to=(?P<to>\S+) result=(?P<result>\S+)"
    r"(?: detail=(?P<detail>.*))?$"
)
_GOES_AHEAD = re.compile(r"goes ahead anyway at (\d{1,2}):(\d{2})Z")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def parse_deploy_line(line: str) -> dict[str, Any] | None:
    """One line of the auto-update ``last`` or ``log`` file as a dict, ``None`` when it is not one.

    ``goes_ahead_at`` is set when the detail says "goes ahead anyway at HH:MMZ": the first
    such time on or after the line's own time.
    """
    match = _PASS_LINE.match(line.strip())
    if match is None:
        return None
    try:
        at = datetime.strptime(match["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    detail = match["detail"]
    parsed: dict[str, Any] = {
        "at": match["at"],
        "from": match["from"],
        "to": match["to"],
        "result": match["result"],
        "detail": detail,
        "goes_ahead_at": None,
    }
    ahead = _GOES_AHEAD.search(detail or "")
    if ahead is not None:
        hour, minute = int(ahead[1]), int(ahead[2])
        if hour < 24 and minute < 60:
            moment = at.replace(hour=hour, minute=minute, second=0)
            if moment < at.replace(second=0):
                moment += timedelta(days=1)
            parsed["goes_ahead_at"] = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    return parsed


def _state_dir() -> Path:
    return Path(os.environ.get("AE_AUTO_UPDATE_STATE") or Path.home() / ".omnigent-ae-auto-update")


def _tilde(path: Path) -> str:
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home) :] if text == home or text.startswith(home + os.sep) else text


def _read_pass_lines(directory: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """``(newest pass, newest result=ok line)`` from ``last`` and ``log``; raises ``OSError``."""
    newest = None
    for line in reversed((directory / "last").read_text(encoding="utf-8").splitlines()):
        if line.strip():
            newest = parse_deploy_line(line)
            break
    deployed = None
    try:
        log = (directory / "log").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        log = []
    for line in reversed(log):
        parsed = parse_deploy_line(line)
        if parsed is not None and parsed["result"] == "ok":
            deployed = parsed
            break
    return newest, deployed


def _without_emails(text: str) -> str:
    """*text* with every email address cut out: a hold's detail names who set it."""
    return _EMAIL.sub("someone", text)


#: result word of a pass line -> (state, which tag is running, whether ``to`` is pending).
#: "to" is the new tag, "from" the old, "to_else_from" the new one when the line names it
#: (a host rebuild runs after the server moved). Read from the ``status`` and ``fail`` calls
#: in deploy/auto-update.sh.
_DEPLOY_RESULTS: dict[str, tuple[str, str, bool]] = {
    "noop": ("up-to-date", "from", False),
    "ok": ("up-to-date", "to", False),
    "host-ok": ("up-to-date", "to_else_from", False),
    "host-failed": ("failed", "to_else_from", False),
    "host-deferred": ("waiting", "from", False),
    "deferred": ("waiting", "from", True),
    "waiting": ("waiting", "from", True),
    "held": ("held", "from", True),
    "on-hold": ("held", "from", True),
    "refused": ("failed", "from", True),
    "busy": ("failed", "from", True),
    "git-failed": ("failed", "from", True),
    "pull-failed": ("failed", "from", True),
    "dump-failed": ("failed", "from", True),
    "fetch-failed": ("failed", "from", True),
    "skipped": ("failed", "from", True),
    "rolled-back": ("failed", "from", False),
    "rollback-failed": ("failed", "from", False),
}


def _unknown_deploy(why: str) -> dict[str, Any]:
    """Every key the tool documents, for a state that could not be read."""
    return {
        "state": "unknown",
        "why": why,
        "running_tag": None,
        "pending_tag": None,
        "goes_ahead_at": None,
        "last_deploy": None,
    }


def _deploy_state(
    newest: dict[str, Any] | None, deployed: dict[str, Any] | None
) -> dict[str, Any]:
    """The state, the one-sentence why and the tags, from the newest pass and the last deploy."""
    if newest is None:
        return _unknown_deploy("The newest auto-update line could not be read.") | {
            "running_tag": (deployed or {}).get("to")
        }
    result = newest["result"]
    state, which, pends = _DEPLOY_RESULTS.get(result, ("unknown", "from", False))
    if which == "from" or (which == "to_else_from" and newest["to"] == "none"):
        running = newest["from"]
    else:
        running = newest["to"]
    if running == "none":
        running = (deployed or {}).get("to")
    pending = newest["to"] if pends and newest["to"] != "none" else None
    detail = newest["detail"] or ""
    # Only a hold's detail names a person; a fetch error's "git@host" is not one.
    why = (_without_emails(detail) if result == "on-hold" else detail) or {
        "noop": f"{running} is the newest release.",
        "ok": f"Deployed {running}.",
    }.get(result, f"The newest pass ended {result}.")
    if state == "unknown":
        why = f"The newest auto-update pass ended with the unrecognised result {result}."
    return {"state": state, "why": why, "running_tag": running, "pending_tag": pending}


async def deploy_status(client: OmniClient, args: dict[str, Any]) -> Any:  # noqa: ARG001
    """Where the automatic deploy stands, from the host's state files and the server."""
    directory = _state_dir()
    try:
        newest, deployed = await asyncio.to_thread(_read_pass_lines, directory)
        answer = _unknown_deploy("") | _deploy_state(newest, deployed)
        answer["goes_ahead_at"] = (newest or {}).get("goes_ahead_at")
        answer["last_deploy"] = (
            {"at": deployed["at"], "from": deployed["from"], "to": deployed["to"]}
            if deployed
            else None
        )
    except (OSError, UnicodeDecodeError):
        answer = _unknown_deploy(f"No auto-update state on this host ({_tilde(directory)}).")
    (h_status, h_data), (c_status, c_data) = await asyncio.gather(
        client.call("GET", "/v1/ae/deploy/hold"),
        client.call("GET", "/v1/ae/capacity"),
    )
    if h_status == 200 and isinstance(h_data, dict):
        answer["hold"] = {
            "held": h_data.get("held"),
            "until": h_data.get("until"),
            "remaining_s": h_data.get("remaining_s"),
        }
    else:
        answer["hold"] = _failed("the deploy hold", h_status, h_data)
    if c_status == 200 and isinstance(c_data, dict):
        running = [
            row
            for name in (
                "working",
                "blocked",
                "review",
                "parked",
                "reference",
                "unlabelled_running",
            )
            for row in c_data.get(name) or []
            if isinstance(row, dict) and row.get("live_status") == "running"
        ]
        answer["mid_turn"] = {
            "items": [
                {"id": row.get("id"), "title": row.get("title")}
                for row in running[:MID_TURN_ITEMS]
            ],
            "more": max(0, len(running) - MID_TURN_ITEMS),
        }
    else:
        answer["mid_turn"] = _failed("who is mid-turn", c_status, c_data)
    # 2026-11-27: the wrap-up call, only while it waits or for an hour after it ended.
    w_status, w_data = await client.call("GET", "/v1/ae/deploy/wrapup")
    if w_status == 200 and isinstance(w_data, dict) and w_data.get("recent"):
        answer["wrapup"] = {k: v for k, v in w_data.items() if k != "recent"}
    # 2026-11-27: the owner's deploy-now request, and a hold that beats it.
    r_status, r_data = await client.call("GET", "/v1/ae/deploy/now")
    if r_status == 200 and isinstance(r_data, dict) and r_data.get("state") != "none":
        answer["request"] = r_data
        if r_data.get("state") == "held":
            answer["request"]["why"] = (
                "A deploy was requested, but a hold is on and a hold always wins. Within 15 "
                "minutes of the request, the pass that finds the hold over takes it without "
                "asking again; after that the owner asks again."
            )
    return answer


async def omni_set_status(client: OmniClient, args: dict[str, Any]) -> Any:
    session_id = str(args["session_id"])
    value = str(args["status"])
    if value not in labels.STATUS_VALUES:
        return {"error": f"status must be one of {', '.join(labels.STATUS_VALUES)}; got {value!r}"}
    status, data = await client.call(
        "PATCH", f"/v1/sessions/{session_id}", json_body={"labels": {labels.STATUS: value}}
    )
    if status == 200 and isinstance(data, dict):
        stored = data.get("labels") if isinstance(data.get("labels"), dict) else {}
        return {
            "session_id": session_id,
            "status": value,
            "labels": labels.ae_labels_without_notes(stored),
        }
    return {"error": f"Could not set the status on {session_id}: {_message(status, data)}"}


def _item_text(item: dict[str, Any]) -> str:
    content = item.get("content")
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for part in content or []:
        if isinstance(part, dict):
            text = part.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
    return "\n".join(parts)


async def omni_transcript(client: OmniClient, args: dict[str, Any]) -> Any:
    session_id = str(args["session_id"])
    last_n = int(args.get("last_n") or DEFAULT_TRANSCRIPT_ITEMS)
    last_n = max(1, min(last_n, MAX_TRANSCRIPT_ITEMS))
    params = {"order": "desc", "limit": min(1000, last_n * _ITEMS_PER_MESSAGE)}
    status, data = await client.call("GET", f"/v1/sessions/{session_id}/items", params=params)
    if status != 200 or not isinstance(data, dict):
        return {"error": f"Could not read session {session_id}: {_message(status, data)}"}
    messages: list[dict[str, Any]] = []
    for item in data.get("data") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        text = _item_text(item)
        if not text.strip():
            continue
        messages.append(
            {
                "id": item.get("id"),
                "role": item.get("role"),
                "created_at": item.get("created_at"),
                "text": text,
            }
        )
        if len(messages) == last_n:
            break
    messages.reverse()
    return {"session_id": session_id, "count": len(messages), "items": messages}


# ── the orchestrator's tools (2026-09-25) ──────────────────────────────


def session_url(settings: Settings, path: str | None) -> str | None:
    """The session's page on the server the owner opens, from the route's ``/c/<id>`` path."""
    if not path or not settings.server_url:
        return None
    return f"{settings.server_url}{path}"


async def create_session(client: OmniClient, args: dict[str, Any]) -> Any:
    body = {key: value for key, value in args.items() if value not in (None, "")}
    if "orchestrator" not in body:
        # The runner puts the calling session's id in the MCP server's environment.
        caller = _caller_session()
        if caller:
            body["orchestrator"] = caller
    status, data = await client.call("POST", "/v1/ae/sessions", json_body=body)
    if status == 200 and isinstance(data, dict):
        return data | {"url": session_url(client.settings, data.get("path"))}
    error = data.get("error") if isinstance(data, dict) else None
    if status == 409 and isinstance(error, dict) and error.get("code") == "family_full":
        return {
            "outcome": "family_full",
            "reason": error.get("message"),
            "working": error.get("working") or [],
            "limit": error.get("limit"),
            "instruction": (
                "Nothing was started. Wait for one of your sessions to finish or set it to "
                "review, then start this one."
            ),
        }
    if status == 409 and isinstance(error, dict):
        instruction = (
            "Nothing was started. Give the user the handoff note as a block to paste into a new "
            "chat, and tell them every slot is taken."
            if body.get("standalone")
            else "Nothing was started. Ask the user with ask_user: wait for a slot (recommended), "
            "park one of the working sessions, or start it anyway with ride_unparked."
        )
        return {
            "outcome": "slots_full",
            "reason": error.get("message"),
            "working": error.get("working") or [],
            "limit": error.get("limit"),
            "instruction": instruction,
        }
    answer: dict[str, Any] = {"error": f"Could not start the session: {_message(status, data)}"}
    if isinstance(error, dict) and error.get("session_id"):
        answer["session_id"] = error["session_id"]
        answer["url"] = session_url(client.settings, error.get("path"))
    return answer


#: Hops of ``ae.handoff_to`` a message or check-in follows (a chain, with a loop guard).
HANDOFF_HOPS = 5
HANDOFF_TO_LABEL = "ae.handoff_to"


async def follow_handoff(client: OmniClient, session_id: str) -> str:
    """The lead that took over *session_id*, following ``ae.handoff_to`` up to five hops.

    A session without the label, an unreadable one, a loop and a chain past the cap all stop
    where they are, so the message still goes to the last session reached.
    """
    seen = {session_id}
    current = session_id
    for _ in range(HANDOFF_HOPS):
        status, session = await client.call("GET", f"/v1/sessions/{current}")
        held = session.get("labels") if status == 200 and isinstance(session, dict) else None
        target = str(held.get(HANDOFF_TO_LABEL, "")).strip() if isinstance(held, dict) else ""
        if not target or target in seen:
            break
        seen.add(target)
        current = target
    return current


#: A message to a session outside the caller's family is refused above this length.
POST_CONFIRM_MAX_CHARS = 2000
SEND_IT = "Send it"
DO_NOT_SEND = "Do not send"
_DELIVERY_CHECK_ITEMS = 6


async def _read_session(client: OmniClient, session_id: str) -> dict[str, Any] | None:
    status, data = await client.call("GET", f"/v1/sessions/{session_id}")
    return data if status == 200 and isinstance(data, dict) else None


def _session_label(row: dict[str, Any] | None, name: str) -> str:
    held = row.get("labels") if row else None
    return str(held.get(name) or "").strip() if isinstance(held, dict) else ""


def _is_fork_or_sub(row: dict[str, Any]) -> bool:
    """A fork (labels copied) or a sub-agent session: never a session its owner's lead started."""
    return bool(_session_label(row, FORK_SOURCE_LABEL) or row.get("parent_session_id"))


async def _checkin_names(client: OmniClient, session_id: str) -> bool:
    """Whether the check-in schedule on the server hands off to exactly *session_id*."""
    try:
        row = (await schedules.list_scheduled(client._client())).get(schedules.CHECKIN_NAME)
    except Exception:  # noqa: BLE001 (an unreadable schedule means no exemption, never a send)
        return False
    if not row or row.get("state") == "paused":
        return False
    return schedules.handoff_clause(session_id) in str(row.get("prompt") or "")


async def _in_family(
    client: OmniClient, caller: str, target: str, target_row: dict[str, Any]
) -> bool:
    """Whether the caller is *target*, started it, or was started by it (its lead)."""
    if not caller:
        return False
    if target == caller:
        return True
    if _session_label(target_row, labels.ORCH) == caller:
        return not _is_fork_or_sub(target_row)
    caller_row = await _read_session(client, caller)
    if caller_row is None or _is_fork_or_sub(caller_row):
        return False
    return _session_label(caller_row, labels.ORCH) == target


async def _delivered(client: OmniClient, target: str, text: str) -> bool:
    """Whether a user message with exactly *text* is among the target's newest messages."""
    seen = await omni_transcript(client, {"session_id": target, "last_n": _DELIVERY_CHECK_ITEMS})
    return any(
        item.get("role") == "user" and item.get("text") == text for item in seen.get("items") or []
    )


async def post_message(
    client: OmniClient, session: Any, args: dict[str, Any], *, confirmed: bool = False
) -> Any:
    """Post a user turn; ask the user first when the target is outside the caller's family.

    :param confirmed: The user's own tap already showed these words and this target (a relay
        pick in ``ask_user``), so no second pop-up.
    """
    session_id = str(args["session_id"])
    text = str(args["text"])
    if not text.strip():
        return {"error": "text is empty; nothing was posted"}
    target = await follow_handoff(client, session_id)
    row = await _read_session(client, target)
    if row is None:
        return {"error": f"Could not read session {target}; nothing was posted."}
    title = _clean_title(str(row.get("title") or "")) or target
    exempt = text == CHECKIN_TEXT and await _checkin_names(client, session_id)
    if not confirmed and not exempt:
        if not await _in_family(client, _caller_session(), target, row):
            refusal = await _confirm_outside(session, title, text)
            if refusal is not None:
                return refusal
    event = {
        "type": "message",
        "data": {"role": "user", "content": [{"type": "input_text", "text": text}]},
    }
    status, data = await client.call("POST", f"/v1/sessions/{target}/events", json_body=event)
    if not 200 <= status < 300:
        return {"error": f"Could not post to {target}: {_message(status, data)}"}
    answer: dict[str, Any] = {
        "posted": True,
        "session_id": target,
        "title": title,
        "status": status,
        "delivered": await _delivered(client, target, text),
    }
    if target != session_id:
        answer["forwarded_from"] = session_id
    return answer


async def _confirm_outside(session: Any, title: str, text: str) -> dict[str, Any] | None:
    """Ask the user about a message to a session this chat did not start; ``None`` means go."""
    if len(text) > POST_CONFIRM_MAX_CHARS:
        return {
            "error": (
                f"Not sent: a message to {title} (a session you did not start) may be "
                f"{POST_CONFIRM_MAX_CHARS} characters at most, and this one is {len(text)}."
            )
        }
    question = f'Send this to "{title}"? This chat did not start it.\n\n{text}'
    schema = {
        "type": "object",
        "properties": {
            "choice": {"type": "string", "title": title, "enum": [SEND_IT, DO_NOT_SEND]}
        },
        "required": ["choice"],
    }
    try:
        result = await session.elicit(question, schema)
    except Exception:  # noqa: BLE001 (a client without pop-ups must never send)
        return {
            "error": (
                "The message was not sent: a message to a session this chat did not start needs "
                "the user's confirmation, and pop-ups are not available here."
            )
        }
    if result.action == "accept" and (result.content or {}).get("choice") == SEND_IT:
        return None
    return {"posted": False, "reason": "The user chose not to send it."}


async def hand_off(client: OmniClient, args: dict[str, Any]) -> Any:
    """Hand the calling chat off to a fresh lead (``POST /v1/ae/sessions/{id}/handoff``)."""
    caller = _caller_session()
    if not caller:
        return {"error": _NO_OWN_ID.format(done="handed off")}
    body = {key: args[key] for key in ("packet", "title") if args.get(key)}
    status, data = await client.call("POST", f"/v1/ae/sessions/{caller}/handoff", json_body=body)
    if status != 200 or not isinstance(data, dict):
        return {"error": f"Could not hand off: {_message(status, data)}"}
    new = data.get("session_id")
    if data.get("ok") is False:
        data["next"] = (
            f"Handoff to {new} started but not finished: {data.get('problems')}. "
            "Call hand_off again to finish it; do not start new work here."
        )
    else:
        data["next"] = f"Handed off to {new}. Stop now; do not start new work or sessions here."
    return data


ORCH_LABEL = "ae.orch"
FORK_SOURCE_LABEL = "omnigent.fork.source_id"
_REFUSAL_TAIL = " The user can answer it in the parent chat's action dock."


def _refuse(why: str) -> dict[str, Any]:
    return {"error": f"Could not answer the child's question: {why}.{_REFUSAL_TAIL}"}


async def answer_child_question(client: OmniClient, args: dict[str, Any]) -> Any:
    """Pass the owner's answer to a family child's AskUserQuestion; refuse every other prompt."""
    # The lead is the calling session itself, never a caller-supplied id.
    parent = _caller_session()
    if not parent:
        return _refuse(
            "could not find this session's own id (OMNIGENT_RUNNER_PRIMARY_SESSION_ID is not set)"
        )
    child = str(args["child_session_id"])
    elicitation_id = str(args["elicitation_id"])
    status, roles = await client.call("GET", "/v1/ae/roles")
    if status != 200 or not isinstance(roles, dict):
        return _refuse(f"could not read the relay setting ({_message(status, roles)})")
    if roles.get("child_relay") is False:
        return _refuse("the user turned off 'Lead relays answers to child questions'")
    status, session = await client.call("GET", f"/v1/sessions/{child}")
    if status != 200 or not isinstance(session, dict):
        return _refuse(f"could not read the child session ({_message(status, session)})")
    session_labels = session.get("labels")
    labels = session_labels if isinstance(session_labels, dict) else {}
    owner = str(labels.get(ORCH_LABEL, "")).strip()
    if _is_fork_or_sub(session) or owner != parent:
        return _refuse(f"{child} is not a session {parent} started")
    pending = session.get("pending_elicitations")
    event = next(
        (
            e
            for e in (pending if isinstance(pending, list) else [])
            if isinstance(e, dict) and e.get("elicitation_id") == elicitation_id
        ),
        None,
    )
    if event is None:
        return {"error": f"Already answered: {elicitation_id} is not pending on {child}."}
    params = event.get("params")
    questions = plain_question(params if isinstance(params, dict) else {})
    if questions is None:
        return _refuse(
            "only a question the child asked can be relayed, not a tool permission, plan "
            "approval, command or MCP prompt"
        )
    if args.get("cancel") is True:
        body: dict[str, Any] = {"action": "decline"}
    else:
        content, why = answer_content(questions, args.get("answers"))
        if content is None:
            return {"error": f"Could not answer the child's question: {why}."}
        body = {"action": "accept", "content": content}
    status, data = await client.call(
        "POST", f"/v1/sessions/{child}/elicitations/{elicitation_id}/resolve", json_body=body
    )
    if 200 <= status < 300:
        return {"answered": True, "child_session_id": child, "elicitation_id": elicitation_id}
    return {"error": f"Could not answer the child's question: {_message(status, data)}"}


RELAY_THERE = "I will answer it there"
RELAY_SKIP = "Skip this one (ask me again later)"
RELAY_STOP = "Stop for now (keep the other {n} for later)"
RELAY_REASONS = {
    "tool_permission": "a tool permission",
    "plan_approval": "a plan approval",
    "command_approval": "a command approval",
    "mcp_form": "an MCP form",
    "multi_select": "a multi-select question",
    "several_questions": "several questions in one pop-up",
    "no_options": "a question with no options",
    "nothing_pending": "nothing any more",
    "label_not_showable": "an option the pop-up cannot show whole",
}


async def _choose(session: Any, message: str, options: list[str]) -> str | None:
    """Show *message* with *options* as a pop-up; the pick, or ``None`` on decline or cancel."""
    schema = {
        "type": "object",
        "properties": {"choice": {"type": "string", "title": message, "enum": options}},
        "required": ["choice"],
    }
    result = await session.elicit(message, schema)
    if result.action != "accept":
        return None
    picked = str((result.content or {}).get("choice") or "")
    return picked if picked in options else None


async def relay_question(client: OmniClient, session: Any, args: dict[str, Any]) -> Any:
    """Walk one waiting session: the server's pop-up, the owner's pick, then deliver by ticket."""
    session_id = str(args["session_id"])
    position, total = args.get("position"), args.get("total")
    if not isinstance(position, int) or not isinstance(total, int):
        return {"error": "position and total must be whole numbers; nothing was shown."}
    left = max(total - position, 0)
    caller = _caller_session()
    status, mine = await client.call("GET", "/v1/ae/master-chat")
    registered = mine.get("session_id") if status == 200 and isinstance(mine, dict) else None
    if not caller or registered != caller:
        return {
            "error": "Only the master chat walks the waiting sessions. Ask the owner's master "
            "chat to do it; nothing was shown."
        }
    status, data = await client.call(
        "POST",
        "/v1/ae/relay/prepare",
        json_body={"session_id": session_id, "position": position, "total": total},
    )
    if status != 200 or not isinstance(data, dict):
        return {"error": f"Could not prepare the question: {_message(status, data)}"}
    url = session_url(client.settings, f"/c/{session_id}")
    stopped = {"outcome": "stopped", "left": left, "url": url}
    relayable = data.get("relayable") is True
    title = str(data.get("title") or session_id)
    if relayable:
        message, options = str(data["message"]), [str(o) for o in data["options"]]
    else:
        why = RELAY_REASONS.get(str(data.get("reason")), "a prompt that cannot be relayed")
        options = [RELAY_THERE, RELAY_SKIP, RELAY_STOP.format(n=left)]
        message = (
            f"Master chat · question {position} of {total}\n"
            f"{title} waits on {why}. Open it here: {url or session_id}"
        )
    try:
        picked = await _choose(session, message, options)
    except Exception as exc:  # noqa: BLE001 (a client without pop-ups gets the error name)
        return {
            "error": f"Pop-ups are not available here ({exc.__class__.__name__}). "
            "Nothing was sent."
        }
    if picked is None or picked == options[-1]:
        return stopped
    if picked == options[-2]:
        return {"outcome": "skipped", "title": title, "url": url}
    if not relayable:
        return {
            "outcome": "answer_there",
            "reason": data.get("reason"),
            "title": title,
            "url": url,
        }
    # The ticket is in the path and the body is empty: the pick was recorded by the server when
    # the pop-up resolved, and nothing said here can change it.
    status, answer = await client.call(
        "POST", f"/v1/ae/relay/{quote(str(data['ticket']))}/deliver"
    )
    if status != 200 or not isinstance(answer, dict):
        return {"error": f"Not answered: {_message(status, answer)}", "url": url}
    return answer | {"url": session_url(client.settings, answer.get("path")) or url}


#: Pass results after which ``auto-update.sh`` backs off for a while (its FAIL_BACKOFF).
_BACKOFF_RESULTS = frozenset(
    {"refused", "busy", "git-failed", "pull-failed", "dump-failed", "host-failed"}
)


#: Pass results that leave the release unable to deploy yet (its image is still building, or
#: its tag is skipped): no deploy pop-up is offered for it.
_NOT_READY_RESULTS = frozenset({"waiting", "skipped"})


async def _is_master(client: OmniClient) -> bool:
    """Whether this call comes from the caller's registered master chat."""
    caller = _caller_session()
    status, mine = await client.call("GET", "/v1/ae/master-chat")
    registered = mine.get("session_id") if status == 200 and isinstance(mine, dict) else None
    return bool(caller) and registered == caller


async def _pending_release() -> tuple[str | None, bool]:
    """``(pending tag, whether the last pass backs off)`` from the host's pass lines."""
    try:
        newest, deployed = await asyncio.to_thread(_read_pass_lines, _state_dir())
    except (OSError, UnicodeDecodeError):
        return None, True
    if newest is None:
        return None, True
    if newest["result"] in _NOT_READY_RESULTS:
        return (
            None,
            False,
        )  # the image is still building or the tag was skipped: it cannot deploy yet
    pending = _deploy_state(newest, deployed)["pending_tag"]
    return pending, newest["result"] in _BACKOFF_RESULTS


async def deploy_now(client: OmniClient, session: Any, args: dict[str, Any]) -> Any:  # noqa: ARG001
    """Ask the server for a deploy pop-up, show it, and post the ticket on the deploy pick."""
    if not await _is_master(client):
        return {
            "error": "Only the master chat starts a deploy. Ask the owner's master chat; "
            "nothing was shown."
        }
    tag, backoff = await _pending_release()
    if tag is None:
        return {
            "error": "No release is ready to deploy: none is waiting, or its image is still "
            "building or its tag was skipped (deploy_status shows where it stands)."
        }
    for attempt in (1, 2):
        status, data = await client.call(
            "POST", "/v1/ae/deploy/now/prepare", json_body={"tag": tag, "backoff": backoff}
        )
        if status != 200 or not isinstance(data, dict):
            return {"error": f"Could not prepare the deploy: {_message(status, data)}"}
        if data.get("ticket") is not True:
            return {"outcome": "by_itself", "tag": tag, "message": data.get("message")}
        options = [str(o) for o in data["options"]]
        try:
            picked = await _choose(session, str(data["message"]), options)
        except Exception as exc:  # noqa: BLE001 (a client without pop-ups gets the error name)
            return {
                "error": f"Pop-ups are not available here ({exc.__class__.__name__}). "
                "Nothing was started."
            }
        if picked is None or picked == options[-1]:
            return {"outcome": "waiting", "tag": tag}
        # The ticket is in the path and there is no body: the pick was recorded by the server.
        status, answer = await client.call("POST", f"/v1/ae/deploy/now/{quote(str(data['id']))}")
        grew = (
            isinstance(answer, dict)
            and isinstance(answer.get("error"), dict)
            and answer["error"].get("busy_grew") is True
        )
        if status == 409 and grew and attempt == 1:
            continue  # more sessions turned busy while the pop-up was open: show the new list
        if status != 200 or not isinstance(answer, dict):
            return {"error": f"Not deployed: {_message(status, answer)}"}
        return {"outcome": "requested"} | answer
    return {"error": "Not deployed."}  # pragma: no cover (the loop returns on its second pass)


_NOT_MASTER_HOLD = (
    "Only the master chat sets or ends a deploy hold. Ask the owner's master chat; "
    "nothing was changed."
)


async def deploy_hold(client: OmniClient, session: Any, args: dict[str, Any]) -> Any:
    """Set a deploy hold, or end one behind the owner's pop-up; the answer is the server's."""
    action = args.get("action")
    if action not in ("set", "end"):
        return {"error": "action is set or end."}
    if not await _is_master(client):
        return {"error": _NOT_MASTER_HOLD}
    if action == "end":
        return await _end_hold(client, session)
    hours = args.get("hours")
    if not isinstance(hours, int) or isinstance(hours, bool) or not 1 <= hours <= 3:
        return {"error": "hours must be a whole number from 1 to 3; no hold was set."}
    status, data = await client.call(
        "POST", "/v1/ae/deploy/hold", json_body={"hours": hours, "via": "master_chat"}
    )
    if status != 200 or not isinstance(data, dict):
        return {"error": f"The deploy hold was not changed: {_message(status, data)}"}
    return data


async def _end_hold(client: OmniClient, session: Any) -> Any:
    """Ask the server for the end-the-hold pop-up, show it, post the ticket on the end pick."""
    status, data = await client.call("POST", "/v1/ae/deploy/hold/end/prepare")
    if status != 200 or not isinstance(data, dict):
        return {"error": f"The deploy hold was not changed: {_message(status, data)}"}
    if data.get("ticket") is not True:
        return {"outcome": "unchanged", "message": data.get("message")}
    options = [str(o) for o in data["options"]]
    try:
        picked = await _choose(session, str(data["message"]), options)
    except Exception as exc:  # noqa: BLE001 (a client without pop-ups gets the error name)
        return {
            "error": f"Pop-ups are not available here ({exc.__class__.__name__}). "
            "The hold was not ended."
        }
    if picked is None or picked == options[-1]:
        return {"outcome": "kept"}
    # The ticket is in the path and there is no body: the pick was recorded by the server.
    status, answer = await client.call("POST", f"/v1/ae/deploy/hold/end/{quote(str(data['id']))}")
    if status != 200 or not isinstance(answer, dict):
        return {"error": f"The hold was not ended: {_message(status, answer)}"}
    return {"outcome": "ended"} | answer


async def schedule_checkin(client: OmniClient, args: dict[str, Any]) -> Any:
    if not client.settings.configured:
        return {"error": client.settings.problem}
    http = client._client()
    try:
        existing = (await schedules.list_scheduled(http)).get(schedules.CHECKIN_NAME)
        if args.get("stop"):
            if existing is None:
                return {"name": schedules.CHECKIN_NAME, "action": "none", "state": "absent"}
            response = await http.patch(
                f"/v1/scheduled-tasks/{existing['id']}", json={"state": "paused"}
            )
            if response.status_code != 200:
                return {"error": f"Could not pause the check-in: {_message_of(response)}"}
            return {"name": schedules.CHECKIN_NAME, "id": existing["id"], "action": "paused"}
        zone, _ = await schedules.server_defaults(http)
        until_raw = str(args.get("until") or "").strip()
        # A lead that handed off must not point the check-in back at itself (2026-10-29).
        target = str(args.get("session_id") or "").strip()
        if target:
            target = await follow_handoff(client, target)
        try:
            until = date.fromisoformat(until_raw) if until_raw else None
            schedule = schedules.checkin_schedule(
                int(args.get("every_hours") or 1),
                until=until,
                session_id=target or None,
                note=str(args.get("note") or "").strip() or None,
                timezone=zone,
            )
        except ValueError as exc:
            return {"error": f"Nothing was scheduled: {exc}"}
        agent_id = (await schedules.agents_by_name(http)).get(schedules.CHECKIN_AGENT)
        if agent_id is None:
            return {
                "error": (
                    f"The {schedules.CHECKIN_AGENT} agent is not registered on the server; add "
                    "agents/orchestrator to OMNIGENT_BUILTIN_AGENT_DIRS and restart."
                )
            }
        body = schedule.body(agent_id)
        if existing is None:
            response = await http.post("/v1/scheduled-tasks", json=body)
            action = "created"
        else:
            drift = {
                key: body[key]
                for key in schedules.MANAGED_FIELDS
                if existing.get(key) != body[key]
            }
            if existing.get("state") == "paused":
                drift["state"] = "active"
            if not drift:
                return _checkin_answer(existing, "unchanged")
            response = await http.patch(f"/v1/scheduled-tasks/{existing['id']}", json=drift)
            action = "updated"
    except schedules.SeedError as exc:
        return {"error": f"Could not reach the scheduled tasks: {exc}"}
    except httpx.HTTPError as exc:
        return {"error": f"Could not reach the scheduled tasks: {exc.__class__.__name__}"}
    if response.status_code != 200:
        return {"error": f"Could not save the check-in: {_message_of(response)}"}
    return _checkin_answer(response.json(), action)


def _message_of(response: httpx.Response) -> str:
    try:
        data: Any = response.json()
    except ValueError:
        data = response.text
    return _message(response.status_code, data)


def _checkin_answer(row: dict[str, Any], action: str) -> dict[str, Any]:
    return {
        "name": row.get("name", schedules.CHECKIN_NAME),
        "id": row.get("id"),
        "action": action,
        "rrule": row.get("rrule"),
        "timezone": row.get("timezone"),
        "state": row.get("state"),
        "next_run_at": row.get("next_run_at"),
    }


def _owner(session: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": session.get("id"),
        "title": session.get("title"),
        "status": session.get("status"),
        "blocked": session.get("blocked"),
        "failed": session.get("failed"),
    }


def _attention(pr: dict[str, Any]) -> str | None:
    """What the orchestrator owes this pull request, if anything."""
    if pr.get("state") == "merged":
        return "close_out"
    if pr.get("state") != "open":
        return None
    if (pr.get("mergeable") or {}).get("state") in ("conflicted", "behind"):
        return "rebrief_conflict"
    if (pr.get("ci") or {}).get("state") == "failing":
        return "rebrief_ci"
    if (pr.get("review") or {}).get("state") == "changes_requested":
        return "rebrief_review"
    return None


async def list_prs(client: OmniClient, args: dict[str, Any]) -> Any:
    errors: list[str] = []
    status, data = await client.call("GET", "/v1/ae/sessions")
    orchestrated: list[dict[str, Any]] = []
    if status == 200 and isinstance(data, dict):
        orchestrated = [row for row in data.get("items") or [] if isinstance(row, dict)]
    else:
        errors.append(f"orchestrated sessions not read: {_message(status, data)}")
    by_url: dict[str, dict[str, Any]] = {}

    params = {"fresh": "true"} if args.get("fresh") else None
    status, data = await client.call("GET", "/v1/ae/prs", params=params)
    server: dict[str, Any]
    if status == 200 and isinstance(data, dict):
        server = {"configured": bool(data.get("configured")), "note": data.get("note")}
        for item in data.get("items") or []:
            if isinstance(item, dict) and item.get("url"):
                owners = [_owner(ref) for ref in item.get("sessions") or []]
                by_url[str(item["url"]).lower()] = item | {
                    "sessions": owners,
                    "source": ["server"],
                }
        for row in data.get("errors") or []:
            if isinstance(row, dict) and row.get("url"):
                errors.append(f"{row['url']}: {row.get('message')}")
    else:
        server = {"configured": False, "note": f"GET /v1/ae/prs failed: {_message(status, data)}"}

    if server["configured"]:
        for raw in args.get("urls") or []:
            parsed = prs.parse_pull_url(str(raw))
            if parsed is None:
                errors.append(f"{raw}: not a github.com pull request URL")
                continue
            repo, number = parsed
            url = f"https://github.com/{repo}/pull/{number}"
            if url in by_url:
                continue
            status, card = await client.call("GET", f"/v1/ae/prs/{repo}/{number}")
            if status == 200 and isinstance(card, dict):
                by_url[url] = card | {"sessions": [], "source": ["server"]}
            else:
                errors.append(f"{url}: {_message(status, card)}")

    repos = {str(repo).strip().lower() for repo in args.get("repos") or [] if str(repo).strip()}
    repos |= {str(row["repo"]) for row in orchestrated if row.get("repo")}
    gh_state = await gh.status()
    if gh_state["available"] and repos:
        states = ["open", "merged"] if args.get("include_merged") else ["open"]
        for repo in sorted(repos):
            for state in states:
                try:
                    cards = await gh.pull_requests(
                        gh_state["binary"], repo, state=state, limit=30 if state == "open" else 10
                    )
                except RuntimeError as exc:
                    errors.append(str(exc))
                    continue
                for card in cards:
                    url = str(card.get("url") or "").lower()
                    if not url:
                        continue
                    held = by_url.get(url)
                    if held is not None:
                        held["source"] = [*held["source"], "gh"]
                        continue
                    by_url[url] = card | {"sessions": [], "source": ["gh"]}

    for row in orchestrated:
        row["url"] = session_url(client.settings, row.get("path"))
    for pr in by_url.values():
        if not pr["sessions"]:
            pr["sessions"] = [
                _owner(row)
                for row in orchestrated
                if row.get("repo") == pr.get("repo")
                and row.get("branch")
                and row.get("branch") == pr.get("head_ref")
            ]
        for owner in pr["sessions"]:
            owner["url"] = session_url(client.settings, owner["id"] and f"/c/{owner['id']}")
        pr["attention"] = _attention(pr)
        pr.pop("merge", None)
    items = sorted(by_url.values(), key=lambda pr: str(pr.get("updated_at") or ""), reverse=True)
    return {
        "prs": items,
        "sessions": orchestrated,
        "server_cards": server,
        "gh": {"available": gh_state["available"], "reason": gh_state["reason"]},
        "errors": errors,
    }


_RELAY_FORBIDDEN = ("`", "$", "|", ";", "&", "<", ">", "\\", "http")
RELAY_LABEL_CHARS = 80
_RELAY_REFUSAL = (
    "A relay option must be a short plain label: at most 80 characters, one line, no command, "
    'link or code. Offer that choice as "Answer it in chat" instead. No pop-up was shown.'
)


def _relay_label_ok(label: str) -> bool:
    return (
        0 < len(label) <= RELAY_LABEL_CHARS
        and "\n" not in label
        and "\r" not in label
        and not any(bad in label.lower() for bad in _RELAY_FORBIDDEN)
    )


def _relay_note(options: list[str], relay: list[str], title: str) -> str:
    """The pop-up text for a relay ask: every option in order, the relay ones marked.

    A surface that collects no fields (an approve card, the REPL) accepts with the enum value
    equal to ``allow`` when one is shown, else the first (``build_accept_content_from_schema``,
    an exact comparison against the shown labels, where the first carries "(Recommended)"), so
    when that pick is a relay option the text says approving without choosing sends it.
    """
    lines = [
        f'{n}. {option} (sent to the session "{title}", exactly these words)'
        if option in relay
        else f"{n}. {option}"
        for n, option in enumerate(options, 1)
    ]
    note = "\n\nOptions:\n" + "\n".join(lines)
    blind = "allow" if "allow" in options[1:] else options[0]
    if blind in relay:
        note += f'\n\nApproving without choosing sends "{blind}" to the session "{title}".'
    return note


async def ask_user(client: OmniClient, session: Any, args: dict[str, Any]) -> Any:
    question = " ".join(str(args.get("question") or "").split())
    options = [" ".join(str(option).split()) for option in args.get("options") or []]
    options = [option for option in options if option]
    if not question or not 2 <= len(options) <= 4:
        return {"error": "ask_user needs a question and two to four options"}
    relay_to = str(args.get("relay_to") or "").strip()
    relay_raw = [str(option) for option in args.get("relay_options") or []]
    relay = [" ".join(option.split()) for option in relay_raw]
    target_title = ""
    if relay_to or relay:
        if not relay_to or not relay or not set(relay) <= set(options):
            return {
                "error": "relay_to and relay_options go together, and each relay option "
                "must also be in options."
            }
        if not all(_relay_label_ok(label) for label in relay_raw):
            return {"error": _RELAY_REFUSAL}
        relay_to = await follow_handoff(client, relay_to)
        row = await _read_session(client, relay_to)
        if row is None:
            return {"error": f"Could not read session {relay_to}; no pop-up was shown."}
        target_title = _clean_title(str(row.get("title") or "")) or relay_to
        question += _relay_note(options, relay, target_title)
    shown = [f"{options[0]} (Recommended)", *options[1:]]
    schema = {
        "type": "object",
        "properties": {
            "choice": {"type": "string", "title": question, "enum": shown},
        },
        "required": ["choice"],
    }
    fallback = (
        "Ask in chat instead: the question on one line, then the options numbered, "
        "recommended first. Wait for the answer."
    )
    try:
        result = await session.elicit(question, schema)
    except Exception as exc:  # noqa: BLE001 - a client without elicitation is a fallback
        return {
            "answer": None,
            "reason": f"pop-ups are not available here: {exc.__class__.__name__}",
            "instruction": fallback,
        }
    if result.action != "accept":
        return {"answer": None, "action": result.action, "instruction": "The user dismissed it."}
    picked = str((result.content or {}).get("choice") or "")
    if picked in shown:
        picked = options[shown.index(picked)]
    answer: dict[str, Any] = {
        "answer": picked,
        "action": "accept",
        "recommended": picked == options[0],
    }
    if relay_to and picked in relay:
        sent = await post_message(
            client, session, {"session_id": relay_to, "text": picked}, confirmed=True
        )
        answer["relayed"] = (
            {
                "session_id": sent["session_id"],
                "title": sent["title"],
                "delivered": sent["delivered"],
            }
            if sent.get("posted")
            else {"session_id": relay_to, "title": target_title, "error": sent.get("error")}
        )
    return answer


async def set_session_model(client: OmniClient, session: Any, args: dict[str, Any]) -> Any:
    """Change a session's model or effort; on ``needs_approval`` ask the owner, then confirm."""
    session_id = str(args["session_id"])
    body = {
        key: args.get(key)
        for key in ("model", "effort", "reason")
        if args.get(key) not in (None, "")
    }
    caller = _caller_session()
    if not caller:
        # Without a caller the route would treat this as the browser and skip the rules.
        return {
            "error": (
                "Could not find this session's own id (OMNIGENT_RUNNER_PRIMARY_SESSION_ID is "
                "not set), so nothing was changed. Ask the user to change the model in the picker."
            )
        }
    body["caller"] = caller
    path = f"/v1/ae/sessions/{session_id}/model"
    status, data = await client.call("POST", path, json_body=body)
    if status != 200 or not isinstance(data, dict):
        return {"error": f"Could not change the model: {_message(status, data)}"}
    if data.get("status") != "needs_approval":
        return data
    options = list(data.get("options") or [])
    if len(options) < 2:
        return data | {"instruction": "Ask the user in chat whether to make this change."}
    asked = await ask_user(client, session, {"question": data.get("question"), "options": options})
    if "reason" in asked:
        # No pop-ups on this client: hand the question back for the chat.
        return data | {
            "instruction": (
                "Ask the user in chat: the question on one line, then the two options, "
                "recommended "
                "first. If they say yes, call set_session_model again."
            )
        }
    if asked.get("answer") != options[0]:
        return data | {"status": "declined"}
    status, confirmed = await client.call("POST", path, json_body=body | {"confirmed": True})
    if status != 200 or not isinstance(confirmed, dict):
        return {"error": f"Could not change the model: {_message(status, confirmed)}"}
    if confirmed.get("status") == "changed":
        confirmed["approved"] = "owner"
    return confirmed


async def report_review(client: OmniClient, args: dict[str, Any]) -> Any:
    """Record the lead's review counts for the preset run log, as the calling session."""
    caller = (
        os.environ.get("OMNIGENT_RUNNER_PRIMARY_SESSION_ID")
        or os.environ.get("OMNIGENT_TERMINAL_LAUNCH_SESSION_ID")
        or ""
    ).strip()
    if not caller:
        return {
            "error": (
                "Could not find this session's own id (OMNIGENT_RUNNER_PRIMARY_SESSION_ID is "
                "not set), so nothing was recorded."
            )
        }
    body = {key: args.get(key) for key in REPORT_REVIEW_SCHEMA["required"]}
    if args.get("call_id") is not None:
        body["call_id"] = args["call_id"]
    if args.get("personas") is not None:
        body["personas"] = args["personas"]
    status, data = await client.call(
        "POST", f"/v1/ae/sessions/{caller}/review-report", json_body=body
    )
    if status != 200 or not isinstance(data, dict):
        return {"error": f"Could not record the review: {_message(status, data)}"}
    return data


def _caller_session() -> str:
    return (
        os.environ.get("OMNIGENT_RUNNER_PRIMARY_SESSION_ID")
        or os.environ.get("OMNIGENT_TERMINAL_LAUNCH_SESSION_ID")
        or ""
    ).strip()


_NO_OWN_ID = (
    "Could not find this session's own id (OMNIGENT_RUNNER_PRIMARY_SESSION_ID is not set), "
    "so nothing was {done}."
)


async def preset_insights_read(client: OmniClient, args: dict[str, Any]) -> Any:  # noqa: ARG001
    """The preset reviewer's one read, as the calling session."""
    caller = _caller_session()
    if not caller:
        return {"error": _NO_OWN_ID.format(done="read")}
    status, data = await client.call(
        "POST", f"/v1/ae/sessions/{caller}/preset-insights", json_body={}
    )
    if status != 200 or not isinstance(data, dict):
        return {"error": f"Could not read the preset insights: {_message(status, data)}"}
    return data


async def submit_preset_suggestions(client: OmniClient, args: dict[str, Any]) -> Any:
    """Submit the reviewer's suggestions, as the calling session."""
    caller = _caller_session()
    if not caller:
        return {"error": _NO_OWN_ID.format(done="submitted")}
    body = {key: args.get(key) for key in SUBMIT_PRESET_SUGGESTIONS_SCHEMA["properties"]}
    status, data = await client.call(
        "POST", f"/v1/ae/sessions/{caller}/preset-suggestions", json_body=body
    )
    if status != 200 or not isinstance(data, dict):
        return {"error": f"Could not submit the suggestions: {_message(status, data)}"}
    return data


async def advise_preset(client: OmniClient, args: dict[str, Any]) -> Any:
    """Ask the advisor which preset fits, as the calling session. The key stays on the server."""
    caller = _caller_session()
    if not caller:
        return {"verdict": "decide_yourself", "reason": "no_session_id"}
    body = {k: args[k] for k in ADVISE_PRESET_SCHEMA["properties"] if k in args}
    status, data = await client.call("POST", f"/v1/ae/sessions/{caller}/advise", json_body=body)
    if status != 200 or not isinstance(data, dict):
        return {"verdict": "decide_yourself", "reason": "error"}
    return data


async def ask_judge(client: OmniClient, args: dict[str, Any]) -> Any:
    """Ask the judge as the calling session. The key stays on the server."""
    caller = _caller_session()
    if not caller:
        return {"answer": None, "probs": {}, "low_confidence": True, "error": "no_session_id"}
    body = {k: args[k] for k in ASK_JUDGE_SCHEMA["properties"] if k in args}
    status, data = await client.call("POST", f"/v1/ae/sessions/{caller}/judge", json_body=body)
    if status != 200 or not isinstance(data, dict):
        return {"answer": None, "probs": {}, "low_confidence": True, "error": "error"}
    return data


HANDLERS = {
    "park_fork": park_fork,
    "list_tags": list_tags,
    "link_issue": link_issue,
    "list_parked": list_parked,
    "complete_task": complete_task,
    "create_task": create_task,
    "list_lists": list_lists,
    "cancel_task": cancel_task,
    "omni_capacity": omni_capacity,
    "your_move": your_move,
    "deploy_status": deploy_status,
    "omni_set_status": omni_set_status,
    "omni_transcript": omni_transcript,
    "create_session": create_session,
    "hand_off": hand_off,
    "answer_child_question": answer_child_question,
    "schedule_checkin": schedule_checkin,
    "list_prs": list_prs,
    "report_review": report_review,
    "advise_preset": advise_preset,
    "ask_judge": ask_judge,
    "preset_insights_read": preset_insights_read,
    "submit_preset_suggestions": submit_preset_suggestions,
}
# Tools that talk to the owner through the MCP session alone (none now: ask_user reads the
# server to name a relay target, and post_message to confirm one).
SESSION_HANDLERS: dict[str, Any] = {}
# Tools that need both: the server for the change and the MCP session to ask the owner.
CLIENT_SESSION_HANDLERS = {
    "set_session_model": set_session_model,
    "relay_question": relay_question,
    "deploy_now": deploy_now,
    "deploy_hold": deploy_hold,
    "ask_user": ask_user,
    "post_message": post_message,
}


#: Tools that exist only while the Decision-1 judge model is available to the caller.
JUDGE_TOOLS: frozenset[str] = frozenset({"advise_preset", "ask_judge"})
JUDGE_CACHE_S = 60.0
#: A read that failed (no answer, or a status other than 200) is retried sooner.
JUDGE_FAIL_CACHE_S = 5.0
JUDGE_TIMEOUT_S = 2.0


async def _judge_available(client: OmniClient) -> bool:
    """Whether ``GET /v1/ae/decision`` says ``available``; any other answer is no.

    Added 2026-11-07: agents never see the judge tools while the model is off. Cached 60 s (5 s
    when the read failed) per client, read with a 2 s timeout. A chat already open keeps the
    list it was given.
    """
    now = time.monotonic()
    hit = client.judge_seen
    if hit and hit[0] > now:
        return hit[1]
    try:
        status, data = await asyncio.wait_for(
            client.call("GET", "/v1/ae/decision"), timeout=JUDGE_TIMEOUT_S
        )
        readable = status == 200 and isinstance(data, dict)
        ok = readable and data.get("available") is True
    except Exception:  # noqa: BLE001 (unreadable means hidden)
        readable, ok = False, False
    client.judge_seen = (now + (JUDGE_CACHE_S if readable else JUDGE_FAIL_CACHE_S), ok)
    return ok


def create_server(client: OmniClient) -> Server:
    """The MCP server over *client*: every tool in :data:`TOOLS`, each answer a JSON text block."""
    server: Server = Server(SERVER_NAME)

    @server.list_tools()
    async def _list_tools() -> list[types.Tool]:
        if await _judge_available(client):
            return list(TOOLS)
        return [tool for tool in TOOLS if tool.name not in JUDGE_TOOLS]

    @server.call_tool()
    async def _call_tool(
        name: str, arguments: dict[str, Any] | None
    ) -> Sequence[types.TextContent]:
        handler = HANDLERS.get(name)
        asker = SESSION_HANDLERS.get(name)
        both = CLIENT_SESSION_HANDLERS.get(name)
        if handler is None and asker is None and both is None:
            return _text({"error": f"unknown tool {name!r}; tools are {', '.join(TOOL_NAMES)}"})
        try:
            if both is not None:
                return _text(
                    await both(client, server.request_context.session, dict(arguments or {}))
                )
            if asker is not None:
                return _text(await asker(server.request_context.session, dict(arguments or {})))
            assert handler is not None
            return _text(await handler(client, dict(arguments or {})))
        except Exception as exc:
            _logger.exception("tool %s failed", name)
            if isinstance(exc, httpx.HTTPError):
                # Same as call(): an httpx error's text can carry the URL.
                return _text({"error": f"{name} failed: {exc.__class__.__name__}"})
            return _text({"error": f"{name} failed: {exc.__class__.__name__}: {exc}"})

    return server


async def serve(client: OmniClient) -> None:
    """Run the server over stdio until the client hangs up."""
    server = create_server(client)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> int:
    """``python -m ae_omni_policies.mcp``: stdio, settings from the environment."""
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    settings = Settings.from_env()
    if not settings.configured:
        # Start anyway: the agent then reads why every call fails, instead of
        # the harness reporting a dead MCP with no reason.
        _logger.warning("%s", settings.problem)
    client = OmniClient(settings)
    try:
        asyncio.run(serve(client))
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "CLIENT_SESSION_HANDLERS",
    "HANDLERS",
    "SESSION_HANDLERS",
    "TOOLS",
    "TOOL_NAMES",
    "WRITING_TOOLS",
    "OmniClient",
    "create_server",
    "main",
    "serve",
]
