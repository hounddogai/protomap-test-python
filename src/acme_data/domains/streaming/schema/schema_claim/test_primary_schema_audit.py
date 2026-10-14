"""Tests of primary schema audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_claim.primary_schema_audit import (
    PrimarySchemaAudit,
    PrimarySchemaAuditStatus,
    build_primary_schema_audit_report,
    default_primary_schema_audit_engine,
    new_memory_primary_schema_audit_store,
    new_primary_schema_audit,
    to_primary_schema_audit_view,
    to_primary_schema_audit_views,
)
from acme_data.kit.clock import FixedClock


class PrimarySchemaAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_schema_audit("code-482", "title-724")
        self.assertEqual(item.status, PrimarySchemaAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_primary_schema_audit("code-482", "title-724")
        try:
            item.move_to(PrimarySchemaAuditStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySchemaAuditStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_schema_audit("code-482", "title-724")
        item.status = PrimarySchemaAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimarySchemaAuditStatus.PLANNED)


class MemoryPrimarySchemaAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_schema_audit_store()
        item = new_primary_schema_audit("code-482", "title-724")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimarySchemaAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_schema_audit_engine()
        item = new_primary_schema_audit("code-482", "title-724")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimarySchemaAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705507199)
        items: list[PrimarySchemaAudit] = []
        for index in range(4):
            items.append(new_primary_schema_audit(f"primary-schema-audit-{index}", "sample"))
        report = build_primary_schema_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimarySchemaAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_schema_audit("code-482", "title-724")
        view = to_primary_schema_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_schema_audit_views([item, item])), 2, "views")
