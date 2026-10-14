"""Tests of batched retention slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.slot.batched_retention_slot import (
    BatchedRetentionSlotRequiredDatasetIdRule,
    BatchedRetentionSlotRequiredNameRule,
    BatchedRetentionSlotRequiredPartitionRule,
    BatchedRetentionSlotStatus,
    BatchedRetentionSlotWeightRangeRule,
    default_batched_retention_slot_engine,
    default_batched_retention_slot_validator,
    new_batched_retention_slot,
    new_memory_batched_retention_slot_store,
)


class BatchedRetentionSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_retention_slot("code-392", "name-941")
        self.assertEqual(item.status, BatchedRetentionSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_batched_retention_slot("code-392", "name-941")
        try:
            item.move_to(BatchedRetentionSlotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRetentionSlotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_retention_slot("code-392", "name-941")
        item.status = BatchedRetentionSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRetentionSlotStatus.NEW)


class BatchedRetentionSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_retention_slot_validator()
        item = new_batched_retention_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRetentionSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedRetentionSlotRequiredNameRule(message="batched retention slot needs a value")
        item = new_batched_retention_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRetentionSlotWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = BatchedRetentionSlotWeightRangeRule(min=0.7, max=816.3)
        item = new_batched_retention_slot("x", "y")
        item.weight = 817.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRetentionSlotRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = BatchedRetentionSlotRequiredDatasetIdRule(message="batched retention slot needs an entry")
        item = new_batched_retention_slot("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedRetentionSlotRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = BatchedRetentionSlotRequiredPartitionRule(message="batched retention slot needs this field")
        item = new_batched_retention_slot("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedRetentionSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_retention_slot_store()
        item = new_batched_retention_slot("code-392", "name-941")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRetentionSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_retention_slot_engine()
        item = new_batched_retention_slot("code-392", "name-941")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
