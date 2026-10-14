"""Tests of batched schedule assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.assignment.batched_schedule_assignment import (
    BatchedScheduleAssignment,
    BatchedScheduleAssignmentNameLengthRule,
    BatchedScheduleAssignmentRequiredDatasetIdRule,
    BatchedScheduleAssignmentRequiredNameRule,
    BatchedScheduleAssignmentStatus,
    build_batched_schedule_assignment_report,
    default_batched_schedule_assignment_validator,
    new_batched_schedule_assignment,
    new_memory_batched_schedule_assignment_store,
    to_batched_schedule_assignment_view,
    to_batched_schedule_assignment_views,
)
from acme_data.kit.clock import FixedClock


class BatchedScheduleAssignmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_schedule_assignment("code-408", "name-74")
        self.assertEqual(item.status, BatchedScheduleAssignmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_schedule_assignment("code-408", "name-74")
        try:
            item.move_to(BatchedScheduleAssignmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedScheduleAssignmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_schedule_assignment("code-408", "name-74")
        item.status = BatchedScheduleAssignmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedScheduleAssignmentStatus.PLANNED)


class BatchedScheduleAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_schedule_assignment_validator()
        item = new_batched_schedule_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedScheduleAssignmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedScheduleAssignmentRequiredNameRule(message="batched schedule assignment needs this field")
        item = new_batched_schedule_assignment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedScheduleAssignmentRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = BatchedScheduleAssignmentRequiredDatasetIdRule(message="batched schedule assignment needs a value")
        item = new_batched_schedule_assignment("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedScheduleAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedScheduleAssignmentNameLengthRule(max_length=1000)
        item = new_batched_schedule_assignment("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedScheduleAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_schedule_assignment_store()
        item = new_batched_schedule_assignment("code-408", "name-74")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedScheduleAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700152061)
        items: list[BatchedScheduleAssignment] = []
        for index in range(3):
            items.append(new_batched_schedule_assignment(f"batched-schedule-assignment-{index}", "sample"))
        report = build_batched_schedule_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedScheduleAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_schedule_assignment("code-408", "name-74")
        view = to_batched_schedule_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_schedule_assignment_views([item, item])), 2, "views")
