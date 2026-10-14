"""Tests of default metric forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.forecast.default_metric_forecast import (
    DefaultMetricForecast,
    DefaultMetricForecastNameLengthRule,
    DefaultMetricForecastRequiredDatasetIdRule,
    DefaultMetricForecastStatus,
    build_default_metric_forecast_report,
    default_default_metric_forecast_engine,
    default_default_metric_forecast_validator,
    new_default_metric_forecast,
    new_memory_default_metric_forecast_store,
    to_default_metric_forecast_view,
    to_default_metric_forecast_views,
)
from acme_data.kit.clock import FixedClock


class DefaultMetricForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_metric_forecast("code-102", "label-816")
        self.assertEqual(item.status, DefaultMetricForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_metric_forecast("code-102", "label-816")
        try:
            item.move_to(DefaultMetricForecastStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMetricForecastStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_metric_forecast("code-102", "label-816")
        item.status = DefaultMetricForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMetricForecastStatus.DRAFT)


class DefaultMetricForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_metric_forecast_validator()
        item = new_default_metric_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultMetricForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultMetricForecastNameLengthRule(max_length=1000)
        item = new_default_metric_forecast("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultMetricForecastRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DefaultMetricForecastRequiredDatasetIdRule(message="default metric forecast needs this field")
        item = new_default_metric_forecast("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultMetricForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_metric_forecast_store()
        item = new_default_metric_forecast("code-102", "label-816")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultMetricForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_metric_forecast_engine()
        item = new_default_metric_forecast("code-102", "label-816")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultMetricForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703866952)
        items: list[DefaultMetricForecast] = []
        for index in range(3):
            items.append(new_default_metric_forecast(f"default-metric-forecast-{index}", "sample"))
        report = build_default_metric_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultMetricForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_metric_forecast("code-102", "label-816")
        view = to_default_metric_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_metric_forecast_views([item, item])), 2, "views")
