"""Tests of strict cursor assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.exception.strict_cursor_assignment import (
    StrictCursorAssignmentStatus,
    new_memory_strict_cursor_assignment_store,
    new_strict_cursor_assignment,
    to_strict_cursor_assignment_view,
    to_strict_cursor_assignment_views,
)


class StrictCursorAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_cursor_assignment("code-218", "label-836")
        self.assertEqual(item.status, StrictCursorAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_cursor_assignment("code-218", "label-836")
        try:
            item.move_to(StrictCursorAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCursorAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_cursor_assignment("code-218", "label-836")
        item.status = StrictCursorAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictCursorAssignmentStatus.NEW)


class MemoryStrictCursorAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_cursor_assignment_store()
        item = new_strict_cursor_assignment("code-218", "label-836")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCursorAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_cursor_assignment("code-218", "label-836")
        view = to_strict_cursor_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_cursor_assignment_views([item, item])), 2, "views")
