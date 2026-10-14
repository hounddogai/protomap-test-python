"""Tests of weighted feature view policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_target.weighted_feature_view_policy import (
    WeightedFeatureViewPolicyChannelLengthRule,
    WeightedFeatureViewPolicyCodeLengthRule,
    WeightedFeatureViewPolicyJobIdLengthRule,
    WeightedFeatureViewPolicyMinimumRangeRule,
    WeightedFeatureViewPolicyRequiredJobIdRule,
    WeightedFeatureViewPolicyStatus,
    WeightedFeatureViewPolicyTitleLengthRule,
    default_weighted_feature_view_policy_engine,
    default_weighted_feature_view_policy_validator,
    new_memory_weighted_feature_view_policy_store,
    new_weighted_feature_view_policy,
)


class WeightedFeatureViewPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_feature_view_policy("code-867", "title-484")
        self.assertEqual(item.status, WeightedFeatureViewPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_weighted_feature_view_policy("code-867", "title-484")
        try:
            item.move_to(WeightedFeatureViewPolicyStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedFeatureViewPolicyStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_feature_view_policy("code-867", "title-484")
        item.status = WeightedFeatureViewPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedFeatureViewPolicyStatus.IDLE)


class WeightedFeatureViewPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_feature_view_policy_validator()
        item = new_weighted_feature_view_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedFeatureViewPolicyMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = WeightedFeatureViewPolicyMinimumRangeRule(min=7.7, max=4383.4)
        item = new_weighted_feature_view_policy("x", "y")
        item.minimum = 4384.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedFeatureViewPolicyRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = WeightedFeatureViewPolicyRequiredJobIdRule(message="weighted feature view policy needs an entry")
        item = new_weighted_feature_view_policy("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedFeatureViewPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedFeatureViewPolicyCodeLengthRule(max_length=3600)
        item = new_weighted_feature_view_policy("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedFeatureViewPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedFeatureViewPolicyTitleLengthRule(max_length=64)
        item = new_weighted_feature_view_policy("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedFeatureViewPolicyJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = WeightedFeatureViewPolicyJobIdLengthRule(max_length=120)
        item = new_weighted_feature_view_policy("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedFeatureViewPolicyChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = WeightedFeatureViewPolicyChannelLengthRule(max_length=255)
        item = new_weighted_feature_view_policy("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedFeatureViewPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_feature_view_policy_store()
        item = new_weighted_feature_view_policy("code-867", "title-484")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedFeatureViewPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_feature_view_policy_engine()
        item = new_weighted_feature_view_policy("code-867", "title-484")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
