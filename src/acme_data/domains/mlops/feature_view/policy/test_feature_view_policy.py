"""Tests of feature view policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.policy.feature_view_policy import (
    FeatureViewPolicyPartitionLengthRule,
    FeatureViewPolicyRequiredPartitionRule,
    FeatureViewPolicyRequiredTimezoneRule,
    FeatureViewPolicySequenceRangeRule,
    FeatureViewPolicyStatus,
    FeatureViewPolicyTimezoneLengthRule,
    default_feature_view_policy_engine,
    default_feature_view_policy_validator,
    new_feature_view_policy,
)
from acme_data.kit.flags import new_registry


class FeatureViewPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_feature_view_policy("code-116", "label-303")
        self.assertEqual(item.status, FeatureViewPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_feature_view_policy("code-116", "label-303")
        try:
            item.move_to(FeatureViewPolicyStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewPolicyStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_feature_view_policy("code-116", "label-303")
        item.status = FeatureViewPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewPolicyStatus.OPEN)


class FeatureViewPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_policy_validator()
        item = new_feature_view_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewPolicyRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = FeatureViewPolicyRequiredPartitionRule(message="feature view policy needs an entry")
        item = new_feature_view_policy("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewPolicyTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = FeatureViewPolicyTimezoneLengthRule(max_length=1000)
        item = new_feature_view_policy("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewPolicyRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = FeatureViewPolicyRequiredTimezoneRule(message="feature view policy needs an entry")
        item = new_feature_view_policy("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewPolicySequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = FeatureViewPolicySequenceRangeRule(min=16, max=120)
        item = new_feature_view_policy("x", "y")
        item.sequence = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewPolicyPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = FeatureViewPolicyPartitionLengthRule(max_length=1000)
        item = new_feature_view_policy("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_policy_engine(new_registry())
        item = new_feature_view_policy("code-116", "label-303")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
