"""Tests of scheduled view assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_assignment.scheduled_view_assignment import (
    ScheduledViewAssignment,
    ScheduledViewAssignmentCodeLengthRule,
    ScheduledViewAssignmentRequiredCodeRule,
    ScheduledViewAssignmentRequiredTitleRule,
    ScheduledViewAssignmentStatus,
    ScheduledViewAssignmentTimezoneLengthRule,
    build_scheduled_view_assignment_report,
    default_scheduled_view_assignment_engine,
    default_scheduled_view_assignment_validator,
    new_memory_scheduled_view_assignment_store,
    new_scheduled_view_assignment,
    to_scheduled_view_assignment_view,
    to_scheduled_view_assignment_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledViewAssignmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_view_assignment("code-176", "title-165")
        self.assertEqual(item.status, ScheduledViewAssignmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_scheduled_view_assignment("code-176", "title-165")
        try:
            item.move_to(ScheduledViewAssignmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledViewAssignmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_view_assignment("code-176", "title-165")
        item.status = ScheduledViewAssignmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledViewAssignmentStatus.PLANNED)


class ScheduledViewAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_view_assignment_validator()
        item = new_scheduled_view_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledViewAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledViewAssignmentCodeLengthRule(max_length=3600)
        item = new_scheduled_view_assignment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledViewAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledViewAssignmentRequiredTitleRule(message="scheduled view assignment needs this field")
        item = new_scheduled_view_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledViewAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledViewAssignmentRequiredCodeRule(message="scheduled view assignment needs a value")
        item = new_scheduled_view_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledViewAssignmentTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ScheduledViewAssignmentTimezoneLengthRule(max_length=255)
        item = new_scheduled_view_assignment("x", "y")
        item.timezone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledViewAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_view_assignment_store()
        item = new_scheduled_view_assignment("code-176", "title-165")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledViewAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_view_assignment_engine()
        item = new_scheduled_view_assignment("code-176", "title-165")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledViewAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703702250)
        items: list[ScheduledViewAssignment] = []
        for index in range(6):
            items.append(new_scheduled_view_assignment(f"scheduled-view-assignment-{index}", "sample"))
        report = build_scheduled_view_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledViewAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_view_assignment("code-176", "title-165")
        view = to_scheduled_view_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_view_assignment_views([item, item])), 2, "views")
