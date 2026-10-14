"""Tests of budget baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.exception.budget_baseline import BudgetBaselineStatus, new_budget_baseline


class BudgetBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_budget_baseline("code-858", "title-214")
        self.assertEqual(item.status, BudgetBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_budget_baseline("code-858", "title-214")
        try:
            item.move_to(BudgetBaselineStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetBaselineStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_budget_baseline("code-858", "title-214")
        item.status = BudgetBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BudgetBaselineStatus.DRAFT)
