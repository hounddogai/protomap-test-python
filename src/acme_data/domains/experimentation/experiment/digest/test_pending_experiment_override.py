"""Tests of pending experiment override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.digest.pending_experiment_override import (
    PendingExperimentOverrideStatus,
    default_pending_experiment_override_engine,
    new_memory_pending_experiment_override_store,
    new_pending_experiment_override,
    to_pending_experiment_override_view,
    to_pending_experiment_override_views,
)


class PendingExperimentOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_experiment_override("code-569", "label-391")
        self.assertEqual(item.status, PendingExperimentOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_pending_experiment_override("code-569", "label-391")
        try:
            item.move_to(PendingExperimentOverrideStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExperimentOverrideStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_experiment_override("code-569", "label-391")
        item.status = PendingExperimentOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingExperimentOverrideStatus.CREATED)


class MemoryPendingExperimentOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_experiment_override_store()
        item = new_pending_experiment_override("code-569", "label-391")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingExperimentOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_experiment_override_engine()
        item = new_pending_experiment_override("code-569", "label-391")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingExperimentOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_experiment_override("code-569", "label-391")
        view = to_pending_experiment_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_experiment_override_views([item, item])), 2, "views")
