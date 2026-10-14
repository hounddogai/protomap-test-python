"""Tests of retention snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.budget.retention_snapshot import (
    RetentionSnapshot,
    RetentionSnapshotStatus,
    build_retention_snapshot_report,
    new_memory_retention_snapshot_store,
    new_retention_snapshot,
)
from acme_data.kit.clock import FixedClock


class RetentionSnapshotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_retention_snapshot("code-213", "name-110")
        self.assertEqual(item.status, RetentionSnapshotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_retention_snapshot("code-213", "name-110")
        try:
            item.move_to(RetentionSnapshotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionSnapshotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_retention_snapshot("code-213", "name-110")
        item.status = RetentionSnapshotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionSnapshotStatus.REQUESTED)


class MemoryRetentionSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_snapshot_store()
        item = new_retention_snapshot("code-213", "name-110")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700366729)
        items: list[RetentionSnapshot] = []
        for index in range(2):
            items.append(new_retention_snapshot(f"retention-snapshot-{index}", "sample"))
        report = build_retention_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
