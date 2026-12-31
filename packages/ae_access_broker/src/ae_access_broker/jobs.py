"""Check, run, windows, caps and the lock (contract version 1, 2026-12-24)."""

from __future__ import annotations

import contextlib
import logging
import re
import secrets
import time
from collections.abc import Callable, Iterator
from typing import Any

from .azcalls import TIMEOUT_S, Azure, CloudError
from .config import Config
from .store import Store, StoreError

log = logging.getLogger("broker")

WINDOW_S = 60 * 60
WINDOW_RESTARTS = 5
GAP_S = 120
JOB_CAP = 10
RESTART_CAP = 10
KEEP_S = 90 * 86400
LOG_ROWS = 200

# Time of one request, all of it under the 230 s function timeout (host.json). One table call is at
# most 9 s (wiring.py: two tries of 2 + 2 s and 1 s between them); Store.update is two calls.
#   before the run's clock starts: window read (2), claim (1), 3 calls       + 27 s
#   no Azure call starts after RUN_BUDGET_S                                    65 s
#   the call that started just before it: TIMEOUT_S + one token (15 s)       + 35 s
#   the table calls after it, worst for a window restart, 11 calls           + 99 s
#     step (2), second restart mark (3), unlock (2), finish (2), window read (2)
#     (store_key makes 9 of them: no window read)
#   total                                                                     226 s
# A compare-and-swap lost to another writer repeats its two calls; that is not counted. The socket
# timeout is per read, so a trickled answer could outlast it. In both cases the function timeout
# ends the request and the timer marks the run unknown.
FUNCTION_TIMEOUT_S = 230
RUN_BUDGET_S = 65
assert 3 * 9 + RUN_BUDGET_S + TIMEOUT_S + 15 + 11 * 9 < FUNCTION_TIMEOUT_S
STALE_S = FUNCTION_TIMEOUT_S + 60  # a run still ``running`` after this has crashed
LOCK_S = STALE_S

_NUMBER = re.compile(r"[0-9]{1,12}")
_VERSION = re.compile(r"[0-9a-f]{32}")


class Refused(Exception):
    """A refusal with a contract code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def run_record(run_id: str, row: dict) -> dict:
    ended = row.get("ended_at")
    return {
        "run_id": run_id,
        "card_id": row["card_id"],
        "job": row["job"],
        "state": row["state"],
        "code": row.get("code"),
        "steps": [s for s in row.get("steps", "").split(",") if s],
        "at": int(row["at"]),
        "ended_at": None if ended is None else int(ended),
    }


def window_record(window_id: str, row: dict) -> dict:
    ended = row.get("ended_at")
    return {
        "window_id": window_id,
        "card_id": row["card_id"],
        "state": row["state"],
        "opened_at": int(row["at"]),
        "expires_at": int(row["expires_at"]),
        "ended_at": None if ended is None else int(ended),
        "ended_by": row.get("ended_by"),
        "restarts": int(row["restarts"]),
    }


class Progress:
    """One run's confirmed steps, and whether a write is in the air."""

    def __init__(self, broker: Broker, run_id: str):
        self.broker, self.run_id = broker, run_id
        self.started = broker.clock()
        self.steps: list[str] = []
        self.writing = False

    def in_time(self) -> None:
        if self.broker.clock() - self.started > RUN_BUDGET_S:
            raise Refused("timeout")

    def write(self, step: str, call: Callable[[], None]) -> None:
        self.in_time()
        self.writing = True
        try:
            call()
        except CloudError as e:
            self.writing = e.maybe_applied
            raise
        self.writing = False
        self.steps.append(step)
        self.broker.store.update(
            "run", self.run_id, lambda row: {**row, "steps": ",".join(self.steps)}
        )


class Broker:
    def __init__(
        self, config: Config, store: Store, azure: Azure, clock: Callable[[], float] = time.time
    ):
        self.config, self.store, self.azure, self.clock = config, store, azure, clock

    def _now(self) -> float:
        return float(int(self.clock()))

    # ---- the request's shape against the lists -----------------------------------------
    def target(self, job: str, params: Any) -> str:
        """The listed name a job acts on. Refuses before any run_id is claimed."""
        keys = {"store_key": {"secret"}, "set_limit": {"setting", "value"}, "restart": set()}
        if job not in keys or not isinstance(params, dict) or set(params) != keys[job]:
            raise Refused("bad_request")
        if job == "restart":
            return self.config.app_name
        if job == "store_key":
            if params["secret"] not in self.config.secrets:
                raise Refused("not_listed")
            return params["secret"]
        limit = self.config.limit(params["setting"])
        if limit is None:
            raise Refused("not_listed")
        if type(params["value"]) is not int:
            raise Refused("not_a_number")
        if not limit.min <= params["value"] <= limit.max:
            raise Refused("out_of_range")
        return limit.setting

    def _current(self, setting: str) -> str | None:
        is_set, value = self.azure.read_setting(setting)
        if not is_set:
            return None
        if not isinstance(value, str) or not _NUMBER.fullmatch(value):
            raise Refused("not_a_number")
        return value

    def check(self, job: str, params: Any) -> dict:
        target = self.target(job, params)
        if job == "store_key":
            version, updated, _ = self.azure.read_secret(target)
            return {"source_version": version, "source_updated_at": updated}
        if job == "set_limit":
            return {"value": self._current(target)}
        return {}

    # ---- the lock and the caps ---------------------------------------------------------
    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """One thing at a time per app. A crashed holder's lock expires."""
        owner, now = secrets.token_hex(16), self._now()
        mine = {"owner": owner, "until": now + LOCK_S}
        if not self.store.create("lock", "app", mine):
            row = self.store.update("lock", "app", lambda r: mine if r["until"] <= now else None)
            if row is None or row["owner"] != owner:
                raise Refused("busy")
        try:
            yield
        finally:
            try:
                self.store.update(
                    "lock",
                    "app",
                    lambda r: {**r, "until": 0.0} if r["owner"] == owner else None,
                )
            except Exception as e:  # noqa: BLE001 (the lock expires by itself)
                log.warning("unlock failed: %s", type(e).__name__)

    def _count(self, kind: str, cap: int) -> None:
        """Count one against today's (UTC) cap before the work starts."""
        now = self._now()
        key = f"{int(now // 86400)}-{kind}"
        if self.store.create("cap", key, {"n": 1, "at": now}):
            return
        counted = False

        def add(row: dict) -> dict | None:
            nonlocal counted
            counted = row["n"] < cap
            return {**row, "n": row["n"] + 1} if counted else None

        self.store.update("cap", key, add)
        if not counted:
            raise Refused("cap_reached")

    def _restarted_now(self) -> None:
        row = {"when": self._now()}
        if not self.store.create("meta", "restart", row):
            self.store.update("meta", "restart", lambda _: row)

    def _send_restart(self, p: Progress, call: Callable[[], None]) -> None:
        """The caller has marked already, for a crash. Mark again once the call has ended, so the
        gap counts from the restart and not from the calls before it."""
        try:
            p.write("restarted", call)
        finally:
            try:
                self._restarted_now()
            except Exception as e:  # noqa: BLE001 (the earlier mark stands; keep the outcome)
                log.warning("restart mark failed: %s", type(e).__name__)

    # ---- runs --------------------------------------------------------------------------
    def get_run(self, run_id: str) -> dict:
        row = self.store.get("run", run_id)
        if row is None:
            raise Refused("not_found")
        return run_record(run_id, row)

    def _claim(self, run_id: str, card_id: str, job: str, target: str) -> dict | None:
        """The new row, or None when the run_id is already taken."""
        row = {
            "card_id": card_id,
            "job": job,
            "target": target,
            "state": "running",
            "steps": "",
            "at": self._now(),
        }
        return row if self.store.create("run", run_id, row) else None

    def _execute(self, run_id: str, claimed: dict, work: Callable[[Progress], None]) -> dict:
        """Run ``work`` under the lock and record how it ended. A crash leaves ``running``."""
        progress = Progress(self, run_id)
        state, code = "done", None
        try:
            with self.lock():
                work(progress)
        except Refused as e:
            state, code = "refused", e.code
        except CloudError as e:
            landed = e.maybe_applied and progress.writing
            state, code = "unknown" if landed else "refused", e.code
        except Exception as e:  # noqa: BLE001 (log the class only; the record says how far it got)
            log.warning("run failed: %s", type(e).__name__)
            state, code = ("unknown" if progress.writing else "failed"), "azure_down"
        if progress.steps and state in ("refused", "failed"):
            state = "partial"
        end = {
            "state": state,
            "code": code,
            "steps": ",".join(progress.steps),
            "ended_at": self._now(),
        }
        try:
            row = self.store.update(
                "run", run_id, lambda r: {**r, **end} if r["state"] == "running" else None
            )
        except StoreError as e:
            log.warning("finish failed: %s", type(e).__name__)
            row = None
        if row is None:  # not confirmed: answer what this run saw
            row = {**claimed, **end}
            if progress.steps or progress.writing:
                row.update(state="unknown", code=code or "azure_down")
        return run_record(run_id, row)

    def run(self, run_id: str, card_id: str, job: str, params: Any, expect: Any) -> dict:
        if job not in ("store_key", "set_limit"):
            raise Refused("bad_request")
        target = self.target(job, params)
        if not _expect_ok(job, expect):
            raise Refused("bad_request")
        claimed = self._claim(run_id, card_id, job, target)
        if claimed is None:
            return self.get_run(run_id)

        def store_key(p: Progress) -> None:
            self._count("jobs", JOB_CAP)
            self._count("restarts", RESTART_CAP)
            p.in_time()
            version, updated, value = self.azure.read_secret(target)
            if {"source_version": version, "source_updated_at": updated} != expect:
                raise Refused("changed")
            p.write("stored", lambda: self.azure.store_secret(target, value))
            p.write("reloaded", self.azure.reload_references)
            self._restarted_now()
            self._send_restart(p, self.azure.restart)

        def set_limit(p: Progress) -> None:
            self._count("jobs", JOB_CAP)
            p.in_time()
            try:
                current = self._current(target)
            except Refused:
                raise Refused("changed") from None
            if current != expect["value"]:
                raise Refused("changed")
            new = str(params["value"])
            p.write("changed_setting", lambda: self.azure.change_setting(target, new))

        return self._execute(run_id, claimed, store_key if job == "store_key" else set_limit)

    # ---- windows -----------------------------------------------------------------------
    def _window(self, window_id: str) -> dict | None:
        """The window as it stands: one past ``expires_at`` is ended on every read."""
        now = self._now()

        def expire(row: dict) -> dict | None:
            if row["state"] != "open" or now < row["expires_at"]:
                return None
            return {**row, "state": "ended", "ended_by": "expired", "ended_at": row["expires_at"]}

        return self.store.update("window", window_id, expire)

    def get_window(self, window_id: str) -> dict:
        row = self._window(window_id)
        if row is None:
            raise Refused("not_found")
        return window_record(window_id, row)

    def open_window(self, window_id: str, card_id: str) -> dict:
        if self.store.get("window", window_id) is not None:
            return self.get_window(window_id)
        with self.lock():
            if self.store.get("window", window_id) is not None:
                return self.get_window(window_id)
            for other, row in self.store.rows("window"):
                if row["state"] == "open" and self._window(other)["state"] == "open":
                    raise Refused("window_open")
            self._count("jobs", JOB_CAP)
            now = self._now()
            self.store.create(
                "window",
                window_id,
                {
                    "card_id": card_id,
                    "state": "open",
                    "at": now,
                    "expires_at": now + WINDOW_S,
                    "restarts": 0,
                },
            )
        return self.get_window(window_id)

    def close_window(self, window_id: str) -> dict:
        self.get_window(window_id)  # ends an expired one first
        now = self._now()
        self.store.update(
            "window",
            window_id,
            lambda r: (
                {**r, "state": "ended", "ended_by": "closed", "ended_at": now}
                if r["state"] == "open"
                else None
            ),
        )
        return self.get_window(window_id)

    def restart(self, window_id: str, run_id: str) -> dict:
        known = self.get_window(window_id)
        claimed = self._claim(run_id, known["card_id"], "restart", self.config.app_name)
        if claimed is None:
            return {"run": self.get_run(run_id), "window": self.get_window(window_id)}

        def work(p: Progress) -> None:
            nonlocal known
            row = self._window(window_id)
            known = window_record(window_id, row)
            if row["state"] != "open":
                raise Refused("window_closed")
            last = self.store.get("meta", "restart")
            if last is not None and self._now() - last["when"] < GAP_S:
                raise Refused("too_soon")
            p.in_time()
            bearer = self.azure.arm_token()
            self._count("restarts", RESTART_CAP)
            self._restarted_now()
            used = False

            def use(row: dict) -> dict | None:
                nonlocal used
                now = self._now()
                used = row["state"] == "open" and now < row["expires_at"]
                if not used:
                    return None
                row["restarts"] += 1
                if row["restarts"] >= WINDOW_RESTARTS:
                    row.update(state="ended", ended_by="used_up", ended_at=now)
                return row

            # The window's own row decides last: only the send follows.
            row = self.store.update("window", window_id, use)
            if row is not None:
                known = window_record(window_id, row)
            if not used:
                raise Refused("window_closed")
            self._send_restart(p, lambda: self.azure.restart(bearer))

        run = self._execute(run_id, claimed, work)
        try:
            window = self.get_window(window_id)
        except StoreError as e:
            log.warning("window read failed: %s", type(e).__name__)
            window = known
            if window["state"] == "open" and self._now() >= window["expires_at"]:
                window.update(state="ended", ended_by="expired", ended_at=window["expires_at"])
        return {"run": run, "window": window}

    # ---- the log and the timer ---------------------------------------------------------
    def log_rows(self, since: int) -> dict:
        rows = [
            {
                "kind": "run",
                "id": key,
                "card_id": r["card_id"],
                "job": r["job"],
                "target": r["target"],
                "state": r["state"],
                "at": int(r["at"]),
            }
            for key, r in self.store.rows("run", since)
        ]
        for key, r in self.store.rows("window", since):
            rows.append(
                {
                    "kind": "window",
                    "id": key,
                    "card_id": r["card_id"],
                    "job": "restart",
                    "target": self.config.app_name,
                    "state": self._window(key)["state"],
                    "at": int(r["at"]),
                }
            )
        rows.sort(key=lambda r: (r["at"], r["id"]))
        return {"rows": rows[:LOG_ROWS], "more": len(rows) > LOG_ROWS}

    def tidy(self) -> None:
        """The timer: crashed runs become unknown, expired windows end, old rows go."""
        now = self._now()
        for key, row in self.store.rows("run"):
            if row["state"] == "running" and now - row["at"] > STALE_S:
                self.store.update(
                    "run",
                    key,
                    lambda r: (
                        {**r, "state": "unknown", "code": "timeout", "ended_at": now}
                        if r["state"] == "running"
                        else None
                    ),
                )
        for key, row in self.store.rows("window"):
            if row["state"] == "open":
                self._window(key)
        for partition in ("run", "window", "cap"):
            for key, row in self.store.rows(partition):
                if now - row["at"] > KEEP_S:
                    self.store.delete(partition, key)


def _expect_ok(job: str, expect: Any) -> bool:
    if not isinstance(expect, dict):
        return False
    if job == "store_key":
        return (
            set(expect) == {"source_version", "source_updated_at"}
            and isinstance(expect["source_version"], str)
            and bool(_VERSION.fullmatch(expect["source_version"]))
            and type(expect["source_updated_at"]) is int
        )
    value = expect.get("value")
    return set(expect) == {"value"} and (
        value is None or (isinstance(value, str) and bool(_NUMBER.fullmatch(value)))
    )
