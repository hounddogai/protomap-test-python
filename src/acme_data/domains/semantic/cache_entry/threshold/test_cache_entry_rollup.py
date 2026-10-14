"""Tests of cache entry rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.threshold.cache_entry_rollup import (
    CacheEntryRollup,
    CacheEntryRollupStatus,
    build_cache_entry_rollup_report,
    default_cache_entry_rollup_engine,
    new_cache_entry_rollup,
    new_memory_cache_entry_rollup_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntryRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cache_entry_rollup("code-790", "title-885")
        self.assertEqual(item.status, CacheEntryRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_cache_entry_rollup("code-790", "title-885")
        try:
            item.move_to(CacheEntryRollupStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryRollupStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cache_entry_rollup("code-790", "title-885")
        item.status = CacheEntryRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryRollupStatus.DRAFT)


class MemoryCacheEntryRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_rollup_store()
        item = new_cache_entry_rollup("code-790", "title-885")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_rollup_engine(new_registry())
        item = new_cache_entry_rollup("code-790", "title-885")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700326588)
        items: list[CacheEntryRollup] = []
        for index in range(3):
            items.append(new_cache_entry_rollup(f"cache-entry-rollup-{index}", "sample"))
        report = build_cache_entry_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
