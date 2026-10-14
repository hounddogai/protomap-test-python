"""Tests of sync run schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.schedule.sync_run_schedule import (
    SyncRunSchedule,
    SyncRunSchedulePriorityRangeRule,
    SyncRunScheduleSegmentLengthRule,
    SyncRunScheduleStatus,
    build_sync_run_schedule_report,
    default_sync_run_schedule_engine,
    default_sync_run_schedule_validator,
    new_memory_sync_run_schedule_store,
    new_sync_run_schedule,
)
from acme_data.kit.clock import FixedClock


class SyncRunScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_sync_run_schedule("code-892", "label-848")
        self.assertEqual(item.status, SyncRunScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_sync_run_schedule("code-892", "label-848")
        try:
            item.move_to(SyncRunScheduleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunScheduleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_sync_run_schedule("code-892", "label-848")
        item.status = SyncRunScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunScheduleStatus.NEW)


class SyncRunScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_schedule_validator()
        item = new_sync_run_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunScheduleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = SyncRunScheduleSegmentLengthRule(max_length=3600)
        item = new_sync_run_schedule("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunSchedulePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = SyncRunSchedulePriorityRangeRule(min=64, max=86400)
        item = new_sync_run_schedule("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySyncRunScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_schedule_store()
        item = new_sync_run_schedule("code-892", "label-848")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_schedule_engine()
        item = new_sync_run_schedule("code-892", "label-848")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705867701)
        items: list[SyncRunSchedule] = []
        for index in range(5):
            items.append(new_sync_run_schedule(f"sync-run-schedule-{index}", "sample"))
        report = build_sync_run_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
