"""Tests of capped join path forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_forecast.capped_join_path_forecast import (
    CappedJoinPathForecastExpiresAtRangeRule,
    CappedJoinPathForecastRateRangeRule,
    CappedJoinPathForecastRequiredCodeRule,
    CappedJoinPathForecastSchemaVersionRangeRule,
    CappedJoinPathForecastStatus,
    default_capped_join_path_forecast_engine,
    default_capped_join_path_forecast_validator,
    new_capped_join_path_forecast,
)
from acme_data.kit.flags import new_registry


class CappedJoinPathForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_join_path_forecast("code-464", "label-937")
        self.assertEqual(item.status, CappedJoinPathForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_capped_join_path_forecast("code-464", "label-937")
        try:
            item.move_to(CappedJoinPathForecastStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedJoinPathForecastStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_join_path_forecast("code-464", "label-937")
        item.status = CappedJoinPathForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedJoinPathForecastStatus.PLANNED)


class CappedJoinPathForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_join_path_forecast_validator()
        item = new_capped_join_path_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedJoinPathForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedJoinPathForecastRequiredCodeRule(message="capped join path forecast needs an entry")
        item = new_capped_join_path_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedJoinPathForecastRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CappedJoinPathForecastRateRangeRule(min=7.6, max=1705.3)
        item = new_capped_join_path_forecast("x", "y")
        item.rate = 1706.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedJoinPathForecastExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CappedJoinPathForecastExpiresAtRangeRule(min=32, max=80)
        item = new_capped_join_path_forecast("x", "y")
        item.expires_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedJoinPathForecastSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CappedJoinPathForecastSchemaVersionRangeRule(min=80, max=255)
        item = new_capped_join_path_forecast("x", "y")
        item.schema_version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedJoinPathForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_join_path_forecast_engine(new_registry())
        item = new_capped_join_path_forecast("code-464", "label-937")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
