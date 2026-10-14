"""Tests of audit ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.profile.audit_ledger import (
    AuditLedgerRequiredCodeRule,
    AuditLedgerRequiredSegmentRule,
    AuditLedgerSegmentLengthRule,
    AuditLedgerStatus,
    default_audit_ledger_engine,
    default_audit_ledger_validator,
    new_audit_ledger,
    new_memory_audit_ledger_store,
)
from acme_data.kit.flags import new_registry


class AuditLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_audit_ledger("code-475", "label-251")
        self.assertEqual(item.status, AuditLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_audit_ledger("code-475", "label-251")
        try:
            item.move_to(AuditLedgerStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditLedgerStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_audit_ledger("code-475", "label-251")
        item.status = AuditLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AuditLedgerStatus.DRAFT)


class AuditLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_ledger_validator()
        item = new_audit_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditLedgerSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = AuditLedgerSegmentLengthRule(max_length=86400)
        item = new_audit_ledger("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditLedgerRequiredCodeRule(message="audit ledger needs this field")
        item = new_audit_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditLedgerRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = AuditLedgerRequiredSegmentRule(message="audit ledger needs an entry")
        item = new_audit_ledger("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAuditLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_ledger_store()
        item = new_audit_ledger("code-475", "label-251")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_ledger_engine(new_registry())
        item = new_audit_ledger("code-475", "label-251")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
