"""Tests of pending feature view record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.global_view_quota.pending_feature_view_record import (
    PendingFeatureViewRecordStatus,
    new_memory_pending_feature_view_record_store,
    new_pending_feature_view_record,
)


class PendingFeatureViewRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_feature_view_record("code-421", "name-121")
        self.assertEqual(item.status, PendingFeatureViewRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_pending_feature_view_record("code-421", "name-121")
        try:
            item.move_to(PendingFeatureViewRecordStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingFeatureViewRecordStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_feature_view_record("code-421", "name-121")
        item.status = PendingFeatureViewRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingFeatureViewRecordStatus.PLANNED)


class MemoryPendingFeatureViewRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_feature_view_record_store()
        item = new_pending_feature_view_record("code-421", "name-121")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
