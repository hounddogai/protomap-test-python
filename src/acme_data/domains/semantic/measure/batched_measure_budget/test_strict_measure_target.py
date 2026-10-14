"""Tests of strict measure target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.batched_measure_budget.strict_measure_target import (
    StrictMeasureTargetStatus,
    new_strict_measure_target,
)


class StrictMeasureTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_measure_target("code-301", "title-103")
        self.assertEqual(item.status, StrictMeasureTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_measure_target("code-301", "title-103")
        try:
            item.move_to(StrictMeasureTargetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMeasureTargetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_measure_target("code-301", "title-103")
        item.status = StrictMeasureTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictMeasureTargetStatus.OPEN)
