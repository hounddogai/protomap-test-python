"""Tests of sync run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_entry.sync_run_audit import (
    SyncRunAuditStatus,
    default_sync_run_audit_engine,
    new_memory_sync_run_audit_store,
    new_sync_run_audit,
    to_sync_run_audit_view,
    to_sync_run_audit_views,
)


class SyncRunAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_sync_run_audit("code-914", "label-87")
        self.assertEqual(item.status, SyncRunAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_sync_run_audit("code-914", "label-87")
        try:
            item.move_to(SyncRunAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_sync_run_audit("code-914", "label-87")
        item.status = SyncRunAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunAuditStatus.CREATED)


class MemorySyncRunAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_audit_store()
        item = new_sync_run_audit("code-914", "label-87")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_audit_engine()
        item = new_sync_run_audit("code-914", "label-87")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_audit("code-914", "label-87")
        view = to_sync_run_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_audit_views([item, item])), 2, "views")
