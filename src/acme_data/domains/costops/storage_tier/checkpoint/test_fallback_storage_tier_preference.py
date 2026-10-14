"""Tests of fallback storage tier preference."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.checkpoint.fallback_storage_tier_preference import (
    FallbackStorageTierPreferenceStatus,
    new_fallback_storage_tier_preference,
    new_memory_fallback_storage_tier_preference_store,
    to_fallback_storage_tier_preference_view,
    to_fallback_storage_tier_preference_views,
)


class FallbackStorageTierPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_storage_tier_preference("code-374", "title-624")
        self.assertEqual(item.status, FallbackStorageTierPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_fallback_storage_tier_preference("code-374", "title-624")
        try:
            item.move_to(FallbackStorageTierPreferenceStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStorageTierPreferenceStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_storage_tier_preference("code-374", "title-624")
        item.status = FallbackStorageTierPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStorageTierPreferenceStatus.IDLE)


class MemoryFallbackStorageTierPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_storage_tier_preference_store()
        item = new_fallback_storage_tier_preference("code-374", "title-624")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackStorageTierPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_storage_tier_preference("code-374", "title-624")
        view = to_fallback_storage_tier_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_storage_tier_preference_views([item, item])), 2, "views")
