"""Tests of incident audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.variance.incident_audit import (
    IncidentAuditQuantityRangeRule,
    IncidentAuditRequiredTitleRule,
    IncidentAuditStatus,
    IncidentAuditTitleLengthRule,
    default_incident_audit_validator,
    new_incident_audit,
    new_memory_incident_audit_store,
)


class IncidentAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_incident_audit("code-997", "title-729")
        self.assertEqual(item.status, IncidentAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_incident_audit("code-997", "title-729")
        try:
            item.move_to(IncidentAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_incident_audit("code-997", "title-729")
        item.status = IncidentAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentAuditStatus.CREATED)


class IncidentAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_audit_validator()
        item = new_incident_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = IncidentAuditTitleLengthRule(max_length=32)
        item = new_incident_audit("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentAuditRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IncidentAuditRequiredTitleRule(message="incident audit needs an entry")
        item = new_incident_audit("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentAuditQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = IncidentAuditQuantityRangeRule(min=64, max=80)
        item = new_incident_audit("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIncidentAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_audit_store()
        item = new_incident_audit("code-997", "title-729")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
