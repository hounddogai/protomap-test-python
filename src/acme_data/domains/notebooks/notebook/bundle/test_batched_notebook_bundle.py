"""Tests of batched notebook bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.bundle.batched_notebook_bundle import (
    BatchedNotebookBundleStatus,
    new_batched_notebook_bundle,
    new_memory_batched_notebook_bundle_store,
)


class BatchedNotebookBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_notebook_bundle("code-806", "label-561")
        self.assertEqual(item.status, BatchedNotebookBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_notebook_bundle("code-806", "label-561")
        try:
            item.move_to(BatchedNotebookBundleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedNotebookBundleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_notebook_bundle("code-806", "label-561")
        item.status = BatchedNotebookBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedNotebookBundleStatus.IDLE)


class MemoryBatchedNotebookBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_notebook_bundle_store()
        item = new_batched_notebook_bundle("code-806", "label-561")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
