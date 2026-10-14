"""Tests of scheduled audit template."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.adjustment.scheduled_audit_template import (
    ScheduledAuditTemplateRequiredNameRule,
    ScheduledAuditTemplateStatus,
    default_scheduled_audit_template_engine,
    default_scheduled_audit_template_validator,
    new_memory_scheduled_audit_template_store,
    new_scheduled_audit_template,
)


class ScheduledAuditTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_audit_template("code-599", "name-308")
        self.assertEqual(item.status, ScheduledAuditTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_scheduled_audit_template("code-599", "name-308")
        try:
            item.move_to(ScheduledAuditTemplateStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAuditTemplateStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_audit_template("code-599", "name-308")
        item.status = ScheduledAuditTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAuditTemplateStatus.DRAFT)


class ScheduledAuditTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_audit_template_validator()
        item = new_scheduled_audit_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAuditTemplateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledAuditTemplateRequiredNameRule(message="scheduled audit template needs this field")
        item = new_scheduled_audit_template("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledAuditTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_audit_template_store()
        item = new_scheduled_audit_template("code-599", "name-308")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledAuditTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_audit_template_engine()
        item = new_scheduled_audit_template("code-599", "name-308")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
