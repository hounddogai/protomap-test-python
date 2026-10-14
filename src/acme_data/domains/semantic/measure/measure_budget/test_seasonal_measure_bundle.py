"""Tests of seasonal measure bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_budget.seasonal_measure_bundle import (
    SeasonalMeasureBundleStatus,
    default_seasonal_measure_bundle_engine,
    new_seasonal_measure_bundle,
)
from acme_data.kit.flags import new_registry


class SeasonalMeasureBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_measure_bundle("code-637", "label-534")
        self.assertEqual(item.status, SeasonalMeasureBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_seasonal_measure_bundle("code-637", "label-534")
        try:
            item.move_to(SeasonalMeasureBundleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMeasureBundleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_measure_bundle("code-637", "label-534")
        item.status = SeasonalMeasureBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMeasureBundleStatus.PLANNED)


class SeasonalMeasureBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_measure_bundle_engine(new_registry())
        item = new_seasonal_measure_bundle("code-637", "label-534")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
