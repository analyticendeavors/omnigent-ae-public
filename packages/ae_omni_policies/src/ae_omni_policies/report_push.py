"""Push a finished child's report into its lead, so the lead need not poll (2026-12-02).

On 2026-11-30 a child's report waited 13 hours and another 2.5 hours for the lead's next
``omni_transcript`` poll: the lead had ended its turn, nothing woke it, and the child's reply
sat unread. This module closes that gap. It watches turn edges (fork patch 0443,
``omnigent.server.ae_turn_edges``) and, when a child ends a turn, posts that turn's last
assistant reply into the lead as one user message, fenced as untrusted child output.

What counts as a turn end:

- claude-native: only the Stop edge (``turn_completed=True``).
- Any other harness (Codex): an ``idle`` edge after ``running`` that holds for
  :data:`DEBOUNCE_S` seconds with no newer ``running`` edge (Codex idles can flap).
- Failed and interrupted turns send nothing; auto-resume owns them.

The report is read after the edge settles. It is the newest assistant item behind the turn's
opening user message, found by paging back up to :data:`OPENER_PAGES` pages (the Stop can arrive
before the reply is stored). The turn's start moves only on a ``prompt`` edge, or on the first
``running`` edge of a turn (Codex flaps). An opener that is not found, a reply older than the
turn's start, or no reply within :data:`SETTLE_S` seconds means no push, never an older reply.

Who gets it: the ``ae.orch`` lead through ``valid_lead_id`` (same owner, not self, fork or
sub-agent), posted with :func:`ae_omni_policies.merge_watch.post_live`. The destination is
resolved once (the lead, or the lead that took it over through ``ae.handoff_to``) and checked:
it must have the lead's owner, must not be one of the children reported on and must not be a
master chat, or the reports are dropped and a warning logged. The post goes to exactly that id.
A lead that is a master chat gets nothing (leads
the master chat starts carry ``ae.orch`` and often no role; every turn they end would flood it),
with one exception (2026-12-03): the chats a master chat started itself (standalone, in their own
slots) report back to the master chat of their own owner, decided by the server's started set in
:mod:`ae_omni_policies.master_chat` (never a label, never another user's master chat).
Reviewers are included. The owner's family-prompts setting does not gate reports.

Safety:

- No loop. The server posts only into the lead, never into a child, and a child turn opened by
  a report or a check-in sends no report. :data:`BREAKER_MAX` reports per child per rolling
  hour, then one "further reports suppressed" line.
- Dedupe by (child id, report item id), kept :data:`KEY_TTL_S` seconds, at most
  :data:`KEY_CAP` keys.
- The text is the child's. Every body line is quoted (``> ``), so no line of it can pass for a
  server note, and it is trimmed to :data:`REPORT_CAP` characters.
- Never interrupts: a report waits while the lead is mid-turn (``child_wake.lead_state``) or a
  prompt edge is newer than the lead's last turn end. Several reports for one lead go out as one
  message of at most :data:`BATCH_CAP` characters. A sweep every :data:`SWEEP_S` seconds and the
  lead's own turn end flush the queue.
- Restart: queued reports and keys live in ``/data/ae-report-push.json``
  (``AE_REPORT_PUSH_FILE`` overrides; memory only without either), written off the event loop.
  A batch being posted stays in the file as "in flight" until the post is accepted; a crash or
  restart re-sends it at boot. Decision (2026-12-02): after a crash a duplicate report is better
  than a lost one. A turn that ends during a restart sends no edge and is not pushed.
- A post that is cancelled puts its reports back in the queue. Once a report is queued, a newer
  prompt on the child no longer cancels the task that posts it.
- A failed or interrupted turn marks the session's turn as ended, so an interrupted lead is not
  held "busy" until the 24 h limit; entries older than that are dropped with a warning.
- The header names the child only in plain characters; the full title sits inside the fence.

The message starts with :data:`~ae_omni_policies.continuation.CHILD_REPORT_PREFIX`, which the
slot cap and the rabbit hole let through (:mod:`ae_omni_policies.continuation`).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import re
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI

from ae_omni_policies import child_wake, labels, master_chat, merge_watch
from ae_omni_policies.continuation import (
    CHILD_REPORT_FENCE_CLOSE,
    CHILD_REPORT_FENCE_OPEN,
    CHILD_REPORT_PREFIX,
    CHILD_REPORT_SUPPRESSED,
    CHILD_REPORT_TITLE_CAP,
    is_child_report,
)
from ae_omni_policies.schedules import CHECKIN_TEXT

_logger = logging.getLogger(__name__)

ENV_FILE = "AE_REPORT_PUSH_FILE"
DATA_DIR = Path("/data")
DATA_FILE_NAME = "ae-report-push.json"

#: Seconds a Codex idle must hold, with no newer running edge, to count as a turn end.
DEBOUNCE_S = 20.0
#: Seconds to wait for the turn's reply to be stored, and between reads.
SETTLE_S = 60.0
SETTLE_POLL_S = 2.0
#: A reply older than the turn's start is never this turn's. Item times are whole seconds, so
#: the start is floored before the compare (a reply in the prompt's own second still counts).
START_SLACK_S = 0.0
#: Pages of 20 messages read to find the turn's opening user message.
OPENER_PAGES = 5
#: Seconds between sweeps of the queue.
SWEEP_S = 30.0
REPORT_CAP = 1500
BATCH_CAP = 6000
#: Reports per child per rolling hour before the breaker trips.
BREAKER_MAX = 6
BREAKER_WINDOW_S = 3600.0
KEY_TTL_S = 7 * 86400.0
KEY_CAP = 2000
#: A queued report older than this is dropped (its lead never went idle).
PENDING_TTL_S = 24 * 3600.0
#: Bounds of the per-session edge notes kept in memory.
EDGE_CAP = 2000

_TRIMMED = "[trimmed; read the rest with omni_transcript]"
#: Characters allowed in the header's title; the full title sits inside the fence.
_PLAIN_TITLE = re.compile(r"[^A-Za-z0-9 .,:_/-]+")


def _store() -> Any:
    from omnigent.runtime import get_conversation_store

    return get_conversation_store()


def state_path(environ: Mapping[str, str] | None = None) -> Path | None:
    """``AE_REPORT_PUSH_FILE``, else ``/data/ae-report-push.json`` when ``/data`` exists."""
    raw = ((environ if environ is not None else os.environ).get(ENV_FILE) or "").strip()
    if raw:
        return Path(raw)
    return DATA_DIR / DATA_FILE_NAME if DATA_DIR.is_dir() else None


def header(child_id: str, title: str | None, shells: int = 0) -> str:
    """The strict first line of a report; :data:`~continuation.CHILD_REPORT_PREFIX` leads it."""
    name = " ".join(_PLAIN_TITLE.sub(" ", title or "").split()) or "Untitled"
    name = labels.clip(name, CHILD_REPORT_TITLE_CAP)
    line = f"{CHILD_REPORT_PREFIX}{name} (/c/{child_id}) ended its turn."
    if shells > 0:
        line += f" Background shells still running: {int(shells)}."
    return line


def quoted(text: str) -> str:
    """*text* with every line quoted, so none can start like a server note."""
    return "\n".join(f"> {line}" for line in text.splitlines()) or "> (empty)"


def trimmed(text: str) -> str:
    """*text* cut to :data:`REPORT_CAP` characters with the trim note; a cut text stays as is."""
    if len(text) <= REPORT_CAP or text.endswith(_TRIMMED):
        return text
    return text[:REPORT_CAP].rstrip() + f"\n{_TRIMMED}"


def entry_text(entry: Mapping[str, Any]) -> str:
    """One queued entry as the text that goes into the lead."""
    head = header(str(entry["child"]), entry.get("title"), int(entry.get("shells") or 0))
    if entry.get("kind") == "notice":
        return f"{head}\n{CHILD_REPORT_SUPPRESSED}"
    body = trimmed(str(entry.get("text") or ""))
    title = " ".join(str(entry.get("title") or "Untitled").split())
    inside = quoted(f"Title: {title}\n{body}")
    return f"{head}\n{CHILD_REPORT_FENCE_OPEN}\n{inside}\n{CHILD_REPORT_FENCE_CLOSE}"


def batch(entries: list[dict[str, Any]]) -> tuple[str, int]:
    """The message for the first entries that fit :data:`BATCH_CAP`, and how many that is."""
    parts: list[str] = []
    size = 0
    for entry in entries:
        text = entry_text(entry)
        if parts and size + len(text) + 2 > BATCH_CAP:
            break
        parts.append(text)
        size += len(text) + 2
    return "\n\n".join(parts), len(parts)


def _text_of(data: Any) -> str:
    return " ".join(
        block["text"]
        for block in getattr(data, "content", None) or []
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    ).strip()


class StateFile:
    """Pending reports and dedupe keys as one atomic JSON file; memory without a path."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._memory: dict[str, Any] = {}

    def load(self) -> dict[str, Any]:
        """Keys, pending and in-flight entries; unreadable reads as empty."""
        body: Any = self._memory
        if self.path is not None:
            try:
                body = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return {"keys": {}, "pending": {}, "inflight": {}}
            except (OSError, ValueError) as exc:
                _logger.warning(
                    "report push: could not read %s (%s); starting empty, so queued reports "
                    "are lost",
                    self.path,
                    exc,
                )
                return {"keys": {}, "pending": {}, "inflight": {}}

        def books(name: str) -> dict[str, list[dict[str, Any]]]:
            held = body.get(name) if isinstance(body, dict) else None
            if not isinstance(held, dict):
                return {}
            return {
                str(lead): [dict(e) for e in rows if isinstance(e, dict)]
                for lead, rows in held.items()
                if isinstance(rows, list)
            }

        keys = body.get("keys") if isinstance(body, dict) else None
        return {
            "keys": {str(k): float(v) for k, v in keys.items()} if isinstance(keys, dict) else {},
            "pending": books("pending"),
            "inflight": books("inflight"),
        }

    def save(
        self,
        keys: Mapping[str, float],
        pending: Mapping[str, list[dict[str, Any]]],
        inflight: Mapping[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        """Replace the file; a failed write is logged, never raised."""
        body = {
            "version": 1,
            "keys": dict(keys),
            "pending": {k: v for k, v in pending.items() if v},
            "inflight": {k: v for k, v in (inflight or {}).items() if v},
        }
        if self.path is None:
            self._memory = json.loads(json.dumps(body))
            return
        tmp: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".ae-report-push-", dir=str(self.path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(body, handle, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except OSError as exc:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
            _logger.warning(
                "report push: could not write %s (%s); a restart may lose queued reports",
                self.path,
                exc,
            )


class Pusher:
    """The observer's state and the loop-side work; one instance per server."""

    def __init__(
        self,
        app: FastAPI | None,
        identity: merge_watch.OwnerIdentity | None,
        state: StateFile,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.app = app
        self.identity = identity
        self.state = state
        self.clock = clock
        loaded = state.load()
        self.keys: dict[str, float] = loaded["keys"]
        self.pending: dict[str, list[dict[str, Any]]] = loaded["pending"]
        # Entries taken out for a post that was not yet accepted: a crash re-sends them (a
        # duplicate report is better than a lost one).
        self.inflight: dict[str, list[dict[str, Any]]] = {}
        for lead, rows in loaded["inflight"].items():
            self.pending[lead] = rows + self.pending.get(lead, [])
        self.breaker: dict[str, list[float]] = {}
        self.noticed: dict[str, float] = {}
        # Per-session edge notes, touched only on the loop thread.
        self.started: dict[str, float] = {}
        self.prompt_at: dict[str, float] = {}
        self.stop_at: dict[str, float] = {}
        self.tasks: dict[str, asyncio.Task[None]] = {}
        # Tasks with a report already queued: a newer prompt no longer cancels them.
        self.detached: set[asyncio.Task[None]] = set()
        self._write = asyncio.Lock()
        self.flushing: set[str] = set()
        self.wait_s = SETTLE_S

    # ── edges ──────────────────────────────────────────────────────────

    def edge(self, edge: Any) -> None:
        """Handle one turn edge on the loop thread."""
        sid, status = edge.session_id, edge.status
        now = self.clock()
        if status in ("prompt", "running"):
            if status == "prompt":
                # A new turn: only the prompt edge moves its start (Codex running edges flap).
                self.started[sid] = now
                self.prompt_at[sid] = now
            else:
                self.started.setdefault(sid, now)
            self._cancel(sid)
            self._trim()
        elif status in ("failed", "interrupted"):
            self._cancel(sid)
            self.started.pop(sid, None)
            self.stop_at[sid] = now  # no Stop follows, so the lead is not "busy" for good
        elif status == "idle":
            if edge.turn_completed:
                self._cancel(sid)
                self._spawn(sid, self._ended(sid, int(edge.background_task_count or 0)))
            elif sid in self.started and sid not in self.tasks:
                self._spawn(sid, self._debounced(sid))

    def _trim(self) -> None:
        for book in (self.started, self.prompt_at, self.stop_at):
            while len(book) > EDGE_CAP:
                book.pop(next(iter(book)))

    def _cancel(self, sid: str) -> None:
        task = self.tasks.pop(sid, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    def _spawn(self, sid: str, coro: Any) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self.tasks[sid] = task

        def done(finished: asyncio.Task[None]) -> None:
            if self.tasks.get(sid) is finished:
                self.tasks.pop(sid, None)

        task.add_done_callback(done)

    def _detach(self, sid: str) -> None:
        """Let the current task finish its post: a later edge no longer cancels it."""
        task = asyncio.current_task()
        if task is None or self.tasks.get(sid) is not task:
            return
        self.tasks.pop(sid, None)
        self.detached.add(task)
        task.add_done_callback(self.detached.discard)

    async def _debounced(self, sid: str) -> None:
        """A bare idle counts only when it holds; a claude-native session Stops itself."""
        if await asyncio.to_thread(self._harness, sid) == "claude":
            return
        await asyncio.sleep(DEBOUNCE_S)
        self._detach(sid)  # a later running edge would have cancelled this sleep
        await self._ended(sid, 0)

    @staticmethod
    def _harness(sid: str) -> str:
        """``claude`` only for a claude-native session (it sends a Stop edge); else ``other``."""
        conv = _store().get_conversation(sid)
        wrapper = (getattr(conv, "labels", None) or {}).get("omnigent.wrapper") or ""
        return "claude" if str(wrapper).startswith("claude-code-native-ui") else "other"

    async def _ended(self, sid: str, shells: int) -> None:
        """A turn of *sid* ended: queue its report for its lead, then flush *sid* as a lead."""
        started = self.started.pop(sid, None)
        self.stop_at[sid] = self.clock()
        try:
            lead = await self._queue_report(sid, started, shells)
            self._detach(sid)
            if lead is not None:
                await self.flush(lead)
        except Exception:  # noqa: BLE001 (a report is best effort and must not surface anywhere)
            _logger.warning("report push: reading the report of %s failed", sid, exc_info=True)
        # *sid* may itself be a lead whose own turn end frees its queue.
        if self.pending.get(sid):
            await self.flush(sid)

    # ── reading and queueing ───────────────────────────────────────────

    async def _queue_report(self, sid: str, started: float | None, shells: int) -> str | None:
        """Queue *sid*'s report for its lead; the lead's id when something was queued."""
        from omnigent.server.ae_family_prompts import valid_lead_id

        store = _store()
        child = await asyncio.to_thread(store.get_conversation, sid)
        if child is None:
            return None
        lead = await asyncio.to_thread(valid_lead_id, child, store)
        if lead is None or master_chat.is_master(lead):
            # A chat the owner's own master chat started reports back to it (2026-12-03);
            # nothing else reports into a master chat.
            lead = await self._master_of(child, store)
            if lead is None:
                return None
            from ae_omni_policies import master_mode

            if await asyncio.to_thread(master_mode.master_off, lead):
                return None  # Off: the report is skipped, never queued for later
        found = await self._reply(store, sid, started)
        if found is None:
            return None
        item_id, text = found
        key = f"{sid}:{item_id}"
        now = self.clock()
        if key in self.keys:
            return None
        self.keys[key] = now
        self._prune(now)
        if not self._allow(sid, now):
            if self.noticed.get(sid, 0.0) + BREAKER_WINDOW_S <= now:
                self.noticed[sid] = now
                await self._enqueue(lead, {"kind": "notice", "child": sid, "title": child.title})
            await self._save()
            return lead
        await self._enqueue(
            lead,
            {
                "kind": "report",
                "child": sid,
                "title": child.title,
                "text": trimmed(text),
                "shells": shells,
            },
        )
        return lead

    @staticmethod
    async def _master_of(child: Any, store: Any) -> str | None:
        """The master chat of *child*'s own owner when it started *child*, else ``None``.

        The server's started set decides (written only by ``_start_session`` for the caller's
        own master chat); a label cannot, since any session can set ``ae.*`` labels on itself.
        """
        owner = await asyncio.to_thread(merge_watch._owner_of, child, store)
        user = master_chat.SINGLE_USER_KEY if owner in ("", "local") else owner
        mine = master_chat.store()
        if not mine.is_started(user, child.id):
            return None
        return mine.get(user)

    def _allow(self, sid: str, now: float) -> bool:
        recent = [t for t in self.breaker.get(sid, []) if now - t < BREAKER_WINDOW_S]
        allowed = len(recent) < BREAKER_MAX
        if allowed:
            recent.append(now)
        self.breaker[sid] = recent
        return allowed

    async def _enqueue(self, lead: str, entry: dict[str, Any]) -> None:
        entry["at"] = self.clock()
        self.pending.setdefault(lead, []).append(entry)
        await self._save()

    def _prune(self, now: float) -> None:
        for key in [k for k, at in self.keys.items() if now - at > KEY_TTL_S]:
            del self.keys[key]
        while len(self.keys) > KEY_CAP:
            del self.keys[min(self.keys, key=self.keys.__getitem__)]

    async def _save(self) -> None:
        """Write the state off the event loop; the snapshot is taken when the write starts."""
        async with self._write:
            snapshot = json.loads(
                json.dumps({"keys": self.keys, "pending": self.pending, "inflight": self.inflight})
            )
            await asyncio.to_thread(
                self.state.save, snapshot["keys"], snapshot["pending"], snapshot["inflight"]
            )

    async def _reply(self, store: Any, sid: str, started: float | None) -> tuple[str, str] | None:
        """This turn's last assistant text, or ``None`` (none stored in time, or an auto turn)."""
        deadline = self.clock() + self.wait_s
        while True:
            items = await self._recent(store, sid)
            verdict = self._pick(items, started)
            if verdict == "auto" or verdict == "skip":
                return None
            if isinstance(verdict, tuple):
                return verdict
            if self.clock() >= deadline:
                return None
            await asyncio.sleep(SETTLE_POLL_S)

    @staticmethod
    async def _recent(store: Any, sid: str) -> list[Any]:
        """The newest messages first, paged back until a user item follows an assistant one."""
        items: list[Any] = []
        after: str | None = None
        for _ in range(OPENER_PAGES):
            page = await asyncio.to_thread(
                store.list_items, sid, limit=20, after=after, order="desc", type="message"
            )
            items.extend(page.data)
            roles = [getattr(getattr(i, "data", None), "role", None) for i in items]
            if "assistant" in roles and "user" in roles[roles.index("assistant") :]:
                break
            if not getattr(page, "has_more", False) or not getattr(page, "last_id", None):
                break
            after = page.last_id
        return items

    @staticmethod
    def _pick(items: list[Any], started: float | None) -> tuple[str, str] | str | None:
        """The turn's reply, ``None`` (not stored yet: wait), or ``"auto"``/``"skip"`` (never).

        The reply is the newest assistant text with no user item newer than it. The turn's
        opening user item must be found right behind it: a report or check-in opener is an
        ``auto`` turn, and an opener not seen in the pages read is ``skip`` (never guessed).
        """
        reply: tuple[str, str] | None = None
        for item in items:  # newest first
            data = getattr(item, "data", None)
            role = getattr(data, "role", None)
            if reply is None:
                if role == "user":
                    return None  # the reply is not stored yet
                if role != "assistant":
                    continue
                at = float(getattr(item, "created_at", 0) or 0)
                text = _text_of(data)
                if not text:
                    continue
                if started is not None and at < math.floor(started) - START_SLACK_S:
                    return None  # an earlier turn's reply
                reply = (str(item.id), text)
            elif role == "user":
                opener = _text_of(data)
                if is_child_report(opener) or opener.startswith(CHECKIN_TEXT):
                    return "auto"  # a turn a report or a check-in opened sends no report
                return reply
        return "skip" if reply is not None else None

    # ── posting ────────────────────────────────────────────────────────

    def _busy(self, lead_id: str, lead: Any) -> str:
        state = child_wake.lead_state(lead)
        if state == "idle" and self.prompt_at.get(lead_id, 0.0) > self.stop_at.get(lead_id, 0.0):
            return "busy"
        return state

    async def flush(self, lead: str) -> None:
        """Post the queued reports for *lead* as one message when it is idle; else leave them."""
        if lead in self.flushing or not self.pending.get(lead):
            return
        if self.app is None or self.identity is None:
            return
        self.flushing.add(lead)
        try:
            await self._flush(lead)
        finally:
            self.flushing.discard(lead)

    async def _flush(self, lead: str) -> None:
        now = self.clock()
        rows = self.pending[lead]
        kept = [e for e in rows if now - e.get("at", now) < PENDING_TTL_S]
        if len(kept) != len(rows):
            _logger.warning(
                "report push: %d queued reports for %s were older than %d h (it never went "
                "idle) and were dropped",
                len(rows) - len(kept),
                lead,
                int(PENDING_TTL_S // 3600),
            )
        self.pending[lead] = kept
        if not kept:
            await self._save()
            return
        store = _store()
        target = await self._destination(store, lead, {str(e["child"]) for e in kept})
        if target is None:
            self.pending.pop(lead, None)
            await self._save()
            return
        conv = await asyncio.to_thread(store.get_conversation, target)
        if conv is None or self._busy(target, conv) != "idle":
            return
        text, count = batch(self.pending[lead])
        sent, self.pending[lead] = self.pending[lead][:count], self.pending[lead][count:]
        # In flight stays in the file until the post is accepted: a crash re-sends it.
        self.inflight[lead] = self.inflight.get(lead, []) + sent
        outcome = "retry"
        try:
            # Saved inside the try: a cancel during the write must put the entries back too.
            await self._save()
            outcome = await merge_watch.post_live(
                self.app, self.identity, target, text, follow=False
            )
        except BaseException:
            self._settle(lead, sent, "retry")
            raise
        self._settle(lead, sent, outcome)
        await self._save()
        if outcome == "drop":
            _logger.info("report push: the lead %s refused or is gone; %d dropped", lead, count)

    def _settle(self, lead: str, sent: list[dict[str, Any]], outcome: str) -> None:
        """Take *sent* out of flight; a ``retry`` puts it back at the head of the queue."""
        held = [e for e in self.inflight.get(lead, []) if not any(e is s for s in sent)]
        if held:
            self.inflight[lead] = held
        else:
            self.inflight.pop(lead, None)
        if outcome == "retry":
            self.pending[lead] = sent + self.pending.get(lead, [])

    async def _destination(self, store: Any, lead: str, children: set[str]) -> str | None:
        """The one session the reports go to, checked once; ``None`` drops them.

        It is the lead, or the lead that took it over (``ae.handoff_to``). ``ae.*`` labels are
        not reserved, so the target must have the lead's owner, must not be one of the children
        reported on, and must not be a master chat; otherwise the reports are dropped.
        """
        target = await asyncio.to_thread(merge_watch._handoff_target, lead)
        conv = await asyncio.to_thread(store.get_conversation, target)
        if conv is None:
            return None
        if target != lead:
            origin = await asyncio.to_thread(store.get_conversation, lead)
            same = origin is not None and merge_watch._owner_of(
                origin, store
            ) == merge_watch._owner_of(conv, store)
            if not same or target in children or master_chat.is_master(target):
                _logger.warning(
                    "report push: the lead %s hands off to %s, which is another owner's chat, "
                    "a reported child or a master chat; the reports are dropped",
                    lead,
                    target,
                )
                return None
        return target

    async def sweep(self) -> None:
        """Flush every lead with queued reports."""
        for lead in [lead for lead, rows in self.pending.items() if rows]:
            try:
                await self.flush(lead)
            except Exception:  # noqa: BLE001 (one lead's trouble must not stop the sweep)
                _logger.warning("report push: flushing %s failed", lead, exc_info=True)

    async def run(self) -> None:
        """Sweep every :data:`SWEEP_S` seconds until cancelled."""
        while True:
            await asyncio.sleep(SWEEP_S)
            await self.sweep()

    async def aclose(self) -> None:
        """Cancel the edge tasks."""
        running = [*self.tasks.values(), *self.detached]
        for task in running:
            task.cancel()
        for task in running:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.tasks.clear()
        self.detached.clear()


_pusher: Pusher | None = None
_loop: asyncio.AbstractEventLoop | None = None


def on_edge(edge: Any) -> None:
    """Turn-edge observer: hop to the event loop; every read happens there (this stays O(1))."""
    pusher, loop = _pusher, _loop
    if pusher is None or loop is None:
        return
    loop.call_soon_threadsafe(pusher.edge, edge)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Register the observer and run the sweep for the life of the server."""
    global _pusher, _loop
    try:
        from omnigent.server import ae_turn_edges
    except ImportError:  # pragma: no cover - exercised only on an unpatched upstream
        _logger.info("report push off: upstream has no turn-edge observers")
        yield
        return
    pusher = Pusher(app, merge_watch.OwnerIdentity(), StateFile(state_path()))
    _pusher, _loop = pusher, asyncio.get_running_loop()
    ae_turn_edges.register_turn_edge_observer(on_edge)
    sweeper = asyncio.get_running_loop().create_task(pusher.run())
    try:
        yield
    finally:
        ae_turn_edges.unregister_turn_edge_observer(on_edge)
        _pusher = _loop = None
        sweeper.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await sweeper
        await pusher.aclose()


#: No routes; included for its lifespan (see the module docstring).
lifespan_router = APIRouter(lifespan=lifespan)

__all__ = ["Pusher", "StateFile", "lifespan_router", "on_edge", "state_path"]
