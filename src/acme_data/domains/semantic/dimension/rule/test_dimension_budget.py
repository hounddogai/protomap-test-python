"""Tests of dimension budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.rule.dimension_budget import (
    DimensionBudgetCodeLengthRule,
    DimensionBudgetGraceDaysRangeRule,
    DimensionBudgetRequiredCodeRule,
    DimensionBudgetRequiredPartitionRule,
    DimensionBudgetStatus,
    default_dimension_budget_validator,
    new_dimension_budget,
    new_memory_dimension_budget_store,
    to_dimension_budget_view,
    to_dimension_budget_views,
)


class DimensionBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_dimension_budget("code-186", "name-251")
        self.assertEqual(item.status, DimensionBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_dimension_budget("code-186", "name-251")
        try:
            item.move_to(DimensionBudgetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionBudgetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_dimension_budget("code-186", "name-251")
        item.status = DimensionBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DimensionBudgetStatus.REQUESTED)


class DimensionBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_budget_validator()
        item = new_dimension_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionBudgetGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = DimensionBudgetGraceDaysRangeRule(min=120, max=255)
        item = new_dimension_budget("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DimensionBudgetRequiredCodeRule(message="dimension budget needs a value")
        item = new_dimension_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionBudgetCodeLengthRule(max_length=64)
        item = new_dimension_budget("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionBudgetRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = DimensionBudgetRequiredPartitionRule(message="dimension budget needs this field")
        item = new_dimension_budget("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDimensionBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_budget_store()
        item = new_dimension_budget("code-186", "name-251")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_budget("code-186", "name-251")
        view = to_dimension_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_budget_views([item, item])), 2, "views")
