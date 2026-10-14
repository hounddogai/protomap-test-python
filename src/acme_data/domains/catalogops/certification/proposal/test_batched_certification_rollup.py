"""Tests of batched certification rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.proposal.batched_certification_rollup import (
    BatchedCertificationRollupStatus,
    default_batched_certification_rollup_engine,
    new_batched_certification_rollup,
    new_memory_batched_certification_rollup_store,
)


class BatchedCertificationRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_certification_rollup("code-352", "label-196")
        self.assertEqual(item.status, BatchedCertificationRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_batched_certification_rollup("code-352", "label-196")
        try:
            item.move_to(BatchedCertificationRollupStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCertificationRollupStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_certification_rollup("code-352", "label-196")
        item.status = BatchedCertificationRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCertificationRollupStatus.DRAFT)


class MemoryBatchedCertificationRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_certification_rollup_store()
        item = new_batched_certification_rollup("code-352", "label-196")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCertificationRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_certification_rollup_engine()
        item = new_batched_certification_rollup("code-352", "label-196")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
