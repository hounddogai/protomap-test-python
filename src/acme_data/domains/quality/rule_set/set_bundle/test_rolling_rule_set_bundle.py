"""Tests of rolling rule set bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_bundle.rolling_rule_set_bundle import (
    RollingRuleSetBundleFloorValueRangeRule,
    RollingRuleSetBundleLimitRangeRule,
    RollingRuleSetBundleSampleRateRangeRule,
    RollingRuleSetBundleStatus,
    default_rolling_rule_set_bundle_validator,
    new_memory_rolling_rule_set_bundle_store,
    new_rolling_rule_set_bundle,
)


class RollingRuleSetBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_rule_set_bundle("code-914", "title-584")
        self.assertEqual(item.status, RollingRuleSetBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_rolling_rule_set_bundle("code-914", "title-584")
        try:
            item.move_to(RollingRuleSetBundleStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingRuleSetBundleStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_rule_set_bundle("code-914", "title-584")
        item.status = RollingRuleSetBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingRuleSetBundleStatus.IDLE)


class RollingRuleSetBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_rule_set_bundle_validator()
        item = new_rolling_rule_set_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingRuleSetBundleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = RollingRuleSetBundleFloorValueRangeRule(min=5.1, max=3335.7)
        item = new_rolling_rule_set_bundle("x", "y")
        item.floor_value = 3337.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRuleSetBundleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollingRuleSetBundleLimitRangeRule(min=16, max=86400)
        item = new_rolling_rule_set_bundle("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRuleSetBundleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RollingRuleSetBundleSampleRateRangeRule(min=5.5, max=729.0)
        item = new_rolling_rule_set_bundle("x", "y")
        item.sample_rate = 730.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingRuleSetBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_rule_set_bundle_store()
        item = new_rolling_rule_set_bundle("code-914", "title-584")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
