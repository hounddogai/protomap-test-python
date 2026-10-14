"""Tests of regional cell run adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.review.regional_cell_run_adjustment import (
    RegionalCellRunAdjustmentStatus,
    new_memory_regional_cell_run_adjustment_store,
    new_regional_cell_run_adjustment,
    to_regional_cell_run_adjustment_view,
    to_regional_cell_run_adjustment_views,
)


class RegionalCellRunAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_cell_run_adjustment("code-610", "title-28")
        self.assertEqual(item.status, RegionalCellRunAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_regional_cell_run_adjustment("code-610", "title-28")
        try:
            item.move_to(RegionalCellRunAdjustmentStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCellRunAdjustmentStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_cell_run_adjustment("code-610", "title-28")
        item.status = RegionalCellRunAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCellRunAdjustmentStatus.NEW)


class MemoryRegionalCellRunAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cell_run_adjustment_store()
        item = new_regional_cell_run_adjustment("code-610", "title-28")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCellRunAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_cell_run_adjustment("code-610", "title-28")
        view = to_regional_cell_run_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_cell_run_adjustment_views([item, item])), 2, "views")
