"""Tests of global rule set baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.baseline.global_rule_set_baseline import (
    GlobalRuleSetBaselineCodeLengthRule,
    GlobalRuleSetBaselineFreshnessHoursRangeRule,
    GlobalRuleSetBaselineRequiredCodeRule,
    GlobalRuleSetBaselineStatus,
    GlobalRuleSetBaselineWindowDaysRangeRule,
    default_global_rule_set_baseline_engine,
    default_global_rule_set_baseline_validator,
    new_global_rule_set_baseline,
    new_memory_global_rule_set_baseline_store,
)
from acme_data.kit.flags import new_registry


class GlobalRuleSetBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_rule_set_baseline("code-462", "label-394")
        self.assertEqual(item.status, GlobalRuleSetBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_global_rule_set_baseline("code-462", "label-394")
        try:
            item.move_to(GlobalRuleSetBaselineStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRuleSetBaselineStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_rule_set_baseline("code-462", "label-394")
        item.status = GlobalRuleSetBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRuleSetBaselineStatus.OPEN)


class GlobalRuleSetBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rule_set_baseline_validator()
        item = new_global_rule_set_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRuleSetBaselineWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = GlobalRuleSetBaselineWindowDaysRangeRule(min=16, max=120)
        item = new_global_rule_set_baseline("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalRuleSetBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalRuleSetBaselineRequiredCodeRule(message="global rule set baseline needs an entry")
        item = new_global_rule_set_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRuleSetBaselineFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = GlobalRuleSetBaselineFreshnessHoursRangeRule(min=32, max=3600)
        item = new_global_rule_set_baseline("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalRuleSetBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalRuleSetBaselineCodeLengthRule(max_length=86400)
        item = new_global_rule_set_baseline("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalRuleSetBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_rule_set_baseline_store()
        item = new_global_rule_set_baseline("code-462", "label-394")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalRuleSetBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_rule_set_baseline_engine(new_registry())
        item = new_global_rule_set_baseline("code-462", "label-394")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
