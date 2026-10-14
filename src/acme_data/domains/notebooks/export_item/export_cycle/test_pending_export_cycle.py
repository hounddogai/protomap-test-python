"""Tests of pending export cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_cycle.pending_export_cycle import (
    PendingExportCycleStatus,
    new_pending_export_cycle,
    to_pending_export_cycle_view,
    to_pending_export_cycle_views,
)


class PendingExportCycleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_export_cycle("code-912", "title-244")
        self.assertEqual(item.status, PendingExportCycleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_pending_export_cycle("code-912", "title-244")
        try:
            item.move_to(PendingExportCycleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExportCycleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_export_cycle("code-912", "title-244")
        item.status = PendingExportCycleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingExportCycleStatus.OPEN)


class PendingExportCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_export_cycle("code-912", "title-244")
        view = to_pending_export_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_export_cycle_views([item, item])), 2, "views")
