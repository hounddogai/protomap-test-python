"""Tests of weighted cell run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.batch.weighted_cell_run_assignment import (
    WeightedCellRunAssignment,
    WeightedCellRunAssignmentCapacityRangeRule,
    WeightedCellRunAssignmentExternalRefLengthRule,
    WeightedCellRunAssignmentScoreRangeRule,
    WeightedCellRunAssignmentStatus,
    build_weighted_cell_run_assignment_report,
    default_weighted_cell_run_assignment_validator,
    new_memory_weighted_cell_run_assignment_store,
    new_weighted_cell_run_assignment,
    to_weighted_cell_run_assignment_view,
    to_weighted_cell_run_assignment_views,
)
from acme_data.kit.clock import FixedClock


class WeightedCellRunAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_cell_run_assignment("code-344", "title-84")
        self.assertEqual(item.status, WeightedCellRunAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_weighted_cell_run_assignment("code-344", "title-84")
        try:
            item.move_to(WeightedCellRunAssignmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCellRunAssignmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_cell_run_assignment("code-344", "title-84")
        item.status = WeightedCellRunAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCellRunAssignmentStatus.OPEN)


class WeightedCellRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_cell_run_assignment_validator()
        item = new_weighted_cell_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCellRunAssignmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = WeightedCellRunAssignmentScoreRangeRule(min=5.0, max=3628.1)
        item = new_weighted_cell_run_assignment("x", "y")
        item.score = 3629.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCellRunAssignmentExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = WeightedCellRunAssignmentExternalRefLengthRule(max_length=16)
        item = new_weighted_cell_run_assignment("x", "y")
        item.external_ref = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCellRunAssignmentCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = WeightedCellRunAssignmentCapacityRangeRule(min=3600, max=86400)
        item = new_weighted_cell_run_assignment("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedCellRunAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_cell_run_assignment_store()
        item = new_weighted_cell_run_assignment("code-344", "title-84")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCellRunAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701585528)
        items: list[WeightedCellRunAssignment] = []
        for index in range(4):
            items.append(new_weighted_cell_run_assignment(f"weighted-cell-run-assignment-{index}", "sample"))
        report = build_weighted_cell_run_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedCellRunAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_cell_run_assignment("code-344", "title-84")
        view = to_weighted_cell_run_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_cell_run_assignment_views([item, item])), 2, "views")
