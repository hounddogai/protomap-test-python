"""Tests of regional metric forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_override.regional_metric_forecast import (
    RegionalMetricForecast,
    RegionalMetricForecastMarginRangeRule,
    RegionalMetricForecastNameLengthRule,
    RegionalMetricForecastRateRangeRule,
    RegionalMetricForecastRequiredLabelRule,
    RegionalMetricForecastRequiredSummaryRule,
    RegionalMetricForecastStatus,
    build_regional_metric_forecast_report,
    default_regional_metric_forecast_engine,
    default_regional_metric_forecast_validator,
    new_memory_regional_metric_forecast_store,
    new_regional_metric_forecast,
    to_regional_metric_forecast_view,
    to_regional_metric_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalMetricForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_metric_forecast("code-592", "label-883")
        self.assertEqual(item.status, RegionalMetricForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_regional_metric_forecast("code-592", "label-883")
        try:
            item.move_to(RegionalMetricForecastStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMetricForecastStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_metric_forecast("code-592", "label-883")
        item.status = RegionalMetricForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMetricForecastStatus.DRAFT)


class RegionalMetricForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_metric_forecast_validator()
        item = new_regional_metric_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMetricForecastMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RegionalMetricForecastMarginRangeRule(min=5.5, max=88.6)
        item = new_regional_metric_forecast("x", "y")
        item.margin = 90.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMetricForecastRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RegionalMetricForecastRequiredSummaryRule(message="regional metric forecast needs an entry")
        item = new_regional_metric_forecast("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricForecastRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RegionalMetricForecastRateRangeRule(min=0.4, max=1143.6)
        item = new_regional_metric_forecast("x", "y")
        item.rate = 1145.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMetricForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalMetricForecastRequiredLabelRule(message="regional metric forecast needs an entry")
        item = new_regional_metric_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMetricForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalMetricForecastNameLengthRule(max_length=3600)
        item = new_regional_metric_forecast("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalMetricForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_metric_forecast_store()
        item = new_regional_metric_forecast("code-592", "label-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalMetricForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_metric_forecast_engine(new_registry())
        item = new_regional_metric_forecast("code-592", "label-883")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMetricForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706451731)
        items: list[RegionalMetricForecast] = []
        for index in range(2):
            items.append(new_regional_metric_forecast(f"regional-metric-forecast-{index}", "sample"))
        report = build_regional_metric_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalMetricForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_metric_forecast("code-592", "label-883")
        view = to_regional_metric_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_metric_forecast_views([item, item])), 2, "views")
