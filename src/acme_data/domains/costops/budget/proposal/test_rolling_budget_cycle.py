"""Tests of rolling budget cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.proposal.rolling_budget_cycle import (
    RollingBudgetCycleStatus,
    new_rolling_budget_cycle,
    to_rolling_budget_cycle_view,
    to_rolling_budget_cycle_views,
)


class RollingBudgetCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_budget_cycle("code-545", "name-848")
        self.assertEqual(item.status, RollingBudgetCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_rolling_budget_cycle("code-545", "name-848")
        try:
            item.move_to(RollingBudgetCycleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingBudgetCycleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_budget_cycle("code-545", "name-848")
        item.status = RollingBudgetCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingBudgetCycleStatus.IDLE)


class RollingBudgetCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_budget_cycle("code-545", "name-848")
        view = to_rolling_budget_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_budget_cycle_views([item, item])), 2, "views")
