"""Tests for partial-skip metadata date computation."""

from __future__ import annotations

import unittest
from datetime import date

from oura_sync.sync import compute_metadata_end


class ComputeMetadataEndTests(unittest.TestCase):
    def test_earlier_skipped_day_holds_pointer(self) -> None:
        metadata_end, gap_warning = compute_metadata_end(
            "2025-06-10",
            skipped=1,
            max_day=date(2025, 6, 10),
            min_skipped_day=date(2025, 6, 1),
        )
        self.assertEqual(metadata_end, "2025-06-01")
        self.assertIn("2025-06-01", gap_warning or "")

    def test_later_skipped_day_uses_max_upserted(self) -> None:
        metadata_end, gap_warning = compute_metadata_end(
            "2025-06-20",
            skipped=1,
            max_day=date(2025, 6, 5),
            min_skipped_day=date(2025, 6, 15),
        )
        self.assertEqual(metadata_end, "2025-06-05")
        self.assertIsNone(gap_warning)

    def test_no_skips_uses_end_date(self) -> None:
        metadata_end, gap_warning = compute_metadata_end(
            "2025-06-10",
            skipped=0,
            max_day=date(2025, 6, 8),
            min_skipped_day=None,
        )
        self.assertEqual(metadata_end, "2025-06-10")
        self.assertIsNone(gap_warning)


if __name__ == "__main__":
    unittest.main()