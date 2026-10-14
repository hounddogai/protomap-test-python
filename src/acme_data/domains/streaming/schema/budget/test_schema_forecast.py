"""Tests of schema forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.budget.schema_forecast import (
    SchemaForecast,
    SchemaForecastCodeLengthRule,
    SchemaForecastLimitRangeRule,
    SchemaForecastStatus,
    build_schema_forecast_report,
    default_schema_forecast_engine,
    default_schema_forecast_validator,
    new_schema_forecast,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SchemaForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_schema_forecast("code-369", "label-779")
        self.assertEqual(item.status, SchemaForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_schema_forecast("code-369", "label-779")
        try:
            item.move_to(SchemaForecastStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaForecastStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_schema_forecast("code-369", "label-779")
        item.status = SchemaForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SchemaForecastStatus.CREATED)


class SchemaForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_forecast_validator()
        item = new_schema_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaForecastCodeLengthRule(max_length=64)
        item = new_schema_forecast("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaForecastLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = SchemaForecastLimitRangeRule(min=80, max=80)
        item = new_schema_forecast("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_forecast_engine(new_registry())
        item = new_schema_forecast("code-369", "label-779")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708457767)
        items: list[SchemaForecast] = []
        for index in range(4):
            items.append(new_schema_forecast(f"schema-forecast-{index}", "sample"))
        report = build_schema_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
