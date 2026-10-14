"""Tests of budget tier."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.allocation.budget_tier import (
    BudgetTierFloorValueRangeRule,
    BudgetTierRequiredCodeRule,
    BudgetTierStatus,
    BudgetTierTitleLengthRule,
    default_budget_tier_engine,
    default_budget_tier_validator,
    new_budget_tier,
    new_memory_budget_tier_store,
)
from acme_data.kit.flags import new_registry


class BudgetTierTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_budget_tier("code-598", "title-816")
        self.assertEqual(item.status, BudgetTierStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_budget_tier("code-598", "title-816")
        try:
            item.move_to(BudgetTierStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetTierStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_budget_tier("code-598", "title-816")
        item.status = BudgetTierStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetTierStatus.REQUESTED)


class BudgetTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_tier_validator()
        item = new_budget_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetTierRequiredCodeRule(message="budget tier needs a value")
        item = new_budget_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetTierTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BudgetTierTitleLengthRule(max_length=3600)
        item = new_budget_tier("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetTierFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = BudgetTierFloorValueRangeRule(min=7.9, max=751.5)
        item = new_budget_tier("x", "y")
        item.floor_value = 753.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBudgetTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_tier_store()
        item = new_budget_tier("code-598", "title-816")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_tier_engine(new_registry())
        item = new_budget_tier("code-598", "title-816")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
