"""Tests of adaptive experiment preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.notice.adaptive_experiment_preference import (
    AdaptiveExperimentPreferenceStatus,
    default_adaptive_experiment_preference_engine,
    new_adaptive_experiment_preference,
    new_memory_adaptive_experiment_preference_store,
)


class AdaptiveExperimentPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_experiment_preference("code-476", "name-927")
        self.assertEqual(item.status, AdaptiveExperimentPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_adaptive_experiment_preference("code-476", "name-927")
        try:
            item.move_to(AdaptiveExperimentPreferenceStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExperimentPreferenceStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_experiment_preference("code-476", "name-927")
        item.status = AdaptiveExperimentPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExperimentPreferenceStatus.IDLE)


class MemoryAdaptiveExperimentPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_experiment_preference_store()
        item = new_adaptive_experiment_preference("code-476", "name-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExperimentPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_experiment_preference_engine()
        item = new_adaptive_experiment_preference("code-476", "name-927")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
