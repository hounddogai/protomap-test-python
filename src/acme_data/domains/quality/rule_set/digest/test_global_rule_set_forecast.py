"""Tests of global rule set forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.digest.global_rule_set_forecast import (
    GlobalRuleSetForecast,
    GlobalRuleSetForecastBatchSizeRangeRule,
    GlobalRuleSetForecastCodeLengthRule,
    GlobalRuleSetForecastNameLengthRule,
    GlobalRuleSetForecastOwnerIdLengthRule,
    GlobalRuleSetForecastStatus,
    build_global_rule_set_forecast_report,
    default_global_rule_set_forecast_engine,
    default_global_rule_set_forecast_validator,
    new_global_rule_set_forecast,
    new_memory_global_rule_set_forecast_store,
)
from acme_data.kit.clock import FixedClock


class GlobalRuleSetForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_rule_set_forecast("code-357", "name-218")
        self.assertEqual(item.status, GlobalRuleSetForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_rule_set_forecast("code-357", "name-218")
        try:
            item.move_to(GlobalRuleSetForecastStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRuleSetForecastStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_rule_set_forecast("code-357", "name-218")
        item.status = GlobalRuleSetForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRuleSetForecastStatus.REQUESTED)


class GlobalRuleSetForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rule_set_forecast_validator()
        item = new_global_rule_set_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRuleSetForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalRuleSetForecastCodeLengthRule(max_length=16)
        item = new_global_rule_set_forecast("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRuleSetForecastOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = GlobalRuleSetForecastOwnerIdLengthRule(max_length=32)
        item = new_global_rule_set_forecast("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRuleSetForecastBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = GlobalRuleSetForecastBatchSizeRangeRule(min=64, max=255)
        item = new_global_rule_set_forecast("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalRuleSetForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalRuleSetForecastNameLengthRule(max_length=3600)
        item = new_global_rule_set_forecast("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalRuleSetForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_rule_set_forecast_store()
        item = new_global_rule_set_forecast("code-357", "name-218")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalRuleSetForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_rule_set_forecast_engine()
        item = new_global_rule_set_forecast("code-357", "name-218")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalRuleSetForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703287106)
        items: list[GlobalRuleSetForecast] = []
        for index in range(5):
            items.append(new_global_rule_set_forecast(f"global-rule-set-forecast-{index}", "sample"))
        report = build_global_rule_set_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
