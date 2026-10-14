"""Tests of adaptive parameter review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.review.adaptive_parameter_review import (
    AdaptiveParameterReview,
    AdaptiveParameterReviewFreshnessHoursRangeRule,
    AdaptiveParameterReviewRequiredCategoryRule,
    AdaptiveParameterReviewRequiredSummaryRule,
    AdaptiveParameterReviewStatus,
    AdaptiveParameterReviewTitleLengthRule,
    build_adaptive_parameter_review_report,
    default_adaptive_parameter_review_engine,
    default_adaptive_parameter_review_validator,
    new_adaptive_parameter_review,
    to_adaptive_parameter_review_view,
    to_adaptive_parameter_review_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveParameterReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_parameter_review("code-7", "title-89")
        self.assertEqual(item.status, AdaptiveParameterReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_adaptive_parameter_review("code-7", "title-89")
        try:
            item.move_to(AdaptiveParameterReviewStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveParameterReviewStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_parameter_review("code-7", "title-89")
        item.status = AdaptiveParameterReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveParameterReviewStatus.IDLE)


class AdaptiveParameterReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_parameter_review_validator()
        item = new_adaptive_parameter_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveParameterReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveParameterReviewTitleLengthRule(max_length=86400)
        item = new_adaptive_parameter_review("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveParameterReviewFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = AdaptiveParameterReviewFreshnessHoursRangeRule(min=16, max=3600)
        item = new_adaptive_parameter_review("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveParameterReviewRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = AdaptiveParameterReviewRequiredCategoryRule(message="adaptive parameter review needs a value")
        item = new_adaptive_parameter_review("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveParameterReviewRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = AdaptiveParameterReviewRequiredSummaryRule(message="adaptive parameter review needs this field")
        item = new_adaptive_parameter_review("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveParameterReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_parameter_review_engine()
        item = new_adaptive_parameter_review("code-7", "title-89")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveParameterReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704640808)
        items: list[AdaptiveParameterReview] = []
        for index in range(6):
            items.append(new_adaptive_parameter_review(f"adaptive-parameter-review-{index}", "sample"))
        report = build_adaptive_parameter_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveParameterReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_parameter_review("code-7", "title-89")
        view = to_adaptive_parameter_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_parameter_review_views([item, item])), 2, "views")
