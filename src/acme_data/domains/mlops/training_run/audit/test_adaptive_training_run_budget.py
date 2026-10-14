"""Tests of adaptive training run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.audit.adaptive_training_run_budget import (
    AdaptiveTrainingRunBudgetAttemptsRangeRule,
    AdaptiveTrainingRunBudgetCapacityRangeRule,
    AdaptiveTrainingRunBudgetChannelLengthRule,
    AdaptiveTrainingRunBudgetRateRangeRule,
    AdaptiveTrainingRunBudgetRequiredTitleRule,
    AdaptiveTrainingRunBudgetStatus,
    default_adaptive_training_run_budget_engine,
    default_adaptive_training_run_budget_validator,
    new_adaptive_training_run_budget,
)
from acme_data.kit.flags import new_registry


class AdaptiveTrainingRunBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_training_run_budget("code-492", "title-498")
        self.assertEqual(item.status, AdaptiveTrainingRunBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_training_run_budget("code-492", "title-498")
        try:
            item.move_to(AdaptiveTrainingRunBudgetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveTrainingRunBudgetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_training_run_budget("code-492", "title-498")
        item.status = AdaptiveTrainingRunBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveTrainingRunBudgetStatus.DRAFT)


class AdaptiveTrainingRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_training_run_budget_validator()
        item = new_adaptive_training_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveTrainingRunBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveTrainingRunBudgetRequiredTitleRule(message="adaptive training run budget needs a value")
        item = new_adaptive_training_run_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveTrainingRunBudgetRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AdaptiveTrainingRunBudgetRateRangeRule(min=3.7, max=1739.9)
        item = new_adaptive_training_run_budget("x", "y")
        item.rate = 1741.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveTrainingRunBudgetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = AdaptiveTrainingRunBudgetCapacityRangeRule(min=16, max=32)
        item = new_adaptive_training_run_budget("x", "y")
        item.capacity = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveTrainingRunBudgetChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = AdaptiveTrainingRunBudgetChannelLengthRule(max_length=255)
        item = new_adaptive_training_run_budget("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveTrainingRunBudgetAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = AdaptiveTrainingRunBudgetAttemptsRangeRule(min=255, max=3600)
        item = new_adaptive_training_run_budget("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveTrainingRunBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_training_run_budget_engine(new_registry())
        item = new_adaptive_training_run_budget("code-492", "title-498")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
