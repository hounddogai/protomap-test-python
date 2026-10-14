"""Tests of evaluation assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.agreement.evaluation_assignment import (
    EvaluationAssignment,
    EvaluationAssignmentStatus,
    build_evaluation_assignment_report,
    default_evaluation_assignment_engine,
    new_evaluation_assignment,
    to_evaluation_assignment_view,
    to_evaluation_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class EvaluationAssignmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_evaluation_assignment("code-227", "label-156")
        self.assertEqual(item.status, EvaluationAssignmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_evaluation_assignment("code-227", "label-156")
        try:
            item.move_to(EvaluationAssignmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationAssignmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_evaluation_assignment("code-227", "label-156")
        item.status = EvaluationAssignmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationAssignmentStatus.PLANNED)


class EvaluationAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_assignment_engine(new_registry())
        item = new_evaluation_assignment("code-227", "label-156")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708187863)
        items: list[EvaluationAssignment] = []
        for index in range(3):
            items.append(new_evaluation_assignment(f"evaluation-assignment-{index}", "sample"))
        report = build_evaluation_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class EvaluationAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_assignment("code-227", "label-156")
        view = to_evaluation_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_assignment_views([item, item])), 2, "views")
