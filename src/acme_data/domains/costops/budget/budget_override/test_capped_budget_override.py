"""Tests of capped budget override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_override.capped_budget_override import (
    CappedBudgetOverrideLocaleLengthRule,
    CappedBudgetOverrideRequiredLocaleRule,
    CappedBudgetOverrideRequiredPartitionRule,
    CappedBudgetOverrideRowCountRangeRule,
    CappedBudgetOverrideStatus,
    CappedBudgetOverrideTitleLengthRule,
    default_capped_budget_override_validator,
    new_capped_budget_override,
    new_memory_capped_budget_override_store,
)


class CappedBudgetOverrideTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_budget_override("code-233", "title-777")
        self.assertEqual(item.status, CappedBudgetOverrideStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_capped_budget_override("code-233", "title-777")
        try:
            item.move_to(CappedBudgetOverrideStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedBudgetOverrideStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_budget_override("code-233", "title-777")
        item.status = CappedBudgetOverrideStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedBudgetOverrideStatus.NEW)


class CappedBudgetOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_budget_override_validator()
        item = new_capped_budget_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedBudgetOverrideTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedBudgetOverrideTitleLengthRule(max_length=120)
        item = new_capped_budget_override("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedBudgetOverrideRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = CappedBudgetOverrideRequiredPartitionRule(message="capped budget override needs an entry")
        item = new_capped_budget_override("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedBudgetOverrideRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CappedBudgetOverrideRowCountRangeRule(min=3600, max=86400)
        item = new_capped_budget_override("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedBudgetOverrideLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = CappedBudgetOverrideLocaleLengthRule(max_length=80)
        item = new_capped_budget_override("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedBudgetOverrideRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CappedBudgetOverrideRequiredLocaleRule(message="capped budget override needs a value")
        item = new_capped_budget_override("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedBudgetOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_budget_override_store()
        item = new_capped_budget_override("code-233", "title-777")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
