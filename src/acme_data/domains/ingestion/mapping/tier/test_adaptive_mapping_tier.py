"""Tests of adaptive mapping tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.tier.adaptive_mapping_tier import (
    AdaptiveMappingTierStatus,
    new_adaptive_mapping_tier,
    new_memory_adaptive_mapping_tier_store,
)


class AdaptiveMappingTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_mapping_tier("code-808", "title-275")
        self.assertEqual(item.status, AdaptiveMappingTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_adaptive_mapping_tier("code-808", "title-275")
        try:
            item.move_to(AdaptiveMappingTierStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMappingTierStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_mapping_tier("code-808", "title-275")
        item.status = AdaptiveMappingTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMappingTierStatus.NEW)


class MemoryAdaptiveMappingTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_mapping_tier_store()
        item = new_adaptive_mapping_tier("code-808", "title-275")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
