"""Tests for SQLite metadata and upsert behavior."""

from __future__ import annotations

import tempfile
import unittest
import warnings
from datetime import date
from pathlib import Path

from oura_sync.database import Database


class DatabaseMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp_dir.name) / "test.db")
        self.db.initialize()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_forward_only_last_sync_date(self) -> None:
        with self.db.transaction() as conn:
            self.db.update_sync_metadata("sleep", "2025-06-23", 3, conn)

        with self.db.transaction() as conn:
            self.db.update_sync_metadata("sleep", "2024-12-31", 10, conn)

        last = self.db.get_last_sync_date("sleep")
        self.assertEqual(last, date(2025, 6, 23))

        status = self.db.get_sync_status()[0]
        self.assertEqual(status["last_batch_count"], 3)
        self.assertIsNotNone(status["last_backfill_at"])

    def test_forward_sync_updates_batch_fields(self) -> None:
        with self.db.transaction() as conn:
            self.db.update_sync_metadata("sleep", "2025-06-20", 2, conn)
        with self.db.transaction() as conn:
            self.db.update_sync_metadata("sleep", "2025-06-23", 5, conn)

        status = next(row for row in self.db.get_sync_status() if row["data_type"] == "sleep")
        self.assertEqual(status["last_sync_date"], "2025-06-23")
        self.assertEqual(status["last_batch_count"], 5)

    def test_skip_records_missing_id(self) -> None:
        records = [{"day": "2025-06-01"}, {"id": "abc", "day": "2025-06-02", "score": 80}]
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            with self.db.transaction() as conn:
                upserted, skipped, max_day, min_skipped_day = self.db.upsert_records(
                    "readiness", records, conn
                )
        self.assertEqual(upserted, 1)
        self.assertEqual(skipped, 1)
        self.assertEqual(max_day, date(2025, 6, 2))
        self.assertEqual(min_skipped_day, date(2025, 6, 1))

    def test_partial_skip_metadata_uses_max_upserted_day(self) -> None:
        with self.db.transaction() as conn:
            records = [
                {"day": "2025-06-01"},
                {"id": "a", "day": "2025-06-05", "score": 70},
            ]
            upserted, skipped, max_day, min_skipped_day = self.db.upsert_records(
                "readiness", records, conn
            )
            self.assertEqual(upserted, 1)
            self.assertEqual(skipped, 1)
            self.assertEqual(max_day, date(2025, 6, 5))
            self.assertEqual(min_skipped_day, date(2025, 6, 1))
            from oura_sync.sync import compute_metadata_end

            metadata_end, gap_warning = compute_metadata_end(
                "2025-06-10",
                skipped=skipped,
                max_day=max_day,
                min_skipped_day=min_skipped_day,
            )
            self.assertEqual(metadata_end, "2025-06-01")
            self.assertIsNotNone(gap_warning)
            self.db.update_sync_metadata("readiness", metadata_end, upserted, conn)

        last = self.db.get_last_sync_date("readiness")
        self.assertEqual(last, date(2025, 6, 1))


if __name__ == "__main__":
    unittest.main()