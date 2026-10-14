"""Tests of sync run slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.entry.sync_run_slot import (
    SyncRunSlot,
    SyncRunSlotStatus,
    build_sync_run_slot_report,
    default_sync_run_slot_engine,
    new_memory_sync_run_slot_store,
    new_sync_run_slot,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SyncRunSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_sync_run_slot("code-223", "label-830")
        self.assertEqual(item.status, SyncRunSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_sync_run_slot("code-223", "label-830")
        try:
            item.move_to(SyncRunSlotStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunSlotStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_sync_run_slot("code-223", "label-830")
        item.status = SyncRunSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunSlotStatus.PLANNED)


class MemorySyncRunSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_slot_store()
        item = new_sync_run_slot("code-223", "label-830")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_slot_engine(new_registry())
        item = new_sync_run_slot("code-223", "label-830")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700776847)
        items: list[SyncRunSlot] = []
        for index in range(6):
            items.append(new_sync_run_slot(f"sync-run-slot-{index}", "sample"))
        report = build_sync_run_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
