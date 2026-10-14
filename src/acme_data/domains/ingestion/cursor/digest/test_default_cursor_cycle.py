"""Tests of default cursor cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.digest.default_cursor_cycle import (
    DefaultCursorCycleStatus,
    default_default_cursor_cycle_engine,
    new_default_cursor_cycle,
    new_memory_default_cursor_cycle_store,
    to_default_cursor_cycle_view,
    to_default_cursor_cycle_views,
)
from acme_data.kit.flags import new_registry


class DefaultCursorCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_cursor_cycle("code-854", "title-828")
        self.assertEqual(item.status, DefaultCursorCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_cursor_cycle("code-854", "title-828")
        try:
            item.move_to(DefaultCursorCycleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCursorCycleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_cursor_cycle("code-854", "title-828")
        item.status = DefaultCursorCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCursorCycleStatus.PLANNED)


class MemoryDefaultCursorCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cursor_cycle_store()
        item = new_default_cursor_cycle("code-854", "title-828")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCursorCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_cursor_cycle_engine(new_registry())
        item = new_default_cursor_cycle("code-854", "title-828")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCursorCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_cursor_cycle("code-854", "title-828")
        view = to_default_cursor_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_cursor_cycle_views([item, item])), 2, "views")
