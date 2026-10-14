"""Tests of primary sync run cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_milestone.primary_sync_run_cycle import (
    PrimarySyncRunCycleStatus,
    default_primary_sync_run_cycle_engine,
    new_memory_primary_sync_run_cycle_store,
    new_primary_sync_run_cycle,
)


class PrimarySyncRunCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_sync_run_cycle("code-31", "title-411")
        self.assertEqual(item.status, PrimarySyncRunCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_primary_sync_run_cycle("code-31", "title-411")
        try:
            item.move_to(PrimarySyncRunCycleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySyncRunCycleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_sync_run_cycle("code-31", "title-411")
        item.status = PrimarySyncRunCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimarySyncRunCycleStatus.IDLE)


class MemoryPrimarySyncRunCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_sync_run_cycle_store()
        item = new_primary_sync_run_cycle("code-31", "title-411")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimarySyncRunCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_sync_run_cycle_engine()
        item = new_primary_sync_run_cycle("code-31", "title-411")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
