"""Tests of batched training run rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.slot.batched_training_run_rule import (
    BatchedTrainingRunRuleStatus,
    new_batched_training_run_rule,
    new_memory_batched_training_run_rule_store,
)


class BatchedTrainingRunRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_training_run_rule("code-557", "label-505")
        self.assertEqual(item.status, BatchedTrainingRunRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_training_run_rule("code-557", "label-505")
        try:
            item.move_to(BatchedTrainingRunRuleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedTrainingRunRuleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_training_run_rule("code-557", "label-505")
        item.status = BatchedTrainingRunRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedTrainingRunRuleStatus.PROPOSED)


class MemoryBatchedTrainingRunRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_training_run_rule_store()
        item = new_batched_training_run_rule("code-557", "label-505")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
