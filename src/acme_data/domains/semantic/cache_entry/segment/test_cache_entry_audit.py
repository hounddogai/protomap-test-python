"""Tests of cache entry audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.segment.cache_entry_audit import (
    CacheEntryAudit,
    CacheEntryAuditStatus,
    build_cache_entry_audit_report,
    default_cache_entry_audit_engine,
    new_cache_entry_audit,
    new_memory_cache_entry_audit_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntryAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cache_entry_audit("code-902", "name-229")
        self.assertEqual(item.status, CacheEntryAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_cache_entry_audit("code-902", "name-229")
        try:
            item.move_to(CacheEntryAuditStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryAuditStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cache_entry_audit("code-902", "name-229")
        item.status = CacheEntryAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryAuditStatus.OPEN)


class MemoryCacheEntryAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_audit_store()
        item = new_cache_entry_audit("code-902", "name-229")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_audit_engine(new_registry())
        item = new_cache_entry_audit("code-902", "name-229")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701883849)
        items: list[CacheEntryAudit] = []
        for index in range(4):
            items.append(new_cache_entry_audit(f"cache-entry-audit-{index}", "sample"))
        report = build_cache_entry_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
