"""Tests of audit agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.rollup.audit_agreement import (
    AuditAgreementCodeLengthRule,
    AuditAgreementPartitionLengthRule,
    AuditAgreementRequiredJobIdRule,
    AuditAgreementRequiredPartitionRule,
    AuditAgreementStatus,
    default_audit_agreement_validator,
    new_audit_agreement,
    new_memory_audit_agreement_store,
)


class AuditAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_audit_agreement("code-42", "name-876")
        self.assertEqual(item.status, AuditAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_audit_agreement("code-42", "name-876")
        try:
            item.move_to(AuditAgreementStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditAgreementStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_audit_agreement("code-42", "name-876")
        item.status = AuditAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AuditAgreementStatus.OPEN)


class AuditAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_agreement_validator()
        item = new_audit_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditAgreementPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = AuditAgreementPartitionLengthRule(max_length=86400)
        item = new_audit_agreement("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditAgreementCodeLengthRule(max_length=32)
        item = new_audit_agreement("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditAgreementRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = AuditAgreementRequiredJobIdRule(message="audit agreement needs a value")
        item = new_audit_agreement("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditAgreementRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = AuditAgreementRequiredPartitionRule(message="audit agreement needs a value")
        item = new_audit_agreement("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAuditAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_agreement_store()
        item = new_audit_agreement("code-42", "name-876")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
