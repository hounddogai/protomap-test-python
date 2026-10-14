"""Tests of legacy quarantine adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.forecast.legacy_quarantine_adjustment import (
    LegacyQuarantineAdjustmentStatus,
    new_legacy_quarantine_adjustment,
)


class LegacyQuarantineAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_quarantine_adjustment("code-26", "name-979")
        self.assertEqual(item.status, LegacyQuarantineAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_quarantine_adjustment("code-26", "name-979")
        try:
            item.move_to(LegacyQuarantineAdjustmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQuarantineAdjustmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_quarantine_adjustment("code-26", "name-979")
        item.status = LegacyQuarantineAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQuarantineAdjustmentStatus.NEW)
