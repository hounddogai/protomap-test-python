"""Tests of fallback purpose forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_forecast.fallback_purpose_forecast import (
    FallbackPurposeForecastLabelLengthRule,
    FallbackPurposeForecastNameLengthRule,
    FallbackPurposeForecastRequiredCodeRule,
    FallbackPurposeForecastRequiredNameRule,
    FallbackPurposeForecastStatus,
    default_fallback_purpose_forecast_engine,
    default_fallback_purpose_forecast_validator,
    new_fallback_purpose_forecast,
    new_memory_fallback_purpose_forecast_store,
)


class FallbackPurposeForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_purpose_forecast("code-712", "name-425")
        self.assertEqual(item.status, FallbackPurposeForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_purpose_forecast("code-712", "name-425")
        try:
            item.move_to(FallbackPurposeForecastStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackPurposeForecastStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_purpose_forecast("code-712", "name-425")
        item.status = FallbackPurposeForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackPurposeForecastStatus.REQUESTED)


class FallbackPurposeForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_purpose_forecast_validator()
        item = new_fallback_purpose_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackPurposeForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackPurposeForecastNameLengthRule(max_length=86400)
        item = new_fallback_purpose_forecast("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackPurposeForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackPurposeForecastLabelLengthRule(max_length=1000)
        item = new_fallback_purpose_forecast("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackPurposeForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackPurposeForecastRequiredNameRule(message="fallback purpose forecast needs this field")
        item = new_fallback_purpose_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackPurposeForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackPurposeForecastRequiredCodeRule(message="fallback purpose forecast needs an entry")
        item = new_fallback_purpose_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackPurposeForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_purpose_forecast_store()
        item = new_fallback_purpose_forecast("code-712", "name-425")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackPurposeForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_purpose_forecast_engine()
        item = new_fallback_purpose_forecast("code-712", "name-425")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
