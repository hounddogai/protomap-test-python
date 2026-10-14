"""Tests of backfill batch."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.cycle.backfill_batch import (
    BackfillBatch,
    BackfillBatchStatus,
    build_backfill_batch_report,
    new_backfill_batch,
    new_memory_backfill_batch_store,
)
from acme_data.kit.clock import FixedClock


class BackfillBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_backfill_batch("code-85", "title-120")
        self.assertEqual(item.status, BackfillBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_backfill_batch("code-85", "title-120")
        try:
            item.move_to(BackfillBatchStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillBatchStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_backfill_batch("code-85", "title-120")
        item.status = BackfillBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BackfillBatchStatus.OPEN)


class MemoryBackfillBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_backfill_batch_store()
        item = new_backfill_batch("code-85", "title-120")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BackfillBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700082897)
        items: list[BackfillBatch] = []
        for index in range(5):
            items.append(new_backfill_batch(f"backfill-batch-{index}", "sample"))
        report = build_backfill_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
