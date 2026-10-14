"""Tests of training run window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.batch.training_run_window import (
    TrainingRunWindowStatus,
    new_memory_training_run_window_store,
    new_training_run_window,
    to_training_run_window_view,
    to_training_run_window_views,
)


class TrainingRunWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_training_run_window("code-267", "name-531")
        self.assertEqual(item.status, TrainingRunWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_training_run_window("code-267", "name-531")
        try:
            item.move_to(TrainingRunWindowStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunWindowStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_training_run_window("code-267", "name-531")
        item.status = TrainingRunWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunWindowStatus.OPEN)


class MemoryTrainingRunWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_window_store()
        item = new_training_run_window("code-267", "name-531")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_window("code-267", "name-531")
        view = to_training_run_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_window_views([item, item])), 2, "views")
