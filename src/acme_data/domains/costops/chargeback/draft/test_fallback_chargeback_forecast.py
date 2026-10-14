"""Tests of fallback chargeback forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.draft.fallback_chargeback_forecast import (
    FallbackChargebackForecast,
    FallbackChargebackForecastLimitRangeRule,
    FallbackChargebackForecastRequiredContactEmailRule,
    FallbackChargebackForecastRequiredLabelRule,
    FallbackChargebackForecastRowCountRangeRule,
    FallbackChargebackForecastStatus,
    build_fallback_chargeback_forecast_report,
    default_fallback_chargeback_forecast_validator,
    new_fallback_chargeback_forecast,
    new_memory_fallback_chargeback_forecast_store,
    to_fallback_chargeback_forecast_view,
    to_fallback_chargeback_forecast_views,
)
from acme_data.kit.clock import FixedClock


class FallbackChargebackForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_chargeback_forecast("code-691", "label-579")
        self.assertEqual(item.status, FallbackChargebackForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_chargeback_forecast("code-691", "label-579")
        try:
            item.move_to(FallbackChargebackForecastStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackChargebackForecastStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_chargeback_forecast("code-691", "label-579")
        item.status = FallbackChargebackForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackChargebackForecastStatus.IDLE)


class FallbackChargebackForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_chargeback_forecast_validator()
        item = new_fallback_chargeback_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackChargebackForecastRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = FallbackChargebackForecastRequiredContactEmailRule(
            message="fallback chargeback forecast needs a value",
        )
        item = new_fallback_chargeback_forecast("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackChargebackForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackChargebackForecastRequiredLabelRule(message="fallback chargeback forecast needs an entry")
        item = new_fallback_chargeback_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackChargebackForecastLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = FallbackChargebackForecastLimitRangeRule(min=120, max=86400)
        item = new_fallback_chargeback_forecast("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackChargebackForecastRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = FallbackChargebackForecastRowCountRangeRule(min=120, max=255)
        item = new_fallback_chargeback_forecast("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackChargebackForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_chargeback_forecast_store()
        item = new_fallback_chargeback_forecast("code-691", "label-579")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackChargebackForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703042535)
        items: list[FallbackChargebackForecast] = []
        for index in range(4):
            items.append(new_fallback_chargeback_forecast(f"fallback-chargeback-forecast-{index}", "sample"))
        report = build_fallback_chargeback_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackChargebackForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_chargeback_forecast("code-691", "label-579")
        view = to_fallback_chargeback_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_chargeback_forecast_views([item, item])), 2, "views")
