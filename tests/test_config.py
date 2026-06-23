"""Tests for OAuth credential preflight and token expiry."""

from __future__ import annotations

import tempfile
import unittest
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from pathlib import Path

import click

from oura_sync.config import (
    AppConfig,
    ensure_oauth_credentials,
    is_oauth_token_expired,
    save_oauth_state,
)


class OAuthCredentialTests(unittest.TestCase):
    def test_expired_token_requires_credentials(self) -> None:
        config = AppConfig(
            config_dir=Path("/tmp/unused"),
            data_dir=Path("/tmp/unused"),
            db_path=Path("/tmp/unused/oura.db"),
            tokens_path=Path("/tmp/unused/tokens.json"),
            oauth_state_path=Path("/tmp/unused/oauth_state.json"),
            client_id=None,
            client_secret=None,
            redirect_uri=None,
        )
        expired = {
            "access_token": "tok",
            "expires_in": 60,
            "updated_at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        }
        with self.assertRaises(RuntimeError):
            ensure_oauth_credentials(expired, config)

    def test_valid_token_without_refresh_warns(self) -> None:
        config = AppConfig(
            config_dir=Path("/tmp/unused"),
            data_dir=Path("/tmp/unused"),
            db_path=Path("/tmp/unused/oura.db"),
            tokens_path=Path("/tmp/unused/tokens.json"),
            oauth_state_path=Path("/tmp/unused/oauth_state.json"),
            client_id=None,
            client_secret=None,
            redirect_uri=None,
        )
        valid = {
            "access_token": "tok",
            "expires_in": 86400,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        warning = ensure_oauth_credentials(valid, config)
        self.assertIsNotNone(warning)
        self.assertIn("OURA_CLIENT_ID", warning)

    def test_refresh_token_requires_credentials(self) -> None:
        config = AppConfig(
            config_dir=Path("/tmp/unused"),
            data_dir=Path("/tmp/unused"),
            db_path=Path("/tmp/unused/oura.db"),
            tokens_path=Path("/tmp/unused/tokens.json"),
            oauth_state_path=Path("/tmp/unused/oauth_state.json"),
            client_id=None,
            client_secret=None,
            redirect_uri=None,
        )
        tokens = {
            "access_token": "tok",
            "refresh_token": "ref",
            "expires_in": 86400,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.assertRaises(RuntimeError):
            ensure_oauth_credentials(tokens, config)

    def test_is_oauth_token_expired(self) -> None:
        expired = {
            "expires_in": 1,
            "updated_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        }
        self.assertTrue(is_oauth_token_expired(expired))


class OAuthStateValidationTests(unittest.TestCase):
    def test_validate_requires_saved_state(self) -> None:
        from oura_sync.cli import _validate_oauth_state

        with tempfile.TemporaryDirectory() as tmp:
            config = AppConfig(
                config_dir=Path(tmp),
                data_dir=Path(tmp) / "data",
                db_path=Path(tmp) / "data" / "oura.db",
                tokens_path=Path(tmp) / "tokens.json",
                oauth_state_path=Path(tmp) / "oauth_state.json",
                client_id="id",
                client_secret="secret",
                redirect_uri="http://localhost:8080/callback",
            )
            with self.assertRaises(click.ClickException):
                _validate_oauth_state(
                    config, "state-value", "http://localhost:8080/callback"
                )

    def test_validate_redirect_uri_mismatch(self) -> None:
        from oura_sync.cli import _validate_oauth_state

        with tempfile.TemporaryDirectory() as tmp:
            config = AppConfig(
                config_dir=Path(tmp),
                data_dir=Path(tmp) / "data",
                db_path=Path(tmp) / "data" / "oura.db",
                tokens_path=Path(tmp) / "tokens.json",
                oauth_state_path=Path(tmp) / "oauth_state.json",
                client_id="id",
                client_secret="secret",
                redirect_uri="http://localhost:8080/callback",
            )
            save_oauth_state(
                config.oauth_state_path,
                "expected-state",
                "http://localhost:8080/callback",
            )
            with self.assertRaisesRegex(click.ClickException, "Redirect URI mismatch"):
                _validate_oauth_state(
                    config,
                    "expected-state",
                    "http://localhost:9090/callback",
                )


class AuthWarningsTests(unittest.TestCase):
    @patch("oura_sync.cli.click.echo")
    def test_emit_auth_warnings_shows_missing_refresh_credentials(
        self,
        mock_echo,
    ) -> None:
        from oura_sync.cli import _emit_auth_warnings
        from oura_sync.config import save_tokens

        with tempfile.TemporaryDirectory() as tmp:
            config = AppConfig(
                config_dir=Path(tmp),
                data_dir=Path(tmp) / "data",
                db_path=Path(tmp) / "data" / "oura.db",
                tokens_path=Path(tmp) / "tokens.json",
                oauth_state_path=Path(tmp) / "oauth_state.json",
                client_id=None,
                client_secret=None,
                redirect_uri=None,
            )
            save_tokens(
                config.tokens_path,
                {
                    "auth_type": "oauth",
                    "access_token": "tok",
                    "refresh_token": "ref",
                    "expires_in": 86400,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            _emit_auth_warnings(config)
            messages = [str(call.args[0]) for call in mock_echo.call_args_list]
            self.assertTrue(any("OURA_CLIENT_ID" in message for message in messages))


class ListenOAuthTests(unittest.TestCase):
    @patch.dict(
        os.environ,
        {
            "OURA_CLIENT_ID": "id",
            "OURA_CLIENT_SECRET": "secret",
            "OURA_REDIRECT_URI": "http://localhost:8080/callback",
        },
        clear=False,
    )
    @patch("oura_sync.cli._listen_for_oauth_code", return_value="test-code")
    @patch("oura_sync.cli._validate_oauth_state")
    @patch("oura_sync.cli.OuraAuth")
    def test_listen_skips_post_listen_state_validation(
        self,
        mock_auth_cls,
        mock_validate,
        mock_listen,
    ) -> None:
        from click.testing import CliRunner

        from oura_sync.cli import main

        mock_auth_cls.return_value.exchange_code.return_value = {
            "access_token": "access",
            "refresh_token": "refresh",
        }

        with tempfile.TemporaryDirectory() as tmp:
            os.environ["OURA_CONFIG_DIR"] = tmp
            runner = CliRunner()
            result = runner.invoke(main, ["auth", "oauth", "--listen"])

        self.assertEqual(result.exit_code, 0, result.output)
        mock_listen.assert_called_once()
        mock_validate.assert_not_called()
        mock_auth_cls.return_value.exchange_code.assert_called_once_with(
            "test-code",
            "http://localhost:8080/callback",
        )


if __name__ == "__main__":
    unittest.main()