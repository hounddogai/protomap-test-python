"""Tests of regional audit target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.default_audit_manifest.regional_audit_target import (
    RegionalAuditTargetStatus,
    default_regional_audit_target_engine,
    new_memory_regional_audit_target_store,
    new_regional_audit_target,
    to_regional_audit_target_view,
    to_regional_audit_target_views,
)


class RegionalAuditTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_audit_target("code-403", "name-152")
        self.assertEqual(item.status, RegionalAuditTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_regional_audit_target("code-403", "name-152")
        try:
            item.move_to(RegionalAuditTargetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAuditTargetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_audit_target("code-403", "name-152")
        item.status = RegionalAuditTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAuditTargetStatus.IDLE)


class MemoryRegionalAuditTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_audit_target_store()
        item = new_regional_audit_target("code-403", "name-152")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalAuditTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_audit_target_engine()
        item = new_regional_audit_target("code-403", "name-152")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalAuditTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_audit_target("code-403", "name-152")
        view = to_regional_audit_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_audit_target_views([item, item])), 2, "views")
