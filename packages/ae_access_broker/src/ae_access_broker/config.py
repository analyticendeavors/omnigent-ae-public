"""The broker's lists and limits, read from app settings only. Any doubt refuses the whole config,
and the web layer then answers 503 ``off`` on every route (2026-12-24)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MAX_CONFIG_BYTES = 16 * 1024
MAX_SECRETS = 5
MAX_LIMITS = 10
MAX_NUMBER = 10**12 - 1
# A setting with one of these prefixes can take over an app (its package, host or identity).
FORBIDDEN_PREFIXES = (
    "WEBSITE_",
    "FUNCTIONS_",
    "AZUREWEBJOBS",
    "APPINSIGHTS",
    "APPLICATIONINSIGHTS",
    "SCM_",
    "AZURE_",
    "IDENTITY_",
)
_APP_ID = re.compile(
    r"/subscriptions/[0-9a-fA-F-]{36}/resourceGroups/[A-Za-z0-9_.()-]{1,90}"
    r"/providers/Microsoft\.Web/sites/([A-Za-z0-9-]{1,60})"
)
_VAULT = re.compile(r"https://[a-z0-9-]{3,24}\.vault\.azure\.net")
_TABLE = re.compile(r"https://[a-z0-9]{3,24}\.table\.core\.windows\.net/?")
_SECRET = re.compile(r"[0-9A-Za-z-]{1,127}")
_SETTING = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,126}")
_HEX64 = re.compile(r"[0-9a-f]{64}")


class ConfigError(Exception):
    """The settings are unusable. The message is a fixed word, never a setting's value."""


@dataclass(frozen=True)
class Limit:
    setting: str
    label: str
    min: int
    max: int
    default: int


@dataclass(frozen=True)
class Config:
    key_sha256: str
    table_endpoint: str
    app_id: str
    app_name: str
    app_label: str
    source_url: str
    source_label: str
    target_url: str
    target_label: str
    secrets: tuple[str, ...]
    limits: tuple[Limit, ...]

    def limit(self, setting: Any) -> Limit | None:
        return next((x for x in self.limits if x.setting == setting), None)


def strict_json(text: str | bytes) -> Any:
    """json.loads that refuses duplicate keys, NaN and Infinity."""

    def pairs(items: list[tuple[str, Any]]) -> dict:
        out = dict(items)
        if len(out) != len(items):
            raise ValueError("duplicate_key")
        return out

    def constant(_: str) -> None:
        raise ValueError("not_finite")

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except RecursionError:
        raise ValueError("too_deep") from None


def _keys(obj: Any, names: set[str]) -> dict:
    if not isinstance(obj, dict) or set(obj) != names:
        raise ConfigError("keys")
    return obj


def _match(pattern: re.Pattern, value: Any) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ConfigError("shape")
    return value


def _label(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 80 or not value.isprintable():
        raise ConfigError("label")
    return value


def _number(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= MAX_NUMBER:
        raise ConfigError("number")
    return value


def _limit(obj: Any) -> Limit:
    o = _keys(obj, {"setting", "label", "min", "max", "default"})
    setting = _match(_SETTING, o["setting"])
    if setting.upper().startswith(FORBIDDEN_PREFIXES):
        raise ConfigError("forbidden_setting")
    low, high, default = _number(o["min"]), _number(o["max"]), _number(o["default"])
    if not low <= default <= high:
        raise ConfigError("range")
    return Limit(setting, _label(o["label"]), low, high, default)


def load(env: Mapping[str, str]) -> Config:
    key = env.get("BROKER_BOX_KEY_SHA256", "")
    if not _HEX64.fullmatch(key):
        raise ConfigError("box_key")
    endpoint = _match(_TABLE, env.get("BROKER_TABLE_ENDPOINT"))
    text = env.get("BROKER_CONFIG", "")
    if len(text.encode("utf-8", "replace")) > MAX_CONFIG_BYTES:
        raise ConfigError("too_large")
    try:
        raw = strict_json(text)
    except ValueError:
        raise ConfigError("json") from None
    top = _keys(raw, {"app", "source", "target", "secrets", "limits"})
    app = _keys(top["app"], {"id", "label"})
    source = _keys(top["source"], {"url", "label"})
    target = _keys(top["target"], {"url", "label"})
    app_id = _match(_APP_ID, app["id"])
    names, limits = top["secrets"], top["limits"]
    if not isinstance(names, list) or len(names) > MAX_SECRETS:
        raise ConfigError("secrets")
    if not isinstance(limits, list) or len(limits) > MAX_LIMITS:
        raise ConfigError("limits")
    secrets = tuple(_match(_SECRET, n) for n in names)
    parsed = tuple(_limit(x) for x in limits)
    # Vault and app setting names are case-insensitive in Azure.
    for seen in ([s.lower() for s in secrets], [x.setting.lower() for x in parsed]):
        if len(set(seen)) != len(seen):
            raise ConfigError("duplicate")
    return Config(
        key_sha256=key,
        table_endpoint=endpoint,
        app_id=app_id,
        app_name=_APP_ID.fullmatch(app_id).group(1),
        app_label=_label(app["label"]),
        source_url=_match(_VAULT, source["url"]),
        source_label=_label(source["label"]),
        target_url=_match(_VAULT, target["url"]),
        target_label=_label(target["label"]),
        secrets=secrets,
        limits=parsed,
    )
