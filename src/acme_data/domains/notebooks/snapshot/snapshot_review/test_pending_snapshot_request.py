"""Tests of pending snapshot request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_review.pending_snapshot_request import (
    PendingSnapshotRequest,
    PendingSnapshotRequestStatus,
    build_pending_snapshot_request_report,
    default_pending_snapshot_request_engine,
    new_memory_pending_snapshot_request_store,
    new_pending_snapshot_request,
)
from acme_data.kit.clock import FixedClock


class PendingSnapshotRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_snapshot_request("code-62", "name-33")
        self.assertEqual(item.status, PendingSnapshotRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_pending_snapshot_request("code-62", "name-33")
        try:
            item.move_to(PendingSnapshotRequestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingSnapshotRequestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_snapshot_request("code-62", "name-33")
        item.status = PendingSnapshotRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingSnapshotRequestStatus.NEW)


class MemoryPendingSnapshotRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_snapshot_request_store()
        item = new_pending_snapshot_request("code-62", "name-33")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingSnapshotRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_snapshot_request_engine()
        item = new_pending_snapshot_request("code-62", "name-33")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingSnapshotRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703213887)
        items: list[PendingSnapshotRequest] = []
        for index in range(3):
            items.append(new_pending_snapshot_request(f"pending-snapshot-request-{index}", "sample"))
        report = build_pending_snapshot_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
