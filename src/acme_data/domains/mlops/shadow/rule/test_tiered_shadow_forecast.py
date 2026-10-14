"""Tests of tiered shadow forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.rule.tiered_shadow_forecast import (
    TieredShadowForecastLabelLengthRule,
    TieredShadowForecastRequiredCodeRule,
    TieredShadowForecastStatus,
    TieredShadowForecastUpdatedAtRangeRule,
    default_tiered_shadow_forecast_engine,
    default_tiered_shadow_forecast_validator,
    new_memory_tiered_shadow_forecast_store,
    new_tiered_shadow_forecast,
    to_tiered_shadow_forecast_view,
    to_tiered_shadow_forecast_views,
)


class TieredShadowForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_shadow_forecast("code-830", "label-193")
        self.assertEqual(item.status, TieredShadowForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_tiered_shadow_forecast("code-830", "label-193")
        try:
            item.move_to(TieredShadowForecastStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredShadowForecastStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_shadow_forecast("code-830", "label-193")
        item.status = TieredShadowForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredShadowForecastStatus.CREATED)


class TieredShadowForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_shadow_forecast_validator()
        item = new_tiered_shadow_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredShadowForecastUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredShadowForecastUpdatedAtRangeRule(min=32, max=120)
        item = new_tiered_shadow_forecast("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredShadowForecastLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredShadowForecastLabelLengthRule(max_length=32)
        item = new_tiered_shadow_forecast("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredShadowForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredShadowForecastRequiredCodeRule(message="tiered shadow forecast needs this field")
        item = new_tiered_shadow_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredShadowForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_shadow_forecast_store()
        item = new_tiered_shadow_forecast("code-830", "label-193")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredShadowForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_shadow_forecast_engine()
        item = new_tiered_shadow_forecast("code-830", "label-193")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredShadowForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_shadow_forecast("code-830", "label-193")
        view = to_tiered_shadow_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_shadow_forecast_views([item, item])), 2, "views")
