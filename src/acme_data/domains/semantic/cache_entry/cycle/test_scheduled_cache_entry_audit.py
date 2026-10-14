"""Tests of scheduled cache entry audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.cycle.scheduled_cache_entry_audit import (
    ScheduledCacheEntryAuditStatus,
    default_scheduled_cache_entry_audit_engine,
    new_memory_scheduled_cache_entry_audit_store,
    new_scheduled_cache_entry_audit,
    to_scheduled_cache_entry_audit_view,
    to_scheduled_cache_entry_audit_views,
)


class ScheduledCacheEntryAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_cache_entry_audit("code-824", "name-141")
        self.assertEqual(item.status, ScheduledCacheEntryAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_scheduled_cache_entry_audit("code-824", "name-141")
        try:
            item.move_to(ScheduledCacheEntryAuditStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCacheEntryAuditStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_cache_entry_audit("code-824", "name-141")
        item.status = ScheduledCacheEntryAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCacheEntryAuditStatus.REQUESTED)


class MemoryScheduledCacheEntryAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cache_entry_audit_store()
        item = new_scheduled_cache_entry_audit("code-824", "name-141")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCacheEntryAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_cache_entry_audit_engine()
        item = new_scheduled_cache_entry_audit("code-824", "name-141")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCacheEntryAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_cache_entry_audit("code-824", "name-141")
        view = to_scheduled_cache_entry_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_cache_entry_audit_views([item, item])), 2, "views")
