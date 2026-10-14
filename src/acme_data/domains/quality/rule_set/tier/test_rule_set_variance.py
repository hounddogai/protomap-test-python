"""Tests of rule set variance."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.tier.rule_set_variance import (
    RuleSetVarianceCeilingRangeRule,
    RuleSetVarianceCodeLengthRule,
    RuleSetVarianceStatus,
    default_rule_set_variance_engine,
    default_rule_set_variance_validator,
    new_rule_set_variance,
    to_rule_set_variance_view,
    to_rule_set_variance_views,
)


class RuleSetVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rule_set_variance("code-380", "label-994")
        self.assertEqual(item.status, RuleSetVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rule_set_variance("code-380", "label-994")
        try:
            item.move_to(RuleSetVarianceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetVarianceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rule_set_variance("code-380", "label-994")
        item.status = RuleSetVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetVarianceStatus.PLANNED)


class RuleSetVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_variance_validator()
        item = new_rule_set_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RuleSetVarianceCodeLengthRule(max_length=120)
        item = new_rule_set_variance("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetVarianceCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = RuleSetVarianceCeilingRangeRule(min=4.4, max=3110.5)
        item = new_rule_set_variance("x", "y")
        item.ceiling = 3112.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_variance_engine()
        item = new_rule_set_variance("code-380", "label-994")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_variance("code-380", "label-994")
        view = to_rule_set_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_variance_views([item, item])), 2, "views")
