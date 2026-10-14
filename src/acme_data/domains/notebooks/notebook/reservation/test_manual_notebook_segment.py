"""Tests of manual notebook segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.reservation.manual_notebook_segment import (
    ManualNotebookSegmentStatus,
    new_manual_notebook_segment,
    new_memory_manual_notebook_segment_store,
    to_manual_notebook_segment_view,
    to_manual_notebook_segment_views,
)


class ManualNotebookSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_notebook_segment("code-805", "name-802")
        self.assertEqual(item.status, ManualNotebookSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_notebook_segment("code-805", "name-802")
        try:
            item.move_to(ManualNotebookSegmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualNotebookSegmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_notebook_segment("code-805", "name-802")
        item.status = ManualNotebookSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualNotebookSegmentStatus.DRAFT)


class MemoryManualNotebookSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_notebook_segment_store()
        item = new_manual_notebook_segment("code-805", "name-802")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualNotebookSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_notebook_segment("code-805", "name-802")
        view = to_manual_notebook_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_notebook_segment_views([item, item])), 2, "views")
