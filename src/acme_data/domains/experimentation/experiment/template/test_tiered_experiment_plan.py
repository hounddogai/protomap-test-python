"""Tests of tiered experiment plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.template.tiered_experiment_plan import (
    TieredExperimentPlanStatus,
    default_tiered_experiment_plan_engine,
    new_memory_tiered_experiment_plan_store,
    new_tiered_experiment_plan,
    to_tiered_experiment_plan_view,
    to_tiered_experiment_plan_views,
)


class TieredExperimentPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_experiment_plan("code-698", "name-951")
        self.assertEqual(item.status, TieredExperimentPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_experiment_plan("code-698", "name-951")
        try:
            item.move_to(TieredExperimentPlanStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExperimentPlanStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_experiment_plan("code-698", "name-951")
        item.status = TieredExperimentPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredExperimentPlanStatus.OPEN)


class MemoryTieredExperimentPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_experiment_plan_store()
        item = new_tiered_experiment_plan("code-698", "name-951")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredExperimentPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_experiment_plan_engine()
        item = new_tiered_experiment_plan("code-698", "name-951")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredExperimentPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_experiment_plan("code-698", "name-951")
        view = to_tiered_experiment_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_experiment_plan_views([item, item])), 2, "views")
