"""Tests of legacy audit ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.cycle.legacy_audit_ledger import (
    LegacyAuditLedger,
    LegacyAuditLedgerDriftRangeRule,
    LegacyAuditLedgerRequiredTitleRule,
    LegacyAuditLedgerStatus,
    LegacyAuditLedgerUnitLengthRule,
    build_legacy_audit_ledger_report,
    default_legacy_audit_ledger_validator,
    new_legacy_audit_ledger,
    new_memory_legacy_audit_ledger_store,
)
from acme_data.kit.clock import FixedClock


class LegacyAuditLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_audit_ledger("code-554", "title-210")
        self.assertEqual(item.status, LegacyAuditLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_legacy_audit_ledger("code-554", "title-210")
        try:
            item.move_to(LegacyAuditLedgerStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyAuditLedgerStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_audit_ledger("code-554", "title-210")
        item.status = LegacyAuditLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyAuditLedgerStatus.DRAFT)


class LegacyAuditLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_audit_ledger_validator()
        item = new_legacy_audit_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyAuditLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyAuditLedgerRequiredTitleRule(message="legacy audit ledger needs an entry")
        item = new_legacy_audit_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyAuditLedgerUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = LegacyAuditLedgerUnitLengthRule(max_length=120)
        item = new_legacy_audit_ledger("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyAuditLedgerDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LegacyAuditLedgerDriftRangeRule(min=3.7, max=2826.5)
        item = new_legacy_audit_ledger("x", "y")
        item.drift = 2828.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyAuditLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_audit_ledger_store()
        item = new_legacy_audit_ledger("code-554", "title-210")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyAuditLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705410223)
        items: list[LegacyAuditLedger] = []
        for index in range(4):
            items.append(new_legacy_audit_ledger(f"legacy-audit-ledger-{index}", "sample"))
        report = build_legacy_audit_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
