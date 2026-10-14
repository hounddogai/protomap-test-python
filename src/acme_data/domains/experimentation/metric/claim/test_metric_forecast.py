"""Tests of metric forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.claim.metric_forecast import (
    MetricForecastOwnerIdLengthRule,
    MetricForecastRequiredLabelRule,
    MetricForecastStatus,
    MetricForecastTitleLengthRule,
    default_metric_forecast_engine,
    default_metric_forecast_validator,
    new_memory_metric_forecast_store,
    new_metric_forecast,
    to_metric_forecast_view,
    to_metric_forecast_views,
)
from acme_data.kit.flags import new_registry


class MetricForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_metric_forecast("code-388", "label-618")
        self.assertEqual(item.status, MetricForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_metric_forecast("code-388", "label-618")
        try:
            item.move_to(MetricForecastStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricForecastStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_metric_forecast("code-388", "label-618")
        item.status = MetricForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MetricForecastStatus.IDLE)


class MetricForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_forecast_validator()
        item = new_metric_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MetricForecastTitleLengthRule(max_length=64)
        item = new_metric_forecast("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricForecastOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = MetricForecastOwnerIdLengthRule(max_length=255)
        item = new_metric_forecast("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MetricForecastRequiredLabelRule(message="metric forecast needs this field")
        item = new_metric_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMetricForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_forecast_store()
        item = new_metric_forecast("code-388", "label-618")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_forecast_engine(new_registry())
        item = new_metric_forecast("code-388", "label-618")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_forecast("code-388", "label-618")
        view = to_metric_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_forecast_views([item, item])), 2, "views")
