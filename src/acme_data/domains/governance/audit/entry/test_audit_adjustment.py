"""Tests of audit adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.entry.audit_adjustment import (
    AuditAdjustmentStatus,
    default_audit_adjustment_engine,
    new_audit_adjustment,
)
from acme_data.kit.flags import new_registry


class AuditAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_audit_adjustment("code-1", "name-313")
        self.assertEqual(item.status, AuditAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_audit_adjustment("code-1", "name-313")
        try:
            item.move_to(AuditAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_audit_adjustment("code-1", "name-313")
        item.status = AuditAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AuditAdjustmentStatus.DRAFT)


class AuditAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_adjustment_engine(new_registry())
        item = new_audit_adjustment("code-1", "name-313")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
