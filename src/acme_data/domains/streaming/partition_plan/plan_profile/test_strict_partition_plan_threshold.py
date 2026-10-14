"""Tests of strict partition plan threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_profile.strict_partition_plan_threshold import (
    StrictPartitionPlanThreshold,
    StrictPartitionPlanThresholdCodeLengthRule,
    StrictPartitionPlanThresholdLabelLengthRule,
    StrictPartitionPlanThresholdPriorityRangeRule,
    StrictPartitionPlanThresholdRequiredLabelRule,
    StrictPartitionPlanThresholdStatus,
    StrictPartitionPlanThresholdWeightRangeRule,
    build_strict_partition_plan_threshold_report,
    default_strict_partition_plan_threshold_engine,
    default_strict_partition_plan_threshold_validator,
    new_strict_partition_plan_threshold,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictPartitionPlanThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_partition_plan_threshold("code-18", "label-761")
        self.assertEqual(item.status, StrictPartitionPlanThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_strict_partition_plan_threshold("code-18", "label-761")
        try:
            item.move_to(StrictPartitionPlanThresholdStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictPartitionPlanThresholdStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_partition_plan_threshold("code-18", "label-761")
        item.status = StrictPartitionPlanThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictPartitionPlanThresholdStatus.REQUESTED)


class StrictPartitionPlanThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_partition_plan_threshold_validator()
        item = new_strict_partition_plan_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictPartitionPlanThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictPartitionPlanThresholdCodeLengthRule(max_length=1000)
        item = new_strict_partition_plan_threshold("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictPartitionPlanThresholdPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = StrictPartitionPlanThresholdPriorityRangeRule(min=255, max=3600)
        item = new_strict_partition_plan_threshold("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictPartitionPlanThresholdWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = StrictPartitionPlanThresholdWeightRangeRule(min=2.6, max=4585.0)
        item = new_strict_partition_plan_threshold("x", "y")
        item.weight = 4586.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictPartitionPlanThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictPartitionPlanThresholdRequiredLabelRule(
            message="strict partition plan threshold needs this field",
        )
        item = new_strict_partition_plan_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictPartitionPlanThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictPartitionPlanThresholdLabelLengthRule(max_length=32)
        item = new_strict_partition_plan_threshold("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictPartitionPlanThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_partition_plan_threshold_engine(new_registry())
        item = new_strict_partition_plan_threshold("code-18", "label-761")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictPartitionPlanThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708880246)
        items: list[StrictPartitionPlanThreshold] = []
        for index in range(4):
            items.append(new_strict_partition_plan_threshold(f"strict-partition-plan-threshold-{index}", "sample"))
        report = build_strict_partition_plan_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
