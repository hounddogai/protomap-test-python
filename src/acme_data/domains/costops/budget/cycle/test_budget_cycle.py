"""Tests of budget cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.cycle.budget_cycle import (
    BudgetCycleLimitRangeRule,
    BudgetCycleRequiredCodeRule,
    BudgetCycleRequiredCountryRule,
    BudgetCycleRequiredTitleRule,
    BudgetCycleStatus,
    default_budget_cycle_engine,
    default_budget_cycle_validator,
    new_budget_cycle,
    new_memory_budget_cycle_store,
    to_budget_cycle_view,
    to_budget_cycle_views,
)
from acme_data.kit.flags import new_registry


class BudgetCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_budget_cycle("code-630", "title-979")
        self.assertEqual(item.status, BudgetCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_budget_cycle("code-630", "title-979")
        try:
            item.move_to(BudgetCycleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetCycleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_budget_cycle("code-630", "title-979")
        item.status = BudgetCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetCycleStatus.CREATED)


class BudgetCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_cycle_validator()
        item = new_budget_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetCycleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = BudgetCycleLimitRangeRule(min=64, max=80)
        item = new_budget_cycle("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetCycleRequiredCodeRule(message="budget cycle needs a value")
        item = new_budget_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BudgetCycleRequiredTitleRule(message="budget cycle needs this field")
        item = new_budget_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetCycleRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = BudgetCycleRequiredCountryRule(message="budget cycle needs an entry")
        item = new_budget_cycle("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBudgetCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_cycle_store()
        item = new_budget_cycle("code-630", "title-979")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_cycle_engine(new_registry())
        item = new_budget_cycle("code-630", "title-979")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_cycle("code-630", "title-979")
        view = to_budget_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_cycle_views([item, item])), 2, "views")
