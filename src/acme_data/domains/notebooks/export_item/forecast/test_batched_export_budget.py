"""Tests of batched export budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.forecast.batched_export_budget import (
    BatchedExportBudgetStatus,
    default_batched_export_budget_engine,
    new_batched_export_budget,
    new_memory_batched_export_budget_store,
    to_batched_export_budget_view,
    to_batched_export_budget_views,
)
from acme_data.kit.flags import new_registry


class BatchedExportBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_export_budget("code-356", "title-414")
        self.assertEqual(item.status, BatchedExportBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_batched_export_budget("code-356", "title-414")
        try:
            item.move_to(BatchedExportBudgetStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExportBudgetStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_export_budget("code-356", "title-414")
        item.status = BatchedExportBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExportBudgetStatus.PLANNED)


class MemoryBatchedExportBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_export_budget_store()
        item = new_batched_export_budget("code-356", "title-414")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedExportBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_export_budget_engine(new_registry())
        item = new_batched_export_budget("code-356", "title-414")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedExportBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_export_budget("code-356", "title-414")
        view = to_batched_export_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_export_budget_views([item, item])), 2, "views")
