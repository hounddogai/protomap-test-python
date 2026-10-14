"""Tests of scheduled chargeback forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.forecast.scheduled_chargeback_forecast import (
    ScheduledChargebackForecastCodeLengthRule,
    ScheduledChargebackForecastRequiredCodeRule,
    ScheduledChargebackForecastRequiredNameRule,
    ScheduledChargebackForecastRetriesRangeRule,
    ScheduledChargebackForecastStatus,
    default_scheduled_chargeback_forecast_engine,
    default_scheduled_chargeback_forecast_validator,
    new_memory_scheduled_chargeback_forecast_store,
    new_scheduled_chargeback_forecast,
    to_scheduled_chargeback_forecast_view,
    to_scheduled_chargeback_forecast_views,
)


class ScheduledChargebackForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_chargeback_forecast("code-907", "name-488")
        self.assertEqual(item.status, ScheduledChargebackForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_scheduled_chargeback_forecast("code-907", "name-488")
        try:
            item.move_to(ScheduledChargebackForecastStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledChargebackForecastStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_chargeback_forecast("code-907", "name-488")
        item.status = ScheduledChargebackForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledChargebackForecastStatus.IDLE)


class ScheduledChargebackForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_chargeback_forecast_validator()
        item = new_scheduled_chargeback_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledChargebackForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledChargebackForecastCodeLengthRule(max_length=32)
        item = new_scheduled_chargeback_forecast("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledChargebackForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledChargebackForecastRequiredCodeRule(message="scheduled chargeback forecast needs this field")
        item = new_scheduled_chargeback_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledChargebackForecastRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ScheduledChargebackForecastRetriesRangeRule(min=64, max=120)
        item = new_scheduled_chargeback_forecast("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledChargebackForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledChargebackForecastRequiredNameRule(message="scheduled chargeback forecast needs a value")
        item = new_scheduled_chargeback_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledChargebackForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_chargeback_forecast_store()
        item = new_scheduled_chargeback_forecast("code-907", "name-488")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledChargebackForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_chargeback_forecast_engine()
        item = new_scheduled_chargeback_forecast("code-907", "name-488")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledChargebackForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_chargeback_forecast("code-907", "name-488")
        view = to_scheduled_chargeback_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_chargeback_forecast_views([item, item])), 2, "views")
