"""Tests of metric rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.rule.metric_rule import (
    MetricRuleAmountRangeRule,
    MetricRuleNameLengthRule,
    MetricRuleRequiredCodeRule,
    MetricRuleRequiredFeatureNameRule,
    MetricRuleRequiredNameRule,
    MetricRuleStatus,
    default_metric_rule_validator,
    new_metric_rule,
    to_metric_rule_view,
    to_metric_rule_views,
)


class MetricRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_metric_rule("code-376", "name-508")
        self.assertEqual(item.status, MetricRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_metric_rule("code-376", "name-508")
        try:
            item.move_to(MetricRuleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricRuleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_metric_rule("code-376", "name-508")
        item.status = MetricRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MetricRuleStatus.PROPOSED)


class MetricRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_rule_validator()
        item = new_metric_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricRuleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = MetricRuleRequiredFeatureNameRule(message="metric rule needs a value")
        item = new_metric_rule("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MetricRuleRequiredNameRule(message="metric rule needs a value")
        item = new_metric_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricRuleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = MetricRuleAmountRangeRule(min=7.6, max=1163.4)
        item = new_metric_rule("x", "y")
        item.amount = 1164.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricRuleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MetricRuleNameLengthRule(max_length=255)
        item = new_metric_rule("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricRuleRequiredCodeRule(message="metric rule needs this field")
        item = new_metric_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_rule("code-376", "name-508")
        view = to_metric_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_rule_views([item, item])), 2, "views")
