"""Tests of legacy experiment metric."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.override_item.legacy_experiment_metric import (
    LegacyExperimentMetricStatus,
    default_legacy_experiment_metric_engine,
    new_legacy_experiment_metric,
    new_memory_legacy_experiment_metric_store,
    to_legacy_experiment_metric_view,
    to_legacy_experiment_metric_views,
)


class LegacyExperimentMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_experiment_metric("code-635", "name-480")
        self.assertEqual(item.status, LegacyExperimentMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_legacy_experiment_metric("code-635", "name-480")
        try:
            item.move_to(LegacyExperimentMetricStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExperimentMetricStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_experiment_metric("code-635", "name-480")
        item.status = LegacyExperimentMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExperimentMetricStatus.CREATED)


class MemoryLegacyExperimentMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_experiment_metric_store()
        item = new_legacy_experiment_metric("code-635", "name-480")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyExperimentMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_experiment_metric_engine()
        item = new_legacy_experiment_metric("code-635", "name-480")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyExperimentMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_experiment_metric("code-635", "name-480")
        view = to_legacy_experiment_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_experiment_metric_views([item, item])), 2, "views")
