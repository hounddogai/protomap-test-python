"""Tests of classification snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.snapshot.classification_snapshot import (
    ClassificationSnapshotStatus,
    new_classification_snapshot,
    new_memory_classification_snapshot_store,
)


class ClassificationSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_classification_snapshot("code-183", "title-67")
        self.assertEqual(item.status, ClassificationSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_classification_snapshot("code-183", "title-67")
        try:
            item.move_to(ClassificationSnapshotStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationSnapshotStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_classification_snapshot("code-183", "title-67")
        item.status = ClassificationSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationSnapshotStatus.NEW)


class MemoryClassificationSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_snapshot_store()
        item = new_classification_snapshot("code-183", "title-67")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
