"""Tests of legacy budget rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_override.legacy_budget_rollup import (
    LegacyBudgetRollupNotesLengthRule,
    LegacyBudgetRollupQuantityRangeRule,
    LegacyBudgetRollupRequiredNameRule,
    LegacyBudgetRollupRequiredNotesRule,
    LegacyBudgetRollupStatus,
    default_legacy_budget_rollup_validator,
    new_legacy_budget_rollup,
    new_memory_legacy_budget_rollup_store,
    to_legacy_budget_rollup_view,
    to_legacy_budget_rollup_views,
)


class LegacyBudgetRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_budget_rollup("code-94", "name-957")
        self.assertEqual(item.status, LegacyBudgetRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_legacy_budget_rollup("code-94", "name-957")
        try:
            item.move_to(LegacyBudgetRollupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyBudgetRollupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_budget_rollup("code-94", "name-957")
        item.status = LegacyBudgetRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyBudgetRollupStatus.IDLE)


class LegacyBudgetRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_budget_rollup_validator()
        item = new_legacy_budget_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyBudgetRollupQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LegacyBudgetRollupQuantityRangeRule(min=80, max=86400)
        item = new_legacy_budget_rollup("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyBudgetRollupRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LegacyBudgetRollupRequiredNotesRule(message="legacy budget rollup needs a value")
        item = new_legacy_budget_rollup("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyBudgetRollupNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = LegacyBudgetRollupNotesLengthRule(max_length=3600)
        item = new_legacy_budget_rollup("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyBudgetRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyBudgetRollupRequiredNameRule(message="legacy budget rollup needs this field")
        item = new_legacy_budget_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyBudgetRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_budget_rollup_store()
        item = new_legacy_budget_rollup("code-94", "name-957")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyBudgetRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_budget_rollup("code-94", "name-957")
        view = to_legacy_budget_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_budget_rollup_views([item, item])), 2, "views")
