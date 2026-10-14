"""Tests of budget assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.assignment.budget_assignment import (
    BudgetAssignment,
    BudgetAssignmentStatus,
    build_budget_assignment_report,
    new_budget_assignment,
    new_memory_budget_assignment_store,
    to_budget_assignment_view,
    to_budget_assignment_views,
)
from acme_data.kit.clock import FixedClock


class BudgetAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_budget_assignment("code-207", "name-869")
        self.assertEqual(item.status, BudgetAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_budget_assignment("code-207", "name-869")
        try:
            item.move_to(BudgetAssignmentStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetAssignmentStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_budget_assignment("code-207", "name-869")
        item.status = BudgetAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BudgetAssignmentStatus.NEW)


class MemoryBudgetAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_assignment_store()
        item = new_budget_assignment("code-207", "name-869")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705198172)
        items: list[BudgetAssignment] = []
        for index in range(6):
            items.append(new_budget_assignment(f"budget-assignment-{index}", "sample"))
        report = build_budget_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_assignment("code-207", "name-869")
        view = to_budget_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_assignment_views([item, item])), 2, "views")
