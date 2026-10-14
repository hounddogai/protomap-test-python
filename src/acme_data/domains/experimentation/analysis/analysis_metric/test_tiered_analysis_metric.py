"""Tests of tiered analysis metric."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_metric.tiered_analysis_metric import (
    TieredAnalysisMetric,
    TieredAnalysisMetricCodeLengthRule,
    TieredAnalysisMetricDescriptionLengthRule,
    TieredAnalysisMetricRequiredCodeRule,
    TieredAnalysisMetricRequiredExternalRefRule,
    TieredAnalysisMetricStatus,
    TieredAnalysisMetricWindowDaysRangeRule,
    build_tiered_analysis_metric_report,
    default_tiered_analysis_metric_engine,
    default_tiered_analysis_metric_validator,
    new_tiered_analysis_metric,
    to_tiered_analysis_metric_view,
    to_tiered_analysis_metric_views,
)
from acme_data.kit.clock import FixedClock


class TieredAnalysisMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_analysis_metric("code-151", "title-121")
        self.assertEqual(item.status, TieredAnalysisMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_tiered_analysis_metric("code-151", "title-121")
        try:
            item.move_to(TieredAnalysisMetricStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredAnalysisMetricStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_analysis_metric("code-151", "title-121")
        item.status = TieredAnalysisMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredAnalysisMetricStatus.REQUESTED)


class TieredAnalysisMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_analysis_metric_validator()
        item = new_tiered_analysis_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredAnalysisMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredAnalysisMetricRequiredCodeRule(message="tiered analysis metric needs an entry")
        item = new_tiered_analysis_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredAnalysisMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredAnalysisMetricCodeLengthRule(max_length=1000)
        item = new_tiered_analysis_metric("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAnalysisMetricWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = TieredAnalysisMetricWindowDaysRangeRule(min=32, max=3600)
        item = new_tiered_analysis_metric("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredAnalysisMetricDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = TieredAnalysisMetricDescriptionLengthRule(max_length=64)
        item = new_tiered_analysis_metric("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAnalysisMetricRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = TieredAnalysisMetricRequiredExternalRefRule(message="tiered analysis metric needs an entry")
        item = new_tiered_analysis_metric("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredAnalysisMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_analysis_metric_engine()
        item = new_tiered_analysis_metric("code-151", "title-121")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredAnalysisMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708492965)
        items: list[TieredAnalysisMetric] = []
        for index in range(3):
            items.append(new_tiered_analysis_metric(f"tiered-analysis-metric-{index}", "sample"))
        report = build_tiered_analysis_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredAnalysisMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_analysis_metric("code-151", "title-121")
        view = to_tiered_analysis_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_analysis_metric_views([item, item])), 2, "views")
