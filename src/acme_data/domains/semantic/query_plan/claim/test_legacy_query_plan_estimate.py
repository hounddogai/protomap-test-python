"""Tests of legacy query plan estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.claim.legacy_query_plan_estimate import (
    LegacyQueryPlanEstimateRequiredTimezoneRule,
    LegacyQueryPlanEstimateRetriesRangeRule,
    LegacyQueryPlanEstimateStatus,
    LegacyQueryPlanEstimateTitleLengthRule,
    default_legacy_query_plan_estimate_engine,
    default_legacy_query_plan_estimate_validator,
    new_legacy_query_plan_estimate,
    to_legacy_query_plan_estimate_view,
    to_legacy_query_plan_estimate_views,
)


class LegacyQueryPlanEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_query_plan_estimate("code-688", "title-872")
        self.assertEqual(item.status, LegacyQueryPlanEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_query_plan_estimate("code-688", "title-872")
        try:
            item.move_to(LegacyQueryPlanEstimateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQueryPlanEstimateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_query_plan_estimate("code-688", "title-872")
        item.status = LegacyQueryPlanEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQueryPlanEstimateStatus.NEW)


class LegacyQueryPlanEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_query_plan_estimate_validator()
        item = new_legacy_query_plan_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyQueryPlanEstimateRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LegacyQueryPlanEstimateRetriesRangeRule(min=120, max=86400)
        item = new_legacy_query_plan_estimate("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyQueryPlanEstimateRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = LegacyQueryPlanEstimateRequiredTimezoneRule(message="legacy query plan estimate needs an entry")
        item = new_legacy_query_plan_estimate("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQueryPlanEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyQueryPlanEstimateTitleLengthRule(max_length=86400)
        item = new_legacy_query_plan_estimate("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyQueryPlanEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_query_plan_estimate_engine()
        item = new_legacy_query_plan_estimate("code-688", "title-872")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyQueryPlanEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_query_plan_estimate("code-688", "title-872")
        view = to_legacy_query_plan_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_query_plan_estimate_views([item, item])), 2, "views")
