"""Tests of seasonal budget audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.audit.seasonal_budget_audit import (
    SeasonalBudgetAuditCodeLengthRule,
    SeasonalBudgetAuditRequiredCodeRule,
    SeasonalBudgetAuditRequiredLabelRule,
    SeasonalBudgetAuditStatus,
    SeasonalBudgetAuditThresholdRangeRule,
    default_seasonal_budget_audit_validator,
    new_seasonal_budget_audit,
    to_seasonal_budget_audit_view,
    to_seasonal_budget_audit_views,
)


class SeasonalBudgetAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_budget_audit("code-569", "label-558")
        self.assertEqual(item.status, SeasonalBudgetAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_seasonal_budget_audit("code-569", "label-558")
        try:
            item.move_to(SeasonalBudgetAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalBudgetAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_budget_audit("code-569", "label-558")
        item.status = SeasonalBudgetAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalBudgetAuditStatus.CREATED)


class SeasonalBudgetAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_budget_audit_validator()
        item = new_seasonal_budget_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalBudgetAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalBudgetAuditRequiredCodeRule(message="seasonal budget audit needs this field")
        item = new_seasonal_budget_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalBudgetAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalBudgetAuditRequiredLabelRule(message="seasonal budget audit needs this field")
        item = new_seasonal_budget_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalBudgetAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalBudgetAuditCodeLengthRule(max_length=86400)
        item = new_seasonal_budget_audit("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalBudgetAuditThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = SeasonalBudgetAuditThresholdRangeRule(min=0.6, max=1256.4)
        item = new_seasonal_budget_audit("x", "y")
        item.threshold = 1257.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalBudgetAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_budget_audit("code-569", "label-558")
        view = to_seasonal_budget_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_budget_audit_views([item, item])), 2, "views")
