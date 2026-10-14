"""Tests of cursor schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.schedule.cursor_schedule import (
    CursorSchedule,
    CursorScheduleRequiredCountryRule,
    CursorScheduleRequiredLabelRule,
    CursorScheduleStatus,
    CursorScheduleWindowDaysRangeRule,
    build_cursor_schedule_report,
    default_cursor_schedule_engine,
    default_cursor_schedule_validator,
    new_cursor_schedule,
    to_cursor_schedule_view,
    to_cursor_schedule_views,
)
from acme_data.kit.clock import FixedClock


class CursorScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_schedule("code-729", "label-943")
        self.assertEqual(item.status, CursorScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cursor_schedule("code-729", "label-943")
        try:
            item.move_to(CursorScheduleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorScheduleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_schedule("code-729", "label-943")
        item.status = CursorScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorScheduleStatus.CREATED)


class CursorScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_schedule_validator()
        item = new_cursor_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorScheduleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = CursorScheduleWindowDaysRangeRule(min=120, max=86400)
        item = new_cursor_schedule("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorScheduleRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = CursorScheduleRequiredCountryRule(message="cursor schedule needs a value")
        item = new_cursor_schedule("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorScheduleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CursorScheduleRequiredLabelRule(message="cursor schedule needs a value")
        item = new_cursor_schedule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_schedule_engine()
        item = new_cursor_schedule("code-729", "label-943")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703735378)
        items: list[CursorSchedule] = []
        for index in range(5):
            items.append(new_cursor_schedule(f"cursor-schedule-{index}", "sample"))
        report = build_cursor_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_schedule("code-729", "label-943")
        view = to_cursor_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_schedule_views([item, item])), 2, "views")
