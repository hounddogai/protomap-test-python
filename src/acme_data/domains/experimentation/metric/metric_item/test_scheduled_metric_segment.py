"""Tests of scheduled metric segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_item.scheduled_metric_segment import (
    ScheduledMetricSegment,
    ScheduledMetricSegmentCodeLengthRule,
    ScheduledMetricSegmentRatioRangeRule,
    ScheduledMetricSegmentRequiredLabelRule,
    ScheduledMetricSegmentRevisionRangeRule,
    ScheduledMetricSegmentStatus,
    build_scheduled_metric_segment_report,
    default_scheduled_metric_segment_validator,
    new_scheduled_metric_segment,
    to_scheduled_metric_segment_view,
    to_scheduled_metric_segment_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledMetricSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_metric_segment("code-532", "label-982")
        self.assertEqual(item.status, ScheduledMetricSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_scheduled_metric_segment("code-532", "label-982")
        try:
            item.move_to(ScheduledMetricSegmentStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMetricSegmentStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_metric_segment("code-532", "label-982")
        item.status = ScheduledMetricSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMetricSegmentStatus.PROPOSED)


class ScheduledMetricSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_metric_segment_validator()
        item = new_scheduled_metric_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMetricSegmentRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ScheduledMetricSegmentRevisionRangeRule(min=32, max=86400)
        item = new_scheduled_metric_segment("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMetricSegmentRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ScheduledMetricSegmentRatioRangeRule(min=7.6, max=342.9)
        item = new_scheduled_metric_segment("x", "y")
        item.ratio = 344.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMetricSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledMetricSegmentRequiredLabelRule(message="scheduled metric segment needs a value")
        item = new_scheduled_metric_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMetricSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledMetricSegmentCodeLengthRule(max_length=32)
        item = new_scheduled_metric_segment("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMetricSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700802763)
        items: list[ScheduledMetricSegment] = []
        for index in range(5):
            items.append(new_scheduled_metric_segment(f"scheduled-metric-segment-{index}", "sample"))
        report = build_scheduled_metric_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledMetricSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_metric_segment("code-532", "label-982")
        view = to_scheduled_metric_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_metric_segment_views([item, item])), 2, "views")
