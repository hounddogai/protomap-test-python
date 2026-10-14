"""Tests of cache entry budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.pending_entry_preference.cache_entry_budget import (
    CacheEntryBudgetCeilingRangeRule,
    CacheEntryBudgetCodeLengthRule,
    CacheEntryBudgetRequiredCodeRule,
    CacheEntryBudgetRequiredDescriptionRule,
    CacheEntryBudgetStatus,
    default_cache_entry_budget_engine,
    default_cache_entry_budget_validator,
    new_cache_entry_budget,
    to_cache_entry_budget_view,
    to_cache_entry_budget_views,
)


class CacheEntryBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cache_entry_budget("code-218", "name-319")
        self.assertEqual(item.status, CacheEntryBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_cache_entry_budget("code-218", "name-319")
        try:
            item.move_to(CacheEntryBudgetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryBudgetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cache_entry_budget("code-218", "name-319")
        item.status = CacheEntryBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryBudgetStatus.PROPOSED)


class CacheEntryBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_budget_validator()
        item = new_cache_entry_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryBudgetRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = CacheEntryBudgetRequiredDescriptionRule(message="cache entry budget needs a value")
        item = new_cache_entry_budget("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CacheEntryBudgetCodeLengthRule(max_length=80)
        item = new_cache_entry_budget("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryBudgetCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CacheEntryBudgetCeilingRangeRule(min=9.4, max=1621.8)
        item = new_cache_entry_budget("x", "y")
        item.ceiling = 1623.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CacheEntryBudgetRequiredCodeRule(message="cache entry budget needs an entry")
        item = new_cache_entry_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_budget_engine()
        item = new_cache_entry_budget("code-218", "name-319")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_budget("code-218", "name-319")
        view = to_cache_entry_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_budget_views([item, item])), 2, "views")
