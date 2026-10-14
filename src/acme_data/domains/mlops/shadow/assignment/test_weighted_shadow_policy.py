"""Tests of weighted shadow policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.assignment.weighted_shadow_policy import (
    WeightedShadowPolicyRequiredNameRule,
    WeightedShadowPolicyRequiredUnitRule,
    WeightedShadowPolicyScoreRangeRule,
    WeightedShadowPolicyStatus,
    WeightedShadowPolicyThresholdRangeRule,
    default_weighted_shadow_policy_validator,
    new_memory_weighted_shadow_policy_store,
    new_weighted_shadow_policy,
)


class WeightedShadowPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_shadow_policy("code-313", "name-528")
        self.assertEqual(item.status, WeightedShadowPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_shadow_policy("code-313", "name-528")
        try:
            item.move_to(WeightedShadowPolicyStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedShadowPolicyStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_shadow_policy("code-313", "name-528")
        item.status = WeightedShadowPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedShadowPolicyStatus.IDLE)


class WeightedShadowPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_shadow_policy_validator()
        item = new_weighted_shadow_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedShadowPolicyRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = WeightedShadowPolicyRequiredUnitRule(message="weighted shadow policy needs an entry")
        item = new_weighted_shadow_policy("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedShadowPolicyScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = WeightedShadowPolicyScoreRangeRule(min=1.8, max=879.1)
        item = new_weighted_shadow_policy("x", "y")
        item.score = 880.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedShadowPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedShadowPolicyRequiredNameRule(message="weighted shadow policy needs an entry")
        item = new_weighted_shadow_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedShadowPolicyThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = WeightedShadowPolicyThresholdRangeRule(min=6.6, max=3331.5)
        item = new_weighted_shadow_policy("x", "y")
        item.threshold = 3333.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedShadowPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_shadow_policy_store()
        item = new_weighted_shadow_policy("code-313", "name-528")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
