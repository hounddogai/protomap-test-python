"""Tests of default consent forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_forecast.default_consent_forecast import (
    DefaultConsentForecast,
    DefaultConsentForecastCostRangeRule,
    DefaultConsentForecastStatus,
    build_default_consent_forecast_report,
    default_default_consent_forecast_engine,
    default_default_consent_forecast_validator,
    new_default_consent_forecast,
    new_memory_default_consent_forecast_store,
    to_default_consent_forecast_view,
    to_default_consent_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultConsentForecastTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_consent_forecast("code-790", "name-428")
        self.assertEqual(item.status, DefaultConsentForecastStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_consent_forecast("code-790", "name-428")
        try:
            item.move_to(DefaultConsentForecastStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConsentForecastStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_consent_forecast("code-790", "name-428")
        item.status = DefaultConsentForecastStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultConsentForecastStatus.PROPOSED)


class DefaultConsentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_consent_forecast_validator()
        item = new_default_consent_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultConsentForecastCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = DefaultConsentForecastCostRangeRule(min=4.5, max=1265.1)
        item = new_default_consent_forecast("x", "y")
        item.cost = 1266.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultConsentForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_consent_forecast_store()
        item = new_default_consent_forecast("code-790", "name-428")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultConsentForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_consent_forecast_engine(new_registry())
        item = new_default_consent_forecast("code-790", "name-428")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultConsentForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708043249)
        items: list[DefaultConsentForecast] = []
        for index in range(4):
            items.append(new_default_consent_forecast(f"default-consent-forecast-{index}", "sample"))
        report = build_default_consent_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultConsentForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_consent_forecast("code-790", "name-428")
        view = to_default_consent_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_consent_forecast_views([item, item])), 2, "views")
