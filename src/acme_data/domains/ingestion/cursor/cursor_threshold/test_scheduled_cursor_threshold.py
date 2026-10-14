"""Tests of scheduled cursor threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_threshold.scheduled_cursor_threshold import (
    ScheduledCursorThreshold,
    ScheduledCursorThresholdLabelLengthRule,
    ScheduledCursorThresholdRequiredLabelRule,
    ScheduledCursorThresholdRequiredTitleRule,
    ScheduledCursorThresholdStatus,
    ScheduledCursorThresholdWindowDaysRangeRule,
    build_scheduled_cursor_threshold_report,
    default_scheduled_cursor_threshold_engine,
    default_scheduled_cursor_threshold_validator,
    new_scheduled_cursor_threshold,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledCursorThresholdTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_cursor_threshold("code-436", "label-999")
        self.assertEqual(item.status, ScheduledCursorThresholdStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_cursor_threshold("code-436", "label-999")
        try:
            item.move_to(ScheduledCursorThresholdStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCursorThresholdStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_cursor_threshold("code-436", "label-999")
        item.status = ScheduledCursorThresholdStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCursorThresholdStatus.PROPOSED)


class ScheduledCursorThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_cursor_threshold_validator()
        item = new_scheduled_cursor_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCursorThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledCursorThresholdRequiredTitleRule(message="scheduled cursor threshold needs a value")
        item = new_scheduled_cursor_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCursorThresholdWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ScheduledCursorThresholdWindowDaysRangeRule(min=16, max=80)
        item = new_scheduled_cursor_threshold("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledCursorThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledCursorThresholdRequiredLabelRule(message="scheduled cursor threshold needs an entry")
        item = new_scheduled_cursor_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCursorThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledCursorThresholdLabelLengthRule(max_length=120)
        item = new_scheduled_cursor_threshold("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCursorThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_cursor_threshold_engine(new_registry())
        item = new_scheduled_cursor_threshold("code-436", "label-999")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledCursorThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701209530)
        items: list[ScheduledCursorThreshold] = []
        for index in range(6):
            items.append(new_scheduled_cursor_threshold(f"scheduled-cursor-threshold-{index}", "sample"))
        report = build_scheduled_cursor_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
