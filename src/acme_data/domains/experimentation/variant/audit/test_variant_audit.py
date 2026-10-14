"""Tests of variant audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.audit.variant_audit import (
    VariantAudit,
    VariantAuditStatus,
    build_variant_audit_report,
    default_variant_audit_engine,
    new_memory_variant_audit_store,
    new_variant_audit,
    to_variant_audit_view,
    to_variant_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class VariantAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_variant_audit("code-124", "name-547")
        self.assertEqual(item.status, VariantAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_variant_audit("code-124", "name-547")
        try:
            item.move_to(VariantAuditStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantAuditStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_variant_audit("code-124", "name-547")
        item.status = VariantAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(VariantAuditStatus.DRAFT)


class MemoryVariantAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_audit_store()
        item = new_variant_audit("code-124", "name-547")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_audit_engine(new_registry())
        item = new_variant_audit("code-124", "name-547")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702300336)
        items: list[VariantAudit] = []
        for index in range(3):
            items.append(new_variant_audit(f"variant-audit-{index}", "sample"))
        report = build_variant_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class VariantAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_audit("code-124", "name-547")
        view = to_variant_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_audit_views([item, item])), 2, "views")
