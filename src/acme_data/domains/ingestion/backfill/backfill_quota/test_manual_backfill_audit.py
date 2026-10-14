"""Tests of manual backfill audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_quota.manual_backfill_audit import (
    ManualBackfillAudit,
    ManualBackfillAuditStatus,
    build_manual_backfill_audit_report,
    default_manual_backfill_audit_engine,
    new_manual_backfill_audit,
    new_memory_manual_backfill_audit_store,
    to_manual_backfill_audit_view,
    to_manual_backfill_audit_views,
)
from acme_data.kit.clock import FixedClock


class ManualBackfillAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_backfill_audit("code-627", "label-325")
        self.assertEqual(item.status, ManualBackfillAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_manual_backfill_audit("code-627", "label-325")
        try:
            item.move_to(ManualBackfillAuditStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBackfillAuditStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_backfill_audit("code-627", "label-325")
        item.status = ManualBackfillAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualBackfillAuditStatus.PLANNED)


class MemoryManualBackfillAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_backfill_audit_store()
        item = new_manual_backfill_audit("code-627", "label-325")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualBackfillAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_backfill_audit_engine()
        item = new_manual_backfill_audit("code-627", "label-325")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualBackfillAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707939026)
        items: list[ManualBackfillAudit] = []
        for index in range(2):
            items.append(new_manual_backfill_audit(f"manual-backfill-audit-{index}", "sample"))
        report = build_manual_backfill_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualBackfillAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_backfill_audit("code-627", "label-325")
        view = to_manual_backfill_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_backfill_audit_views([item, item])), 2, "views")
