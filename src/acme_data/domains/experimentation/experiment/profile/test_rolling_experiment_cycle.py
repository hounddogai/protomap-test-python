"""Tests of rolling experiment cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.profile.rolling_experiment_cycle import (
    RollingExperimentCycleStatus,
    default_rolling_experiment_cycle_engine,
    new_memory_rolling_experiment_cycle_store,
    new_rolling_experiment_cycle,
    to_rolling_experiment_cycle_view,
    to_rolling_experiment_cycle_views,
)
from acme_data.kit.flags import new_registry


class RollingExperimentCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_experiment_cycle("code-303", "name-335")
        self.assertEqual(item.status, RollingExperimentCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rolling_experiment_cycle("code-303", "name-335")
        try:
            item.move_to(RollingExperimentCycleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExperimentCycleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_experiment_cycle("code-303", "name-335")
        item.status = RollingExperimentCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingExperimentCycleStatus.NEW)


class MemoryRollingExperimentCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_experiment_cycle_store()
        item = new_rolling_experiment_cycle("code-303", "name-335")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingExperimentCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_experiment_cycle_engine(new_registry())
        item = new_rolling_experiment_cycle("code-303", "name-335")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingExperimentCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_experiment_cycle("code-303", "name-335")
        view = to_rolling_experiment_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_experiment_cycle_views([item, item])), 2, "views")
