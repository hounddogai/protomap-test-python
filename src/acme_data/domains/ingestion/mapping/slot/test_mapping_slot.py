"""Tests of mapping slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.slot.mapping_slot import (
    MappingSlotStatus,
    default_mapping_slot_engine,
    new_mapping_slot,
)


class MappingSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_mapping_slot("code-609", "title-713")
        self.assertEqual(item.status, MappingSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_mapping_slot("code-609", "title-713")
        try:
            item.move_to(MappingSlotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingSlotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_mapping_slot("code-609", "title-713")
        item.status = MappingSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MappingSlotStatus.NEW)


class MappingSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_slot_engine()
        item = new_mapping_slot("code-609", "title-713")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
