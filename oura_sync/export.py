"""Export SQLite records to CSV."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from oura_sync.config import DATA_TYPES
from oura_sync.database import Database


def _flatten_record(record: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in record.items():
        full_key = f"{prefix}{key}" if not prefix else f"{prefix}.{key}"
        if isinstance(value, dict):
            flat.update(_flatten_record(value, full_key))
        elif isinstance(value, list):
            flat[full_key] = json.dumps(value, separators=(",", ":"))
        else:
            flat[full_key] = value
    return flat


def export_to_csv(
    db: Database,
    output_dir: Path,
    data_types: list[str] | None = None,
    combined: bool = False,
) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    selected = data_types or list(DATA_TYPES)
    written: list[Path] = []
    combined_rows: list[dict[str, Any]] = []

    for data_type in selected:
        if data_type not in DATA_TYPES:
            raise ValueError(f"Unknown data type: {data_type}")

        records = db.fetch_records(data_type)
        flattened = [_flatten_record(record) for record in records]
        if not flattened:
            continue

        if combined:
            for row in flattened:
                row = dict(row)
                row["data_type"] = data_type
                combined_rows.append(row)
            continue

        path = output_dir / f"{data_type}.csv"
        _write_csv(path, flattened)
        written.append(path)

    if combined and combined_rows:
        path = output_dir / "combined.csv"
        _write_csv(path, combined_rows)
        written.append(path)

    return written


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                fieldnames.append(key)

    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)