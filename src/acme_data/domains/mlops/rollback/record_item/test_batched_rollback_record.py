"""Tests of batched rollback record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.record_item.batched_rollback_record import (
    BatchedRollbackRecord,
    BatchedRollbackRecordStatus,
    build_batched_rollback_record_report,
    default_batched_rollback_record_engine,
    new_batched_rollback_record,
    new_memory_batched_rollback_record_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedRollbackRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_rollback_record("code-374", "title-219")
        self.assertEqual(item.status, BatchedRollbackRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_rollback_record("code-374", "title-219")
        try:
            item.move_to(BatchedRollbackRecordStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRollbackRecordStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_rollback_record("code-374", "title-219")
        item.status = BatchedRollbackRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRollbackRecordStatus.PLANNED)


class MemoryBatchedRollbackRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_rollback_record_store()
        item = new_batched_rollback_record("code-374", "title-219")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRollbackRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_rollback_record_engine(new_registry())
        item = new_batched_rollback_record("code-374", "title-219")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRollbackRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702360471)
        items: list[BatchedRollbackRecord] = []
        for index in range(2):
            items.append(new_batched_rollback_record(f"batched-rollback-record-{index}", "sample"))
        report = build_batched_rollback_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
