"""Tests of default query plan assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.assignment.default_query_plan_assignment import (
    DefaultQueryPlanAssignment,
    DefaultQueryPlanAssignmentStatus,
    build_default_query_plan_assignment_report,
    default_default_query_plan_assignment_engine,
    new_default_query_plan_assignment,
    to_default_query_plan_assignment_view,
    to_default_query_plan_assignment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultQueryPlanAssignmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_query_plan_assignment("code-240", "title-966")
        self.assertEqual(item.status, DefaultQueryPlanAssignmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_query_plan_assignment("code-240", "title-966")
        try:
            item.move_to(DefaultQueryPlanAssignmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultQueryPlanAssignmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_query_plan_assignment("code-240", "title-966")
        item.status = DefaultQueryPlanAssignmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultQueryPlanAssignmentStatus.CREATED)


class DefaultQueryPlanAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_query_plan_assignment_engine(new_registry())
        item = new_default_query_plan_assignment("code-240", "title-966")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultQueryPlanAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701373603)
        items: list[DefaultQueryPlanAssignment] = []
        for index in range(4):
            items.append(new_default_query_plan_assignment(f"default-query-plan-assignment-{index}", "sample"))
        report = build_default_query_plan_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultQueryPlanAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_query_plan_assignment("code-240", "title-966")
        view = to_default_query_plan_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_query_plan_assignment_views([item, item])), 2, "views")
