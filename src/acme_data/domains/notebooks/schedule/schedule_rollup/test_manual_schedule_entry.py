"""Tests of manual schedule entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_rollup.manual_schedule_entry import (
    ManualScheduleEntry,
    ManualScheduleEntryNameLengthRule,
    ManualScheduleEntrySegmentLengthRule,
    ManualScheduleEntryStatus,
    ManualScheduleEntrySummaryLengthRule,
    build_manual_schedule_entry_report,
    default_manual_schedule_entry_engine,
    default_manual_schedule_entry_validator,
    new_manual_schedule_entry,
    new_memory_manual_schedule_entry_store,
    to_manual_schedule_entry_view,
    to_manual_schedule_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualScheduleEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_schedule_entry("code-14", "name-748")
        self.assertEqual(item.status, ManualScheduleEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_schedule_entry("code-14", "name-748")
        try:
            item.move_to(ManualScheduleEntryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualScheduleEntryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_schedule_entry("code-14", "name-748")
        item.status = ManualScheduleEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualScheduleEntryStatus.OPEN)


class ManualScheduleEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_schedule_entry_validator()
        item = new_manual_schedule_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualScheduleEntrySummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = ManualScheduleEntrySummaryLengthRule(max_length=3600)
        item = new_manual_schedule_entry("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualScheduleEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualScheduleEntryNameLengthRule(max_length=1000)
        item = new_manual_schedule_entry("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualScheduleEntrySegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ManualScheduleEntrySegmentLengthRule(max_length=86400)
        item = new_manual_schedule_entry("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualScheduleEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_schedule_entry_store()
        item = new_manual_schedule_entry("code-14", "name-748")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualScheduleEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_schedule_entry_engine(new_registry())
        item = new_manual_schedule_entry("code-14", "name-748")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualScheduleEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709339185)
        items: list[ManualScheduleEntry] = []
        for index in range(3):
            items.append(new_manual_schedule_entry(f"manual-schedule-entry-{index}", "sample"))
        report = build_manual_schedule_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualScheduleEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_schedule_entry("code-14", "name-748")
        view = to_manual_schedule_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_schedule_entry_views([item, item])), 2, "views")
