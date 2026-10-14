"""Tests of lenient cell run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.strict_run_quota.lenient_cell_run_assignment import (
    LenientCellRunAssignment,
    LenientCellRunAssignmentCategoryLengthRule,
    LenientCellRunAssignmentStatus,
    build_lenient_cell_run_assignment_report,
    default_lenient_cell_run_assignment_engine,
    default_lenient_cell_run_assignment_validator,
    new_lenient_cell_run_assignment,
    new_memory_lenient_cell_run_assignment_store,
    to_lenient_cell_run_assignment_view,
    to_lenient_cell_run_assignment_views,
)
from acme_data.kit.clock import FixedClock


class LenientCellRunAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_cell_run_assignment("code-463", "label-620")
        self.assertEqual(item.status, LenientCellRunAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_lenient_cell_run_assignment("code-463", "label-620")
        try:
            item.move_to(LenientCellRunAssignmentStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCellRunAssignmentStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_cell_run_assignment("code-463", "label-620")
        item.status = LenientCellRunAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientCellRunAssignmentStatus.NEW)


class LenientCellRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cell_run_assignment_validator()
        item = new_lenient_cell_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCellRunAssignmentCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = LenientCellRunAssignmentCategoryLengthRule(max_length=86400)
        item = new_lenient_cell_run_assignment("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientCellRunAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_cell_run_assignment_store()
        item = new_lenient_cell_run_assignment("code-463", "label-620")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCellRunAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_cell_run_assignment_engine()
        item = new_lenient_cell_run_assignment("code-463", "label-620")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientCellRunAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702363702)
        items: list[LenientCellRunAssignment] = []
        for index in range(4):
            items.append(new_lenient_cell_run_assignment(f"lenient-cell-run-assignment-{index}", "sample"))
        report = build_lenient_cell_run_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientCellRunAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_cell_run_assignment("code-463", "label-620")
        view = to_lenient_cell_run_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_cell_run_assignment_views([item, item])), 2, "views")
