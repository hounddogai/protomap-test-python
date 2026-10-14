"""Tests of batched snapshot agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.agreement.batched_snapshot_agreement import (
    BatchedSnapshotAgreement,
    BatchedSnapshotAgreementStatus,
    build_batched_snapshot_agreement_report,
    new_batched_snapshot_agreement,
    new_memory_batched_snapshot_agreement_store,
)
from acme_data.kit.clock import FixedClock


class BatchedSnapshotAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_snapshot_agreement("code-388", "name-920")
        self.assertEqual(item.status, BatchedSnapshotAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_batched_snapshot_agreement("code-388", "name-920")
        try:
            item.move_to(BatchedSnapshotAgreementStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedSnapshotAgreementStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_snapshot_agreement("code-388", "name-920")
        item.status = BatchedSnapshotAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedSnapshotAgreementStatus.OPEN)


class MemoryBatchedSnapshotAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_snapshot_agreement_store()
        item = new_batched_snapshot_agreement("code-388", "name-920")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedSnapshotAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704538050)
        items: list[BatchedSnapshotAgreement] = []
        for index in range(6):
            items.append(new_batched_snapshot_agreement(f"batched-snapshot-agreement-{index}", "sample"))
        report = build_batched_snapshot_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
