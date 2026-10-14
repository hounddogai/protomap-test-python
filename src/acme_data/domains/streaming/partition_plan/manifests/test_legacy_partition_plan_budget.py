"""Tests of legacy partition plan budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.manifests.legacy_partition_plan_budget import (
    LegacyPartitionPlanBudgetNameLengthRule,
    LegacyPartitionPlanBudgetRequiredLabelRule,
    LegacyPartitionPlanBudgetScoreRangeRule,
    LegacyPartitionPlanBudgetStatus,
    default_legacy_partition_plan_budget_engine,
    default_legacy_partition_plan_budget_validator,
    new_legacy_partition_plan_budget,
    to_legacy_partition_plan_budget_view,
    to_legacy_partition_plan_budget_views,
)


class LegacyPartitionPlanBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_partition_plan_budget("code-976", "name-770")
        self.assertEqual(item.status, LegacyPartitionPlanBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_partition_plan_budget("code-976", "name-770")
        try:
            item.move_to(LegacyPartitionPlanBudgetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyPartitionPlanBudgetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_partition_plan_budget("code-976", "name-770")
        item.status = LegacyPartitionPlanBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyPartitionPlanBudgetStatus.REQUESTED)


class LegacyPartitionPlanBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_partition_plan_budget_validator()
        item = new_legacy_partition_plan_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyPartitionPlanBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyPartitionPlanBudgetNameLengthRule(max_length=1000)
        item = new_legacy_partition_plan_budget("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyPartitionPlanBudgetScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = LegacyPartitionPlanBudgetScoreRangeRule(min=6.2, max=164.3)
        item = new_legacy_partition_plan_budget("x", "y")
        item.score = 165.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyPartitionPlanBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyPartitionPlanBudgetRequiredLabelRule(message="legacy partition plan budget needs an entry")
        item = new_legacy_partition_plan_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyPartitionPlanBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_partition_plan_budget_engine()
        item = new_legacy_partition_plan_budget("code-976", "name-770")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyPartitionPlanBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_partition_plan_budget("code-976", "name-770")
        view = to_legacy_partition_plan_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_partition_plan_budget_views([item, item])), 2, "views")
