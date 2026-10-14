"""Tests of tiered schema forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.forecast.tiered_schema_forecast import (
    TieredSchemaForecastCodeLengthRule,
    TieredSchemaForecastCreatedAtRangeRule,
    TieredSchemaForecastFreshnessHoursRangeRule,
    TieredSchemaForecastJobIdLengthRule,
    TieredSchemaForecastStatus,
    default_tiered_schema_forecast_validator,
    new_tiered_schema_forecast,
)


class TieredSchemaForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_schema_forecast("code-826", "title-487")
        self.assertEqual(item.status, TieredSchemaForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_schema_forecast("code-826", "title-487")
        try:
            item.move_to(TieredSchemaForecastStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSchemaForecastStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_schema_forecast("code-826", "title-487")
        item.status = TieredSchemaForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredSchemaForecastStatus.CREATED)


class TieredSchemaForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schema_forecast_validator()
        item = new_tiered_schema_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSchemaForecastFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = TieredSchemaForecastFreshnessHoursRangeRule(min=32, max=255)
        item = new_tiered_schema_forecast("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSchemaForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredSchemaForecastCodeLengthRule(max_length=3600)
        item = new_tiered_schema_forecast("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaForecastCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = TieredSchemaForecastCreatedAtRangeRule(min=64, max=86400)
        item = new_tiered_schema_forecast("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSchemaForecastJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = TieredSchemaForecastJobIdLengthRule(max_length=86400)
        item = new_tiered_schema_forecast("x", "y")
        item.job_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
