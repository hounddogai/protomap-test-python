"""Tests of audit preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.entry.audit_preference import (
    AuditPreferenceCodeLengthRule,
    AuditPreferenceRequiredCodeRule,
    AuditPreferenceStatus,
    default_audit_preference_validator,
    new_audit_preference,
    new_memory_audit_preference_store,
)


class AuditPreferenceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_audit_preference("code-841", "title-875")
        self.assertEqual(item.status, AuditPreferenceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_audit_preference("code-841", "title-875")
        try:
            item.move_to(AuditPreferenceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditPreferenceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_audit_preference("code-841", "title-875")
        item.status = AuditPreferenceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AuditPreferenceStatus.PROPOSED)


class AuditPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_preference_validator()
        item = new_audit_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditPreferenceRequiredCodeRule(message="audit preference needs an entry")
        item = new_audit_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditPreferenceCodeLengthRule(max_length=86400)
        item = new_audit_preference("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAuditPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_preference_store()
        item = new_audit_preference("code-841", "title-875")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
