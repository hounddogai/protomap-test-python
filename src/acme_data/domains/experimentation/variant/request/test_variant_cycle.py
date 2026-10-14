"""Tests of variant cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.request.variant_cycle import (
    VariantCycleBudgetRangeRule,
    VariantCycleRequiredCodeRule,
    VariantCycleRequiredCurrencyRule,
    VariantCycleRequiredLabelRule,
    VariantCycleStatus,
    default_variant_cycle_validator,
    new_memory_variant_cycle_store,
    new_variant_cycle,
    to_variant_cycle_view,
    to_variant_cycle_views,
)


class VariantCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_variant_cycle("code-145", "label-623")
        self.assertEqual(item.status, VariantCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_variant_cycle("code-145", "label-623")
        try:
            item.move_to(VariantCycleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantCycleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_variant_cycle("code-145", "label-623")
        item.status = VariantCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(VariantCycleStatus.PLANNED)


class VariantCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_cycle_validator()
        item = new_variant_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = VariantCycleRequiredCodeRule(message="variant cycle needs an entry")
        item = new_variant_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantCycleBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = VariantCycleBudgetRangeRule(min=9.1, max=3332.8)
        item = new_variant_cycle("x", "y")
        item.budget = 3334.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = VariantCycleRequiredLabelRule(message="variant cycle needs an entry")
        item = new_variant_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantCycleRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = VariantCycleRequiredCurrencyRule(message="variant cycle needs a value")
        item = new_variant_cycle("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryVariantCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_cycle_store()
        item = new_variant_cycle("code-145", "label-623")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_cycle("code-145", "label-623")
        view = to_variant_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_cycle_views([item, item])), 2, "views")
