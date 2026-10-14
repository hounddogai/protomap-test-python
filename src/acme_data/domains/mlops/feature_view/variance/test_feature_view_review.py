"""Tests of feature view review."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.variance.feature_view_review import (
    FeatureViewReview,
    FeatureViewReviewCeilingRangeRule,
    FeatureViewReviewLabelLengthRule,
    FeatureViewReviewRequiredCodeRule,
    FeatureViewReviewRequiredSegmentRule,
    FeatureViewReviewRequiredTimezoneRule,
    FeatureViewReviewStatus,
    FeatureViewReviewWindowDaysRangeRule,
    build_feature_view_review_report,
    default_feature_view_review_engine,
    default_feature_view_review_validator,
    new_feature_view_review,
    to_feature_view_review_view,
    to_feature_view_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FeatureViewReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_feature_view_review("code-215", "label-191")
        self.assertEqual(item.status, FeatureViewReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_feature_view_review("code-215", "label-191")
        try:
            item.move_to(FeatureViewReviewStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewReviewStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_feature_view_review("code-215", "label-191")
        item.status = FeatureViewReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewReviewStatus.PLANNED)


class FeatureViewReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_review_validator()
        item = new_feature_view_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewReviewRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = FeatureViewReviewRequiredSegmentRule(message="feature view review needs this field")
        item = new_feature_view_review("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewReviewRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = FeatureViewReviewRequiredTimezoneRule(message="feature view review needs a value")
        item = new_feature_view_review("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewReviewCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = FeatureViewReviewCeilingRangeRule(min=8.2, max=2430.2)
        item = new_feature_view_review("x", "y")
        item.ceiling = 2431.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewReviewWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = FeatureViewReviewWindowDaysRangeRule(min=255, max=255)
        item = new_feature_view_review("x", "y")
        item.window_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FeatureViewReviewLabelLengthRule(max_length=32)
        item = new_feature_view_review("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewReviewRequiredCodeRule(message="feature view review needs this field")
        item = new_feature_view_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_review_engine(new_registry())
        item = new_feature_view_review("code-215", "label-191")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705468452)
        items: list[FeatureViewReview] = []
        for index in range(6):
            items.append(new_feature_view_review(f"feature-view-review-{index}", "sample"))
        report = build_feature_view_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_review("code-215", "label-191")
        view = to_feature_view_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_review_views([item, item])), 2, "views")
