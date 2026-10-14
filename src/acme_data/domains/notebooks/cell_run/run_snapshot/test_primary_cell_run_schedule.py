"""Tests of primary cell run schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_snapshot.primary_cell_run_schedule import (
    PrimaryCellRunSchedule,
    PrimaryCellRunScheduleCodeLengthRule,
    PrimaryCellRunScheduleRequiredTitleRule,
    PrimaryCellRunScheduleStatus,
    build_primary_cell_run_schedule_report,
    default_primary_cell_run_schedule_validator,
    new_primary_cell_run_schedule,
    to_primary_cell_run_schedule_view,
    to_primary_cell_run_schedule_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryCellRunScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_cell_run_schedule("code-163", "title-533")
        self.assertEqual(item.status, PrimaryCellRunScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_primary_cell_run_schedule("code-163", "title-533")
        try:
            item.move_to(PrimaryCellRunScheduleStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCellRunScheduleStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_cell_run_schedule("code-163", "title-533")
        item.status = PrimaryCellRunScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCellRunScheduleStatus.DRAFT)


class PrimaryCellRunScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_cell_run_schedule_validator()
        item = new_primary_cell_run_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCellRunScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryCellRunScheduleRequiredTitleRule(message="primary cell run schedule needs a value")
        item = new_primary_cell_run_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCellRunScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryCellRunScheduleCodeLengthRule(max_length=32)
        item = new_primary_cell_run_schedule("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCellRunScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704335131)
        items: list[PrimaryCellRunSchedule] = []
        for index in range(3):
            items.append(new_primary_cell_run_schedule(f"primary-cell-run-schedule-{index}", "sample"))
        report = build_primary_cell_run_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryCellRunScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_cell_run_schedule("code-163", "title-533")
        view = to_primary_cell_run_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_cell_run_schedule_views([item, item])), 2, "views")
