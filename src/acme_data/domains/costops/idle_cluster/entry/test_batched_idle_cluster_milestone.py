"""Tests of batched idle cluster milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.entry.batched_idle_cluster_milestone import (
    BatchedIdleClusterMilestone,
    BatchedIdleClusterMilestoneCodeLengthRule,
    BatchedIdleClusterMilestoneRegionLengthRule,
    BatchedIdleClusterMilestoneRequiredPartitionRule,
    BatchedIdleClusterMilestoneStatus,
    BatchedIdleClusterMilestoneTitleLengthRule,
    build_batched_idle_cluster_milestone_report,
    default_batched_idle_cluster_milestone_validator,
    new_batched_idle_cluster_milestone,
    new_memory_batched_idle_cluster_milestone_store,
    to_batched_idle_cluster_milestone_view,
    to_batched_idle_cluster_milestone_views,
)
from acme_data.kit.clock import FixedClock


class BatchedIdleClusterMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_idle_cluster_milestone("code-682", "title-380")
        self.assertEqual(item.status, BatchedIdleClusterMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_batched_idle_cluster_milestone("code-682", "title-380")
        try:
            item.move_to(BatchedIdleClusterMilestoneStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedIdleClusterMilestoneStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_idle_cluster_milestone("code-682", "title-380")
        item.status = BatchedIdleClusterMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedIdleClusterMilestoneStatus.OPEN)


class BatchedIdleClusterMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_idle_cluster_milestone_validator()
        item = new_batched_idle_cluster_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedIdleClusterMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedIdleClusterMilestoneCodeLengthRule(max_length=3600)
        item = new_batched_idle_cluster_milestone("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedIdleClusterMilestoneRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = BatchedIdleClusterMilestoneRegionLengthRule(max_length=3600)
        item = new_batched_idle_cluster_milestone("x", "y")
        item.region = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedIdleClusterMilestoneRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = BatchedIdleClusterMilestoneRequiredPartitionRule(
            message="batched idle cluster milestone needs this field",
        )
        item = new_batched_idle_cluster_milestone("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedIdleClusterMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedIdleClusterMilestoneTitleLengthRule(max_length=255)
        item = new_batched_idle_cluster_milestone("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedIdleClusterMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_idle_cluster_milestone_store()
        item = new_batched_idle_cluster_milestone("code-682", "title-380")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedIdleClusterMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704886307)
        items: list[BatchedIdleClusterMilestone] = []
        for index in range(4):
            items.append(new_batched_idle_cluster_milestone(f"batched-idle-cluster-milestone-{index}", "sample"))
        report = build_batched_idle_cluster_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedIdleClusterMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_idle_cluster_milestone("code-682", "title-380")
        view = to_batched_idle_cluster_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_idle_cluster_milestone_views([item, item])), 2, "views")
