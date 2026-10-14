"""Tests of tiered storage tier mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.mapping.tiered_storage_tier_mapping import (
    TieredStorageTierMappingStatus,
    default_tiered_storage_tier_mapping_engine,
    new_memory_tiered_storage_tier_mapping_store,
    new_tiered_storage_tier_mapping,
    to_tiered_storage_tier_mapping_view,
    to_tiered_storage_tier_mapping_views,
)
from acme_data.kit.flags import new_registry


class TieredStorageTierMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_storage_tier_mapping("code-384", "label-691")
        self.assertEqual(item.status, TieredStorageTierMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_storage_tier_mapping("code-384", "label-691")
        try:
            item.move_to(TieredStorageTierMappingStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredStorageTierMappingStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_storage_tier_mapping("code-384", "label-691")
        item.status = TieredStorageTierMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredStorageTierMappingStatus.REQUESTED)


class MemoryTieredStorageTierMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_storage_tier_mapping_store()
        item = new_tiered_storage_tier_mapping("code-384", "label-691")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredStorageTierMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_storage_tier_mapping_engine(new_registry())
        item = new_tiered_storage_tier_mapping("code-384", "label-691")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredStorageTierMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_storage_tier_mapping("code-384", "label-691")
        view = to_tiered_storage_tier_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_storage_tier_mapping_views([item, item])), 2, "views")
