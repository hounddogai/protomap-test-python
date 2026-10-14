"""Tests of regional evaluation window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_window.regional_evaluation_window import (
    RegionalEvaluationWindowStatus,
    default_regional_evaluation_window_engine,
    new_memory_regional_evaluation_window_store,
    new_regional_evaluation_window,
    to_regional_evaluation_window_view,
    to_regional_evaluation_window_views,
)


class RegionalEvaluationWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_evaluation_window("code-376", "label-466")
        self.assertEqual(item.status, RegionalEvaluationWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_evaluation_window("code-376", "label-466")
        try:
            item.move_to(RegionalEvaluationWindowStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalEvaluationWindowStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_evaluation_window("code-376", "label-466")
        item.status = RegionalEvaluationWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalEvaluationWindowStatus.OPEN)


class MemoryRegionalEvaluationWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_evaluation_window_store()
        item = new_regional_evaluation_window("code-376", "label-466")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalEvaluationWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_evaluation_window_engine()
        item = new_regional_evaluation_window("code-376", "label-466")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalEvaluationWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_evaluation_window("code-376", "label-466")
        view = to_regional_evaluation_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_evaluation_window_views([item, item])), 2, "views")
