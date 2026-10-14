"""Tests of fallback experiment schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_proposal.fallback_experiment_schedule import (
    FallbackExperimentScheduleStatus,
    default_fallback_experiment_schedule_engine,
    new_fallback_experiment_schedule,
    new_memory_fallback_experiment_schedule_store,
)


class FallbackExperimentScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_experiment_schedule("code-396", "title-599")
        self.assertEqual(item.status, FallbackExperimentScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_experiment_schedule("code-396", "title-599")
        try:
            item.move_to(FallbackExperimentScheduleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExperimentScheduleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_experiment_schedule("code-396", "title-599")
        item.status = FallbackExperimentScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackExperimentScheduleStatus.DRAFT)


class MemoryFallbackExperimentScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_experiment_schedule_store()
        item = new_fallback_experiment_schedule("code-396", "title-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackExperimentScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_experiment_schedule_engine()
        item = new_fallback_experiment_schedule("code-396", "title-599")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
