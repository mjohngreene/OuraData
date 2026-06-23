"""OAuth2 authentication for the Oura API."""

from __future__ import annotations

import json
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx

AUTHORIZE_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
DEFAULT_SCOPES = ("daily", "personal", "email")


class OuraAuthError(Exception):
    """Raised when authentication fails."""


class OuraAuth:
    def __init__(self, client_id: str, client_secret: str):
        self.client_id = client_id
        self.client_secret = client_secret

    def authorize_url(
        self,
        redirect_uri: str,
        state: str | None = None,
        scope: tuple[str, ...] | None = DEFAULT_SCOPES,
    ) -> str:
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
        }
        if scope:
            params["scope"] = " ".join(scope)
        if state:
            params["state"] = state
        return f"{AUTHORIZE_URL}?{urlencode(params)}"

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        return self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }
        )

    def refresh_token(self, refresh_token: str) -> dict[str, Any]:
        return self._token_request(
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }
        )

    def _token_request(self, data: dict[str, str]) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=60) as client:
                response = client.post(TOKEN_URL, data=data)
                response.raise_for_status()
                return response.json()
        except httpx.HTTPStatusError as exc:
            raise OuraAuthError(
                f"Token request failed ({exc.response.status_code}): "
                f"{_format_token_error(exc.response)}"
            ) from exc
        except httpx.RequestError as exc:
            raise OuraAuthError(f"Network error during token request: {exc}") from exc


def _format_token_error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except json.JSONDecodeError:
        return response.text[:200] or "no response body"

    if not isinstance(body, dict):
        return response.text[:200] or "unexpected response format"

    parts: list[str] = []
    for key in ("error", "error_description", "title", "detail"):
        value = body.get(key)
        if value:
            parts.append(f"{key}={value}")
    if parts:
        return ", ".join(parts)
    return response.text[:200] or "no error details"


def generate_state() -> str:
    return secrets.token_urlsafe(24)