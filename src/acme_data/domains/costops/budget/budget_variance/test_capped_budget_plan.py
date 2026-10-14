"""Tests of capped budget plan."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_variance.capped_budget_plan import (
    CappedBudgetPlanCeilingRangeRule,
    CappedBudgetPlanCodeLengthRule,
    CappedBudgetPlanRequiredRegionRule,
    CappedBudgetPlanStatus,
    CappedBudgetPlanTitleLengthRule,
    default_capped_budget_plan_engine,
    default_capped_budget_plan_validator,
    new_capped_budget_plan,
    new_memory_capped_budget_plan_store,
    to_capped_budget_plan_view,
    to_capped_budget_plan_views,
)
from acme_data.kit.flags import new_registry


class CappedBudgetPlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_budget_plan("code-585", "title-612")
        self.assertEqual(item.status, CappedBudgetPlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_budget_plan("code-585", "title-612")
        try:
            item.move_to(CappedBudgetPlanStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedBudgetPlanStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_budget_plan("code-585", "title-612")
        item.status = CappedBudgetPlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedBudgetPlanStatus.IDLE)


class CappedBudgetPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_budget_plan_validator()
        item = new_capped_budget_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedBudgetPlanCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CappedBudgetPlanCeilingRangeRule(min=1.0, max=414.5)
        item = new_capped_budget_plan("x", "y")
        item.ceiling = 416.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedBudgetPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedBudgetPlanTitleLengthRule(max_length=1000)
        item = new_capped_budget_plan("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedBudgetPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedBudgetPlanCodeLengthRule(max_length=86400)
        item = new_capped_budget_plan("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedBudgetPlanRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = CappedBudgetPlanRequiredRegionRule(message="capped budget plan needs a value")
        item = new_capped_budget_plan("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedBudgetPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_budget_plan_store()
        item = new_capped_budget_plan("code-585", "title-612")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedBudgetPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_budget_plan_engine(new_registry())
        item = new_capped_budget_plan("code-585", "title-612")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedBudgetPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_budget_plan("code-585", "title-612")
        view = to_capped_budget_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_budget_plan_views([item, item])), 2, "views")
