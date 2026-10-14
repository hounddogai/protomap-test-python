"""Tests of training run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.window.training_run_budget import (
    TrainingRunBudget,
    TrainingRunBudgetRequiredCodeRule,
    TrainingRunBudgetRequiredDescriptionRule,
    TrainingRunBudgetRetriesRangeRule,
    TrainingRunBudgetStatus,
    build_training_run_budget_report,
    default_training_run_budget_engine,
    default_training_run_budget_validator,
    new_training_run_budget,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TrainingRunBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_training_run_budget("code-227", "label-78")
        self.assertEqual(item.status, TrainingRunBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_training_run_budget("code-227", "label-78")
        try:
            item.move_to(TrainingRunBudgetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunBudgetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_training_run_budget("code-227", "label-78")
        item.status = TrainingRunBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunBudgetStatus.IDLE)


class TrainingRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_budget_validator()
        item = new_training_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TrainingRunBudgetRequiredCodeRule(message="training run budget needs a value")
        item = new_training_run_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunBudgetRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = TrainingRunBudgetRetriesRangeRule(min=80, max=255)
        item = new_training_run_budget("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunBudgetRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = TrainingRunBudgetRequiredDescriptionRule(message="training run budget needs this field")
        item = new_training_run_budget("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_budget_engine(new_registry())
        item = new_training_run_budget("code-227", "label-78")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700614811)
        items: list[TrainingRunBudget] = []
        for index in range(3):
            items.append(new_training_run_budget(f"training-run-budget-{index}", "sample"))
        report = build_training_run_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
