"""Tests of manual training run profile."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.override_item.manual_training_run_profile import (
    ManualTrainingRunProfileStatus,
    default_manual_training_run_profile_engine,
    new_manual_training_run_profile,
    new_memory_manual_training_run_profile_store,
)
from acme_data.kit.flags import new_registry


class ManualTrainingRunProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_training_run_profile("code-198", "name-288")
        self.assertEqual(item.status, ManualTrainingRunProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_training_run_profile("code-198", "name-288")
        try:
            item.move_to(ManualTrainingRunProfileStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTrainingRunProfileStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_training_run_profile("code-198", "name-288")
        item.status = ManualTrainingRunProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualTrainingRunProfileStatus.PROPOSED)


class MemoryManualTrainingRunProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_training_run_profile_store()
        item = new_manual_training_run_profile("code-198", "name-288")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualTrainingRunProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_training_run_profile_engine(new_registry())
        item = new_manual_training_run_profile("code-198", "name-288")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
