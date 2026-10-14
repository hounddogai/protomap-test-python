"""Tests of query plan forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.forecast.query_plan_forecast import (
    QueryPlanForecastStatus,
    default_query_plan_forecast_engine,
    new_query_plan_forecast,
    to_query_plan_forecast_view,
    to_query_plan_forecast_views,
)
from acme_data.kit.flags import new_registry


class QueryPlanForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_query_plan_forecast("code-234", "name-335")
        self.assertEqual(item.status, QueryPlanForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_query_plan_forecast("code-234", "name-335")
        try:
            item.move_to(QueryPlanForecastStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanForecastStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_query_plan_forecast("code-234", "name-335")
        item.status = QueryPlanForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanForecastStatus.IDLE)


class QueryPlanForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_forecast_engine(new_registry())
        item = new_query_plan_forecast("code-234", "name-335")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_forecast("code-234", "name-335")
        view = to_query_plan_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_forecast_views([item, item])), 2, "views")
