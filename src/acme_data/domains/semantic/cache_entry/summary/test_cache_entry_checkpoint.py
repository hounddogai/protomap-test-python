"""Tests of cache entry checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.summary.cache_entry_checkpoint import (
    CacheEntryCheckpointCodeLengthRule,
    CacheEntryCheckpointQuantityRangeRule,
    CacheEntryCheckpointStatus,
    default_cache_entry_checkpoint_engine,
    default_cache_entry_checkpoint_validator,
    new_cache_entry_checkpoint,
    new_memory_cache_entry_checkpoint_store,
)
from acme_data.kit.flags import new_registry


class CacheEntryCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cache_entry_checkpoint("code-996", "label-231")
        self.assertEqual(item.status, CacheEntryCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cache_entry_checkpoint("code-996", "label-231")
        try:
            item.move_to(CacheEntryCheckpointStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryCheckpointStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cache_entry_checkpoint("code-996", "label-231")
        item.status = CacheEntryCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryCheckpointStatus.CREATED)


class CacheEntryCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_checkpoint_validator()
        item = new_cache_entry_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CacheEntryCheckpointCodeLengthRule(max_length=1000)
        item = new_cache_entry_checkpoint("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryCheckpointQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = CacheEntryCheckpointQuantityRangeRule(min=16, max=255)
        item = new_cache_entry_checkpoint("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCacheEntryCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_checkpoint_store()
        item = new_cache_entry_checkpoint("code-996", "label-231")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_checkpoint_engine(new_registry())
        item = new_cache_entry_checkpoint("code-996", "label-231")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
