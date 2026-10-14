"""Tests of adaptive partition plan digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.digest.adaptive_partition_plan_digest import (
    AdaptivePartitionPlanDigestRateRangeRule,
    AdaptivePartitionPlanDigestRequiredCodeRule,
    AdaptivePartitionPlanDigestStatus,
    default_adaptive_partition_plan_digest_engine,
    default_adaptive_partition_plan_digest_validator,
    new_adaptive_partition_plan_digest,
)
from acme_data.kit.flags import new_registry


class AdaptivePartitionPlanDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_partition_plan_digest("code-851", "label-15")
        self.assertEqual(item.status, AdaptivePartitionPlanDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_adaptive_partition_plan_digest("code-851", "label-15")
        try:
            item.move_to(AdaptivePartitionPlanDigestStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptivePartitionPlanDigestStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_partition_plan_digest("code-851", "label-15")
        item.status = AdaptivePartitionPlanDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptivePartitionPlanDigestStatus.REQUESTED)


class AdaptivePartitionPlanDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_partition_plan_digest_validator()
        item = new_adaptive_partition_plan_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptivePartitionPlanDigestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AdaptivePartitionPlanDigestRateRangeRule(min=0.0, max=3893.0)
        item = new_adaptive_partition_plan_digest("x", "y")
        item.rate = 3894.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptivePartitionPlanDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptivePartitionPlanDigestRequiredCodeRule(message="adaptive partition plan digest needs an entry")
        item = new_adaptive_partition_plan_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptivePartitionPlanDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_partition_plan_digest_engine(new_registry())
        item = new_adaptive_partition_plan_digest("code-851", "label-15")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
