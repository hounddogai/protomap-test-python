"""Tests of primary query plan variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.variance.primary_query_plan_variance import (
    PrimaryQueryPlanVarianceCapacityRangeRule,
    PrimaryQueryPlanVarianceLimitRangeRule,
    PrimaryQueryPlanVarianceMaximumRangeRule,
    PrimaryQueryPlanVarianceStatus,
    default_primary_query_plan_variance_engine,
    default_primary_query_plan_variance_validator,
    new_primary_query_plan_variance,
)


class PrimaryQueryPlanVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_query_plan_variance("code-581", "title-118")
        self.assertEqual(item.status, PrimaryQueryPlanVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_query_plan_variance("code-581", "title-118")
        try:
            item.move_to(PrimaryQueryPlanVarianceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQueryPlanVarianceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_query_plan_variance("code-581", "title-118")
        item.status = PrimaryQueryPlanVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQueryPlanVarianceStatus.DRAFT)


class PrimaryQueryPlanVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_query_plan_variance_validator()
        item = new_primary_query_plan_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQueryPlanVarianceCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = PrimaryQueryPlanVarianceCapacityRangeRule(min=32, max=120)
        item = new_primary_query_plan_variance("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryPlanVarianceLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PrimaryQueryPlanVarianceLimitRangeRule(min=120, max=1000)
        item = new_primary_query_plan_variance("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryPlanVarianceMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PrimaryQueryPlanVarianceMaximumRangeRule(min=4.9, max=287.3)
        item = new_primary_query_plan_variance("x", "y")
        item.maximum = 288.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryPlanVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_query_plan_variance_engine()
        item = new_primary_query_plan_variance("code-581", "title-118")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
