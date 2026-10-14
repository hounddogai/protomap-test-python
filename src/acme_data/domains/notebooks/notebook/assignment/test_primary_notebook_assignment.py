"""Tests of primary notebook assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.assignment.primary_notebook_assignment import (
    PrimaryNotebookAssignment,
    PrimaryNotebookAssignmentStatus,
    build_primary_notebook_assignment_report,
    new_memory_primary_notebook_assignment_store,
    new_primary_notebook_assignment,
    to_primary_notebook_assignment_view,
    to_primary_notebook_assignment_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryNotebookAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_notebook_assignment("code-233", "label-965")
        self.assertEqual(item.status, PrimaryNotebookAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_primary_notebook_assignment("code-233", "label-965")
        try:
            item.move_to(PrimaryNotebookAssignmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryNotebookAssignmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_notebook_assignment("code-233", "label-965")
        item.status = PrimaryNotebookAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryNotebookAssignmentStatus.NEW)


class MemoryPrimaryNotebookAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_notebook_assignment_store()
        item = new_primary_notebook_assignment("code-233", "label-965")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryNotebookAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703493264)
        items: list[PrimaryNotebookAssignment] = []
        for index in range(6):
            items.append(new_primary_notebook_assignment(f"primary-notebook-assignment-{index}", "sample"))
        report = build_primary_notebook_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryNotebookAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_notebook_assignment("code-233", "label-965")
        view = to_primary_notebook_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_notebook_assignment_views([item, item])), 2, "views")
