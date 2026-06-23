"""Obelisk (urQL) storage backend mirroring the SQLite schema."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import warnings
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from oura_sync.config import DATA_TYPES, utc_now_iso

OBELISK_UPSERT_BATCH_SIZE = 1

URBIT_DIR = Path(__file__).resolve().parent.parent / "urbit"
DOJO_SCRIPT = URBIT_DIR / "dojo.sh"
SCHEMA_FILE = URBIT_DIR / "obelisk" / "schema.urql"

TABLE_NAMES = {
    "sleep": "sleep",
    "readiness": "daily-readiness",
    "activity": "daily-activity",
}

SYNC_TABLE = "sync-metadata"


def _urql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _urql_int(value: int | None) -> str:
    if value is None:
        return "0"
    if value < 0:
        return f"--{abs(value)}"
    return str(value)


def _urql_float(value: float | None) -> str:
    if value is None:
        return ".~0"
    if value < 0:
        return f".~{abs(value)}"
    return f".{value}"


@dataclass
class ObeliskConfig:
    database: str = "oura"
    urbit_dir: Path = URBIT_DIR
    dojo_script: Path = DOJO_SCRIPT

    @classmethod
    def from_env(cls) -> ObeliskConfig:
        import os

        return cls(
            database=os.getenv("OBELISK_DATABASE", "oura"),
            urbit_dir=Path(
                os.path.expanduser(os.getenv("URBIT_DIR", str(URBIT_DIR)))
            ).resolve(),
        )


class ObeliskError(RuntimeError):
    pass


class ObeliskStore:
    """Write Oura records to an Obelisk database via dojo %tape pokes."""

    def __init__(self, config: ObeliskConfig | None = None):
        self.config = config or ObeliskConfig.from_env()
        self.dojo_script = self.config.urbit_dir / "dojo.sh"

    def _run_dojo(self, *commands: str) -> str:
        if not self.dojo_script.is_file():
            raise ObeliskError(
                f"Dojo helper not found at {self.dojo_script}. "
                "Set up the Urbit moon under urbit/ first."
            )
        argv: list[str] = [str(self.dojo_script)]
        temp_files: list[Path] = []
        try:
            for cmd in commands:
                if len(cmd) > 3500:
                    handle, path_str = tempfile.mkstemp(
                        prefix="oura-dojo-", suffix=".txt"
                    )
                    path = Path(path_str)
                    with open(handle, "w", encoding="utf-8") as handle_io:
                        handle_io.write(cmd)
                    temp_files.append(path)
                    argv.append(f"@file:{path}")
                else:
                    argv.append(cmd)
            result = subprocess.run(
                argv,
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as exc:
            raise ObeliskError(exc.stderr or exc.stdout or str(exc)) from exc
        finally:
            for path in temp_files:
                path.unlink(missing_ok=True)
        return result.stdout

    def _poke_tape(self, script: str) -> str:
        oneline = re.sub(r"\s+", " ", script.strip())
        cmd = (
            f":obelisk &obelisk-action "
            f"[%tape %{self.config.database} {oneline}]"
        )
        return self._run_dojo(cmd)

    def initialize(self) -> None:
        schema_path = self.config.urbit_dir / "obelisk" / "schema.urql"
        if not schema_path.is_file():
            raise ObeliskError(f"Missing Obelisk schema at {schema_path}")
        script = schema_path.read_text(encoding="utf-8")
        self._poke_tape(script)

    def upsert_records(
        self,
        data_type: str,
        records: list[dict[str, Any]],
    ) -> tuple[int, int, date | None, date | None]:
        if not records:
            return 0, 0, None, None

        table = TABLE_NAMES[data_type]
        synced_at = utc_now_iso()
        rows: list[str] = []
        skipped = 0
        max_day: date | None = None
        min_skipped_day: date | None = None

        for index, record in enumerate(records):
            record_id = record.get("id")
            if not record_id:
                skipped += 1
                day_value = record.get("day", "unknown")
                warnings.warn(
                    f"Skipping {data_type} record at index {index} (day={day_value}): "
                    "missing required field 'id'",
                    stacklevel=2,
                )
                day_value = record.get("day")
                if day_value:
                    try:
                        parsed = date.fromisoformat(str(day_value))
                        if min_skipped_day is None or parsed < min_skipped_day:
                            min_skipped_day = parsed
                    except ValueError:
                        pass
                continue

            row = self._record_values(data_type, record, str(record_id), synced_at)
            rows.append(f"({', '.join(row)})")

            day_value = record.get("day")
            if day_value:
                try:
                    parsed = date.fromisoformat(str(day_value))
                    if max_day is None or parsed > max_day:
                        max_day = parsed
                except ValueError:
                    pass

        if not rows:
            return 0, skipped, max_day, min_skipped_day

        columns = self._columns_for_type(data_type)
        upserted = 0
        for offset in range(0, len(rows), OBELISK_UPSERT_BATCH_SIZE):
            chunk = rows[offset : offset + OBELISK_UPSERT_BATCH_SIZE]
            values_clause = "\n  ".join(chunk)
            script = (
                f"UPSERT INTO {self.config.database}..{table}\n"
                f"  ({', '.join(columns)})\n"
                f"VALUES\n  {values_clause};"
            )
            self._poke_tape(script)
            upserted += len(chunk)
        return upserted, skipped, max_day, min_skipped_day

    def update_sync_metadata(
        self,
        data_type: str,
        sync_end_date: str,
        last_batch_count: int,
        *,
        allow_date_regression: bool = False,
        last_backfill_at: str | None = None,
    ) -> None:
        now = utc_now_iso()
        existing = self.get_last_sync_date(data_type)
        new_date = date.fromisoformat(sync_end_date)

        if existing and new_date < existing and not allow_date_regression:
            script = (
                f"UPSERT INTO {self.config.database}..{SYNC_TABLE}\n"
                f"  (data-type, last-sync-date, last-sync-at, "
                f"last-batch-count, last-backfill-at)\n"
                f"VALUES ({_urql_string(data_type)}, '', '', 0, "
                f"{_urql_string(now)});"
            )
            self._poke_tape(script)
            return

        script = (
            f"UPSERT INTO {self.config.database}..{SYNC_TABLE}\n"
            f"  (data-type, last-sync-date, last-sync-at, "
            f"last-batch-count, last-backfill-at)\n"
            f"VALUES ({_urql_string(data_type)}, "
            f"{_urql_string(sync_end_date)}, {_urql_string(now)}, "
            f"{last_batch_count}, "
            f"{_urql_string(last_backfill_at or '')});"
        )
        self._poke_tape(script)

    def get_last_sync_date(self, data_type: str) -> date | None:
        script = (
            f"FROM {self.config.database}..{SYNC_TABLE} "
            f"WHERE data-type = {_urql_string(data_type)} "
            f"SELECT last-sync-date;"
        )
        output = self._poke_tape(script)
        match = re.search(r"(\d{4}-\d{2}-\d{2})", output)
        if not match:
            return None
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            return None

    def count_records(self, data_type: str) -> int:
        table = TABLE_NAMES[data_type]
        script = (
            f"FROM {self.config.database}..{table} "
            f"SELECT COUNT(*) AS n;"
        )
        output = self._poke_tape(script)
        match = re.search(r"\b(\d+)\b", output)
        return int(match.group(1)) if match else 0

    @staticmethod
    def _columns_for_type(data_type: str) -> list[str]:
        if data_type == "sleep":
            return [
                "id",
                "day",
                "bedtime-start",
                "bedtime-end",
                "total-sleep-duration",
                "efficiency",
                "type",
                "raw-json",
                "synced-at",
            ]
        if data_type == "readiness":
            return [
                "id",
                "day",
                "score",
                "temperature-deviation",
                "raw-json",
                "synced-at",
            ]
        return [
            "id",
            "day",
            "score",
            "steps",
            "active-calories",
            "total-calories",
            "raw-json",
            "synced-at",
        ]

    @staticmethod
    def _record_values(
        data_type: str,
        record: dict[str, Any],
        record_id: str,
        synced_at: str,
    ) -> list[str]:
        raw_json = json.dumps(record, separators=(",", ":"))

        if data_type == "sleep":
            return [
                _urql_string(record_id),
                _urql_string(str(record.get("day") or "")),
                _urql_string(str(record.get("bedtime_start") or "")),
                _urql_string(str(record.get("bedtime_end") or "")),
                _urql_int(record.get("total_sleep_duration")),
                _urql_int(record.get("efficiency")),
                _urql_string(str(record.get("type") or "")),
                _urql_string(raw_json),
                _urql_string(synced_at),
            ]

        if data_type == "readiness":
            return [
                _urql_string(record_id),
                _urql_string(str(record.get("day") or "")),
                _urql_int(record.get("score")),
                _urql_float(record.get("temperature_deviation")),
                _urql_string(raw_json),
                _urql_string(synced_at),
            ]

        return [
            _urql_string(record_id),
            _urql_string(str(record.get("day") or "")),
            _urql_int(record.get("score")),
            _urql_int(record.get("steps")),
            _urql_int(record.get("active_calories")),
            _urql_int(record.get("total_calories")),
            _urql_string(raw_json),
            _urql_string(synced_at),
        ]