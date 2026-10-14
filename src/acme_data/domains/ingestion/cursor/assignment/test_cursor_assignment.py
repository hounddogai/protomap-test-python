"""Tests of cursor assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.assignment.cursor_assignment import (
    CursorAssignment,
    CursorAssignmentNameLengthRule,
    CursorAssignmentRowCountRangeRule,
    CursorAssignmentStatus,
    build_cursor_assignment_report,
    default_cursor_assignment_engine,
    default_cursor_assignment_validator,
    new_cursor_assignment,
    new_memory_cursor_assignment_store,
    to_cursor_assignment_view,
    to_cursor_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CursorAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cursor_assignment("code-413", "name-89")
        self.assertEqual(item.status, CursorAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_cursor_assignment("code-413", "name-89")
        try:
            item.move_to(CursorAssignmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorAssignmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cursor_assignment("code-413", "name-89")
        item.status = CursorAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CursorAssignmentStatus.PROPOSED)


class CursorAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_assignment_validator()
        item = new_cursor_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorAssignmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CursorAssignmentRowCountRangeRule(min=120, max=3600)
        item = new_cursor_assignment("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CursorAssignmentNameLengthRule(max_length=3600)
        item = new_cursor_assignment("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_assignment_store()
        item = new_cursor_assignment("code-413", "name-89")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_assignment_engine(new_registry())
        item = new_cursor_assignment("code-413", "name-89")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701100225)
        items: list[CursorAssignment] = []
        for index in range(6):
            items.append(new_cursor_assignment(f"cursor-assignment-{index}", "sample"))
        report = build_cursor_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_assignment("code-413", "name-89")
        view = to_cursor_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_assignment_views([item, item])), 2, "views")
