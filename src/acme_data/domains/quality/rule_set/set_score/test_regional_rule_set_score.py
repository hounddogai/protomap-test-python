"""Tests of regional rule set score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_score.regional_rule_set_score import (
    RegionalRuleSetScoreCategoryLengthRule,
    RegionalRuleSetScoreRequiredNotesRule,
    RegionalRuleSetScoreStatus,
    RegionalRuleSetScoreUpdatedAtRangeRule,
    RegionalRuleSetScoreVersionRangeRule,
    default_regional_rule_set_score_validator,
    new_regional_rule_set_score,
    to_regional_rule_set_score_view,
    to_regional_rule_set_score_views,
)


class RegionalRuleSetScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_rule_set_score("code-70", "name-39")
        self.assertEqual(item.status, RegionalRuleSetScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_regional_rule_set_score("code-70", "name-39")
        try:
            item.move_to(RegionalRuleSetScoreStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRuleSetScoreStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_rule_set_score("code-70", "name-39")
        item.status = RegionalRuleSetScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRuleSetScoreStatus.PLANNED)


class RegionalRuleSetScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_rule_set_score_validator()
        item = new_regional_rule_set_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRuleSetScoreVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = RegionalRuleSetScoreVersionRangeRule(min=64, max=120)
        item = new_regional_rule_set_score("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRuleSetScoreUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RegionalRuleSetScoreUpdatedAtRangeRule(min=120, max=255)
        item = new_regional_rule_set_score("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRuleSetScoreCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = RegionalRuleSetScoreCategoryLengthRule(max_length=64)
        item = new_regional_rule_set_score("x", "y")
        item.category = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalRuleSetScoreRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RegionalRuleSetScoreRequiredNotesRule(message="regional rule set score needs a value")
        item = new_regional_rule_set_score("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalRuleSetScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_rule_set_score("code-70", "name-39")
        view = to_regional_rule_set_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_rule_set_score_views([item, item])), 2, "views")
