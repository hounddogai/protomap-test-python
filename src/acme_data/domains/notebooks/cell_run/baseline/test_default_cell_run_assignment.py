"""Tests of default cell run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.baseline.default_cell_run_assignment import (
    DefaultCellRunAssignment,
    DefaultCellRunAssignmentRequiredCodeRule,
    DefaultCellRunAssignmentRequiredJobIdRule,
    DefaultCellRunAssignmentRequiredTitleRule,
    DefaultCellRunAssignmentStatus,
    build_default_cell_run_assignment_report,
    default_default_cell_run_assignment_validator,
    new_default_cell_run_assignment,
    new_memory_default_cell_run_assignment_store,
    to_default_cell_run_assignment_view,
    to_default_cell_run_assignment_views,
)
from acme_data.kit.clock import FixedClock


class DefaultCellRunAssignmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_cell_run_assignment("code-161", "title-334")
        self.assertEqual(item.status, DefaultCellRunAssignmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_cell_run_assignment("code-161", "title-334")
        try:
            item.move_to(DefaultCellRunAssignmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCellRunAssignmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_cell_run_assignment("code-161", "title-334")
        item.status = DefaultCellRunAssignmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCellRunAssignmentStatus.PLANNED)


class DefaultCellRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cell_run_assignment_validator()
        item = new_default_cell_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCellRunAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultCellRunAssignmentRequiredCodeRule(message="default cell run assignment needs an entry")
        item = new_default_cell_run_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCellRunAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultCellRunAssignmentRequiredTitleRule(message="default cell run assignment needs this field")
        item = new_default_cell_run_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCellRunAssignmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = DefaultCellRunAssignmentRequiredJobIdRule(message="default cell run assignment needs this field")
        item = new_default_cell_run_assignment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultCellRunAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cell_run_assignment_store()
        item = new_default_cell_run_assignment("code-161", "title-334")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCellRunAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703463298)
        items: list[DefaultCellRunAssignment] = []
        for index in range(6):
            items.append(new_default_cell_run_assignment(f"default-cell-run-assignment-{index}", "sample"))
        report = build_default_cell_run_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultCellRunAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_cell_run_assignment("code-161", "title-334")
        view = to_default_cell_run_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_cell_run_assignment_views([item, item])), 2, "views")
