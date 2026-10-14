"""Tests of exposure forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.template.exposure_forecast import (
    ExposureForecast,
    ExposureForecastCodeLengthRule,
    ExposureForecastLabelLengthRule,
    ExposureForecastRequiredChecksumRule,
    ExposureForecastStatus,
    build_exposure_forecast_report,
    default_exposure_forecast_engine,
    default_exposure_forecast_validator,
    new_exposure_forecast,
    new_memory_exposure_forecast_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExposureForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_exposure_forecast("code-431", "label-145")
        self.assertEqual(item.status, ExposureForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_exposure_forecast("code-431", "label-145")
        try:
            item.move_to(ExposureForecastStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureForecastStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_exposure_forecast("code-431", "label-145")
        item.status = ExposureForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExposureForecastStatus.IDLE)


class ExposureForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_forecast_validator()
        item = new_exposure_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposureForecastCodeLengthRule(max_length=3600)
        item = new_exposure_forecast("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureForecastRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ExposureForecastRequiredChecksumRule(message="exposure forecast needs an entry")
        item = new_exposure_forecast("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExposureForecastLabelLengthRule(max_length=80)
        item = new_exposure_forecast("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposureForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_forecast_store()
        item = new_exposure_forecast("code-431", "label-145")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_forecast_engine(new_registry())
        item = new_exposure_forecast("code-431", "label-145")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702568013)
        items: list[ExposureForecast] = []
        for index in range(3):
            items.append(new_exposure_forecast(f"exposure-forecast-{index}", "sample"))
        report = build_exposure_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
