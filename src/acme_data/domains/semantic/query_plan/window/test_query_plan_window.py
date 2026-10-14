"""Tests of query plan window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.window.query_plan_window import (
    QueryPlanWindowStatus,
    default_query_plan_window_engine,
    new_memory_query_plan_window_store,
    new_query_plan_window,
    to_query_plan_window_view,
    to_query_plan_window_views,
)


class QueryPlanWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_query_plan_window("code-993", "title-16")
        self.assertEqual(item.status, QueryPlanWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_query_plan_window("code-993", "title-16")
        try:
            item.move_to(QueryPlanWindowStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanWindowStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_query_plan_window("code-993", "title-16")
        item.status = QueryPlanWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanWindowStatus.PROPOSED)


class MemoryQueryPlanWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_window_store()
        item = new_query_plan_window("code-993", "title-16")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_window_engine()
        item = new_query_plan_window("code-993", "title-16")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_window("code-993", "title-16")
        view = to_query_plan_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_window_views([item, item])), 2, "views")
