"""Tests of batched join path claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.assignment.batched_join_path_claim import (
    BatchedJoinPathClaimStatus,
    default_batched_join_path_claim_engine,
    new_batched_join_path_claim,
    new_memory_batched_join_path_claim_store,
    to_batched_join_path_claim_view,
    to_batched_join_path_claim_views,
)
from acme_data.kit.flags import new_registry


class BatchedJoinPathClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_join_path_claim("code-237", "name-910")
        self.assertEqual(item.status, BatchedJoinPathClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_batched_join_path_claim("code-237", "name-910")
        try:
            item.move_to(BatchedJoinPathClaimStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedJoinPathClaimStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_join_path_claim("code-237", "name-910")
        item.status = BatchedJoinPathClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedJoinPathClaimStatus.NEW)


class MemoryBatchedJoinPathClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_join_path_claim_store()
        item = new_batched_join_path_claim("code-237", "name-910")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedJoinPathClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_join_path_claim_engine(new_registry())
        item = new_batched_join_path_claim("code-237", "name-910")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedJoinPathClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_join_path_claim("code-237", "name-910")
        view = to_batched_join_path_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_join_path_claim_views([item, item])), 2, "views")
