"""Tests of cache entry rule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.baseline.cache_entry_rule import (
    CacheEntryRuleStatus,
    default_cache_entry_rule_engine,
    new_cache_entry_rule,
    new_memory_cache_entry_rule_store,
)
from acme_data.kit.flags import new_registry


class CacheEntryRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cache_entry_rule("code-615", "title-964")
        self.assertEqual(item.status, CacheEntryRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cache_entry_rule("code-615", "title-964")
        try:
            item.move_to(CacheEntryRuleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryRuleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cache_entry_rule("code-615", "title-964")
        item.status = CacheEntryRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryRuleStatus.NEW)


class MemoryCacheEntryRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_rule_store()
        item = new_cache_entry_rule("code-615", "title-964")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_rule_engine(new_registry())
        item = new_cache_entry_rule("code-615", "title-964")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
