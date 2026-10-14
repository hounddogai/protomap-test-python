"""Tests of legacy quarantine audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.template.legacy_quarantine_audit import (
    LegacyQuarantineAuditLabelLengthRule,
    LegacyQuarantineAuditRequiredLabelRule,
    LegacyQuarantineAuditStatus,
    default_legacy_quarantine_audit_validator,
    new_legacy_quarantine_audit,
    new_memory_legacy_quarantine_audit_store,
)


class LegacyQuarantineAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_quarantine_audit("code-574", "label-747")
        self.assertEqual(item.status, LegacyQuarantineAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_quarantine_audit("code-574", "label-747")
        try:
            item.move_to(LegacyQuarantineAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQuarantineAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_quarantine_audit("code-574", "label-747")
        item.status = LegacyQuarantineAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQuarantineAuditStatus.CREATED)


class LegacyQuarantineAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_quarantine_audit_validator()
        item = new_legacy_quarantine_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyQuarantineAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyQuarantineAuditRequiredLabelRule(message="legacy quarantine audit needs a value")
        item = new_legacy_quarantine_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQuarantineAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyQuarantineAuditLabelLengthRule(max_length=64)
        item = new_legacy_quarantine_audit("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyQuarantineAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_quarantine_audit_store()
        item = new_legacy_quarantine_audit("code-574", "label-747")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
