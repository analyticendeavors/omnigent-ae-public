"""Server side of the AI approval summary: validate, then ask the host bridge (2026-11-27).

``POST /v1/ae/approval-summary`` proxies to :mod:`ae_omni_policies.approval_summary_bridge`
over the Unix socket named by ``AE_APPROVAL_SUMMARY_SOCKET``. The server image has no
``claude`` binary, so the model runs on the host. A missing socket or a bridge that is down
is a 503 with a plain message, never a 500, and the answer never repeats the arguments.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

import httpx

_logger = logging.getLogger(__name__)

SOCKET_ENV = "AE_APPROVAL_SUMMARY_SOCKET"
MAX_TOOL = 120
MAX_LINE = 300
MAX_ARGS = 2000
TIMEOUT_S = 20.0

RATE_LIMIT_PER_MINUTE = 30
DAILY_CALL_CAP = 1000
DAY_S = 24 * 3600.0
MAX_USERS = 256

_transport: httpx.AsyncBaseTransport | None = None
# Per user: tokens left and the last top-up; the first call of the day window and the calls since.
_buckets: dict[str, tuple[float, float]] = {}
_daily: dict[str, tuple[float, int]] = {}


class SummaryUnavailable(Exception):
    """No summary could be made; the message is safe to show (no arguments)."""


def reset(transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Tests set the transport (``None`` is the real socket) and the limits start empty."""
    global _transport
    _transport = transport
    _buckets.clear()
    _daily.clear()


def _evict(entries: dict[str, Any]) -> None:
    while len(entries) >= MAX_USERS:
        del entries[min(entries, key=lambda who: entries[who][0 if entries is _daily else 1])]


def take_call(user: str | None, now: float | None = None) -> str | None:
    """Spend one call from the user's limits; the refusal message when one is used up.

    Every request counts, cache hits included: 30 a minute (refilled continuously) and 1,000
    a day per user, so one signed-in user cannot drain the host owner's Claude plan.
    """
    clock = time.monotonic() if now is None else now
    who = user or "local"
    if who not in _buckets:
        _evict(_buckets)
    tokens, stamp = _buckets.get(who, (float(RATE_LIMIT_PER_MINUTE), clock))
    tokens = min(
        float(RATE_LIMIT_PER_MINUTE), tokens + (clock - stamp) * RATE_LIMIT_PER_MINUTE / 60
    )
    if tokens < 1:
        _buckets[who] = (tokens, clock)
        return "Too many summary requests. Try again shortly."
    if who not in _daily:
        _evict(_daily)
    start, count = _daily.get(who, (clock, 0))
    if clock - start >= DAY_S:
        start, count = clock, 0
    if count >= DAILY_CALL_CAP:
        _daily[who] = (start, count)
        return "Your daily AI summary limit is used up. It resets within 24 hours."
    _buckets[who] = (tokens - 1, clock)
    _daily[who] = (start, count + 1)
    return None


def socket_path() -> str | None:
    path = os.environ.get(SOCKET_ENV, "").strip()
    return path if path.startswith("/") else None


def _client(timeout: float) -> httpx.AsyncClient:
    socket = socket_path()
    if socket is None:
        raise SummaryUnavailable("AI summaries are not set up on this server.")
    transport = _transport or httpx.AsyncHTTPTransport(uds=socket)
    return httpx.AsyncClient(transport=transport, timeout=timeout)


async def available() -> bool:
    if socket_path() is None:
        return False
    try:
        async with _client(2.0) as client:
            response = await client.get("http://summary/health")
        body = response.json()
        return (
            response.status_code == 200
            and isinstance(body, dict)
            and body.get("service") == "approval-summary"
        )
    except (httpx.HTTPError, ValueError, TypeError):
        return False


async def summarize(tool: str, line: str, args: str) -> str:
    try:
        async with _client(TIMEOUT_S) as client:
            response = await client.post(
                "http://summary/summarize", json={"tool": tool, "line": line, "args": args}
            )
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        _logger.warning("approval summary request failed: %s", type(exc).__name__)
        raise SummaryUnavailable("The summary service could not be reached.") from exc
    text = body.get("text") if isinstance(body, dict) else None
    if response.status_code != 200 or not isinstance(text, str) or not text.strip():
        _logger.warning("approval summary refused with status %s", response.status_code)
        raise SummaryUnavailable("The summary service could not make a summary.")
    return text
