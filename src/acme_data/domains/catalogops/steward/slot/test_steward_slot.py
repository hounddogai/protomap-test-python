"""Tests of steward slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.slot.steward_slot import (
    StewardSlotStatus,
    default_steward_slot_engine,
    new_memory_steward_slot_store,
    new_steward_slot,
)


class StewardSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_steward_slot("code-326", "label-567")
        self.assertEqual(item.status, StewardSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_steward_slot("code-326", "label-567")
        try:
            item.move_to(StewardSlotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardSlotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_steward_slot("code-326", "label-567")
        item.status = StewardSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StewardSlotStatus.DRAFT)


class MemoryStewardSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_slot_store()
        item = new_steward_slot("code-326", "label-567")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_slot_engine()
        item = new_steward_slot("code-326", "label-567")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
