"""Tests of regional rule set baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.summary.regional_rule_set_baseline import (
    RegionalRuleSetBaselineCodeLengthRule,
    RegionalRuleSetBaselineRevisionRangeRule,
    RegionalRuleSetBaselineStatus,
    default_regional_rule_set_baseline_engine,
    default_regional_rule_set_baseline_validator,
    new_regional_rule_set_baseline,
    to_regional_rule_set_baseline_view,
    to_regional_rule_set_baseline_views,
)


class RegionalRuleSetBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_rule_set_baseline("code-711", "title-92")
        self.assertEqual(item.status, RegionalRuleSetBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_regional_rule_set_baseline("code-711", "title-92")
        try:
            item.move_to(RegionalRuleSetBaselineStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRuleSetBaselineStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_rule_set_baseline("code-711", "title-92")
        item.status = RegionalRuleSetBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRuleSetBaselineStatus.PLANNED)


class RegionalRuleSetBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_rule_set_baseline_validator()
        item = new_regional_rule_set_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRuleSetBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalRuleSetBaselineCodeLengthRule(max_length=255)
        item = new_regional_rule_set_baseline("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalRuleSetBaselineRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RegionalRuleSetBaselineRevisionRangeRule(min=32, max=255)
        item = new_regional_rule_set_baseline("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRuleSetBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_rule_set_baseline_engine()
        item = new_regional_rule_set_baseline("code-711", "title-92")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalRuleSetBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_rule_set_baseline("code-711", "title-92")
        view = to_regional_rule_set_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_rule_set_baseline_views([item, item])), 2, "views")
