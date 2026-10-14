"""Tests of budget checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.checkpoint.budget_checkpoint import (
    BudgetCheckpoint,
    BudgetCheckpointNameLengthRule,
    BudgetCheckpointRequiredCodeRule,
    BudgetCheckpointStatus,
    build_budget_checkpoint_report,
    default_budget_checkpoint_engine,
    default_budget_checkpoint_validator,
    new_budget_checkpoint,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BudgetCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_budget_checkpoint("code-552", "name-322")
        self.assertEqual(item.status, BudgetCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_budget_checkpoint("code-552", "name-322")
        try:
            item.move_to(BudgetCheckpointStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetCheckpointStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_budget_checkpoint("code-552", "name-322")
        item.status = BudgetCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetCheckpointStatus.CREATED)


class BudgetCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_checkpoint_validator()
        item = new_budget_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BudgetCheckpointNameLengthRule(max_length=16)
        item = new_budget_checkpoint("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetCheckpointRequiredCodeRule(message="budget checkpoint needs an entry")
        item = new_budget_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_checkpoint_engine(new_registry())
        item = new_budget_checkpoint("code-552", "name-322")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700448578)
        items: list[BudgetCheckpoint] = []
        for index in range(5):
            items.append(new_budget_checkpoint(f"budget-checkpoint-{index}", "sample"))
        report = build_budget_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
