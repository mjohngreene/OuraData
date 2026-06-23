"""Sync storage backends (SQLite, Obelisk, or both)."""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterator, Protocol

from oura_sync.database import Database
from oura_sync.obelisk import ObeliskStore


class TypeTransaction(Protocol):
    def get_last_sync_date(self) -> date | None: ...

    def upsert_records(
        self, records: list[dict[str, Any]]
    ) -> tuple[int, int, date | None, date | None]: ...

    def update_sync_metadata(
        self,
        sync_end_date: str,
        last_batch_count: int,
        *,
        allow_date_regression: bool = False,
    ) -> None: ...


class SyncStorage(Protocol):
    def initialize(self) -> None: ...

    def get_last_sync_date(self, data_type: str) -> date | None: ...

    @contextmanager
    def type_transaction(self, data_type: str) -> Iterator[TypeTransaction]: ...


@dataclass
class SqliteTypeTransaction:
    db: Database
    data_type: str
    conn: Any

    def get_last_sync_date(self) -> date | None:
        return self.db.get_last_sync_date(self.data_type, conn=self.conn)

    def upsert_records(
        self, records: list[dict[str, Any]]
    ) -> tuple[int, int, date | None, date | None]:
        return self.db.upsert_records(self.data_type, records, self.conn)

    def update_sync_metadata(
        self,
        sync_end_date: str,
        last_batch_count: int,
        *,
        allow_date_regression: bool = False,
    ) -> None:
        self.db.update_sync_metadata(
            self.data_type,
            sync_end_date,
            last_batch_count,
            self.conn,
            allow_date_regression=allow_date_regression,
        )


class SqliteSyncStorage:
    def __init__(self, db_path: Path):
        self.db = Database(db_path)

    def initialize(self) -> None:
        self.db.initialize()

    def get_last_sync_date(self, data_type: str) -> date | None:
        return self.db.get_last_sync_date(data_type)

    @contextmanager
    def type_transaction(self, data_type: str) -> Iterator[SqliteTypeTransaction]:
        with self.db.transaction() as conn:
            yield SqliteTypeTransaction(self.db, data_type, conn)


@dataclass
class ObeliskTypeTransaction:
    store: ObeliskStore
    data_type: str

    def get_last_sync_date(self) -> date | None:
        return self.store.get_last_sync_date(self.data_type)

    def upsert_records(
        self, records: list[dict[str, Any]]
    ) -> tuple[int, int, date | None, date | None]:
        return self.store.upsert_records(self.data_type, records)

    def update_sync_metadata(
        self,
        sync_end_date: str,
        last_batch_count: int,
        *,
        allow_date_regression: bool = False,
    ) -> None:
        self.store.update_sync_metadata(
            self.data_type,
            sync_end_date,
            last_batch_count,
            allow_date_regression=allow_date_regression,
        )


class ObeliskSyncStorage:
    def __init__(self, store: ObeliskStore | None = None):
        self.store = store or ObeliskStore()

    def initialize(self) -> None:
        return

    def get_last_sync_date(self, data_type: str) -> date | None:
        return self.store.get_last_sync_date(data_type)

    @contextmanager
    def type_transaction(self, data_type: str) -> Iterator[ObeliskTypeTransaction]:
        yield ObeliskTypeTransaction(self.store, data_type)


@dataclass
class MultiTypeTransaction:
    primary: TypeTransaction
    mirrors: list[ObeliskTypeTransaction]
    data_type: str

    def get_last_sync_date(self) -> date | None:
        return self.primary.get_last_sync_date()

    def upsert_records(
        self, records: list[dict[str, Any]]
    ) -> tuple[int, int, date | None, date | None]:
        result = self.primary.upsert_records(records)
        for mirror in self.mirrors:
            mirror.upsert_records(records)
        return result

    def update_sync_metadata(
        self,
        sync_end_date: str,
        last_batch_count: int,
        *,
        allow_date_regression: bool = False,
    ) -> None:
        self.primary.update_sync_metadata(
            sync_end_date,
            last_batch_count,
            allow_date_regression=allow_date_regression,
        )
        for mirror in self.mirrors:
            mirror.update_sync_metadata(
                sync_end_date,
                last_batch_count,
                allow_date_regression=allow_date_regression,
            )


class CompositeSyncStorage:
    """SQLite canonical store with optional Obelisk mirror per write."""

    def __init__(self, sqlite: SqliteSyncStorage, obelisk: ObeliskSyncStorage):
        self.sqlite = sqlite
        self.obelisk = obelisk

    def initialize(self) -> None:
        self.sqlite.initialize()

    def get_last_sync_date(self, data_type: str) -> date | None:
        return self.sqlite.get_last_sync_date(data_type)

    @contextmanager
    def type_transaction(self, data_type: str) -> Iterator[MultiTypeTransaction]:
        with self.sqlite.type_transaction(data_type) as primary:
            mirror = ObeliskTypeTransaction(self.obelisk.store, data_type)
            yield MultiTypeTransaction(primary, [mirror], data_type)


def resolve_storage_mode() -> str:
    raw = (os.getenv("OURA_STORAGE") or "sqlite").strip().lower()
    if raw in ("sqlite", "obelisk", "both"):
        return raw
    raise ValueError(
        f"Invalid OURA_STORAGE={raw!r}; expected sqlite, obelisk, or both"
    )


def open_sync_storage(db_path: Path) -> SyncStorage:
    mode = resolve_storage_mode()
    if mode == "sqlite":
        return SqliteSyncStorage(db_path)
    if mode == "obelisk":
        return ObeliskSyncStorage()
    return CompositeSyncStorage(SqliteSyncStorage(db_path), ObeliskSyncStorage())


def push_sqlite_to_obelisk(db_path: Path) -> dict[str, tuple[int, int]]:
    """Copy all local SQLite records and sync metadata into Obelisk."""
    db = Database(db_path)
    db.initialize()
    store = ObeliskStore()
    counts: dict[str, tuple[int, int]] = {}

    for data_type in ("sleep", "readiness", "activity"):
        records = db.fetch_records(data_type)
        if records:
            upserted, skipped, _, _ = store.upsert_records(data_type, records)
        else:
            upserted, skipped = 0, 0
        counts[data_type] = (upserted, skipped)

        for row in db.get_sync_status():
            if row["data_type"] != data_type:
                continue
            if row["last_sync_date"]:
                store.update_sync_metadata(
                    data_type,
                    row["last_sync_date"],
                    row["last_batch_count"] or 0,
                )
            break

    return counts