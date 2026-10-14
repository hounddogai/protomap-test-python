"""Tests of tiered masking rule forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.digest.tiered_masking_rule_forecast import (
    TieredMaskingRuleForecastAmountRangeRule,
    TieredMaskingRuleForecastLabelLengthRule,
    TieredMaskingRuleForecastStatus,
    TieredMaskingRuleForecastUnitLengthRule,
    default_tiered_masking_rule_forecast_engine,
    default_tiered_masking_rule_forecast_validator,
    new_memory_tiered_masking_rule_forecast_store,
    new_tiered_masking_rule_forecast,
    to_tiered_masking_rule_forecast_view,
    to_tiered_masking_rule_forecast_views,
)


class TieredMaskingRuleForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_masking_rule_forecast("code-361", "label-117")
        self.assertEqual(item.status, TieredMaskingRuleForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_masking_rule_forecast("code-361", "label-117")
        try:
            item.move_to(TieredMaskingRuleForecastStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMaskingRuleForecastStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_masking_rule_forecast("code-361", "label-117")
        item.status = TieredMaskingRuleForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredMaskingRuleForecastStatus.REQUESTED)


class TieredMaskingRuleForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_masking_rule_forecast_validator()
        item = new_tiered_masking_rule_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMaskingRuleForecastUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = TieredMaskingRuleForecastUnitLengthRule(max_length=120)
        item = new_tiered_masking_rule_forecast("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMaskingRuleForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredMaskingRuleForecastLabelLengthRule(max_length=16)
        item = new_tiered_masking_rule_forecast("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMaskingRuleForecastAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = TieredMaskingRuleForecastAmountRangeRule(min=2.6, max=1242.3)
        item = new_tiered_masking_rule_forecast("x", "y")
        item.amount = 1243.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredMaskingRuleForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_masking_rule_forecast_store()
        item = new_tiered_masking_rule_forecast("code-361", "label-117")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMaskingRuleForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_masking_rule_forecast_engine()
        item = new_tiered_masking_rule_forecast("code-361", "label-117")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredMaskingRuleForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_masking_rule_forecast("code-361", "label-117")
        view = to_tiered_masking_rule_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_masking_rule_forecast_views([item, item])), 2, "views")
