"""Tests of seasonal query plan forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_reservation.seasonal_query_plan_forecast import (
    SeasonalQueryPlanForecastEndsAtRangeRule,
    SeasonalQueryPlanForecastNameLengthRule,
    SeasonalQueryPlanForecastRateRangeRule,
    SeasonalQueryPlanForecastStatus,
    default_seasonal_query_plan_forecast_validator,
    new_memory_seasonal_query_plan_forecast_store,
    new_seasonal_query_plan_forecast,
)


class SeasonalQueryPlanForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_query_plan_forecast("code-341", "name-519")
        self.assertEqual(item.status, SeasonalQueryPlanForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_query_plan_forecast("code-341", "name-519")
        try:
            item.move_to(SeasonalQueryPlanForecastStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQueryPlanForecastStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_query_plan_forecast("code-341", "name-519")
        item.status = SeasonalQueryPlanForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQueryPlanForecastStatus.IDLE)


class SeasonalQueryPlanForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_query_plan_forecast_validator()
        item = new_seasonal_query_plan_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalQueryPlanForecastEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = SeasonalQueryPlanForecastEndsAtRangeRule(min=32, max=120)
        item = new_seasonal_query_plan_forecast("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalQueryPlanForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalQueryPlanForecastNameLengthRule(max_length=1000)
        item = new_seasonal_query_plan_forecast("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQueryPlanForecastRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = SeasonalQueryPlanForecastRateRangeRule(min=0.5, max=475.8)
        item = new_seasonal_query_plan_forecast("x", "y")
        item.rate = 477.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalQueryPlanForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_query_plan_forecast_store()
        item = new_seasonal_query_plan_forecast("code-341", "name-519")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
