"""Tests of adaptive budget estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.estimate.adaptive_budget_estimate import (
    AdaptiveBudgetEstimateStatus,
    new_adaptive_budget_estimate,
    new_memory_adaptive_budget_estimate_store,
    to_adaptive_budget_estimate_view,
    to_adaptive_budget_estimate_views,
)


class AdaptiveBudgetEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_budget_estimate("code-126", "title-805")
        self.assertEqual(item.status, AdaptiveBudgetEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_adaptive_budget_estimate("code-126", "title-805")
        try:
            item.move_to(AdaptiveBudgetEstimateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveBudgetEstimateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_budget_estimate("code-126", "title-805")
        item.status = AdaptiveBudgetEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveBudgetEstimateStatus.DRAFT)


class MemoryAdaptiveBudgetEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_budget_estimate_store()
        item = new_adaptive_budget_estimate("code-126", "title-805")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveBudgetEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_budget_estimate("code-126", "title-805")
        view = to_adaptive_budget_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_budget_estimate_views([item, item])), 2, "views")
