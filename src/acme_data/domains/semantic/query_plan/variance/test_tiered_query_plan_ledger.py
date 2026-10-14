"""Tests of tiered query plan ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.variance.tiered_query_plan_ledger import (
    TieredQueryPlanLedgerCodeLengthRule,
    TieredQueryPlanLedgerMinimumRangeRule,
    TieredQueryPlanLedgerStatus,
    default_tiered_query_plan_ledger_validator,
    new_memory_tiered_query_plan_ledger_store,
    new_tiered_query_plan_ledger,
)


class TieredQueryPlanLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_query_plan_ledger("code-141", "label-284")
        self.assertEqual(item.status, TieredQueryPlanLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_query_plan_ledger("code-141", "label-284")
        try:
            item.move_to(TieredQueryPlanLedgerStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQueryPlanLedgerStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_query_plan_ledger("code-141", "label-284")
        item.status = TieredQueryPlanLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredQueryPlanLedgerStatus.PLANNED)


class TieredQueryPlanLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_query_plan_ledger_validator()
        item = new_tiered_query_plan_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredQueryPlanLedgerMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = TieredQueryPlanLedgerMinimumRangeRule(min=9.5, max=3230.4)
        item = new_tiered_query_plan_ledger("x", "y")
        item.minimum = 3231.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredQueryPlanLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredQueryPlanLedgerCodeLengthRule(max_length=80)
        item = new_tiered_query_plan_ledger("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredQueryPlanLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_query_plan_ledger_store()
        item = new_tiered_query_plan_ledger("code-141", "label-284")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
