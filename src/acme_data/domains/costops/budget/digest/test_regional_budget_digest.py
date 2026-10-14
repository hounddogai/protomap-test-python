"""Tests of regional budget digest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.digest.regional_budget_digest import (
    RegionalBudgetDigestStatus,
    new_memory_regional_budget_digest_store,
    new_regional_budget_digest,
)


class RegionalBudgetDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_budget_digest("code-236", "name-256")
        self.assertEqual(item.status, RegionalBudgetDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_regional_budget_digest("code-236", "name-256")
        try:
            item.move_to(RegionalBudgetDigestStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBudgetDigestStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_budget_digest("code-236", "name-256")
        item.status = RegionalBudgetDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBudgetDigestStatus.IDLE)


class MemoryRegionalBudgetDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_budget_digest_store()
        item = new_regional_budget_digest("code-236", "name-256")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
