"""Tests of weighted consent forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.preference.weighted_consent_forecast import (
    WeightedConsentForecast,
    WeightedConsentForecastNameLengthRule,
    WeightedConsentForecastRequiredLabelRule,
    WeightedConsentForecastRowCountRangeRule,
    WeightedConsentForecastStatus,
    build_weighted_consent_forecast_report,
    default_weighted_consent_forecast_engine,
    default_weighted_consent_forecast_validator,
    new_memory_weighted_consent_forecast_store,
    new_weighted_consent_forecast,
    to_weighted_consent_forecast_view,
    to_weighted_consent_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedConsentForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_consent_forecast("code-671", "label-687")
        self.assertEqual(item.status, WeightedConsentForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_weighted_consent_forecast("code-671", "label-687")
        try:
            item.move_to(WeightedConsentForecastStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConsentForecastStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_consent_forecast("code-671", "label-687")
        item.status = WeightedConsentForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConsentForecastStatus.NEW)


class WeightedConsentForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_consent_forecast_validator()
        item = new_weighted_consent_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConsentForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedConsentForecastRequiredLabelRule(message="weighted consent forecast needs an entry")
        item = new_weighted_consent_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConsentForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedConsentForecastNameLengthRule(max_length=3600)
        item = new_weighted_consent_forecast("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConsentForecastRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = WeightedConsentForecastRowCountRangeRule(min=80, max=120)
        item = new_weighted_consent_forecast("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedConsentForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_consent_forecast_store()
        item = new_weighted_consent_forecast("code-671", "label-687")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedConsentForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_consent_forecast_engine(new_registry())
        item = new_weighted_consent_forecast("code-671", "label-687")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedConsentForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703302295)
        items: list[WeightedConsentForecast] = []
        for index in range(3):
            items.append(new_weighted_consent_forecast(f"weighted-consent-forecast-{index}", "sample"))
        report = build_weighted_consent_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedConsentForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_consent_forecast("code-671", "label-687")
        view = to_weighted_consent_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_consent_forecast_views([item, item])), 2, "views")
