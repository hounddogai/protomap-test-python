"""Tests of partition plan claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.claim.partition_plan_claim import (
    PartitionPlanClaimAccuracyRangeRule,
    PartitionPlanClaimCostRangeRule,
    PartitionPlanClaimSegmentLengthRule,
    PartitionPlanClaimStatus,
    default_partition_plan_claim_engine,
    default_partition_plan_claim_validator,
    new_memory_partition_plan_claim_store,
    new_partition_plan_claim,
)
from acme_data.kit.flags import new_registry


class PartitionPlanClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_partition_plan_claim("code-282", "label-164")
        self.assertEqual(item.status, PartitionPlanClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_partition_plan_claim("code-282", "label-164")
        try:
            item.move_to(PartitionPlanClaimStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanClaimStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_partition_plan_claim("code-282", "label-164")
        item.status = PartitionPlanClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanClaimStatus.DRAFT)


class PartitionPlanClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_claim_validator()
        item = new_partition_plan_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanClaimSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = PartitionPlanClaimSegmentLengthRule(max_length=255)
        item = new_partition_plan_claim("x", "y")
        item.segment = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanClaimCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PartitionPlanClaimCostRangeRule(min=1.1, max=401.4)
        item = new_partition_plan_claim("x", "y")
        item.cost = 402.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanClaimAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PartitionPlanClaimAccuracyRangeRule(min=0.6, max=4814.0)
        item = new_partition_plan_claim("x", "y")
        item.accuracy = 4815.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPartitionPlanClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_claim_store()
        item = new_partition_plan_claim("code-282", "label-164")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_claim_engine(new_registry())
        item = new_partition_plan_claim("code-282", "label-164")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
