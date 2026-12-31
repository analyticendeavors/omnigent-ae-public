"""One Azure Table holds every row (2026-12-24): runs, windows, day counters, the lock and the
time of the last restart. A Table has no transactions, so every change is one entity, written
create-only or under the ETag of the read it was based on. No row ever holds a value.

The client is injected. Any service error becomes ``StoreError`` with no service text."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from azure.core import MatchConditions
from azure.core.exceptions import (
    AzureError,
    ResourceExistsError,
    ResourceModifiedError,
    ResourceNotFoundError,
)
from azure.data.tables import UpdateMode

TABLE = "brokerstate"
CAS_RETRIES = 5


class StoreError(Exception):
    pass


class Store:
    def __init__(self, table: Any):
        """``table`` is a TableClient (or the tests' fake)."""
        self._t = table

    def create(self, pk: str, rk: str, props: dict) -> bool:
        """Insert if absent. False when the row is already there."""
        try:
            self._t.create_entity(_entity(pk, rk, props))
        except ResourceExistsError:
            return False
        except AzureError:
            raise StoreError("store_error") from None
        return True

    def _read(self, pk: str, rk: str) -> Any:
        try:
            return self._t.get_entity(pk, rk)
        except ResourceNotFoundError:
            return None
        except AzureError:
            raise StoreError("store_error") from None

    def get(self, pk: str, rk: str) -> dict | None:
        found = self._read(pk, rk)
        return None if found is None else _props(found)

    def update(self, pk: str, rk: str, change: Callable[[dict], dict | None]) -> dict | None:
        """Compare and swap. ``change`` gets the row and returns the new one, or None to leave it.
        Answers the row as it stands, or None when there is no row."""
        for _ in range(CAS_RETRIES):
            found = self._read(pk, rk)
            if found is None:
                return None
            old = _props(found)
            new = change(dict(old))
            if new is None:
                return old
            try:
                self._t.update_entity(
                    _entity(pk, rk, new),
                    mode=UpdateMode.REPLACE,
                    etag=found.metadata["etag"],
                    match_condition=MatchConditions.IfNotModified,
                )
            except ResourceModifiedError:
                continue
            except AzureError:
                raise StoreError("store_error") from None
            return new
        raise StoreError("store_busy")

    def rows(self, pk: str, since: float = 0.0) -> list[tuple[str, dict]]:
        """Rows of one partition with ``at`` at or after ``since``."""
        try:
            found = self._t.query_entities(
                "PartitionKey eq @pk and at ge @since",
                parameters={"pk": pk, "since": float(since)},
            )
            return [(e["RowKey"], _props(e)) for e in found]
        except AzureError:
            raise StoreError("store_error") from None

    def delete(self, pk: str, rk: str) -> None:
        try:
            self._t.delete_entity(pk, rk)
        except AzureError:
            raise StoreError("store_error") from None


def _entity(pk: str, rk: str, props: dict) -> dict:
    return {
        "PartitionKey": pk,
        "RowKey": rk,
        **{k: v for k, v in props.items() if v is not None},
    }


def _props(entity: Any) -> dict:
    return {k: v for k, v in entity.items() if k not in ("PartitionKey", "RowKey")}
