"""AE Spawn Watch (2026-12-16): a warn-only note on a fast helper rate or a needless Opus start.

Two notes reach a lead on the tool result of the spawn that tripped them, as ``data.ae_note``
(the native hook adds it to the lead's context):

- More than ``per_hour`` helper starts by one lead in a rolling 60 minutes (default 15, chosen
  from 7,519 measured spawns: it sits just above the 95th percentile of leads' peak hour).
  Once per lead per hour.
- A helper started on Opus where the lead's preset runs its role on a smaller model. Once per
  role per hour. A role the preset leaves open (auto, lead picks, unknown) never warns.

Two more notes (2026-12-16, B1) keep fix rounds on the helper that already has the context:

- ``fix:<role>:<pr>``: a fresh fix start for a PR when this lead started or continued the same
  role for that PR in the last 6 hours. Once per lead, role and PR per 24 hours.
- ``rounds:<pr>``: the builder's fix round past ``fix_rounds`` (default 2) on one PR, counting
  fresh fix starts and continuations (SendMessage, post_message). Once per lead and PR per 24
  hours, and delivered on the result of a continuation too.

A note for a foreground helper arrives with its result, when it ends.

A continuation is judged by who receives it, never by its words alone. Each start's result
adds a ``who`` row (helper id, role, PR number). A follow-up to an unknown id, or to a role
other than builder or reviewer, is not logged. A builder's counts only with an explicit fix
round phrase; a reviewer's (fix round or fix check phrase) is never a builder round.

Log rows gain ``pr`` (an integer, when exactly one PR number is named) and ``fix``. A
continuation is its own row kind (``cont``): neither it nor a ``who`` row counts toward
``per_hour``, takes the Opus note or shows as a start. Only ids, roles, numbers and flags are
stored, never the text. Only the last 1 MiB of the log is read: at most about 200 starts a day
were measured, roughly 30 to 50 KB, so it holds weeks.

It never blocks or delays a start: any error answers a plain ALLOW, and nothing is sent while a
deploy wrap-up note is waiting, so the restart notice is not hidden (two ``ae_note`` values in
one result keep only the last). Every counted start appends one line to the log
(``/data/ae-spawn-log.jsonl``, :data:`LOG_FILE_ENV` overrides): time, lead, tool, role, model
and which note it carried. Never the description or prompt. The log is the counter, so the count
survives a restart and several server workers. ``python -m ae_omni_policies.spawn_watch report``
prints it per lead.

Known gaps: a description that names no PR (about 30% when measured), a builder start before
the PR exists, wording without one of the fix phrases (an "also fix Y" message), the same PR
number in two repositories, a ``create_session`` start (no description; its title only names the
PR for follow-ups) or a shell (``claude -p`` or ``codex exec``), a new PR opened to dodge the
cap, spawns through a child session (it has its own count), a missing or misleading
description, an Opus the helper inherits without naming it, a retried call counting twice
(harmless in warn mode), a note dropped because a deploy wrap-up is waiting, and a note still
sent when its told row cannot be written (both need a restart or a full disk; the next start
raises the note again).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

from omnigent.runtime import get_conversation_store

from ae_omni_policies import deploy_wrapup, labels, preset_runs, sessions, spawn_role
from ae_omni_policies.preset_runs import native_role

_logger = logging.getLogger(__name__)

LOG_FILE_ENV = "AE_SPAWN_LOG_FILE"
LOG_FILE = Path("/data/ae-spawn-log.jsonl")
WINDOW_S = 3600
DAY_S = 86400
SAME_ROLE_S = 6 * 3600
PENDING_TTL_S = 300
TAIL_BYTES = 1 << 20
SMALLER = ("sonnet", "haiku")
_SECURITY_PREFIX = re.compile(r"^\s*security\s*:", re.IGNORECASE)
DEFAULT_PER_HOUR = 15
DEFAULT_FIX_ROUNDS = 2

# Matched on the part after the last "__", so an MCP prefix does not matter.
SPAWN_TOOLS = frozenset({"Agent", "Task", "create_session", "spawn_agent", "Workflow"})
# A follow-up to a running helper: logged as a continuation, never as a start.
CONTINUE_TOOLS = frozenset({"SendMessage", "post_message"})
NATIVE_HARNESSES = deploy_wrapup.NATIVE_HARNESSES

# Every pattern below runs on the first line only, cut to LINE_CAP (:func:`_line`), and has only
# bounded repeats: a policy holds the server's one interpreter while it matches.
LINE_CAP = 300
_PR = re.compile(
    r"\bPR\s{0,3}#?\s{0,3}(\d{1,7})|\bpull\s{1,3}request\s{0,3}#?\s{0,3}(\d{1,7})"
    r"|\bpull/(\d{1,7})",
    re.I,
)
_FIX_CHECK = re.compile(
    r"\bfix[ -]{1,3}check\b|\bre-?review\b|\bverify[ ]{1,3}the[ ]{1,3}fix(?:es)?\b", re.I
)
_FIX_ROUND = re.compile(
    r"\bfix(?:es)?[ -]{1,3}round\b|\bround[ ]{1,3}\d{1,3}[ ]{1,3}fixes\b"
    r"|\b(?:fix|apply|address)\b(?:[ ]{1,3}[^ ,.;]{1,20}){0,4}?[ ]{1,3}findings\b",
    re.I,
)
# Ids in a start's result; the one in the arguments (``name``) must look like an id too.
_AGENT_ID = re.compile(r"agentId:\s{0,3}([\w-]{1,64})")
_SESSION_ID = re.compile(r'"session_id\\{0,3}"\s{0,3}:\s{0,3}\\{0,3}"([\w-]{1,64})')
_NAME = re.compile(r"[\w.-]{1,64}")
CAP_TEXT = (
    "Spawn notice: {count} helpers started in the last hour (guide: {limit}). Send follow-ups "
    "to a running helper with SendMessage instead of starting a new one."
)
OPUS_TEXT = (
    "Model notice: this {role} was started on Opus; the {preset} preset runs {role}s on a "
    "smaller model. Leave the model out unless the task needs Opus."
)

FIX_TEXT = (
    "Fix round notice: PR {pr} already has a {role} from {time}; send this round to it with "
    "SendMessage instead of a new start."
)
ROUNDS_TEXT = (
    "Round cap notice: this is fix round {k} on PR {pr}; the preset caps fix rounds at {cap}. "
    "File what is left as a follow-up PR unless a high finding is open."
)

_ALLOW: dict[str, Any] = {"result": "ALLOW"}
_lock = threading.Lock()
_pending: dict[str, list[dict[str, Any]]] = {}


def _now() -> float:
    return time.time()


def reset() -> None:
    """Forget notes waiting for a tool result (tests)."""
    with _lock:
        _pending.clear()


def log_path() -> Path:
    override = os.environ.get(LOG_FILE_ENV)
    return Path(override) if override else LOG_FILE


def _parse(lines: Any, now: float, window: float = DAY_S) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and now - float(row.get("at") or 0) < window:
            rows.append(row)
    return rows


def _read_recent(now: float) -> list[dict[str, Any]]:
    """The last 24 hours' lines, read from the tail of the log only (it grows without end)."""
    with log_path().open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - TAIL_BYTES))
        raw = handle.read()
    lines = raw.decode("utf-8", errors="replace").splitlines()
    if size > TAIL_BYTES:
        lines = lines[1:]  # the first line is cut mid-way
    return _parse(lines, now)


def _read_all(now: float) -> list[dict[str, Any]]:
    return _parse(log_path().read_text(encoding="utf-8").splitlines(), now)


def _is_start(row: dict[str, Any]) -> bool:
    return "flag" not in row and row.get("kind") not in ("cont", "who")


def _flag_window(flag: Any) -> float:
    """per_hour and Opus notes once per hour; the fix notes once per 24 hours."""
    text = str(flag)
    return WINDOW_S if text == "cap" or text.startswith("opus:") else DAY_S


def _told(rows: list[dict[str, Any]], now: float) -> set[Any]:
    return {
        r.get("flag")
        for r in rows
        if "flag" in r and now - float(r.get("at") or 0) < _flag_window(r.get("flag"))
    }


def _line(text: Any) -> str:
    """The first line, cut to :data:`LINE_CAP`: all any fix or PR pattern ever sees."""
    return str(text or "").strip().split("\n", 1)[0][:LINE_CAP]


def _prs(*texts: Any) -> set[int]:
    return {int(g) for t in texts for m in _PR.finditer(_line(t)) for g in m.groups() if g}


def pr_number(*texts: Any) -> int | None:
    """The one PR number the texts name (``PR 5``, ``PR #5``, ``pull/5``), else ``None``."""
    found = _prs(*texts)
    return found.pop() if len(found) == 1 else None


def _fix_kind(text: str) -> str:
    """``round``, ``check`` or ``""``: by explicit phrase, the first one in the text winning."""
    hits = [
        (match.start(), kind)
        for kind, pattern in (("round", _FIX_ROUND), ("check", _FIX_CHECK))
        if (match := pattern.search(text))
    ]
    return min(hits)[1] if hits else ""


def _append(row: dict[str, Any]) -> None:
    line = json.dumps(row, separators=(",", ":")) + "\n"
    fd = os.open(log_path(), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


def _wrapup_waiting(now: float) -> bool:
    control = deploy_wrapup.cached_control()
    return bool(control and control["state"] == "waiting" and now < control["deadline"])


def _owner_of(row: Any) -> str:
    """The lead's owner as ``ae_roles`` reads it (the root's when it has none), else local."""
    if row is None:
        return "local"
    from omnigent.inner import ae_roles

    try:
        return ae_roles._owner(row, get_conversation_store())
    except Exception:  # noqa: BLE001 (no readable store: the local user, as ae_roles does)
        return "local"


def _runs_smaller(model: str | None) -> bool:
    return bool(model) and any(name in str(model).lower() for name in SMALLER)


def _expected_model(role: str, persona: str | None, event: Any) -> tuple[str | None, str]:
    """``(model the preset runs this role on, preset title)``; ``None`` when it names none."""
    row = sessions.own_row(event=event)
    owner = _owner_of(row)
    effective = spawn_role._fill_personas(spawn_role._effective(row, owner), owner)
    preset = effective.get("preset")
    if not isinstance(preset, dict):
        return None, ""
    title = str(preset.get("title") or preset.get("id") or "current")
    setting = (preset.get("roles") or {}).get(role)
    if role == "reviewer" and isinstance(setting, dict) and setting.get("mode") == "multi":
        slots = [s for s in setting.get("reviewers") or [] if isinstance(s, dict)]
        slot = next((s for s in slots if persona and s.get("persona") == persona), None)
        if slot is None:
            if persona not in (None, "general"):
                return None, title  # a named persona the preset has no slot for
            slot = slots[0] if slots else {}
        return spawn_role._slot_values(slot)[0], title
    return spawn_role._from_role(role, effective, row).model, title


def _role_and_model(tool: str, args: dict[str, Any]) -> tuple[str, str, str | None]:
    """``(role, model named, reviewer persona)`` of a start; role ``unknown`` when none."""
    model = str(args.get("model") or "")
    if tool == "create_session":
        role = str(args.get("role") or "").lower()
        return (role if role in labels.ROLE_IDS else "unknown"), model, None
    text = str(args.get("description") or "")
    if _SECURITY_PREFIX.match(text):
        return "reviewer", model, "security"
    role = native_role(text)
    return role, model, preset_runs.reviewer_persona("claude", role, text)


def _fingerprint(args: Any) -> str | None:
    """A short hash of a call's arguments, to match a result to its start; ``None`` if absent.

    ``model`` is left out: the subagent router's PreToolUse hook adds it after this policy
    saw the call.
    """
    if isinstance(args, dict) and isinstance(args.get("arguments"), dict):
        args = args["arguments"]
    if not isinstance(args, dict):
        return None
    kept = {k: v for k, v in args.items() if k != "model"}
    blob = json.dumps(kept, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _start_fix(role: str, description: str, pr: int | None) -> bool:
    """Whether a fresh start is a fix round (builder) or a fix check (reviewer)."""
    kind = _fix_kind(_line(description))
    if role == "reviewer":
        return kind == "check"
    return role == "builder" and pr is not None and kind == "round"


def _wording(args: dict[str, Any]) -> tuple[str, set[int]]:
    """``(fix kind, PR numbers named)`` of a SendMessage or post_message."""
    parts = (args.get("summary"), args.get("message") or args.get("text"))
    return _fix_kind("; ".join(_line(part) for part in parts)), _prs(*parts)


def _target(tool: str, args: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest ``who`` row for the helper a continuation is sent to."""
    target = args.get("to" if tool == "SendMessage" else "session_id")
    return next(
        (r for r in reversed(rows) if r.get("kind") == "who" and r.get("id") == target), None
    )


def _result_id(tool: str, result: Any) -> str | None:
    """The new helper's id in a start's result (a string, a dict or a list of text blocks).

    The server hands every result over as text, so a native helper's ``{"agentId": ...}`` arrives
    as JSON in a string (until 2026-12-16 it was not read, and no native helper had an id).
    """
    key, pattern = (
        ("session_id", _SESSION_ID) if tool == "create_session" else ("agentId", _AGENT_ID)
    )
    if isinstance(result, str):
        with contextlib.suppress(ValueError, RecursionError):  # plain text is read as it is
            result = json.loads(result)
    if isinstance(result, dict) and isinstance(result.get(key), str):
        return result[key] if _NAME.fullmatch(result[key]) else None
    text = result if isinstance(result, str) else json.dumps(result, default=str)
    found = pattern.findall(text)
    # A foreground helper's own answer comes first; the harness's agentId line is last.
    return (found[0] if tool == "create_session" else found[-1]) if found else None


def _record_who(event: Any, tool: str, lead: str) -> None:
    """Remember which id got which role and PR, so a follow-up is judged by who receives it."""
    sent = event.get("request_data")
    if isinstance(sent, dict) and isinstance(sent.get("arguments"), dict):
        sent = sent["arguments"]
    data = event.get("data")
    if not lead or not isinstance(sent, dict) or not isinstance(data, dict):
        return
    ids = [_result_id(tool, data.get("result"))]
    if ids[0] is None:
        return  # a denied or failed start has no helper
    name = sent.get("name")
    if isinstance(name, str) and _NAME.fullmatch(name):
        ids.append(name)
    role = _role_and_model(tool, sent)[0]
    pr = pr_number(sent.get("title" if tool == "create_session" else "description"))
    now = _now()
    with _lock:
        try:
            for one in ids:
                row = {"at": now, "lead": lead, "kind": "who", "id": one, "role": role}
                _append(row if pr is None else row | {"pr": pr})
        except OSError:
            _logger.warning("spawn watch: could not record a helper id", exc_info=True)


def _hhmm(at: float) -> str:
    return time.strftime("%H:%M UTC", time.gmtime(at))


def _check(event: Any, tool: str, per_hour: int, opus_check: bool, fix_rounds: int) -> None:
    context = event.get("context") or {}
    lead = str(context.get("conversation_id") or "")
    data = event.get("data") or {}
    args = data.get("arguments") if isinstance(data, dict) else None
    args = args if isinstance(args, dict) else {}
    if not lead:
        return
    now = _now()
    cont = tool in CONTINUE_TOOLS
    if cont:
        kind, named = _wording(args)
        if not kind or len(named) > 1:
            return  # not a fix follow-up: nothing to log, nothing to read
        role, model, persona, pr, fix = "", "", None, None, True
    else:
        role, model, persona = _role_and_model(tool, args)
        desc = str(args.get("description") or "")
        pr = pr_number(desc)
        fix = _start_fix(role, desc, pr)
    with _lock:  # read, decide and append as one step, so two starts queue one note
        try:
            try:
                before = [r for r in _read_recent(now) if r.get("lead") == lead]
            except FileNotFoundError:
                before = []
            if cont:
                who = _target(tool, args, before)
                role = str(who.get("role")) if who else ""
                # The receiver decides the role: a reviewer is never sent a builder round.
                if who is None or not (role == "reviewer" or (role, kind) == ("builder", "round")):
                    return
                pr = next(iter(named), who.get("pr"))
                if pr is None:
                    return
                row = {"at": now, "lead": lead, "tool": tool, "kind": "cont", "role": role}
            else:
                row = {"at": now, "lead": lead, "tool": tool, "role": role, "model": model}
            if pr is not None:
                row["pr"] = pr
            if fix:
                row["fix"] = True
            _append(row)
        except OSError:
            _logger.warning("spawn watch: log unreadable; no note", exc_info=True)
            return
        mine_all = [*before, row]
        mine = [r for r in mine_all if _is_start(r) and now - float(r.get("at") or 0) < WINDOW_S]
        flags = _told(mine_all, now)
        queued = _pending.setdefault(lead, [])
        queued[:] = [p for p in queued if now - p["at"] < DAY_S]
        waiting = {f for p in queued if now - p["at"] < PENDING_TTL_S for f in p["flags"]}
        quiet = _wrapup_waiting(now)
        notes: list[str] = []
        new: list[str] = []

        def add(flag: str, text: str) -> None:
            if flag not in flags and flag not in waiting and flag not in new:
                new.append(flag)
                notes.append(text)

        if not cont and per_hour > 0 and len(mine) > per_hour and not quiet:
            add("cap", CAP_TEXT.format(count=len(mine), limit=per_hour))
        if (
            not cont
            and opus_check
            and not quiet
            and "opus" in model.lower()
            and role in labels.ROLE_IDS
            and not args.get("standalone")
            and f"opus:{role}" not in flags
            and f"opus:{role}" not in waiting
        ):
            expected, title = _expected_model(role, persona, event)
            if _runs_smaller(expected):
                add(f"opus:{role}", OPUS_TEXT.format(role=role, preset=title))
        if fix_rounds > 0 and fix and pr is not None and not quiet:
            same = [
                r
                for r in before
                if "flag" not in r
                and r.get("kind") != "who"
                and r.get("pr") == pr
                and r.get("role") == role
                and now - float(r.get("at") or 0) < SAME_ROLE_S
            ]
            if not cont and same:
                last = max(float(r.get("at") or 0) for r in same)
                add(f"fix:{role}:{pr}", FIX_TEXT.format(pr=pr, role=role, time=_hhmm(last)))
            if role == "builder":
                k = sum(
                    1
                    for r in mine_all
                    if "flag" not in r
                    and r.get("kind") != "who"
                    and r.get("pr") == pr
                    and r.get("fix")
                    and r.get("role") == "builder"
                )
                if k > fix_rounds:
                    add(f"rounds:{pr}", ROUNDS_TEXT.format(k=k, pr=pr, cap=fix_rounds))
        if notes:
            queued.append(
                {"at": now, "notes": notes, "flags": new, "tool": tool, "fp": _fingerprint(args)}
            )


def _deliver(event: Any, tool: str, lead: str) -> str | None:
    """The queued note this result answers, marked told only now that it is delivered.

    A foreground helper answers only when it ends, so an exact argument match holds for the
    whole window. A result with no arguments to match gets the short expiry.
    """
    now = _now()
    sent = _fingerprint(event.get("request_data"))
    ttl = PENDING_TTL_S if sent is None else WINDOW_S
    with _lock:
        queued = _pending.get(lead) or []
        queued[:] = [p for p in queued if now - p["at"] < DAY_S]
        match = next(
            (
                p
                for p in queued
                if p["tool"] == tool and now - p["at"] < ttl and sent in (None, p["fp"])
            ),
            None,
        )
        if match is None:
            if queued:
                _logger.debug(
                    "spawn watch: a %s result for %s matched no pending note (%d pending)",
                    tool,
                    lead,
                    len(queued),
                )
            return None
        queued.remove(match)
        if _wrapup_waiting(now):
            return None
        try:
            told = _told([r for r in _read_recent(now) if r.get("lead") == lead], now)
        except OSError:
            told = set()
        notes: list[str] = []
        for flag, note in zip(match["flags"], match["notes"], strict=True):
            if flag in told:
                continue
            notes.append(note)
            try:
                _append({"at": now, "lead": lead, "flag": flag})
            except OSError:
                _logger.warning("spawn watch: could not record a told note", exc_info=True)
        return " ".join(notes) or None


def spawn_watch(
    per_hour: int = DEFAULT_PER_HOUR,
    opus_check: bool = True,
    fix_rounds: int = DEFAULT_FIX_ROUNDS,
) -> Any:
    """Factory: the policy callable.

    :param per_hour: Starts per lead per rolling hour before the note; ``0`` turns it off.
    :param opus_check: Warn on an Opus start the preset runs on a smaller model.
    :param fix_rounds: Fix rounds per PR the preset allows; the two fix notes use it, and ``0``
        turns both off.
    :raises ValueError: On a negative ``per_hour`` or ``fix_rounds``.
    """
    if per_hour < 0:
        raise ValueError(f"spawn_watch per_hour must be 0 or more, got {per_hour!r}")
    if fix_rounds < 0:
        raise ValueError(f"spawn_watch fix_rounds must be 0 or more, got {fix_rounds!r}")

    def evaluate(event: Any) -> dict[str, Any]:
        lead = ""
        try:
            phase = event.get("type")
            if phase not in ("tool_call", "tool_result"):
                return _ALLOW
            context = event.get("context") or {}
            if context.get("harness") not in NATIVE_HARNESSES:
                return _ALLOW
            lead = str(context.get("conversation_id") or "")
            name = str(event.get("target") or (event.get("data") or {}).get("name") or "")
            tool = name.rsplit("__", 1)[-1]
            if tool not in SPAWN_TOOLS and tool not in CONTINUE_TOOLS:
                return _ALLOW
            if phase == "tool_call":
                _check(event, tool, per_hour, opus_check, fix_rounds)
                return _ALLOW
            if tool in SPAWN_TOOLS:
                _record_who(event, tool, lead)
            note = _deliver(event, tool, lead)
            if note:
                return {"result": "ALLOW", "data": {"ae_note": note}}
            return _ALLOW
        except Exception:  # noqa: BLE001 (a broken watcher must never touch a spawn)
            _logger.warning("spawn watch: policy failed; answering a plain ALLOW", exc_info=True)
            with _lock:
                _pending.pop(lead, None)
            return _ALLOW

    return evaluate


def main(argv: list[str] | None = None) -> int:
    """``report``: starts per lead in the last hour and the notes the log carries."""
    args = sys.argv[1:] if argv is None else argv
    if args != ["report"]:
        print("usage: python -m ae_omni_policies.spawn_watch report", file=sys.stderr)
        return 2
    try:
        rows = _read_all(_now())
    except OSError as exc:
        print(f"spawn watch: cannot read {log_path()}: {exc}", file=sys.stderr)
        return 1
    now = _now()
    starts = Counter(r["lead"] for r in rows if _is_start(r) and now - float(r["at"]) < WINDOW_S)
    flags = Counter(r["lead"] for r in rows if "flag" in r and now - float(r["at"]) < WINDOW_S)
    print("starts in the last hour, per lead (notes sent):")
    for lead, count in starts.most_common():
        print(f"  {lead}  {count}  ({flags.get(lead, 0)})")
    rounds = Counter(
        r["pr"]
        for r in rows
        if r.get("fix") and r.get("role") == "builder" and r.get("pr") is not None
    )
    print("builder fix rounds per PR in the last 24 hours (starts and continuations):")
    for pr, count in rounds.most_common():
        print(f"  PR {pr}  {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
