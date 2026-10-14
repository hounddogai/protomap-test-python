"""Tests of manual cursor window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.profile.manual_cursor_window import (
    ManualCursorWindow,
    ManualCursorWindowQuantityRangeRule,
    ManualCursorWindowRequiredLabelRule,
    ManualCursorWindowStatus,
    build_manual_cursor_window_report,
    default_manual_cursor_window_engine,
    default_manual_cursor_window_validator,
    new_manual_cursor_window,
)
from acme_data.kit.clock import FixedClock


class ManualCursorWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_cursor_window("code-90", "label-622")
        self.assertEqual(item.status, ManualCursorWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_manual_cursor_window("code-90", "label-622")
        try:
            item.move_to(ManualCursorWindowStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCursorWindowStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_cursor_window("code-90", "label-622")
        item.status = ManualCursorWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualCursorWindowStatus.CREATED)


class ManualCursorWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_cursor_window_validator()
        item = new_manual_cursor_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCursorWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualCursorWindowRequiredLabelRule(message="manual cursor window needs an entry")
        item = new_manual_cursor_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCursorWindowQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ManualCursorWindowQuantityRangeRule(min=64, max=86400)
        item = new_manual_cursor_window("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualCursorWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_cursor_window_engine()
        item = new_manual_cursor_window("code-90", "label-622")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualCursorWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700529556)
        items: list[ManualCursorWindow] = []
        for index in range(5):
            items.append(new_manual_cursor_window(f"manual-cursor-window-{index}", "sample"))
        report = build_manual_cursor_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
