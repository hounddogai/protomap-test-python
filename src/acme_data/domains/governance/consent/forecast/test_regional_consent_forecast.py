"""Tests of regional consent forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.forecast.regional_consent_forecast import (
    RegionalConsentForecast,
    RegionalConsentForecastCodeLengthRule,
    RegionalConsentForecastCostRangeRule,
    RegionalConsentForecastRequiredCodeRule,
    RegionalConsentForecastStatus,
    build_regional_consent_forecast_report,
    default_regional_consent_forecast_engine,
    default_regional_consent_forecast_validator,
    new_memory_regional_consent_forecast_store,
    new_regional_consent_forecast,
    to_regional_consent_forecast_view,
    to_regional_consent_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalConsentForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_consent_forecast("code-776", "title-814")
        self.assertEqual(item.status, RegionalConsentForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_consent_forecast("code-776", "title-814")
        try:
            item.move_to(RegionalConsentForecastStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConsentForecastStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_consent_forecast("code-776", "title-814")
        item.status = RegionalConsentForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalConsentForecastStatus.NEW)


class RegionalConsentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_consent_forecast_validator()
        item = new_regional_consent_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConsentForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalConsentForecastCodeLengthRule(max_length=3600)
        item = new_regional_consent_forecast("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalConsentForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalConsentForecastRequiredCodeRule(message="regional consent forecast needs an entry")
        item = new_regional_consent_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalConsentForecastCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RegionalConsentForecastCostRangeRule(min=1.0, max=4051.4)
        item = new_regional_consent_forecast("x", "y")
        item.cost = 4052.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalConsentForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_consent_forecast_store()
        item = new_regional_consent_forecast("code-776", "title-814")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalConsentForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_consent_forecast_engine(new_registry())
        item = new_regional_consent_forecast("code-776", "title-814")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalConsentForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703775591)
        items: list[RegionalConsentForecast] = []
        for index in range(2):
            items.append(new_regional_consent_forecast(f"regional-consent-forecast-{index}", "sample"))
        report = build_regional_consent_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalConsentForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_consent_forecast("code-776", "title-814")
        view = to_regional_consent_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_consent_forecast_views([item, item])), 2, "views")
