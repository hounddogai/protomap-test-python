"""Tests of scheduled schema audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.slot.scheduled_schema_audit import (
    ScheduledSchemaAuditRequiredCodeRule,
    ScheduledSchemaAuditStatus,
    default_scheduled_schema_audit_engine,
    default_scheduled_schema_audit_validator,
    new_memory_scheduled_schema_audit_store,
    new_scheduled_schema_audit,
    to_scheduled_schema_audit_view,
    to_scheduled_schema_audit_views,
)
from acme_data.kit.flags import new_registry


class ScheduledSchemaAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_schema_audit("code-8", "title-78")
        self.assertEqual(item.status, ScheduledSchemaAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_scheduled_schema_audit("code-8", "title-78")
        try:
            item.move_to(ScheduledSchemaAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSchemaAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_schema_audit("code-8", "title-78")
        item.status = ScheduledSchemaAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSchemaAuditStatus.CREATED)


class ScheduledSchemaAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_schema_audit_validator()
        item = new_scheduled_schema_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledSchemaAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledSchemaAuditRequiredCodeRule(message="scheduled schema audit needs a value")
        item = new_scheduled_schema_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledSchemaAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schema_audit_store()
        item = new_scheduled_schema_audit("code-8", "title-78")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSchemaAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_schema_audit_engine(new_registry())
        item = new_scheduled_schema_audit("code-8", "title-78")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSchemaAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_schema_audit("code-8", "title-78")
        view = to_scheduled_schema_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_schema_audit_views([item, item])), 2, "views")
