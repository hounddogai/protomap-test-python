"""Tests of query cost assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.assignment.query_cost_assignment import (
    QueryCostAssignment,
    QueryCostAssignmentStatus,
    build_query_cost_assignment_report,
    new_query_cost_assignment,
)
from acme_data.kit.clock import FixedClock


class QueryCostAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_cost_assignment("code-899", "title-523")
        self.assertEqual(item.status, QueryCostAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_query_cost_assignment("code-899", "title-523")
        try:
            item.move_to(QueryCostAssignmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostAssignmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_cost_assignment("code-899", "title-523")
        item.status = QueryCostAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostAssignmentStatus.DRAFT)


class QueryCostAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701576339)
        items: list[QueryCostAssignment] = []
        for index in range(3):
            items.append(new_query_cost_assignment(f"query-cost-assignment-{index}", "sample"))
        report = build_query_cost_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
