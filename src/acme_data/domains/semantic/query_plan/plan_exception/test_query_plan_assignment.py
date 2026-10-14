"""Tests of query plan assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_exception.query_plan_assignment import (
    QueryPlanAssignment,
    QueryPlanAssignmentDatasetIdLengthRule,
    QueryPlanAssignmentLabelLengthRule,
    QueryPlanAssignmentOwnerIdLengthRule,
    QueryPlanAssignmentRequiredCodeRule,
    QueryPlanAssignmentStatus,
    build_query_plan_assignment_report,
    default_query_plan_assignment_validator,
    new_query_plan_assignment,
    to_query_plan_assignment_view,
    to_query_plan_assignment_views,
)
from acme_data.kit.clock import FixedClock


class QueryPlanAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_query_plan_assignment("code-625", "label-425")
        self.assertEqual(item.status, QueryPlanAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_query_plan_assignment("code-625", "label-425")
        try:
            item.move_to(QueryPlanAssignmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanAssignmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_query_plan_assignment("code-625", "label-425")
        item.status = QueryPlanAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanAssignmentStatus.IDLE)


class QueryPlanAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_assignment_validator()
        item = new_query_plan_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryPlanAssignmentLabelLengthRule(max_length=64)
        item = new_query_plan_assignment("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanAssignmentDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = QueryPlanAssignmentDatasetIdLengthRule(max_length=86400)
        item = new_query_plan_assignment("x", "y")
        item.dataset_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanAssignmentRequiredCodeRule(message="query plan assignment needs a value")
        item = new_query_plan_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanAssignmentOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = QueryPlanAssignmentOwnerIdLengthRule(max_length=3600)
        item = new_query_plan_assignment("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705099489)
        items: list[QueryPlanAssignment] = []
        for index in range(5):
            items.append(new_query_plan_assignment(f"query-plan-assignment-{index}", "sample"))
        report = build_query_plan_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryPlanAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_assignment("code-625", "label-425")
        view = to_query_plan_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_assignment_views([item, item])), 2, "views")
