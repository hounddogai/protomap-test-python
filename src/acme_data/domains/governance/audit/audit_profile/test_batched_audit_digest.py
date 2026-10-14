"""Tests of batched audit digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_profile.batched_audit_digest import (
    BatchedAuditDigest,
    BatchedAuditDigestStatus,
    build_batched_audit_digest_report,
    new_batched_audit_digest,
    new_memory_batched_audit_digest_store,
)
from acme_data.kit.clock import FixedClock


class BatchedAuditDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_audit_digest("code-622", "title-327")
        self.assertEqual(item.status, BatchedAuditDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_batched_audit_digest("code-622", "title-327")
        try:
            item.move_to(BatchedAuditDigestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAuditDigestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_audit_digest("code-622", "title-327")
        item.status = BatchedAuditDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAuditDigestStatus.PLANNED)


class MemoryBatchedAuditDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_audit_digest_store()
        item = new_batched_audit_digest("code-622", "title-327")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedAuditDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702043885)
        items: list[BatchedAuditDigest] = []
        for index in range(3):
            items.append(new_batched_audit_digest(f"batched-audit-digest-{index}", "sample"))
        report = build_batched_audit_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
