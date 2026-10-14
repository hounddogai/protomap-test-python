"""Tests of idle cluster snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.claim.idle_cluster_snapshot import (
    IdleClusterSnapshotStatus,
    new_idle_cluster_snapshot,
    new_memory_idle_cluster_snapshot_store,
    to_idle_cluster_snapshot_view,
    to_idle_cluster_snapshot_views,
)


class IdleClusterSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_idle_cluster_snapshot("code-95", "name-367")
        self.assertEqual(item.status, IdleClusterSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_idle_cluster_snapshot("code-95", "name-367")
        try:
            item.move_to(IdleClusterSnapshotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterSnapshotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_idle_cluster_snapshot("code-95", "name-367")
        item.status = IdleClusterSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterSnapshotStatus.DRAFT)


class MemoryIdleClusterSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_snapshot_store()
        item = new_idle_cluster_snapshot("code-95", "name-367")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_snapshot("code-95", "name-367")
        view = to_idle_cluster_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_snapshot_views([item, item])), 2, "views")
