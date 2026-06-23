"""Tests for partial multi-type sync reporting."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from oura_sync.config import AppConfig
from oura_sync.sync import SyncPartialError, sync_data_types


class PartialSyncGapWarningTests(unittest.TestCase):
    @patch("oura_sync.sync.build_client")
    @patch("oura_sync.sync.resolve_access_token", return_value=("token", "pat", None))
    def test_partial_error_includes_gap_warning(
        self,
        _mock_resolve: MagicMock,
        mock_build_client: MagicMock,
    ) -> None:
        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False

        def fetch_side_effect(data_type: str, _start: str, _end: str) -> list[dict]:
            if data_type == "readiness":
                return [{"day": "2025-06-01"}, {"id": "ok", "day": "2025-06-05", "score": 80}]
            raise RuntimeError("activity failed")

        client.fetch_collection.side_effect = fetch_side_effect
        mock_build_client.return_value = client

        with tempfile.TemporaryDirectory() as tmp:
            config = AppConfig(
                config_dir=Path(tmp) / "config",
                data_dir=Path(tmp) / "data",
                db_path=Path(tmp) / "data" / "oura.db",
                tokens_path=Path(tmp) / "config" / "tokens.json",
                oauth_state_path=Path(tmp) / "config" / "oauth_state.json",
                client_id=None,
                client_secret=None,
                redirect_uri=None,
            )
            config.ensure_dirs()

            with self.assertRaises(SyncPartialError) as ctx:
                sync_data_types(
                    config,
                    ["readiness", "activity"],
                    date(2025, 6, 1),
                    date(2025, 6, 10),
                )

        readiness = ctx.exception.completed["readiness"]
        self.assertIsNotNone(readiness.get("gap_warning"))
        self.assertIn("2025-06-01", readiness["gap_warning"])


class PartialSyncCliTests(unittest.TestCase):
    def test_cli_partial_handler_prints_gap_warning(self) -> None:
        from click.testing import CliRunner

        from oura_sync.cli import main

        exc = SyncPartialError(
            "activity failed",
            completed={
                "readiness": {
                    "upserted": 1,
                    "skipped": 1,
                    "gap_warning": "Skipped record(s) on 2025-06-01",
                }
            },
            failed_type="activity",
        )

        runner = CliRunner()
        with patch("oura_sync.cli.sync_data_types", side_effect=exc):
            with patch("oura_sync.cli._emit_auth_warnings"):
                result = runner.invoke(main, ["sync"])

        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Skipped record(s) on 2025-06-01", result.output)


if __name__ == "__main__":
    unittest.main()