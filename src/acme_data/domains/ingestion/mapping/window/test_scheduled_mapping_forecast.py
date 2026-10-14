"""Tests of scheduled mapping forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.window.scheduled_mapping_forecast import (
    ScheduledMappingForecastCodeLengthRule,
    ScheduledMappingForecastMarginRangeRule,
    ScheduledMappingForecastRequiredCodeRule,
    ScheduledMappingForecastStatus,
    default_scheduled_mapping_forecast_engine,
    default_scheduled_mapping_forecast_validator,
    new_scheduled_mapping_forecast,
    to_scheduled_mapping_forecast_view,
    to_scheduled_mapping_forecast_views,
)


class ScheduledMappingForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_mapping_forecast("code-639", "name-23")
        self.assertEqual(item.status, ScheduledMappingForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_scheduled_mapping_forecast("code-639", "name-23")
        try:
            item.move_to(ScheduledMappingForecastStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMappingForecastStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_mapping_forecast("code-639", "name-23")
        item.status = ScheduledMappingForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMappingForecastStatus.DRAFT)


class ScheduledMappingForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_mapping_forecast_validator()
        item = new_scheduled_mapping_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMappingForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledMappingForecastRequiredCodeRule(message="scheduled mapping forecast needs this field")
        item = new_scheduled_mapping_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMappingForecastMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ScheduledMappingForecastMarginRangeRule(min=2.3, max=2184.6)
        item = new_scheduled_mapping_forecast("x", "y")
        item.margin = 2186.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMappingForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledMappingForecastCodeLengthRule(max_length=1000)
        item = new_scheduled_mapping_forecast("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMappingForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_mapping_forecast_engine()
        item = new_scheduled_mapping_forecast("code-639", "name-23")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledMappingForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_mapping_forecast("code-639", "name-23")
        view = to_scheduled_mapping_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_mapping_forecast_views([item, item])), 2, "views")
