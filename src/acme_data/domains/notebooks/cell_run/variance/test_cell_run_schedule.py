"""Tests of cell run schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.variance.cell_run_schedule import (
    CellRunScheduleStatus,
    new_cell_run_schedule,
    to_cell_run_schedule_view,
    to_cell_run_schedule_views,
)


class CellRunScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cell_run_schedule("code-592", "label-415")
        self.assertEqual(item.status, CellRunScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_cell_run_schedule("code-592", "label-415")
        try:
            item.move_to(CellRunScheduleStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunScheduleStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cell_run_schedule("code-592", "label-415")
        item.status = CellRunScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CellRunScheduleStatus.DRAFT)


class CellRunScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_schedule("code-592", "label-415")
        view = to_cell_run_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_schedule_views([item, item])), 2, "views")
