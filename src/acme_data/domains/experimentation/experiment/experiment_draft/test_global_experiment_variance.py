"""Tests of global experiment variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_draft.global_experiment_variance import (
    GlobalExperimentVarianceStatus,
    new_global_experiment_variance,
    new_memory_global_experiment_variance_store,
)


class GlobalExperimentVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_experiment_variance("code-198", "label-978")
        self.assertEqual(item.status, GlobalExperimentVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_experiment_variance("code-198", "label-978")
        try:
            item.move_to(GlobalExperimentVarianceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExperimentVarianceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_experiment_variance("code-198", "label-978")
        item.status = GlobalExperimentVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExperimentVarianceStatus.NEW)


class MemoryGlobalExperimentVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_experiment_variance_store()
        item = new_global_experiment_variance("code-198", "label-978")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
