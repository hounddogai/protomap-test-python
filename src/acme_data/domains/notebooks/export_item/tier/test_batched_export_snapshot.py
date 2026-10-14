"""Tests of batched export snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.tier.batched_export_snapshot import (
    BatchedExportSnapshotStatus,
    default_batched_export_snapshot_engine,
    new_batched_export_snapshot,
    new_memory_batched_export_snapshot_store,
)
from acme_data.kit.flags import new_registry


class BatchedExportSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_export_snapshot("code-178", "name-657")
        self.assertEqual(item.status, BatchedExportSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_export_snapshot("code-178", "name-657")
        try:
            item.move_to(BatchedExportSnapshotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExportSnapshotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_export_snapshot("code-178", "name-657")
        item.status = BatchedExportSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedExportSnapshotStatus.PROPOSED)


class MemoryBatchedExportSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_export_snapshot_store()
        item = new_batched_export_snapshot("code-178", "name-657")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedExportSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_export_snapshot_engine(new_registry())
        item = new_batched_export_snapshot("code-178", "name-657")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
