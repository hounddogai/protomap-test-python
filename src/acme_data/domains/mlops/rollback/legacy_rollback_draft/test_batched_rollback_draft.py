"""Tests of batched rollback draft."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.legacy_rollback_draft.batched_rollback_draft import (
    BatchedRollbackDraftStatus,
    default_batched_rollback_draft_engine,
    new_batched_rollback_draft,
    new_memory_batched_rollback_draft_store,
)
from acme_data.kit.flags import new_registry


class BatchedRollbackDraftTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_rollback_draft("code-316", "name-936")
        self.assertEqual(item.status, BatchedRollbackDraftStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_rollback_draft("code-316", "name-936")
        try:
            item.move_to(BatchedRollbackDraftStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRollbackDraftStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_rollback_draft("code-316", "name-936")
        item.status = BatchedRollbackDraftStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedRollbackDraftStatus.PROPOSED)


class MemoryBatchedRollbackDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_rollback_draft_store()
        item = new_batched_rollback_draft("code-316", "name-936")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRollbackDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_rollback_draft_engine(new_registry())
        item = new_batched_rollback_draft("code-316", "name-936")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
