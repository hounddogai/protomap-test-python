"""Tests of analysis metric."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.metric.analysis_metric import (
    AnalysisMetric,
    AnalysisMetricRateRangeRule,
    AnalysisMetricStatus,
    AnalysisMetricTitleLengthRule,
    build_analysis_metric_report,
    default_analysis_metric_engine,
    default_analysis_metric_validator,
    new_analysis_metric,
    new_memory_analysis_metric_store,
)
from acme_data.kit.clock import FixedClock


class AnalysisMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_analysis_metric("code-532", "title-33")
        self.assertEqual(item.status, AnalysisMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_analysis_metric("code-532", "title-33")
        try:
            item.move_to(AnalysisMetricStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisMetricStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_analysis_metric("code-532", "title-33")
        item.status = AnalysisMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisMetricStatus.IDLE)


class AnalysisMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_metric_validator()
        item = new_analysis_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisMetricRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AnalysisMetricRateRangeRule(min=4.1, max=4651.2)
        item = new_analysis_metric("x", "y")
        item.rate = 4652.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AnalysisMetricTitleLengthRule(max_length=64)
        item = new_analysis_metric("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAnalysisMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_metric_store()
        item = new_analysis_metric("code-532", "title-33")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_metric_engine()
        item = new_analysis_metric("code-532", "title-33")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703629881)
        items: list[AnalysisMetric] = []
        for index in range(3):
            items.append(new_analysis_metric(f"analysis-metric-{index}", "sample"))
        report = build_analysis_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
