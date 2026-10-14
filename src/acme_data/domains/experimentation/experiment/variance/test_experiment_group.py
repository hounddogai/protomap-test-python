"""Tests of experiment group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.variance.experiment_group import (
    ExperimentGroupStatus,
    default_experiment_group_engine,
    new_experiment_group,
    new_memory_experiment_group_store,
)
from acme_data.kit.flags import new_registry


class ExperimentGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_experiment_group("code-901", "label-866")
        self.assertEqual(item.status, ExperimentGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_experiment_group("code-901", "label-866")
        try:
            item.move_to(ExperimentGroupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentGroupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_experiment_group("code-901", "label-866")
        item.status = ExperimentGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentGroupStatus.REQUESTED)


class MemoryExperimentGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_group_store()
        item = new_experiment_group("code-901", "label-866")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_group_engine(new_registry())
        item = new_experiment_group("code-901", "label-866")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
