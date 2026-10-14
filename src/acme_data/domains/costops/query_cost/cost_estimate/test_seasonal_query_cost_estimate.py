"""Tests of seasonal query cost estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_estimate.seasonal_query_cost_estimate import (
    SeasonalQueryCostEstimateStatus,
    new_memory_seasonal_query_cost_estimate_store,
    new_seasonal_query_cost_estimate,
)


class SeasonalQueryCostEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_query_cost_estimate("code-70", "label-763")
        self.assertEqual(item.status, SeasonalQueryCostEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_seasonal_query_cost_estimate("code-70", "label-763")
        try:
            item.move_to(SeasonalQueryCostEstimateStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQueryCostEstimateStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_query_cost_estimate("code-70", "label-763")
        item.status = SeasonalQueryCostEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQueryCostEstimateStatus.IDLE)


class MemorySeasonalQueryCostEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_query_cost_estimate_store()
        item = new_seasonal_query_cost_estimate("code-70", "label-763")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
