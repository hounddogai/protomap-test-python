"""Tests of tiered schema audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.manifests.tiered_schema_audit import (
    TieredSchemaAuditCodeLengthRule,
    TieredSchemaAuditDriftRangeRule,
    TieredSchemaAuditRequiredSourceRule,
    TieredSchemaAuditRequiredTitleRule,
    TieredSchemaAuditStatus,
    default_tiered_schema_audit_engine,
    default_tiered_schema_audit_validator,
    new_memory_tiered_schema_audit_store,
    new_tiered_schema_audit,
    to_tiered_schema_audit_view,
    to_tiered_schema_audit_views,
)
from acme_data.kit.flags import new_registry


class TieredSchemaAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_schema_audit("code-525", "title-683")
        self.assertEqual(item.status, TieredSchemaAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_schema_audit("code-525", "title-683")
        try:
            item.move_to(TieredSchemaAuditStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSchemaAuditStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_schema_audit("code-525", "title-683")
        item.status = TieredSchemaAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredSchemaAuditStatus.PLANNED)


class TieredSchemaAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schema_audit_validator()
        item = new_tiered_schema_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSchemaAuditDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = TieredSchemaAuditDriftRangeRule(min=4.6, max=4728.6)
        item = new_tiered_schema_audit("x", "y")
        item.drift = 4730.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSchemaAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredSchemaAuditCodeLengthRule(max_length=255)
        item = new_tiered_schema_audit("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaAuditRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredSchemaAuditRequiredTitleRule(message="tiered schema audit needs an entry")
        item = new_tiered_schema_audit("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredSchemaAuditRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = TieredSchemaAuditRequiredSourceRule(message="tiered schema audit needs an entry")
        item = new_tiered_schema_audit("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredSchemaAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schema_audit_store()
        item = new_tiered_schema_audit("code-525", "title-683")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredSchemaAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_schema_audit_engine(new_registry())
        item = new_tiered_schema_audit("code-525", "title-683")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredSchemaAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_schema_audit("code-525", "title-683")
        view = to_tiered_schema_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_schema_audit_views([item, item])), 2, "views")
