"""The scheduled task, seeded by name through ``POST /v1/scheduled-tasks``.

Scheduled tasks are rows, not config: upstream creates them through its API
and the Tasks page (``web/src/pages/TasksPage.tsx``) lists them. So the
shutdown note is declared here as data and written by
:func:`seed`, which ``scripts/seed-schedules.py`` runs as
``just schedules-seed <server-url>``. Idempotent by name: list first, create
what is missing, patch what drifted, leave the rest alone (a task the owner paused
stays paused; ``state`` is never sent), and delete a task named in :data:`RETIRED`.
Written 2026-09-23 (Phase 5).

Times decided 2026-09-23 (the owner): the shutdown note on weekdays at 17:30, in the server's own
zone (``AE_TASK_STORE_TZ``, read through ``GET /v1/ae/schedule-defaults`` since 2026-10-22;
``America/Los_Angeles`` on the box), as RRULEs in
upstream's grammar (``omnigent/server/scheduled/rrule.py``; the floor is one
hour, so daily rules are far inside it). The agent is propose-only, so a
run that spends more than a couple of dollars is a run that went somewhere it
should not; ``max_cost_usd`` says so.

Where a run happens is resolved at fire time, not here: with no ``host_id``
the server picks the owner's online host and defaults the workspace to that
host's home directory, and records a failed run when no host is online. The
box host (``omnigent host``, handoff section 10) is what makes a fire real.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from ae_omni_policies.notes import DEFAULT_TZ
from ae_omni_policies.omni import SERVER_URL_ENV, TOKEN_ENV, Settings, http_client, stored_token

# A Schedule's zone until seed() or the check-in sets the server's own.
TIMEZONE = DEFAULT_TZ
WEEKDAYS = "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
# Per run. A brief costs cents; a cap of two dollars leaves room for a long
# transcript read and stops a loop before it matters.
MAX_COST_USD = 2.0
# The sidebar project each run session opens in (the task-project core patch,
# 2026-10-13), by name; the seeder resolves it through GET /v1/projects. None
# since 2026-10-22: a create that names no project lands in the server's own
# OMNIGENT_SCHEDULED_TASK_DEFAULT_PROJECT ("Automation Notes" on the box), which
# seed() also reads from the server to file a row created before that project.
PROJECT: str | None = None

SHUTDOWN_PROMPT = (
    "Run the end-of-day shutdown note now. For every working session, read its newest "
    "messages with your tools and draft the handoff note your instructions describe, "
    "then stop. Nobody is present: never ask, never change a status, never file."
)


@dataclass(frozen=True)
class Schedule:
    """One scheduled task as ``POST /v1/scheduled-tasks`` takes it, minus the agent id.

    :param name: The row's name; the idempotency key.
    :param agent: The built-in agent's name (the directory under ``agents/``).
    :param rrule: The recurrence in upstream's grammar.
    :param prompt: The user turn each fire sends; the rules live in the agent YAML.
    :param timezone: IANA zone the RRULE is evaluated in.
    :param max_cost_usd: The per-run spend cap.
    :param project: The project run sessions open in, by name, or ``None``.
    """

    name: str
    agent: str
    rrule: str
    prompt: str
    timezone: str = TIMEZONE
    max_cost_usd: float = MAX_COST_USD
    project: str | None = PROJECT

    def body(self, agent_id: str) -> dict[str, Any]:
        """The create body for this schedule bound to *agent_id*."""
        return {
            "name": self.name,
            "prompt": self.prompt,
            "rrule": self.rrule,
            "agent_id": agent_id,
            "timezone": self.timezone,
            "max_cost_usd": self.max_cost_usd,
        }


SHUTDOWN = Schedule(
    name="AE shutdown note",
    agent="shutdown",
    rrule=f"{WEEKDAYS};BYHOUR=17;BYMINUTE=30",
    prompt=SHUTDOWN_PROMPT,
)
SCHEDULES: tuple[Schedule, ...] = (SHUTDOWN,)
# Names of tasks the seeder deletes: the steward's 08:00 run was replaced by the master chat's
# morning brief (2026-11-28). Only a task with exactly one of these names is ever deleted.
RETIRED: tuple[str, ...] = ("AE steward",)

# The orchestrator's check-in (2026-09-25): rows, all with this name, that the
# orchestrator agent writes itself through the ``schedule_checkin`` tool, not
# the seeder: how often depends on the work in flight. Since 2026-12-02 each chat
# owns its own row (the session its prompt names); the name stays shared because the
# web rail and the waker key on it. Upstream's floor is one hour and a rule must
# fire at least twice, so a check-in is hourly or slower; the server relays each
# fire into the chat its row names and never starts a fresh session for it.
CHECKIN_NAME = "AE orchestrator check-in"
CHECKIN_AGENT = "orchestrator"
MAX_CHECKIN_HOURS = 24
#: The longest chat label a check-in name carries after the prefix.
CHECKIN_LABEL_CHARS = 40
_CHECKIN_PREFIX = CHECKIN_NAME + ": "
_LEADING_NON_WORD = re.compile(r"^[\W_]+")


def name_key(name: object) -> str:
    """The form the server compares task names in: trimmed and case-folded.

    Every caller that looks a task up by name uses this, so a row the server would refuse as a
    duplicate is found instead of created again (2026-12-11).
    """
    return str(name or "").strip().casefold()


_CHECKIN_NAMED = re.compile(re.escape(CHECKIN_NAME.casefold()) + r"(?!\w)")


def is_checkin_name(name: object) -> bool:
    """Whether *name* starts with the check-in prefix, however it is spaced or punctuated.

    ``AE orchestrator check-inX`` is not a check-in. The server's relay uses the same rule.
    """
    if not isinstance(name, str):
        return False
    plain = " ".join(unicodedata.normalize("NFKC", name).split()).casefold()
    return _CHECKIN_NAMED.match(plain) is not None


def checkin_label(title: str | None) -> str:
    """A chat title as a check-in label: no leading glyph or emoji, one space between words,
    cut to :data:`CHECKIN_LABEL_CHARS` at a word boundary."""
    text = _LEADING_NON_WORD.sub("", " ".join((title or "").split()))
    if len(text) <= CHECKIN_LABEL_CHARS:
        return text
    cut = text[:CHECKIN_LABEL_CHARS]
    if text[CHECKIN_LABEL_CHARS] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip()


def checkin_name(label: str | None) -> str:
    """``AE orchestrator check-in: <label>`` for the owning chat's title; the bare prefix
    when the label is empty."""
    cleaned = checkin_label(label)
    return f"{_CHECKIN_PREFIX}{cleaned}" if cleaned else CHECKIN_NAME


def unique_checkin_name(name: str, taken: Iterable[object]) -> str:
    """*name*, or ``name (2)``, ``name (3)``, the first one no name in *taken* has.

    The bare prefix gains ``: (2)`` instead, so every numbered name still passes
    :func:`is_checkin_name`.

    The server refuses two tasks of one owner with the same name (2026-12-11), so two chats
    with the same title get distinct rows. Compared the way the server does: trimmed and
    case-insensitive.
    """
    used = {name_key(t) for t in taken if isinstance(t, str)}
    # The bare prefix gains ": (2)", so every numbered name still passes is_checkin_name.
    stem = f"{_CHECKIN_PREFIX}" if name == CHECKIN_NAME else f"{name} "
    candidate, n = name, 1
    while name_key(candidate) in used:
        n += 1
        candidate = f"{stem}({n})"
    return candidate


def checkin_rrule(every_hours: int, until: date | None = None, tz: str = TIMEZONE) -> str:
    """``FREQ=HOURLY;INTERVAL=n``, ending after *until* (a local date) when given.

    RFC 5545 wants ``UNTIL`` in UTC when the start is zoned, so the last
    minute of *until* in *tz* is converted.

    :raises ValueError: When *every_hours* is outside one to :data:`MAX_CHECKIN_HOURS`.
    """
    if not 1 <= every_hours <= MAX_CHECKIN_HOURS:
        raise ValueError(f"every_hours must be 1 to {MAX_CHECKIN_HOURS}; got {every_hours}")
    rule = f"FREQ=HOURLY;INTERVAL={every_hours}"
    if until is not None:
        end = datetime.combine(until, time(23, 59, 59), ZoneInfo(tz)).astimezone(UTC)
        rule += f";UNTIL={end.strftime('%Y%m%dT%H%M%SZ')}"
    return rule


#: The one line a scheduled check-in posts to the orchestrator session; ``post_message`` lets
#: exactly this text through without asking the user.
CHECKIN_TEXT = "Check-in: run your check-in now."


#: What the managed check-in prompt ends with; the owner is read only from a prompt that does.
CHECKIN_TAIL = (
    " Then stop. Only if that call fails, run the check-in yourself as your instructions describe."
)
#: Words a focus note may not hold (lower case): they are the managed clause's own.
_NOTE_REFUSED = ("session_id", "hand it to")


def handoff_clause(session_id: str) -> str:
    """The hand-off instruction for *session_id*; ``post_message`` looks for exactly this."""
    return (
        f"Hand it to the orchestrator session the person talks to: call post_message once "
        f'with session_id {session_id} and the text "{CHECKIN_TEXT}"'
    )


def checkin_prompt(session_id: str, note: str | None) -> str:
    """What each check-in fire sends the fresh orchestrator session.

    A check-in always names the session it belongs to (2026-12-02): one row per chat, and the
    server relays it into that chat. A prompt that names no session is a pre-migration row.

    :raises ValueError: When *session_id* is empty.
    """
    if not session_id or not session_id.strip():
        raise ValueError("a check-in belongs to one chat; give the chat's session id")
    note = " ".join((note or "").split())
    if any(word in note.casefold() for word in _NOTE_REFUSED):
        raise ValueError(
            'the focus note may not contain "session_id" or "Hand it to": the prompt names the '
            "chat that owns the check-in, and a note that mimics that clause could point it at "
            "another chat"
        )
    lines = ["Scheduled orchestrator check-in."]
    if note:
        lines.append(f"Focus: {note}")
    lines.append(f"{handoff_clause(session_id.strip())}{CHECKIN_TAIL}")
    return " ".join(lines)


#: The managed check-in prompt's opening, and the session its hand-off clause names.
CHECKIN_PROMPT_RE = re.compile(
    r"^Scheduled orchestrator check-in\.(?: Focus: (?P<note>.*?))?"
    r"(?: Hand it to the orchestrator session| Run the check-in your instructions)"
)
_OWNER_RE = re.compile(
    r" with session_id (?P<session_id>\S+) and the text "
    + re.escape(f'"{CHECKIN_TEXT}"{CHECKIN_TAIL}')
    + "$"
)


def checkin_owner(row: dict[str, Any]) -> str | None:
    """The session id a check-in row's prompt names, or ``None`` for a row that names none.

    The id counts only when the prompt is exactly what :func:`checkin_prompt` builds for it, so
    a focus note that mimics the hand-off clause (a row aimed at another chat) names no one.
    """
    prompt = row.get("prompt")
    if not isinstance(prompt, str):
        return None
    opening = CHECKIN_PROMPT_RE.match(prompt)
    found = _OWNER_RE.search(prompt)
    if opening is None or found is None:
        return None
    owner = found["session_id"]
    try:
        rebuilt = checkin_prompt(owner, opening.group("note"))
    except ValueError:
        return None
    return owner if rebuilt == prompt else None


def checkin_schedule(
    every_hours: int,
    *,
    session_id: str,
    until: date | None = None,
    note: str | None = None,
    timezone: str = TIMEZONE,
    name: str = CHECKIN_NAME,
) -> Schedule:
    """The check-in row for *session_id*, in the same shape the seeder writes, in *timezone*."""
    return Schedule(
        name=name,
        agent=CHECKIN_AGENT,
        rrule=checkin_rrule(every_hours, until, tz=timezone),
        prompt=checkin_prompt(session_id, note),
        timezone=timezone,
    )


# The fields a patch compares. ``state``, ``host_id`` and ``workspace`` are
# left to the person: pausing a task or pinning it to a host is theirs. So is
# ``keep_runs`` (patch P29, 2026-10-13): a task never given one keeps its
# newest five run sessions, and a reseed must not undo a change the owner made.
MANAGED_FIELDS = ("prompt", "rrule", "agent_id", "timezone", "max_cost_usd")


class SeedError(Exception):
    """A seed could not finish; the message says which call failed and why."""


def _failure(what: str, response: httpx.Response) -> SeedError:
    text = " ".join(response.text.split())[:300]
    return SeedError(f"{what}: {response.status_code} {text}")


async def server_defaults(http: httpx.AsyncClient) -> tuple[str, str | None]:
    """The server's zone and default project, from ``GET /v1/ae/schedule-defaults``.

    :raises SeedError: When the route does not answer or names no zone. Never a
        silent fallback: a reseed in the wrong zone would move every schedule's
        clock.
    """
    response = await http.get("/v1/ae/schedule-defaults")
    if response.status_code != 200:
        raise _failure("reading the server's timezone", response)
    body = response.json()
    zone = body.get("timezone") if isinstance(body, dict) else None
    if not isinstance(zone, str) or not zone.strip():
        raise SeedError("reading the server's timezone: the answer names no timezone")
    project = body.get("project")
    return zone.strip(), project.strip() if isinstance(project, str) and project.strip() else None


async def agents_by_name(http: httpx.AsyncClient) -> dict[str, str]:
    """Every built-in agent's id by name, through ``GET /v1/agents``."""
    found: dict[str, str] = {}
    after: str | None = None
    for _ in range(100):
        params: dict[str, Any] = {"limit": 1000, "order": "asc"}
        if after:
            params["after"] = after
        response = await http.get("/v1/agents", params=params)
        if response.status_code != 200:
            raise _failure("listing the agents", response)
        page = response.json()
        for agent in page.get("data") or []:
            if isinstance(agent, dict) and agent.get("name") and agent.get("id"):
                found[str(agent["name"])] = str(agent["id"])
        if not page.get("has_more") or not page.get("last_id"):
            break
        after = str(page["last_id"])
    return found


async def list_scheduled(http: httpx.AsyncClient) -> dict[str, dict[str, Any]]:
    """The caller's scheduled tasks by :func:`name_key` of their name, through
    ``GET /v1/scheduled-tasks``; look a task up with ``existing.get(name_key(name))``."""
    return {
        name_key(row["name"]): row
        for row in await list_tasks(http)
        if row.get("name") and name_key(row["name"])
    }


async def list_tasks(http: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Every scheduled task the caller owns, through ``GET /v1/scheduled-tasks``."""
    response = await http.get("/v1/scheduled-tasks")
    if response.status_code != 200:
        raise _failure("listing the scheduled tasks", response)
    rows = response.json().get("scheduled_tasks") or []
    return [row for row in rows if isinstance(row, dict)]


async def list_checkins(http: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Every check-in row (one per chat) from the scheduled tasks."""
    return [row for row in await list_tasks(http) if is_checkin_name(row.get("name"))]


async def projects_by_name(http: httpx.AsyncClient) -> dict[str, str]:
    """The caller's projects' ids by name (case-folded), or ``{}`` without the projects API."""
    response = await http.get("/v1/projects")
    if response.status_code == 404:
        return {}
    if response.status_code != 200:
        raise _failure("listing the projects", response)
    return {
        str(row["name"]).strip().casefold(): str(row["id"])
        for row in response.json().get("data") or []
        if isinstance(row, dict) and row.get("name") and row.get("id")
    }


async def seed(
    http: httpx.AsyncClient,
    schedules: tuple[Schedule, ...] = SCHEDULES,
    retired: tuple[str, ...] = RETIRED,
) -> list[dict[str, Any]]:
    """Create or update *schedules* on the server *http* points at, in its zone.

    :param http: A client for the server, identity headers set.
    :param schedules: What to ensure; the shipped one by default.
    :param retired: Names of tasks to delete; no other task is ever deleted.
    :returns: One ``{"name", "id", "action", "agent_id"}`` per schedule, ``action``
        being ``created``, ``updated`` or ``unchanged``, then one ``{"name", "id",
        "action": "deleted"}`` per retired task found.
    :raises SeedError: When an agent is not registered or a call fails. Earlier
        schedules in the tuple are already written by then; a rerun finishes.
    """
    zone, default_project = await server_defaults(http)
    agents = await agents_by_name(http)
    existing = await list_scheduled(http)
    projects = await projects_by_name(http)
    results: list[dict[str, Any]] = []
    for name in retired:
        old = existing.get(name_key(name))
        # Deleting stays exact: a hand-made "ae steward " is the owner's own task.
        if old is None or old.get("name") != name:
            continue
        response = await http.delete(f"/v1/scheduled-tasks/{old['id']}")
        if response.status_code != 200:
            raise _failure(f"deleting the retired {name!r}", response)
        results.append({"name": name, "id": old["id"], "action": "deleted"})
    for schedule in (
        replace(s, timezone=zone, project=s.project or default_project) for s in schedules
    ):
        agent_id = agents.get(schedule.agent)
        if agent_id is None:
            raise SeedError(
                f"agent {schedule.agent!r} is not registered on the server. Add its directory "
                f"to OMNIGENT_BUILTIN_AGENT_DIRS (config/server.yaml explains) and restart."
            )
        body = schedule.body(agent_id)
        project_id = (
            projects.get(schedule.project.strip().casefold()) if schedule.project else None
        )
        row = existing.get(name_key(schedule.name))
        if row is None:
            if project_id is not None:
                body["project_id"] = project_id
            response = await http.post("/v1/scheduled-tasks", json=body)
            if response.status_code != 200:
                raise _failure(f"creating {schedule.name!r}", response)
            results.append(
                {
                    "name": schedule.name,
                    "id": response.json()["id"],
                    "action": "created",
                    "agent_id": agent_id,
                }
            )
            continue
        drift = {key: body[key] for key in MANAGED_FIELDS if row.get(key) != body[key]}
        # Fill a missing project, never replace one: moving a task to another
        # project is the owner's call and a reseed must not undo it. A server without
        # the task-project patch has no project_id key and is left alone.
        if project_id is not None and "project_id" in row and row["project_id"] is None:
            drift["project_id"] = project_id
        if not drift:
            results.append(
                {
                    "name": schedule.name,
                    "id": row["id"],
                    "action": "unchanged",
                    "agent_id": agent_id,
                }
            )
            continue
        response = await http.patch(f"/v1/scheduled-tasks/{row['id']}", json=drift)
        if response.status_code != 200:
            raise _failure(f"updating {schedule.name!r}", response)
        results.append(
            {
                "name": schedule.name,
                "id": row["id"],
                "action": "updated",
                "agent_id": agent_id,
                "changed": sorted(drift),
            }
        )
    return results


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="seed-schedules",
        description=(
            "Create or update the AE shutdown-note scheduled task on an OmniGent server, by "
            "name, and delete the retired AE steward task. Identity: the token "
            f"`omnigent login <url>` stored, or {TOKEN_ENV}."
        ),
    )
    parser.add_argument(
        "server_url",
        nargs="?",
        default=os.environ.get(SERVER_URL_ENV, ""),
        help=f"The server, e.g. https://ae-llm-01.example.ts.net:8000 (default: {SERVER_URL_ENV})",
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """The script's entry point; prints one line per schedule, 1 on any failure."""
    return asyncio.run(amain(argv))


async def amain(argv: list[str] | None = None) -> int:
    """`:func:`main` without the event loop, for a caller that already runs one."""
    args = _parse_args(argv)
    url = str(args.server_url).strip().rstrip("/")
    if not url:
        print(f"seed-schedules: give the server URL, or set {SERVER_URL_ENV}.", file=sys.stderr)
        return 2
    token = (os.environ.get(TOKEN_ENV) or "").strip() or stored_token(url)
    if token is None:
        print(
            f"seed-schedules: no stored login for {url} and {TOKEN_ENV} is unset; proceeding "
            "without a token, which only a single-user server accepts.",
            file=sys.stderr,
        )
    settings = Settings(server_url=url, token=token)
    try:
        async with http_client(settings) as http:
            results = await seed(http)
    except (SeedError, httpx.HTTPError) as exc:
        print(f"seed-schedules: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for row in results:
            changed = f" ({', '.join(row['changed'])})" if row.get("changed") else ""
            print(f"{row['action']:<9} {row['name']}  id={row['id']}{changed}")
    return 0


__all__ = [
    "CHECKIN_AGENT",
    "CHECKIN_NAME",
    "CHECKIN_PROMPT_RE",
    "CHECKIN_TAIL",
    "MANAGED_FIELDS",
    "MAX_CHECKIN_HOURS",
    "MAX_COST_USD",
    "PROJECT",
    "RETIRED",
    "SCHEDULES",
    "SHUTDOWN",
    "TIMEZONE",
    "Schedule",
    "SeedError",
    "agents_by_name",
    "amain",
    "checkin_label",
    "checkin_name",
    "checkin_owner",
    "checkin_prompt",
    "checkin_rrule",
    "checkin_schedule",
    "is_checkin_name",
    "list_checkins",
    "list_scheduled",
    "list_tasks",
    "main",
    "name_key",
    "projects_by_name",
    "seed",
    "server_defaults",
    "unique_checkin_name",
]
