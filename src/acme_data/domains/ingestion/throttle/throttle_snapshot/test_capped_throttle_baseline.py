"""Tests of capped throttle baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_snapshot.capped_throttle_baseline import (
    CappedThrottleBaselineStatus,
    new_capped_throttle_baseline,
)


class CappedThrottleBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_throttle_baseline("code-148", "label-285")
        self.assertEqual(item.status, CappedThrottleBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_throttle_baseline("code-148", "label-285")
        try:
            item.move_to(CappedThrottleBaselineStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedThrottleBaselineStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_throttle_baseline("code-148", "label-285")
        item.status = CappedThrottleBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedThrottleBaselineStatus.PLANNED)
