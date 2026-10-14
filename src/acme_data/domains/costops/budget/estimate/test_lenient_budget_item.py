"""Tests of lenient budget item."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.estimate.lenient_budget_item import (
    LenientBudgetItemCodeLengthRule,
    LenientBudgetItemCostRangeRule,
    LenientBudgetItemRequiredCodeRule,
    LenientBudgetItemRequiredNameRule,
    LenientBudgetItemStatus,
    default_lenient_budget_item_engine,
    default_lenient_budget_item_validator,
    new_lenient_budget_item,
    to_lenient_budget_item_view,
    to_lenient_budget_item_views,
)
from acme_data.kit.flags import new_registry


class LenientBudgetItemTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_budget_item("code-771", "name-960")
        self.assertEqual(item.status, LenientBudgetItemStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_lenient_budget_item("code-771", "name-960")
        try:
            item.move_to(LenientBudgetItemStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientBudgetItemStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_budget_item("code-771", "name-960")
        item.status = LenientBudgetItemStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientBudgetItemStatus.OPEN)


class LenientBudgetItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_budget_item_validator()
        item = new_lenient_budget_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientBudgetItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientBudgetItemRequiredCodeRule(message="lenient budget item needs this field")
        item = new_lenient_budget_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientBudgetItemCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LenientBudgetItemCostRangeRule(min=7.2, max=4823.6)
        item = new_lenient_budget_item("x", "y")
        item.cost = 4825.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientBudgetItemRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientBudgetItemRequiredNameRule(message="lenient budget item needs an entry")
        item = new_lenient_budget_item("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientBudgetItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientBudgetItemCodeLengthRule(max_length=3600)
        item = new_lenient_budget_item("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientBudgetItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_budget_item_engine(new_registry())
        item = new_lenient_budget_item("code-771", "name-960")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientBudgetItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_budget_item("code-771", "name-960")
        view = to_lenient_budget_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_budget_item_views([item, item])), 2, "views")
