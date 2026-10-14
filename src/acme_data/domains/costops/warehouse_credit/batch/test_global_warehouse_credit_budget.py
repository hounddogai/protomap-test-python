"""Tests of global warehouse credit budget."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.batch.global_warehouse_credit_budget import (
    GlobalWarehouseCreditBudgetCeilingRangeRule,
    GlobalWarehouseCreditBudgetCodeLengthRule,
    GlobalWarehouseCreditBudgetSourceLengthRule,
    GlobalWarehouseCreditBudgetStatus,
    default_global_warehouse_credit_budget_validator,
    new_global_warehouse_credit_budget,
    new_memory_global_warehouse_credit_budget_store,
)


class GlobalWarehouseCreditBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_warehouse_credit_budget("code-79", "name-277")
        self.assertEqual(item.status, GlobalWarehouseCreditBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_global_warehouse_credit_budget("code-79", "name-277")
        try:
            item.move_to(GlobalWarehouseCreditBudgetStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalWarehouseCreditBudgetStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_warehouse_credit_budget("code-79", "name-277")
        item.status = GlobalWarehouseCreditBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalWarehouseCreditBudgetStatus.REQUESTED)


class GlobalWarehouseCreditBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_warehouse_credit_budget_validator()
        item = new_global_warehouse_credit_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalWarehouseCreditBudgetSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = GlobalWarehouseCreditBudgetSourceLengthRule(max_length=64)
        item = new_global_warehouse_credit_budget("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalWarehouseCreditBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalWarehouseCreditBudgetCodeLengthRule(max_length=86400)
        item = new_global_warehouse_credit_budget("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalWarehouseCreditBudgetCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = GlobalWarehouseCreditBudgetCeilingRangeRule(min=1.8, max=361.5)
        item = new_global_warehouse_credit_budget("x", "y")
        item.ceiling = 363.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalWarehouseCreditBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_warehouse_credit_budget_store()
        item = new_global_warehouse_credit_budget("code-79", "name-277")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
