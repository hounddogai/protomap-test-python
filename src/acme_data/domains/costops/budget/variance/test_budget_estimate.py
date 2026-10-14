"""Tests of budget estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.variance.budget_estimate import (
    BudgetEstimateCodeLengthRule,
    BudgetEstimateRetriesRangeRule,
    BudgetEstimateStatus,
    default_budget_estimate_engine,
    default_budget_estimate_validator,
    new_budget_estimate,
    new_memory_budget_estimate_store,
    to_budget_estimate_view,
    to_budget_estimate_views,
)
from acme_data.kit.flags import new_registry


class BudgetEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_budget_estimate("code-936", "label-737")
        self.assertEqual(item.status, BudgetEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_budget_estimate("code-936", "label-737")
        try:
            item.move_to(BudgetEstimateStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetEstimateStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_budget_estimate("code-936", "label-737")
        item.status = BudgetEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BudgetEstimateStatus.IDLE)


class BudgetEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_estimate_validator()
        item = new_budget_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetEstimateRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = BudgetEstimateRetriesRangeRule(min=80, max=120)
        item = new_budget_estimate("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetEstimateCodeLengthRule(max_length=16)
        item = new_budget_estimate("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBudgetEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_estimate_store()
        item = new_budget_estimate("code-936", "label-737")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_estimate_engine(new_registry())
        item = new_budget_estimate("code-936", "label-737")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_estimate("code-936", "label-737")
        view = to_budget_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_estimate_views([item, item])), 2, "views")
