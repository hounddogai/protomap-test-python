"""Tests of cell run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.summary.cell_run_summary import (
    CellRunSummaryStatus,
    default_cell_run_summary_engine,
    new_cell_run_summary,
    new_memory_cell_run_summary_store,
)


class CellRunSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cell_run_summary("code-772", "title-496")
        self.assertEqual(item.status, CellRunSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_cell_run_summary("code-772", "title-496")
        try:
            item.move_to(CellRunSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cell_run_summary("code-772", "title-496")
        item.status = CellRunSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CellRunSummaryStatus.OPEN)


class MemoryCellRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_summary_store()
        item = new_cell_run_summary("code-772", "title-496")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_summary_engine()
        item = new_cell_run_summary("code-772", "title-496")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
