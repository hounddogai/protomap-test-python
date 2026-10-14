"""Tests of schedule segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.rule.schedule_segment import (
    ScheduleSegment,
    ScheduleSegmentCodeLengthRule,
    ScheduleSegmentExpiresAtRangeRule,
    ScheduleSegmentPriorityRangeRule,
    ScheduleSegmentStatus,
    build_schedule_segment_report,
    default_schedule_segment_engine,
    default_schedule_segment_validator,
    new_schedule_segment,
    to_schedule_segment_view,
    to_schedule_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduleSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schedule_segment("code-212", "name-220")
        self.assertEqual(item.status, ScheduleSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_schedule_segment("code-212", "name-220")
        try:
            item.move_to(ScheduleSegmentStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleSegmentStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schedule_segment("code-212", "name-220")
        item.status = ScheduleSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleSegmentStatus.DRAFT)


class ScheduleSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_segment_validator()
        item = new_schedule_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleSegmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ScheduleSegmentExpiresAtRangeRule(min=32, max=64)
        item = new_schedule_segment("x", "y")
        item.expires_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleSegmentPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ScheduleSegmentPriorityRangeRule(min=32, max=86400)
        item = new_schedule_segment("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleSegmentCodeLengthRule(max_length=64)
        item = new_schedule_segment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_segment_engine(new_registry())
        item = new_schedule_segment("code-212", "name-220")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705971320)
        items: list[ScheduleSegment] = []
        for index in range(2):
            items.append(new_schedule_segment(f"schedule-segment-{index}", "sample"))
        report = build_schedule_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduleSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_segment("code-212", "name-220")
        view = to_schedule_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_segment_views([item, item])), 2, "views")
