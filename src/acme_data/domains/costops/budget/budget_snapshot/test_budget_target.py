"""Tests of budget target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_snapshot.budget_target import (
    BudgetTargetStatus,
    default_budget_target_engine,
    new_budget_target,
    new_memory_budget_target_store,
)
from acme_data.kit.flags import new_registry


class BudgetTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_budget_target("code-201", "name-772")
        self.assertEqual(item.status, BudgetTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_budget_target("code-201", "name-772")
        try:
            item.move_to(BudgetTargetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetTargetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_budget_target("code-201", "name-772")
        item.status = BudgetTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetTargetStatus.REQUESTED)


class MemoryBudgetTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_target_store()
        item = new_budget_target("code-201", "name-772")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_budget_target_engine(new_registry())
        item = new_budget_target("code-201", "name-772")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
