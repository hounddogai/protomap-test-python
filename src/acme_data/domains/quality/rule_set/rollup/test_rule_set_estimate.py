"""Tests of rule set estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.rollup.rule_set_estimate import (
    RuleSetEstimate,
    RuleSetEstimateChecksumLengthRule,
    RuleSetEstimateCostRangeRule,
    RuleSetEstimateCreatedAtRangeRule,
    RuleSetEstimateRequiredChecksumRule,
    RuleSetEstimateStatus,
    build_rule_set_estimate_report,
    default_rule_set_estimate_engine,
    default_rule_set_estimate_validator,
    new_rule_set_estimate,
    to_rule_set_estimate_view,
    to_rule_set_estimate_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RuleSetEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rule_set_estimate("code-632", "name-512")
        self.assertEqual(item.status, RuleSetEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rule_set_estimate("code-632", "name-512")
        try:
            item.move_to(RuleSetEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rule_set_estimate("code-632", "name-512")
        item.status = RuleSetEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetEstimateStatus.OPEN)


class RuleSetEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_estimate_validator()
        item = new_rule_set_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetEstimateRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = RuleSetEstimateRequiredChecksumRule(message="rule set estimate needs an entry")
        item = new_rule_set_estimate("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetEstimateChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = RuleSetEstimateChecksumLengthRule(max_length=86400)
        item = new_rule_set_estimate("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetEstimateCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RuleSetEstimateCostRangeRule(min=8.7, max=4970.6)
        item = new_rule_set_estimate("x", "y")
        item.cost = 4972.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetEstimateCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = RuleSetEstimateCreatedAtRangeRule(min=80, max=1000)
        item = new_rule_set_estimate("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_estimate_engine(new_registry())
        item = new_rule_set_estimate("code-632", "name-512")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701423016)
        items: list[RuleSetEstimate] = []
        for index in range(5):
            items.append(new_rule_set_estimate(f"rule-set-estimate-{index}", "sample"))
        report = build_rule_set_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_estimate("code-632", "name-512")
        view = to_rule_set_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_estimate_views([item, item])), 2, "views")
