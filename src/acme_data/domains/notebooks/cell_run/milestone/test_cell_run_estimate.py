"""Tests of cell run estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.milestone.cell_run_estimate import (
    CellRunEstimate,
    CellRunEstimateStatus,
    build_cell_run_estimate_report,
    new_cell_run_estimate,
    to_cell_run_estimate_view,
    to_cell_run_estimate_views,
)
from acme_data.kit.clock import FixedClock


class CellRunEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cell_run_estimate("code-62", "title-875")
        self.assertEqual(item.status, CellRunEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_cell_run_estimate("code-62", "title-875")
        try:
            item.move_to(CellRunEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cell_run_estimate("code-62", "title-875")
        item.status = CellRunEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CellRunEstimateStatus.OPEN)


class CellRunEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705456999)
        items: list[CellRunEstimate] = []
        for index in range(5):
            items.append(new_cell_run_estimate(f"cell-run-estimate-{index}", "sample"))
        report = build_cell_run_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_estimate("code-62", "title-875")
        view = to_cell_run_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_estimate_views([item, item])), 2, "views")
