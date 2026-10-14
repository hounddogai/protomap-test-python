"""Tests of tiered query plan request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.exception.tiered_query_plan_request import (
    TieredQueryPlanRequestStatus,
    default_tiered_query_plan_request_engine,
    new_memory_tiered_query_plan_request_store,
    new_tiered_query_plan_request,
    to_tiered_query_plan_request_view,
    to_tiered_query_plan_request_views,
)
from acme_data.kit.flags import new_registry


class TieredQueryPlanRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_query_plan_request("code-221", "title-153")
        self.assertEqual(item.status, TieredQueryPlanRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_tiered_query_plan_request("code-221", "title-153")
        try:
            item.move_to(TieredQueryPlanRequestStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQueryPlanRequestStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_query_plan_request("code-221", "title-153")
        item.status = TieredQueryPlanRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredQueryPlanRequestStatus.REQUESTED)


class MemoryTieredQueryPlanRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_query_plan_request_store()
        item = new_tiered_query_plan_request("code-221", "title-153")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredQueryPlanRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_query_plan_request_engine(new_registry())
        item = new_tiered_query_plan_request("code-221", "title-153")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredQueryPlanRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_query_plan_request("code-221", "title-153")
        view = to_tiered_query_plan_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_query_plan_request_views([item, item])), 2, "views")
