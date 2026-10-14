"""Tests of batched query plan metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_digest.batched_query_plan_metric import (
    BatchedQueryPlanMetricStatus,
    default_batched_query_plan_metric_engine,
    new_batched_query_plan_metric,
    new_memory_batched_query_plan_metric_store,
    to_batched_query_plan_metric_view,
    to_batched_query_plan_metric_views,
)
from acme_data.kit.flags import new_registry


class BatchedQueryPlanMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_query_plan_metric("code-224", "label-180")
        self.assertEqual(item.status, BatchedQueryPlanMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_query_plan_metric("code-224", "label-180")
        try:
            item.move_to(BatchedQueryPlanMetricStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQueryPlanMetricStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_query_plan_metric("code-224", "label-180")
        item.status = BatchedQueryPlanMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedQueryPlanMetricStatus.PROPOSED)


class MemoryBatchedQueryPlanMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_query_plan_metric_store()
        item = new_batched_query_plan_metric("code-224", "label-180")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedQueryPlanMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_query_plan_metric_engine(new_registry())
        item = new_batched_query_plan_metric("code-224", "label-180")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedQueryPlanMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_query_plan_metric("code-224", "label-180")
        view = to_batched_query_plan_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_query_plan_metric_views([item, item])), 2, "views")
