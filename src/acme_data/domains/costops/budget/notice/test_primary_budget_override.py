"""Tests of primary budget override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.notice.primary_budget_override import (
    PrimaryBudgetOverrideStatus,
    new_memory_primary_budget_override_store,
    new_primary_budget_override,
)


class PrimaryBudgetOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_budget_override("code-638", "label-667")
        self.assertEqual(item.status, PrimaryBudgetOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_budget_override("code-638", "label-667")
        try:
            item.move_to(PrimaryBudgetOverrideStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryBudgetOverrideStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_budget_override("code-638", "label-667")
        item.status = PrimaryBudgetOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryBudgetOverrideStatus.PROPOSED)


class MemoryPrimaryBudgetOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_budget_override_store()
        item = new_primary_budget_override("code-638", "label-667")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
