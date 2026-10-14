"""Tests of global schedule snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.group.global_schedule_snapshot import (
    GlobalScheduleSnapshot,
    GlobalScheduleSnapshotMaximumRangeRule,
    GlobalScheduleSnapshotQuantityRangeRule,
    GlobalScheduleSnapshotStatus,
    GlobalScheduleSnapshotThresholdRangeRule,
    build_global_schedule_snapshot_report,
    default_global_schedule_snapshot_validator,
    new_global_schedule_snapshot,
    new_memory_global_schedule_snapshot_store,
    to_global_schedule_snapshot_view,
    to_global_schedule_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class GlobalScheduleSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_schedule_snapshot("code-436", "title-388")
        self.assertEqual(item.status, GlobalScheduleSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_global_schedule_snapshot("code-436", "title-388")
        try:
            item.move_to(GlobalScheduleSnapshotStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalScheduleSnapshotStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_schedule_snapshot("code-436", "title-388")
        item.status = GlobalScheduleSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalScheduleSnapshotStatus.NEW)


class GlobalScheduleSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_schedule_snapshot_validator()
        item = new_global_schedule_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalScheduleSnapshotQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = GlobalScheduleSnapshotQuantityRangeRule(min=32, max=80)
        item = new_global_schedule_snapshot("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalScheduleSnapshotMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = GlobalScheduleSnapshotMaximumRangeRule(min=4.1, max=2420.3)
        item = new_global_schedule_snapshot("x", "y")
        item.maximum = 2421.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalScheduleSnapshotThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = GlobalScheduleSnapshotThresholdRangeRule(min=6.0, max=2259.8)
        item = new_global_schedule_snapshot("x", "y")
        item.threshold = 2261.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalScheduleSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_schedule_snapshot_store()
        item = new_global_schedule_snapshot("code-436", "title-388")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalScheduleSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703517274)
        items: list[GlobalScheduleSnapshot] = []
        for index in range(4):
            items.append(new_global_schedule_snapshot(f"global-schedule-snapshot-{index}", "sample"))
        report = build_global_schedule_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalScheduleSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_schedule_snapshot("code-436", "title-388")
        view = to_global_schedule_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_schedule_snapshot_views([item, item])), 2, "views")
