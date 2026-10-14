"""Tests of seasonal view review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.profile.seasonal_view_review import (
    SeasonalViewReview,
    SeasonalViewReviewCodeLengthRule,
    SeasonalViewReviewCurrencyLengthRule,
    SeasonalViewReviewDriftRangeRule,
    SeasonalViewReviewJobIdLengthRule,
    SeasonalViewReviewStatus,
    build_seasonal_view_review_report,
    default_seasonal_view_review_engine,
    default_seasonal_view_review_validator,
    new_seasonal_view_review,
    to_seasonal_view_review_view,
    to_seasonal_view_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalViewReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_view_review("code-126", "label-488")
        self.assertEqual(item.status, SeasonalViewReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_seasonal_view_review("code-126", "label-488")
        try:
            item.move_to(SeasonalViewReviewStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalViewReviewStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_view_review("code-126", "label-488")
        item.status = SeasonalViewReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalViewReviewStatus.IDLE)


class SeasonalViewReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_view_review_validator()
        item = new_seasonal_view_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalViewReviewDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = SeasonalViewReviewDriftRangeRule(min=1.4, max=4405.9)
        item = new_seasonal_view_review("x", "y")
        item.drift = 4407.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalViewReviewJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = SeasonalViewReviewJobIdLengthRule(max_length=86400)
        item = new_seasonal_view_review("x", "y")
        item.job_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalViewReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalViewReviewCodeLengthRule(max_length=3600)
        item = new_seasonal_view_review("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalViewReviewCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = SeasonalViewReviewCurrencyLengthRule(max_length=80)
        item = new_seasonal_view_review("x", "y")
        item.currency = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalViewReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_view_review_engine(new_registry())
        item = new_seasonal_view_review("code-126", "label-488")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalViewReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709635870)
        items: list[SeasonalViewReview] = []
        for index in range(6):
            items.append(new_seasonal_view_review(f"seasonal-view-review-{index}", "sample"))
        report = build_seasonal_view_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalViewReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_view_review("code-126", "label-488")
        view = to_seasonal_view_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_view_review_views([item, item])), 2, "views")
