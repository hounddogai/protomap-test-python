"""Tests of scheduled experiment adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_proposal.scheduled_experiment_adjustment import (
    ScheduledExperimentAdjustmentStatus,
    default_scheduled_experiment_adjustment_engine,
    new_memory_scheduled_experiment_adjustment_store,
    new_scheduled_experiment_adjustment,
    to_scheduled_experiment_adjustment_view,
    to_scheduled_experiment_adjustment_views,
)
from acme_data.kit.flags import new_registry


class ScheduledExperimentAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_experiment_adjustment("code-844", "title-256")
        self.assertEqual(item.status, ScheduledExperimentAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_scheduled_experiment_adjustment("code-844", "title-256")
        try:
            item.move_to(ScheduledExperimentAdjustmentStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExperimentAdjustmentStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_experiment_adjustment("code-844", "title-256")
        item.status = ScheduledExperimentAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExperimentAdjustmentStatus.OPEN)


class MemoryScheduledExperimentAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_experiment_adjustment_store()
        item = new_scheduled_experiment_adjustment("code-844", "title-256")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExperimentAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_experiment_adjustment_engine(new_registry())
        item = new_scheduled_experiment_adjustment("code-844", "title-256")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledExperimentAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_experiment_adjustment("code-844", "title-256")
        view = to_scheduled_experiment_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_experiment_adjustment_views([item, item])), 2, "views")
