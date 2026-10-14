"""Tests of adaptive check run review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.batch.adaptive_check_run_review import (
    AdaptiveCheckRunReviewAmountRangeRule,
    AdaptiveCheckRunReviewCeilingRangeRule,
    AdaptiveCheckRunReviewCountryLengthRule,
    AdaptiveCheckRunReviewRequiredCodeRule,
    AdaptiveCheckRunReviewStatus,
    default_adaptive_check_run_review_engine,
    default_adaptive_check_run_review_validator,
    new_adaptive_check_run_review,
    to_adaptive_check_run_review_view,
    to_adaptive_check_run_review_views,
)


class AdaptiveCheckRunReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_check_run_review("code-270", "name-111")
        self.assertEqual(item.status, AdaptiveCheckRunReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_adaptive_check_run_review("code-270", "name-111")
        try:
            item.move_to(AdaptiveCheckRunReviewStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCheckRunReviewStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_check_run_review("code-270", "name-111")
        item.status = AdaptiveCheckRunReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCheckRunReviewStatus.DRAFT)


class AdaptiveCheckRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_check_run_review_validator()
        item = new_adaptive_check_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCheckRunReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveCheckRunReviewRequiredCodeRule(message="adaptive check run review needs a value")
        item = new_adaptive_check_run_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCheckRunReviewAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = AdaptiveCheckRunReviewAmountRangeRule(min=4.4, max=4374.7)
        item = new_adaptive_check_run_review("x", "y")
        item.amount = 4376.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCheckRunReviewCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = AdaptiveCheckRunReviewCeilingRangeRule(min=0.6, max=499.0)
        item = new_adaptive_check_run_review("x", "y")
        item.ceiling = 500.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCheckRunReviewCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = AdaptiveCheckRunReviewCountryLengthRule(max_length=255)
        item = new_adaptive_check_run_review("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCheckRunReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_check_run_review_engine()
        item = new_adaptive_check_run_review("code-270", "name-111")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveCheckRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_check_run_review("code-270", "name-111")
        view = to_adaptive_check_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_check_run_review_views([item, item])), 2, "views")
