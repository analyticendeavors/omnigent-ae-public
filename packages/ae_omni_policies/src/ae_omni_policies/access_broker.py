"""The client of the access broker, the off-box service that runs listed jobs (2026-12-24).

The broker changes Azure; this process never does. Config: :data:`URL_ENV` (an https origin)
and :data:`KEY_ENV` (the box key). The feature is off unless both are there.

No redirect is followed, an answer over :data:`ANSWER_MAX` bytes is refused, and neither the key
nor a body is ever logged or put in an exception. A call whose answer never came raises
``BrokerError(UNSURE)``; the caller looks the id up and never sends the job again as a new one.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any
from urllib.parse import urlsplit

import httpx

_logger = logging.getLogger(__name__)

URL_ENV = "AE_ACCESS_BROKER_URL"
KEY_ENV = "AE_ACCESS_BROKER_KEY"
ANSWER_MAX = 64 * 1024
TIMEOUT_S = 30.0
#: Over the broker function's own limit, so a slow job is not taken for a lost one.
RUN_TIMEOUT_S = 240.0

#: The contract's codes. An error answer with one of these claimed no id.
CODES = frozenset(
    {
        "bad_request",
        "unauthorized",
        "not_found",
        "not_listed",
        "out_of_range",
        "not_a_number",
        "busy",
        "window_open",
        "window_closed",
        "changed",
        "cap_reached",
        "too_soon",
        "azure_refused",
        "azure_down",
        "timeout",
        "off",
    }
)
#: Ours: whether the broker got the request is not known.
UNSURE = "unsure"
#: Ours: the connection was never made, so nothing was sent.
NOT_REACHED = "not_reached"

_transport: httpx.AsyncBaseTransport | None = None


class BrokerError(Exception):
    """A code of :data:`CODES`, :data:`UNSURE` or :data:`NOT_REACHED`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def reset(transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Tests set a fake broker; ``None`` is the real network."""
    global _transport
    _transport = transport


def origin() -> str:
    """The broker's https origin, or ``""`` when unset or anything but an origin."""
    raw = os.environ.get(URL_ENV, "").strip().rstrip("/")
    try:
        parts = urlsplit(raw)
        parts.port  # noqa: B018 (raises on a port that is no number)
    except ValueError:
        return ""
    plain = parts.scheme == "https" and parts.hostname and "@" not in parts.netloc
    if not plain or parts.path or parts.query or parts.fragment:
        return ""
    return raw


def _key() -> str:
    key = os.environ.get(KEY_ENV, "").strip()
    return key if re.fullmatch(r"[!-~]+", key) else ""


def is_on() -> bool:
    return bool(origin() and _key())


async def call(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    timeout: float = TIMEOUT_S,
) -> dict[str, Any]:
    """The broker's 200 answer as an object, or :class:`BrokerError`."""
    base, key = origin(), _key()
    if not base or not key:
        raise BrokerError("off")
    status, raw = 0, bytearray()
    try:
        async with (
            httpx.AsyncClient(
                transport=_transport, timeout=timeout, follow_redirects=False
            ) as client,
            client.stream(
                method, base + path, json=body, headers={"Authorization": f"Bearer {key}"}
            ) as response,
        ):
            status = response.status_code
            async for chunk in response.aiter_bytes():
                raw += chunk
                if len(raw) > ANSWER_MAX:
                    raise BrokerError(UNSURE)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise BrokerError(NOT_REACHED) from None
    except BrokerError:
        _logger.warning("access broker %s %s: the answer is too large", method, path)
        raise
    except Exception as exc:  # noqa: BLE001 (the class only: its text can hold the request)
        _logger.warning("access broker %s %s failed: %s", method, path, type(exc).__name__)
        raise BrokerError(UNSURE) from None
    try:
        answer = json.loads(raw)
    except (ValueError, RecursionError):
        answer = None
    if status == 200 and isinstance(answer, dict):
        return answer
    code = answer.get("error") if isinstance(answer, dict) else None
    _logger.warning("access broker %s %s answered %s", method, path, status)
    # `timeout` is the one listed code that does not say the job never started.
    if 400 <= status < 600 and isinstance(code, str) and code in CODES and code != "timeout":
        raise BrokerError(code)
    raise BrokerError(UNSURE)
