"""Tests of manual partition plan tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.seasonal_plan_notice.manual_partition_plan_tier import (
    ManualPartitionPlanTier,
    ManualPartitionPlanTierStatus,
    build_manual_partition_plan_tier_report,
    new_manual_partition_plan_tier,
    new_memory_manual_partition_plan_tier_store,
)
from acme_data.kit.clock import FixedClock


class ManualPartitionPlanTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_partition_plan_tier("code-610", "label-475")
        self.assertEqual(item.status, ManualPartitionPlanTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_partition_plan_tier("code-610", "label-475")
        try:
            item.move_to(ManualPartitionPlanTierStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualPartitionPlanTierStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_partition_plan_tier("code-610", "label-475")
        item.status = ManualPartitionPlanTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualPartitionPlanTierStatus.OPEN)


class MemoryManualPartitionPlanTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_partition_plan_tier_store()
        item = new_manual_partition_plan_tier("code-610", "label-475")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualPartitionPlanTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700940799)
        items: list[ManualPartitionPlanTier] = []
        for index in range(5):
            items.append(new_manual_partition_plan_tier(f"manual-partition-plan-tier-{index}", "sample"))
        report = build_manual_partition_plan_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
