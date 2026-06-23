"""Command-line interface for oura-sync."""

from __future__ import annotations

import os
import sys
import traceback
import webbrowser
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import click

from oura_sync.api import OuraAPIError
from oura_sync.auth import OuraAuth, OuraAuthError, generate_state
from oura_sync.config import (
    DATA_TYPES,
    AppConfig,
    TokenFileError,
    check_token_file_permissions,
    clear_oauth_state,
    ensure_oauth_credentials,
    load_oauth_state,
    load_tokens,
    save_oauth_state,
    save_tokens,
    utc_today,
)
from oura_sync.database import Database
from oura_sync.export import export_to_csv
from oura_sync.obelisk import ObeliskError, ObeliskStore
from oura_sync.storage import push_sqlite_to_obelisk, resolve_storage_mode
from oura_sync.sync import (
    SyncPartialError,
    build_client,
    resolve_access_token,
    sync_data_types,
)


def _emit_auth_warnings(config: AppConfig) -> None:
    permission_warning = check_token_file_permissions(config.tokens_path)
    if permission_warning:
        click.echo(permission_warning, err=True)
    try:
        tokens = load_tokens(config.tokens_path)
    except TokenFileError:
        return
    if tokens and tokens.get("auth_type") == "oauth":
        try:
            oauth_warning = ensure_oauth_credentials(tokens, config)
        except RuntimeError as exc:
            click.echo(f"Warning: {exc}", err=True)
            return
        if oauth_warning:
            click.echo(oauth_warning, err=True)


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise click.BadParameter(f"Expected YYYY-MM-DD, got {value!r}") from exc


def run_cli() -> None:
    try:
        main(standalone_mode=True)
    except click.ClickException as exc:
        click.echo(f"Error: {exc.message}", err=True)
        sys.exit(1)


@click.group()
@click.version_option(package_name="oura-sync")
def main() -> None:
    """Sync Oura Ring data to a local SQLite database."""


@main.group()
def auth() -> None:
    """Authenticate with Oura (OAuth2 or Personal Access Token)."""


@auth.command("pat")
@click.option(
    "--token",
    envvar="OURA_PAT",
    help="Personal Access Token (prompted if omitted).",
)
def auth_pat(token: str | None) -> None:
    """Store a Personal Access Token for API access."""
    config = AppConfig.load()
    config.ensure_dirs()

    if not token:
        token = click.prompt("Oura Personal Access Token", hide_input=True)

    token = token.strip()
    if not token:
        raise click.ClickException("Token cannot be empty.")

    save_tokens(
        config.tokens_path,
        {
            "auth_type": "pat",
            "access_token": token,
        },
    )
    click.echo(f"Saved PAT to {config.tokens_path}")


@auth.command("oauth")
@click.option("--code", help="Authorization code from OAuth redirect.")
@click.option(
    "--state",
    help="State value from OAuth redirect (required for manual flow CSRF check).",
)
@click.option(
    "--redirect-uri",
    envvar="OURA_REDIRECT_URI",
    help="OAuth redirect URI registered with Oura.",
)
@click.option(
    "--listen/--no-listen",
    default=False,
    help="Start a local callback server and open the browser.",
)
def auth_oauth(
    code: str | None,
    state: str | None,
    redirect_uri: str | None,
    listen: bool,
) -> None:
    """Authenticate via OAuth2 authorization code flow."""
    config = AppConfig.load()
    config.ensure_dirs()

    if not config.client_id or not config.client_secret:
        raise click.ClickException(
            "Set OURA_CLIENT_ID and OURA_CLIENT_SECRET in the environment or .env file."
        )

    oauth = OuraAuth(config.client_id, config.client_secret)
    redirect_uri = redirect_uri or config.redirect_uri
    if not redirect_uri:
        raise click.ClickException(
            "Set OURA_REDIRECT_URI (e.g. http://localhost:8080/callback)."
        )

    state_validated_by_listen = False
    if listen and not code:
        code = _listen_for_oauth_code(oauth, redirect_uri, config)
        state_validated_by_listen = True
    elif not code:
        oauth_state = generate_state()
        save_oauth_state(config.oauth_state_path, oauth_state, redirect_uri)
        url = oauth.authorize_url(redirect_uri=redirect_uri, state=oauth_state)
        click.echo("Open this URL in your browser to authorize:")
        click.echo(url)
        click.echo()
        click.echo("After authorization, run:")
        click.echo(
            f'  oura-sync auth oauth --code "<code>" --state "<state>" '
            f'--redirect-uri "{redirect_uri}"'
        )
        click.echo("Or re-run with --listen to capture the code automatically.")
        return

    if not state_validated_by_listen:
        _validate_oauth_state(config, state, redirect_uri)

    try:
        tokens = oauth.exchange_code(code.strip(), redirect_uri)
    except OuraAuthError as exc:
        raise click.ClickException(str(exc)) from exc

    tokens["auth_type"] = "oauth"
    save_tokens(config.tokens_path, tokens)
    clear_oauth_state(config.oauth_state_path)
    click.echo(f"Saved OAuth tokens to {config.tokens_path}")


def _validate_oauth_state(
    config: AppConfig,
    state: str | None,
    redirect_uri: str,
) -> None:
    saved = load_oauth_state(config.oauth_state_path)
    if not saved:
        raise click.ClickException(
            "No pending OAuth session. Run `oura-sync auth oauth` first to "
            "generate an authorization URL, or use --listen."
        )
    if not state:
        raise click.ClickException(
            "Missing --state. Copy the state query parameter from your OAuth "
            "redirect URL to protect against CSRF."
        )
    if state != saved.get("state"):
        raise click.ClickException("OAuth state mismatch. Restart `oura-sync auth oauth`.")
    saved_redirect = saved.get("redirect_uri")
    if saved_redirect and saved_redirect != redirect_uri:
        raise click.ClickException(
            f"Redirect URI mismatch. Expected {saved_redirect!r}, got {redirect_uri!r}."
        )
    clear_oauth_state(config.oauth_state_path)


def _listen_for_oauth_code(
    oauth: OuraAuth,
    redirect_uri: str,
    config: AppConfig,
) -> str:
    parsed = urlparse(redirect_uri)
    if parsed.scheme != "http":
        raise click.ClickException(
            "--listen requires an http redirect URI with an explicit port, e.g. "
            "http://localhost:8080/callback"
        )
    if parsed.hostname not in {"localhost", "127.0.0.1"}:
        raise click.ClickException(
            "--listen requires a localhost redirect URI (e.g. http://localhost:8080/callback)."
        )
    if parsed.port is None:
        raise click.ClickException(
            "--listen requires an explicit port in the redirect URI, e.g. "
            "http://localhost:8080/callback"
        )

    port = parsed.port
    path = parsed.path or "/"
    oauth_state = generate_state()
    save_oauth_state(config.oauth_state_path, oauth_state, redirect_uri)
    auth_url = oauth.authorize_url(redirect_uri=redirect_uri, state=oauth_state)
    result: dict[str, str | None] = {"code": None, "error": None}

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            request_path = urlparse(self.path)
            if request_path.path != path:
                self.send_response(404)
                self.end_headers()
                return

            params = parse_qs(request_path.query)
            if "error" in params:
                result["error"] = params["error"][0]
            else:
                result["code"] = params.get("code", [None])[0]
                returned_state = params.get("state", [None])[0]
                if returned_state != oauth_state:
                    result["error"] = "state mismatch"
                    result["code"] = None

            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            if result["error"]:
                body = f"<h1>Authorization failed</h1><p>{result['error']}</p>"
            else:
                body = "<h1>Authorization successful</h1><p>You can close this tab.</p>"
            self.wfile.write(body.encode())

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            return

    click.echo(f"Listening on {redirect_uri} ...")
    click.echo("Opening browser for authorization.")
    webbrowser.open(auth_url)

    server = HTTPServer((parsed.hostname or "localhost", port), CallbackHandler)
    server.handle_request()

    if result["error"]:
        raise click.ClickException(f"OAuth error: {result['error']}")
    if not result["code"]:
        raise click.ClickException("No authorization code received.")

    return str(result["code"])


@main.command()
@click.option("--start", "start_date", type=_parse_date, help="Start date (YYYY-MM-DD).")
@click.option("--end", "end_date", type=_parse_date, help="End date (YYYY-MM-DD).")
@click.option(
    "--type",
    "data_types",
    type=click.Choice(list(DATA_TYPES)),
    multiple=True,
    help="Data type to sync (default: all).",
)
@click.option("--verbose", is_flag=True, help="Show traceback for unexpected errors.")
def sync(
    start_date: date | None,
    end_date: date | None,
    data_types: tuple[str, ...],
    verbose: bool,
) -> None:
    """Fetch latest Oura data and store it locally."""
    config = AppConfig.load()
    config.ensure_dirs()
    selected = list(data_types) if data_types else list(DATA_TYPES)
    _emit_auth_warnings(config)

    try:
        results = sync_data_types(config, selected, start_date, end_date)
    except SyncPartialError as exc:
        for data_type, counts in exc.completed.items():
            skipped = counts.get("skipped", 0)
            line = f"{data_type}: synced {counts['upserted']} record(s) (partial)"
            if skipped:
                line += f", {skipped} skipped (missing id)"
            click.echo(line)
            gap_warning = counts.get("gap_warning")
            if gap_warning:
                click.echo(f"  Warning: {gap_warning}", err=True)
        raise click.ClickException(str(exc)) from exc
    except (OuraAPIError, OuraAuthError, ValueError, RuntimeError, TokenFileError) as exc:
        raise click.ClickException(str(exc)) from exc
    except Exception as exc:
        if verbose:
            traceback.print_exc()
        raise

    for data_type, result in results.counts.items():
        line = f"{data_type}: synced {result.upserted} record(s)"
        if result.skipped:
            line += f" ({result.skipped} skipped, missing id)"
        click.echo(line)
        if result.gap_warning:
            click.echo(f"  Warning: {result.gap_warning}", err=True)


@main.command()
@click.option(
    "--output",
    "output_dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Output directory for CSV files.",
)
@click.option(
    "--type",
    "data_types",
    type=click.Choice(list(DATA_TYPES)),
    multiple=True,
    help="Data type to export (default: all).",
)
@click.option("--combined", is_flag=True, help="Write a single combined CSV file.")
def export(
    output_dir: Path | None,
    data_types: tuple[str, ...],
    combined: bool,
) -> None:
    """Export SQLite data to CSV."""
    config = AppConfig.load()
    config.ensure_dirs()
    db = Database(config.db_path)
    db.initialize()

    target = output_dir or (config.data_dir / "exports")
    selected = list(data_types) if data_types else None
    paths = export_to_csv(db, target, selected, combined=combined)

    if not paths:
        click.echo("No records to export.")
        return

    for path in paths:
        click.echo(f"Wrote {path}")


@main.command("push-obelisk")
@click.option(
    "--verbose",
    is_flag=True,
    help="Show traceback for unexpected errors.",
)
def push_obelisk(verbose: bool) -> None:
    """Copy SQLite records into the Obelisk database on the Urbit moon."""
    config = AppConfig.load()
    config.ensure_dirs()
    if not config.db_path.is_file():
        raise click.ClickException(
            f"No SQLite database at {config.db_path}. Run `oura-sync sync` first."
        )

    try:
        counts = push_sqlite_to_obelisk(config.db_path)
    except ObeliskError as exc:
        raise click.ClickException(str(exc)) from exc
    except Exception as exc:
        if verbose:
            traceback.print_exc()
        raise

    for data_type, (upserted, skipped) in counts.items():
        line = f"{data_type}: pushed {upserted} record(s) to Obelisk"
        if skipped:
            line += f" ({skipped} skipped, missing id)"
        click.echo(line)

    click.echo(
        "Tip: set OURA_STORAGE=both in .env to mirror future syncs automatically."
    )


@main.command()
@click.option(
    "--check-api",
    is_flag=True,
    help="Probe the Oura API with a live request (may fail on network/auth issues).",
)
def status(check_api: bool) -> None:
    """Show authentication and sync status."""
    config = AppConfig.load()
    config.ensure_dirs()
    db = Database(config.db_path)
    db.initialize()

    click.echo(f"Config dir: {config.config_dir}")
    click.echo(f"Database:   {config.db_path}")
    try:
        storage_mode = resolve_storage_mode()
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Storage:    {storage_mode}")

    try:
        tokens = load_tokens(config.tokens_path)
    except TokenFileError as exc:
        click.echo(f"Auth:       invalid token file ({exc})")
        tokens = None

    pat_env = os.getenv("OURA_PAT")

    _emit_auth_warnings(config)

    if tokens:
        auth_type = tokens.get("auth_type", "unknown")
        click.echo(f"Auth:       {auth_type} (tokens at {config.tokens_path})")
        if auth_type == "oauth":
            has_refresh = "refresh_token" in tokens
            click.echo(f"Refresh:    {'yes' if has_refresh else 'no'}")
    elif pat_env:
        click.echo("Auth:       pat (from OURA_PAT environment variable)")
    else:
        click.echo("Auth:       not configured")

    if check_api:
        try:
            resolve_access_token(config)  # validates credentials for API probe
            with build_client(config) as client:
                today = utc_today().isoformat()
                client.fetch_collection("readiness", today, today)
            click.echo("API:        reachable")
        except (OuraAPIError, OuraAuthError, RuntimeError, TokenFileError) as exc:
            click.echo(f"API:        unavailable ({exc})")
        except Exception as exc:
            click.echo(f"API:        unavailable (unexpected error: {exc})")

    click.echo()
    click.echo("Sync status:")
    for row in db.get_sync_status():
        click.echo(
            f"  {row['data_type']:10} "
            f"records={row['total_records']:5} "
            f"last_sync_date={row['last_sync_date'] or '-':10} "
            f"last_sync_at={row['last_sync_at'] or '-':25} "
            f"last_batch={row['last_batch_count']} "
            f"last_backfill={row.get('last_backfill_at') or '-'}"
        )

    if storage_mode in ("obelisk", "both"):
        click.echo()
        click.echo("Obelisk (oura DB on moon):")
        try:
            store = ObeliskStore()
            for data_type in DATA_TYPES:
                total = store.count_records(data_type)
                last = store.get_last_sync_date(data_type)
                click.echo(
                    f"  {data_type:10} records={total:5} "
                    f"last_sync_date={last.isoformat() if last else '-':10}"
                )
        except ObeliskError as exc:
            click.echo(f"  unavailable ({exc})")


if __name__ == "__main__":
    run_cli()