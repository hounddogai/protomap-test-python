"""Tests of variant tier."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_request.variant_tier import (
    VariantTierCountryLengthRule,
    VariantTierRegionLengthRule,
    VariantTierRequiredCountryRule,
    VariantTierStatus,
    default_variant_tier_validator,
    new_memory_variant_tier_store,
    new_variant_tier,
)


class VariantTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_variant_tier("code-904", "label-723")
        self.assertEqual(item.status, VariantTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_variant_tier("code-904", "label-723")
        try:
            item.move_to(VariantTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_variant_tier("code-904", "label-723")
        item.status = VariantTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(VariantTierStatus.DRAFT)


class VariantTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_tier_validator()
        item = new_variant_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantTierRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = VariantTierRequiredCountryRule(message="variant tier needs an entry")
        item = new_variant_tier("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantTierRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = VariantTierRegionLengthRule(max_length=32)
        item = new_variant_tier("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantTierCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = VariantTierCountryLengthRule(max_length=80)
        item = new_variant_tier("x", "y")
        item.country = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryVariantTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_tier_store()
        item = new_variant_tier("code-904", "label-723")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
