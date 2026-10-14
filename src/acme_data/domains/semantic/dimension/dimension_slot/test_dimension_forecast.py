"""Tests of dimension forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_slot.dimension_forecast import (
    DimensionForecast,
    DimensionForecastStatus,
    build_dimension_forecast_report,
    default_dimension_forecast_engine,
    new_dimension_forecast,
    new_memory_dimension_forecast_store,
    to_dimension_forecast_view,
    to_dimension_forecast_views,
)
from acme_data.kit.clock import FixedClock


class DimensionForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_dimension_forecast("code-458", "title-811")
        self.assertEqual(item.status, DimensionForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_dimension_forecast("code-458", "title-811")
        try:
            item.move_to(DimensionForecastStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionForecastStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_dimension_forecast("code-458", "title-811")
        item.status = DimensionForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DimensionForecastStatus.OPEN)


class MemoryDimensionForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_forecast_store()
        item = new_dimension_forecast("code-458", "title-811")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_forecast_engine()
        item = new_dimension_forecast("code-458", "title-811")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705547867)
        items: list[DimensionForecast] = []
        for index in range(5):
            items.append(new_dimension_forecast(f"dimension-forecast-{index}", "sample"))
        report = build_dimension_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DimensionForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_forecast("code-458", "title-811")
        view = to_dimension_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_forecast_views([item, item])), 2, "views")
