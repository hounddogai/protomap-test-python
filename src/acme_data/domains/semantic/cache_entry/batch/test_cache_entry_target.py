"""Tests of cache entry target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.batch.cache_entry_target import (
    CacheEntryTargetStatus,
    default_cache_entry_target_engine,
    new_cache_entry_target,
    new_memory_cache_entry_target_store,
    to_cache_entry_target_view,
    to_cache_entry_target_views,
)
from acme_data.kit.flags import new_registry


class CacheEntryTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cache_entry_target("code-377", "name-548")
        self.assertEqual(item.status, CacheEntryTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_cache_entry_target("code-377", "name-548")
        try:
            item.move_to(CacheEntryTargetStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryTargetStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cache_entry_target("code-377", "name-548")
        item.status = CacheEntryTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryTargetStatus.PLANNED)


class MemoryCacheEntryTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_target_store()
        item = new_cache_entry_target("code-377", "name-548")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_target_engine(new_registry())
        item = new_cache_entry_target("code-377", "name-548")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_target("code-377", "name-548")
        view = to_cache_entry_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_target_views([item, item])), 2, "views")
