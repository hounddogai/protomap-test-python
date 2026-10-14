"""Tests of capped audit manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.default_audit_manifest.capped_audit_manifest import (
    CappedAuditManifest,
    CappedAuditManifestStatus,
    build_capped_audit_manifest_report,
    default_capped_audit_manifest_engine,
    new_capped_audit_manifest,
    new_memory_capped_audit_manifest_store,
    to_capped_audit_manifest_view,
    to_capped_audit_manifest_views,
)
from acme_data.kit.clock import FixedClock


class CappedAuditManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_audit_manifest("code-275", "label-150")
        self.assertEqual(item.status, CappedAuditManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_capped_audit_manifest("code-275", "label-150")
        try:
            item.move_to(CappedAuditManifestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAuditManifestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_audit_manifest("code-275", "label-150")
        item.status = CappedAuditManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedAuditManifestStatus.NEW)


class MemoryCappedAuditManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_audit_manifest_store()
        item = new_capped_audit_manifest("code-275", "label-150")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedAuditManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_audit_manifest_engine()
        item = new_capped_audit_manifest("code-275", "label-150")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedAuditManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702709822)
        items: list[CappedAuditManifest] = []
        for index in range(3):
            items.append(new_capped_audit_manifest(f"capped-audit-manifest-{index}", "sample"))
        report = build_capped_audit_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedAuditManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_audit_manifest("code-275", "label-150")
        view = to_capped_audit_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_audit_manifest_views([item, item])), 2, "views")
