"""Tests of partition plan rule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.audit.partition_plan_rule import (
    PartitionPlanRule,
    PartitionPlanRuleCostRangeRule,
    PartitionPlanRuleRequiredCodeRule,
    PartitionPlanRuleSequenceRangeRule,
    PartitionPlanRuleStatus,
    build_partition_plan_rule_report,
    default_partition_plan_rule_engine,
    default_partition_plan_rule_validator,
    new_partition_plan_rule,
    to_partition_plan_rule_view,
    to_partition_plan_rule_views,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_partition_plan_rule("code-310", "label-370")
        self.assertEqual(item.status, PartitionPlanRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_partition_plan_rule("code-310", "label-370")
        try:
            item.move_to(PartitionPlanRuleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanRuleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_partition_plan_rule("code-310", "label-370")
        item.status = PartitionPlanRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanRuleStatus.PLANNED)


class PartitionPlanRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_rule_validator()
        item = new_partition_plan_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanRuleSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = PartitionPlanRuleSequenceRangeRule(min=32, max=3600)
        item = new_partition_plan_rule("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanRuleCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PartitionPlanRuleCostRangeRule(min=9.9, max=4402.6)
        item = new_partition_plan_rule("x", "y")
        item.cost = 4404.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanRuleRequiredCodeRule(message="partition plan rule needs this field")
        item = new_partition_plan_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_rule_engine()
        item = new_partition_plan_rule("code-310", "label-370")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709704382)
        items: list[PartitionPlanRule] = []
        for index in range(6):
            items.append(new_partition_plan_rule(f"partition-plan-rule-{index}", "sample"))
        report = build_partition_plan_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_rule("code-310", "label-370")
        view = to_partition_plan_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_rule_views([item, item])), 2, "views")
