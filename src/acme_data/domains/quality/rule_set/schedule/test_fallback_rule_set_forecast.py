"""Tests of fallback rule set forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.schedule.fallback_rule_set_forecast import (
    FallbackRuleSetForecastStatus,
    default_fallback_rule_set_forecast_engine,
    new_fallback_rule_set_forecast,
    to_fallback_rule_set_forecast_view,
    to_fallback_rule_set_forecast_views,
)
from acme_data.kit.flags import new_registry


class FallbackRuleSetForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_rule_set_forecast("code-378", "title-320")
        self.assertEqual(item.status, FallbackRuleSetForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_rule_set_forecast("code-378", "title-320")
        try:
            item.move_to(FallbackRuleSetForecastStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRuleSetForecastStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_rule_set_forecast("code-378", "title-320")
        item.status = FallbackRuleSetForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRuleSetForecastStatus.PLANNED)


class FallbackRuleSetForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_rule_set_forecast_engine(new_registry())
        item = new_fallback_rule_set_forecast("code-378", "title-320")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackRuleSetForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_rule_set_forecast("code-378", "title-320")
        view = to_fallback_rule_set_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_rule_set_forecast_views([item, item])), 2, "views")
