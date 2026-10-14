"""Tests of evaluation batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.baseline.evaluation_batch import (
    EvaluationBatchStatus,
    default_evaluation_batch_engine,
    new_evaluation_batch,
    new_memory_evaluation_batch_store,
)
from acme_data.kit.flags import new_registry


class EvaluationBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_evaluation_batch("code-225", "label-284")
        self.assertEqual(item.status, EvaluationBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_evaluation_batch("code-225", "label-284")
        try:
            item.move_to(EvaluationBatchStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationBatchStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_evaluation_batch("code-225", "label-284")
        item.status = EvaluationBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationBatchStatus.CREATED)


class MemoryEvaluationBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_batch_store()
        item = new_evaluation_batch("code-225", "label-284")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_batch_engine(new_registry())
        item = new_evaluation_batch("code-225", "label-284")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
