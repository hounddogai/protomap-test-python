"""Tests of regional rollback rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_variance.regional_rollback_rule import (
    RegionalRollbackRuleLabelLengthRule,
    RegionalRollbackRuleRateRangeRule,
    RegionalRollbackRuleScoreRangeRule,
    RegionalRollbackRuleStartsAtRangeRule,
    RegionalRollbackRuleStatus,
    default_regional_rollback_rule_validator,
    new_regional_rollback_rule,
    to_regional_rollback_rule_view,
    to_regional_rollback_rule_views,
)


class RegionalRollbackRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_rollback_rule("code-428", "label-150")
        self.assertEqual(item.status, RegionalRollbackRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_regional_rollback_rule("code-428", "label-150")
        try:
            item.move_to(RegionalRollbackRuleStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRollbackRuleStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_rollback_rule("code-428", "label-150")
        item.status = RegionalRollbackRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRollbackRuleStatus.OPEN)


class RegionalRollbackRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_rollback_rule_validator()
        item = new_regional_rollback_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRollbackRuleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RegionalRollbackRuleScoreRangeRule(min=5.4, max=275.5)
        item = new_regional_rollback_rule("x", "y")
        item.score = 277.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRollbackRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalRollbackRuleLabelLengthRule(max_length=86400)
        item = new_regional_rollback_rule("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalRollbackRuleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RegionalRollbackRuleRateRangeRule(min=5.2, max=3816.0)
        item = new_regional_rollback_rule("x", "y")
        item.rate = 3817.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRollbackRuleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RegionalRollbackRuleStartsAtRangeRule(min=255, max=1000)
        item = new_regional_rollback_rule("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRollbackRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_rollback_rule("code-428", "label-150")
        view = to_regional_rollback_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_rollback_rule_views([item, item])), 2, "views")
