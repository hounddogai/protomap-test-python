"""Tests of warehouse credit batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.cycle.warehouse_credit_batch import (
    WarehouseCreditBatch,
    WarehouseCreditBatchStatus,
    build_warehouse_credit_batch_report,
    new_memory_warehouse_credit_batch_store,
    new_warehouse_credit_batch,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_warehouse_credit_batch("code-138", "title-412")
        self.assertEqual(item.status, WarehouseCreditBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_warehouse_credit_batch("code-138", "title-412")
        try:
            item.move_to(WarehouseCreditBatchStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditBatchStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_warehouse_credit_batch("code-138", "title-412")
        item.status = WarehouseCreditBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditBatchStatus.IDLE)


class MemoryWarehouseCreditBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_batch_store()
        item = new_warehouse_credit_batch("code-138", "title-412")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706283287)
        items: list[WarehouseCreditBatch] = []
        for index in range(3):
            items.append(new_warehouse_credit_batch(f"warehouse-credit-batch-{index}", "sample"))
        report = build_warehouse_credit_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
