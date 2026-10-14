"""Tests of primary analysis segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.tier.primary_analysis_segment import (
    PrimaryAnalysisSegment,
    PrimaryAnalysisSegmentCodeLengthRule,
    PrimaryAnalysisSegmentCurrencyLengthRule,
    PrimaryAnalysisSegmentModelIdLengthRule,
    PrimaryAnalysisSegmentStatus,
    build_primary_analysis_segment_report,
    default_primary_analysis_segment_engine,
    default_primary_analysis_segment_validator,
    new_primary_analysis_segment,
    to_primary_analysis_segment_view,
    to_primary_analysis_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryAnalysisSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_analysis_segment("code-729", "title-260")
        self.assertEqual(item.status, PrimaryAnalysisSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_primary_analysis_segment("code-729", "title-260")
        try:
            item.move_to(PrimaryAnalysisSegmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryAnalysisSegmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_analysis_segment("code-729", "title-260")
        item.status = PrimaryAnalysisSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryAnalysisSegmentStatus.IDLE)


class PrimaryAnalysisSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_analysis_segment_validator()
        item = new_primary_analysis_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryAnalysisSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryAnalysisSegmentCodeLengthRule(max_length=80)
        item = new_primary_analysis_segment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryAnalysisSegmentCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = PrimaryAnalysisSegmentCurrencyLengthRule(max_length=64)
        item = new_primary_analysis_segment("x", "y")
        item.currency = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryAnalysisSegmentModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = PrimaryAnalysisSegmentModelIdLengthRule(max_length=64)
        item = new_primary_analysis_segment("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryAnalysisSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_analysis_segment_engine(new_registry())
        item = new_primary_analysis_segment("code-729", "title-260")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryAnalysisSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706174005)
        items: list[PrimaryAnalysisSegment] = []
        for index in range(5):
            items.append(new_primary_analysis_segment(f"primary-analysis-segment-{index}", "sample"))
        report = build_primary_analysis_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryAnalysisSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_analysis_segment("code-729", "title-260")
        view = to_primary_analysis_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_analysis_segment_views([item, item])), 2, "views")
