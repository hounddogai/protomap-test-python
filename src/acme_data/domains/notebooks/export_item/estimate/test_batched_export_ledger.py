"""Tests of batched export ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.estimate.batched_export_ledger import (
    BatchedExportLedgerStatus,
    new_batched_export_ledger,
    new_memory_batched_export_ledger_store,
)


class BatchedExportLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_export_ledger("code-858", "title-87")
        self.assertEqual(item.status, BatchedExportLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_batched_export_ledger("code-858", "title-87")
        try:
            item.move_to(BatchedExportLedgerStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExportLedgerStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_export_ledger("code-858", "title-87")
        item.status = BatchedExportLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExportLedgerStatus.OPEN)


class MemoryBatchedExportLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_export_ledger_store()
        item = new_batched_export_ledger("code-858", "title-87")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
