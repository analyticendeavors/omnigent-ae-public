"""task-store over Cloudflare Access, ported from the worker's ``TaskStore`` class.

Source: ``task-store-worker/src/index.ts`` in analyticendeavors/ae-claude-skills.
The worker (a Cloudflare Worker behind Microsoft OAuth) is how chat surfaces
reach the owner's task app; this client is how the OmniGent server reaches it, with
the same outbound credential: a Cloudflare Access service token in
``CF-Access-Client-Id`` / ``CF-Access-Client-Secret``. The store answers as the
machine principal ``service:<client-id>.access``, which may GET, POST and PATCH
and is refused DELETE. Nothing here needs DELETE.

Behaviour carried over, because each item was a silent wrong answer when it was
learned (worker README, "Things the code knows"):

- a 3xx is an auth failure (Access redirects an unauthenticated call to its
  login page; following it would read as a 200 of HTML);
- a 403 carrying Cloudflare's ``error code: 1010`` is bot protection, not the
  store, and the fix is the User-Agent, not the allowlist;
- one retry on 5xx, never on 4xx; a transport retry only where a second attempt
  cannot double-write (every GET, and ``POST /buckets``);
- the Parking Lot list must have ``surface: "parking"`` or every parked task
  lands on the owner's phone as a reminder.

Two places deliberately differ from the worker: the 1010 check runs before the
JSON parse (the worker's own copy sits after it and can never fire on the HTML
page), and ``POST /tasks`` is never resent blind, not even on a 5xx (a 502 or
504 from the edge can follow a committed insert); it is re-read by title and
note instead.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import quote_plus, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from ae_omni_policies import USER_AGENT, key_health
from ae_omni_policies.notes import (
    ACCEPTED_ESTIMATES,
    DEFAULT_TZ,
    PARKING_LOT_NAME,
    PARKING_SURFACE,
    QUADRANT_AXES,
    RESURFACE_DAYS,
    TASK_QUADRANT_AXES,
    TIME_ONLY,
    NoteFields,
    build_notes,
    build_task_notes,
    estimate_for,
    home_clock_instant,
    is_real_date,
    next_from_notes,
    normalize_tags,
    normalize_task_tags,
    one_line,
    repo_slug,
    resurface_date,
    summary_for,
    task_estimate,
)

_logger = logging.getLogger(__name__)

# No default origin (2026-10-22): an unset AE_TASK_STORE_URL means
# task-store is off, so a server never calls Analytic Endeavors' own app.
DEFAULT_APP_URL = ""
REQUEST_TIMEOUT_S = 10.0
# Distinct from the worker's "fork-triage" so a task's origin says which door
# filed it. The re-read after a failed create matches on it.
ORIGIN_SURFACE = "omnigent-ae"
# How far before a create call began a row may be stamped and still be that call's
# (the store's clock is not this host's).
CREATED_SKEW_S = 60

REDIRECT_ERROR = (
    "Cloudflare Access redirected to its login page, so it did not accept the service "
    "token. Check AE_CF_ACCESS_CLIENT_ID / AE_CF_ACCESS_CLIENT_SECRET and that the Service "
    "Auth policy is still attached to the AE Task Store app."
)
BOT_PROTECTION_ERROR = (
    "Cloudflare bot protection rejected the request (error 1010) before Access saw it. "
    "The service token is not the problem; the User-Agent is."
)
UNFILED_INSTRUCTION = (
    "Report this as UNFILED (target unreachable), file this yourself, with the note above "
    "verbatim."
)
URL_IS = "the Parking Lot list, searched down to this task (the app has no per-task route)"
# The Tabler outline icon set the app paints user-chosen tag icons from
# (webapp/static/tabler.js in agents-and-automation home-server/task-store):
# name -> [path data], about 1 MB, served as a static file next to /api. Read
# once and kept, because a tag's icon is a name and only the app has the set.
ICON_SET_PATH = "/tabler-icons.json"
ICON_SET_TTL_S = 6 * 60 * 60
# A failed read is not retried on every 20 s Dashboard refresh.
ICON_SET_RETRY_S = 10 * 60
# Cloudflare's 1010 page: an HTML 403 that says "error code: 1010". The bare
# substring would also match a task id or a message from the store itself.
_BOT_PROTECTION = re.compile(r"error code:\s*1010", re.IGNORECASE)
# A GitHub issue page, nothing after the number: a pull request (/pull/) or
# another host never matches.
_ISSUE_URL = re.compile(r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/issues/[0-9]+/?")

FailureKind = Literal["auth", "client", "server", "transport", "parse"]

# (read at, the set or None when the read failed); module-wide, like the store.
_icon_set: tuple[float, dict[str, list[str]] | None] | None = None

# The last good task list and its ETag per (app URL, client id, path), for the whole
# process: clients are made per call. Every read still asks the app (If-None-Match),
# so a kept list is served only on its 304. The body is kept as text and parsed for
# each caller, so no caller can change what the next one gets.
_lists: dict[tuple[str, str, str], tuple[str, str]] = {}
# The only statuses kept, which bounds the dict.
_KEPT_STATUSES = frozenset({"open", "active", "blocked", "done", "dropped", "all"})
# An ETag worth sending back. ``*`` would match any list, and a tag httpx cannot
# encode would fail every later read until a restart.
_ETAG = re.compile(r'(?:W/)?"[\x21\x23-\x7e]+"')


@dataclass(frozen=True)
class Settings:
    """Where the store is and how to get in. All from the environment; never in the repo.

    :param app_url: The app origin, e.g. ``https://tasks.go-ae.org``.
    :param client_id: Cloudflare Access service-token client id.
    :param client_secret: Its secret.
    :param tz: IANA zone the resurface dates are reckoned in.
    """

    app_url: str = DEFAULT_APP_URL
    client_id: str = ""
    client_secret: str = ""
    tz: str = DEFAULT_TZ

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        """Read the ``AE_TASK_STORE_*`` and ``AE_CF_ACCESS_*`` variables.

        :param environ: The mapping to read; ``os.environ`` when omitted.
        :returns: The settings, with the app URL's trailing slash dropped and a
            zone that ``zoneinfo`` knows (a typo falls back to the default, logged).
        """
        env = os.environ if environ is None else environ
        tz = env.get("AE_TASK_STORE_TZ") or DEFAULT_TZ
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            # A typo here must not turn every park into a 500 with no note.
            _logger.warning("AE_TASK_STORE_TZ=%r is not an IANA zone; using %s", tz, DEFAULT_TZ)
            tz = DEFAULT_TZ
        return cls(
            app_url=(env.get("AE_TASK_STORE_URL") or DEFAULT_APP_URL).rstrip("/"),
            client_id=env.get("AE_CF_ACCESS_CLIENT_ID", ""),
            client_secret=env.get("AE_CF_ACCESS_CLIENT_SECRET", ""),
            tz=tz,
        )

    @property
    def configured(self) -> bool:
        """Whether the app's origin and both halves of the service token are present."""
        return bool(self.app_url and self.client_id and self.client_secret)


@dataclass(frozen=True)
class Result:
    """One call's outcome. ``kind`` names the failure the way the worker does.

    :param ok: Whether the call succeeded (2xx with parseable JSON or an empty body).
    :param status: HTTP status, ``0`` when the request never arrived.
    :param data: The parsed JSON body on success.
    :param kind: ``auth`` (Access refused), ``client`` (4xx), ``server`` (5xx),
        ``transport`` (never arrived), ``parse`` (2xx but not JSON).
    :param error: Human-readable failure text.
    """

    ok: bool
    status: int
    data: Any = None
    kind: FailureKind | None = None
    error: str = ""


class TaskStoreError(Exception):
    """A read the caller cannot proceed without failed; carries the :class:`Result`."""

    def __init__(self, result: Result, what: str) -> None:
        super().__init__(f"Could not {what}: {result.error}")
        self.result = result


@dataclass(frozen=True)
class ParkFields:
    """``park_fork``'s inputs, the note lines plus the optional extras.

    Field names follow the worker's tool schema; ``from_`` is ``from`` there.
    """

    thread: str
    state: str
    next: str
    slot: str
    quadrant: str
    est: str
    from_: str
    summary: str | None = None
    checklist: list[str] | None = None
    repo: str | None = None
    tags: list[str] | None = None
    due_date: str | None = None
    issue_url: str | None = None


@dataclass(frozen=True)
class ReminderFields:
    """``create_task``'s inputs: an ordinary task or reminder the user asked for directly.

    Field names follow the worker's ``create_task`` schema.
    """

    title: str
    list_name: str | None = None
    due_date: str | None = None
    due_time: str | None = None
    notes: str | None = None
    checklist: list[str] | None = None
    tags: list[str] | None = None
    quadrant: str | None = None
    est: str | None = None


@dataclass(frozen=True)
class UpdateFields:
    """``update_task``'s changes; ``None`` (or an empty tag list) leaves a field alone.

    Field names follow the worker's ``update_task`` schema; ``list_name`` is ``list``
    there. ``due_date`` may be the literal ``none``, which clears the date and alarm.
    """

    title: str | None = None
    notes: str | None = None
    append_notes: str | None = None
    due_date: str | None = None
    due_time: str | None = None
    add_tags: list[str] | None = None
    remove_tags: list[str] | None = None
    quadrant: str | None = None
    est: str | None = None
    list_name: str | None = None

    def supplied(self) -> bool:
        """Whether any field was passed at all, blank or not."""
        return any(
            value not in (None, [])
            for value in (getattr(self, f.name) for f in dataclasses.fields(self))
        )

    def given(self) -> bool:
        """Whether any change was asked for, with blank inputs not counting.

        An empty ``append_notes``, a blank date or time and a tag list of empty
        strings ask for nothing. A ``title``, ``notes``, ``quadrant``, ``est`` or
        ``list_name`` counts even when blank, because each has its own refusal.
        """
        for f in dataclasses.fields(self):
            value = getattr(self, f.name)
            if value is None:
                continue
            if isinstance(value, list):
                if any(str(item).strip() for item in value):
                    return True
            elif f.name in _BLANK_IS_NOTHING:
                if str(value).strip():
                    return True
            else:
                return True
        return False


# The UpdateFields whose blank value is "no change"; the rest refuse a blank.
_BLANK_IS_NOTHING = frozenset({"append_notes", "due_date", "due_time"})


# The store derives a task's quadrant from its two axes (q1 urgent and important,
# q2 urgent only, q3 important only, q4 neither); these are the tools' names for them.
QUADRANT_NAMES = {"q1": "hotfix", "q2": "admin", "q3": "feature", "q4": "neither"}
# How much of a note update_task echoes back on each side of a change.
NOTES_PREVIEW_CHARS = 500


def _home_clock(instant: Any, tz: str) -> str:
    """A stored UTC instant as ``YYYY-MM-DD HH:MM`` on *tz*'s wall clock (raw if unreadable)."""
    try:
        at = datetime.fromisoformat(str(instant).replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        return at.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M")
    except (ValueError, ZoneInfoNotFoundError):
        return str(instant)


def due_text(task: dict[str, Any], tz: str) -> str | None:
    """A task's due as ``create_task`` words it: ``day HH:MM (tz)``, ``day, all day``, or None."""
    due = task.get("due_at")
    if not due:
        return None
    if task.get("due_is_all_day"):
        return f"{str(due)[:10]}, all day"
    return f"{_home_clock(due, tz)} ({tz})"


def _notes_preview(text: str) -> str:
    if len(text) <= NOTES_PREVIEW_CHARS:
        return text
    return f"{text[:NOTES_PREVIEW_CHARS]}... ({len(text) - NOTES_PREVIEW_CHARS} more characters)"


def _appended(current: Any, extra: str) -> str:
    """*extra* below the task's existing note, a blank line between."""
    kept = str(current or "").rstrip()
    return f"{kept}\n\n{extra}" if kept else extra


def form_component(value: str) -> str:
    """Encode like ``URLSearchParams``: ``+`` for spaces, ``*-._`` and alphanumerics bare."""
    return quote_plus(value, safe="*").replace("~", "%7E")


def view_url(app_url: str, title: str, bucket_id: str | None, *, show_done: bool = False) -> str:
    """The Parking Lot scoped to a search on the task's own title.

    The app has no per-task route, so this is the closest honest thing. Built
    from what the store returned, never from a guessed id. *show_done* adds
    ``qd=1``: the app hides done tasks in a search unless that flag is set, so a
    link to a task just finished needs it.
    """
    pairs: list[tuple[str, str]] = []
    if bucket_id:
        pairs.append(("list", bucket_id))
    pairs.append(("q", title))
    if show_done:
        pairs.append(("qd", "1"))
    query = "&".join(f"{form_component(k)}={form_component(v)}" for k, v in pairs)
    return f"{app_url}/#/all?{query}"


def _on_github(url: str) -> bool:
    """Whether *url*'s host is GitHub itself, not a page that merely names it."""
    try:
        host = urlsplit(url.strip()).hostname
    except ValueError:
        return False
    return host in ("github.com", "www.github.com")


def repo_of(notes_text: str | None, links: list[Any] | None = None) -> str | None:
    """The repository a parked task belongs to, as ``owner/name``, or ``None``.

    The note's ``REPO:`` line first (every note filed with a repo carries one;
    task-store has no repo field of its own), then the first GitHub link on the
    task (route C links the issue it opened). Added 2026-09-25 so a lot card can
    show its repository without expanding (issue 28).
    """
    for line in (notes_text or "").split("\n"):
        if line.startswith("REPO: "):
            slug = repo_slug(line[len("REPO: ") :])
            if slug:
                return slug
    for link in links or []:
        url = link.get("url") if isinstance(link, dict) else None
        if isinstance(url, str) and _on_github(url):
            slug = repo_slug(url)
            if slug:
                return slug
    return None


def issue_url_of(links: list[Any] | None) -> str | None:
    """The first link on a task that is a GitHub issue URL, trailing slash dropped, or ``None``.

    Route C links the issue it opened as a task link (``link_issue``). Added
    2026-09-24 so Resume can tell the session to close that issue from its pull
    request; a pull request link, or an issue on any other host, is not one.
    """
    for link in links or []:
        url = link.get("url") if isinstance(link, dict) else None
        if isinstance(url, str) and _ISSUE_URL.fullmatch(url.strip()):
            return url.strip().rstrip("/")
    return None


def find_parking_lot(buckets: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The bucket named Parking Lot on the ``parking`` surface, or ``None``."""
    for bucket in buckets:
        if not isinstance(bucket, dict):
            continue
        if (
            bucket.get("surface") == PARKING_SURFACE
            and str(bucket.get("name") or "").lower() == PARKING_LOT_NAME.lower()
        ):
            return bucket
    return None


def reset_icon_set() -> None:
    """For tests: forget the icon set :meth:`TaskStoreClient.icon_set` kept."""
    global _icon_set
    _icon_set = None


def reset_task_lists() -> None:
    """For tests: forget the lists :meth:`TaskStoreClient.list_tasks` kept."""
    _lists.clear()


def _style(value: Any) -> str | None:
    """A tag's colour or icon name as the store keeps it, or ``None`` when unset."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def _describe(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return f"no answer within {REQUEST_TIMEOUT_S:g}s"
    # The class name only (2026-10-22, as mcp.py): an httpx error's text can
    # carry the request URL, and this text reaches the agent through park_fork.
    return exc.__class__.__name__


def _snippet(text: str) -> str:
    flat = " ".join(text.split())
    return f"{flat[:200]}..." if len(flat) > 200 else flat


_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

UNKNOWN_REASON = (
    "Could not confirm whether the change was saved. Check the task before trying again."
)


def _unknown(task_id: str, failed: Result) -> dict[str, Any]:
    """The answer when a write may or may not have landed; the store's error rides along."""
    return {
        "outcome": "unknown",
        "task_id": task_id,
        "reason": UNKNOWN_REASON,
        "detail": failed.error,
    }


def _same(held: Any, sent: Any) -> bool:
    """Whether a stored value is the one sent (0/1 and booleans alike, tag case aside)."""
    if isinstance(sent, bool) or isinstance(held, bool):
        return held is not None and bool(held) == bool(sent)
    if isinstance(sent, list) and isinstance(held, list):
        return [str(t).lower() for t in held] == [str(t).lower() for t in sent]
    return held == sent


def new_task_id(now: datetime) -> str:
    """A ULID: the id a caller gives its task before it sends it (:meth:`create_task`)."""
    value = int(now.timestamp() * 1000) << 80 | secrets.randbits(80)
    return "".join(_CROCKFORD[value >> shift & 31] for shift in range(125, -1, -5))


def _landed(task: dict[str, Any], body: dict[str, Any]) -> bool:
    """Whether *task* already holds every value in the PATCH *body* (its guard is no value)."""
    return all(
        _same(task.get(key), value) for key, value in body.items() if key != "expect_updated_at"
    )


class TaskStoreClient:
    """Async client for the store's ``/api`` surface. Use as ``async with``.

    :param settings: Where the store is and the service token.
    :param http: An ``httpx.AsyncClient`` to reuse; one is created (and closed
        on exit) when omitted.
    """

    def __init__(self, settings: Settings, *, http: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._http = http
        self._owns_http = http is None

    async def __aenter__(self) -> TaskStoreClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the owned HTTP client, if any."""
        if self._owns_http and self._http is not None:
            await self._http.aclose()
            self._http = None

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(REQUEST_TIMEOUT_S),
                # Access answers an unauthenticated call with a 302 to its login
                # page; following it would turn a broken token into a 200 of HTML.
                follow_redirects=False,
            )
        return self._http

    async def _once(
        self,
        method: str,
        path: str,
        body: Any | None = None,
        *,
        keep: bool = False,
        task_id: str | None = None,
    ) -> Result:
        headers = {
            "CF-Access-Client-Id": self.settings.client_id,
            "CF-Access-Client-Secret": self.settings.client_secret,
            "accept": "application/json",
            # tasks.go-ae.org sits behind bot protection that answers some client agents
            # with error 1010 before Access sees the token. Naming ourselves keeps the
            # request out of that bucket and makes the origin's logs say who called.
            "user-agent": USER_AGENT,
        }
        if task_id is not None:
            headers["x-task-id"] = task_id
        key = (self.settings.app_url, self.settings.client_id, path)
        held = _lists.get(key) if keep else None
        if held is not None:
            headers["if-none-match"] = held[0]
        content = None
        if body is not None:
            headers["content-type"] = "application/json"
            content = json.dumps(body)
        try:
            response = await self._client().request(
                method, f"{self.settings.app_url}/api{path}", headers=headers, content=content
            )
        except httpx.HTTPError as exc:
            return Result(ok=False, status=0, kind="transport", error=_describe(exc))

        status = response.status_code
        if status == 304 and keep:
            key_health.record("taskstore", True)
            answered = response.headers.get("etag")
            if held is None or (
                answered and answered.removeprefix("W/") != held[0].removeprefix("W/")
            ):
                # Forgotten, so the one retry of a server fault reads the list in full.
                _lists.pop(key, None)
                return Result(
                    ok=False, status=304, kind="server", error="304 for a list that is not kept"
                )
            return Result(ok=True, status=200, data=json.loads(held[1]))
        if 300 <= status < 400:
            # Access sends a bad service token to its login page (the secrets list shows it).
            key_health.record("taskstore", False, status)
            return Result(ok=False, status=status, kind="auth", error=REDIRECT_ERROR)

        text = response.text
        bot = status == 403 and bool(_BOT_PROTECTION.search(text))
        # Cloudflare Access refuses a bad service token with its own 403 page (HTML);
        # a JSON 403 is the store's own authorization answer, past Access, so the
        # token worked (review of https://github.com/analyticendeavors/omnigent-ae/pull/301).
        content_type = response.headers.get("content-type", "")
        if status == 403 and not bot and "json" not in content_type:
            key_health.record("taskstore", False, status)
        elif status < 500 and not bot:
            # Past Access: the service token worked, whatever the store said next.
            key_health.record("taskstore", True)
        if bot:
            # Cloudflare's own 1010 arrives as a 403 that looks like the store
            # refusing the principal. It is not: the request never reached the
            # origin. Checked before the JSON parse, where it can fire.
            return Result(ok=False, status=403, kind="auth", error=BOT_PROTECTION_ERROR)
        data: Any = None
        if text.strip():
            try:
                data = json.loads(text)
            except ValueError:
                kind: FailureKind = (
                    "parse" if response.is_success else ("server" if status >= 500 else "client")
                )
                return Result(
                    ok=False,
                    status=status,
                    kind=kind,
                    error=f"{status} did not answer JSON: {_snippet(text)}",
                )
        if not response.is_success:
            message = data.get("error") if isinstance(data, dict) else None
            return Result(
                ok=False,
                status=status,
                kind="server" if status >= 500 else "client",
                error=f"{status} {message}" if message else f"{status} {_snippet(text)}",
            )
        if keep:
            etag = response.headers.get("etag") or ""
            listed = isinstance(data, dict) and isinstance(data.get("tasks"), list)
            # Part of a list (206) is never kept: its 304 would read as the whole one.
            if status == 200 and listed and _ETAG.fullmatch(etag):
                _lists[key] = (etag, text)
            else:
                _lists.pop(key, None)
        return Result(ok=True, status=status, data=data)

    async def _request(
        self,
        method: str,
        path: str,
        body: Any | None = None,
        *,
        retry_transport: bool = False,
        retry: bool = True,
        keep: bool = False,
    ) -> Result:
        """One retry on 5xx, never on 4xx; a transport retry only when *retry_transport*.

        *retry* ``False`` sends exactly once: a write whose first answer was lost may
        have landed, so the caller re-reads and reconciles instead of resending.
        """
        first = await self._once(method, path, body, keep=keep)
        if first.ok or not retry:
            return first
        again = first.kind == "server" or (first.kind == "transport" and retry_transport)
        return await self._once(method, path, body, keep=keep) if again else first

    # ── the store's surface ──────────────────────────────────────────────

    async def list_buckets(self) -> Result:
        return await self._request("GET", "/buckets", retry_transport=True)

    async def create_parking_bucket(self, name: str = PARKING_LOT_NAME) -> Result:
        # Idempotent on the store side (ensure_bucket returns the existing row).
        return await self._request(
            "POST", "/buckets", {"name": name, "surface": PARKING_SURFACE}, retry_transport=True
        )

    async def create_task(self, fields: dict[str, Any], *, task_id: str | None = None) -> Result:
        """One attempt, never retried blind: a create may have landed whatever the answer.

        The worker resends on 5xx; a 502 or 504 from the edge after the origin
        committed would then park the fork twice. :meth:`park` re-reads instead.

        With *task_id* (:func:`new_task_id`) the caller may send the same create again: 201
        made it now, 200 answers the task an earlier try made, as it is now, and 409 says
        that it was deleted since and is not made again.
        """
        return await self._once("POST", "/tasks", fields, task_id=task_id)

    async def list_tasks(self, status: str = "open") -> Result:
        """The tasks with *status*; an unchanged list costs a 304 and no body."""
        return await self._request(
            "GET",
            f"/tasks?status={form_component(status)}",
            retry_transport=True,
            keep=status in _KEPT_STATUSES,
        )

    async def get_task(self, task_id: str) -> Result:
        return await self._request(
            "GET", f"/tasks/{form_component(task_id)}", retry_transport=True
        )

    async def list_tags(self) -> Result:
        return await self._request("GET", "/tags", retry_transport=True)

    async def icon_set(self, *, now: float | None = None) -> dict[str, list[str]] | None:
        """The app's Tabler icon set, read once per :data:`ICON_SET_TTL_S` and kept.

        A static file, not an API route, so it is read here rather than through
        :meth:`_request`, with the same service token. ``None`` when it cannot
        be read; a failure is remembered for :data:`ICON_SET_RETRY_S`, so the
        tags still render (colour, no icon) and the store is not asked for a
        megabyte on every refresh.
        """
        global _icon_set
        at = time.monotonic() if now is None else now
        if _icon_set is not None:
            read_at, kept = _icon_set
            if at - read_at < (ICON_SET_TTL_S if kept is not None else ICON_SET_RETRY_S):
                return kept
        data: dict[str, list[str]] | None = None
        try:
            response = await self._client().get(
                f"{self.settings.app_url}{ICON_SET_PATH}",
                headers={
                    "CF-Access-Client-Id": self.settings.client_id,
                    "CF-Access-Client-Secret": self.settings.client_secret,
                    "accept": "application/json",
                    "user-agent": USER_AGENT,
                },
            )
            parsed = response.json() if response.status_code == 200 else None
            if isinstance(parsed, dict):
                data = {
                    str(name): [d for d in paths if isinstance(d, str)]
                    for name, paths in parsed.items()
                    if isinstance(paths, list)
                }
            else:
                _logger.warning("task-store icon set answered %s", response.status_code)
        except (httpx.HTTPError, ValueError) as exc:
            _logger.warning("task-store icon set unreadable: %s", _describe(exc))
        _icon_set = (at, data)
        return data

    async def patch_task(
        self, task_id: str, fields: dict[str, Any], *, retry: bool = True
    ) -> Result:
        return await self._request(
            "PATCH", f"/tasks/{form_component(task_id)}", fields, retry=retry
        )

    async def add_link(self, task_id: str, url: str, label: str) -> Result:
        return await self._request(
            "POST",
            f"/tasks/{form_component(task_id)}/links",
            {"kind": "url", "url": url, "label": label},
        )

    def view_url(self, title: str, bucket_id: str | None, *, show_done: bool = False) -> str:
        return view_url(self.settings.app_url, title, bucket_id, show_done=show_done)

    # ── the worker's tools ───────────────────────────────────────────────

    async def park(self, fields: ParkFields, *, today: date | None = None) -> dict[str, Any]:
        """File a parked fork: the worker's ``park_fork`` handler, step for step.

        1. Resolve the lot (create it with ``surface: parking`` when absent; a
           store that cannot answer is a warning, not a lost fork).
        2. Create the task from the note. No priority, ever.
        3. Stamp the note with its own address (a second write; the store mints
           the id), so the resume block carries where the task lives.
        4. Attach the issue link last: a missing link is a note away from fixed,
           a missing task is the fork gone.

        :param fields: The note lines and extras.
        :param today: Override for the resurface date's "today" (tests).
        :returns: ``{"outcome": "filed", ...}`` with the task id and the app URL,
            or ``{"outcome": "unfiled", "reason", "note", "instruction"}``.
        """
        warnings: list[str] = []

        bucket: dict[str, Any] | None = None
        buckets = await self.list_buckets()
        if not buckets.ok:
            warnings.append(f"Could not read the lists ({buckets.error}); filed with no list.")
        else:
            payload = buckets.data if isinstance(buckets.data, dict) else {}
            bucket = find_parking_lot(payload.get("buckets") or [])
            if bucket is None:
                made = await self.create_parking_bucket()
                if made.ok and isinstance(made.data, dict):
                    bucket = made.data.get("bucket")
                else:
                    warnings.append(
                        f"Could not create the {PARKING_LOT_NAME} list ({made.error}); "
                        "filed with no list."
                    )

        repo = repo_slug(fields.repo)
        if fields.repo and not repo:
            warnings.append(
                f'Ignored repo "{fields.repo}"; it is not owner/name or a GitHub URL. '
                "The note carries no repository link."
            )
        note = NoteFields(
            summary=summary_for(fields.summary, fields.state),
            thread=fields.thread,
            repo=repo,
            state=fields.state,
            next=fields.next,
            slot=fields.slot,
            quadrant=fields.quadrant,
            est=fields.est,
            from_=fields.from_,
        )
        axes = QUADRANT_AXES[note.quadrant]

        asked = (fields.due_date or "").strip().lower()
        due: str | None
        if asked == "none":
            due = None
        elif asked and is_real_date(asked):
            due = asked
        else:
            # The store parse-checks due_at and answers 400, which is a client
            # error never retried; a typed date would report the fork UNFILED
            # while the store was healthy. Fall back and say so.
            if asked:
                warnings.append(
                    f'Ignored due_date "{fields.due_date}"; it is not a real YYYY-MM-DD date or '
                    "'none'. Used the quadrant default instead."
                )
            due = resurface_date(self.settings.tz, RESURFACE_DAYS[note.quadrant], today=today)

        notes_text = build_notes(note, fields.checklist)
        body: dict[str, Any] = {
            "title": fields.thread,
            "notes": notes_text,
            "kind": "task",
            "status": "open",
            "urgent": axes["urgent"],
            "important": axes["important"],
            "estimate": estimate_for(fields.est),
            "tags": normalize_tags(fields.tags),
            "origin_surface": ORIGIN_SURFACE,
            "bucket_id": bucket.get("id") if bucket else None,
            # Midnight UTC of the calendar date, all-day: the one shape that
            # survives the app's round trip.
            "due_at": f"{due}T00:00:00Z" if due else None,
            "due_is_all_day": 1 if due else 0,
        }

        created = await self.create_task(body)
        if not created.ok and created.kind in ("transport", "server"):
            # The POST may well have landed: a timeout, or a 5xx from the edge
            # after the origin committed. Re-read rather than send it again:
            # there is no idempotency key, and two parked copies of one fork is
            # worse than one report of an unfiled one.
            match = await self._find_created(fields.thread, notes_text)
            if match is not None:
                warnings.append(
                    f"The create call failed ({created.error}) but the task was there on "
                    "re-read; not sent twice."
                )
                created = Result(ok=True, status=201, data=match)
            elif created.kind == "server":
                # Nothing landed, so one more attempt cannot double-write.
                created = await self.create_task(body)
        unfiled: dict[str, Any] = {
            "outcome": "unfiled",
            "note": notes_text,
            "instruction": UNFILED_INSTRUCTION,
        }
        if not created.ok:
            return {**unfiled, "reason": created.error}

        task = created.data if isinstance(created.data, dict) else {}
        task_id = task.get("id")
        if not isinstance(task_id, str) or not task_id:
            return {**unfiled, "reason": f"the store answered {created.status} without a task id"}
        url = self.view_url(
            str(task.get("title") or fields.thread), bucket.get("id") if bucket else None
        )

        stamped = await self.patch_task(
            task_id, {"notes": build_notes(note, fields.checklist, url)}
        )
        if not stamped.ok:
            warnings.append(
                f"The note is missing its TASK: link ({stamped.error}). Everything else is filed."
            )

        issue_link: str | None = None
        if fields.issue_url:
            linked = await self.add_link(task_id, fields.issue_url, "GitHub issue")
            if linked.ok:
                issue_link = fields.issue_url
            else:
                warnings.append(
                    f"The task was filed but the issue link did not attach ({linked.error}). "
                    f"Give the user the issue URL inline: {fields.issue_url}"
                )

        return {
            "outcome": "filed",
            "task_id": task_id,
            "title": task.get("title"),
            "url": url,
            "url_is": URL_IS,
            "list": (
                {
                    "id": bucket.get("id"),
                    "name": bucket.get("name"),
                    "surface": bucket.get("surface"),
                }
                if bucket
                else None
            ),
            "quadrant": task.get("quadrant"),
            "estimate": task.get("estimate"),
            "tags": task.get("tags"),
            "resurfaces": due,
            "issue_link": issue_link,
            "warnings": warnings,
        }

    async def _find_reminder(
        self, body: dict[str, Any], sent_at: datetime
    ) -> dict[str, Any] | None:
        """The task a failed :meth:`create_reminder` may have left behind, or ``None``.

        Matches everything the request set that a repeat of it would also set (title,
        origin, due, list and note), and only a task created since the call began, so
        an older identical task is never mistaken for the new one. A row whose
        ``created_at`` cannot be read is judged on the other fields alone.
        """
        recheck = await self.list_tasks("open")
        if not recheck.ok or not isinstance(recheck.data, dict):
            return None
        floor = sent_at - timedelta(seconds=CREATED_SKEW_S)
        matches: list[dict[str, Any]] = []
        for task in recheck.data.get("tasks") or []:
            if not (
                isinstance(task, dict)
                and task.get("title") == body["title"]
                and task.get("origin_surface") == ORIGIN_SURFACE
                and (task.get("due_at") or None) == body["due_at"]
                and (task.get("bucket_id") or None) == body["bucket_id"]
                and (task.get("notes") or "") == body["notes"]
            ):
                continue
            try:
                made = datetime.fromisoformat(str(task.get("created_at")).replace("Z", "+00:00"))
            except ValueError:
                matches.append(task)
                continue
            if made.tzinfo is None:
                made = made.replace(tzinfo=UTC)
            if made >= floor:
                matches.append(task)
        return (
            max(matches, key=lambda task: str(task.get("created_at") or "")) if matches else None
        )

    async def _find_created(self, title: str, notes: str) -> dict[str, Any] | None:
        """The task a failed create may have left behind: same title, same note, ours, newest.

        The whole note is matched, not the title alone: a fork parked again under
        a THREAD name already in the lot must not claim (and re-stamp) the older
        task.
        """
        recheck = await self.list_tasks("open")
        if not recheck.ok or not isinstance(recheck.data, dict):
            return None
        candidates = [
            task
            for task in recheck.data.get("tasks") or []
            if isinstance(task, dict)
            and task.get("title") == title
            and task.get("origin_surface") == ORIGIN_SURFACE
            and task.get("notes") == notes
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda task: str(task.get("created_at") or ""))

    async def list_parked(self, status: str = "open", limit: int = 20) -> dict[str, Any]:
        """Read the lot: the worker's ``list_parked``, same fields per task.

        :param status: Task status to list; ``open`` is what a parked fork is.
        :param limit: How many to return.
        :returns: ``{"list", "status", "count", "tasks"}``; ``list`` is ``None``
            with a ``note`` when no Parking Lot list exists yet.
        :raises TaskStoreError: When the lists or the tasks cannot be read.
        """
        buckets = await self.list_buckets()
        if not buckets.ok:
            raise TaskStoreError(buckets, "read the lists")
        payload = buckets.data if isinstance(buckets.data, dict) else {}
        bucket = find_parking_lot(payload.get("buckets") or [])
        if bucket is None:
            return {
                "list": None,
                "count": 0,
                "tasks": [],
                "note": "No Parking Lot list exists yet.",
            }

        listed = await self.list_tasks(status)
        if not listed.ok:
            raise TaskStoreError(listed, "read the tasks")
        tasks_payload = listed.data if isinstance(listed.data, dict) else {}
        parked = [
            task
            for task in tasks_payload.get("tasks") or []
            if isinstance(task, dict) and task.get("bucket_id") == bucket.get("id")
        ]
        return {
            "list": {"id": bucket.get("id"), "name": bucket.get("name")},
            "status": status,
            "count": len(parked),
            "tasks": [self._present(task, str(bucket.get("id"))) for task in parked[:limit]],
        }

    async def tags(self, *, icons: bool = False) -> dict[str, Any]:
        """The tag vocabulary: the worker's ``list_tags``, busiest tag first.

        Added 2026-09-23 (Phase 5) for ``GET /v1/ae/lot/tags`` and the MCP
        tool of the same name. The store answers ``{"tags": [{"name", "icon",
        "color"}], "colors": [...], "counts": {name: n | {"tasks": n}}}``; the
        worker flattens that to one row per tag with its task count and sorts
        by use, so a gate message proposes tags the owner already filters on.

        2026-09-25 (issue 28): each row also carries the tag's ``color`` (a
        name from the app's palette, e.g. ``teal``) and ``icon`` (a Tabler icon
        name), both ``None`` when unset, so the Dashboard paints a tag the way
        the app does. With *icons*, the answer adds ``icons``: the path data
        of every icon a row names (from :meth:`icon_set`), and ``icons_note``
        when the set could not be read.

        :returns: ``{"count", "tags": [{"name", "tasks", "color", "icon"}]}``,
            plus ``icons`` (and ``icons_note``) when asked.
        :raises TaskStoreError: When the tags cannot be read.
        """
        listed = await self.list_tags()
        if not listed.ok:
            raise TaskStoreError(listed, "read the tags")
        payload = listed.data if isinstance(listed.data, dict) else {}
        counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
        rows: list[dict[str, Any]] = []
        for tag in payload.get("tags") or []:
            if not isinstance(tag, dict):
                continue
            name = tag.get("name")
            used = counts.get(name)
            rows.append(
                {
                    "name": name,
                    "tasks": used.get("tasks") if isinstance(used, dict) else used,
                    "color": _style(tag.get("color")),
                    "icon": _style(tag.get("icon")),
                }
            )
        rows.sort(key=lambda row: row["tasks"] or 0, reverse=True)
        out: dict[str, Any] = {"count": len(rows), "tags": rows}
        if icons:
            wanted = sorted({row["icon"] for row in rows if row["icon"]})
            known = await self.icon_set() if wanted else {}
            if known is None:
                out["icons"] = {}
                out["icons_note"] = (
                    f"The app's icon set ({ICON_SET_PATH}) could not be read; tags show "
                    "their colour without an icon."
                )
            else:
                out["icons"] = {name: known[name] for name in wanted if name in known}
        return out

    async def link_issue(
        self, task_id: str, issue_url: str, label: str | None = None
    ) -> dict[str, Any]:
        """Point a parked task at its GitHub issue: the worker's ``link_issue``.

        Route C's third and last step for a repo-scoped fork. Never raises: the
        task and the issue both exist whatever happens here, so a failure is an
        outcome the caller reports (the issue URL inline), not an exception.

        :param task_id: The task ``park`` returned.
        :param issue_url: The URL the issue creation returned.
        :param label: Link label; ``GitHub issue`` when omitted.
        :returns: ``{"outcome": "linked", "task_id", "issue_url", "link_id"}`` or
            ``{"outcome": "not_linked", "reason", "issue_url", "instruction"}``.
        """
        linked = await self.add_link(task_id, issue_url, label or "GitHub issue")
        if not linked.ok:
            return {
                "outcome": "not_linked",
                "reason": linked.error,
                "issue_url": issue_url,
                "instruction": (
                    "The task and the issue both exist, but nothing joins them. Report the "
                    "task as filed and give the user the issue URL inline."
                ),
            }
        link_id = linked.data.get("id") if isinstance(linked.data, dict) else None
        return {
            "outcome": "linked",
            "task_id": task_id,
            "issue_url": issue_url,
            "link_id": link_id,
        }

    async def _read_back(
        self, task_id: str, patched: Result, fallback: dict[str, Any], warnings: list[str]
    ) -> dict[str, Any]:
        """The task as the store now holds it, after a PATCH that succeeded.

        A failed re-read falls back to the PATCH's own answer (the store returns the
        task) and says so in *warnings*; the write itself already landed.
        """
        back = await self.get_task(task_id)
        if back.ok and isinstance(back.data, dict):
            return back.data
        warnings.append(
            f"Saved, but reading the task back failed ({back.error}); the after values are "
            "from the save's own answer."
        )
        return patched.data if isinstance(patched.data, dict) else fallback

    async def _write_once(
        self, task_id: str, body: dict[str, Any]
    ) -> tuple[Result, Literal["saved", "rejected", "unknown"]]:
        """PATCH *body* exactly once and say whether it landed.

        A definite rejection (4xx, or Access refusing the call) wrote nothing. Any
        other failure (timeout, dropped connection, 5xx, an unreadable answer) may
        have written, so the task is re-read: if it holds every value sent, the
        write landed; if the re-read fails or differs, nobody can tell. Never resent.
        """
        patched = await self.patch_task(task_id, body, retry=False)
        if patched.ok:
            return patched, "saved"
        if patched.kind in ("client", "auth"):
            return patched, "rejected"
        back = await self.get_task(task_id)
        if back.ok and isinstance(back.data, dict) and _landed(back.data, body):
            return Result(ok=True, status=back.status, data=back.data), "saved"
        return patched, "unknown"

    async def complete(
        self, task_id: str, status: str = "done", note: str | None = None
    ) -> dict[str, Any]:
        """Mark a task ``done`` (or ``dropped``) and name the issue it links.

        Added 2026-09-28 for parked tasks: a pull request merged into ``dev`` never
        fires its ``Closes`` line, so the issue and the task both stayed open after the
        work shipped. The caller closes the returned issue itself; this only moves the
        task. 2026-12-02: any task, an optional *note* appended to its note in the same
        PATCH, and the status read back before and after (a repeating task the store
        rolls to its next date stays ``open``, and a warning says so). Never raises.

        :param task_id: The task's id.
        :param status: ``done`` or ``dropped``.
        :param note: Text appended below the task's note before it closes.
        :returns: ``{"outcome": "completed" | "rolled_forward", "task_id", "title",
            "status", "status_before", "status_after", "url", "issue_url",
            "warnings"}``; ``rolled_forward`` is a repeating task the store moved to its
            next date (still open), so the caller must not close its issue. A definite
            refusal is ``{"outcome": "not_completed", "task_id", "reason"}``; a write
            that may or may not have landed is ``{"outcome": "unknown", ...}``.
        """
        read = await self.get_task(task_id)
        if not read.ok:
            return {"outcome": "not_completed", "task_id": task_id, "reason": read.error}
        task = read.data if isinstance(read.data, dict) else {}
        body: dict[str, Any] = {"status": status}
        extra = build_task_notes(note)
        if extra:
            body = {"notes": _appended(task.get("notes"), extra), "status": status}
        patched, landed = await self._write_once(task_id, body)
        if landed == "rejected":
            return {"outcome": "not_completed", "task_id": task_id, "reason": patched.error}
        if landed == "unknown":
            return _unknown(task_id, patched)
        warnings: list[str] = []
        after = await self._read_back(task_id, patched, {**task, **body}, warnings)
        status_after = after.get("status")
        rolled = status_after != status
        if rolled:
            warnings.append(
                f"The store kept it {status_after}: a repeating task moves to its next date "
                f"when it is done, so only this occurrence finished."
                if status == "done" and after.get("recurrence")
                else f"The store answered status {status_after}, not {status}."
            )
        title = task.get("title")
        return {
            "outcome": "rolled_forward" if rolled else "completed",
            "task_id": task_id,
            "title": title,
            "status": status,
            "status_before": task.get("status"),
            "status_after": status_after,
            "url": self.view_url(str(title or ""), task.get("bucket_id"), show_done=True),
            "issue_url": issue_url_of(task.get("links")),
            "warnings": warnings,
        }

    async def _find_list(
        self, wanted: str
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, Any] | None]:
        """The visible list called *wanted* (case aside), every list read, and why not.

        :returns: ``(bucket, buckets, None)`` on exactly one match, else
            ``(None, buckets, refusal)``, where *refusal* is the ``reason`` and extras
            for the caller's not-done answer (the real names, and what to do).
        """
        listed = await self.list_buckets()
        if not listed.ok:
            return None, [], {"reason": f"Could not read the lists ({listed.error})."}
        payload = listed.data if isinstance(listed.data, dict) else {}
        buckets = [b for b in payload.get("buckets") or [] if isinstance(b, dict)]
        visible = [b for b in buckets if not b.get("hidden")]
        hits = [b for b in visible if str(b.get("name") or "").strip().lower() == wanted.lower()]
        if len(hits) == 1:
            return hits[0], buckets, None
        return (
            None,
            buckets,
            {
                "reason": (
                    f'More than one list is called "{wanted}".'
                    if hits
                    else f'No list is called "{wanted}".'
                ),
                "lists": [b.get("name") for b in visible],
                "instruction": (
                    "Ask the user which list they mean, then call again with its exact name."
                ),
            },
        )

    def _view(self, task: dict[str, Any], buckets: list[dict[str, Any]]) -> dict[str, Any]:
        """The fields ``update_task`` can change, as its answer shows them."""
        names = {b.get("id"): b.get("name") for b in buckets}
        bucket_id = task.get("bucket_id")
        reminder = task.get("reminder_at")
        tz = self.settings.tz
        return {
            "title": task.get("title"),
            "notes": str(task.get("notes") or ""),
            "due": due_text(task, tz),
            "reminder": f"{_home_clock(reminder, tz)} ({tz})" if reminder else None,
            "tags": list(task.get("tags") or []),
            "quadrant": QUADRANT_NAMES.get(str(task.get("quadrant"))),
            "estimate": task.get("estimate"),
            "list": names.get(bucket_id, bucket_id) if bucket_id else None,
        }

    async def update(
        self, task_id: str, change: UpdateFields, *, now: datetime | None = None
    ) -> dict[str, Any]:
        """Edit a task: read it, PATCH only what was asked, read it back.

        Added 2026-12-02 (the worker's ``update_task``, same contract). Every input
        is checked before any request; a task that cannot be read is never written;
        a tag must already be in the vocabulary and a list must already exist (the
        real names come back otherwise). ``due_date`` ``none`` clears the date and the
        alarm; a date alone is all-day with no alarm, a date and time sets the alarm
        to that home-clock instant, exactly as ``create_task`` does. Never raises.

        :param task_id: The task's id.
        :param change: What to change; at least one field.
        :param now: Override for "now", used only to warn about a time already past.
        :returns: ``{"outcome": "updated", "task_id", "title_before", "title_after",
            "changes": {field: {"before", "after"}}, "url", "url_is", "warnings"}``;
            ``{"outcome": "unchanged", "task_id", "reason", "warnings"}`` when there was
            nothing to write; ``{"outcome": "not_updated", "task_id", "reason", ...}`` on
            a definite refusal; ``{"outcome": "unknown", ...}`` when a write may or may
            not have landed (never resent).
        """

        def refuse(reason: str, **extra: Any) -> dict[str, Any]:
            return {"outcome": "not_updated", "task_id": task_id, "reason": reason, **extra}

        if change.notes is not None and not change.notes.strip():
            return refuse(
                "notes cannot be blank: that would erase the note. Give the new text, or use "
                "append_notes to add below it. Nothing was changed."
            )
        if not change.supplied():
            return refuse(
                "Nothing to change: give at least one of title, notes, append_notes, due_date, "
                "due_time, add_tags, remove_tags, quadrant, est or list."
            )
        if not change.given():
            return {
                "outcome": "unchanged",
                "task_id": task_id,
                "reason": "Every value given was blank, so nothing was written.",
                "warnings": [],
            }
        body: dict[str, Any] = {}
        warnings: list[str] = []
        if change.title is not None:
            title = one_line(change.title)
            if not title:
                return refuse("title cannot be empty.")
            body["title"] = title
        if change.notes is not None and change.append_notes is not None:
            return refuse(
                "Give notes (replaces the note) or append_notes (adds below it), not both."
            )
        day = (change.due_date or "").strip()
        clock = (change.due_time or "").strip()
        clear = day.lower() == "none"
        if clock and not day:
            return refuse("due_time needs a due_date.")
        if clock and clear:
            return refuse('due_time cannot go with due_date "none".')
        if day and not clear and not is_real_date(day):
            return refuse(f'due_date "{change.due_date}" is not a real YYYY-MM-DD date or "none".')
        if clock and not TIME_ONLY.match(clock):
            return refuse(f'due_time "{change.due_time}" is not HH:MM on a 24-hour clock.')
        if change.quadrant is not None:
            if change.quadrant not in TASK_QUADRANT_AXES:
                return refuse(
                    f'quadrant "{change.quadrant}" is not one of {", ".join(TASK_QUADRANT_AXES)}.'
                )
            body.update(TASK_QUADRANT_AXES[change.quadrant])
        if change.est is not None:
            estimate = task_estimate(change.est)
            if estimate is None:
                return refuse(f'est "{change.est}" maps to no estimate. Use {ACCEPTED_ESTIMATES}.')
            body["estimate"] = estimate
        add = normalize_task_tags(change.add_tags)
        drop = normalize_task_tags(change.remove_tags)
        if both := [tag for tag in add if tag in drop]:
            return refuse(f"A tag cannot be both added and removed: {', '.join(both)}.")
        wanted = (change.list_name or "").strip()
        if change.list_name is not None and not wanted:
            return refuse("list cannot be empty; name an existing list.")

        read = await self.get_task(task_id)
        if not read.ok:
            return refuse(read.error)
        before = read.data if isinstance(read.data, dict) else {}

        if change.notes is not None:
            body["notes"] = build_task_notes(change.notes)
        elif extra := build_task_notes(change.append_notes):
            body["notes"] = _appended(before.get("notes"), extra)
        if add or drop:
            have = [str(tag) for tag in before.get("tags") or []]
            if add:
                listed = await self.list_tags()
                if not listed.ok:
                    return refuse(f"Could not read the tag vocabulary ({listed.error}).")
                payload = listed.data if isinstance(listed.data, dict) else {}
                known = {
                    str(tag["name"]).lower(): str(tag["name"])
                    for tag in payload.get("tags") or []
                    if isinstance(tag, dict) and tag.get("name")
                }
                if unknown := [tag for tag in add if tag not in known]:
                    return refuse(
                        f"Not in the tag vocabulary: {', '.join(unknown)}. Nothing was changed.",
                        tags=sorted(known.values()),
                        instruction=(
                            "Use exact names from this list (list_tags gives them with counts), "
                            "or ask the user whether to make the tag in the app first."
                        ),
                    )
                add = [known[tag] for tag in add]
            lowered = {tag.lower() for tag in have}
            if missing := [tag for tag in drop if tag not in lowered]:
                warnings.append(f"Not on the task, so not removed: {', '.join(missing)}.")
            kept = [tag for tag in have if tag.lower() not in drop]
            body["tags"] = kept + [tag for tag in add if tag.lower() not in lowered]
        buckets: list[dict[str, Any]] = []
        if wanted:
            bucket, buckets, refusal = await self._find_list(wanted)
            if bucket is None:
                return refuse(**(refusal or {"reason": f'No list is called "{wanted}".'}))
            body["bucket_id"] = bucket.get("id")
        if clear:
            body.update(due_at=None, due_is_all_day=0, reminder_at=None)
        elif day and clock:
            at = home_clock_instant(day, clock, self.settings.tz)
            body.update(due_at=at, due_is_all_day=0, reminder_at=at)
            if datetime.fromisoformat(at.replace("Z", "+00:00")) <= (now or datetime.now(UTC)):
                warnings.append(
                    "That time has already passed, so no reminder will be pushed. "
                    "The date is saved anyway."
                )
        elif day:
            body.update(due_at=f"{day}T00:00:00Z", due_is_all_day=1, reminder_at=None)
            if before.get("reminder_at"):
                warnings.append(
                    "A date alone makes the task all-day, so its alarm was cleared. Call again "
                    "with due_time as well to keep one."
                )

        if not body:
            return {
                "outcome": "unchanged",
                "task_id": task_id,
                "reason": "Nothing to write: no change was left after the blank inputs.",
                "warnings": warnings,
            }
        patched, landed = await self._write_once(task_id, body)
        if landed == "rejected":
            return refuse(patched.error)
        if landed == "unknown":
            return _unknown(task_id, patched)
        after = await self._read_back(task_id, patched, {**before, **body}, warnings)

        old, new = self._view(before, buckets), self._view(after, buckets)
        changes = {
            name: (
                {"before": _notes_preview(old[name]), "after": _notes_preview(new[name])}
                if name == "notes"
                else {"before": old[name], "after": new[name]}
            )
            for name in old
            if old[name] != new[name]
        }
        if not changes:
            warnings.append("Nothing changed: the task already had these values.")
        title_after = str(after.get("title") or "")
        bucket_after = after.get("bucket_id")
        return {
            "outcome": "updated",
            "task_id": task_id,
            "title_before": before.get("title"),
            "title_after": title_after,
            "changes": changes,
            "url": self.view_url(title_after, bucket_after),
            "url_is": (
                "the task's list, searched down to this task (the app has no per-task route)"
                if bucket_after
                else "every task, searched down to this one (the app has no per-task route)"
            ),
            "warnings": warnings,
        }

    async def list_lists(self) -> dict[str, Any]:
        """The visible lists by exact name: the worker's ``list_lists``.

        :returns: ``{"count", "lists"}``, or ``{"error"}`` when the store cannot answer.
        """
        listed = await self.list_buckets()
        if not listed.ok:
            return {"error": f"Could not read the lists: {listed.error}"}
        payload = listed.data if isinstance(listed.data, dict) else {}
        lists = [
            {
                "id": bucket.get("id"),
                "name": bucket.get("name"),
                "kind": bucket.get("kind"),
                "surface": bucket.get("surface"),
            }
            for bucket in payload.get("buckets") or []
            if isinstance(bucket, dict) and not bucket.get("hidden")
        ]
        return {"count": len(lists), "lists": lists}

    async def create_reminder(
        self, fields: ReminderFields, *, now: datetime | None = None
    ) -> dict[str, Any]:
        """Create a task or reminder the user asked for: the worker's ``create_task``.

        A ``due_time`` sets ``reminder_at`` to the same instant, which is what the
        task app pushes to the phone; a date alone is an all-day task with no push.
        A create is never resent blind (no idempotency key): a call that never came
        back is re-read by title and due instead.

        :param fields: The title and the optional extras.
        :param now: Override for "now", used only to warn about a time already past.
        :returns: ``{"outcome": "created", ...}`` or ``{"outcome": "not_created",
            "reason", ...}``. Never raises.
        """

        def refuse(reason: str, **extra: Any) -> dict[str, Any]:
            return {"outcome": "not_created", "reason": reason, **extra}

        warnings: list[str] = []
        title = one_line(fields.title)
        if not title:
            return refuse("A title is required.")
        day = (fields.due_date or "").strip()
        clock = (fields.due_time or "").strip()
        if clock and not day:
            return refuse("due_time needs a due_date.")
        if day and not is_real_date(day):
            return refuse(f'due_date "{fields.due_date}" is not a real YYYY-MM-DD date.')
        if clock and not TIME_ONLY.match(clock):
            return refuse(f'due_time "{fields.due_time}" is not HH:MM on a 24-hour clock.')
        valid = ", ".join(TASK_QUADRANT_AXES)
        if not fields.quadrant:
            return refuse(f"quadrant is required: one of {valid}.")
        if fields.quadrant not in TASK_QUADRANT_AXES:
            return refuse(f'quadrant "{fields.quadrant}" is not one of {valid}.')
        if not (fields.est or "").strip():
            return refuse(f"est is required: {ACCEPTED_ESTIMATES}.")
        estimate = task_estimate(fields.est)
        if estimate is None:
            return refuse(f'est "{fields.est}" maps to no estimate. Use {ACCEPTED_ESTIMATES}.')

        bucket: dict[str, Any] | None = None
        wanted = (fields.list_name or "").strip()
        if wanted:
            bucket, _, refusal = await self._find_list(wanted)
            if bucket is None:
                return refuse(**(refusal or {"reason": f'No list is called "{wanted}".'}))

        due_at: str | None = None
        reminder_at: str | None = None
        if day and clock:
            due_at = reminder_at = home_clock_instant(day, clock, self.settings.tz)
            at = datetime.fromisoformat(due_at.replace("Z", "+00:00"))
            if at <= (now or datetime.now(UTC)):
                warnings.append(
                    "That time has already passed, so no reminder will be pushed. "
                    "The task is filed anyway."
                )
        elif day:
            due_at = f"{day}T00:00:00Z"

        body: dict[str, Any] = {
            "title": title,
            "notes": build_task_notes(fields.notes, fields.checklist),
            "kind": "task",
            "status": "open",
            "tags": normalize_task_tags(fields.tags),
            "origin_surface": ORIGIN_SURFACE,
            "bucket_id": bucket.get("id") if bucket else None,
            "due_at": due_at,
            "due_is_all_day": 1 if due_at and not reminder_at else 0,
            "reminder_at": reminder_at,
            "floating": 1,
        }
        body.update(TASK_QUADRANT_AXES[fields.quadrant])
        body["estimate"] = estimate

        sent_at = datetime.now(UTC)
        created = await self.create_task(body)
        if not created.ok and created.kind in ("transport", "server"):
            # The POST may well have landed: a timeout, or a 5xx from the edge after
            # the origin committed. There is no idempotency key, so re-read instead of
            # resending: a second alarm on the phone is worse than one "add it by hand".
            match = await self._find_reminder(body, sent_at)
            if match is not None:
                warnings.append(
                    f"The create call failed ({created.error}) but the task was there on "
                    "re-read; not sent twice."
                )
                created = Result(ok=True, status=201, data=match)
        if not created.ok:
            return refuse(
                created.error,
                instruction=(
                    "Tell the user the task was not created, and give them the title, "
                    "list, date and time to add by hand."
                ),
            )

        task = created.data if isinstance(created.data, dict) else {}
        task_id = task.get("id")
        if not isinstance(task_id, str) or not task_id:
            return refuse(f"the store answered {created.status} without a task id")
        tz = self.settings.tz
        return {
            "outcome": "created",
            "task_id": task_id,
            "title": task.get("title") or title,
            "url": self.view_url(
                str(task.get("title") or title), bucket.get("id") if bucket else None
            ),
            "url_is": (
                f"the {bucket.get('name')} list, searched down to this task (the app has no "
                "per-task route)"
                if bucket
                else "every task, searched down to this one (the app has no per-task route)"
            ),
            "list": {"id": bucket.get("id"), "name": bucket.get("name")} if bucket else None,
            "due": (f"{day} {clock} ({tz})" if clock else f"{day}, all day") if day else None,
            "reminder": (
                f"pushed at {day} {clock} ({tz})" if reminder_at else "none: no time was given"
            ),
            "quadrant": task.get("quadrant"),
            "estimate": task.get("estimate"),
            "tags": task.get("tags"),
            "warnings": warnings,
        }

    async def cancel(self, task_id: str) -> dict[str, Any]:
        """Cancel (drop) an open task this connector created; it never erases anything.

        The task app refuses ``DELETE`` from a machine credential on purpose, so
        "delete a reminder" means status ``dropped``: the task leaves the user's lists,
        its alarm stops (the push query skips dropped tasks), and they can reopen it
        in the app. Refuses anything this connector did not create, a parked fork
        (``complete_task`` finishes those and closes their issue), or a task that is
        no longer open, so it cannot drop a task the user made or is working.

        :param task_id: The task's id, as ``create_task`` or ``list_parked`` gave it.
        :returns: ``{"outcome": "cancelled", ...}`` or ``{"outcome": "not_cancelled",
            "task_id", "reason"}``. Never raises.
        """

        def refuse(reason: str) -> dict[str, Any]:
            return {"outcome": "not_cancelled", "task_id": task_id, "reason": reason}

        read = await self.get_task(task_id)
        if not read.ok:
            return refuse(read.error)
        task = read.data if isinstance(read.data, dict) else {}
        if task.get("origin_surface") != ORIGIN_SURFACE:
            return refuse(
                "That task was not created by this connector, so it is the user's to change "
                "in the app."
            )
        if "parked" in (task.get("tags") or []):
            return refuse(
                "That is a parked fork. Finish it with complete_task, which also closes its "
                "GitHub issue; cancelling would leave the issue open."
            )
        if task.get("kind") != "task" or task.get("status") != "open":
            return refuse(f"Only an open task can be cancelled; this one is {task.get('status')}.")
        patched = await self.patch_task(task_id, {"status": "dropped"})
        if not patched.ok:
            return refuse(patched.error)
        return {
            "outcome": "cancelled",
            "task_id": task_id,
            "title": task.get("title"),
            "status": "dropped",
            "undo": "Reopen it in the task app; nothing was deleted.",
        }

    def _present(self, task: dict[str, Any], bucket_id: str) -> dict[str, Any]:
        due_at = task.get("due_at")
        return {
            "id": task.get("id"),
            "title": task.get("title"),
            "quadrant": task.get("quadrant"),
            "estimate": task.get("estimate"),
            "status": task.get("status"),
            "tags": task.get("tags"),
            "created_at": task.get("created_at"),
            # The resurface date, as the calendar date it was parked against.
            "resurfaces": str(due_at)[:10] if due_at else None,
            "next": next_from_notes(task.get("notes")),
            # 2026-09-25 (issue 28): shown on the collapsed card.
            "repo": repo_of(task.get("notes"), task.get("links")),
            "links": [
                link.get("url") for link in task.get("links") or [] if isinstance(link, dict)
            ],
            "url": self.view_url(str(task.get("title") or ""), bucket_id),
        }


__all__ = [
    "ORIGIN_SURFACE",
    "USER_AGENT",
    "ParkFields",
    "ReminderFields",
    "Result",
    "Settings",
    "TaskStoreClient",
    "TaskStoreError",
    "UpdateFields",
    "due_text",
    "find_parking_lot",
    "form_component",
    "issue_url_of",
    "repo_of",
    "reset_icon_set",
    "reset_task_lists",
    "view_url",
]
