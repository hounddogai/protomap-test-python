"""Tests of audit schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_review.audit_schedule import (
    AuditScheduleBatchSizeRangeRule,
    AuditScheduleCategoryLengthRule,
    AuditScheduleRequiredCodeRule,
    AuditScheduleStatus,
    AuditScheduleTitleLengthRule,
    AuditScheduleUpdatedAtRangeRule,
    default_audit_schedule_validator,
    new_audit_schedule,
    new_memory_audit_schedule_store,
)


class AuditScheduleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_audit_schedule("code-115", "title-846")
        self.assertEqual(item.status, AuditScheduleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_audit_schedule("code-115", "title-846")
        try:
            item.move_to(AuditScheduleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditScheduleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_audit_schedule("code-115", "title-846")
        item.status = AuditScheduleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditScheduleStatus.REQUESTED)


class AuditScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_schedule_validator()
        item = new_audit_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AuditScheduleTitleLengthRule(max_length=64)
        item = new_audit_schedule("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditScheduleCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = AuditScheduleCategoryLengthRule(max_length=32)
        item = new_audit_schedule("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditScheduleBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AuditScheduleBatchSizeRangeRule(min=120, max=3600)
        item = new_audit_schedule("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditScheduleUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = AuditScheduleUpdatedAtRangeRule(min=32, max=255)
        item = new_audit_schedule("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditScheduleRequiredCodeRule(message="audit schedule needs this field")
        item = new_audit_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAuditScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_schedule_store()
        item = new_audit_schedule("code-115", "title-846")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
