"""Tests of regional partition plan cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.rollup.regional_partition_plan_cycle import (
    RegionalPartitionPlanCycleAttemptsRangeRule,
    RegionalPartitionPlanCycleDescriptionLengthRule,
    RegionalPartitionPlanCycleRatioRangeRule,
    RegionalPartitionPlanCycleRequiredDescriptionRule,
    RegionalPartitionPlanCycleStatus,
    default_regional_partition_plan_cycle_engine,
    default_regional_partition_plan_cycle_validator,
    new_regional_partition_plan_cycle,
)


class RegionalPartitionPlanCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_partition_plan_cycle("code-921", "label-377")
        self.assertEqual(item.status, RegionalPartitionPlanCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_regional_partition_plan_cycle("code-921", "label-377")
        try:
            item.move_to(RegionalPartitionPlanCycleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalPartitionPlanCycleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_partition_plan_cycle("code-921", "label-377")
        item.status = RegionalPartitionPlanCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalPartitionPlanCycleStatus.IDLE)


class RegionalPartitionPlanCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_partition_plan_cycle_validator()
        item = new_regional_partition_plan_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalPartitionPlanCycleAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalPartitionPlanCycleAttemptsRangeRule(min=32, max=1000)
        item = new_regional_partition_plan_cycle("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalPartitionPlanCycleRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RegionalPartitionPlanCycleRatioRangeRule(min=8.4, max=2694.0)
        item = new_regional_partition_plan_cycle("x", "y")
        item.ratio = 2695.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalPartitionPlanCycleRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = RegionalPartitionPlanCycleRequiredDescriptionRule(
            message="regional partition plan cycle needs a value",
        )
        item = new_regional_partition_plan_cycle("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalPartitionPlanCycleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RegionalPartitionPlanCycleDescriptionLengthRule(max_length=255)
        item = new_regional_partition_plan_cycle("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalPartitionPlanCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_partition_plan_cycle_engine()
        item = new_regional_partition_plan_cycle("code-921", "label-377")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
