"""Oura API v2 HTTP client with pagination, retries, and token refresh."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable

import httpx

from oura_sync.auth import OuraAuth, OuraAuthError

API_BASE_URL = "https://api.ouraring.com"

ENDPOINTS = {
    "sleep": "v2/usercollection/sleep",
    "readiness": "v2/usercollection/daily_readiness",
    "activity": "v2/usercollection/daily_activity",
}

MAX_RETRIES = 5


class OuraAPIError(Exception):
    """Raised when an API request fails after retries."""


class OuraClient:
    def __init__(
        self,
        access_token: str,
        *,
        auth: OuraAuth | None = None,
        token_refresher: Callable[[], str] | None = None,
    ):
        self._access_token = access_token
        self._auth = auth
        self._token_refresher = token_refresher
        self._http = httpx.Client(timeout=60)

    @property
    def access_token(self) -> str:
        return self._access_token

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> OuraClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def fetch_collection(
        self,
        data_type: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]:
        endpoint = ENDPOINTS.get(data_type)
        if endpoint is None:
            raise ValueError(f"Unknown data type: {data_type}")

        params: dict[str, Any] = {
            "start_date": start_date,
            "end_date": end_date,
        }
        records: list[dict[str, Any]] = []
        seen_tokens: set[str] = set()

        while True:
            payload = self._request("GET", endpoint, params=params)
            records.extend(payload.get("data", []))
            next_token = payload.get("next_token")
            if not next_token:
                break
            if next_token in seen_tokens:
                raise OuraAPIError(
                    f"Pagination loop detected for {endpoint}: repeated next_token"
                )
            seen_tokens.add(next_token)
            params["next_token"] = next_token

        return records

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        retried_auth: bool = False,
    ) -> dict[str, Any]:
        url = f"{API_BASE_URL}/{path}"
        headers = {"Authorization": f"Bearer {self._access_token}"}

        for attempt in range(MAX_RETRIES):
            try:
                response = self._http.request(
                    method, url, params=params, headers=headers
                )

                if response.status_code == 401 and not retried_auth and self._token_refresher:
                    self._access_token = self._token_refresher()
                    headers["Authorization"] = f"Bearer {self._access_token}"
                    return self._request(
                        method,
                        path,
                        params=params,
                        retried_auth=True,
                    )

                if response.status_code == 429:
                    wait = self._retry_after_seconds(response, attempt)
                    time.sleep(wait)
                    continue

                if response.status_code >= 500:
                    time.sleep(min(2**attempt, 30))
                    continue

                if 400 <= response.status_code < 500:
                    raise OuraAPIError(
                        f"HTTP {response.status_code} for {method} {path}: "
                        f"{_format_api_error(response)}"
                    )

                response.raise_for_status()
                return response.json()

            except httpx.RequestError as exc:
                if attempt == MAX_RETRIES - 1:
                    raise OuraAPIError(
                        f"Network error: request failed after retries: {exc}"
                    ) from exc
                time.sleep(min(2**attempt, 30))

        raise OuraAPIError(
            f"Request failed after {MAX_RETRIES} attempts "
            f"({method} {path}; rate limit or server errors may apply)"
        )

    @staticmethod
    def _retry_after_seconds(response: httpx.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            stripped = retry_after.strip()
            if stripped.isdigit():
                return float(stripped)
            try:
                retry_at = parsedate_to_datetime(stripped)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                wait = (retry_at - datetime.now(timezone.utc)).total_seconds()
                return max(wait, 1.0)
            except (TypeError, ValueError, OverflowError):
                pass
            return 60.0
        return min(2**attempt, 60)


def _format_api_error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except json.JSONDecodeError:
        return response.text[:200] or "no response body"

    if not isinstance(body, dict):
        return response.text[:200] or "unexpected response format"

    parts: list[str] = []
    for key in ("title", "detail", "status", "type"):
        value = body.get(key)
        if value is not None:
            parts.append(f"{key}={value}")
    if parts:
        return ", ".join(parts)
    return response.text[:200] or "no error details"


def build_token_refresher(
    auth: OuraAuth,
    tokens_path,
    load_tokens,
    save_tokens,
) -> Callable[[], str]:
    def refresh() -> str:
        tokens = load_tokens(tokens_path)
        if not tokens or "refresh_token" not in tokens:
            raise OuraAuthError(
                "Access token expired and no refresh token is available. "
                "Run `oura-sync auth oauth` or `oura-sync auth pat`."
            )
        refreshed = auth.refresh_token(tokens["refresh_token"])
        if "access_token" not in refreshed:
            raise OuraAuthError(
                "Token refresh response missing access_token. "
                "Re-run `oura-sync auth oauth`."
            )
        if "refresh_token" not in refreshed:
            raise OuraAuthError(
                "Token refresh response missing refresh_token. "
                "Re-run `oura-sync auth oauth`."
            )
        tokens.update(refreshed)
        tokens["auth_type"] = "oauth"
        save_tokens(tokens_path, tokens)
        return refreshed["access_token"]

    return refresh