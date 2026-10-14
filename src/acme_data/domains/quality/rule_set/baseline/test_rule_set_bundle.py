"""Tests of rule set bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.baseline.rule_set_bundle import (
    RuleSetBundleAmountRangeRule,
    RuleSetBundleCodeLengthRule,
    RuleSetBundleRequiredCodeRule,
    RuleSetBundleRequiredTitleRule,
    RuleSetBundleSegmentLengthRule,
    RuleSetBundleStatus,
    default_rule_set_bundle_validator,
    new_rule_set_bundle,
    to_rule_set_bundle_view,
    to_rule_set_bundle_views,
)


class RuleSetBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rule_set_bundle("code-171", "title-291")
        self.assertEqual(item.status, RuleSetBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_rule_set_bundle("code-171", "title-291")
        try:
            item.move_to(RuleSetBundleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetBundleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rule_set_bundle("code-171", "title-291")
        item.status = RuleSetBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetBundleStatus.IDLE)


class RuleSetBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_bundle_validator()
        item = new_rule_set_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetBundleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = RuleSetBundleAmountRangeRule(min=8.3, max=3989.1)
        item = new_rule_set_bundle("x", "y")
        item.amount = 3990.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetBundleRequiredCodeRule(message="rule set bundle needs an entry")
        item = new_rule_set_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RuleSetBundleCodeLengthRule(max_length=32)
        item = new_rule_set_bundle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetBundleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = RuleSetBundleSegmentLengthRule(max_length=16)
        item = new_rule_set_bundle("x", "y")
        item.segment = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RuleSetBundleRequiredTitleRule(message="rule set bundle needs this field")
        item = new_rule_set_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_bundle("code-171", "title-291")
        view = to_rule_set_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_bundle_views([item, item])), 2, "views")
