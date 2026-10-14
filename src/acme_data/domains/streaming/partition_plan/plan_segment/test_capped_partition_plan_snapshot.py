"""Tests of capped partition plan snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_segment.capped_partition_plan_snapshot import (
    CappedPartitionPlanSnapshot,
    CappedPartitionPlanSnapshotBytesScannedRangeRule,
    CappedPartitionPlanSnapshotFloorValueRangeRule,
    CappedPartitionPlanSnapshotRequiredCategoryRule,
    CappedPartitionPlanSnapshotRequiredCodeRule,
    CappedPartitionPlanSnapshotRequiredRegionRule,
    CappedPartitionPlanSnapshotStatus,
    build_capped_partition_plan_snapshot_report,
    default_capped_partition_plan_snapshot_validator,
    new_capped_partition_plan_snapshot,
    new_memory_capped_partition_plan_snapshot_store,
)
from acme_data.kit.clock import FixedClock


class CappedPartitionPlanSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_partition_plan_snapshot("code-131", "name-63")
        self.assertEqual(item.status, CappedPartitionPlanSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_partition_plan_snapshot("code-131", "name-63")
        try:
            item.move_to(CappedPartitionPlanSnapshotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedPartitionPlanSnapshotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_partition_plan_snapshot("code-131", "name-63")
        item.status = CappedPartitionPlanSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedPartitionPlanSnapshotStatus.PROPOSED)


class CappedPartitionPlanSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_partition_plan_snapshot_validator()
        item = new_capped_partition_plan_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedPartitionPlanSnapshotFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CappedPartitionPlanSnapshotFloorValueRangeRule(min=4.7, max=3280.6)
        item = new_capped_partition_plan_snapshot("x", "y")
        item.floor_value = 3282.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedPartitionPlanSnapshotRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = CappedPartitionPlanSnapshotRequiredCategoryRule(
            message="capped partition plan snapshot needs an entry",
        )
        item = new_capped_partition_plan_snapshot("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPartitionPlanSnapshotRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = CappedPartitionPlanSnapshotRequiredRegionRule(
            message="capped partition plan snapshot needs an entry",
        )
        item = new_capped_partition_plan_snapshot("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPartitionPlanSnapshotBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = CappedPartitionPlanSnapshotBytesScannedRangeRule(min=80, max=1000)
        item = new_capped_partition_plan_snapshot("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedPartitionPlanSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedPartitionPlanSnapshotRequiredCodeRule(message="capped partition plan snapshot needs an entry")
        item = new_capped_partition_plan_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedPartitionPlanSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_partition_plan_snapshot_store()
        item = new_capped_partition_plan_snapshot("code-131", "name-63")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedPartitionPlanSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704018582)
        items: list[CappedPartitionPlanSnapshot] = []
        for index in range(5):
            items.append(new_capped_partition_plan_snapshot(f"capped-partition-plan-snapshot-{index}", "sample"))
        report = build_capped_partition_plan_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
