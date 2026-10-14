"""Tests of storage tier item."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.item.storage_tier_item import (
    StorageTierItemStatus,
    default_storage_tier_item_engine,
    new_memory_storage_tier_item_store,
    new_storage_tier_item,
    to_storage_tier_item_view,
    to_storage_tier_item_views,
)


class StorageTierItemTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_storage_tier_item("code-973", "name-837")
        self.assertEqual(item.status, StorageTierItemStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_storage_tier_item("code-973", "name-837")
        try:
            item.move_to(StorageTierItemStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierItemStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_storage_tier_item("code-973", "name-837")
        item.status = StorageTierItemStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierItemStatus.IDLE)


class MemoryStorageTierItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_item_store()
        item = new_storage_tier_item("code-973", "name-837")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_item_engine()
        item = new_storage_tier_item("code-973", "name-837")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_item("code-973", "name-837")
        view = to_storage_tier_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_item_views([item, item])), 2, "views")
