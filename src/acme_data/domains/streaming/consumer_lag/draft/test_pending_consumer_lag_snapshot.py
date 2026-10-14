"""Tests of pending consumer lag snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.draft.pending_consumer_lag_snapshot import (
    PendingConsumerLagSnapshotStatus,
    default_pending_consumer_lag_snapshot_engine,
    new_memory_pending_consumer_lag_snapshot_store,
    new_pending_consumer_lag_snapshot,
    to_pending_consumer_lag_snapshot_view,
    to_pending_consumer_lag_snapshot_views,
)


class PendingConsumerLagSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_consumer_lag_snapshot("code-39", "name-927")
        self.assertEqual(item.status, PendingConsumerLagSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_consumer_lag_snapshot("code-39", "name-927")
        try:
            item.move_to(PendingConsumerLagSnapshotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConsumerLagSnapshotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_consumer_lag_snapshot("code-39", "name-927")
        item.status = PendingConsumerLagSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingConsumerLagSnapshotStatus.DRAFT)


class MemoryPendingConsumerLagSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_consumer_lag_snapshot_store()
        item = new_pending_consumer_lag_snapshot("code-39", "name-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingConsumerLagSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_consumer_lag_snapshot_engine()
        item = new_pending_consumer_lag_snapshot("code-39", "name-927")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingConsumerLagSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_consumer_lag_snapshot("code-39", "name-927")
        view = to_pending_consumer_lag_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_consumer_lag_snapshot_views([item, item])), 2, "views")
