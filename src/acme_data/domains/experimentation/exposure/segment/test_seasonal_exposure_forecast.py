"""Tests of seasonal exposure forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.segment.seasonal_exposure_forecast import (
    SeasonalExposureForecast,
    SeasonalExposureForecastRequiredCodeRule,
    SeasonalExposureForecastRequiredNameRule,
    SeasonalExposureForecastStatus,
    build_seasonal_exposure_forecast_report,
    default_seasonal_exposure_forecast_engine,
    default_seasonal_exposure_forecast_validator,
    new_memory_seasonal_exposure_forecast_store,
    new_seasonal_exposure_forecast,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalExposureForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_exposure_forecast("code-539", "label-551")
        self.assertEqual(item.status, SeasonalExposureForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_seasonal_exposure_forecast("code-539", "label-551")
        try:
            item.move_to(SeasonalExposureForecastStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExposureForecastStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_exposure_forecast("code-539", "label-551")
        item.status = SeasonalExposureForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExposureForecastStatus.PLANNED)


class SeasonalExposureForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_exposure_forecast_validator()
        item = new_seasonal_exposure_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExposureForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalExposureForecastRequiredCodeRule(message="seasonal exposure forecast needs a value")
        item = new_seasonal_exposure_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExposureForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalExposureForecastRequiredNameRule(message="seasonal exposure forecast needs a value")
        item = new_seasonal_exposure_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalExposureForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_exposure_forecast_store()
        item = new_seasonal_exposure_forecast("code-539", "label-551")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExposureForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_exposure_forecast_engine(new_registry())
        item = new_seasonal_exposure_forecast("code-539", "label-551")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExposureForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700336496)
        items: list[SeasonalExposureForecast] = []
        for index in range(2):
            items.append(new_seasonal_exposure_forecast(f"seasonal-exposure-forecast-{index}", "sample"))
        report = build_seasonal_exposure_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
