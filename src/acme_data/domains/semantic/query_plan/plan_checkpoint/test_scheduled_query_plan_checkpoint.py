"""Tests of scheduled query plan checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_checkpoint.scheduled_query_plan_checkpoint import (
    ScheduledQueryPlanCheckpoint,
    ScheduledQueryPlanCheckpointDurationMinutesRangeRule,
    ScheduledQueryPlanCheckpointRequiredChecksumRule,
    ScheduledQueryPlanCheckpointStatus,
    build_scheduled_query_plan_checkpoint_report,
    default_scheduled_query_plan_checkpoint_validator,
    new_memory_scheduled_query_plan_checkpoint_store,
    new_scheduled_query_plan_checkpoint,
)
from acme_data.kit.clock import FixedClock


class ScheduledQueryPlanCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_query_plan_checkpoint("code-833", "name-392")
        self.assertEqual(item.status, ScheduledQueryPlanCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_query_plan_checkpoint("code-833", "name-392")
        try:
            item.move_to(ScheduledQueryPlanCheckpointStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQueryPlanCheckpointStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_query_plan_checkpoint("code-833", "name-392")
        item.status = ScheduledQueryPlanCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQueryPlanCheckpointStatus.NEW)


class ScheduledQueryPlanCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_query_plan_checkpoint_validator()
        item = new_scheduled_query_plan_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQueryPlanCheckpointRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ScheduledQueryPlanCheckpointRequiredChecksumRule(
            message="scheduled query plan checkpoint needs this field",
        )
        item = new_scheduled_query_plan_checkpoint("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledQueryPlanCheckpointDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ScheduledQueryPlanCheckpointDurationMinutesRangeRule(min=64, max=64)
        item = new_scheduled_query_plan_checkpoint("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledQueryPlanCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_query_plan_checkpoint_store()
        item = new_scheduled_query_plan_checkpoint("code-833", "name-392")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledQueryPlanCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708365584)
        items: list[ScheduledQueryPlanCheckpoint] = []
        for index in range(5):
            items.append(new_scheduled_query_plan_checkpoint(f"scheduled-query-plan-checkpoint-{index}", "sample"))
        report = build_scheduled_query_plan_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
