"""Tests of capped mapping tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_tier.capped_mapping_tier import (
    CappedMappingTierStatus,
    default_capped_mapping_tier_engine,
    new_capped_mapping_tier,
    new_memory_capped_mapping_tier_store,
)
from acme_data.kit.flags import new_registry


class CappedMappingTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_mapping_tier("code-69", "name-603")
        self.assertEqual(item.status, CappedMappingTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_capped_mapping_tier("code-69", "name-603")
        try:
            item.move_to(CappedMappingTierStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMappingTierStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_mapping_tier("code-69", "name-603")
        item.status = CappedMappingTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedMappingTierStatus.CREATED)


class MemoryCappedMappingTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_mapping_tier_store()
        item = new_capped_mapping_tier("code-69", "name-603")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedMappingTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_mapping_tier_engine(new_registry())
        item = new_capped_mapping_tier("code-69", "name-603")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
