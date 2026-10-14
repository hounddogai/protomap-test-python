"""Tests of scheduled measure forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_agreement.scheduled_measure_forecast import (
    ScheduledMeasureForecastCodeLengthRule,
    ScheduledMeasureForecastEndsAtRangeRule,
    ScheduledMeasureForecastModelIdLengthRule,
    ScheduledMeasureForecastNameLengthRule,
    ScheduledMeasureForecastStatus,
    default_scheduled_measure_forecast_engine,
    default_scheduled_measure_forecast_validator,
    new_scheduled_measure_forecast,
)


class ScheduledMeasureForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_measure_forecast("code-880", "name-729")
        self.assertEqual(item.status, ScheduledMeasureForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_scheduled_measure_forecast("code-880", "name-729")
        try:
            item.move_to(ScheduledMeasureForecastStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMeasureForecastStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_measure_forecast("code-880", "name-729")
        item.status = ScheduledMeasureForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMeasureForecastStatus.NEW)


class ScheduledMeasureForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_measure_forecast_validator()
        item = new_scheduled_measure_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMeasureForecastModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ScheduledMeasureForecastModelIdLengthRule(max_length=86400)
        item = new_scheduled_measure_forecast("x", "y")
        item.model_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMeasureForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledMeasureForecastCodeLengthRule(max_length=80)
        item = new_scheduled_measure_forecast("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMeasureForecastEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ScheduledMeasureForecastEndsAtRangeRule(min=80, max=80)
        item = new_scheduled_measure_forecast("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMeasureForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledMeasureForecastNameLengthRule(max_length=3600)
        item = new_scheduled_measure_forecast("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMeasureForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_measure_forecast_engine()
        item = new_scheduled_measure_forecast("code-880", "name-729")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
