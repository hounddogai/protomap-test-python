"""Tests of capped budget claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.bundle.capped_budget_claim import (
    CappedBudgetClaimStatus,
    default_capped_budget_claim_engine,
    new_capped_budget_claim,
    new_memory_capped_budget_claim_store,
)
from acme_data.kit.flags import new_registry


class CappedBudgetClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_budget_claim("code-648", "label-674")
        self.assertEqual(item.status, CappedBudgetClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_budget_claim("code-648", "label-674")
        try:
            item.move_to(CappedBudgetClaimStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedBudgetClaimStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_budget_claim("code-648", "label-674")
        item.status = CappedBudgetClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedBudgetClaimStatus.DRAFT)


class MemoryCappedBudgetClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_budget_claim_store()
        item = new_capped_budget_claim("code-648", "label-674")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedBudgetClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_budget_claim_engine(new_registry())
        item = new_capped_budget_claim("code-648", "label-674")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
