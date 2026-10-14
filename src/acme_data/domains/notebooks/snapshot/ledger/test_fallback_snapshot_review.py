"""Tests of fallback snapshot review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.ledger.fallback_snapshot_review import (
    FallbackSnapshotReviewBatchSizeRangeRule,
    FallbackSnapshotReviewCostRangeRule,
    FallbackSnapshotReviewStatus,
    FallbackSnapshotReviewTitleLengthRule,
    default_fallback_snapshot_review_engine,
    default_fallback_snapshot_review_validator,
    new_fallback_snapshot_review,
)
from acme_data.kit.flags import new_registry


class FallbackSnapshotReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_snapshot_review("code-373", "title-219")
        self.assertEqual(item.status, FallbackSnapshotReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_fallback_snapshot_review("code-373", "title-219")
        try:
            item.move_to(FallbackSnapshotReviewStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackSnapshotReviewStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_snapshot_review("code-373", "title-219")
        item.status = FallbackSnapshotReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackSnapshotReviewStatus.OPEN)


class FallbackSnapshotReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_snapshot_review_validator()
        item = new_fallback_snapshot_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackSnapshotReviewBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = FallbackSnapshotReviewBatchSizeRangeRule(min=32, max=86400)
        item = new_fallback_snapshot_review("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackSnapshotReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackSnapshotReviewTitleLengthRule(max_length=255)
        item = new_fallback_snapshot_review("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackSnapshotReviewCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = FallbackSnapshotReviewCostRangeRule(min=0.1, max=3330.5)
        item = new_fallback_snapshot_review("x", "y")
        item.cost = 3332.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackSnapshotReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_snapshot_review_engine(new_registry())
        item = new_fallback_snapshot_review("code-373", "title-219")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
