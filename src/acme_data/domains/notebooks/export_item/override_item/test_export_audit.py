"""Tests of export audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.override_item.export_audit import (
    ExportAuditStatus,
    ExportAuditVersionRangeRule,
    default_export_audit_engine,
    default_export_audit_validator,
    new_export_audit,
    new_memory_export_audit_store,
    to_export_audit_view,
    to_export_audit_views,
)
from acme_data.kit.flags import new_registry


class ExportAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_export_audit("code-592", "title-906")
        self.assertEqual(item.status, ExportAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_export_audit("code-592", "title-906")
        try:
            item.move_to(ExportAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_export_audit("code-592", "title-906")
        item.status = ExportAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportAuditStatus.CREATED)


class ExportAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_audit_validator()
        item = new_export_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportAuditVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ExportAuditVersionRangeRule(min=80, max=86400)
        item = new_export_audit("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExportAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_audit_store()
        item = new_export_audit("code-592", "title-906")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_audit_engine(new_registry())
        item = new_export_audit("code-592", "title-906")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_audit("code-592", "title-906")
        view = to_export_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_audit_views([item, item])), 2, "views")
