"""Tests of adaptive notebook schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.schedule.adaptive_notebook_schedule import (
    AdaptiveNotebookScheduleStatus,
    default_adaptive_notebook_schedule_engine,
    new_adaptive_notebook_schedule,
    new_memory_adaptive_notebook_schedule_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveNotebookScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_notebook_schedule("code-749", "label-645")
        self.assertEqual(item.status, AdaptiveNotebookScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_adaptive_notebook_schedule("code-749", "label-645")
        try:
            item.move_to(AdaptiveNotebookScheduleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveNotebookScheduleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_notebook_schedule("code-749", "label-645")
        item.status = AdaptiveNotebookScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveNotebookScheduleStatus.DRAFT)


class MemoryAdaptiveNotebookScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_notebook_schedule_store()
        item = new_adaptive_notebook_schedule("code-749", "label-645")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveNotebookScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_notebook_schedule_engine(new_registry())
        item = new_adaptive_notebook_schedule("code-749", "label-645")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
