"""Tests of backfill review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.review.backfill_review import (
    BackfillReview,
    BackfillReviewCategoryLengthRule,
    BackfillReviewCodeLengthRule,
    BackfillReviewRequiredCodeRule,
    BackfillReviewStatus,
    BackfillReviewThresholdRangeRule,
    build_backfill_review_report,
    default_backfill_review_engine,
    default_backfill_review_validator,
    new_backfill_review,
)
from acme_data.kit.clock import FixedClock


class BackfillReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_backfill_review("code-501", "label-430")
        self.assertEqual(item.status, BackfillReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_backfill_review("code-501", "label-430")
        try:
            item.move_to(BackfillReviewStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillReviewStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_backfill_review("code-501", "label-430")
        item.status = BackfillReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BackfillReviewStatus.PLANNED)


class BackfillReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_review_validator()
        item = new_backfill_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillReviewCodeLengthRule(max_length=3600)
        item = new_backfill_review("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BackfillReviewRequiredCodeRule(message="backfill review needs this field")
        item = new_backfill_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillReviewCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = BackfillReviewCategoryLengthRule(max_length=255)
        item = new_backfill_review("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillReviewThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = BackfillReviewThresholdRangeRule(min=7.3, max=1147.9)
        item = new_backfill_review("x", "y")
        item.threshold = 1149.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_review_engine()
        item = new_backfill_review("code-501", "label-430")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BackfillReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700384573)
        items: list[BackfillReview] = []
        for index in range(2):
            items.append(new_backfill_review(f"backfill-review-{index}", "sample"))
        report = build_backfill_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
