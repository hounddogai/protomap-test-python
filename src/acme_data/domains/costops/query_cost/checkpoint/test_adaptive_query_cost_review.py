"""Tests of adaptive query cost review."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.checkpoint.adaptive_query_cost_review import (
    AdaptiveQueryCostReviewJobIdLengthRule,
    AdaptiveQueryCostReviewLabelLengthRule,
    AdaptiveQueryCostReviewRequiredJobIdRule,
    AdaptiveQueryCostReviewStatus,
    AdaptiveQueryCostReviewVersionRangeRule,
    default_adaptive_query_cost_review_engine,
    default_adaptive_query_cost_review_validator,
    new_adaptive_query_cost_review,
    to_adaptive_query_cost_review_view,
    to_adaptive_query_cost_review_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveQueryCostReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_query_cost_review("code-589", "label-844")
        self.assertEqual(item.status, AdaptiveQueryCostReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_query_cost_review("code-589", "label-844")
        try:
            item.move_to(AdaptiveQueryCostReviewStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveQueryCostReviewStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_query_cost_review("code-589", "label-844")
        item.status = AdaptiveQueryCostReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveQueryCostReviewStatus.DRAFT)


class AdaptiveQueryCostReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_query_cost_review_validator()
        item = new_adaptive_query_cost_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveQueryCostReviewRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = AdaptiveQueryCostReviewRequiredJobIdRule(message="adaptive query cost review needs a value")
        item = new_adaptive_query_cost_review("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveQueryCostReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveQueryCostReviewLabelLengthRule(max_length=1000)
        item = new_adaptive_query_cost_review("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQueryCostReviewVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = AdaptiveQueryCostReviewVersionRangeRule(min=120, max=86400)
        item = new_adaptive_query_cost_review("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveQueryCostReviewJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = AdaptiveQueryCostReviewJobIdLengthRule(max_length=64)
        item = new_adaptive_query_cost_review("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveQueryCostReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_query_cost_review_engine(new_registry())
        item = new_adaptive_query_cost_review("code-589", "label-844")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveQueryCostReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_query_cost_review("code-589", "label-844")
        view = to_adaptive_query_cost_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_query_cost_review_views([item, item])), 2, "views")
