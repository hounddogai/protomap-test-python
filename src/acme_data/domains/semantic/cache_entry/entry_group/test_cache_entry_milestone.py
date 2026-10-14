"""Tests of cache entry milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_group.cache_entry_milestone import (
    CacheEntryMilestoneStatus,
    default_cache_entry_milestone_engine,
    new_cache_entry_milestone,
    new_memory_cache_entry_milestone_store,
)
from acme_data.kit.flags import new_registry


class CacheEntryMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cache_entry_milestone("code-276", "name-969")
        self.assertEqual(item.status, CacheEntryMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_cache_entry_milestone("code-276", "name-969")
        try:
            item.move_to(CacheEntryMilestoneStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryMilestoneStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cache_entry_milestone("code-276", "name-969")
        item.status = CacheEntryMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryMilestoneStatus.DRAFT)


class MemoryCacheEntryMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_milestone_store()
        item = new_cache_entry_milestone("code-276", "name-969")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_milestone_engine(new_registry())
        item = new_cache_entry_milestone("code-276", "name-969")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
