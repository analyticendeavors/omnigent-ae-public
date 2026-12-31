"""The master chat's run: ``go_through`` shows the queue, then every card, then one result.

2026-11-30, patch 0478. The tool takes no arguments, so the agent cannot shape a run. It shows
the queue card (no ticket: its pick only decides where the run starts), then for each question
the relay's own steps (prepare just before the card, pop-up, deliver by ticket), then the
finished list and the watcher's fix list, and returns one result naming every session and
what happened to it.

What each rule closes:

- A ticket lives 10 minutes, so each is prepared just before its card; a card that waited past
  that is prepared and shown once more (its pick was not recorded, so nothing was sent).
- A run ends by itself at :data:`RUN_CARDS` cards or :data:`RUN_SECONDS`, and each card's wait
  is cut to the time left.
- The owner's stop does not cancel this call (the runner keeps it, step 0 in
  ``docs/features/master-chat.md``), so before each prepare the run asks the server whether the
  master chat is still mid-turn and has not been interrupted since the run began.
- What happened to a session comes from the server's delivery reply alone: ``answered``,
  ``picked_not_sent``, ``changed`` or ``skipped``; the agent's own words are never a source.
- With the setting "cards per tool call" at 1, one call shows one card and returns a run id the
  tool made; the only argument ``go_through`` ever takes is such an id.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from ae_omni_policies import queue_card

RUN_CARDS = 20
RUN_SECONDS = 100 * 60.0
#: A relay ticket's life (``owner_confirm.TTL_S``) less a margin; a pick after it is not recorded.
TICKET_TTL_S = 600.0
TICKET_MARGIN_S = 15.0
MAX_RUNS = 5

ANSWERED = "answered"
PICKED_NOT_SENT = "picked_not_sent"
#: The server's words, and the lead's, when a fix list was answered but not by the owner's click.
NO_CLICK = "no browser click recorded"
FIXES_WAIT = (
    f"{NO_CLICK}; nothing ran. The fix list waits for an answer from the desktop app or a browser"
)
CHANGED = "changed"
SKIPPED = "skipped"
ANSWER_THERE = "answer_there"
NOT_REACHED = "not_reached"
NOT_ANSWERED = "not_answered"

ENDED_WORDS = {
    "stopped": "the master chat's turn was stopped or ended",
    "you_stopped": "you picked Stop",
    "card_limit": f"the run reached its limit of {RUN_CARDS} cards",
    "time_limit": f"the run reached its limit of {int(RUN_SECONDS // 60)} minutes",
    "too_many_open": "too many pop-ups were open at once",
    "no_popups": "pop-ups are not available here",
    "prepare_failed": "the server could not prepare the next question",
    "master_refused": "the server refused the master chat for this run",
}

Call = Callable[..., Awaitable[tuple[int, Any]]]


@dataclass
class Env:
    """What the run needs from the connector; tests pass fakes."""

    call: Call
    choose: Callable[[str, list[str], dict[str, Any] | None], Awaitable[str | None]]
    close_finished: Callable[..., Awaitable[Any]]
    is_master: Callable[[], Awaitable[bool]]
    url: Callable[[str], str | None]
    safe_title: Callable[[str], str]
    message: Callable[[int, Any], str]
    clock: Callable[[], float] = time.monotonic
    #: The watcher's fix list, the run's last step; ``None`` shows none.
    fix_cards: Callable[..., Awaitable[Any]] | None = None


@dataclass
class Run:
    """One run's state; kept in this process until the run ends."""

    id: str
    started: float
    order: list[str]
    pending: list[dict[str, Any]]
    q_total: int
    f_total: int
    epoch: int
    per_call: int | None
    results: list[dict[str, Any]] = field(default_factory=list)
    q_done: int = 0
    cards: int = 0
    excluded: list[str] = field(default_factory=list)
    finished: dict[str, list[Any]] = field(
        default_factory=lambda: {"closed": [], "left": [], "changed": [], "failed": []}
    )
    finished_rows: list[dict[str, Any]] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    finished_done: bool = False
    finished_error: str | None = None
    ended: str | None = None
    fixes: dict[str, Any] = field(default_factory=dict)


_RUNS: dict[str, Run] = {}
#: One run shows cards at a time; a second call while it is held is refused, never waited on.
_LOCK = asyncio.Lock()


def reset() -> None:
    """Forget every run (tests)."""
    _RUNS.clear()


def _entry(env: Env, session_id: str, title: Any, status: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "title": env.safe_title(str(title or session_id)),
        "url": env.url(f"/c/{session_id}"),
        "status": status,
    }
    return out | {k: v for k, v in extra.items() if v is not None}


async def _stop_reason(env: Env, run: Run) -> str | None:
    """Why the run must not show another card, or ``None``."""
    if run.cards >= RUN_CARDS:
        return "card_limit"
    if env.clock() - run.started >= RUN_SECONDS:
        return "time_limit"
    status, data = await env.call("GET", f"/v1/ae/queue/live?seen={run.epoch}")
    if status != 200 or not isinstance(data, dict) or data.get("live") is not True:
        return "stopped"
    return None


def _wait_left(env: Env, run: Run) -> float:
    return max(RUN_SECONDS - (env.clock() - run.started), 0.0)


async def _start(env: Env) -> Run | dict[str, Any]:
    """The queue card and its pick: a new run, or the answer that ends the call."""
    started = env.clock()
    status, queue = await env.call("GET", "/v1/ae/queue")
    if status == 404:
        return {
            "error": "This server has no queue route yet (it is older than this tool). "
            "Nothing was shown."
        }
    if status != 200 or not isinstance(queue, dict):
        return {"error": f"Could not read the queue: {env.message(status, queue)}"}
    status, live = await env.call("GET", "/v1/ae/queue/live")
    if status != 200 or not isinstance(live, dict) or live.get("live") is not True:
        return {
            "error": "Could not confirm the master chat is mid-turn, so no run was started. "
            "Nothing was shown."
        }
    built = queue_card.build(queue)
    there = [r for r in queue.get("there") or [] if isinstance(r, dict)]
    if built is None:
        fixes = await _show_fixes(env, None, started)
        listed = bool(fixes.pop("cards", 0) or fixes.get("error"))
        return ({"fixes": fixes} if listed else {}) | {
            "outcome": "nothing_waits",
            "sessions": [
                _entry(
                    env,
                    str(r.get("id")),
                    r.get("title"),
                    ANSWER_THERE,
                    reason=queue_card.reason_words(r.get("reason")),
                )
                for r in there
            ],
        }
    try:
        pick = await asyncio.wait_for(
            env.choose(built["message"], built["values"], built["schema"]),
            timeout=max(RUN_SECONDS - (env.clock() - started), 0.0) or 0.001,
        )
    except TimeoutError:
        return {
            "outcome": "ended",
            "ended": ENDED_WORDS["time_limit"],
            "note": "no pick on the queue card; its pop-up may still be showing and sent nothing",
        }
    except Exception as exc:  # noqa: BLE001 (a client without pop-ups gets the error name)
        return {
            "error": f"Pop-ups are not available here ({exc.__class__.__name__}). "
            "Nothing was shown."
        }
    if pick is None:
        return {"outcome": "stopped"}
    if pick == queue_card.NOT_NOW:
        return {"outcome": "not_now"}
    first = next((s["first"] for s in built["card"]["starts"] if s["value"] == pick), None)
    if first is None:
        return {"outcome": "stopped"}
    questions = [r for r in queue.get("questions") or [] if isinstance(r, dict)]
    f_total = built["card"]["finished"]["count"]
    order = ["questions", "finished"] if first == "questions" else ["finished", "questions"]
    run = Run(
        id=secrets.token_hex(8),
        started=started,
        cards=1,
        order=order,
        pending=questions,
        finished_rows=[
            r for r in queue.get("finished") or [] if isinstance(r, dict) and r.get("id")
        ],
        q_total=max(len(questions), 1),
        f_total=f_total,
        epoch=int(live.get("interrupts") or 0),
        per_call=1 if queue.get("cards_per_call") == 1 else None,
    )
    if env.fix_cards is not None:
        run.order.append("fixes")
    run.results += [
        _entry(
            env,
            str(r.get("id")),
            r.get("title"),
            ANSWER_THERE,
            reason=queue_card.reason_words(r.get("reason")),
        )
        for r in there
    ]
    while len(_RUNS) >= MAX_RUNS:
        _RUNS.pop(next(iter(_RUNS)))
    _RUNS[run.id] = run
    return run


async def _prepare(env: Env, row: dict[str, Any], run: Run) -> tuple[int, Any]:
    body = {
        "session_id": str(row["id"]),
        "position": min(run.q_done + 1, run.q_total),
        "total": run.q_total,
    }
    status, data = await env.call("POST", "/v1/ae/relay/prepare", json_body={**body, "card": True})
    if status in (400, 422):  # an older server forbids the unknown field: ask once more without it
        status, data = await env.call("POST", "/v1/ae/relay/prepare", json_body=body)
    return status, data


async def _question(env: Env, run: Run) -> str:
    """Walk the next question: ``"card"`` (one card shown), ``"skip"`` (none) or ``"end"``."""
    row = run.pending[0]
    session_id = str(row["id"])
    for attempt in (1, 2):
        why = await _stop_reason(env, run)
        if why:
            run.ended = why
            return "end"
        status, data = await _prepare(env, row, run)
        if status == 429:
            run.ended = "too_many_open"
            return "end"
        if status == 0 or status >= 500:
            run.ended = "prepare_failed"
            return "end"
        if status == 409 and "master chat's own pop-up" not in env.message(status, data):
            run.ended = "master_refused"
            return "end"
        if status != 200 or not isinstance(data, dict) or data.get("relayable") is not True:
            reason = (
                queue_card.reason_words(data.get("reason"))
                if status == 200 and isinstance(data, dict)
                else "it cannot be passed on now"
            )
            title = data.get("title") if isinstance(data, dict) else None
            run.results.append(
                _entry(env, session_id, title or row.get("title"), ANSWER_THERE, reason=reason)
            )
            run.pending.pop(0)
            run.q_done += 1
            return "skip"
        prepared_at = env.clock()
        message, options = str(data["message"]), [str(o) for o in data["options"]]
        schema = data.get("schema") if isinstance(data.get("schema"), dict) else None
        title = data.get("title") or row.get("title")
        try:
            picked = await asyncio.wait_for(
                env.choose(message, options, schema), timeout=_wait_left(env, run) or 0.001
            )
        except TimeoutError:
            run.results.append(
                _entry(
                    env,
                    session_id,
                    title,
                    NOT_ANSWERED,
                    note="no pick before the run's time ran out; its pop-up "
                    "may still be showing and sent nothing",
                )
            )
            run.pending.pop(0)
            run.q_done += 1
            run.ended = "time_limit"
            return "end"
        except Exception:  # noqa: BLE001 (a client without pop-ups ends the run)
            run.ended = "no_popups"
            return "end"
        run.cards += 1
        if picked is None or picked == options[-1]:
            run.ended = "you_stopped"
            return "end"
        if picked == options[-2]:
            run.results.append(_entry(env, session_id, title, SKIPPED))
            run.pending.pop(0)
            run.q_done += 1
            return "card"
        if env.clock() - prepared_at >= TICKET_TTL_S - TICKET_MARGIN_S and attempt == 1:
            continue  # the pick came after the ticket's life: nothing was recorded; ask again
        status, answer = await env.call(
            "POST", f"/v1/ae/relay/{quote(str(data['ticket']))}/deliver"
        )
        if attempt == 1 and (
            status == 404
            or (status == 409 and "expired" in env.message(status, answer).lower())
            or (status == 409 and NO_CLICK in env.message(status, answer))
        ):
            continue  # dropped, expired or not the owner's click: prepare and show it again
        run.pending.pop(0)
        run.q_done += 1
        if status == 200 and isinstance(answer, dict) and answer.get("answered") is True:
            run.results.append(
                _entry(
                    env,
                    session_id,
                    answer.get("title") or title,
                    ANSWERED,
                    picked=answer.get("picked"),
                )
            )
        elif status == 200 and isinstance(answer, dict) and answer.get("stale"):
            run.results.append(
                _entry(
                    env,
                    session_id,
                    answer.get("title") or title,
                    CHANGED,
                    note=str(answer.get("stale")),
                )
            )
        else:
            run.results.append(
                _entry(env, session_id, title, PICKED_NOT_SENT, note=env.message(status, answer))
            )
        return "card"
    return "card"  # unreachable: the second attempt always returns above


async def _finished(env: Env, run: Run, allowed: int) -> str:
    """Show finished list cards; ``"card"`` when at least one showed, ``"skip"`` or ``"end"``."""
    cap = min(allowed, RUN_CARDS - run.cards)
    if cap <= 0:
        run.ended = "card_limit"
        return "end"

    async def gate() -> str | None:
        return await _stop_reason(env, run)

    out = await env.close_finished(
        {},
        gate=gate,
        max_cards=cap,
        wait_left=lambda: _wait_left(env, run),
        exclude=list(run.excluded),
    )
    if not isinstance(out, dict):
        run.finished_done = True
        return "skip"
    for key in run.finished:
        run.finished[key] += out.get(key) or []
    run.excluded = [str(i) for i in out.get("shown") or run.excluded]
    run.unresolved += [str(i) for i in out.get("unresolved") or []]
    shown = int(out.get("cards") or 0)
    run.cards += shown
    if out.get("error"):
        run.finished_error = str(out["error"])
        run.finished_done = True
        return "skip"
    if out.get("ended"):
        why = "time_limit" if out["ended"] == "time" else str(out["ended"])
        run.ended = why if why in ENDED_WORDS else "stopped"
        return "end"
    if out.get("stopped"):
        run.ended = "you_stopped"
        return "end"
    if out.get("outcome") == "none" or not out.get("not_shown"):
        run.finished_done = True
    return "card" if shown else "skip"


async def _show_fixes(
    env: Env,
    gate: Callable[[], Awaitable[str | None]] | None,
    started: float,
    room: int = 2,
) -> dict[str, Any]:
    """The fix list's answer, its ``cards`` counting both when it is asked again: a list
    answered without the owner's click gets one fresh ticket, if *room* allows it."""
    if env.fix_cards is None:
        return {}
    cards = 0
    for _attempt in range(min(room, 2)):
        out = await env.fix_cards(
            gate=gate, wait_left=lambda: max(RUN_SECONDS - (env.clock() - started), 0.0)
        )
        out = dict(out) if isinstance(out, dict) else {}
        cards += int(out.pop("cards", 0))
        if not out.pop("no_click", False):
            return out | ({"cards": cards} if cards else {})
    return {"cards": cards, "waiting": FIXES_WAIT}


async def _fixes(env: Env, run: Run) -> str:
    """The fix list, one card at most; ``"card"`` when it showed, else ``"skip"`` or ``"end"``."""
    if run.cards >= RUN_CARDS:
        run.ended = "card_limit"
        return "end"

    async def gate() -> str | None:
        return await _stop_reason(env, run)

    out = await _show_fixes(env, gate, run.started, RUN_CARDS - run.cards)
    shown = int(out.pop("cards", 0))
    run.cards += shown
    why = out.pop("ended", None)
    if why:
        why = "time_limit" if why == "time" else str(why)
        run.ended = why if why in ENDED_WORDS else "stopped"
    elif out.pop("stopped", False):
        run.ended = "you_stopped"
    run.fixes = out
    return "end" if run.ended else "card" if shown else "skip"


def _final(env: Env, run: Run) -> dict[str, Any]:
    _RUNS.pop(run.id, None)
    sessions = list(run.results)
    sessions += [_entry(env, str(r.get("id")), r.get("title"), NOT_REACHED) for r in run.pending]
    result: dict[str, Any] = {
        "outcome": "ended" if run.ended else "done",
        "cards": run.cards,
        "sessions": sessions,
        "picked_not_sent": [s["title"] for s in sessions if s["status"] == PICKED_NOT_SENT],
    }
    if run.ended:
        result["ended"] = ENDED_WORDS.get(run.ended, run.ended)
    if run.fixes:
        result["fixes"] = run.fixes
    finished = {k: v for k, v in run.finished.items() if v}
    named: set[str] = set()
    if run.ended or run.finished_error:
        seen = set(run.excluded) - set(run.unresolved)
        for r in run.finished_rows:
            if str(r["id"]) not in seen:
                named.add(str(r["id"]))
                sessions.append(_entry(env, str(r["id"]), r.get("title"), NOT_REACHED))
    left_over = run.f_total - len(set(run.excluded) | named)
    not_shown = max(left_over, 0) if not run.finished_done or named else 0
    if finished or not_shown or run.finished_error:
        result["finished"] = finished | {"not_shown": not_shown}
        if run.finished_error:
            result["finished"]["error"] = run.finished_error
    return result


async def go_through(env: Env, args: dict[str, Any]) -> dict[str, Any]:
    """The whole run (or one card of it, with the setting at 1); see the module docstring."""
    if set(args) - {"run_id"}:
        return {"error": "go_through takes no arguments. Call it with none; nothing was shown."}
    if _LOCK.locked():
        return {
            "error": "A card is still showing from an earlier go_through call (pressing Stop "
            "does not close it). It must be answered or dismissed first, then call "
            "go_through again. Nothing was shown."
        }
    async with _LOCK:
        return await _go(env, args)


async def _go(env: Env, args: dict[str, Any]) -> dict[str, Any]:
    if not await env.is_master():
        return {
            "error": "Only the master chat walks what waits. Ask the owner's master chat "
            "to do it; nothing was shown."
        }
    run_id = args.get("run_id")
    if run_id is None:
        started = await _start(env)
        if isinstance(started, dict):
            return started
        run = started
        if run.per_call is not None:  # one card a call: the queue card was this call's card
            return _more(run)
    else:
        found = _RUNS.get(run_id) if isinstance(run_id, str) else None
        if found is None:
            return {
                "error": "That is not a run this tool made, or it already ended. Call "
                "go_through with no arguments to start one; nothing was shown."
            }
        run = found
    shown = 0
    while run.order and not run.ended:
        phase = run.order[0]
        if (phase == "questions" and not run.pending) or (
            phase == "finished" and (run.finished_done or not run.f_total)
        ):
            run.order.pop(0)
            continue
        if run.per_call is not None and shown >= run.per_call:
            return _more(run)
        if phase == "questions":
            step = await _question(env, run)
            shown += step == "card"
        elif phase == "fixes":
            shown += await _fixes(env, run) == "card"
            run.order.pop(0)
        else:
            allowed = (run.per_call - shown) if run.per_call is not None else RUN_CARDS
            before = run.cards
            step = await _finished(env, run, allowed)
            shown += run.cards - before
            if run.finished_done or step == "skip":  # skip: stop rather than spin
                run.order.pop(0)
    if run.per_call is not None and run.order and not run.ended:
        return _more(run)
    return _final(env, run)


def _more(run: Run) -> dict[str, Any]:
    return {
        "outcome": "more",
        "run_id": run.id,
        "cards": run.cards,
        "sessions": list(run.results),
        "next": "Call go_through again with only this run_id, and write nothing before it.",
    }


__all__ = ["Env", "go_through", "reset"]
