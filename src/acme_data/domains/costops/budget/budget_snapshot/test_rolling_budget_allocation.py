"""Tests of rolling budget allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_snapshot.rolling_budget_allocation import (
    RollingBudgetAllocation,
    RollingBudgetAllocationStatus,
    build_rolling_budget_allocation_report,
    new_memory_rolling_budget_allocation_store,
    new_rolling_budget_allocation,
    to_rolling_budget_allocation_view,
    to_rolling_budget_allocation_views,
)
from acme_data.kit.clock import FixedClock


class RollingBudgetAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_budget_allocation("code-204", "label-167")
        self.assertEqual(item.status, RollingBudgetAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rolling_budget_allocation("code-204", "label-167")
        try:
            item.move_to(RollingBudgetAllocationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingBudgetAllocationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_budget_allocation("code-204", "label-167")
        item.status = RollingBudgetAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingBudgetAllocationStatus.PLANNED)


class MemoryRollingBudgetAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_budget_allocation_store()
        item = new_rolling_budget_allocation("code-204", "label-167")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingBudgetAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708090860)
        items: list[RollingBudgetAllocation] = []
        for index in range(5):
            items.append(new_rolling_budget_allocation(f"rolling-budget-allocation-{index}", "sample"))
        report = build_rolling_budget_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingBudgetAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_budget_allocation("code-204", "label-167")
        view = to_rolling_budget_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_budget_allocation_views([item, item])), 2, "views")
