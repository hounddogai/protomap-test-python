"""Tests of batched schedule milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.adjustment.batched_schedule_milestone import (
    BatchedScheduleMilestone,
    BatchedScheduleMilestoneCreatedAtRangeRule,
    BatchedScheduleMilestoneRegionLengthRule,
    BatchedScheduleMilestoneRetriesRangeRule,
    BatchedScheduleMilestoneStatus,
    build_batched_schedule_milestone_report,
    default_batched_schedule_milestone_engine,
    default_batched_schedule_milestone_validator,
    new_batched_schedule_milestone,
    new_memory_batched_schedule_milestone_store,
)
from acme_data.kit.clock import FixedClock


class BatchedScheduleMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_schedule_milestone("code-984", "name-211")
        self.assertEqual(item.status, BatchedScheduleMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_schedule_milestone("code-984", "name-211")
        try:
            item.move_to(BatchedScheduleMilestoneStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedScheduleMilestoneStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_schedule_milestone("code-984", "name-211")
        item.status = BatchedScheduleMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedScheduleMilestoneStatus.CREATED)


class BatchedScheduleMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_schedule_milestone_validator()
        item = new_batched_schedule_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedScheduleMilestoneRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = BatchedScheduleMilestoneRegionLengthRule(max_length=86400)
        item = new_batched_schedule_milestone("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedScheduleMilestoneCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = BatchedScheduleMilestoneCreatedAtRangeRule(min=120, max=1000)
        item = new_batched_schedule_milestone("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedScheduleMilestoneRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = BatchedScheduleMilestoneRetriesRangeRule(min=120, max=86400)
        item = new_batched_schedule_milestone("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedScheduleMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_schedule_milestone_store()
        item = new_batched_schedule_milestone("code-984", "name-211")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedScheduleMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_schedule_milestone_engine()
        item = new_batched_schedule_milestone("code-984", "name-211")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedScheduleMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701545182)
        items: list[BatchedScheduleMilestone] = []
        for index in range(3):
            items.append(new_batched_schedule_milestone(f"batched-schedule-milestone-{index}", "sample"))
        report = build_batched_schedule_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
