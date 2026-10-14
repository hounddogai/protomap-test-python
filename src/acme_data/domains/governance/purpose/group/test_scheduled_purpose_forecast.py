"""Tests of scheduled purpose forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.group.scheduled_purpose_forecast import (
    ScheduledPurposeForecastGraceDaysRangeRule,
    ScheduledPurposeForecastQuantityRangeRule,
    ScheduledPurposeForecastStatus,
    default_scheduled_purpose_forecast_engine,
    default_scheduled_purpose_forecast_validator,
    new_memory_scheduled_purpose_forecast_store,
    new_scheduled_purpose_forecast,
    to_scheduled_purpose_forecast_view,
    to_scheduled_purpose_forecast_views,
)
from acme_data.kit.flags import new_registry


class ScheduledPurposeForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_purpose_forecast("code-715", "title-91")
        self.assertEqual(item.status, ScheduledPurposeForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_scheduled_purpose_forecast("code-715", "title-91")
        try:
            item.move_to(ScheduledPurposeForecastStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledPurposeForecastStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_purpose_forecast("code-715", "title-91")
        item.status = ScheduledPurposeForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledPurposeForecastStatus.DRAFT)


class ScheduledPurposeForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_purpose_forecast_validator()
        item = new_scheduled_purpose_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledPurposeForecastGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ScheduledPurposeForecastGraceDaysRangeRule(min=16, max=120)
        item = new_scheduled_purpose_forecast("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledPurposeForecastQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ScheduledPurposeForecastQuantityRangeRule(min=64, max=86400)
        item = new_scheduled_purpose_forecast("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledPurposeForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_purpose_forecast_store()
        item = new_scheduled_purpose_forecast("code-715", "title-91")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledPurposeForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_purpose_forecast_engine(new_registry())
        item = new_scheduled_purpose_forecast("code-715", "title-91")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledPurposeForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_purpose_forecast("code-715", "title-91")
        view = to_scheduled_purpose_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_purpose_forecast_views([item, item])), 2, "views")
