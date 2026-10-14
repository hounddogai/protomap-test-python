"""Tests of training run score."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_rule.training_run_score import (
    TrainingRunScoreStatus,
    new_memory_training_run_score_store,
    new_training_run_score,
)


class TrainingRunScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_training_run_score("code-875", "name-213")
        self.assertEqual(item.status, TrainingRunScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_training_run_score("code-875", "name-213")
        try:
            item.move_to(TrainingRunScoreStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunScoreStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_training_run_score("code-875", "name-213")
        item.status = TrainingRunScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunScoreStatus.IDLE)


class MemoryTrainingRunScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_score_store()
        item = new_training_run_score("code-875", "name-213")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
