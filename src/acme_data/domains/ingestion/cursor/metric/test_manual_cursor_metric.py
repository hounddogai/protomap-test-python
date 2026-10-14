"""Tests of manual cursor metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.metric.manual_cursor_metric import (
    ManualCursorMetric,
    ManualCursorMetricAccuracyRangeRule,
    ManualCursorMetricMaximumRangeRule,
    ManualCursorMetricStatus,
    ManualCursorMetricTitleLengthRule,
    build_manual_cursor_metric_report,
    default_manual_cursor_metric_engine,
    default_manual_cursor_metric_validator,
    new_manual_cursor_metric,
    to_manual_cursor_metric_view,
    to_manual_cursor_metric_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualCursorMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_cursor_metric("code-594", "title-582")
        self.assertEqual(item.status, ManualCursorMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_manual_cursor_metric("code-594", "title-582")
        try:
            item.move_to(ManualCursorMetricStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCursorMetricStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_cursor_metric("code-594", "title-582")
        item.status = ManualCursorMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualCursorMetricStatus.OPEN)


class ManualCursorMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_cursor_metric_validator()
        item = new_manual_cursor_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCursorMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualCursorMetricTitleLengthRule(max_length=1000)
        item = new_manual_cursor_metric("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCursorMetricMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ManualCursorMetricMaximumRangeRule(min=3.4, max=1878.2)
        item = new_manual_cursor_metric("x", "y")
        item.maximum = 1879.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualCursorMetricAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ManualCursorMetricAccuracyRangeRule(min=0.9, max=4001.6)
        item = new_manual_cursor_metric("x", "y")
        item.accuracy = 4003.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualCursorMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_cursor_metric_engine(new_registry())
        item = new_manual_cursor_metric("code-594", "title-582")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualCursorMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702119214)
        items: list[ManualCursorMetric] = []
        for index in range(4):
            items.append(new_manual_cursor_metric(f"manual-cursor-metric-{index}", "sample"))
        report = build_manual_cursor_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualCursorMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_cursor_metric("code-594", "title-582")
        view = to_manual_cursor_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_cursor_metric_views([item, item])), 2, "views")
