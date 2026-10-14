"""Tests of snapshot preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.preference.snapshot_preference import (
    SnapshotPreferenceStatus,
    new_memory_snapshot_preference_store,
    new_snapshot_preference,
)


class SnapshotPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_snapshot_preference("code-160", "label-665")
        self.assertEqual(item.status, SnapshotPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_snapshot_preference("code-160", "label-665")
        try:
            item.move_to(SnapshotPreferenceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotPreferenceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_snapshot_preference("code-160", "label-665")
        item.status = SnapshotPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotPreferenceStatus.OPEN)


class MemorySnapshotPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_preference_store()
        item = new_snapshot_preference("code-160", "label-665")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
