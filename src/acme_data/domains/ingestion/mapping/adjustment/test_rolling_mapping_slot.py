"""Tests of rolling mapping slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.adjustment.rolling_mapping_slot import (
    RollingMappingSlotStatus,
    default_rolling_mapping_slot_engine,
    new_memory_rolling_mapping_slot_store,
    new_rolling_mapping_slot,
)


class RollingMappingSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_mapping_slot("code-816", "label-304")
        self.assertEqual(item.status, RollingMappingSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rolling_mapping_slot("code-816", "label-304")
        try:
            item.move_to(RollingMappingSlotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMappingSlotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_mapping_slot("code-816", "label-304")
        item.status = RollingMappingSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingMappingSlotStatus.DRAFT)


class MemoryRollingMappingSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_mapping_slot_store()
        item = new_rolling_mapping_slot("code-816", "label-304")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMappingSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_mapping_slot_engine()
        item = new_rolling_mapping_slot("code-816", "label-304")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
