"""The judge for quiet scheduled runs (2026-12-14): bring a run back into view unless clearly fine.

:mod:`ae_omni_policies.scheduled_quiet` archives a flagged task's run at launch. This module
runs every :data:`PASS_EVERY_S` seconds from the master chat's tick
(:func:`ae_omni_policies.master_notes.tick`) and decides, for each run not yet judged, between
three answers: wait, ok, or surface. Every doubt and every error means surface or keep waiting
(the 4 hour ceiling then surfaces it); nothing uncertain is ever called ok.

A run is ``ok`` only when ALL of these hold:

- its run row is ``succeeded`` and the chat is idle (:func:`retention.live_state`);
- no pending approval (the run's or a helper's), no open question card, no open gate, and its
  status is not blocked, review or parked;
- some spend was recorded; spend is below :data:`CAP_SHARE` of the cost cap and the model was
  priced (a cap-denied run still reads ``succeeded``, so spend is what shows it);
- it has been settled for :data:`SETTLE_S` (counted from the run's finish time, else the chat's
  last update);
- GitHub itself (not the Git mode store's floors) shows no open pull request in the task's
  repository from the task's branch, none opened by the task's bot since the chat began, and
  no open ``dev`` into ``main`` pull request; every pull request the store still tracks for
  the session is merged. A GitHub read that fails keeps the run pending.

Surface means, in order: the row is written ``surfacing`` with its reason, the session is
marked ``ae.quiet_surfaced`` (so auto-archive leaves it) and unarchived as its owner
(``PATCH /v1/sessions/{id}``), only then is the row ``surfaced``, then one note naming the run
with a link goes into the owner's master chat, then ``noted_at`` is written. A row in
``surfacing`` is retried every pass, and after :data:`STUCK_TRIES` failed tries or
:data:`STUCK_AFTER_S` seconds its note goes out anyway (once, saying it could not be
unarchived); so is an unposted note retried (with the stored reason). A run the
owner unarchived by hand is ``surfaced`` without a note. A pending run older than
:data:`STALL_S`, a run with no row that is archived and was fired by a quiet task since quiet
turned on, anything unreadable, and any error while judging a row also surface. Every row is
judged in its own ``try``, so one bad row never stops the pass; GitHub reads are cached for the
pass and cut off per row (:data:`ROW_TIMEOUT_S`), recovery runs before the rows, and the row
checked longest ago goes first, so a slow row cannot starve the rest.

The pass writes a heartbeat (kept in the database); if none lands for
:data:`HEARTBEAT_STALE_S` one note says the sweep is not running. Known gaps: a deploy that
kills a run mid-flight is only seen by the 4 hour stall rule; prompt content outside the task
fingerprint (repo files, skills) is not covered; all box agents share one GitHub account.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from ae_omni_policies import (
    cards,
    git_mode,
    git_mode_created,
    github,
    labels,
    master_alerts,
    master_chat,
    merge_watch,
    prs,
    retention,
    scheduled_quiet,
)

_logger = logging.getLogger(__name__)

#: Seconds between passes (the master tick runs every 30).
PASS_EVERY_S = 60.0
#: A run is judged only after its session has been quiet this long.
SETTLE_S = 120.0
#: A pending run older than this is surfaced whatever else is true.
STALL_S = 4 * 3600.0
#: A heartbeat older than this posts a note.
HEARTBEAT_STALE_S = 600.0
#: Spend at or above this share of the cost cap surfaces the run.
CAP_SHARE = 0.9
#: A session unarchived in the first seconds is the observer still working, not the owner.
OBSERVER_GRACE_S = 120.0
#: Runs of a quiet task fired this recently are checked for an archive nobody recorded.
NO_ROW_WINDOW_S = 7 * 86400.0
#: An ``ok`` row is kept this long, then pruned.
KEEP_OK_S = 30 * 86400.0
#: The sweep pass is cut off after this many seconds, so a hung read cannot stall the tick.
PASS_TIMEOUT_S = 45.0
#: One row's GitHub reads are cut off after this many seconds (the row then waits).
ROW_TIMEOUT_S = 10.0
#: A run stuck in ``surfacing`` gets its note after this many failed tries, or this long.
STUCK_TRIES = 3
STUCK_AFTER_S = 300.0
COST_POLICY = "__scheduled_task_cost_budget"
BRIDGE_HEAD, BRIDGE_BASE = "dev", "main"
SCAN_KEY = scheduled_quiet.SCAN_KEY

WAIT, OK, SURFACE = "wait", "ok", "surface"

NOTE = "A quiet scheduled run needs a look: {title}: {reason}.{link}"
OWNER = "owner"
STUCK = "{reason}. It could not be unarchived; open it from the link"
NOTE_GONE = "A quiet scheduled run was removed before it was judged, so its result is unknown."
NOTE_STALE = "The quiet scheduled runs check has not run for {minutes} minutes."


@dataclass(frozen=True)
class Verdict:
    """One run's outcome: ``wait``, ``ok`` or ``surface`` with a fixed *reason*."""

    kind: str
    reason: str = ""


@dataclass
class Facts:
    """Everything :func:`judge` reads, gathered before it is called."""

    now: float
    pending_since: float
    archived: bool
    run_status: str | None
    live: str
    updated_at: float
    pending_elicitations: int = 0
    gate_open: bool = False
    status: str | None = None
    spend: float = 0.0
    cap: float | None = None
    cap_missing: bool = False
    unpriced: bool = False
    pr_states: Mapping[str, str | None] | None = None
    bridge_open: bool | None = False
    open_cards: int = 0
    no_usage: bool = False
    open_prs: tuple[str, ...] | None = ()
    mode_missing: bool = False


def judge(f: Facts) -> Verdict:
    """The verdict on one pending run. Definite problems surface first, then waiting, then the
    outcome checks; ``ok`` needs every one."""
    if not f.archived and f.now - f.pending_since > OBSERVER_GRACE_S:
        return Verdict(SURFACE, "owner")  # unarchived by hand (or never archived)
    if f.now - f.pending_since > STALL_S:
        return Verdict(SURFACE, "not finished after 4 hours")
    if f.run_status in ("failed", "skipped") or f.run_status is None:
        return Verdict(SURFACE, "the run did not succeed")
    if f.live == retention.FAILED:
        return Verdict(SURFACE, "its last turn failed")
    if f.pending_elicitations > 0:
        return Verdict(SURFACE, "it is waiting on an approval")
    if f.open_cards > 0:
        return Verdict(SURFACE, "it has a question waiting")
    if f.gate_open:
        return Verdict(SURFACE, "it has an open gate")
    if f.status in (labels.BLOCKED, labels.REVIEW, labels.PARKED):
        return Verdict(SURFACE, f"its status is {f.status}")
    if f.cap_missing:
        return Verdict(SURFACE, "its cost cap is not attached")
    if f.unpriced:
        return Verdict(SURFACE, "its model was not priced")
    if f.cap is not None and f.spend >= CAP_SHARE * f.cap:
        return Verdict(SURFACE, "it spent close to its cost cap")
    if f.run_status != "succeeded" or f.live != retention.IDLE:
        return Verdict(WAIT)
    if f.now - f.updated_at < SETTLE_S:
        return Verdict(WAIT)
    if f.no_usage:
        return Verdict(WAIT)  # no spend recorded at all: not yet clear it ran, the ceiling decides
    if f.mode_missing:
        return Verdict(SURFACE, "its Git mode was not stored")
    if f.pr_states is None:
        return Verdict(WAIT)
    for state in f.pr_states.values():
        if state is None:
            return Verdict(WAIT)
        if state != "merged":
            return Verdict(SURFACE, "a pull request it made is not merged")
    if f.open_prs is None or f.bridge_open is None:
        return Verdict(WAIT)  # a GitHub read failed: the run stays pending until it can be read
    if f.open_prs:
        return Verdict(SURFACE, "a pull request it opened is still open")
    if f.bridge_open:
        return Verdict(SURFACE, "a dev to main pull request is still open")
    return Verdict(OK)


# ── Reads the sweep injects, so tests need no network ────────────────────────


async def pr_states_on_github(urls: list[str]) -> dict[str, str | None]:
    """Each pull request's state on GitHub (``None`` when it cannot be read)."""
    settings = github.GitHubSettings.from_env()
    out: dict[str, str | None] = dict.fromkeys(urls)
    if not settings.configured:
        return out
    async with github.GitHubClient(settings) as client:
        for url in urls:
            parsed = prs.parse_pull_url(url)
            if parsed is None:
                continue
            try:
                out[url] = prs.pull_state(await client.pull(*parsed, conditional=False))
            except github.GitHubError:
                out[url] = None
    return out


async def bridge_open_on_github(repo: str) -> bool | None:
    """Whether an open ``dev`` into ``main`` pull request is left in *repo* (``None``: unread)."""
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return None
    try:
        async with github.GitHubClient(settings) as client:
            return bool(await client.open_pulls_between(repo, BRIDGE_HEAD, BRIDGE_BASE))
    except github.GitHubError:
        return None


async def open_prs_on_github(repo: str, branch: str, bot: str, born: float) -> list[str] | None:
    """URLs of the open pull requests a run may have left: in *repo* from head branch *branch*,
    plus any opened by *bot* after *born* (the session's creation). ``None`` when GitHub
    cannot be read in full."""
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return None
    try:
        async with github.GitHubClient(settings) as client:
            on_branch = await client.open_pulls_in(repo, head=branch)
            every = await client.open_pulls_in(repo)
    except github.GitHubError:
        return None
    found: dict[str, None] = {}
    for pull in on_branch:
        found[str(pull.get("html_url") or pull.get("url") or pull.get("number"))] = None
    for pull in every:
        user = pull.get("user")
        login = user.get("login") if isinstance(user, Mapping) else None
        opened = git_mode_created._epoch(pull.get("created_at"))
        if (
            isinstance(login, str)
            and login.lower() == bot.lower()
            and opened is not None
            and opened > born
        ):
            found[str(pull.get("html_url") or pull.get("url") or pull.get("number"))] = None
    return list(found)


def tracked_pull_urls(state: git_mode.GitModeState, conv_id: str) -> list[str] | None:
    """The pull requests the Git mode store still holds a floor of for *conv_id* (a merged one
    leaves the store, so only open or closed ones are listed). ``None`` when the store holds no
    mode for the session: its pull requests would not be tracked, so nothing can be said.

    :raises git_mode.StoreError: The store cannot be read.
    """
    with state.locked() as data:
        if conv_id not in data["modes"]:
            return None
        return sorted(
            url
            for url, floor in data["floors"].items()
            if conv_id in floor["leads"] or conv_id in floor["trackers"]
        )


async def unarchive_live(app: Any, identity: merge_watch.OwnerIdentity, session_id: str) -> bool:
    """``PATCH /v1/sessions/{id}`` ``{"archived": false}`` in process, as the session's owner."""
    headers = await identity.headers(session_id)
    if headers is None:
        _logger.warning("quiet run: cannot act as the owner of %s; left archived", session_id)
        return False
    try:
        response = await merge_watch._call(
            app,
            "PATCH",
            f"/v1/sessions/{session_id}",
            {**headers, "content-type": "application/json"},
            {"archived": False},
        )
    except httpx.HTTPError as exc:
        _logger.warning("quiet run: unarchiving %s failed: %r", session_id, exc)
        return False
    if response.status_code < 300:
        return True
    _logger.warning("quiet run: %s refused the unarchive: %s", session_id, response.status_code)
    return False


# ── The sweep ────────────────────────────────────────────────────────────────


def open_card_sessions() -> set[str]:
    """The sessions that have an open question card (the source ``GET /v1/ae/cards/waiting``
    reads).

    :raises OSError: The cards file cannot be read.
    """
    return {str(c.get("session_id")) for c in cards.open_cards(cards.shared_state(), strict=True)}


class Sweeper:
    """One pass over the quiet runs. Every outside read and write is a constructor argument."""

    def __init__(
        self,
        *,
        chats: Any,
        tasks: Any,
        policies: Any | None,
        unarchive: Callable[[str], Awaitable[bool]],
        post: Callable[[str, str | None], Awaitable[bool]],
        pr_states: Callable[[list[str]], Awaitable[dict[str, str | None]]] = pr_states_on_github,
        bridge_open: Callable[[str], Awaitable[bool | None]] = bridge_open_on_github,
        open_prs: Callable[
            [str, str, str, float], Awaitable[list[str] | None]
        ] = open_prs_on_github,
        card_sessions: Callable[[], set[str]] = open_card_sessions,
        state: git_mode.GitModeState | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.chats, self.tasks, self.policies = chats, tasks, policies
        self.unarchive, self.post = unarchive, post
        self.pr_states, self.bridge_open, self.open_prs = pr_states, bridge_open, open_prs
        self.card_sessions = card_sessions
        self.state, self.clock = state, clock
        self._reads: dict[tuple[str, tuple[Any, ...]], Any] = {}

    async def _pr_states(self, urls: tuple[str, ...]) -> dict[str, str | None]:
        return await self.pr_states(list(urls))

    async def _read(self, name: str, fn: Callable[..., Awaitable[Any]], *args: Any) -> Any:
        """One GitHub read, made once per pass for the same arguments."""
        key = (name, args)
        if key not in self._reads:
            self._reads[key] = await fn(*args)
        return self._reads[key]

    async def run_pass(self) -> dict[str, int]:
        """Judge every row that needs it, look for archived runs nobody recorded, prune old
        ``ok`` rows. Counts for the log. A row that fails is surfaced or left to retry; it
        never stops the next row.

        :raises scheduled_quiet.StoreError: The run table cannot be read (the heartbeat then
            stays).
        """
        from omnigent.db.db_models import workspace_scope

        counts = {"ok": 0, "surfaced": 0, "waiting": 0, "dropped": 0}
        self._reads = {}
        started = self.clock()
        # Recovery first, under no row's budget, so slow rows never starve it.
        try:
            quiet_tasks = await asyncio.to_thread(scheduled_quiet.list_quiet_tasks, self.tasks)
            scanned = await asyncio.to_thread(scheduled_quiet.get_beat, self.tasks, SCAN_KEY)
        except scheduled_quiet.StoreError:
            _logger.warning("quiet run: the settings could not be listed", exc_info=True)
            quiet_tasks, scanned = [], None
            clean = False
        else:
            clean = True
        for task_row in quiet_tasks:
            with workspace_scope(task_row.workspace_id):
                try:
                    counts["surfaced"] += await self._find_unrecorded(task_row, scanned)
                except Exception:  # noqa: BLE001 (one task's recovery must not stop the others)
                    clean = False
                    _logger.warning(
                        "quiet run: recovery for %s failed", task_row.task_id, exc_info=True
                    )
        if clean:
            try:
                await asyncio.to_thread(scheduled_quiet.put_beat, self.tasks, started, SCAN_KEY)
            except scheduled_quiet.StoreError:
                _logger.warning("quiet run: the scan time could not be stored", exc_info=True)
        rows = await asyncio.to_thread(scheduled_quiet.list_runs, self.tasks)
        counts["dropped"] += await self._end_gone_tasks(rows)
        rows.sort(key=lambda r: (r.checked_at or 0.0, r.at))  # longest unchecked first
        for row in rows:
            with workspace_scope(row.workspace_id):
                counts[await self._one(row)] += 1
        return counts

    async def _end_gone_tasks(self, rows: list[scheduled_quiet.RunRow]) -> int:
        """A task or its setting is gone: every kept run row of it goes back to mode ``ask``,
        and its finished rows (``ok``, or noted ``surfaced``) are dropped, so this happens once.
        Pending and retrying rows are left to their own path. Returns the rows dropped."""
        from omnigent.db.db_models import workspace_scope

        dropped = 0
        for task_id, workspace in sorted({(r.task_id, r.workspace_id) for r in rows}):
            with workspace_scope(workspace):
                try:
                    task = await asyncio.to_thread(self.tasks.get, task_id)
                    get = scheduled_quiet.get_task
                    setting = await asyncio.to_thread(get, self.tasks, task_id)
                    if task is not None and task.state != "deleted" and setting is not None:
                        continue
                    await asyncio.to_thread(self._reset_modes, task_id)
                    if task is None or task.state == "deleted":
                        await asyncio.to_thread(scheduled_quiet.delete_task, self.tasks, task_id)
                    for row in rows:
                        if (row.task_id, row.workspace_id) != (task_id, workspace):
                            continue
                        if row.state == scheduled_quiet.OK or (
                            row.state == scheduled_quiet.SURFACED and row.noted_at is not None
                        ):
                            await asyncio.to_thread(
                                scheduled_quiet.delete_run, self.tasks, row.conv_id
                            )
                            dropped += 1
                except Exception:  # noqa: BLE001 (one task's cleanup must not stop the pass)
                    _logger.warning("quiet run: ending %s failed", task_id, exc_info=True)
        return dropped

    async def _one(self, row: scheduled_quiet.RunRow) -> str:
        """One row, in its own ``try``: a failure surfaces a pending row, and leaves any other
        row (already in a retry state) for the next pass."""
        try:
            if row.state == scheduled_quiet.PENDING:
                row = await self._checked(row)
                return await self._judge_row(row)
            if row.state == scheduled_quiet.SURFACING:
                return await self._finish_surface(row)
            if row.state == scheduled_quiet.SURFACED and row.noted_at is None:
                return await self._retry_note(row)
            return await self._tidy(row)
        except Exception as exc:  # noqa: BLE001 (any doubt about a run surfaces it)
            _logger.warning("quiet run: judging %s failed", row.conv_id, exc_info=True)
            try:
                # The row may have moved on (marked surfaced, then the note failed): fall back
                # only while it is still pending, so the real reason is never overwritten.
                fresh = await asyncio.to_thread(scheduled_quiet.get_run, self.tasks, row.conv_id)
                if fresh is None or fresh.state != scheduled_quiet.PENDING:
                    return "waiting"
                return await self._surface(fresh, f"it could not be judged: {type(exc).__name__}")
            except Exception:  # noqa: BLE001 (left in its retry state; the next pass tries again)
                _logger.warning("quiet run: surfacing %s failed", row.conv_id, exc_info=True)
                return "waiting"

    async def _checked(self, row: scheduled_quiet.RunRow) -> scheduled_quiet.RunRow:
        """*row* stamped as checked now, so a row that eats the pass is not first next time."""
        held = dataclasses.replace(row, checked_at=self.clock())
        try:
            await asyncio.to_thread(scheduled_quiet.put_run, self.tasks, held)
        except scheduled_quiet.StoreError:
            _logger.warning("quiet run: the check time could not be stored", exc_info=True)
            return row
        return held

    # -- one pending row

    async def _judge_row(self, row: scheduled_quiet.RunRow) -> str:
        task = await asyncio.to_thread(self.tasks.get, row.task_id)
        conv = await asyncio.to_thread(self.chats.get_conversation, row.conv_id)
        if task is None or task.state == "deleted":
            await asyncio.to_thread(scheduled_quiet.delete_task, self.tasks, row.task_id)
            await asyncio.to_thread(self._reset_modes, row.task_id)
            if conv is None:
                return await self._gone(row)
            return await self._surface(row, "its task was deleted")
        if conv is None:
            return await self._gone(row)
        try:
            setting = await asyncio.to_thread(scheduled_quiet.get_task, self.tasks, row.task_id)
        except scheduled_quiet.StoreError:
            return await self._surface(row, "its quiet setting could not be read", conv=conv)
        if setting is None:
            await asyncio.to_thread(self._reset_modes, row.task_id)
            return await self._surface(row, "its quiet setting was removed", conv=conv)
        facts = await self._facts(row, task, conv)
        verdict = judge(facts)
        if verdict.kind == OK:  # the outcome reads cost GitHub calls: only for a run that passed
            try:
                facts = await asyncio.wait_for(
                    self._outcome(row, conv, setting, facts), ROW_TIMEOUT_S
                )
            except TimeoutError:
                _logger.warning("quiet run: GitHub reads for %s timed out", row.conv_id)
                return "waiting"
            verdict = judge(facts)
        if verdict.kind == WAIT:
            return "waiting"
        if verdict.kind == OK:
            await asyncio.to_thread(self._mark, row, scheduled_quiet.OK)
            return "ok"
        if verdict.reason == OWNER:
            return await self._surface(row, OWNER, conv=conv)
        return await self._surface(row, verdict.reason, conv=conv)

    async def _facts(self, row: scheduled_quiet.RunRow, task: Any, conv: Any) -> Facts:
        run = await asyncio.to_thread(self._run_of, task.id, row.conv_id)
        held = await self._family(conv)
        spend, unpriced, no_usage = self._spend(held)
        cap, cap_missing = await self._cap(task, row.conv_id)
        with_cards = await asyncio.to_thread(self.card_sessions)
        finished = getattr(run, "finished_at", None) if run is not None else None
        return Facts(
            now=self.clock(),
            pending_since=row.at,
            archived=bool(conv.archived),
            run_status=run.status if run is not None else None,
            live=await retention.live_state(self.chats, conv),
            updated_at=float(finished or conv.updated_at or conv.created_at or 0),
            pending_elicitations=sum(c.pending_elicitation_count or 0 for c in held),
            gate_open=labels.label(conv.labels, labels.GATE) == labels.GATE_OPEN,
            status=labels.status_of(conv.labels),
            spend=spend,
            cap=cap,
            cap_missing=cap_missing,
            unpriced=unpriced,
            pr_states={},
            bridge_open=False,
            open_cards=sum(1 for c in held if c.id in with_cards),
            no_usage=no_usage,
        )

    async def _outcome(
        self,
        row: scheduled_quiet.RunRow,
        conv: Any,
        setting: scheduled_quiet.TaskRow,
        facts: Facts,
    ) -> Facts:
        """*facts* with GitHub's own answer about open pull requests and the bridge, and the
        state of each pull request the Git mode store still tracks for the run."""
        state = self.state or git_mode.shared_state()
        mode_missing, pr_states = False, None
        try:
            urls = await asyncio.to_thread(tracked_pull_urls, state, row.conv_id)
        except git_mode.StoreError:
            urls = []
            pr_states = None
        else:
            mode_missing = urls is None
            pr_states = {}
            if urls:
                pr_states = await self._read("pr", self._pr_states, tuple(urls))
        opened = await self._read(
            "open",
            self.open_prs,
            setting.repo,
            setting.branch,
            setting.bot,
            float(conv.created_at or 0),
        )
        return dataclasses.replace(
            facts,
            pr_states=pr_states,
            mode_missing=mode_missing,
            open_prs=None if opened is None else tuple(opened),
            bridge_open=await self._read("bridge", self.bridge_open, setting.repo),
        )

    def _run_of(self, task_id: str, conv_id: str) -> Any | None:
        """The task's run row for *conv_id* (newest pages first, a few pages at most)."""
        after: str | None = None
        for _ in range(retention.MAX_RUN_PAGES):
            runs, after = self.tasks.list_runs(task_id, limit=retention.RUNS_PAGE, after_id=after)
            for run in runs:
                if run.conversation_id == conv_id:
                    return run
            if after is None:
                break
        return None

    async def _family(self, conv: Any) -> list[Any]:
        """*conv* and every session spawned under it (the ones that could not be read are left
        out)."""
        from omnigent.server.routes._sessions.helpers import _collect_descendant_conversation_ids

        held = [conv]
        for sid in await _collect_descendant_conversation_ids(self.chats, conv.id):
            child = await asyncio.to_thread(self.chats.get_conversation, sid)
            if child is not None:
                held.append(child)
        return held

    @staticmethod
    def _spend(held: list[Any]) -> tuple[float, bool, bool]:
        """``(spend, unpriced, no_usage)`` over the run's spawn tree: the cost, whether any of
        it was not priced, and whether no session of it recorded any usage at all."""
        total, unpriced, seen = 0.0, False, False
        for conv in held:
            usage = getattr(conv, "session_usage", None) or {}
            seen = seen or bool(usage)
            cost = usage.get("total_cost_usd")
            if isinstance(cost, (int, float)):
                total += float(cost)
            if (usage.get("total_tokens") or 0) > 0 and not cost:
                unpriced = True
        return total, unpriced, not seen

    async def _cap(self, task: Any, conv_id: str) -> tuple[float | None, bool]:
        """``(cap, missing)``: the attached cost cap, and whether the task has one that is not
        attached or cannot be read."""
        wanted = task.max_cost_usd is not None
        if self.policies is None:
            return None, wanted
        policies = await asyncio.to_thread(self.policies.list_for_session, conv_id)
        for policy in policies:
            if policy.name == COST_POLICY and policy.enabled:
                value = (policy.factory_params or {}).get("max_cost_usd")
                if isinstance(value, (int, float)) and value > 0:
                    return float(value), False
        return None, wanted

    def _reset_modes(self, task_id: str) -> None:
        """A task or its setting is gone: every kept run session of it goes back to mode
        ``ask`` in the Git mode store, so its powers end with the setting. Blocking."""
        state = self.state or git_mode.shared_state()
        for run in scheduled_quiet.list_runs(self.tasks):
            if run.task_id != task_id:
                continue
            with state.locked() as data:
                held = data["modes"].get(run.conv_id)
            if held is None or held["mode"] != "ask":
                git_mode.set_mode(state, run.conv_id, "ask", f"quiet-run:{task_id}", self.clock())

    # -- acting

    def _mark(
        self,
        row: scheduled_quiet.RunRow,
        state: str,
        noted_at: float | None = None,
        reason: str | None = None,
    ) -> scheduled_quiet.RunRow:
        held = dataclasses.replace(
            row,
            state=state,
            noted_at=noted_at,
            reason=reason if reason is not None else row.reason,
        )
        scheduled_quiet.put_run(self.tasks, held)
        return held

    async def _surface(self, row: scheduled_quiet.RunRow, reason: str, *, conv: Any = None) -> str:
        """Write ``surfacing`` with *reason* first, so a failure below leaves the row to be
        retried, then carry on as :meth:`_finish_surface`."""
        held = await asyncio.to_thread(self._mark, row, scheduled_quiet.SURFACING, None, reason)
        held = dataclasses.replace(held, tries=0, since=self.clock())
        await asyncio.to_thread(scheduled_quiet.put_run, self.tasks, held)
        return await self._finish_surface(held, conv)

    async def _finish_surface(self, row: scheduled_quiet.RunRow, conv: Any = None) -> str:
        """Label, unarchive, then ``surfaced``, then the one note, then ``noted_at``. Any step
        that fails leaves the row ``surfacing`` (or ``surfaced`` without ``noted_at``), and the
        next pass retries from there."""
        if conv is None:
            conv = await asyncio.to_thread(self.chats.get_conversation, row.conv_id)
        if conv is not None:
            try:
                await asyncio.to_thread(
                    self.chats.set_labels, row.conv_id, {labels.QUIET_SURFACED: "1"}
                )
            except Exception:  # noqa: BLE001 (the row stays surfacing and the label is retried)
                _logger.warning("quiet run: labelling %s failed", row.conv_id, exc_info=True)
                return await self._stuck(row, conv)
            if conv.archived and not await self.unarchive(row.conv_id):
                _logger.warning("quiet run: %s stays archived; retried next pass", row.conv_id)
                return await self._stuck(row, conv)
        if row.reason == OWNER:  # the owner did it by hand: nothing is owed
            await asyncio.to_thread(self._mark, row, scheduled_quiet.SURFACED, self.clock())
            return "surfaced"
        if row.noted_at is not None:  # the stuck note already went out: do not repeat it
            await asyncio.to_thread(self._mark, row, scheduled_quiet.SURFACED, row.noted_at)
            return "surfaced"
        held = await asyncio.to_thread(self._mark, row, scheduled_quiet.SURFACED, None)
        await self._say(held, self._note(conv, held.reason or "it needs a look"))
        return "surfaced"

    async def _stuck(self, row: scheduled_quiet.RunRow, conv: Any) -> str:
        """A step of surfacing failed: count it, and once it has failed :data:`STUCK_TRIES`
        times or been stuck :data:`STUCK_AFTER_S` seconds, post the note anyway (once) so the
        run is never hidden. The row stays ``surfacing`` and the steps keep being retried."""
        now = self.clock()
        held = dataclasses.replace(row, tries=row.tries + 1, since=row.since or now)
        late = held.tries >= STUCK_TRIES or now - (held.since or now) >= STUCK_AFTER_S
        if late and held.noted_at is None and held.reason != OWNER:
            reason = STUCK.format(reason=held.reason or "it needs a look")
            if await self.post(self._note(conv, reason), held.user_id):
                held = dataclasses.replace(held, noted_at=now)
            else:
                _logger.warning("quiet run: the stuck note for %s was not posted", row.conv_id)
        await asyncio.to_thread(scheduled_quiet.put_run, self.tasks, held)
        return "waiting"

    async def _say(self, row: scheduled_quiet.RunRow, text: str) -> bool:
        """Post *text* to the row owner's master chat and, if it was accepted, write
        ``noted_at``. At least once: a failure after the post may repeat the note."""
        if not await self.post(text, row.user_id):
            _logger.warning("quiet run: the note for %s was not posted; retried", row.conv_id)
            return False
        await asyncio.to_thread(self._mark, row, scheduled_quiet.SURFACED, self.clock())
        return True

    def _note(self, conv: Any, reason: str) -> str:
        if conv is None:
            return NOTE_GONE
        url = master_alerts._url(conv.id)
        link = master_alerts.OPEN_LINK.format(url=url) if url else ""
        return NOTE.format(title=f"`{master_alerts._title(conv)}`", reason=reason, link=link)

    async def _retry_note(self, row: scheduled_quiet.RunRow) -> str:
        conv = await asyncio.to_thread(self.chats.get_conversation, row.conv_id)
        if conv is None:
            await asyncio.to_thread(scheduled_quiet.delete_run, self.tasks, row.conv_id)
            return "dropped"
        await self._say(row, self._note(conv, row.reason or "it needs a look"))
        return "surfaced"

    async def _gone(self, row: scheduled_quiet.RunRow) -> str:
        """The run's session no longer exists: say so, and drop the row once the note is
        posted (kept and retried until then)."""
        if not await self.post(NOTE_GONE, row.user_id):
            _logger.warning("quiet run: the removal note for %s was not posted", row.conv_id)
            return "waiting"
        await asyncio.to_thread(scheduled_quiet.delete_run, self.tasks, row.conv_id)
        return "dropped"

    async def _tidy(self, row: scheduled_quiet.RunRow) -> str:
        """An ok or surfaced row whose session is gone is dropped without a note; an ``ok`` row
        older than :data:`KEEP_OK_S` is pruned."""
        conv = await asyncio.to_thread(self.chats.get_conversation, row.conv_id)
        old = row.state == scheduled_quiet.OK and self.clock() - row.at > KEEP_OK_S
        if conv is None or old:
            await asyncio.to_thread(scheduled_quiet.delete_run, self.tasks, row.conv_id)
            return "dropped"
        return "waiting"

    async def _find_unrecorded(
        self, setting: scheduled_quiet.TaskRow, scanned: float | None = None
    ) -> int:
        """Surface archived runs of a quiet task fired since quiet turned on that have no row:
        the observer did not record them, so nothing would judge them. Only runs fired since
        *scanned* (the start of the last clean scan) are examined; with none stored, the last
        :data:`NO_ROW_WINDOW_S`."""
        floor = max(
            setting.enabled_at or setting.set_at, self.clock() - NO_ROW_WINDOW_S, scanned or 0.0
        )
        task = await asyncio.to_thread(self.tasks.get, setting.task_id)
        owner = getattr(task, "user_id", None)
        found, after = 0, None
        for _ in range(retention.MAX_RUN_PAGES):
            runs, after = await asyncio.to_thread(
                lambda cursor=after: self.tasks.list_runs(
                    setting.task_id, limit=retention.RUNS_PAGE, after_id=cursor
                )
            )
            old = False
            for run in runs:
                fired = run.fired_at or 0
                if run.fired_at is not None and fired < floor:
                    old = True  # newest first: every later run is older still
                    continue
                if not run.conversation_id or run.fired_at is None:
                    continue
                if await asyncio.to_thread(
                    scheduled_quiet.get_run, self.tasks, run.conversation_id
                ):
                    continue
                conv = await asyncio.to_thread(self.chats.get_conversation, run.conversation_id)
                if conv is None or not conv.archived:
                    continue
                row = scheduled_quiet.RunRow(
                    run.conversation_id,
                    setting.task_id,
                    scheduled_quiet.PENDING,
                    self.clock(),
                    user_id=owner,
                )
                await asyncio.to_thread(scheduled_quiet.put_run, self.tasks, row)
                await self._surface(row, "it was archived with no record", conv=conv)
                found += 1
            if old or after is None:
                break
        return found


# ── The tick ─────────────────────────────────────────────────────────────────

_last_pass = 0.0
_heartbeat: float | None = None
_stale_noted = False


def reset() -> None:
    """Forget the pass clock and the in-memory heartbeat (tests; the stored one stays)."""
    global _last_pass, _heartbeat, _stale_noted
    _last_pass, _heartbeat, _stale_noted = 0.0, None, False


def _target(registry: Mapping[str, str], user: str | None) -> str | None:
    """The master chat to post to: *user*'s own, else the single-user one. Never another
    user's. With no *user* (a note about the sweep itself): the single-user one, else any."""
    if user:
        return registry.get(user) or registry.get(master_chat.SINGLE_USER_KEY)
    if master_chat.SINGLE_USER_KEY in registry:
        return registry[master_chat.SINGLE_USER_KEY]
    return next(iter(registry.values()), None)


async def tick(
    registry: Mapping[str, str],
    *,
    app: Any,
    identity: merge_watch.OwnerIdentity,
    now: float | None = None,
    chats: Any = None,
    tasks: Any = None,
    policies: Any = None,
) -> dict[str, int] | None:
    """Run one pass when :data:`PASS_EVERY_S` has gone by; ``None`` when it is not yet time or
    the pass could not run. Also posts the one stale heartbeat note (outside the pass, so a
    hung pass cannot hide it). The stores are the server's unless given."""
    global _last_pass, _heartbeat, _stale_noted
    moment = time.time() if now is None else now
    if moment - _last_pass < PASS_EVERY_S:
        return None
    _last_pass = moment

    async def post(text: str, user: str | None) -> bool:
        target = _target(registry, user)
        if target is None:
            _logger.warning("quiet run: no master chat for %s; the note stays pending", user)
            return False
        return await master_alerts.post_note(target, text)

    opened = True
    try:
        if chats is None:
            from omnigent.runtime import get_conversation_store, get_policy_store

            chats, policies = get_conversation_store(), get_policy_store()
        if tasks is None:
            tasks = scheduled_quiet.task_store(chats)
        if _heartbeat is None:
            _heartbeat = await asyncio.to_thread(scheduled_quiet.get_beat, tasks) or moment
    except Exception:  # noqa: BLE001 (no store this time; the next tick asks again)
        _logger.warning("quiet run: the stores could not be opened", exc_info=True)
        opened = False
        if _heartbeat is None:
            _heartbeat = moment  # the sweep counts as started now: ten more minutes of this posts
    if moment - _heartbeat > HEARTBEAT_STALE_S and not _stale_noted:
        minutes = int((moment - _heartbeat) // 60)
        _stale_noted = await post(NOTE_STALE.format(minutes=minutes), None)
    if not opened:
        return None
    try:
        sweeper = Sweeper(
            chats=chats,
            tasks=tasks,
            policies=policies,
            unarchive=lambda sid: unarchive_live(app, identity, sid),
            post=post,
            clock=lambda: moment,
        )
        counts = await asyncio.wait_for(sweeper.run_pass(), PASS_TIMEOUT_S)
    except Exception:  # noqa: BLE001 (a failed or hung pass keeps the old heartbeat, which then alerts)
        _logger.warning("quiet run: the pass failed", exc_info=True)
        return None
    _heartbeat, _stale_noted = moment, False
    try:
        await asyncio.to_thread(scheduled_quiet.put_beat, tasks, moment)
    except scheduled_quiet.StoreError:
        _logger.warning("quiet run: the heartbeat could not be stored", exc_info=True)
    if any(counts.values()):
        _logger.info("quiet run: %s", counts)
    return counts


__all__ = [
    "Facts",
    "Sweeper",
    "Verdict",
    "judge",
    "reset",
    "tick",
    "tracked_pull_urls",
    "unarchive_live",
]
