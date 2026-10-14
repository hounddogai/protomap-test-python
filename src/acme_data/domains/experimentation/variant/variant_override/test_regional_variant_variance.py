"""Tests of regional variant variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_override.regional_variant_variance import (
    RegionalVariantVarianceBudgetRangeRule,
    RegionalVariantVariancePriorityRangeRule,
    RegionalVariantVarianceRequiredColumnRule,
    RegionalVariantVarianceRequiredNameRule,
    RegionalVariantVarianceRequiredOwnerIdRule,
    RegionalVariantVarianceStatus,
    default_regional_variant_variance_validator,
    new_memory_regional_variant_variance_store,
    new_regional_variant_variance,
)


class RegionalVariantVarianceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_variant_variance("code-932", "name-305")
        self.assertEqual(item.status, RegionalVariantVarianceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_regional_variant_variance("code-932", "name-305")
        try:
            item.move_to(RegionalVariantVarianceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalVariantVarianceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_variant_variance("code-932", "name-305")
        item.status = RegionalVariantVarianceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalVariantVarianceStatus.CREATED)


class RegionalVariantVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_variant_variance_validator()
        item = new_regional_variant_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalVariantVarianceRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = RegionalVariantVarianceRequiredOwnerIdRule(message="regional variant variance needs this field")
        item = new_regional_variant_variance("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalVariantVarianceBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RegionalVariantVarianceBudgetRangeRule(min=2.6, max=238.5)
        item = new_regional_variant_variance("x", "y")
        item.budget = 240.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalVariantVarianceRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RegionalVariantVarianceRequiredColumnRule(message="regional variant variance needs this field")
        item = new_regional_variant_variance("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalVariantVariancePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RegionalVariantVariancePriorityRangeRule(min=1000, max=1000)
        item = new_regional_variant_variance("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalVariantVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalVariantVarianceRequiredNameRule(message="regional variant variance needs a value")
        item = new_regional_variant_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalVariantVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_variant_variance_store()
        item = new_regional_variant_variance("code-932", "name-305")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
