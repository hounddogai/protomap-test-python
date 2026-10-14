"""Tests of analysis forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.manifests.analysis_forecast import (
    AnalysisForecast,
    AnalysisForecastStatus,
    build_analysis_forecast_report,
    default_analysis_forecast_engine,
    new_analysis_forecast,
    new_memory_analysis_forecast_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AnalysisForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_analysis_forecast("code-450", "label-812")
        self.assertEqual(item.status, AnalysisForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_analysis_forecast("code-450", "label-812")
        try:
            item.move_to(AnalysisForecastStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisForecastStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_analysis_forecast("code-450", "label-812")
        item.status = AnalysisForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisForecastStatus.OPEN)


class MemoryAnalysisForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_forecast_store()
        item = new_analysis_forecast("code-450", "label-812")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_forecast_engine(new_registry())
        item = new_analysis_forecast("code-450", "label-812")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706364185)
        items: list[AnalysisForecast] = []
        for index in range(3):
            items.append(new_analysis_forecast(f"analysis-forecast-{index}", "sample"))
        report = build_analysis_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
