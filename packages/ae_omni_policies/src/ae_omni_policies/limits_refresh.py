"""Server side of the plan limits "Refresh usage" button: ask the host bridge (2026-12-01).

``POST /v1/ae/limits/refresh`` proxies to :mod:`ae_omni_policies.limits_refresh_bridge` over
a Unix socket the server container mounts read-only, like the approval summary. The server
image has no ``claude`` binary and no logins, so the relay run happens on the host. A missing
socket, a bridge that is down and a run that outlasts the wait are each a 503 with a short
message, never a 500 and never a stack trace.
"""

from __future__ import annotations

import logging
import os

import httpx

_logger = logging.getLogger(__name__)

SOCKET_ENV = "AE_LIMITS_REFRESH_SOCKET"
DEFAULT_SOCKET = "/run/ae-limits-refresh/refresh.sock"
# The bridge stops a relay run at 120 s (ae-omnigent-limits.service allows the same 2 min) and
# needs a few seconds more to end its process group; this waits 10 s longer than that.
TIMEOUT_S = 130.0

_transport: httpx.AsyncBaseTransport | None = None


class RefreshUnavailable(Exception):
    """The refresh could not be asked; the message is safe to show."""


def reset(transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Tests set the transport (``None`` is the real socket)."""
    global _transport
    _transport = transport


def socket_path() -> str:
    path = os.environ.get(SOCKET_ENV, "").strip()
    return path if path.startswith("/") else DEFAULT_SOCKET


def _counts(raw: object) -> dict[str, int] | None:
    """``{read, skipped, unreadable}`` as ints, or ``None``; nothing else is passed on."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, int] = {}
    for key in ("read", "skipped", "unreadable"):
        value = raw.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            return None
        out[key] = value
    return out


async def refresh() -> tuple[bool, int, dict[str, int] | None]:
    """Run the host relay once; whether it passed, its exit status and its slot counts."""
    path = socket_path()
    if _transport is None and not os.path.exists(path):
        raise RefreshUnavailable("The refresh service is not set up on this server.")
    transport = _transport or httpx.AsyncHTTPTransport(uds=path)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT_S) as client:
            response = await client.post("http://refresh/refresh")
        body = response.json()
    except httpx.TimeoutException as exc:
        _logger.warning("limits refresh timed out")
        raise RefreshUnavailable("The refresh took too long. Try again shortly.") from exc
    except (httpx.HTTPError, ValueError) as exc:
        _logger.warning("limits refresh request failed: %s", type(exc).__name__)
        raise RefreshUnavailable("The refresh service could not be reached.") from exc
    counts = _counts(body.get("counts") if isinstance(body, dict) else None)
    ok = body.get("ok") if isinstance(body, dict) else None
    status = body.get("status") if isinstance(body, dict) else None
    if response.status_code != 200 or not isinstance(ok, bool) or not isinstance(status, int):
        _logger.warning("limits refresh refused with status %s", response.status_code)
        raise RefreshUnavailable("The refresh service could not run the refresh.")
    return ok, status, counts
