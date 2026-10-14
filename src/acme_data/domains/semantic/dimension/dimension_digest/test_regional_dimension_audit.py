"""Tests of regional dimension audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_digest.regional_dimension_audit import (
    RegionalDimensionAudit,
    RegionalDimensionAuditStatus,
    build_regional_dimension_audit_report,
    new_memory_regional_dimension_audit_store,
    new_regional_dimension_audit,
    to_regional_dimension_audit_view,
    to_regional_dimension_audit_views,
)
from acme_data.kit.clock import FixedClock


class RegionalDimensionAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_dimension_audit("code-888", "label-678")
        self.assertEqual(item.status, RegionalDimensionAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_regional_dimension_audit("code-888", "label-678")
        try:
            item.move_to(RegionalDimensionAuditStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalDimensionAuditStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_dimension_audit("code-888", "label-678")
        item.status = RegionalDimensionAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalDimensionAuditStatus.DRAFT)


class MemoryRegionalDimensionAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_dimension_audit_store()
        item = new_regional_dimension_audit("code-888", "label-678")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalDimensionAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703960244)
        items: list[RegionalDimensionAudit] = []
        for index in range(2):
            items.append(new_regional_dimension_audit(f"regional-dimension-audit-{index}", "sample"))
        report = build_regional_dimension_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalDimensionAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_dimension_audit("code-888", "label-678")
        view = to_regional_dimension_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_dimension_audit_views([item, item])), 2, "views")
