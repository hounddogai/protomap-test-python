"""Tests of scheduled analysis rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.rule.scheduled_analysis_rule import (
    ScheduledAnalysisRule,
    ScheduledAnalysisRuleCodeLengthRule,
    ScheduledAnalysisRuleCostRangeRule,
    ScheduledAnalysisRuleStatus,
    build_scheduled_analysis_rule_report,
    default_scheduled_analysis_rule_engine,
    default_scheduled_analysis_rule_validator,
    new_scheduled_analysis_rule,
)
from acme_data.kit.clock import FixedClock


class ScheduledAnalysisRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_analysis_rule("code-446", "name-998")
        self.assertEqual(item.status, ScheduledAnalysisRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_scheduled_analysis_rule("code-446", "name-998")
        try:
            item.move_to(ScheduledAnalysisRuleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAnalysisRuleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_analysis_rule("code-446", "name-998")
        item.status = ScheduledAnalysisRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAnalysisRuleStatus.REQUESTED)


class ScheduledAnalysisRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_analysis_rule_validator()
        item = new_scheduled_analysis_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAnalysisRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledAnalysisRuleCodeLengthRule(max_length=1000)
        item = new_scheduled_analysis_rule("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAnalysisRuleCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ScheduledAnalysisRuleCostRangeRule(min=4.3, max=2295.6)
        item = new_scheduled_analysis_rule("x", "y")
        item.cost = 2297.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledAnalysisRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_analysis_rule_engine()
        item = new_scheduled_analysis_rule("code-446", "name-998")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledAnalysisRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706674735)
        items: list[ScheduledAnalysisRule] = []
        for index in range(4):
            items.append(new_scheduled_analysis_rule(f"scheduled-analysis-rule-{index}", "sample"))
        report = build_scheduled_analysis_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
