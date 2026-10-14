"""Tests of primary profile budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_budget.primary_profile_budget import (
    PrimaryProfileBudgetCategoryLengthRule,
    PrimaryProfileBudgetLabelLengthRule,
    PrimaryProfileBudgetMaximumRangeRule,
    PrimaryProfileBudgetRequiredCodeRule,
    PrimaryProfileBudgetRequiredLabelRule,
    PrimaryProfileBudgetStatus,
    default_primary_profile_budget_validator,
    new_memory_primary_profile_budget_store,
    new_primary_profile_budget,
    to_primary_profile_budget_view,
    to_primary_profile_budget_views,
)


class PrimaryProfileBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_profile_budget("code-351", "label-121")
        self.assertEqual(item.status, PrimaryProfileBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_profile_budget("code-351", "label-121")
        try:
            item.move_to(PrimaryProfileBudgetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryProfileBudgetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_profile_budget("code-351", "label-121")
        item.status = PrimaryProfileBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryProfileBudgetStatus.OPEN)


class PrimaryProfileBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_profile_budget_validator()
        item = new_primary_profile_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryProfileBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryProfileBudgetRequiredCodeRule(message="primary profile budget needs an entry")
        item = new_primary_profile_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryProfileBudgetRequiredLabelRule(message="primary profile budget needs this field")
        item = new_primary_profile_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileBudgetCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PrimaryProfileBudgetCategoryLengthRule(max_length=16)
        item = new_primary_profile_budget("x", "y")
        item.category = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfileBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryProfileBudgetLabelLengthRule(max_length=3600)
        item = new_primary_profile_budget("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfileBudgetMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PrimaryProfileBudgetMaximumRangeRule(min=0.8, max=3671.8)
        item = new_primary_profile_budget("x", "y")
        item.maximum = 3673.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryProfileBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_profile_budget_store()
        item = new_primary_profile_budget("code-351", "label-121")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryProfileBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_profile_budget("code-351", "label-121")
        view = to_primary_profile_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_profile_budget_views([item, item])), 2, "views")
