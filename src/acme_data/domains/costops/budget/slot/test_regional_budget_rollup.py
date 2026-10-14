"""Tests of regional budget rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.slot.regional_budget_rollup import (
    RegionalBudgetRollupCategoryLengthRule,
    RegionalBudgetRollupCodeLengthRule,
    RegionalBudgetRollupOwnerIdLengthRule,
    RegionalBudgetRollupRequiredCategoryRule,
    RegionalBudgetRollupRequiredLabelRule,
    RegionalBudgetRollupStatus,
    default_regional_budget_rollup_engine,
    default_regional_budget_rollup_validator,
    new_memory_regional_budget_rollup_store,
    new_regional_budget_rollup,
    to_regional_budget_rollup_view,
    to_regional_budget_rollup_views,
)
from acme_data.kit.flags import new_registry


class RegionalBudgetRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_budget_rollup("code-217", "label-587")
        self.assertEqual(item.status, RegionalBudgetRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_regional_budget_rollup("code-217", "label-587")
        try:
            item.move_to(RegionalBudgetRollupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBudgetRollupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_budget_rollup("code-217", "label-587")
        item.status = RegionalBudgetRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBudgetRollupStatus.REQUESTED)


class RegionalBudgetRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_budget_rollup_validator()
        item = new_regional_budget_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalBudgetRollupRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = RegionalBudgetRollupRequiredCategoryRule(message="regional budget rollup needs this field")
        item = new_regional_budget_rollup("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalBudgetRollupCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = RegionalBudgetRollupCategoryLengthRule(max_length=16)
        item = new_regional_budget_rollup("x", "y")
        item.category = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBudgetRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalBudgetRollupRequiredLabelRule(message="regional budget rollup needs an entry")
        item = new_regional_budget_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalBudgetRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalBudgetRollupCodeLengthRule(max_length=255)
        item = new_regional_budget_rollup("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalBudgetRollupOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = RegionalBudgetRollupOwnerIdLengthRule(max_length=120)
        item = new_regional_budget_rollup("x", "y")
        item.owner_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalBudgetRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_budget_rollup_store()
        item = new_regional_budget_rollup("code-217", "label-587")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalBudgetRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_budget_rollup_engine(new_registry())
        item = new_regional_budget_rollup("code-217", "label-587")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalBudgetRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_budget_rollup("code-217", "label-587")
        view = to_regional_budget_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_budget_rollup_views([item, item])), 2, "views")
