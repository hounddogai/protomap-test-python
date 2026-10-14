"""Tests of budget milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.schedule.budget_milestone import (
    BudgetMilestoneStatus,
    default_budget_milestone_engine,
    new_budget_milestone,
    new_memory_budget_milestone_store,
    to_budget_milestone_view,
    to_budget_milestone_views,
)
from acme_data.kit.flags import new_registry


class BudgetMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_budget_milestone("code-447", "title-26")
        self.assertEqual(item.status, BudgetMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_budget_milestone("code-447", "title-26")
        try:
            item.move_to(BudgetMilestoneStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetMilestoneStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_budget_milestone("code-447", "title-26")
        item.status = BudgetMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BudgetMilestoneStatus.PLANNED)


class MemoryBudgetMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_milestone_store()
        item = new_budget_milestone("code-447", "title-26")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_milestone_engine(new_registry())
        item = new_budget_milestone("code-447", "title-26")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BudgetMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_milestone("code-447", "title-26")
        view = to_budget_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_milestone_views([item, item])), 2, "views")
