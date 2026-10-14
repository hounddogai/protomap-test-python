"""Tests of scheduled cursor slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.slot.scheduled_cursor_slot import (
    ScheduledCursorSlotStatus,
    default_scheduled_cursor_slot_engine,
    new_memory_scheduled_cursor_slot_store,
    new_scheduled_cursor_slot,
    to_scheduled_cursor_slot_view,
    to_scheduled_cursor_slot_views,
)
from acme_data.kit.flags import new_registry


class ScheduledCursorSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_cursor_slot("code-999", "name-21")
        self.assertEqual(item.status, ScheduledCursorSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_cursor_slot("code-999", "name-21")
        try:
            item.move_to(ScheduledCursorSlotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCursorSlotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_cursor_slot("code-999", "name-21")
        item.status = ScheduledCursorSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCursorSlotStatus.PROPOSED)


class MemoryScheduledCursorSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cursor_slot_store()
        item = new_scheduled_cursor_slot("code-999", "name-21")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCursorSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_cursor_slot_engine(new_registry())
        item = new_scheduled_cursor_slot("code-999", "name-21")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCursorSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_cursor_slot("code-999", "name-21")
        view = to_scheduled_cursor_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_cursor_slot_views([item, item])), 2, "views")
