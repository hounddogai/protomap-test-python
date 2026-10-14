"""Tests of seasonal warehouse credit claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.proposal.seasonal_warehouse_credit_claim import (
    SeasonalWarehouseCreditClaimStatus,
    new_memory_seasonal_warehouse_credit_claim_store,
    new_seasonal_warehouse_credit_claim,
    to_seasonal_warehouse_credit_claim_view,
    to_seasonal_warehouse_credit_claim_views,
)


class SeasonalWarehouseCreditClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_warehouse_credit_claim("code-479", "label-588")
        self.assertEqual(item.status, SeasonalWarehouseCreditClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_seasonal_warehouse_credit_claim("code-479", "label-588")
        try:
            item.move_to(SeasonalWarehouseCreditClaimStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalWarehouseCreditClaimStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_warehouse_credit_claim("code-479", "label-588")
        item.status = SeasonalWarehouseCreditClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalWarehouseCreditClaimStatus.OPEN)


class MemorySeasonalWarehouseCreditClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_warehouse_credit_claim_store()
        item = new_seasonal_warehouse_credit_claim("code-479", "label-588")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalWarehouseCreditClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_warehouse_credit_claim("code-479", "label-588")
        view = to_seasonal_warehouse_credit_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_warehouse_credit_claim_views([item, item])), 2, "views")
