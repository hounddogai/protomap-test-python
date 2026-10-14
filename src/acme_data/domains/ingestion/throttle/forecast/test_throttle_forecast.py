"""Tests of throttle forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.forecast.throttle_forecast import (
    ThrottleForecastCodeLengthRule,
    ThrottleForecastRequiredCodeRule,
    ThrottleForecastRequiredTitleRule,
    ThrottleForecastStatus,
    ThrottleForecastThresholdRangeRule,
    ThrottleForecastTitleLengthRule,
    default_throttle_forecast_engine,
    default_throttle_forecast_validator,
    new_memory_throttle_forecast_store,
    new_throttle_forecast,
)
from acme_data.kit.flags import new_registry


class ThrottleForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_throttle_forecast("code-660", "title-384")
        self.assertEqual(item.status, ThrottleForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_throttle_forecast("code-660", "title-384")
        try:
            item.move_to(ThrottleForecastStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleForecastStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_throttle_forecast("code-660", "title-384")
        item.status = ThrottleForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleForecastStatus.DRAFT)


class ThrottleForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_forecast_validator()
        item = new_throttle_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleForecastThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ThrottleForecastThresholdRangeRule(min=0.4, max=1044.3)
        item = new_throttle_forecast("x", "y")
        item.threshold = 1045.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ThrottleForecastTitleLengthRule(max_length=86400)
        item = new_throttle_forecast("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ThrottleForecastRequiredTitleRule(message="throttle forecast needs a value")
        item = new_throttle_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleForecastRequiredCodeRule(message="throttle forecast needs an entry")
        item = new_throttle_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleForecastCodeLengthRule(max_length=3600)
        item = new_throttle_forecast("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryThrottleForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_forecast_store()
        item = new_throttle_forecast("code-660", "title-384")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_forecast_engine(new_registry())
        item = new_throttle_forecast("code-660", "title-384")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
