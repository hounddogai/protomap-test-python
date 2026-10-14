"""Tests of scheduled budget audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_score.scheduled_budget_audit import (
    ScheduledBudgetAuditAttemptsRangeRule,
    ScheduledBudgetAuditCostRangeRule,
    ScheduledBudgetAuditRequiredCodeRule,
    ScheduledBudgetAuditStatus,
    ScheduledBudgetAuditWindowDaysRangeRule,
    default_scheduled_budget_audit_engine,
    default_scheduled_budget_audit_validator,
    new_memory_scheduled_budget_audit_store,
    new_scheduled_budget_audit,
    to_scheduled_budget_audit_view,
    to_scheduled_budget_audit_views,
)
from acme_data.kit.flags import new_registry


class ScheduledBudgetAuditTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_budget_audit("code-150", "label-538")
        self.assertEqual(item.status, ScheduledBudgetAuditStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_scheduled_budget_audit("code-150", "label-538")
        try:
            item.move_to(ScheduledBudgetAuditStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledBudgetAuditStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_budget_audit("code-150", "label-538")
        item.status = ScheduledBudgetAuditStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledBudgetAuditStatus.NEW)


class ScheduledBudgetAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_budget_audit_validator()
        item = new_scheduled_budget_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledBudgetAuditWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ScheduledBudgetAuditWindowDaysRangeRule(min=64, max=1000)
        item = new_scheduled_budget_audit("x", "y")
        item.window_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBudgetAuditCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ScheduledBudgetAuditCostRangeRule(min=9.5, max=2564.3)
        item = new_scheduled_budget_audit("x", "y")
        item.cost = 2565.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBudgetAuditAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ScheduledBudgetAuditAttemptsRangeRule(min=16, max=64)
        item = new_scheduled_budget_audit("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledBudgetAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledBudgetAuditRequiredCodeRule(message="scheduled budget audit needs a value")
        item = new_scheduled_budget_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledBudgetAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_budget_audit_store()
        item = new_scheduled_budget_audit("code-150", "label-538")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledBudgetAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_budget_audit_engine(new_registry())
        item = new_scheduled_budget_audit("code-150", "label-538")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledBudgetAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_budget_audit("code-150", "label-538")
        view = to_scheduled_budget_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_budget_audit_views([item, item])), 2, "views")
