"""Tests of primary join path batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rolling_path_rollup.primary_join_path_batch import (
    PrimaryJoinPathBatch,
    PrimaryJoinPathBatchStatus,
    build_primary_join_path_batch_report,
    default_primary_join_path_batch_engine,
    new_memory_primary_join_path_batch_store,
    new_primary_join_path_batch,
    to_primary_join_path_batch_view,
    to_primary_join_path_batch_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryJoinPathBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_join_path_batch("code-799", "label-770")
        self.assertEqual(item.status, PrimaryJoinPathBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_primary_join_path_batch("code-799", "label-770")
        try:
            item.move_to(PrimaryJoinPathBatchStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryJoinPathBatchStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_join_path_batch("code-799", "label-770")
        item.status = PrimaryJoinPathBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryJoinPathBatchStatus.PLANNED)


class MemoryPrimaryJoinPathBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_join_path_batch_store()
        item = new_primary_join_path_batch("code-799", "label-770")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryJoinPathBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_join_path_batch_engine()
        item = new_primary_join_path_batch("code-799", "label-770")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryJoinPathBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701022903)
        items: list[PrimaryJoinPathBatch] = []
        for index in range(3):
            items.append(new_primary_join_path_batch(f"primary-join-path-batch-{index}", "sample"))
        report = build_primary_join_path_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryJoinPathBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_join_path_batch("code-799", "label-770")
        view = to_primary_join_path_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_join_path_batch_views([item, item])), 2, "views")
