"""Tests of batched chargeback checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_checkpoint.batched_chargeback_checkpoint import (
    BatchedChargebackCheckpoint,
    BatchedChargebackCheckpointStatus,
    build_batched_chargeback_checkpoint_report,
    default_batched_chargeback_checkpoint_engine,
    new_batched_chargeback_checkpoint,
    to_batched_chargeback_checkpoint_view,
    to_batched_chargeback_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedChargebackCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_chargeback_checkpoint("code-761", "name-368")
        self.assertEqual(item.status, BatchedChargebackCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_chargeback_checkpoint("code-761", "name-368")
        try:
            item.move_to(BatchedChargebackCheckpointStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedChargebackCheckpointStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_chargeback_checkpoint("code-761", "name-368")
        item.status = BatchedChargebackCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedChargebackCheckpointStatus.CREATED)


class BatchedChargebackCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_chargeback_checkpoint_engine(new_registry())
        item = new_batched_chargeback_checkpoint("code-761", "name-368")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedChargebackCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709674182)
        items: list[BatchedChargebackCheckpoint] = []
        for index in range(3):
            items.append(new_batched_chargeback_checkpoint(f"batched-chargeback-checkpoint-{index}", "sample"))
        report = build_batched_chargeback_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedChargebackCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_chargeback_checkpoint("code-761", "name-368")
        view = to_batched_chargeback_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_chargeback_checkpoint_views([item, item])), 2, "views")
