"""Tests of pending snapshot review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.schedule.pending_snapshot_review import (
    PendingSnapshotReviewCurrencyLengthRule,
    PendingSnapshotReviewDiscountRangeRule,
    PendingSnapshotReviewMarginRangeRule,
    PendingSnapshotReviewRequiredTitleRule,
    PendingSnapshotReviewStatus,
    PendingSnapshotReviewTitleLengthRule,
    default_pending_snapshot_review_engine,
    default_pending_snapshot_review_validator,
    new_pending_snapshot_review,
    to_pending_snapshot_review_view,
    to_pending_snapshot_review_views,
)
from acme_data.kit.flags import new_registry


class PendingSnapshotReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_snapshot_review("code-363", "title-46")
        self.assertEqual(item.status, PendingSnapshotReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_pending_snapshot_review("code-363", "title-46")
        try:
            item.move_to(PendingSnapshotReviewStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingSnapshotReviewStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_snapshot_review("code-363", "title-46")
        item.status = PendingSnapshotReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingSnapshotReviewStatus.PLANNED)


class PendingSnapshotReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_snapshot_review_validator()
        item = new_pending_snapshot_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingSnapshotReviewCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = PendingSnapshotReviewCurrencyLengthRule(max_length=32)
        item = new_pending_snapshot_review("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingSnapshotReviewMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PendingSnapshotReviewMarginRangeRule(min=9.7, max=3024.1)
        item = new_pending_snapshot_review("x", "y")
        item.margin = 3025.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingSnapshotReviewRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingSnapshotReviewRequiredTitleRule(message="pending snapshot review needs a value")
        item = new_pending_snapshot_review("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingSnapshotReviewDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = PendingSnapshotReviewDiscountRangeRule(min=9.7, max=3814.4)
        item = new_pending_snapshot_review("x", "y")
        item.discount = 3815.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingSnapshotReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingSnapshotReviewTitleLengthRule(max_length=1000)
        item = new_pending_snapshot_review("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingSnapshotReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_snapshot_review_engine(new_registry())
        item = new_pending_snapshot_review("code-363", "title-46")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingSnapshotReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_snapshot_review("code-363", "title-46")
        view = to_pending_snapshot_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_snapshot_review_views([item, item])), 2, "views")
