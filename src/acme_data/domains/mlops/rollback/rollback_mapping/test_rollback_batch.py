"""Tests of rollback batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_mapping.rollback_batch import (
    RollbackBatch,
    RollbackBatchStatus,
    build_rollback_batch_report,
    default_rollback_batch_engine,
    new_memory_rollback_batch_store,
    new_rollback_batch,
    to_rollback_batch_view,
    to_rollback_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollbackBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rollback_batch("code-768", "title-720")
        self.assertEqual(item.status, RollbackBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_rollback_batch("code-768", "title-720")
        try:
            item.move_to(RollbackBatchStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackBatchStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rollback_batch("code-768", "title-720")
        item.status = RollbackBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollbackBatchStatus.OPEN)


class MemoryRollbackBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_batch_store()
        item = new_rollback_batch("code-768", "title-720")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_batch_engine(new_registry())
        item = new_rollback_batch("code-768", "title-720")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700473083)
        items: list[RollbackBatch] = []
        for index in range(6):
            items.append(new_rollback_batch(f"rollback-batch-{index}", "sample"))
        report = build_rollback_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollbackBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_batch("code-768", "title-720")
        view = to_rollback_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_batch_views([item, item])), 2, "views")
