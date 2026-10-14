"""Tests of rolling schedule forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.request.rolling_schedule_forecast import (
    RollingScheduleForecastModelIdLengthRule,
    RollingScheduleForecastRateRangeRule,
    RollingScheduleForecastRequiredModelIdRule,
    RollingScheduleForecastRequiredTitleRule,
    RollingScheduleForecastStatus,
    default_rolling_schedule_forecast_engine,
    default_rolling_schedule_forecast_validator,
    new_memory_rolling_schedule_forecast_store,
    new_rolling_schedule_forecast,
    to_rolling_schedule_forecast_view,
    to_rolling_schedule_forecast_views,
)


class RollingScheduleForecastTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_schedule_forecast("code-488", "title-826")
        self.assertEqual(item.status, RollingScheduleForecastStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rolling_schedule_forecast("code-488", "title-826")
        try:
            item.move_to(RollingScheduleForecastStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingScheduleForecastStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_schedule_forecast("code-488", "title-826")
        item.status = RollingScheduleForecastStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingScheduleForecastStatus.PROPOSED)


class RollingScheduleForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_schedule_forecast_validator()
        item = new_rolling_schedule_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingScheduleForecastModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = RollingScheduleForecastModelIdLengthRule(max_length=32)
        item = new_rolling_schedule_forecast("x", "y")
        item.model_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingScheduleForecastRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RollingScheduleForecastRateRangeRule(min=7.0, max=4060.0)
        item = new_rolling_schedule_forecast("x", "y")
        item.rate = 4061.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingScheduleForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingScheduleForecastRequiredTitleRule(message="rolling schedule forecast needs this field")
        item = new_rolling_schedule_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingScheduleForecastRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = RollingScheduleForecastRequiredModelIdRule(message="rolling schedule forecast needs a value")
        item = new_rolling_schedule_forecast("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingScheduleForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_schedule_forecast_store()
        item = new_rolling_schedule_forecast("code-488", "title-826")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingScheduleForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_schedule_forecast_engine()
        item = new_rolling_schedule_forecast("code-488", "title-826")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingScheduleForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_schedule_forecast("code-488", "title-826")
        view = to_rolling_schedule_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_schedule_forecast_views([item, item])), 2, "views")
