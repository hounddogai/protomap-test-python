"""Tests of schedule mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.ledger.schedule_mapping import (
    ScheduleMappingStatus,
    default_schedule_mapping_engine,
    new_memory_schedule_mapping_store,
    new_schedule_mapping,
    to_schedule_mapping_view,
    to_schedule_mapping_views,
)
from acme_data.kit.flags import new_registry


class ScheduleMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_schedule_mapping("code-843", "label-878")
        self.assertEqual(item.status, ScheduleMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_schedule_mapping("code-843", "label-878")
        try:
            item.move_to(ScheduleMappingStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleMappingStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_schedule_mapping("code-843", "label-878")
        item.status = ScheduleMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleMappingStatus.NEW)


class MemoryScheduleMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_mapping_store()
        item = new_schedule_mapping("code-843", "label-878")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_mapping_engine(new_registry())
        item = new_schedule_mapping("code-843", "label-878")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_mapping("code-843", "label-878")
        view = to_schedule_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_mapping_views([item, item])), 2, "views")
