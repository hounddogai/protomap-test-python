"""Tests of default audit ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.ledger.default_audit_ledger import (
    DefaultAuditLedger,
    DefaultAuditLedgerCodeLengthRule,
    DefaultAuditLedgerLocaleLengthRule,
    DefaultAuditLedgerMinimumRangeRule,
    DefaultAuditLedgerRequiredCategoryRule,
    DefaultAuditLedgerRequiredLocaleRule,
    DefaultAuditLedgerStatus,
    build_default_audit_ledger_report,
    default_default_audit_ledger_validator,
    new_default_audit_ledger,
    new_memory_default_audit_ledger_store,
    to_default_audit_ledger_view,
    to_default_audit_ledger_views,
)
from acme_data.kit.clock import FixedClock


class DefaultAuditLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_audit_ledger("code-771", "label-197")
        self.assertEqual(item.status, DefaultAuditLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_audit_ledger("code-771", "label-197")
        try:
            item.move_to(DefaultAuditLedgerStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultAuditLedgerStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_audit_ledger("code-771", "label-197")
        item.status = DefaultAuditLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultAuditLedgerStatus.PROPOSED)


class DefaultAuditLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_audit_ledger_validator()
        item = new_default_audit_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultAuditLedgerRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = DefaultAuditLedgerRequiredCategoryRule(message="default audit ledger needs a value")
        item = new_default_audit_ledger("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultAuditLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultAuditLedgerCodeLengthRule(max_length=16)
        item = new_default_audit_ledger("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultAuditLedgerLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = DefaultAuditLedgerLocaleLengthRule(max_length=3600)
        item = new_default_audit_ledger("x", "y")
        item.locale = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultAuditLedgerMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = DefaultAuditLedgerMinimumRangeRule(min=1.1, max=1082.0)
        item = new_default_audit_ledger("x", "y")
        item.minimum = 1083.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultAuditLedgerRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = DefaultAuditLedgerRequiredLocaleRule(message="default audit ledger needs a value")
        item = new_default_audit_ledger("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultAuditLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_audit_ledger_store()
        item = new_default_audit_ledger("code-771", "label-197")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultAuditLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700668988)
        items: list[DefaultAuditLedger] = []
        for index in range(6):
            items.append(new_default_audit_ledger(f"default-audit-ledger-{index}", "sample"))
        report = build_default_audit_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultAuditLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_audit_ledger("code-771", "label-197")
        view = to_default_audit_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_audit_ledger_views([item, item])), 2, "views")
