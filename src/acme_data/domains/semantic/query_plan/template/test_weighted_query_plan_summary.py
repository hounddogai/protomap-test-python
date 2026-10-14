"""Tests of weighted query plan summary."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.template.weighted_query_plan_summary import (
    WeightedQueryPlanSummaryStatus,
    new_memory_weighted_query_plan_summary_store,
    new_weighted_query_plan_summary,
)


class WeightedQueryPlanSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_query_plan_summary("code-580", "name-798")
        self.assertEqual(item.status, WeightedQueryPlanSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_weighted_query_plan_summary("code-580", "name-798")
        try:
            item.move_to(WeightedQueryPlanSummaryStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedQueryPlanSummaryStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_query_plan_summary("code-580", "name-798")
        item.status = WeightedQueryPlanSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedQueryPlanSummaryStatus.DRAFT)


class MemoryWeightedQueryPlanSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_query_plan_summary_store()
        item = new_weighted_query_plan_summary("code-580", "name-798")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
