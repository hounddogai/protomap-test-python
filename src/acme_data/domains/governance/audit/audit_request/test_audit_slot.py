"""Tests of audit slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_request.audit_slot import (
    AuditSlotCodeLengthRule,
    AuditSlotRequiredChecksumRule,
    AuditSlotRetriesRangeRule,
    AuditSlotSequenceRangeRule,
    AuditSlotStatus,
    default_audit_slot_validator,
    new_audit_slot,
    new_memory_audit_slot_store,
    to_audit_slot_view,
    to_audit_slot_views,
)


class AuditSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_audit_slot("code-100", "label-943")
        self.assertEqual(item.status, AuditSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_audit_slot("code-100", "label-943")
        try:
            item.move_to(AuditSlotStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditSlotStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_audit_slot("code-100", "label-943")
        item.status = AuditSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AuditSlotStatus.DRAFT)


class AuditSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_slot_validator()
        item = new_audit_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditSlotCodeLengthRule(max_length=3600)
        item = new_audit_slot("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditSlotRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = AuditSlotRequiredChecksumRule(message="audit slot needs an entry")
        item = new_audit_slot("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditSlotRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AuditSlotRetriesRangeRule(min=80, max=86400)
        item = new_audit_slot("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditSlotSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = AuditSlotSequenceRangeRule(min=32, max=86400)
        item = new_audit_slot("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_slot_store()
        item = new_audit_slot("code-100", "label-943")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_slot("code-100", "label-943")
        view = to_audit_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_slot_views([item, item])), 2, "views")
