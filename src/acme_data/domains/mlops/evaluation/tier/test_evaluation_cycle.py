"""Tests of evaluation cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.tier.evaluation_cycle import (
    EvaluationCycleStatus,
    default_evaluation_cycle_engine,
    new_evaluation_cycle,
    new_memory_evaluation_cycle_store,
    to_evaluation_cycle_view,
    to_evaluation_cycle_views,
)
from acme_data.kit.flags import new_registry


class EvaluationCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_evaluation_cycle("code-243", "label-329")
        self.assertEqual(item.status, EvaluationCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_evaluation_cycle("code-243", "label-329")
        try:
            item.move_to(EvaluationCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_evaluation_cycle("code-243", "label-329")
        item.status = EvaluationCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(EvaluationCycleStatus.PROPOSED)


class MemoryEvaluationCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_cycle_store()
        item = new_evaluation_cycle("code-243", "label-329")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_cycle_engine(new_registry())
        item = new_evaluation_cycle("code-243", "label-329")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_cycle("code-243", "label-329")
        view = to_evaluation_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_cycle_views([item, item])), 2, "views")
