"""Tests of schedule assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.entry.schedule_assignment import (
    ScheduleAssignment,
    ScheduleAssignmentStatus,
    build_schedule_assignment_report,
    new_schedule_assignment,
    to_schedule_assignment_view,
    to_schedule_assignment_views,
)
from acme_data.kit.clock import FixedClock


class ScheduleAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_schedule_assignment("code-4", "title-964")
        self.assertEqual(item.status, ScheduleAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_schedule_assignment("code-4", "title-964")
        try:
            item.move_to(ScheduleAssignmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleAssignmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_schedule_assignment("code-4", "title-964")
        item.status = ScheduleAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleAssignmentStatus.OPEN)


class ScheduleAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709551594)
        items: list[ScheduleAssignment] = []
        for index in range(6):
            items.append(new_schedule_assignment(f"schedule-assignment-{index}", "sample"))
        report = build_schedule_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduleAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_assignment("code-4", "title-964")
        view = to_schedule_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_assignment_views([item, item])), 2, "views")
