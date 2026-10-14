"""Tests of legacy idle cluster audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_bundle.legacy_idle_cluster_audit import (
    LegacyIdleClusterAuditStatus,
    default_legacy_idle_cluster_audit_engine,
    new_legacy_idle_cluster_audit,
    new_memory_legacy_idle_cluster_audit_store,
    to_legacy_idle_cluster_audit_view,
    to_legacy_idle_cluster_audit_views,
)


class LegacyIdleClusterAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_idle_cluster_audit("code-158", "label-234")
        self.assertEqual(item.status, LegacyIdleClusterAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_idle_cluster_audit("code-158", "label-234")
        try:
            item.move_to(LegacyIdleClusterAuditStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyIdleClusterAuditStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_idle_cluster_audit("code-158", "label-234")
        item.status = LegacyIdleClusterAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyIdleClusterAuditStatus.PLANNED)


class MemoryLegacyIdleClusterAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_idle_cluster_audit_store()
        item = new_legacy_idle_cluster_audit("code-158", "label-234")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyIdleClusterAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_idle_cluster_audit_engine()
        item = new_legacy_idle_cluster_audit("code-158", "label-234")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyIdleClusterAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_idle_cluster_audit("code-158", "label-234")
        view = to_legacy_idle_cluster_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_idle_cluster_audit_views([item, item])), 2, "views")
