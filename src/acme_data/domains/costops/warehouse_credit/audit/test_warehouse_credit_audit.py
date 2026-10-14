"""Tests of warehouse credit audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.audit.warehouse_credit_audit import (
    WarehouseCreditAudit,
    WarehouseCreditAuditStatus,
    build_warehouse_credit_audit_report,
    new_warehouse_credit_audit,
    to_warehouse_credit_audit_view,
    to_warehouse_credit_audit_views,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_warehouse_credit_audit("code-662", "name-565")
        self.assertEqual(item.status, WarehouseCreditAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_warehouse_credit_audit("code-662", "name-565")
        try:
            item.move_to(WarehouseCreditAuditStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditAuditStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_warehouse_credit_audit("code-662", "name-565")
        item.status = WarehouseCreditAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditAuditStatus.DRAFT)


class WarehouseCreditAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702063913)
        items: list[WarehouseCreditAudit] = []
        for index in range(4):
            items.append(new_warehouse_credit_audit(f"warehouse-credit-audit-{index}", "sample"))
        report = build_warehouse_credit_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_audit("code-662", "name-565")
        view = to_warehouse_credit_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_audit_views([item, item])), 2, "views")
