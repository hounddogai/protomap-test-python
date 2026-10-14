"""Tests of cache entry bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.pending_entry_preference.cache_entry_bundle import (
    CacheEntryBundleStatus,
    new_cache_entry_bundle,
    new_memory_cache_entry_bundle_store,
)


class CacheEntryBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cache_entry_bundle("code-7", "title-106")
        self.assertEqual(item.status, CacheEntryBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_cache_entry_bundle("code-7", "title-106")
        try:
            item.move_to(CacheEntryBundleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryBundleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cache_entry_bundle("code-7", "title-106")
        item.status = CacheEntryBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryBundleStatus.DRAFT)


class MemoryCacheEntryBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_bundle_store()
        item = new_cache_entry_bundle("code-7", "title-106")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
