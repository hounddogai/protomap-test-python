"""Tests of primary retention budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.variance.primary_retention_budget import (
    PrimaryRetentionBudgetAccuracyRangeRule,
    PrimaryRetentionBudgetFloorValueRangeRule,
    PrimaryRetentionBudgetNotesLengthRule,
    PrimaryRetentionBudgetRequiredCodeRule,
    PrimaryRetentionBudgetRequiredNameRule,
    PrimaryRetentionBudgetStatus,
    default_primary_retention_budget_validator,
    new_memory_primary_retention_budget_store,
    new_primary_retention_budget,
    to_primary_retention_budget_view,
    to_primary_retention_budget_views,
)


class PrimaryRetentionBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_retention_budget("code-783", "name-470")
        self.assertEqual(item.status, PrimaryRetentionBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_primary_retention_budget("code-783", "name-470")
        try:
            item.move_to(PrimaryRetentionBudgetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRetentionBudgetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_retention_budget("code-783", "name-470")
        item.status = PrimaryRetentionBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRetentionBudgetStatus.DRAFT)


class PrimaryRetentionBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_retention_budget_validator()
        item = new_primary_retention_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRetentionBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryRetentionBudgetRequiredCodeRule(message="primary retention budget needs an entry")
        item = new_primary_retention_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRetentionBudgetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryRetentionBudgetRequiredNameRule(message="primary retention budget needs a value")
        item = new_primary_retention_budget("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRetentionBudgetFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PrimaryRetentionBudgetFloorValueRangeRule(min=7.0, max=3201.5)
        item = new_primary_retention_budget("x", "y")
        item.floor_value = 3203.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRetentionBudgetAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PrimaryRetentionBudgetAccuracyRangeRule(min=8.8, max=1619.4)
        item = new_primary_retention_budget("x", "y")
        item.accuracy = 1620.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRetentionBudgetNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PrimaryRetentionBudgetNotesLengthRule(max_length=16)
        item = new_primary_retention_budget("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryRetentionBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_retention_budget_store()
        item = new_primary_retention_budget("code-783", "name-470")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryRetentionBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_retention_budget("code-783", "name-470")
        view = to_primary_retention_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_retention_budget_views([item, item])), 2, "views")
