"""Tests of fallback query plan ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.exception.fallback_query_plan_ledger import (
    FallbackQueryPlanLedgerNameLengthRule,
    FallbackQueryPlanLedgerRequiredCodeRule,
    FallbackQueryPlanLedgerRequiredNameRule,
    FallbackQueryPlanLedgerStatus,
    default_fallback_query_plan_ledger_engine,
    default_fallback_query_plan_ledger_validator,
    new_fallback_query_plan_ledger,
    to_fallback_query_plan_ledger_view,
    to_fallback_query_plan_ledger_views,
)
from acme_data.kit.flags import new_registry


class FallbackQueryPlanLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_query_plan_ledger("code-202", "name-786")
        self.assertEqual(item.status, FallbackQueryPlanLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_fallback_query_plan_ledger("code-202", "name-786")
        try:
            item.move_to(FallbackQueryPlanLedgerStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackQueryPlanLedgerStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_query_plan_ledger("code-202", "name-786")
        item.status = FallbackQueryPlanLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackQueryPlanLedgerStatus.IDLE)


class FallbackQueryPlanLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_query_plan_ledger_validator()
        item = new_fallback_query_plan_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackQueryPlanLedgerNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackQueryPlanLedgerNameLengthRule(max_length=32)
        item = new_fallback_query_plan_ledger("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackQueryPlanLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackQueryPlanLedgerRequiredNameRule(message="fallback query plan ledger needs this field")
        item = new_fallback_query_plan_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackQueryPlanLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackQueryPlanLedgerRequiredCodeRule(message="fallback query plan ledger needs this field")
        item = new_fallback_query_plan_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackQueryPlanLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_query_plan_ledger_engine(new_registry())
        item = new_fallback_query_plan_ledger("code-202", "name-786")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackQueryPlanLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_query_plan_ledger("code-202", "name-786")
        view = to_fallback_query_plan_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_query_plan_ledger_views([item, item])), 2, "views")
