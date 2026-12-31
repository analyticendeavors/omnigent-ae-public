"""The five kinds of Azure call the broker makes (measured 2026-12-24), behind one class.

Plain HTTPS with ``http.client``: it follows no redirect and retries nothing, so a write is sent
once. Errors carry a fixed code and whether the write may have landed, never a response body:
``appsettings/list`` answers EVERY setting value, and a vault error can echo what was sent."""

from __future__ import annotations

import http.client
import json
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from .config import Config

TIMEOUT_S = 20
MAX_ANSWER = 2 * 1024 * 1024
ARM = "https://management.azure.com"
ARM_VERSION = "2022-03-01"
VAULT_VERSION = "7.4"
ARM_SCOPE = "https://management.azure.com/.default"
_VERSION = re.compile(r"[0-9a-f]{32}")


def vault_scope(vault_url: str) -> str:
    """The token scope of a vault address that config.py accepted: its host without the name."""
    return f"https://{urlsplit(vault_url).hostname.split('.', 1)[1]}/.default"


class CloudError(Exception):
    """``code`` is azure_refused, azure_down or timeout. ``maybe_applied`` is True when the
    request left and no clear answer came back."""

    def __init__(self, code: str, *, maybe_applied: bool = False):
        super().__init__(code)
        self.code = code
        self.maybe_applied = maybe_applied


Transport = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]


def https(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
    parts = urlsplit(url)
    conn = http.client.HTTPSConnection(parts.hostname, 443, timeout=TIMEOUT_S)
    try:
        try:
            conn.connect()
        except TimeoutError:
            raise CloudError("timeout") from None
        except OSError:
            raise CloudError("azure_down") from None
        try:
            conn.request(method, f"{parts.path}?{parts.query}", body=body, headers=headers)
            answer = conn.getresponse()
            data = answer.read(MAX_ANSWER + 1)
        except TimeoutError:
            raise CloudError("timeout", maybe_applied=True) from None
        except (OSError, http.client.HTTPException):
            raise CloudError("azure_down", maybe_applied=True) from None
        if len(data) > MAX_ANSWER:
            raise CloudError("azure_down", maybe_applied=True)
        return answer.status, data
    finally:
        conn.close()


class Azure:
    def __init__(self, config: Config, token: Callable[[str], str], transport: Transport = https):
        self._c = config
        self._token = token
        self._send = transport

    def _bearer(self, scope: str) -> str:
        try:
            return self._token(scope)
        except Exception:  # noqa: BLE001 (any identity failure: nothing was sent)
            raise CloudError("azure_down") from None

    def arm_token(self) -> str:
        """Fetch the token alone, so nothing slow sits between a last check and the send."""
        return self._bearer(ARM_SCOPE)

    def _call(
        self, method: str, url: str, scope: str, body: Any = None, bearer: str | None = None
    ) -> bytes:
        bearer = bearer or self._bearer(scope)
        headers = {"Authorization": f"Bearer {bearer}", "Accept": "application/json"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        status, answer = self._send(method, url, headers, data)
        if status in (200, 201, 204):
            return answer
        if 200 <= status < 300:  # 202: accepted, not done
            raise CloudError("timeout", maybe_applied=True)
        if status >= 500 or status == 408:
            raise CloudError("azure_down", maybe_applied=True)
        raise CloudError("azure_refused")

    def _arm(self, method: str, path: str, body: Any = None, bearer: str | None = None) -> bytes:
        url = f"{ARM}{self._c.app_id}/{path}?api-version={ARM_VERSION}"
        return self._call(method, url, ARM_SCOPE, body, bearer)

    def read_secret(self, name: str) -> tuple[str, int, str]:
        """(version, updated, value) of the latest version in the source vault."""
        url = f"{self._c.source_url}/secrets/{name}?api-version={VAULT_VERSION}"
        raw = self._call("GET", url, vault_scope(url))
        try:
            got = json.loads(raw)
            version = got["id"].rsplit("/", 1)[1]
            updated, value = got["attributes"]["updated"], got["value"]
            if not _VERSION.fullmatch(version) or type(updated) is not int:
                raise ValueError
            if not isinstance(value, str) or not value:
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            raise CloudError("azure_down") from None
        return version, updated, value

    def read_setting(self, name: str) -> tuple[bool, Any]:
        """(set, value) of one setting. Every other value is dropped here."""
        raw = self._arm("POST", "config/appsettings/list")
        try:
            found = {
                k: v for k, v in json.loads(raw)["properties"].items() if k.lower() == name.lower()
            }
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise CloudError("azure_down") from None
        return (True, next(iter(found.values()))) if found else (False, None)

    def store_secret(self, name: str, value: str) -> None:
        url = f"{self._c.target_url}/secrets/{name}?api-version={VAULT_VERSION}"
        self._call("PUT", url, vault_scope(url), {"value": value})

    def reload_references(self) -> None:
        self._arm("POST", "config/configreferences/appsettings/refresh")

    def change_setting(self, name: str, value: str) -> None:
        # The one-setting address. On a refusal stop: never fall back to writing the full list.
        self._arm("PUT", f"config/web/appsettings/{name}", {"properties": {"value": value}})

    def restart(self, bearer: str | None = None) -> None:
        self._arm("POST", "restart", bearer=bearer)
