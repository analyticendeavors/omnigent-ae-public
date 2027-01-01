"""Find OmniGent runners that spin, and keep what they were doing (2026-12-30).

On 2026-12-30 two runner processes each held a full core for hours with idle children. The
CPU heat line only said "hot", and both were killed before anyone took a stack, so the cause is
still unknown. :func:`check` runs in every relay pass: it compares each runner's CPU counters
with the ones it kept from earlier passes, flags a runner that used most of one core for the
whole window while its children did next to nothing, and writes one dump file of evidence
(``top -H``, per-thread CPU time and ``py-spy dump``).

It never signals, kills or restarts a runner. It reads ``/proc``, runs ``top`` and ``py-spy``
under a shared time budget, and writes and removes only its own dump files. ``py-spy`` runs
with ``--nonblocking``, so a runner is never paused; a stack read that way can be slightly
inconsistent.

One deadline covers the whole pass, checked between steps, processes and threads; past it the
pass stops quietly and keeps what it had saved. The tools get only the time left. The deadline is
15 seconds, and the hard upper bound of a pass is 20: a runner flagged on an earlier pass and
still due a dump gets it before the scan, out of the first 15, and the scan then has until 20,
so a slow scan cannot put a dump off for good.
A single read of ``/proc`` or write to disk that blocks in the kernel cannot be interrupted
from Python, so those are not bounded.

``py-spy`` needs ``cap_sys_ptrace`` while ``kernel.yama.ptrace_scope`` is 1; without it, or
without the program, the dump keeps the other two parts and the error text.
"""

from __future__ import annotations

import os
import re
import stat
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ae_omni_policies import box_health

ZYGOTE_MODULE = "omnigent.runner._zygote"
"""The module on the command line of the zygote and of every runner it forks."""
IDLE_CHILDREN_PCT = 5.0
"""Children using this much of one core or more mean the runner has work to explain it."""
REDUMP_S = 24 * 3600
KEEP_DUMPS_S = 14 * 86400
PASS_BUDGET_S = 15.0
"""All one pass may take, scan and dumps, so it cannot hold back the box reading."""
HARD_BUDGET_S = 20.0
"""The most a pass may take when it dumped before scanning."""
THREAD_SNAPSHOTS = 12
"""Samples in a window that keep per-thread counters, so long windows stay small."""
TOP_TIMEOUT_S = 5.0
PYSPY_TIMEOUT_S = 8.0
MAX_SPINNERS = 10
DUMP_TRIES = 3
"""Passes that may try for a stack, into one file, before the next try waits a day."""
DUMP_TEXT_MAX = 200_000

_LOG_RE = re.compile(r"runner-([A-Za-z0-9_-]{1,64})-\d{8}-\d{6}-\d+\.log")
_DUMP_RE = re.compile(r"[A-Za-z0-9_-]{1,100}-(\d{8}T\d{6}Z)(-\d+)?\.txt")


@dataclass(frozen=True)
class _Proc:
    ppid: int
    own: int
    """Clock ticks this process itself has used (user and system)."""
    reaped: int
    """Clock ticks of the children it has already waited for."""
    start: int


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _fields(path: Path) -> list[str]:
    """The fields of a ``stat`` file after the command name, which may hold spaces."""
    return _text(path).rpartition(")")[2].split()


class _OutOfTime(Exception):
    """The pass reached its deadline."""


def _in_time(deadline: float, clock: Callable[[], float]) -> None:
    if clock() >= deadline:
        raise _OutOfTime


def _table(proc: Path, deadline: float, clock: Callable[[], float]) -> dict[int, _Proc]:
    table: dict[int, _Proc] = {}
    for entry in proc.iterdir():
        _in_time(deadline, clock)
        if not entry.name.isdigit():
            continue
        f = _fields(entry / "stat")
        try:
            table[int(entry.name)] = _Proc(
                int(f[1]), int(f[11]) + int(f[12]), int(f[13]) + int(f[14]), int(f[19])
            )
        except (IndexError, ValueError):
            continue
    return table


def _tree(pid: int, kids: Mapping[int, list[int]], seen: set[int]) -> list[int]:
    """*pid* and everything under it that is not in *seen* yet; adds them to *seen*."""
    found: list[int] = []
    queue = [pid]
    while queue:
        one = queue.pop()
        if one in seen:
            continue
        seen.add(one)
        found.append(one)
        queue.extend(kids.get(one, ()))
    return found


def _ours(proc: Path, pid: int) -> bool:
    try:
        return (proc / str(pid)).stat().st_uid == os.getuid()
    except OSError:
        return False


def log_of(proc: Path, pid: int) -> str | None:
    """The runner log this process writes to, or ``None``."""
    for fd in ("1", "2"):
        try:
            target = os.readlink(proc / str(pid) / "fd" / fd)
        except OSError:
            continue
        if _LOG_RE.fullmatch(os.path.basename(target)):
            return target
    return None


def session_of(proc: Path, pid: int) -> str | None:
    """The session id in the name of this process's runner log, or ``None``."""
    match = _LOG_RE.fullmatch(os.path.basename(log_of(proc, pid) or ""))
    return match.group(1) if match else None


def threads_by_cpu(
    proc: Path,
    pid: int,
    deadline: float = float("inf"),
    clock: Callable[[], float] = time.monotonic,
) -> list[tuple[int, int, int]]:
    """``(thread id, user ticks, system ticks)``, busiest over its lifetime first."""
    rows: list[tuple[int, int, int]] = []
    try:
        tasks = list((proc / str(pid) / "task").iterdir())
    except OSError:
        return rows
    for task in tasks:
        if clock() >= deadline:
            break
        f = _fields(task / "stat")
        try:
            rows.append((int(task.name), int(f[11]), int(f[12])))
        except (IndexError, ValueError):
            continue
    rows.sort(key=lambda row: (-(row[1] + row[2]), row[0]))
    return rows


def dump_text(
    proc: Path,
    pid: int,
    session: str | None,
    *,
    runner: Any,
    when: datetime,
    ticks_per_s: int,
    deadline: float,
    clock: Callable[[], float] = time.monotonic,
    window: Mapping[int, int] | None = None,
) -> tuple[str, int | None]:
    """The evidence for one spinner, and ``py-spy``'s exit status (``None`` if it did not
    run). A tool that fails is written down, never raised."""

    def tool(argv: list[str], limit: float) -> tuple[str, int | None]:
        left = min(limit, deadline - clock())
        if left <= 0:
            return "skipped: this pass ran out of time for dumps", None
        try:
            done = runner.run(argv, left)
        except Exception as exc:  # noqa: BLE001 (the other parts of the dump must still land)
            return f"failed to run: {exc.__class__.__name__}", None
        out = done.out[:DUMP_TEXT_MAX]
        if done.returncode == 0:
            return out, 0
        why = {124: "timed out", 127: "not found or not runnable"}.get(done.returncode, "failed")
        text = f"{argv[0]} {why} (exit {done.returncode})\n{done.err[:4000]}{out}"
        return text, done.returncode

    top, _ = tool(["top", "-H", "-b", "-n1", "-p", str(pid)], TOP_TIMEOUT_S)
    rows = threads_by_cpu(proc, pid, deadline, clock)
    if window is None:
        heading = (
            "threads by CPU time, lifetime ticks (no window baseline yet) "
            "(thread id, lifetime user seconds, lifetime system seconds)"
        )
        lines = [
            f"{tid:>10} {user / ticks_per_s:>12.1f} {system / ticks_per_s:>12.1f}"
            for tid, user, system in rows
        ]
    else:
        heading = (
            "threads by CPU time in the window (thread id, seconds in the window, "
            "lifetime user seconds, lifetime system seconds)"
        )
        lines = [
            f"{tid:>10} {window.get(tid, 0) / ticks_per_s:>12.1f} "
            f"{user / ticks_per_s:>12.1f} {system / ticks_per_s:>12.1f}"
            for tid, user, system in sorted(rows, key=lambda row: -window.get(row[0], 0))
        ]
    threads = "\n".join(lines)
    stacks, status = tool(["py-spy", "dump", "--nonblocking", "--pid", str(pid)], PYSPY_TIMEOUT_S)
    text = (
        f"Spinning runner, pid {pid}, session {session or 'unknown'}, "
        f"taken {when:%Y-%m-%d %H:%M:%S} UTC. Nothing was killed or restarted.\n\n"
        f"== top -H ==\n{top}\n"
        f"== {heading} ==\n{threads}\n\n"
        f"== py-spy dump ==\n{stacks}\n"
    )
    return text, status


def write_dump(
    folder: Path, name: str, pid: int, text: str, again: str | None = None
) -> str | None:
    """Write *text* to a file only this user can read; its name, or ``None``. A new file,
    unless *again* names this spinner's own file from an earlier try."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW
    names = (again,) if again else (f"{name}.txt", f"{name}-{pid}.txt")
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        for candidate in names:
            try:
                fd = os.open(
                    folder / candidate, flags | (os.O_TRUNC if again else os.O_EXCL), 0o600
                )
            except FileExistsError:
                continue
            with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as handle:
                handle.write(text)
            return candidate
    except OSError:
        return None
    return None


def prune_dumps(
    folder: Path,
    now: float,
    deadline: float = float("inf"),
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Remove this module's dump files older than 14 days; nothing else, and no links."""
    try:
        entries = list(folder.iterdir())
    except OSError:
        return
    for entry in entries:
        if clock() >= deadline:
            return
        if not _DUMP_RE.fullmatch(entry.name):
            continue
        try:
            found = entry.lstat()
            if stat.S_ISREG(found.st_mode) and now - found.st_mtime > KEEP_DUMPS_S:
                entry.unlink()
        except OSError:
            continue


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _ticks(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str) and isinstance(v, int) for k, v in value.items()
    )


def _window(now: Mapping[str, int], then: Mapping[str, int]) -> dict[int, int]:
    """Ticks each thread used since the sample *then*, which holds every thread of that time."""
    return {int(tid): max(0, ticks - then.get(tid, 0)) for tid, ticks in now.items()}


def _oldest_threads(samples: list[Any]) -> dict[str, int]:
    """The per-thread counters of the first sample that kept them."""
    return next((s[3] for s in samples if s[3]), {})


def _written_at(name: str) -> float:
    """When the dump file *name* (one of ours) was started."""
    match = _DUMP_RE.fullmatch(name)
    try:
        when = datetime.strptime(match.group(1) if match else "", "%Y%m%dT%H%M%S%z")
    except ValueError:
        return 0.0
    return when.timestamp()


def _due(entry: Mapping[str, Any], stamp: float) -> bool:
    dumped_at = entry.get("dumped_at")
    return dumped_at is None or stamp - dumped_at >= REDUMP_S


def _room(deadline: float, clock: Callable[[], float]) -> bool:
    """A dump starts only with time for both tools; otherwise it waits a pass."""
    return deadline - clock() >= TOP_TIMEOUT_S + PYSPY_TIMEOUT_S


def _thread_ticks(
    proc: Path, pid: int, deadline: float, clock: Callable[[], float]
) -> dict[str, int]:
    return {
        str(tid): user + system for tid, user, system in threads_by_cpu(proc, pid, deadline, clock)
    }


def _dump(
    proc: Path,
    pid: int,
    entry: dict[str, Any],
    saved: object,
    *,
    folder: Path,
    stamp: float,
    runner: Any,
    hz: int,
    deadline: float,
    clock: Callable[[], float],
    window: Mapping[int, int] | None,
) -> None:
    """Try once for this spinner's dump, and note the try in *entry* and at once in *saved*,
    the caller's own copy of the last pass, so it holds even if this pass then fails."""
    # A spinner keeps to one file for a day, also across a cool-off; after that, a new one.
    if "tries" not in entry and stamp - _written_at(entry.get("retry", "")) >= REDUMP_S:
        entry.pop("retry", None)
    session = session_of(proc, pid)
    when = datetime.fromtimestamp(stamp, UTC)
    text, status = dump_text(
        proc,
        pid,
        session,
        runner=runner,
        when=when,
        ticks_per_s=hz,
        deadline=deadline,
        clock=clock,
        window=window,
    )
    stem = f"{session or f'pid{pid}'}-{when:%Y%m%dT%H%M%SZ}"
    name = write_dump(folder, stem, pid, text, entry.get("retry"))
    if name:
        entry["dump"] = entry["retry"] = name
        entry["stacks"] = status == 0
    entry["tries"] = entry.get("tries", 0) + 1
    # A timeout, a tool that did not run or a failed write is tried again.
    answered = name is not None and status not in (None, 124)
    if answered or entry["tries"] >= DUMP_TRIES:
        entry["dumped_at"] = stamp
        entry.pop("tries")
        entry.pop("retry", None)
    if isinstance(saved, dict):
        for field in ("dump", "retry", "stacks", "tries", "dumped_at"):
            if field in entry:
                saved[field] = entry[field]
            else:
                saved.pop(field, None)


def _children(proc: Path, pid: int) -> list[int]:
    """The kernel's list of this process's children, without reading every process."""
    try:
        tasks = list((proc / str(pid) / "task").iterdir())
    except OSError:
        return []
    return [int(n) for task in tasks for n in _text(task / "children").split() if n.isdigit()]


def _under_now(
    proc: Path,
    pid: int,
    entry: Mapping[str, Any],
    deadline: float,
    clock: Callable[[], float],
) -> int | None:
    """What :func:`_under` would count for the runner *pid*, read from only its own processes:
    its children, the harnesses kept from the last pass, and any on its log that its zygote
    lists now. ``None`` when the pass ran out of time."""
    f = _fields(proc / str(pid) / "stat")
    try:
        parent, total = int(f[1]), int(f[13]) + int(f[14]) + entry.get("retired", 0)
    except (IndexError, ValueError):
        return None
    queue = _children(proc, pid)
    for key, ticks in entry.get("beside", {}).items():
        number, _, start = key.partition(":")
        if not number.isdigit():
            continue
        found = _fields(proc / number / "stat")
        if len(found) > 19 and found[19] == start:
            queue.append(int(number))
        else:
            total += ticks
    if log := log_of(proc, pid):
        queue.extend(p for p in _children(proc, parent) if log_of(proc, p) == log)
    seen = {pid}
    while queue:
        if clock() >= deadline:
            return None
        one = queue.pop()
        if one in seen:
            continue
        seen.add(one)
        found = _fields(proc / str(one) / "stat")
        try:
            total += sum(int(v) for v in (found[11], found[12], found[13], found[14]))
        except (IndexError, ValueError):
            continue
        queue.extend(_children(proc, one))
    return total


def _dump_waiting(
    proc: Path,
    before: Mapping[str, Any],
    *,
    folder: Path,
    stamp: float,
    pct: float,
    minutes: int,
    runner: Any,
    hz: int,
    deadline: float,
    clock: Callable[[], float],
) -> set[str]:
    """Before the scan, dump the runners an earlier pass flagged that are still due one and
    still busy. Returns the keys tried."""
    tried: set[str] = set()
    for key, saved in before.items():
        entry = _clean(saved)
        if "hot_since" not in entry or not _due(entry, stamp):
            continue
        if not _room(deadline, clock):
            break
        number, _, start = str(key).partition(":")
        if not number.isdigit():
            continue
        pid = int(number)
        f = _fields(proc / number / "stat")
        try:
            own, found_start = int(f[11]) + int(f[12]), f[19]
        except (IndexError, ValueError):
            continue
        if found_start != start or not _ours(proc, pid):
            continue
        if ZYGOTE_MODULE not in _text(proc / number / "cmdline").split("\0"):
            continue
        old = [s for s in entry["samples"] if s[0] <= stamp - minutes * 60]
        if not old:
            continue
        then, then_own, then_under = old[-1][:3]
        per_pct = 100.0 / hz / (stamp - then)
        if (own - then_own) * per_pct <= pct:
            continue
        under = _under_now(proc, pid, entry, deadline, clock)
        if under is None or max(0, under - then_under) * per_pct >= IDLE_CHILDREN_PCT:
            continue
        baseline = _oldest_threads(entry["samples"][len(old) - 1 :])
        threads = _thread_ticks(proc, pid, deadline, clock)
        window = _window(threads, baseline) if baseline else None
        _dump(
            proc,
            pid,
            entry,
            saved,
            folder=folder,
            stamp=stamp,
            runner=runner,
            hz=hz,
            deadline=deadline,
            clock=clock,
            window=window,
        )
        tried.add(key)
    return tried


def _clean(saved: object) -> dict[str, Any]:
    """A saved entry with everything of the wrong shape dropped, so bad state heals."""
    saved = saved if isinstance(saved, dict) else {}
    samples = saved.get("samples")
    samples = samples if isinstance(samples, list) else []
    entry: dict[str, Any] = {
        "samples": [
            # The first version saved no per-thread counters.
            s if len(s) == 4 else [*s, {}]
            for s in samples
            if isinstance(s, list)
            and len(s) in (3, 4)
            and all(_number(v) for v in s[:3])
            and (len(s) == 3 or _ticks(s[3]))
        ]
    }
    for name in ("hot_since", "dumped_at"):
        if _number(saved.get(name)):
            entry[name] = saved[name]
    for name in ("tries", "retired"):
        if isinstance(saved.get(name), int):
            entry[name] = saved[name]
    for name in ("dump", "retry"):
        if isinstance(saved.get(name), str) and _DUMP_RE.fullmatch(saved[name]):
            entry[name] = saved[name]
    if isinstance(saved.get("stacks"), bool):
        entry["stacks"] = saved["stacks"]
    if _ticks(saved.get("beside")):
        entry["beside"] = saved["beside"]
    # The first version kept no "retry": its tries all went into the file in "dump". Only an
    # entry with its short samples is one; later, "dump" may name an older day's good file.
    first = any(isinstance(s, list) and len(s) == 3 for s in samples)
    if first and "tries" in entry and "dump" in entry and "dumped_at" not in entry:
        entry.setdefault("retry", entry["dump"])
    return entry


def check(
    proc: Path,
    previous: object,
    *,
    stamp: float,
    pct: float,
    minutes: int,
    dump_dir: str,
    runner: Any,
    ticks_per_s: int | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[list[box_health.Spinner], dict[str, Any]]:
    """One pass: the spinning runners, and the counters to hand to the next pass.

    A runner is spinning when, since the newest sample at least *minutes* old, it used more
    than *pct* percent of one core and its children together under 5. A harness the zygote
    forked for a runner is not its child in ``/proc``, so the later processes on a runner's
    log count as its children too, and what one had used stays counted after it exits. A
    process with no sample that old (a young one, or a first pass) is never flagged. Only
    this user's processes are read. An empty *dump_dir* writes and removes nothing.
    """
    hz = ticks_per_s or os.sysconf("SC_CLK_TCK")
    before = previous if isinstance(previous, dict) else {}
    started = clock()
    deadline = started + PASS_BUDGET_S
    tried: set[str] = set()
    state: dict[str, Any] = {}
    hot: list[tuple[int, dict[str, Any], float, dict[int, int], int | None]] = []
    spinners: list[box_health.Spinner] = []
    folder = Path(dump_dir) if dump_dir else None
    try:
        if folder is not None:
            tried = _dump_waiting(
                proc,
                before,
                folder=folder,
                stamp=stamp,
                pct=pct,
                minutes=minutes,
                runner=runner,
                hz=hz,
                deadline=deadline,
                clock=clock,
            )
            if tried:
                deadline = started + HARD_BUDGET_S
        table = _table(proc, deadline, clock)
        kids: dict[int, list[int]] = {}
        for pid, row in table.items():
            kids.setdefault(row.ppid, []).append(pid)
        found: list[int] = []
        logs: dict[str, list[int]] = {}
        """Each runner log's processes, the oldest (the runner) first."""
        for pid in sorted(table, key=lambda pid: (table[pid].start, pid)):
            _in_time(deadline, clock)
            if not _ours(proc, pid):
                continue
            if ZYGOTE_MODULE not in _text(proc / str(pid) / "cmdline").split("\0"):
                continue
            found.append(pid)
            if log := log_of(proc, pid):
                logs.setdefault(log, []).append(pid)
        beside = {pids[0]: pids[1:] for pids in logs.values()}
        for pid in found:
            _in_time(deadline, clock)
            row = table[pid]
            key = f"{pid}:{row.start}"
            entry = _clean(before.get(key))
            samples = [s for s in entry["samples"] if s[0] < stamp]
            own = row.own
            under, counted = _under(proc, pid, table, kids, beside.get(pid, []), entry)
            threads = _thread_ticks(proc, pid, deadline, clock)
            cutoff = stamp - minutes * 60
            old = [i for i, s in enumerate(samples) if s[0] <= cutoff]
            spinning = False
            if old:
                samples = samples[old[-1] :]
                then, then_own, then_under = samples[0][:3]
                per_pct = 100.0 / hz / (stamp - then)
                spinning = (own - then_own) * per_pct > pct and max(
                    0, under - then_under
                ) * per_pct < IDLE_CHILDREN_PCT
            kept: dict[str, int] = {}
            spacing = minutes * 60 / THREAD_SNAPSHOTS
            if not any(s[3] and s[0] > stamp - spacing for s in samples):
                kept = threads
            entry["samples"] = [*samples, [stamp, own, under, kept]]
            entry["beside"] = counted
            state[key] = entry
            if not spinning:
                entry.pop("hot_since", None)
                if old:
                    # Cooled off: the next spin has all its tries again.
                    entry.pop("tries", None)
                continue
            since = entry.setdefault("hot_since", samples[0][0])
            baseline = _oldest_threads(samples)
            window = _window(threads, baseline) if baseline else None
            busiest = max(window, key=lambda tid: (window[tid], -tid)) if window else None
            hot.append((pid, entry, since, window, busiest))
        for pid, entry, since, window, busiest in hot:
            _in_time(deadline, clock)
            key = f"{pid}:{table[pid].start}"
            if folder is not None and key not in tried and _due(entry, stamp):
                if _room(deadline, clock):
                    _dump(
                        proc,
                        pid,
                        entry,
                        before.get(key),
                        folder=folder,
                        stamp=stamp,
                        runner=runner,
                        hz=hz,
                        deadline=deadline,
                        clock=clock,
                        window=window,
                    )
            spinners.append(
                box_health.Spinner(
                    pid=pid,
                    session_id=session_of(proc, pid),
                    # The wall clock can step back past the first flag.
                    minutes=max(0, int((stamp - since) // 60)),
                    hot_tid=busiest,
                    dump=entry.get("dump"),
                    stacks=bool(entry.get("stacks")),
                    retrying=folder is not None and ("tries" in entry or "dumped_at" not in entry),
                )
            )
        if folder is not None:
            prune_dumps(folder, stamp, deadline, clock)
    except _OutOfTime:
        table = {}
    # A saved entry outlives a failed read, and a pass cut short; it goes with its process.
    for key, saved in before.items():
        pid_text, _, start = str(key).partition(":")
        if key in state or not pid_text.isdigit():
            continue
        row_now = table.get(int(pid_text))
        unread = row_now is None and (proc / pid_text).exists()
        if unread or (row_now is not None and str(row_now.start) == start):
            state[key] = saved
    return spinners[:MAX_SPINNERS], state


def _under(
    proc: Path,
    pid: int,
    table: Mapping[int, _Proc],
    kids: Mapping[int, list[int]],
    beside: list[int],
    entry: dict[str, Any],
) -> tuple[int, dict[str, int]]:
    """CPU ticks of everything under the runner *pid*, live or gone, and what each process
    tree beside it has used, to carry to the next pass. Adds what an exited one had used to
    ``entry["retired"]``.

    Known limit: a harness that starts and exits between two passes is not counted (the zygote
    reaps it, and its counter does not say which session it was). That can only cause an extra
    alert, never hide a spinner."""
    seen: set[int] = set()
    own_tree = _tree(pid, kids, seen)
    total = table[pid].reaped + sum(table[p].own + table[p].reaped for p in own_tree if p != pid)
    last: dict[str, int] = entry.get("beside", {})
    alive: list[int] = []
    counted: dict[str, int] = {}
    for key, ticks in last.items():
        number, _, start = key.partition(":")
        if not number.isdigit():
            continue
        row = table.get(int(number))
        if row is not None and str(row.start) == start:
            alive.append(int(number))
        elif row is None and (proc / number).exists():
            counted[key] = ticks
            total += ticks
        else:
            entry["retired"] = entry.get("retired", 0) + ticks
    candidates = [p for p in dict.fromkeys([*beside, *alive]) if p not in seen]
    # A candidate under another one is part of that tree, not a tree of its own.
    inner = {p for top in candidates for p in _tree(top, kids, set())[1:]}
    for top in candidates:
        if top in inner:
            continue
        ticks = sum(table[p].own + table[p].reaped for p in _tree(top, kids, seen))
        counted[f"{top}:{table[top].start}"] = ticks
        total += ticks
    return total + entry.get("retired", 0), counted
