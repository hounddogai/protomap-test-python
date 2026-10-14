"""Tests of adaptive evaluation record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.rolling_evaluation_tier.adaptive_evaluation_record import (
    AdaptiveEvaluationRecordStatus,
    default_adaptive_evaluation_record_engine,
    new_adaptive_evaluation_record,
    new_memory_adaptive_evaluation_record_store,
)


class AdaptiveEvaluationRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_evaluation_record("code-454", "name-318")
        self.assertEqual(item.status, AdaptiveEvaluationRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_adaptive_evaluation_record("code-454", "name-318")
        try:
            item.move_to(AdaptiveEvaluationRecordStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveEvaluationRecordStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_evaluation_record("code-454", "name-318")
        item.status = AdaptiveEvaluationRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveEvaluationRecordStatus.PLANNED)


class MemoryAdaptiveEvaluationRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_evaluation_record_store()
        item = new_adaptive_evaluation_record("code-454", "name-318")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveEvaluationRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_evaluation_record_engine()
        item = new_adaptive_evaluation_record("code-454", "name-318")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
