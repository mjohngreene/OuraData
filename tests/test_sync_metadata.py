"""Tests for partial-skip metadata advancement."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from oura_sync.config import AppConfig
from oura_sync.database import Database
from oura_sync.sync import sync_data_types


class PartialSkipMetadataTests(unittest.TestCase):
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
    @patch("oura_sync.sync.resolve_access_token", return_value=("token", "pat", None))
    def test_partial_skip_holds_metadata_at_earliest_skipped_day(
        self,
        _mock_resolve: MagicMock,
        mock_build_client: MagicMock,
    ) -> None:
        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False
        client.fetch_collection.return_value = [
            {"day": "2025-06-01"},
            {"id": "ok", "day": "2025-06-05", "score": 80},
        ]
        mock_build_client.return_value = client

        results = sync_data_types(
            self.config,
            ["readiness"],
            date(2025, 6, 1),
            date(2025, 6, 10),
        )
        self.assertEqual(results.counts["readiness"].upserted, 1)
        self.assertEqual(results.counts["readiness"].skipped, 1)
        self.assertIsNotNone(results.counts["readiness"].gap_warning)

        db = Database(self.config.db_path)
        self.assertEqual(db.get_last_sync_date("readiness"), date(2025, 6, 1))

    @patch("oura_sync.sync.build_client")
    @patch("oura_sync.sync.resolve_access_token", return_value=("token", "pat", None))
    def test_partial_skip_after_upserted_day_advances_normally(
        self,
        _mock_resolve: MagicMock,
        mock_build_client: MagicMock,
    ) -> None:
        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False
        client.fetch_collection.return_value = [
            {"id": "ok", "day": "2025-06-05", "score": 80},
            {"day": "2025-06-15"},
        ]
        mock_build_client.return_value = client

        results = sync_data_types(
            self.config,
            ["readiness"],
            date(2025, 6, 1),
            date(2025, 6, 20),
        )
        self.assertEqual(results.counts["readiness"].skipped, 1)
        self.assertIsNone(results.counts["readiness"].gap_warning)

        db = Database(self.config.db_path)
        self.assertEqual(db.get_last_sync_date("readiness"), date(2025, 6, 5))

    @patch("oura_sync.sync.build_client")
    @patch("oura_sync.sync.resolve_access_token", return_value=("token", "pat", None))
    def test_partial_skip_regresses_existing_last_sync_date(
        self,
        _mock_resolve: MagicMock,
        mock_build_client: MagicMock,
    ) -> None:
        db = Database(self.config.db_path)
        db.initialize()
        with db.transaction() as conn:
            db.update_sync_metadata("readiness", "2025-06-10", 1, conn)

        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False
        client.fetch_collection.return_value = [
            {"day": "2025-06-01"},
            {"id": "ok", "day": "2025-06-05", "score": 80},
        ]
        mock_build_client.return_value = client

        results = sync_data_types(
            self.config,
            ["readiness"],
            date(2025, 6, 1),
            date(2025, 6, 10),
        )
        self.assertIsNotNone(results.counts["readiness"].gap_warning)
        self.assertEqual(db.get_last_sync_date("readiness"), date(2025, 6, 1))

    @patch("oura_sync.sync.build_client")
    @patch("oura_sync.sync.resolve_access_token", return_value=("token", "pat", None))
    def test_partial_skip_historical_backfill_preserves_last_sync_date(
        self,
        _mock_resolve: MagicMock,
        mock_build_client: MagicMock,
    ) -> None:
        db = Database(self.config.db_path)
        db.initialize()
        with db.transaction() as conn:
            db.update_sync_metadata("readiness", "2025-06-10", 1, conn)

        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False
        client.fetch_collection.return_value = [
            {"day": "2020-06-01"},
            {"id": "ok", "day": "2020-06-05", "score": 80},
        ]
        mock_build_client.return_value = client

        results = sync_data_types(
            self.config,
            ["readiness"],
            date(2020, 1, 1),
            date(2020, 12, 31),
        )
        self.assertEqual(results.counts["readiness"].skipped, 1)
        gap_warning = results.counts["readiness"].gap_warning
        self.assertIsNotNone(gap_warning)
        self.assertNotIn("held at", gap_warning or "")
        self.assertIn("re-run with --start", gap_warning or "")
        self.assertIn("2020-06-01", gap_warning or "")
        self.assertEqual(db.get_last_sync_date("readiness"), date(2025, 6, 10))

        status = next(
            row for row in db.get_sync_status() if row["data_type"] == "readiness"
        )
        self.assertIsNotNone(status["last_backfill_at"])


if __name__ == "__main__":
    unittest.main()