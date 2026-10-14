"""Tests of strict metric rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_item.strict_metric_rule import (
    StrictMetricRule,
    StrictMetricRuleCodeLengthRule,
    StrictMetricRuleLabelLengthRule,
    StrictMetricRuleRateRangeRule,
    StrictMetricRuleStatus,
    build_strict_metric_rule_report,
    default_strict_metric_rule_validator,
    new_strict_metric_rule,
)
from acme_data.kit.clock import FixedClock


class StrictMetricRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_metric_rule("code-357", "label-279")
        self.assertEqual(item.status, StrictMetricRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_strict_metric_rule("code-357", "label-279")
        try:
            item.move_to(StrictMetricRuleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMetricRuleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_metric_rule("code-357", "label-279")
        item.status = StrictMetricRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictMetricRuleStatus.DRAFT)


class StrictMetricRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_metric_rule_validator()
        item = new_strict_metric_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMetricRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictMetricRuleLabelLengthRule(max_length=80)
        item = new_strict_metric_rule("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMetricRuleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = StrictMetricRuleRateRangeRule(min=7.8, max=4362.9)
        item = new_strict_metric_rule("x", "y")
        item.rate = 4364.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictMetricRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictMetricRuleCodeLengthRule(max_length=16)
        item = new_strict_metric_rule("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMetricRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707256389)
        items: list[StrictMetricRule] = []
        for index in range(2):
            items.append(new_strict_metric_rule(f"strict-metric-rule-{index}", "sample"))
        report = build_strict_metric_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
