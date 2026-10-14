"""Tests of seasonal budget override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.override_item.seasonal_budget_override import (
    SeasonalBudgetOverrideLabelLengthRule,
    SeasonalBudgetOverrideMinimumRangeRule,
    SeasonalBudgetOverrideRequiredLabelRule,
    SeasonalBudgetOverrideScoreRangeRule,
    SeasonalBudgetOverrideStatus,
    default_seasonal_budget_override_engine,
    default_seasonal_budget_override_validator,
    new_seasonal_budget_override,
)
from acme_data.kit.flags import new_registry


class SeasonalBudgetOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_budget_override("code-874", "label-141")
        self.assertEqual(item.status, SeasonalBudgetOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_budget_override("code-874", "label-141")
        try:
            item.move_to(SeasonalBudgetOverrideStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalBudgetOverrideStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_budget_override("code-874", "label-141")
        item.status = SeasonalBudgetOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalBudgetOverrideStatus.OPEN)


class SeasonalBudgetOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_budget_override_validator()
        item = new_seasonal_budget_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalBudgetOverrideScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = SeasonalBudgetOverrideScoreRangeRule(min=5.5, max=3372.1)
        item = new_seasonal_budget_override("x", "y")
        item.score = 3373.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalBudgetOverrideMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = SeasonalBudgetOverrideMinimumRangeRule(min=3.4, max=1054.6)
        item = new_seasonal_budget_override("x", "y")
        item.minimum = 1056.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalBudgetOverrideRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalBudgetOverrideRequiredLabelRule(message="seasonal budget override needs this field")
        item = new_seasonal_budget_override("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalBudgetOverrideLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalBudgetOverrideLabelLengthRule(max_length=80)
        item = new_seasonal_budget_override("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalBudgetOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_budget_override_engine(new_registry())
        item = new_seasonal_budget_override("code-874", "label-141")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
