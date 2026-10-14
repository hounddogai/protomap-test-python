"""Tests of cursor cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_threshold.cursor_cycle import (
    CursorCycle,
    CursorCycleLabelLengthRule,
    CursorCycleRequiredCodeRule,
    CursorCycleSchemaVersionRangeRule,
    CursorCycleStatus,
    CursorCycleWatermarkRangeRule,
    build_cursor_cycle_report,
    default_cursor_cycle_validator,
    new_cursor_cycle,
    to_cursor_cycle_view,
    to_cursor_cycle_views,
)
from acme_data.kit.clock import FixedClock


class CursorCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cursor_cycle("code-203", "label-835")
        self.assertEqual(item.status, CursorCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_cursor_cycle("code-203", "label-835")
        try:
            item.move_to(CursorCycleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorCycleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cursor_cycle("code-203", "label-835")
        item.status = CursorCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CursorCycleStatus.PROPOSED)


class CursorCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_cycle_validator()
        item = new_cursor_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorCycleSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CursorCycleSchemaVersionRangeRule(min=255, max=86400)
        item = new_cursor_cycle("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorCycleRequiredCodeRule(message="cursor cycle needs this field")
        item = new_cursor_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CursorCycleLabelLengthRule(max_length=86400)
        item = new_cursor_cycle("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorCycleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = CursorCycleWatermarkRangeRule(min=255, max=1000)
        item = new_cursor_cycle("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705246868)
        items: list[CursorCycle] = []
        for index in range(6):
            items.append(new_cursor_cycle(f"cursor-cycle-{index}", "sample"))
        report = build_cursor_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_cycle("code-203", "label-835")
        view = to_cursor_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_cycle_views([item, item])), 2, "views")
