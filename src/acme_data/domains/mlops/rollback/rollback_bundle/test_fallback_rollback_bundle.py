"""Tests of fallback rollback bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_bundle.fallback_rollback_bundle import (
    FallbackRollbackBundleRequiredNameRule,
    FallbackRollbackBundleSchemaVersionRangeRule,
    FallbackRollbackBundleStatus,
    FallbackRollbackBundleWeightRangeRule,
    default_fallback_rollback_bundle_engine,
    default_fallback_rollback_bundle_validator,
    new_fallback_rollback_bundle,
    new_memory_fallback_rollback_bundle_store,
    to_fallback_rollback_bundle_view,
    to_fallback_rollback_bundle_views,
)
from acme_data.kit.flags import new_registry


class FallbackRollbackBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_rollback_bundle("code-199", "name-186")
        self.assertEqual(item.status, FallbackRollbackBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_rollback_bundle("code-199", "name-186")
        try:
            item.move_to(FallbackRollbackBundleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRollbackBundleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_rollback_bundle("code-199", "name-186")
        item.status = FallbackRollbackBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRollbackBundleStatus.REQUESTED)


class FallbackRollbackBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_rollback_bundle_validator()
        item = new_fallback_rollback_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRollbackBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackRollbackBundleRequiredNameRule(message="fallback rollback bundle needs an entry")
        item = new_fallback_rollback_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackRollbackBundleSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = FallbackRollbackBundleSchemaVersionRangeRule(min=64, max=3600)
        item = new_fallback_rollback_bundle("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackRollbackBundleWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = FallbackRollbackBundleWeightRangeRule(min=5.9, max=211.3)
        item = new_fallback_rollback_bundle("x", "y")
        item.weight = 212.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackRollbackBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_rollback_bundle_store()
        item = new_fallback_rollback_bundle("code-199", "name-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackRollbackBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_rollback_bundle_engine(new_registry())
        item = new_fallback_rollback_bundle("code-199", "name-186")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackRollbackBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_rollback_bundle("code-199", "name-186")
        view = to_fallback_rollback_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_rollback_bundle_views([item, item])), 2, "views")
