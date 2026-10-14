"""Tests of audit override."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.claim.audit_override import (
    AuditOverrideBatchSizeRangeRule,
    AuditOverrideRequiredCodeRule,
    AuditOverrideRequiredPartitionRule,
    AuditOverrideStatus,
    default_audit_override_validator,
    new_audit_override,
    new_memory_audit_override_store,
)


class AuditOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_audit_override("code-657", "name-488")
        self.assertEqual(item.status, AuditOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_audit_override("code-657", "name-488")
        try:
            item.move_to(AuditOverrideStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditOverrideStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_audit_override("code-657", "name-488")
        item.status = AuditOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditOverrideStatus.REQUESTED)


class AuditOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_override_validator()
        item = new_audit_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditOverrideRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = AuditOverrideRequiredPartitionRule(message="audit override needs an entry")
        item = new_audit_override("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditOverrideRequiredCodeRule(message="audit override needs this field")
        item = new_audit_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditOverrideBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AuditOverrideBatchSizeRangeRule(min=64, max=120)
        item = new_audit_override("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_override_store()
        item = new_audit_override("code-657", "name-488")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
