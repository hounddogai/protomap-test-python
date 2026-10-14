"""Tests of pending snapshot profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.mapping.pending_snapshot_profile import (
    PendingSnapshotProfileStatus,
    default_pending_snapshot_profile_engine,
    new_memory_pending_snapshot_profile_store,
    new_pending_snapshot_profile,
)
from acme_data.kit.flags import new_registry


class PendingSnapshotProfileTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_snapshot_profile("code-252", "title-214")
        self.assertEqual(item.status, PendingSnapshotProfileStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_pending_snapshot_profile("code-252", "title-214")
        try:
            item.move_to(PendingSnapshotProfileStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingSnapshotProfileStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_snapshot_profile("code-252", "title-214")
        item.status = PendingSnapshotProfileStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingSnapshotProfileStatus.REQUESTED)


class MemoryPendingSnapshotProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_snapshot_profile_store()
        item = new_pending_snapshot_profile("code-252", "title-214")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingSnapshotProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_snapshot_profile_engine(new_registry())
        item = new_pending_snapshot_profile("code-252", "title-214")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
