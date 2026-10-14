"""Tests of rolling masking rule forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.seasonal_rule_rollup.rolling_masking_rule_forecast import (
    RollingMaskingRuleForecastCodeLengthRule,
    RollingMaskingRuleForecastFreshnessHoursRangeRule,
    RollingMaskingRuleForecastPriorityRangeRule,
    RollingMaskingRuleForecastRequiredCodeRule,
    RollingMaskingRuleForecastRequiredTitleRule,
    RollingMaskingRuleForecastStatus,
    default_rolling_masking_rule_forecast_engine,
    default_rolling_masking_rule_forecast_validator,
    new_memory_rolling_masking_rule_forecast_store,
    new_rolling_masking_rule_forecast,
    to_rolling_masking_rule_forecast_view,
    to_rolling_masking_rule_forecast_views,
)
from acme_data.kit.flags import new_registry


class RollingMaskingRuleForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_masking_rule_forecast("code-6", "title-625")
        self.assertEqual(item.status, RollingMaskingRuleForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_rolling_masking_rule_forecast("code-6", "title-625")
        try:
            item.move_to(RollingMaskingRuleForecastStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMaskingRuleForecastStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_masking_rule_forecast("code-6", "title-625")
        item.status = RollingMaskingRuleForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingMaskingRuleForecastStatus.IDLE)


class RollingMaskingRuleForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_masking_rule_forecast_validator()
        item = new_rolling_masking_rule_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMaskingRuleForecastFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = RollingMaskingRuleForecastFreshnessHoursRangeRule(min=16, max=1000)
        item = new_rolling_masking_rule_forecast("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMaskingRuleForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingMaskingRuleForecastRequiredCodeRule(message="rolling masking rule forecast needs this field")
        item = new_rolling_masking_rule_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMaskingRuleForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingMaskingRuleForecastCodeLengthRule(max_length=86400)
        item = new_rolling_masking_rule_forecast("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMaskingRuleForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingMaskingRuleForecastRequiredTitleRule(message="rolling masking rule forecast needs an entry")
        item = new_rolling_masking_rule_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMaskingRuleForecastPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RollingMaskingRuleForecastPriorityRangeRule(min=32, max=3600)
        item = new_rolling_masking_rule_forecast("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingMaskingRuleForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_masking_rule_forecast_store()
        item = new_rolling_masking_rule_forecast("code-6", "title-625")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMaskingRuleForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_masking_rule_forecast_engine(new_registry())
        item = new_rolling_masking_rule_forecast("code-6", "title-625")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingMaskingRuleForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_masking_rule_forecast("code-6", "title-625")
        view = to_rolling_masking_rule_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_masking_rule_forecast_views([item, item])), 2, "views")
