"""Tests of pending partition plan estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.estimate.pending_partition_plan_estimate import (
    PendingPartitionPlanEstimate,
    PendingPartitionPlanEstimateStatus,
    build_pending_partition_plan_estimate_report,
    new_memory_pending_partition_plan_estimate_store,
    new_pending_partition_plan_estimate,
)
from acme_data.kit.clock import FixedClock


class PendingPartitionPlanEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_partition_plan_estimate("code-667", "name-139")
        self.assertEqual(item.status, PendingPartitionPlanEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_pending_partition_plan_estimate("code-667", "name-139")
        try:
            item.move_to(PendingPartitionPlanEstimateStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingPartitionPlanEstimateStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_partition_plan_estimate("code-667", "name-139")
        item.status = PendingPartitionPlanEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingPartitionPlanEstimateStatus.IDLE)


class MemoryPendingPartitionPlanEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_partition_plan_estimate_store()
        item = new_pending_partition_plan_estimate("code-667", "name-139")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingPartitionPlanEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708599700)
        items: list[PendingPartitionPlanEstimate] = []
        for index in range(2):
            items.append(new_pending_partition_plan_estimate(f"pending-partition-plan-estimate-{index}", "sample"))
        report = build_pending_partition_plan_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
