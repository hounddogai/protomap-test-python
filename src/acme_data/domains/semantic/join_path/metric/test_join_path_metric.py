"""Tests of join path metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.metric.join_path_metric import (
    JoinPathMetricStatus,
    default_join_path_metric_engine,
    new_join_path_metric,
    new_memory_join_path_metric_store,
)


class JoinPathMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_join_path_metric("code-655", "name-794")
        self.assertEqual(item.status, JoinPathMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_join_path_metric("code-655", "name-794")
        try:
            item.move_to(JoinPathMetricStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathMetricStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_join_path_metric("code-655", "name-794")
        item.status = JoinPathMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathMetricStatus.REQUESTED)


class MemoryJoinPathMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_metric_store()
        item = new_join_path_metric("code-655", "name-794")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_metric_engine()
        item = new_join_path_metric("code-655", "name-794")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
