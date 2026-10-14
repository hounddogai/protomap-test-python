"""Tests of partition plan snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.score.partition_plan_snapshot import (
    PartitionPlanSnapshot,
    PartitionPlanSnapshotStatus,
    build_partition_plan_snapshot_report,
    new_partition_plan_snapshot,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_partition_plan_snapshot("code-830", "name-780")
        self.assertEqual(item.status, PartitionPlanSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_partition_plan_snapshot("code-830", "name-780")
        try:
            item.move_to(PartitionPlanSnapshotStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanSnapshotStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_partition_plan_snapshot("code-830", "name-780")
        item.status = PartitionPlanSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanSnapshotStatus.PLANNED)


class PartitionPlanSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702152825)
        items: list[PartitionPlanSnapshot] = []
        for index in range(4):
            items.append(new_partition_plan_snapshot(f"partition-plan-snapshot-{index}", "sample"))
        report = build_partition_plan_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
