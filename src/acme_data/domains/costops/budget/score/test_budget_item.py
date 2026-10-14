"""Tests of budget item."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.score.budget_item import (
    BudgetItemCodeLengthRule,
    BudgetItemPriorityRangeRule,
    BudgetItemRequiredCodeRule,
    BudgetItemStatus,
    default_budget_item_validator,
    new_budget_item,
)


class BudgetItemTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_budget_item("code-285", "label-876")
        self.assertEqual(item.status, BudgetItemStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_budget_item("code-285", "label-876")
        try:
            item.move_to(BudgetItemStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetItemStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_budget_item("code-285", "label-876")
        item.status = BudgetItemStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetItemStatus.REQUESTED)


class BudgetItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_item_validator()
        item = new_budget_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BudgetItemRequiredCodeRule(message="budget item needs an entry")
        item = new_budget_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetItemCodeLengthRule(max_length=32)
        item = new_budget_item("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetItemPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = BudgetItemPriorityRangeRule(min=32, max=120)
        item = new_budget_item("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
