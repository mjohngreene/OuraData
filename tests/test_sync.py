"""Tests for sync date resolution and skipped-record handling."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from oura_sync.config import AppConfig, utc_today
from oura_sync.database import Database
from oura_sync.sync import resolve_date_range, sync_data_types


class ResolveDateRangeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp_dir.name) / "test.db")
        self.db.initialize()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_rejects_future_end_date(self) -> None:
        future = utc_today() + timedelta(days=1)
        with self.assertRaisesRegex(ValueError, "future"):
            resolve_date_range(self.db, "sleep", None, future)

    def test_rejects_future_start_date(self) -> None:
        future = utc_today() + timedelta(days=2)
        with self.assertRaisesRegex(ValueError, "future"):
            resolve_date_range(self.db, "sleep", future, future)

    def test_defaults_end_to_utc_today(self) -> None:
        start, end = resolve_date_range(self.db, "sleep", date(2025, 1, 1), None)
        self.assertEqual(end, utc_today().isoformat())


class SyncSkippedRecordsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.config = AppConfig(
            config_dir=Path(self.temp_dir.name) / "config",
            data_dir=Path(self.temp_dir.name) / "data",
            db_path=Path(self.temp_dir.name) / "data" / "oura.db",
            tokens_path=Path(self.temp_dir.name) / "config" / "tokens.json",
            oauth_state_path=Path(self.temp_dir.name) / "config" / "oauth_state.json",
            client_id=None,
            client_secret=None,
            redirect_uri=None,
        )
        self.config.ensure_dirs()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    @patch("oura_sync.sync.build_client")
    @patch("oura_sync.sync.resolve_access_token", return_value=("token", "pat"))
    def test_all_skipped_records_do_not_advance_metadata(
        self,
        _mock_resolve: MagicMock,
        mock_build_client: MagicMock,
    ) -> None:
        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False
        client.fetch_collection.return_value = [{"day": "2025-06-01"}]
        mock_build_client.return_value = client

        with self.assertRaisesRegex(ValueError, "skipped"):
            sync_data_types(
                self.config,
                ["sleep"],
                date(2025, 6, 1),
                date(2025, 6, 1),
            )

        db = Database(self.config.db_path)
        self.assertIsNone(db.get_last_sync_date("sleep"))


if __name__ == "__main__":
    unittest.main()