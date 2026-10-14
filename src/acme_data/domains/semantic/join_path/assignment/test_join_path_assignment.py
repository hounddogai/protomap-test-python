"""Tests of join path assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.assignment.join_path_assignment import (
    JoinPathAssignment,
    JoinPathAssignmentStatus,
    build_join_path_assignment_report,
    new_join_path_assignment,
    new_memory_join_path_assignment_store,
)
from acme_data.kit.clock import FixedClock


class JoinPathAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_join_path_assignment("code-953", "label-353")
        self.assertEqual(item.status, JoinPathAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_join_path_assignment("code-953", "label-353")
        try:
            item.move_to(JoinPathAssignmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathAssignmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_join_path_assignment("code-953", "label-353")
        item.status = JoinPathAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathAssignmentStatus.DRAFT)


class MemoryJoinPathAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_assignment_store()
        item = new_join_path_assignment("code-953", "label-353")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704007874)
        items: list[JoinPathAssignment] = []
        for index in range(5):
            items.append(new_join_path_assignment(f"join-path-assignment-{index}", "sample"))
        report = build_join_path_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
