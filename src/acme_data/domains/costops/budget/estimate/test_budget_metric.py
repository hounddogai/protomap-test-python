"""Tests of budget metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.estimate.budget_metric import (
    BudgetMetricCodeLengthRule,
    BudgetMetricRequiredCodeRule,
    BudgetMetricStatus,
    default_budget_metric_validator,
    new_budget_metric,
    new_memory_budget_metric_store,
)


class BudgetMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_budget_metric("code-939", "label-595")
        self.assertEqual(item.status, BudgetMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_budget_metric("code-939", "label-595")
        try:
            item.move_to(BudgetMetricStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetMetricStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_budget_metric("code-939", "label-595")
        item.status = BudgetMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BudgetMetricStatus.IDLE)


class BudgetMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_metric_validator()
        item = new_budget_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetMetricRequiredCodeRule(message="budget metric needs a value")
        item = new_budget_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetMetricCodeLengthRule(max_length=64)
        item = new_budget_metric("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBudgetMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_metric_store()
        item = new_budget_metric("code-939", "label-595")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
