"""Tests of query cost variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.policy.query_cost_variance import (
    QueryCostVarianceStatus,
    default_query_cost_variance_engine,
    new_memory_query_cost_variance_store,
    new_query_cost_variance,
    to_query_cost_variance_view,
    to_query_cost_variance_views,
)


class QueryCostVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_cost_variance("code-655", "name-15")
        self.assertEqual(item.status, QueryCostVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_query_cost_variance("code-655", "name-15")
        try:
            item.move_to(QueryCostVarianceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostVarianceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_cost_variance("code-655", "name-15")
        item.status = QueryCostVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostVarianceStatus.DRAFT)


class MemoryQueryCostVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_variance_store()
        item = new_query_cost_variance("code-655", "name-15")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_variance_engine()
        item = new_query_cost_variance("code-655", "name-15")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_variance("code-655", "name-15")
        view = to_query_cost_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_variance_views([item, item])), 2, "views")
