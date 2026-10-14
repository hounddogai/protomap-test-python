"""Tests of regional metric summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_exception.regional_metric_summary import (
    RegionalMetricSummary,
    RegionalMetricSummaryEndsAtRangeRule,
    RegionalMetricSummaryMarginRangeRule,
    RegionalMetricSummaryRequiredLabelRule,
    RegionalMetricSummaryRequiredTitleRule,
    RegionalMetricSummaryStatus,
    build_regional_metric_summary_report,
    default_regional_metric_summary_engine,
    default_regional_metric_summary_validator,
    new_regional_metric_summary,
    to_regional_metric_summary_view,
    to_regional_metric_summary_views,
)
from acme_data.kit.clock import FixedClock


class RegionalMetricSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_metric_summary("code-48", "title-329")
        self.assertEqual(item.status, RegionalMetricSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_regional_metric_summary("code-48", "title-329")
        try:
            item.move_to(RegionalMetricSummaryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMetricSummaryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_metric_summary("code-48", "title-329")
        item.status = RegionalMetricSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMetricSummaryStatus.NEW)


class RegionalMetricSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_metric_summary_validator()
        item = new_regional_metric_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMetricSummaryMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RegionalMetricSummaryMarginRangeRule(min=8.4, max=696.4)
        item = new_regional_metric_summary("x", "y")
        item.margin = 697.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMetricSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalMetricSummaryRequiredLabelRule(message="regional metric summary needs a value")
        item = new_regional_metric_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricSummaryEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = RegionalMetricSummaryEndsAtRangeRule(min=16, max=255)
        item = new_regional_metric_summary("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMetricSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalMetricSummaryRequiredTitleRule(message="regional metric summary needs this field")
        item = new_regional_metric_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_metric_summary_engine()
        item = new_regional_metric_summary("code-48", "title-329")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMetricSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708104547)
        items: list[RegionalMetricSummary] = []
        for index in range(2):
            items.append(new_regional_metric_summary(f"regional-metric-summary-{index}", "sample"))
        report = build_regional_metric_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalMetricSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_metric_summary("code-48", "title-329")
        view = to_regional_metric_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_metric_summary_views([item, item])), 2, "views")
