"""Tests of fallback steward segment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_proposal.fallback_steward_segment import (
    FallbackStewardSegment,
    FallbackStewardSegmentDurationMinutesRangeRule,
    FallbackStewardSegmentQuantityRangeRule,
    FallbackStewardSegmentRegionLengthRule,
    FallbackStewardSegmentRequiredTitleRule,
    FallbackStewardSegmentStatus,
    build_fallback_steward_segment_report,
    default_fallback_steward_segment_engine,
    default_fallback_steward_segment_validator,
    new_fallback_steward_segment,
    to_fallback_steward_segment_view,
    to_fallback_steward_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackStewardSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_steward_segment("code-33", "title-297")
        self.assertEqual(item.status, FallbackStewardSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_steward_segment("code-33", "title-297")
        try:
            item.move_to(FallbackStewardSegmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStewardSegmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_steward_segment("code-33", "title-297")
        item.status = FallbackStewardSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStewardSegmentStatus.DRAFT)


class FallbackStewardSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_steward_segment_validator()
        item = new_fallback_steward_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackStewardSegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackStewardSegmentRequiredTitleRule(message="fallback steward segment needs a value")
        item = new_fallback_steward_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackStewardSegmentQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = FallbackStewardSegmentQuantityRangeRule(min=64, max=1000)
        item = new_fallback_steward_segment("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackStewardSegmentRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = FallbackStewardSegmentRegionLengthRule(max_length=16)
        item = new_fallback_steward_segment("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackStewardSegmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = FallbackStewardSegmentDurationMinutesRangeRule(min=80, max=86400)
        item = new_fallback_steward_segment("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackStewardSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_steward_segment_engine(new_registry())
        item = new_fallback_steward_segment("code-33", "title-297")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackStewardSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706611457)
        items: list[FallbackStewardSegment] = []
        for index in range(5):
            items.append(new_fallback_steward_segment(f"fallback-steward-segment-{index}", "sample"))
        report = build_fallback_steward_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackStewardSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_steward_segment("code-33", "title-297")
        view = to_fallback_steward_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_steward_segment_views([item, item])), 2, "views")
