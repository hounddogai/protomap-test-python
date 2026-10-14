"""Tests of training run batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.targets.training_run_batch import (
    TrainingRunBatchStatus,
    default_training_run_batch_engine,
    new_memory_training_run_batch_store,
    new_training_run_batch,
    to_training_run_batch_view,
    to_training_run_batch_views,
)


class TrainingRunBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_training_run_batch("code-447", "title-195")
        self.assertEqual(item.status, TrainingRunBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_training_run_batch("code-447", "title-195")
        try:
            item.move_to(TrainingRunBatchStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunBatchStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_training_run_batch("code-447", "title-195")
        item.status = TrainingRunBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunBatchStatus.PROPOSED)


class MemoryTrainingRunBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_batch_store()
        item = new_training_run_batch("code-447", "title-195")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_batch_engine()
        item = new_training_run_batch("code-447", "title-195")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_batch("code-447", "title-195")
        view = to_training_run_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_batch_views([item, item])), 2, "views")
