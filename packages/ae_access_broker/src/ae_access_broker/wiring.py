"""Build the real broker from app settings, with the Function's own managed identity."""

from __future__ import annotations

import logging
from collections.abc import Mapping

from azure.data.tables import TableServiceClient
from azure.identity import ManagedIdentityCredential

from . import config
from .azcalls import Azure
from .jobs import Broker
from .store import TABLE, Store
from .web import Web

log = logging.getLogger("broker")

# Pinned so a stalled call cannot sit on the SDK defaults; jobs.py counts on these. A retried
# create that had landed answers "exists", which fails closed.
TABLE_SETTINGS = {"retry_total": 1, "retry_backoff_max": 1, "connection_timeout": 2,
                  "read_timeout": 2}  # fmt: skip
TOKEN_SETTINGS = {"retry_total": 1, "retry_backoff_max": 1, "connection_timeout": 3,
                  "read_timeout": 4}  # fmt: skip


def build_web(env: Mapping[str, str]) -> Web:
    try:
        cfg = config.load(env)
    except config.ConfigError as e:
        log.warning("config refused: %s", e)  # a fixed word, never a value
        return Web(None)
    credential = ManagedIdentityCredential(**TOKEN_SETTINGS)
    service = TableServiceClient(cfg.table_endpoint, credential=credential, **TABLE_SETTINGS)
    azure = Azure(cfg, lambda scope: credential.get_token(scope).token)
    return Web(Broker(cfg, Store(service.get_table_client(TABLE)), azure))
