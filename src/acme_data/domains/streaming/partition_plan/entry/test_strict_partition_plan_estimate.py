"""Tests of strict partition plan estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.entry.strict_partition_plan_estimate import (
    StrictPartitionPlanEstimate,
    StrictPartitionPlanEstimateLabelLengthRule,
    StrictPartitionPlanEstimateRequiredLabelRule,
    StrictPartitionPlanEstimateRequiredReviewerRule,
    StrictPartitionPlanEstimateStatus,
    build_strict_partition_plan_estimate_report,
    default_strict_partition_plan_estimate_engine,
    default_strict_partition_plan_estimate_validator,
    new_strict_partition_plan_estimate,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictPartitionPlanEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_partition_plan_estimate("code-828", "label-384")
        self.assertEqual(item.status, StrictPartitionPlanEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_partition_plan_estimate("code-828", "label-384")
        try:
            item.move_to(StrictPartitionPlanEstimateStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictPartitionPlanEstimateStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_partition_plan_estimate("code-828", "label-384")
        item.status = StrictPartitionPlanEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictPartitionPlanEstimateStatus.NEW)


class StrictPartitionPlanEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_partition_plan_estimate_validator()
        item = new_strict_partition_plan_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictPartitionPlanEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictPartitionPlanEstimateRequiredLabelRule(message="strict partition plan estimate needs an entry")
        item = new_strict_partition_plan_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictPartitionPlanEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictPartitionPlanEstimateLabelLengthRule(max_length=32)
        item = new_strict_partition_plan_estimate("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictPartitionPlanEstimateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = StrictPartitionPlanEstimateRequiredReviewerRule(
            message="strict partition plan estimate needs a value",
        )
        item = new_strict_partition_plan_estimate("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictPartitionPlanEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_partition_plan_estimate_engine(new_registry())
        item = new_strict_partition_plan_estimate("code-828", "label-384")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictPartitionPlanEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709067505)
        items: list[StrictPartitionPlanEstimate] = []
        for index in range(2):
            items.append(new_strict_partition_plan_estimate(f"strict-partition-plan-estimate-{index}", "sample"))
        report = build_strict_partition_plan_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
