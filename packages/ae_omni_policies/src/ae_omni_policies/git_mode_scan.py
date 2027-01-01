"""The background tracking scan and sweep behind the Git mode store (2026-12-11).

The gate's read (``GET /v1/ae/git-mode``) answers from the store alone, because reading every
chat at merge time cannot finish on a box with more than a thousand chats: the session list
stops at ``sessions.MAX_ROWS``, an offline chat answers 503, and one loopback per chat does not
fit inside the gate's ten-second curl. This loop keeps the store current instead.

The scan: every :data:`INTERVAL_S` after the last pass ends, it lists the top-level chats
(``sessions.list_every_top_level``, paged up to its 20,000-row hard cap, archived included; a
list cut at the cap is logged as an error) and reads each chat's tracked pull requests as that
chat's owner (``prs.tracked_by_session``, :func:`git_mode.record_scan`), with the runner
registry's relationship for each. Active chats are read every pass; archived chats and chats at
reference status at most every :data:`QUIET_EVERY_S`. A chat that is not read, or cannot be,
keeps the records it had, so an offline chat never drops out of a floor. Each pass logs its
time and how many chats it read. Neither the scan nor the runner behind it calls GitHub: a chat's
list comes from its registry file. The exception is the full read an active chat, or a quiet
scheduled run not yet judged, gets when its list is empty: a few per pass and at most every ten
minutes per chat (:mod:`.tracked_read`). An empty list alone never clears a chat's records.

The sweep: after a pass, at most every :data:`SWEEP_EVERY_S`, it reads up to
:data:`SWEEP_BATCH` floors' pull requests on GitHub (:func:`git_mode.sweep_due`: never confirmed
ones first), sending the last ETag so an unchanged one costs no rate limit, and records them
(:func:`git_mode.record_sweep`): merged and missing ones lose their floor and are remembered,
closed ones are marked. An account at its limit leaves its own for later, and so does the bot in
its reserve; the others take their turn.

The other server-visible events record into the same store: the guard on the attach and remove
route (:mod:`.git_mode_guard`), the other scans of the tracked pull requests (the panel, the
merge watcher's discovery, the finished list), filing a look card, and the merge watcher's
reads of GitHub (:func:`git_mode.observe`).
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import time
from typing import Any

import httpx
from fastapi import FastAPI

from ae_omni_policies import (
    git_mode,
    git_mode_pulls,
    github,
    github_callers,
    merge_watch,
    prs,
    scheduled_quiet,
    sessions,
    tracked_read,
)

_logger = logging.getLogger(__name__)

#: Seconds between the end of one pass and the start of the next.
INTERVAL_S = 60.0
#: Archived and reference-status chats are read at most this often.
QUIET_EVERY_S = 6 * 3600.0
#: The sweep reads at most this many pull requests per run, at most every :data:`SWEEP_EVERY_S`.
SWEEP_BATCH = 24
SWEEP_EVERY_S = 150.0
#: How many due ones a run looks through for ones it can read now.
SWEEP_LOOK = 10_000
ENABLED_ENV = "AE_GIT_MODE_SCAN"
#: The sweep's ETags and last answers, by pull request URL (kept small).
_etags: dict[str, tuple[str, str]] = {}
_ETAGS_MAX = 10_000
#: Account (``github_reader.Reader.name``) to the monotonic time its GitHub limit ends: the sweep
#: leaves the pull requests it reads for later and goes on with the others (2026-12-23).
_limited: dict[str, float] = {}


def chosen_chats(rows: list[Any], quiet_too: bool, pending: set[str]) -> list[Any]:
    """The chats a pass reads: every one when *quiet_too*, else the active ones plus the quiet
    scheduled runs not yet judged (their pull requests must be tracked within a minute, not
    within :data:`QUIET_EVERY_S`; 2026-12-14)."""
    if quiet_too:
        return rows
    return [conv for conv in rows if not tracked_read.quiet(conv) or conv.id in pending]


async def _pending_quiet_runs() -> set[str]:
    """The sessions of quiet runs not yet judged; empty (logged) when the table is unreadable."""
    from omnigent.runtime import get_conversation_store

    try:
        return await asyncio.to_thread(scheduled_quiet.pending_run_ids, get_conversation_store())
    except Exception:  # noqa: BLE001 (the scan must still run; the sweep fails toward visible)
        _logger.warning("git mode scan: quiet runs could not be listed", exc_info=True)
        return set()


async def scan_once(
    app: FastAPI, identity: merge_watch.OwnerIdentity, *, quiet_too: bool = True
) -> dict[str, Any]:
    """One pass over the active chats, and the quiet ones too when *quiet_too*; answers counts
    for the log (``panel_reads`` is the number of chats read)."""
    started = time.monotonic()
    rows, truncated = await asyncio.to_thread(
        lambda: sessions.list_every_top_level(include_archived=True)
    )
    if truncated:
        _logger.error(
            "git mode scan: the session list stopped at its cap of %d chats; older chats keep "
            "their records but are not read",
            len(rows),
        )
    pending = await _pending_quiet_runs()
    chosen = chosen_chats(rows, quiet_too, pending)

    async def fetch(path: str) -> httpx.Response:
        session_id = path.split("/")[3]
        headers = await identity.headers(session_id)
        if headers is None:
            return httpx.Response(401)
        return await merge_watch._call(app, "GET", path, headers)

    by_url, errors, scanned = await prs.tracked_by_session(
        chosen,
        fetch,
        cap=None,
        pending=pending,
        post=functools.partial(merge_watch.post_live, app, identity),
    )
    return {
        "chats": len(rows),
        "panel_reads": scanned,
        "quiet_read": quiet_too,
        "unread": len(errors),
        "pull_requests": len(by_url),
        "seconds": round(time.monotonic() - started, 2),
    }


async def sweep_once(app: FastAPI | None = None, limit: int = SWEEP_BATCH) -> dict[str, int]:
    """Read up to *limit* floors' pull requests on GitHub and record what they are; answers
    counts. A look approval a close voided gets its withdrawal note."""
    settings = github.GitHubSettings.from_env()
    if not settings.configured:
        return {"read": 0}
    for account in [name for name, until in _limited.items() if time.monotonic() >= until]:
        del _limited[account]
    # Look past the first *limit*: pull requests that wait for an account stay due, and would keep
    # every other one waiting.
    due = await asyncio.to_thread(git_mode.sweep_due, git_mode.shared_state(), SWEEP_LOOK)
    if not due:
        return {"read": 0}
    seen: dict[str, str | None] = {}
    merged_at: dict[str, object] = {}
    github_reads = tried = waiting = 0
    started = time.time()
    async with github.GitHubClient(settings) as client:
        for url in due:
            parsed = prs.parse_pull_url(url)
            if parsed is None:
                continue
            if client.count_key(parsed[0]) in _limited:
                waiting += 1
                continue
            if tried >= limit:
                break
            tried += 1
            held = _etags.get(url)
            try:
                answer = await client.pull_if_changed(*parsed, held[0] if held else None)
            except github.HeldBack:
                # The bot is down to its reserve and nothing was sent: this one waits for a later
                # pass, and the next one, perhaps another account's, takes its turn.
                tried -= 1
                waiting += 1
                continue
            except github.GitHubError:
                seen[url] = None
                continue
            github_reads += 1
            if merge_watch._rate_limited(answer):
                _limited[answer.account] = time.monotonic() + github._rate_wait(answer.headers)
                waiting += 1
                _logger.warning(
                    "git mode sweep: GitHub rate limit; that account's pull requests wait"
                )
                continue
            if answer.status == 304 and held is not None:
                seen[url] = held[1]
            elif answer.status == 404:
                seen[url] = "missing"
            elif answer.status == 200 and answer.pull is not None:
                seen[url] = prs.pull_state(dict(answer.pull))
                merged_at[url] = git_mode.merged_at_of(url, answer.pull)
                git_mode_pulls.remember(url, dict(answer.pull), started, by_app=answer.by_app)
                if answer.etag:
                    _etags.pop(url, None)
                    _etags[url] = (answer.etag, seen[url] or "")
                    while len(_etags) > _ETAGS_MAX:
                        del _etags[next(iter(_etags))]
            else:
                seen[url] = None
    yeses: dict[str, dict[str, Any]] = {}
    voided = await asyncio.to_thread(
        git_mode.record_sweep,
        git_mode.shared_state(),
        seen,
        observed_at=started,
        yes_out=yeses,
        merged_at=merged_at,
    )
    if app is not None and (voided or yeses):
        post = functools.partial(merge_watch.post_live, app, merge_watch.OwnerIdentity())
        for url, approval in voided.items():
            await merge_watch.tell_look_withdrawn(post, url, approval)
        for url, yes in yeses.items():
            await merge_watch.tell_yes_withdrawn(post, url, yes)
    counts = dict.fromkeys(("open", "closed", "merged", "missing", "failed"), 0)
    for state in seen.values():
        counts[state or "failed"] += 1
    counts["failed"] += waiting  # not read, so the pass was partial; they stay due
    return {"read": github_reads, **counts}


@github_callers.labelled(github_callers.GIT_MODE)
async def run(app: FastAPI) -> None:
    """Scan, sweep when due, wait :data:`INTERVAL_S`, repeat, until cancelled; a failed pass is
    logged."""
    identity = merge_watch.OwnerIdentity()
    last_quiet = float("-inf")
    last_sweep = float("-inf")
    while True:
        try:
            now = time.monotonic()
            quiet_too = now - last_quiet >= QUIET_EVERY_S
            counts = await scan_once(app, identity, quiet_too=quiet_too)
            if quiet_too:
                last_quiet = now
            _logger.info("git mode scan: %s", counts)
            if time.monotonic() - last_sweep >= SWEEP_EVERY_S:
                last_sweep = time.monotonic()
                swept = await sweep_once(app)
                if swept.get("read"):
                    _logger.info("git mode sweep: %s", swept)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 (one failed pass never stops the loop)
            _logger.warning("git mode scan: a pass failed", exc_info=True)
        await asyncio.sleep(INTERVAL_S)


def start(app: FastAPI) -> asyncio.Task[None] | None:
    """Start the loop on the running loop; ``None`` when ``AE_GIT_MODE_SCAN=0``."""
    if (os.environ.get(ENABLED_ENV) or "1").strip() == "0":
        _logger.warning(
            "git mode scan off (%s=0): pull requests a chat tracks without the attach route "
            "read Ask until another scan sees them",
            ENABLED_ENV,
        )
        return None
    return asyncio.get_running_loop().create_task(run(app), name="ae-git-mode-scan")


__all__ = [
    "ENABLED_ENV",
    "INTERVAL_S",
    "QUIET_EVERY_S",
    "SWEEP_BATCH",
    "SWEEP_EVERY_S",
    "run",
    "scan_once",
    "start",
    "sweep_once",
]
