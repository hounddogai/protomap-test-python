"""Tests of batched sync run entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_entry.batched_sync_run_entry import (
    BatchedSyncRunEntryStatus,
    new_batched_sync_run_entry,
    new_memory_batched_sync_run_entry_store,
)


class BatchedSyncRunEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_sync_run_entry("code-876", "name-885")
        self.assertEqual(item.status, BatchedSyncRunEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_batched_sync_run_entry("code-876", "name-885")
        try:
            item.move_to(BatchedSyncRunEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedSyncRunEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_sync_run_entry("code-876", "name-885")
        item.status = BatchedSyncRunEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedSyncRunEntryStatus.REQUESTED)


class MemoryBatchedSyncRunEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_sync_run_entry_store()
        item = new_batched_sync_run_entry("code-876", "name-885")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
