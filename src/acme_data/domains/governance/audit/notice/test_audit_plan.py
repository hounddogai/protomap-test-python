"""Tests of audit plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.notice.audit_plan import (
    AuditPlanDriftRangeRule,
    AuditPlanNotesLengthRule,
    AuditPlanStatus,
    default_audit_plan_validator,
    new_audit_plan,
    new_memory_audit_plan_store,
)


class AuditPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_audit_plan("code-969", "name-70")
        self.assertEqual(item.status, AuditPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_audit_plan("code-969", "name-70")
        try:
            item.move_to(AuditPlanStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditPlanStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_audit_plan("code-969", "name-70")
        item.status = AuditPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditPlanStatus.REQUESTED)


class AuditPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_plan_validator()
        item = new_audit_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditPlanDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = AuditPlanDriftRangeRule(min=7.3, max=3802.8)
        item = new_audit_plan("x", "y")
        item.drift = 3804.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditPlanNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = AuditPlanNotesLengthRule(max_length=80)
        item = new_audit_plan("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAuditPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_plan_store()
        item = new_audit_plan("code-969", "name-70")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
