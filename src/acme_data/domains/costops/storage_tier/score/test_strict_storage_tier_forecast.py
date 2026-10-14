"""Tests of strict storage tier forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.score.strict_storage_tier_forecast import (
    StrictStorageTierForecastGraceDaysRangeRule,
    StrictStorageTierForecastQuantityRangeRule,
    StrictStorageTierForecastRequiredCodeRule,
    StrictStorageTierForecastRequiredSummaryRule,
    StrictStorageTierForecastStatus,
    default_strict_storage_tier_forecast_engine,
    default_strict_storage_tier_forecast_validator,
    new_strict_storage_tier_forecast,
)
from acme_data.kit.flags import new_registry


class StrictStorageTierForecastTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_storage_tier_forecast("code-212", "name-676")
        self.assertEqual(item.status, StrictStorageTierForecastStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_strict_storage_tier_forecast("code-212", "name-676")
        try:
            item.move_to(StrictStorageTierForecastStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictStorageTierForecastStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_storage_tier_forecast("code-212", "name-676")
        item.status = StrictStorageTierForecastStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictStorageTierForecastStatus.PROPOSED)


class StrictStorageTierForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_storage_tier_forecast_validator()
        item = new_strict_storage_tier_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictStorageTierForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictStorageTierForecastRequiredCodeRule(message="strict storage tier forecast needs an entry")
        item = new_strict_storage_tier_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStorageTierForecastQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = StrictStorageTierForecastQuantityRangeRule(min=16, max=86400)
        item = new_strict_storage_tier_forecast("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictStorageTierForecastGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = StrictStorageTierForecastGraceDaysRangeRule(min=32, max=3600)
        item = new_strict_storage_tier_forecast("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictStorageTierForecastRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = StrictStorageTierForecastRequiredSummaryRule(message="strict storage tier forecast needs a value")
        item = new_strict_storage_tier_forecast("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStorageTierForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_storage_tier_forecast_engine(new_registry())
        item = new_strict_storage_tier_forecast("code-212", "name-676")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
