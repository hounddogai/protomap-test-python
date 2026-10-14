"""Tests of batched variant plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.review.batched_variant_plan import (
    BatchedVariantPlanStatus,
    default_batched_variant_plan_engine,
    new_batched_variant_plan,
    new_memory_batched_variant_plan_store,
)


class BatchedVariantPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_variant_plan("code-879", "title-311")
        self.assertEqual(item.status, BatchedVariantPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_batched_variant_plan("code-879", "title-311")
        try:
            item.move_to(BatchedVariantPlanStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedVariantPlanStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_variant_plan("code-879", "title-311")
        item.status = BatchedVariantPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedVariantPlanStatus.OPEN)


class MemoryBatchedVariantPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_variant_plan_store()
        item = new_batched_variant_plan("code-879", "title-311")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedVariantPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_variant_plan_engine()
        item = new_batched_variant_plan("code-879", "title-311")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
