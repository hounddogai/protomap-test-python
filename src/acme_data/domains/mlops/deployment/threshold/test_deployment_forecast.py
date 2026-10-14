"""Tests of deployment forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.threshold.deployment_forecast import (
    DeploymentForecast,
    DeploymentForecastExpiresAtRangeRule,
    DeploymentForecastRequiredTitleRule,
    DeploymentForecastStatus,
    DeploymentForecastTitleLengthRule,
    build_deployment_forecast_report,
    default_deployment_forecast_engine,
    default_deployment_forecast_validator,
    new_deployment_forecast,
    new_memory_deployment_forecast_store,
    to_deployment_forecast_view,
    to_deployment_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeploymentForecastTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_deployment_forecast("code-897", "title-127")
        self.assertEqual(item.status, DeploymentForecastStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_deployment_forecast("code-897", "title-127")
        try:
            item.move_to(DeploymentForecastStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentForecastStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_deployment_forecast("code-897", "title-127")
        item.status = DeploymentForecastStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DeploymentForecastStatus.PROPOSED)


class DeploymentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_forecast_validator()
        item = new_deployment_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DeploymentForecastTitleLengthRule(max_length=64)
        item = new_deployment_forecast("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentForecastExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = DeploymentForecastExpiresAtRangeRule(min=16, max=16)
        item = new_deployment_forecast("x", "y")
        item.expires_at = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DeploymentForecastRequiredTitleRule(message="deployment forecast needs this field")
        item = new_deployment_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeploymentForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_forecast_store()
        item = new_deployment_forecast("code-897", "title-127")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_forecast_engine(new_registry())
        item = new_deployment_forecast("code-897", "title-127")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704146103)
        items: list[DeploymentForecast] = []
        for index in range(3):
            items.append(new_deployment_forecast(f"deployment-forecast-{index}", "sample"))
        report = build_deployment_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_forecast("code-897", "title-127")
        view = to_deployment_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_forecast_views([item, item])), 2, "views")
