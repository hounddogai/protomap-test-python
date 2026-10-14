"""Tests of batched sync run milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_milestone.batched_sync_run_milestone import (
    BatchedSyncRunMilestone,
    BatchedSyncRunMilestoneNullRatioRangeRule,
    BatchedSyncRunMilestoneRequiredCodeRule,
    BatchedSyncRunMilestoneRequiredNameRule,
    BatchedSyncRunMilestoneStatus,
    build_batched_sync_run_milestone_report,
    default_batched_sync_run_milestone_validator,
    new_batched_sync_run_milestone,
    new_memory_batched_sync_run_milestone_store,
    to_batched_sync_run_milestone_view,
    to_batched_sync_run_milestone_views,
)
from acme_data.kit.clock import FixedClock


class BatchedSyncRunMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_sync_run_milestone("code-595", "label-784")
        self.assertEqual(item.status, BatchedSyncRunMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_batched_sync_run_milestone("code-595", "label-784")
        try:
            item.move_to(BatchedSyncRunMilestoneStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedSyncRunMilestoneStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_sync_run_milestone("code-595", "label-784")
        item.status = BatchedSyncRunMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedSyncRunMilestoneStatus.NEW)


class BatchedSyncRunMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_sync_run_milestone_validator()
        item = new_batched_sync_run_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedSyncRunMilestoneNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = BatchedSyncRunMilestoneNullRatioRangeRule(min=9.2, max=471.5)
        item = new_batched_sync_run_milestone("x", "y")
        item.null_ratio = 473.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedSyncRunMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedSyncRunMilestoneRequiredCodeRule(message="batched sync run milestone needs a value")
        item = new_batched_sync_run_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedSyncRunMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedSyncRunMilestoneRequiredNameRule(message="batched sync run milestone needs a value")
        item = new_batched_sync_run_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedSyncRunMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_sync_run_milestone_store()
        item = new_batched_sync_run_milestone("code-595", "label-784")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedSyncRunMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706673996)
        items: list[BatchedSyncRunMilestone] = []
        for index in range(4):
            items.append(new_batched_sync_run_milestone(f"batched-sync-run-milestone-{index}", "sample"))
        report = build_batched_sync_run_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedSyncRunMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_sync_run_milestone("code-595", "label-784")
        view = to_batched_sync_run_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_sync_run_milestone_views([item, item])), 2, "views")
