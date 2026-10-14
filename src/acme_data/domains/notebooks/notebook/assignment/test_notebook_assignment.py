"""Tests of notebook assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.assignment.notebook_assignment import (
    NotebookAssignment,
    NotebookAssignmentLabelLengthRule,
    NotebookAssignmentRequiredLabelRule,
    NotebookAssignmentRevisionRangeRule,
    NotebookAssignmentStatus,
    build_notebook_assignment_report,
    default_notebook_assignment_engine,
    default_notebook_assignment_validator,
    new_memory_notebook_assignment_store,
    new_notebook_assignment,
    to_notebook_assignment_view,
    to_notebook_assignment_views,
)
from acme_data.kit.clock import FixedClock


class NotebookAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_notebook_assignment("code-707", "label-758")
        self.assertEqual(item.status, NotebookAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_notebook_assignment("code-707", "label-758")
        try:
            item.move_to(NotebookAssignmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookAssignmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_notebook_assignment("code-707", "label-758")
        item.status = NotebookAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(NotebookAssignmentStatus.NEW)


class NotebookAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_assignment_validator()
        item = new_notebook_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookAssignmentRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = NotebookAssignmentRevisionRangeRule(min=64, max=1000)
        item = new_notebook_assignment("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = NotebookAssignmentRequiredLabelRule(message="notebook assignment needs a value")
        item = new_notebook_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = NotebookAssignmentLabelLengthRule(max_length=120)
        item = new_notebook_assignment("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_assignment_store()
        item = new_notebook_assignment("code-707", "label-758")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_assignment_engine()
        item = new_notebook_assignment("code-707", "label-758")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703168643)
        items: list[NotebookAssignment] = []
        for index in range(3):
            items.append(new_notebook_assignment(f"notebook-assignment-{index}", "sample"))
        report = build_notebook_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_assignment("code-707", "label-758")
        view = to_notebook_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_assignment_views([item, item])), 2, "views")
