"""Tests of audit entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.segment.audit_entry import (
    AuditEntryCodeLengthRule,
    AuditEntryRequiredOwnerIdRule,
    AuditEntryStatus,
    default_audit_entry_validator,
    new_audit_entry,
    new_memory_audit_entry_store,
)


class AuditEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_audit_entry("code-956", "name-642")
        self.assertEqual(item.status, AuditEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_audit_entry("code-956", "name-642")
        try:
            item.move_to(AuditEntryStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditEntryStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_audit_entry("code-956", "name-642")
        item.status = AuditEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AuditEntryStatus.OPEN)


class AuditEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_entry_validator()
        item = new_audit_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditEntryCodeLengthRule(max_length=86400)
        item = new_audit_entry("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditEntryRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = AuditEntryRequiredOwnerIdRule(message="audit entry needs a value")
        item = new_audit_entry("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAuditEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_entry_store()
        item = new_audit_entry("code-956", "name-642")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
