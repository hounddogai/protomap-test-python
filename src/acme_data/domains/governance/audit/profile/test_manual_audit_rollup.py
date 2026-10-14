"""Tests of manual audit rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.profile.manual_audit_rollup import (
    ManualAuditRollupStatus,
    default_manual_audit_rollup_engine,
    new_manual_audit_rollup,
    to_manual_audit_rollup_view,
    to_manual_audit_rollup_views,
)
from acme_data.kit.flags import new_registry


class ManualAuditRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_audit_rollup("code-718", "name-298")
        self.assertEqual(item.status, ManualAuditRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_manual_audit_rollup("code-718", "name-298")
        try:
            item.move_to(ManualAuditRollupStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAuditRollupStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_audit_rollup("code-718", "name-298")
        item.status = ManualAuditRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualAuditRollupStatus.PLANNED)


class ManualAuditRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_audit_rollup_engine(new_registry())
        item = new_manual_audit_rollup("code-718", "name-298")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualAuditRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_audit_rollup("code-718", "name-298")
        view = to_manual_audit_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_audit_rollup_views([item, item])), 2, "views")
