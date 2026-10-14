"""Tests of batched training run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.entry.batched_training_run_entry import (
    BatchedTrainingRunEntryStatus,
    new_batched_training_run_entry,
    new_memory_batched_training_run_entry_store,
)


class BatchedTrainingRunEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_training_run_entry("code-434", "title-953")
        self.assertEqual(item.status, BatchedTrainingRunEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_batched_training_run_entry("code-434", "title-953")
        try:
            item.move_to(BatchedTrainingRunEntryStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedTrainingRunEntryStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_training_run_entry("code-434", "title-953")
        item.status = BatchedTrainingRunEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedTrainingRunEntryStatus.IDLE)


class MemoryBatchedTrainingRunEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_training_run_entry_store()
        item = new_batched_training_run_entry("code-434", "title-953")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
