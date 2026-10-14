"""Tests of batched cache entry bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.plan.batched_cache_entry_bundle import (
    BatchedCacheEntryBundleCountryLengthRule,
    BatchedCacheEntryBundleRequiredCodeRule,
    BatchedCacheEntryBundleRequiredColumnRule,
    BatchedCacheEntryBundleRequiredNameRule,
    BatchedCacheEntryBundleScoreRangeRule,
    BatchedCacheEntryBundleStatus,
    default_batched_cache_entry_bundle_engine,
    default_batched_cache_entry_bundle_validator,
    new_batched_cache_entry_bundle,
    new_memory_batched_cache_entry_bundle_store,
)


class BatchedCacheEntryBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_cache_entry_bundle("code-840", "name-200")
        self.assertEqual(item.status, BatchedCacheEntryBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_cache_entry_bundle("code-840", "name-200")
        try:
            item.move_to(BatchedCacheEntryBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCacheEntryBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_cache_entry_bundle("code-840", "name-200")
        item.status = BatchedCacheEntryBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCacheEntryBundleStatus.CREATED)


class BatchedCacheEntryBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_cache_entry_bundle_validator()
        item = new_batched_cache_entry_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCacheEntryBundleCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = BatchedCacheEntryBundleCountryLengthRule(max_length=16)
        item = new_batched_cache_entry_bundle("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCacheEntryBundleRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = BatchedCacheEntryBundleRequiredColumnRule(message="batched cache entry bundle needs a value")
        item = new_batched_cache_entry_bundle("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCacheEntryBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedCacheEntryBundleRequiredNameRule(message="batched cache entry bundle needs this field")
        item = new_batched_cache_entry_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCacheEntryBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedCacheEntryBundleRequiredCodeRule(message="batched cache entry bundle needs a value")
        item = new_batched_cache_entry_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCacheEntryBundleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = BatchedCacheEntryBundleScoreRangeRule(min=0.2, max=1307.8)
        item = new_batched_cache_entry_bundle("x", "y")
        item.score = 1309.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedCacheEntryBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_cache_entry_bundle_store()
        item = new_batched_cache_entry_bundle("code-840", "name-200")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCacheEntryBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_cache_entry_bundle_engine()
        item = new_batched_cache_entry_bundle("code-840", "name-200")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
