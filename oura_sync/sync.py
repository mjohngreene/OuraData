"""Incremental sync orchestration."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, TypedDict

from oura_sync.api import OuraAPIError, OuraClient
from oura_sync.auth import OuraAuthError
from oura_sync.config import (
    DATA_TYPES,
    AppConfig,
    ensure_oauth_credentials,
    load_tokens,
    save_tokens,
    utc_today,
)
from oura_sync.storage import SyncStorage, open_sync_storage


DEFAULT_LOOKBACK_DAYS = 30


class CompletedTypeResult(TypedDict):
    upserted: int
    skipped: int
    gap_warning: str | None


class SyncPartialError(Exception):
    """Raised when a multi-type sync completes some types then fails."""

    def __init__(
        self,
        message: str,
        completed: dict[str, CompletedTypeResult],
        failed_type: str,
    ):
        super().__init__(message)
        self.completed = completed
        self.failed_type = failed_type


@dataclass
class SyncTypeResult:
    upserted: int = 0
    skipped: int = 0
    gap_warning: str | None = None


def compute_metadata_end(
    end_str: str,
    *,
    skipped: int,
    max_day: date | None,
    min_skipped_day: date | None,
) -> tuple[str, str | None]:
    """Return metadata end date and optional gap warning for partial skips."""
    end_date = date.fromisoformat(end_str)
    metadata_end = end_str
    gap_warning = None

    if skipped > 0:
        pointer_days = [day for day in (max_day, min_skipped_day) if day is not None]
        if pointer_days:
            metadata_end = min(end_date, *pointer_days).isoformat()
        if (
            min_skipped_day
            and max_day
            and min_skipped_day < max_day
        ):
            gap_warning = (
                f"Skipped record(s) on {min_skipped_day} before last stored day "
                f"{max_day}; metadata held at {metadata_end} for retry"
            )

    return metadata_end, gap_warning


@dataclass
class SyncRunResult:
    counts: dict[str, SyncTypeResult] = field(default_factory=dict)


def resolve_access_token(config: AppConfig) -> tuple[str, str, str | None]:
    """Return (access_token, auth_type, optional_warning)."""
    tokens = load_tokens(config.tokens_path)
    if tokens and tokens.get("access_token"):
        auth_type = tokens.get("auth_type", "oauth")
        warning = None
        if auth_type == "oauth":
            warning = ensure_oauth_credentials(tokens, config, context="OAuth API access")
        return tokens["access_token"], auth_type, warning

    pat = os.getenv("OURA_PAT")
    if pat:
        return pat, "pat", None

    raise RuntimeError(
        "No credentials found. Run `oura-sync auth pat` or `oura-sync auth oauth`."
    )


def build_client(config: AppConfig) -> OuraClient:
    access_token, auth_type, _warning = resolve_access_token(config)
    token_refresher = None
    auth = None

    if auth_type == "oauth" and config.client_id and config.client_secret:
        from oura_sync.api import build_token_refresher
        from oura_sync.auth import OuraAuth

        auth = OuraAuth(config.client_id, config.client_secret)
        token_refresher = build_token_refresher(
            auth,
            config.tokens_path,
            load_tokens,
            save_tokens,
        )

    return OuraClient(access_token, auth=auth, token_refresher=token_refresher)


def resolve_date_range(
    storage: SyncStorage,
    data_type: str,
    start: date | None,
    end: date | None,
) -> tuple[str, str]:
    # Sync ranges use UTC calendar dates to align with Oura API expectations.
    today = utc_today()
    end_date = end or today
    if start:
        start_date = start
    else:
        last_sync = storage.get_last_sync_date(data_type)
        if last_sync:
            start_date = last_sync
        else:
            start_date = end_date - timedelta(days=DEFAULT_LOOKBACK_DAYS)

    if start_date > today:
        raise ValueError(
            f"Start date {start_date} is in the future (UTC today is {today}) "
            f"for {data_type}"
        )
    if end_date > today:
        raise ValueError(
            f"End date {end_date} is in the future (UTC today is {today}) "
            f"for {data_type}"
        )
    if start_date > end_date:
        raise ValueError(
            f"Start date {start_date} is after end date {end_date} for {data_type}"
        )

    return start_date.isoformat(), end_date.isoformat()


def sync_data_types(
    config: AppConfig,
    data_types: Iterable[str],
    start: date | None = None,
    end: date | None = None,
) -> SyncRunResult:
    config.ensure_dirs()
    storage = open_sync_storage(config.db_path)
    storage.initialize()

    results = SyncRunResult()
    completed: dict[str, CompletedTypeResult] = {}

    with build_client(config) as client:
        for data_type in data_types:
            if data_type not in DATA_TYPES:
                raise ValueError(f"Unknown data type: {data_type}")

            try:
                start_str, end_str = resolve_date_range(
                    storage, data_type, start, end
                )
                records = client.fetch_collection(data_type, start_str, end_str)

                with storage.type_transaction(data_type) as txn:
                    upserted, skipped, max_day, min_skipped_day = txn.upsert_records(
                        records
                    )
                    if skipped > 0 and upserted == 0:
                        raise ValueError(
                            f"All {skipped} {data_type} record(s) were skipped "
                            "(missing id); sync metadata was not updated"
                        )
                    metadata_end, gap_warning = compute_metadata_end(
                        end_str,
                        skipped=skipped,
                        max_day=max_day,
                        min_skipped_day=min_skipped_day,
                    )
                    existing_sync = txn.get_last_sync_date()
                    allow_regression = (
                        skipped > 0
                        and existing_sync is not None
                        and date.fromisoformat(metadata_end) < existing_sync
                        and date.fromisoformat(end_str) >= existing_sync
                    )
                    if (
                        gap_warning
                        and existing_sync is not None
                        and date.fromisoformat(metadata_end) < existing_sync
                        and not allow_regression
                    ):
                        gap_warning = (
                            f"Skipped record(s) on {min_skipped_day} in range before "
                            f"last sync date {existing_sync}; re-run with --start to retry"
                        )
                    txn.update_sync_metadata(
                        metadata_end,
                        upserted,
                        allow_date_regression=allow_regression,
                    )

                type_result = SyncTypeResult(
                    upserted=upserted,
                    skipped=skipped,
                    gap_warning=gap_warning,
                )
                results.counts[data_type] = type_result
                completed[data_type] = {
                    "upserted": upserted,
                    "skipped": skipped,
                    "gap_warning": gap_warning,
                }
            except (OuraAPIError, OuraAuthError, ValueError, RuntimeError) as exc:
                if completed:
                    raise SyncPartialError(
                        f"Sync failed for {data_type} after completing "
                        f"{', '.join(completed)}: {exc}",
                        completed=completed,
                        failed_type=data_type,
                    ) from exc
                raise
            except Exception as exc:
                if completed:
                    raise SyncPartialError(
                        f"Unexpected error syncing {data_type} after completing "
                        f"{', '.join(completed)}: {exc}",
                        completed=completed,
                        failed_type=data_type,
                    ) from exc
                raise

    return results