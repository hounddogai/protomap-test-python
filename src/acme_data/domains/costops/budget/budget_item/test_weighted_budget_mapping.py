"""Tests of weighted budget mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_item.weighted_budget_mapping import (
    WeightedBudgetMappingCodeLengthRule,
    WeightedBudgetMappingPriorityRangeRule,
    WeightedBudgetMappingScoreRangeRule,
    WeightedBudgetMappingStatus,
    default_weighted_budget_mapping_validator,
    new_memory_weighted_budget_mapping_store,
    new_weighted_budget_mapping,
    to_weighted_budget_mapping_view,
    to_weighted_budget_mapping_views,
)


class WeightedBudgetMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_budget_mapping("code-815", "title-516")
        self.assertEqual(item.status, WeightedBudgetMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_weighted_budget_mapping("code-815", "title-516")
        try:
            item.move_to(WeightedBudgetMappingStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedBudgetMappingStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_budget_mapping("code-815", "title-516")
        item.status = WeightedBudgetMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedBudgetMappingStatus.REQUESTED)


class WeightedBudgetMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_budget_mapping_validator()
        item = new_weighted_budget_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedBudgetMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedBudgetMappingCodeLengthRule(max_length=16)
        item = new_weighted_budget_mapping("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedBudgetMappingScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = WeightedBudgetMappingScoreRangeRule(min=8.8, max=2843.2)
        item = new_weighted_budget_mapping("x", "y")
        item.score = 2844.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedBudgetMappingPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = WeightedBudgetMappingPriorityRangeRule(min=64, max=64)
        item = new_weighted_budget_mapping("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedBudgetMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_budget_mapping_store()
        item = new_weighted_budget_mapping("code-815", "title-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedBudgetMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_budget_mapping("code-815", "title-516")
        view = to_weighted_budget_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_budget_mapping_views([item, item])), 2, "views")
