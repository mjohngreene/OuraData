"""Configuration paths and environment variable loading."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

DEFAULT_CONFIG_DIR = Path.home() / ".config" / "oura_sync"
DATA_TYPES = ("sleep", "readiness", "activity")
OAUTH_STATE_FILENAME = "oauth_state.json"


def _expand_path(value: str | None, default: Path) -> Path:
    if not value:
        return default
    return Path(os.path.expanduser(value)).resolve()


def _load_env_files() -> None:
    """Load .env from cwd, project root, and resolved config dir."""
    load_dotenv()
    project_root = Path(__file__).resolve().parent.parent
    load_dotenv(project_root / ".env")
    config_dir = _expand_path(os.getenv("OURA_CONFIG_DIR"), DEFAULT_CONFIG_DIR)
    load_dotenv(config_dir / ".env")


_load_env_files()


@dataclass
class AppConfig:
    config_dir: Path
    data_dir: Path
    db_path: Path
    tokens_path: Path
    oauth_state_path: Path
    client_id: str | None
    client_secret: str | None
    redirect_uri: str | None

    @classmethod
    def load(cls) -> AppConfig:
        config_dir = _expand_path(os.getenv("OURA_CONFIG_DIR"), DEFAULT_CONFIG_DIR)
        data_dir = _expand_path(os.getenv("OURA_DATA_DIR"), config_dir / "data")
        return cls(
            config_dir=config_dir,
            data_dir=data_dir,
            db_path=data_dir / "oura.db",
            tokens_path=config_dir / "tokens.json",
            oauth_state_path=config_dir / OAUTH_STATE_FILENAME,
            client_id=os.getenv("OURA_CLIENT_ID"),
            client_secret=os.getenv("OURA_CLIENT_SECRET"),
            redirect_uri=os.getenv("OURA_REDIRECT_URI"),
        )

    def ensure_dirs(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.config_dir, 0o700)
        except OSError:
            pass


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


class TokenFileError(Exception):
    """Raised when token or OAuth state files are invalid."""


def is_oauth_token_expired(tokens: dict[str, Any]) -> bool:
    """Return True when a stored OAuth access token is past expires_in."""
    expires_in = tokens.get("expires_in")
    updated_at = tokens.get("updated_at")
    if expires_in is None or not updated_at:
        return False
    try:
        updated = datetime.fromisoformat(str(updated_at))
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        expiry = updated + timedelta(seconds=int(expires_in))
        return datetime.now(timezone.utc) >= expiry
    except (ValueError, TypeError, OverflowError):
        return False


def ensure_oauth_credentials(
    tokens: dict[str, Any],
    config: AppConfig,
    *,
    context: str = "OAuth API access",
) -> str | None:
    """Fail or return a user-visible warning when refresh credentials are missing."""
    if config.client_id and config.client_secret:
        return None

    has_refresh = bool(tokens.get("refresh_token"))
    expired = is_oauth_token_expired(tokens)

    if has_refresh or expired:
        raise RuntimeError(
            f"{context} requires OURA_CLIENT_ID and OURA_CLIENT_SECRET because "
            "the stored OAuth token "
            + ("has expired" if expired else "includes a refresh token")
            + ". Set them in .env or export them, then retry."
        )

    return (
        "Warning: OURA_CLIENT_ID and OURA_CLIENT_SECRET are not set; token "
        "refresh is unavailable until the access token expires."
    )


def check_token_file_permissions(path: Path) -> str | None:
    """Return a warning when a token file is more permissive than 0600."""
    if not path.exists():
        return None
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        return None
    if mode & 0o077:
        return (
            f"Warning: {path} permissions are {oct(mode)}; expected 0600 or tighter."
        )
    return None


def load_tokens(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise TokenFileError(
            f"Invalid JSON in token file {path}. "
            "Delete or fix the file, then re-run `oura-sync auth`."
        ) from exc


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    directory = path.parent
    fd, temp_name = tempfile.mkstemp(dir=directory, suffix=".tmp")
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def save_tokens(path: Path, tokens: dict[str, Any]) -> None:
    tokens = dict(tokens)
    tokens["updated_at"] = utc_now_iso()
    _atomic_write_json(path, tokens)


def save_oauth_state(path: Path, state: str, redirect_uri: str) -> None:
    _atomic_write_json(
        path,
        {
            "state": state,
            "redirect_uri": redirect_uri,
            "created_at": utc_now_iso(),
        },
    )


def load_oauth_state(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise TokenFileError(
            f"Invalid JSON in OAuth state file {path}. Re-run `oura-sync auth oauth`."
        ) from exc


def clear_oauth_state(path: Path) -> None:
    path.unlink(missing_ok=True)