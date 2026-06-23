"""Tests for Oura API client helpers."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

import httpx

from oura_sync.api import OuraClient


class RetryAfterTests(unittest.TestCase):
    def test_numeric_retry_after(self) -> None:
        response = MagicMock(spec=httpx.Response)
        response.headers = {"Retry-After": "30"}
        self.assertEqual(OuraClient._retry_after_seconds(response, 0), 30.0)

    def test_http_date_retry_after(self) -> None:
        response = MagicMock(spec=httpx.Response)
        response.headers = {"Retry-After": "Wed, 21 Oct 2099 07:28:00 GMT"}
        wait = OuraClient._retry_after_seconds(response, 0)
        self.assertGreater(wait, 0)

    def test_unknown_retry_after_defaults_to_sixty(self) -> None:
        response = MagicMock(spec=httpx.Response)
        response.headers = {"Retry-After": "not-a-date"}
        self.assertEqual(OuraClient._retry_after_seconds(response, 0), 60.0)

    def test_missing_retry_after_uses_backoff(self) -> None:
        response = MagicMock(spec=httpx.Response)
        response.headers = {}
        self.assertEqual(OuraClient._retry_after_seconds(response, 2), 4)


if __name__ == "__main__":
    unittest.main()