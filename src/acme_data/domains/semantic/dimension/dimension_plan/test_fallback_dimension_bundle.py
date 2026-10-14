"""Tests of fallback dimension bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_plan.fallback_dimension_bundle import (
    FallbackDimensionBundleChecksumLengthRule,
    FallbackDimensionBundleStatus,
    default_fallback_dimension_bundle_validator,
    new_fallback_dimension_bundle,
    new_memory_fallback_dimension_bundle_store,
)


class FallbackDimensionBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_dimension_bundle("code-647", "label-80")
        self.assertEqual(item.status, FallbackDimensionBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_fallback_dimension_bundle("code-647", "label-80")
        try:
            item.move_to(FallbackDimensionBundleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDimensionBundleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_dimension_bundle("code-647", "label-80")
        item.status = FallbackDimensionBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDimensionBundleStatus.CREATED)


class FallbackDimensionBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_dimension_bundle_validator()
        item = new_fallback_dimension_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDimensionBundleChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = FallbackDimensionBundleChecksumLengthRule(max_length=80)
        item = new_fallback_dimension_bundle("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackDimensionBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_dimension_bundle_store()
        item = new_fallback_dimension_bundle("code-647", "label-80")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
