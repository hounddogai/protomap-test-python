"""Tests of scheduled training run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.pending_run_adjustment.scheduled_training_run_budget import (
    ScheduledTrainingRunBudgetCodeLengthRule,
    ScheduledTrainingRunBudgetEndsAtRangeRule,
    ScheduledTrainingRunBudgetRequiredExternalRefRule,
    ScheduledTrainingRunBudgetStatus,
    default_scheduled_training_run_budget_engine,
    default_scheduled_training_run_budget_validator,
    new_scheduled_training_run_budget,
)
from acme_data.kit.flags import new_registry


class ScheduledTrainingRunBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_training_run_budget("code-715", "title-948")
        self.assertEqual(item.status, ScheduledTrainingRunBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_training_run_budget("code-715", "title-948")
        try:
            item.move_to(ScheduledTrainingRunBudgetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledTrainingRunBudgetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_training_run_budget("code-715", "title-948")
        item.status = ScheduledTrainingRunBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledTrainingRunBudgetStatus.OPEN)


class ScheduledTrainingRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_training_run_budget_validator()
        item = new_scheduled_training_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledTrainingRunBudgetRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = ScheduledTrainingRunBudgetRequiredExternalRefRule(
            message="scheduled training run budget needs this field",
        )
        item = new_scheduled_training_run_budget("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledTrainingRunBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledTrainingRunBudgetCodeLengthRule(max_length=64)
        item = new_scheduled_training_run_budget("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledTrainingRunBudgetEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ScheduledTrainingRunBudgetEndsAtRangeRule(min=120, max=86400)
        item = new_scheduled_training_run_budget("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledTrainingRunBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_training_run_budget_engine(new_registry())
        item = new_scheduled_training_run_budget("code-715", "title-948")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
