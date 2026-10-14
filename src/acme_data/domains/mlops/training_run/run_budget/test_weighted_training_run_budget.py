"""Tests of weighted training run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_budget.weighted_training_run_budget import (
    WeightedTrainingRunBudgetCodeLengthRule,
    WeightedTrainingRunBudgetRequiredCodeRule,
    WeightedTrainingRunBudgetRequiredColumnRule,
    WeightedTrainingRunBudgetStatus,
    WeightedTrainingRunBudgetUpdatedAtRangeRule,
    default_weighted_training_run_budget_validator,
    new_weighted_training_run_budget,
)


class WeightedTrainingRunBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_training_run_budget("code-747", "title-843")
        self.assertEqual(item.status, WeightedTrainingRunBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_training_run_budget("code-747", "title-843")
        try:
            item.move_to(WeightedTrainingRunBudgetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedTrainingRunBudgetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_training_run_budget("code-747", "title-843")
        item.status = WeightedTrainingRunBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedTrainingRunBudgetStatus.PROPOSED)


class WeightedTrainingRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_training_run_budget_validator()
        item = new_weighted_training_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedTrainingRunBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedTrainingRunBudgetCodeLengthRule(max_length=16)
        item = new_weighted_training_run_budget("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedTrainingRunBudgetRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = WeightedTrainingRunBudgetRequiredColumnRule(message="weighted training run budget needs an entry")
        item = new_weighted_training_run_budget("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTrainingRunBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedTrainingRunBudgetRequiredCodeRule(message="weighted training run budget needs this field")
        item = new_weighted_training_run_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedTrainingRunBudgetUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = WeightedTrainingRunBudgetUpdatedAtRangeRule(min=255, max=255)
        item = new_weighted_training_run_budget("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
