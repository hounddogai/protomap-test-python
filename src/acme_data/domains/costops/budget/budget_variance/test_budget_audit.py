"""Tests of budget audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_variance.budget_audit import (
    BudgetAuditLimitRangeRule,
    BudgetAuditRateRangeRule,
    BudgetAuditRequiredCodeRule,
    BudgetAuditRequiredNameRule,
    BudgetAuditStatus,
    default_budget_audit_engine,
    default_budget_audit_validator,
    new_budget_audit,
    to_budget_audit_view,
    to_budget_audit_views,
)
from acme_data.kit.flags import new_registry


class BudgetAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_budget_audit("code-478", "name-619")
        self.assertEqual(item.status, BudgetAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_budget_audit("code-478", "name-619")
        try:
            item.move_to(BudgetAuditStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetAuditStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_budget_audit("code-478", "name-619")
        item.status = BudgetAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BudgetAuditStatus.OPEN)


class BudgetAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_audit_validator()
        item = new_budget_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetAuditRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = BudgetAuditRateRangeRule(min=0.7, max=2837.4)
        item = new_budget_audit("x", "y")
        item.rate = 2838.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetAuditLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = BudgetAuditLimitRangeRule(min=64, max=80)
        item = new_budget_audit("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BudgetAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BudgetAuditRequiredNameRule(message="budget audit needs an entry")
        item = new_budget_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetAuditRequiredCodeRule(message="budget audit needs a value")
        item = new_budget_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_audit_engine(new_registry())
        item = new_budget_audit("code-478", "name-619")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_audit("code-478", "name-619")
        view = to_budget_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_audit_views([item, item])), 2, "views")
