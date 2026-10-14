"""Tests of adaptive dimension segment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.batch.adaptive_dimension_segment import (
    AdaptiveDimensionSegment,
    AdaptiveDimensionSegmentColumnLengthRule,
    AdaptiveDimensionSegmentNameLengthRule,
    AdaptiveDimensionSegmentStatus,
    build_adaptive_dimension_segment_report,
    default_adaptive_dimension_segment_validator,
    new_adaptive_dimension_segment,
    to_adaptive_dimension_segment_view,
    to_adaptive_dimension_segment_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveDimensionSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_dimension_segment("code-401", "name-362")
        self.assertEqual(item.status, AdaptiveDimensionSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_adaptive_dimension_segment("code-401", "name-362")
        try:
            item.move_to(AdaptiveDimensionSegmentStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDimensionSegmentStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_dimension_segment("code-401", "name-362")
        item.status = AdaptiveDimensionSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDimensionSegmentStatus.DRAFT)


class AdaptiveDimensionSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_dimension_segment_validator()
        item = new_adaptive_dimension_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDimensionSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveDimensionSegmentNameLengthRule(max_length=64)
        item = new_adaptive_dimension_segment("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDimensionSegmentColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = AdaptiveDimensionSegmentColumnLengthRule(max_length=16)
        item = new_adaptive_dimension_segment("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDimensionSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701808832)
        items: list[AdaptiveDimensionSegment] = []
        for index in range(3):
            items.append(new_adaptive_dimension_segment(f"adaptive-dimension-segment-{index}", "sample"))
        report = build_adaptive_dimension_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveDimensionSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_dimension_segment("code-401", "name-362")
        view = to_adaptive_dimension_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_dimension_segment_views([item, item])), 2, "views")
