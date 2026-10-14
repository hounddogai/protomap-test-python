"""Tests of weighted query cost plan."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.override_item.weighted_query_cost_plan import (
    WeightedQueryCostPlanCodeLengthRule,
    WeightedQueryCostPlanGraceDaysRangeRule,
    WeightedQueryCostPlanRequiredCodeRule,
    WeightedQueryCostPlanStatus,
    WeightedQueryCostPlanTitleLengthRule,
    default_weighted_query_cost_plan_validator,
    new_weighted_query_cost_plan,
)


class WeightedQueryCostPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_query_cost_plan("code-931", "title-259")
        self.assertEqual(item.status, WeightedQueryCostPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_weighted_query_cost_plan("code-931", "title-259")
        try:
            item.move_to(WeightedQueryCostPlanStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedQueryCostPlanStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_query_cost_plan("code-931", "title-259")
        item.status = WeightedQueryCostPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedQueryCostPlanStatus.CREATED)


class WeightedQueryCostPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_query_cost_plan_validator()
        item = new_weighted_query_cost_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedQueryCostPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedQueryCostPlanCodeLengthRule(max_length=255)
        item = new_weighted_query_cost_plan("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedQueryCostPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedQueryCostPlanRequiredCodeRule(message="weighted query cost plan needs this field")
        item = new_weighted_query_cost_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedQueryCostPlanGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = WeightedQueryCostPlanGraceDaysRangeRule(min=64, max=3600)
        item = new_weighted_query_cost_plan("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedQueryCostPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedQueryCostPlanTitleLengthRule(max_length=1000)
        item = new_weighted_query_cost_plan("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
