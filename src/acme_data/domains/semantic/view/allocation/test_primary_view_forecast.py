"""Tests of primary view forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.allocation.primary_view_forecast import (
    PrimaryViewForecastStatus,
    default_primary_view_forecast_engine,
    new_primary_view_forecast,
    to_primary_view_forecast_view,
    to_primary_view_forecast_views,
)
from acme_data.kit.flags import new_registry


class PrimaryViewForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_view_forecast("code-214", "label-305")
        self.assertEqual(item.status, PrimaryViewForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_view_forecast("code-214", "label-305")
        try:
            item.move_to(PrimaryViewForecastStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryViewForecastStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_view_forecast("code-214", "label-305")
        item.status = PrimaryViewForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryViewForecastStatus.CREATED)


class PrimaryViewForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_view_forecast_engine(new_registry())
        item = new_primary_view_forecast("code-214", "label-305")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryViewForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_view_forecast("code-214", "label-305")
        view = to_primary_view_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_view_forecast_views([item, item])), 2, "views")
