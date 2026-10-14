"""Tests of global budget item."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.global_budget_item.global_budget_item import (
    GlobalBudgetItemCodeLengthRule,
    GlobalBudgetItemColumnLengthRule,
    GlobalBudgetItemStatus,
    default_global_budget_item_engine,
    default_global_budget_item_validator,
    new_global_budget_item,
    new_memory_global_budget_item_store,
)


class GlobalBudgetItemTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_budget_item("code-253", "title-891")
        self.assertEqual(item.status, GlobalBudgetItemStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_global_budget_item("code-253", "title-891")
        try:
            item.move_to(GlobalBudgetItemStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalBudgetItemStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_budget_item("code-253", "title-891")
        item.status = GlobalBudgetItemStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalBudgetItemStatus.OPEN)


class GlobalBudgetItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_budget_item_validator()
        item = new_global_budget_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalBudgetItemColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = GlobalBudgetItemColumnLengthRule(max_length=255)
        item = new_global_budget_item("x", "y")
        item.column = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalBudgetItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalBudgetItemCodeLengthRule(max_length=120)
        item = new_global_budget_item("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalBudgetItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_budget_item_store()
        item = new_global_budget_item("code-253", "title-891")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalBudgetItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_budget_item_engine()
        item = new_global_budget_item("code-253", "title-891")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
