"""SQLite storage for Oura data and sync metadata."""

from __future__ import annotations

import json
import sqlite3
import warnings
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Iterator

from oura_sync.config import DATA_TYPES, utc_now_iso

TABLES = {
    "sleep": """
        CREATE TABLE IF NOT EXISTS sleep (
            id TEXT PRIMARY KEY,
            day TEXT,
            bedtime_start TEXT,
            bedtime_end TEXT,
            total_sleep_duration INTEGER,
            efficiency INTEGER,
            type TEXT,
            raw_json TEXT NOT NULL,
            synced_at TEXT NOT NULL
        )
    """,
    "readiness": """
        CREATE TABLE IF NOT EXISTS daily_readiness (
            id TEXT PRIMARY KEY,
            day TEXT,
            score INTEGER,
            temperature_deviation REAL,
            raw_json TEXT NOT NULL,
            synced_at TEXT NOT NULL
        )
    """,
    "activity": """
        CREATE TABLE IF NOT EXISTS daily_activity (
            id TEXT PRIMARY KEY,
            day TEXT,
            score INTEGER,
            steps INTEGER,
            active_calories INTEGER,
            total_calories INTEGER,
            raw_json TEXT NOT NULL,
            synced_at TEXT NOT NULL
        )
    """,
}

UPSERTS = {
    "sleep": """
        INSERT INTO sleep (
            id, day, bedtime_start, bedtime_end, total_sleep_duration,
            efficiency, type, raw_json, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            day = excluded.day,
            bedtime_start = excluded.bedtime_start,
            bedtime_end = excluded.bedtime_end,
            total_sleep_duration = excluded.total_sleep_duration,
            efficiency = excluded.efficiency,
            type = excluded.type,
            raw_json = excluded.raw_json,
            synced_at = excluded.synced_at
    """,
    "readiness": """
        INSERT INTO daily_readiness (
            id, day, score, temperature_deviation, raw_json, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            day = excluded.day,
            score = excluded.score,
            temperature_deviation = excluded.temperature_deviation,
            raw_json = excluded.raw_json,
            synced_at = excluded.synced_at
    """,
    "activity": """
        INSERT INTO daily_activity (
            id, day, score, steps, active_calories, total_calories,
            raw_json, synced_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            day = excluded.day,
            score = excluded.score,
            steps = excluded.steps,
            active_calories = excluded.active_calories,
            total_calories = excluded.total_calories,
            raw_json = excluded.raw_json,
            synced_at = excluded.synced_at
    """,
}

COUNT_QUERIES = {
    "sleep": "SELECT COUNT(*) FROM sleep",
    "readiness": "SELECT COUNT(*) FROM daily_readiness",
    "activity": "SELECT COUNT(*) FROM daily_activity",
}

def _parse_record_day(day_value: Any) -> date | None:
    if not day_value:
        return None
    try:
        return date.fromisoformat(str(day_value))
    except ValueError:
        return None


SELECT_QUERIES = {
    "sleep": "SELECT id, raw_json FROM sleep ORDER BY day, bedtime_start",
    "readiness": "SELECT id, raw_json FROM daily_readiness ORDER BY day",
    "activity": "SELECT id, raw_json FROM daily_activity ORDER BY day",
}


class Database:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sync_metadata (
                    data_type TEXT PRIMARY KEY,
                    last_sync_date TEXT,
                    last_sync_at TEXT,
                    last_batch_count INTEGER DEFAULT 0,
                    last_backfill_at TEXT
                );
                """
            )
            self._migrate_sync_metadata(conn)
            for ddl in TABLES.values():
                conn.execute(ddl)

    @staticmethod
    def _migrate_sync_metadata(conn: sqlite3.Connection) -> None:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(sync_metadata)")
        }
        if "last_backfill_at" not in columns:
            conn.execute(
                "ALTER TABLE sync_metadata ADD COLUMN last_backfill_at TEXT"
            )
            columns.add("last_backfill_at")

        if "records_synced" in columns and "last_batch_count" not in columns:
            try:
                conn.execute(
                    "ALTER TABLE sync_metadata "
                    "RENAME COLUMN records_synced TO last_batch_count"
                )
            except sqlite3.OperationalError:
                conn.execute(
                    "ALTER TABLE sync_metadata "
                    "ADD COLUMN last_batch_count INTEGER DEFAULT 0"
                )
                conn.execute(
                    "UPDATE sync_metadata "
                    "SET last_batch_count = records_synced "
                    "WHERE records_synced IS NOT NULL"
                )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Group multiple writes in a single commit."""
        with self._connect() as conn:
            yield conn

    def get_last_sync_date(
        self,
        data_type: str,
        conn: sqlite3.Connection | None = None,
    ) -> date | None:
        if conn is not None:
            row = conn.execute(
                "SELECT last_sync_date FROM sync_metadata WHERE data_type = ?",
                (data_type,),
            ).fetchone()
        else:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT last_sync_date FROM sync_metadata WHERE data_type = ?",
                    (data_type,),
                ).fetchone()
        if row and row["last_sync_date"]:
            return date.fromisoformat(row["last_sync_date"])
        return None

    def update_sync_metadata(
        self,
        data_type: str,
        sync_end_date: str,
        last_batch_count: int,
        conn: sqlite3.Connection,
        *,
        allow_date_regression: bool = False,
    ) -> None:
        new_date = date.fromisoformat(sync_end_date)
        existing = self.get_last_sync_date(data_type, conn=conn)
        now = utc_now_iso()

        if existing and new_date < existing and not allow_date_regression:
            conn.execute(
                """
                INSERT INTO sync_metadata (data_type, last_backfill_at)
                VALUES (?, ?)
                ON CONFLICT(data_type) DO UPDATE SET
                    last_backfill_at = excluded.last_backfill_at
                """,
                (data_type, now),
            )
            return

        conn.execute(
            """
            INSERT INTO sync_metadata (
                data_type, last_sync_date, last_sync_at, last_batch_count
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(data_type) DO UPDATE SET
                last_sync_date = excluded.last_sync_date,
                last_sync_at = excluded.last_sync_at,
                last_batch_count = excluded.last_batch_count
            """,
            (data_type, sync_end_date, now, last_batch_count),
        )

    def upsert_records(
        self,
        data_type: str,
        records: list[dict[str, Any]],
        conn: sqlite3.Connection,
    ) -> tuple[int, int, date | None, date | None]:
        if not records:
            return 0, 0, None, None

        synced_at = utc_now_iso()
        rows: list[tuple[Any, ...]] = []
        skipped = 0
        max_day: date | None = None
        min_skipped_day: date | None = None

        for index, record in enumerate(records):
            record_id = record.get("id")
            if not record_id:
                skipped += 1
                day = record.get("day", "unknown")
                warnings.warn(
                    f"Skipping {data_type} record at index {index} (day={day}): "
                    "missing required field 'id'",
                    stacklevel=2,
                )
                skipped_day = _parse_record_day(record.get("day"))
                if skipped_day and (
                    min_skipped_day is None or skipped_day < min_skipped_day
                ):
                    min_skipped_day = skipped_day
                continue
            rows.append(self._record_to_row(data_type, record, str(record_id), synced_at))
            parsed_day = _parse_record_day(record.get("day"))
            if parsed_day and (max_day is None or parsed_day > max_day):
                max_day = parsed_day

        if rows:
            conn.executemany(UPSERTS[data_type], rows)
        return len(rows), skipped, max_day, min_skipped_day

    def count_records(self, data_type: str) -> int:
        with self._connect() as conn:
            return conn.execute(COUNT_QUERIES[data_type]).fetchone()[0]

    def get_sync_status(self) -> list[dict[str, Any]]:
        status: list[dict[str, Any]] = []
        with self._connect() as conn:
            for data_type in DATA_TYPES:
                meta = conn.execute(
                    "SELECT * FROM sync_metadata WHERE data_type = ?",
                    (data_type,),
                ).fetchone()
                last_batch_count = 0
                if meta:
                    last_batch_count = meta["last_batch_count"] or 0
                    if last_batch_count == 0 and "records_synced" in meta.keys():
                        last_batch_count = meta["records_synced"] or 0
                status.append(
                    {
                        "data_type": data_type,
                        "total_records": conn.execute(
                            COUNT_QUERIES[data_type]
                        ).fetchone()[0],
                        "last_sync_date": meta["last_sync_date"] if meta else None,
                        "last_sync_at": meta["last_sync_at"] if meta else None,
                        "last_batch_count": last_batch_count,
                        "last_backfill_at": (
                            meta["last_backfill_at"]
                            if meta and "last_backfill_at" in meta.keys()
                            else None
                        ),
                    }
                )
        return status

    def fetch_records(self, data_type: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(SELECT_QUERIES[data_type]).fetchall()

        records: list[dict[str, Any]] = []
        for row in rows:
            try:
                records.append(json.loads(row["raw_json"]))
            except json.JSONDecodeError as exc:
                warnings.warn(
                    f"Skipping corrupt {data_type} record id={row['id']}: {exc}",
                    stacklevel=2,
                )
        return records

    @staticmethod
    def _record_to_row(
        data_type: str,
        record: dict[str, Any],
        record_id: str,
        synced_at: str,
    ) -> tuple[Any, ...]:
        raw_json = json.dumps(record, separators=(",", ":"))

        if data_type == "sleep":
            return (
                record_id,
                record.get("day"),
                record.get("bedtime_start"),
                record.get("bedtime_end"),
                record.get("total_sleep_duration"),
                record.get("efficiency"),
                record.get("type"),
                raw_json,
                synced_at,
            )

        if data_type == "readiness":
            return (
                record_id,
                record.get("day"),
                record.get("score"),
                record.get("temperature_deviation"),
                raw_json,
                synced_at,
            )

        return (
            record_id,
            record.get("day"),
            record.get("score"),
            record.get("steps"),
            record.get("active_calories"),
            record.get("total_calories"),
            raw_json,
            synced_at,
        )