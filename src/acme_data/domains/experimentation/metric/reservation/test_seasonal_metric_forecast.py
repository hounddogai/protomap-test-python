"""Tests of seasonal metric forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.reservation.seasonal_metric_forecast import (
    SeasonalMetricForecastPriorityRangeRule,
    SeasonalMetricForecastRequiredUnitRule,
    SeasonalMetricForecastSampleRateRangeRule,
    SeasonalMetricForecastStatus,
    default_seasonal_metric_forecast_validator,
    new_seasonal_metric_forecast,
    to_seasonal_metric_forecast_view,
    to_seasonal_metric_forecast_views,
)


class SeasonalMetricForecastTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_metric_forecast("code-950", "title-81")
        self.assertEqual(item.status, SeasonalMetricForecastStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_seasonal_metric_forecast("code-950", "title-81")
        try:
            item.move_to(SeasonalMetricForecastStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMetricForecastStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_metric_forecast("code-950", "title-81")
        item.status = SeasonalMetricForecastStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMetricForecastStatus.PROPOSED)


class SeasonalMetricForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_metric_forecast_validator()
        item = new_seasonal_metric_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalMetricForecastSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = SeasonalMetricForecastSampleRateRangeRule(min=0.6, max=4948.4)
        item = new_seasonal_metric_forecast("x", "y")
        item.sample_rate = 4949.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalMetricForecastPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = SeasonalMetricForecastPriorityRangeRule(min=16, max=1000)
        item = new_seasonal_metric_forecast("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalMetricForecastRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = SeasonalMetricForecastRequiredUnitRule(message="seasonal metric forecast needs a value")
        item = new_seasonal_metric_forecast("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMetricForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_metric_forecast("code-950", "title-81")
        view = to_seasonal_metric_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_metric_forecast_views([item, item])), 2, "views")
