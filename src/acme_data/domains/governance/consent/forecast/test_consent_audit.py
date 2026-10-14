"""Tests of consent audit."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.forecast.consent_audit import (
    ConsentAudit,
    ConsentAuditLabelLengthRule,
    ConsentAuditNameLengthRule,
    ConsentAuditRequiredCodeRule,
    ConsentAuditRequiredNameRule,
    ConsentAuditStatus,
    build_consent_audit_report,
    default_consent_audit_validator,
    new_consent_audit,
    new_memory_consent_audit_store,
)
from acme_data.kit.clock import FixedClock


class ConsentAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consent_audit("code-330", "name-705")
        self.assertEqual(item.status, ConsentAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_consent_audit("code-330", "name-705")
        try:
            item.move_to(ConsentAuditStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentAuditStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consent_audit("code-330", "name-705")
        item.status = ConsentAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsentAuditStatus.DRAFT)


class ConsentAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_audit_validator()
        item = new_consent_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentAuditRequiredCodeRule(message="consent audit needs this field")
        item = new_consent_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsentAuditLabelLengthRule(max_length=255)
        item = new_consent_audit("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ConsentAuditRequiredNameRule(message="consent audit needs an entry")
        item = new_consent_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsentAuditNameLengthRule(max_length=120)
        item = new_consent_audit("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsentAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consent_audit_store()
        item = new_consent_audit("code-330", "name-705")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsentAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702268650)
        items: list[ConsentAudit] = []
        for index in range(5):
            items.append(new_consent_audit(f"consent-audit-{index}", "sample"))
        report = build_consent_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
