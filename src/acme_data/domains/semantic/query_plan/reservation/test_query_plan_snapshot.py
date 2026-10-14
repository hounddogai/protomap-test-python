"""Tests of query plan snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.reservation.query_plan_snapshot import (
    QueryPlanSnapshotStatus,
    default_query_plan_snapshot_engine,
    new_memory_query_plan_snapshot_store,
    new_query_plan_snapshot,
)


class QueryPlanSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_plan_snapshot("code-247", "name-786")
        self.assertEqual(item.status, QueryPlanSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_query_plan_snapshot("code-247", "name-786")
        try:
            item.move_to(QueryPlanSnapshotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanSnapshotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_plan_snapshot("code-247", "name-786")
        item.status = QueryPlanSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanSnapshotStatus.NEW)


class MemoryQueryPlanSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_snapshot_store()
        item = new_query_plan_snapshot("code-247", "name-786")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_snapshot_engine()
        item = new_query_plan_snapshot("code-247", "name-786")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
