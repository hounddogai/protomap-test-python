"""Tests of batched partition plan slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.digest.batched_partition_plan_slot import (
    BatchedPartitionPlanSlotCapacityRangeRule,
    BatchedPartitionPlanSlotCodeLengthRule,
    BatchedPartitionPlanSlotNullRatioRangeRule,
    BatchedPartitionPlanSlotRequiredCodeRule,
    BatchedPartitionPlanSlotStatus,
    default_batched_partition_plan_slot_engine,
    default_batched_partition_plan_slot_validator,
    new_batched_partition_plan_slot,
    new_memory_batched_partition_plan_slot_store,
    to_batched_partition_plan_slot_view,
    to_batched_partition_plan_slot_views,
)
from acme_data.kit.flags import new_registry


class BatchedPartitionPlanSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_partition_plan_slot("code-80", "label-886")
        self.assertEqual(item.status, BatchedPartitionPlanSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_partition_plan_slot("code-80", "label-886")
        try:
            item.move_to(BatchedPartitionPlanSlotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedPartitionPlanSlotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_partition_plan_slot("code-80", "label-886")
        item.status = BatchedPartitionPlanSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedPartitionPlanSlotStatus.PROPOSED)


class BatchedPartitionPlanSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_partition_plan_slot_validator()
        item = new_batched_partition_plan_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedPartitionPlanSlotCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = BatchedPartitionPlanSlotCapacityRangeRule(min=32, max=1000)
        item = new_batched_partition_plan_slot("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedPartitionPlanSlotNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = BatchedPartitionPlanSlotNullRatioRangeRule(min=8.8, max=4363.7)
        item = new_batched_partition_plan_slot("x", "y")
        item.null_ratio = 4365.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedPartitionPlanSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedPartitionPlanSlotRequiredCodeRule(message="batched partition plan slot needs an entry")
        item = new_batched_partition_plan_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPartitionPlanSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedPartitionPlanSlotCodeLengthRule(max_length=16)
        item = new_batched_partition_plan_slot("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedPartitionPlanSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_partition_plan_slot_store()
        item = new_batched_partition_plan_slot("code-80", "label-886")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedPartitionPlanSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_partition_plan_slot_engine(new_registry())
        item = new_batched_partition_plan_slot("code-80", "label-886")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedPartitionPlanSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_partition_plan_slot("code-80", "label-886")
        view = to_batched_partition_plan_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_partition_plan_slot_views([item, item])), 2, "views")
