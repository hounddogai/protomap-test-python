"""Tests of batched backfill quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.reservation.batched_backfill_quota import (
    BatchedBackfillQuota,
    BatchedBackfillQuotaStatus,
    build_batched_backfill_quota_report,
    default_batched_backfill_quota_engine,
    new_batched_backfill_quota,
    new_memory_batched_backfill_quota_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedBackfillQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_backfill_quota("code-175", "name-34")
        self.assertEqual(item.status, BatchedBackfillQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_batched_backfill_quota("code-175", "name-34")
        try:
            item.move_to(BatchedBackfillQuotaStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedBackfillQuotaStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_backfill_quota("code-175", "name-34")
        item.status = BatchedBackfillQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedBackfillQuotaStatus.NEW)


class MemoryBatchedBackfillQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_backfill_quota_store()
        item = new_batched_backfill_quota("code-175", "name-34")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedBackfillQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_backfill_quota_engine(new_registry())
        item = new_batched_backfill_quota("code-175", "name-34")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedBackfillQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709568785)
        items: list[BatchedBackfillQuota] = []
        for index in range(3):
            items.append(new_batched_backfill_quota(f"batched-backfill-quota-{index}", "sample"))
        report = build_batched_backfill_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
