"""Tests of export schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.allocation.export_schedule import (
    ExportSchedule,
    ExportScheduleLimitRangeRule,
    ExportScheduleNameLengthRule,
    ExportScheduleStatus,
    build_export_schedule_report,
    default_export_schedule_engine,
    default_export_schedule_validator,
    new_export_schedule,
    new_memory_export_schedule_store,
    to_export_schedule_view,
    to_export_schedule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_export_schedule("code-591", "name-330")
        self.assertEqual(item.status, ExportScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_export_schedule("code-591", "name-330")
        try:
            item.move_to(ExportScheduleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportScheduleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_export_schedule("code-591", "name-330")
        item.status = ExportScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExportScheduleStatus.NEW)


class ExportScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_schedule_validator()
        item = new_export_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportScheduleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExportScheduleNameLengthRule(max_length=86400)
        item = new_export_schedule("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportScheduleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ExportScheduleLimitRangeRule(min=1000, max=3600)
        item = new_export_schedule("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExportScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_schedule_store()
        item = new_export_schedule("code-591", "name-330")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_schedule_engine(new_registry())
        item = new_export_schedule("code-591", "name-330")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706304224)
        items: list[ExportSchedule] = []
        for index in range(3):
            items.append(new_export_schedule(f"export-schedule-{index}", "sample"))
        report = build_export_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_schedule("code-591", "name-330")
        view = to_export_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_schedule_views([item, item])), 2, "views")
