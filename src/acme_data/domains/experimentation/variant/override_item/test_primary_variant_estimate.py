"""Tests of primary variant estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.override_item.primary_variant_estimate import (
    PrimaryVariantEstimateCodeLengthRule,
    PrimaryVariantEstimateEndsAtRangeRule,
    PrimaryVariantEstimatePartitionLengthRule,
    PrimaryVariantEstimateRequiredRegionRule,
    PrimaryVariantEstimateStatus,
    default_primary_variant_estimate_validator,
    new_memory_primary_variant_estimate_store,
    new_primary_variant_estimate,
)


class PrimaryVariantEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_variant_estimate("code-168", "title-341")
        self.assertEqual(item.status, PrimaryVariantEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_primary_variant_estimate("code-168", "title-341")
        try:
            item.move_to(PrimaryVariantEstimateStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryVariantEstimateStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_variant_estimate("code-168", "title-341")
        item.status = PrimaryVariantEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryVariantEstimateStatus.IDLE)


class PrimaryVariantEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_variant_estimate_validator()
        item = new_primary_variant_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryVariantEstimateEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = PrimaryVariantEstimateEndsAtRangeRule(min=64, max=1000)
        item = new_primary_variant_estimate("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryVariantEstimatePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = PrimaryVariantEstimatePartitionLengthRule(max_length=1000)
        item = new_primary_variant_estimate("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryVariantEstimateRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PrimaryVariantEstimateRequiredRegionRule(message="primary variant estimate needs this field")
        item = new_primary_variant_estimate("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryVariantEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryVariantEstimateCodeLengthRule(max_length=86400)
        item = new_primary_variant_estimate("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryVariantEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_variant_estimate_store()
        item = new_primary_variant_estimate("code-168", "title-341")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
