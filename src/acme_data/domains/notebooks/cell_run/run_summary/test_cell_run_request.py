"""Tests of cell run request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_summary.cell_run_request import (
    CellRunRequestStatus,
    default_cell_run_request_engine,
    new_cell_run_request,
    new_memory_cell_run_request_store,
    to_cell_run_request_view,
    to_cell_run_request_views,
)
from acme_data.kit.flags import new_registry


class CellRunRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cell_run_request("code-140", "title-706")
        self.assertEqual(item.status, CellRunRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cell_run_request("code-140", "title-706")
        try:
            item.move_to(CellRunRequestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunRequestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cell_run_request("code-140", "title-706")
        item.status = CellRunRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CellRunRequestStatus.NEW)


class MemoryCellRunRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_request_store()
        item = new_cell_run_request("code-140", "title-706")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_request_engine(new_registry())
        item = new_cell_run_request("code-140", "title-706")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_request("code-140", "title-706")
        view = to_cell_run_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_request_views([item, item])), 2, "views")
