"""Tests of tiered measure slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.segment.tiered_measure_slot import (
    TieredMeasureSlotStatus,
    default_tiered_measure_slot_engine,
    new_memory_tiered_measure_slot_store,
    new_tiered_measure_slot,
)


class TieredMeasureSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_measure_slot("code-472", "label-345")
        self.assertEqual(item.status, TieredMeasureSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_tiered_measure_slot("code-472", "label-345")
        try:
            item.move_to(TieredMeasureSlotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMeasureSlotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_measure_slot("code-472", "label-345")
        item.status = TieredMeasureSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredMeasureSlotStatus.IDLE)


class MemoryTieredMeasureSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_measure_slot_store()
        item = new_tiered_measure_slot("code-472", "label-345")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMeasureSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_measure_slot_engine()
        item = new_tiered_measure_slot("code-472", "label-345")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
