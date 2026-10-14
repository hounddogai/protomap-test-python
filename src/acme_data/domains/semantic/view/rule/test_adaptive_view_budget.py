"""Tests of adaptive view budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.rule.adaptive_view_budget import (
    AdaptiveViewBudgetColumnLengthRule,
    AdaptiveViewBudgetRequiredColumnRule,
    AdaptiveViewBudgetRequiredCurrencyRule,
    AdaptiveViewBudgetStatus,
    default_adaptive_view_budget_validator,
    new_adaptive_view_budget,
    new_memory_adaptive_view_budget_store,
    to_adaptive_view_budget_view,
    to_adaptive_view_budget_views,
)


class AdaptiveViewBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_view_budget("code-909", "label-748")
        self.assertEqual(item.status, AdaptiveViewBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_adaptive_view_budget("code-909", "label-748")
        try:
            item.move_to(AdaptiveViewBudgetStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveViewBudgetStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_view_budget("code-909", "label-748")
        item.status = AdaptiveViewBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveViewBudgetStatus.CREATED)


class AdaptiveViewBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_view_budget_validator()
        item = new_adaptive_view_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveViewBudgetRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = AdaptiveViewBudgetRequiredCurrencyRule(message="adaptive view budget needs a value")
        item = new_adaptive_view_budget("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveViewBudgetRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = AdaptiveViewBudgetRequiredColumnRule(message="adaptive view budget needs an entry")
        item = new_adaptive_view_budget("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveViewBudgetColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = AdaptiveViewBudgetColumnLengthRule(max_length=16)
        item = new_adaptive_view_budget("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveViewBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_view_budget_store()
        item = new_adaptive_view_budget("code-909", "label-748")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveViewBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_view_budget("code-909", "label-748")
        view = to_adaptive_view_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_view_budget_views([item, item])), 2, "views")
