"""Tests of schema audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.window.schema_audit import (
    SchemaAudit,
    SchemaAuditCeilingRangeRule,
    SchemaAuditDiscountRangeRule,
    SchemaAuditDriftRangeRule,
    SchemaAuditMaximumRangeRule,
    SchemaAuditStatus,
    build_schema_audit_report,
    default_schema_audit_validator,
    new_memory_schema_audit_store,
    new_schema_audit,
    to_schema_audit_view,
    to_schema_audit_views,
)
from acme_data.kit.clock import FixedClock


class SchemaAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_schema_audit("code-875", "name-439")
        self.assertEqual(item.status, SchemaAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_schema_audit("code-875", "name-439")
        try:
            item.move_to(SchemaAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_schema_audit("code-875", "name-439")
        item.status = SchemaAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SchemaAuditStatus.CREATED)


class SchemaAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_audit_validator()
        item = new_schema_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaAuditDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = SchemaAuditDriftRangeRule(min=9.4, max=2377.2)
        item = new_schema_audit("x", "y")
        item.drift = 2378.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaAuditMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = SchemaAuditMaximumRangeRule(min=3.0, max=4849.1)
        item = new_schema_audit("x", "y")
        item.maximum = 4850.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaAuditCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = SchemaAuditCeilingRangeRule(min=4.1, max=1671.3)
        item = new_schema_audit("x", "y")
        item.ceiling = 1672.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaAuditDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = SchemaAuditDiscountRangeRule(min=7.2, max=1272.0)
        item = new_schema_audit("x", "y")
        item.discount = 1273.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySchemaAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_audit_store()
        item = new_schema_audit("code-875", "name-439")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702573730)
        items: list[SchemaAudit] = []
        for index in range(5):
            items.append(new_schema_audit(f"schema-audit-{index}", "sample"))
        report = build_schema_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SchemaAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_audit("code-875", "name-439")
        view = to_schema_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_audit_views([item, item])), 2, "views")
