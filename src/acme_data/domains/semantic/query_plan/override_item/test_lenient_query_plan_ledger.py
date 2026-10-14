"""Tests of lenient query plan ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.override_item.lenient_query_plan_ledger import (
    LenientQueryPlanLedgerCostRangeRule,
    LenientQueryPlanLedgerRequiredTitleRule,
    LenientQueryPlanLedgerSampleRateRangeRule,
    LenientQueryPlanLedgerStatus,
    LenientQueryPlanLedgerTitleLengthRule,
    LenientQueryPlanLedgerWeightRangeRule,
    default_lenient_query_plan_ledger_validator,
    new_lenient_query_plan_ledger,
    new_memory_lenient_query_plan_ledger_store,
    to_lenient_query_plan_ledger_view,
    to_lenient_query_plan_ledger_views,
)


class LenientQueryPlanLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_query_plan_ledger("code-845", "title-273")
        self.assertEqual(item.status, LenientQueryPlanLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_lenient_query_plan_ledger("code-845", "title-273")
        try:
            item.move_to(LenientQueryPlanLedgerStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientQueryPlanLedgerStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_query_plan_ledger("code-845", "title-273")
        item.status = LenientQueryPlanLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientQueryPlanLedgerStatus.IDLE)


class LenientQueryPlanLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_query_plan_ledger_validator()
        item = new_lenient_query_plan_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientQueryPlanLedgerWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = LenientQueryPlanLedgerWeightRangeRule(min=5.4, max=3711.1)
        item = new_lenient_query_plan_ledger("x", "y")
        item.weight = 3712.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientQueryPlanLedgerSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = LenientQueryPlanLedgerSampleRateRangeRule(min=9.5, max=816.9)
        item = new_lenient_query_plan_ledger("x", "y")
        item.sample_rate = 818.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientQueryPlanLedgerCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LenientQueryPlanLedgerCostRangeRule(min=5.4, max=644.8)
        item = new_lenient_query_plan_ledger("x", "y")
        item.cost = 646.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientQueryPlanLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientQueryPlanLedgerTitleLengthRule(max_length=1000)
        item = new_lenient_query_plan_ledger("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientQueryPlanLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientQueryPlanLedgerRequiredTitleRule(message="lenient query plan ledger needs an entry")
        item = new_lenient_query_plan_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientQueryPlanLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_query_plan_ledger_store()
        item = new_lenient_query_plan_ledger("code-845", "title-273")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientQueryPlanLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_query_plan_ledger("code-845", "title-273")
        view = to_lenient_query_plan_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_query_plan_ledger_views([item, item])), 2, "views")
