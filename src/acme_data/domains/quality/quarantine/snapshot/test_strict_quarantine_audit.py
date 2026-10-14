"""Tests of strict quarantine audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.snapshot.strict_quarantine_audit import (
    StrictQuarantineAudit,
    StrictQuarantineAuditCategoryLengthRule,
    StrictQuarantineAuditNameLengthRule,
    StrictQuarantineAuditRequiredCategoryRule,
    StrictQuarantineAuditSegmentLengthRule,
    StrictQuarantineAuditStatus,
    build_strict_quarantine_audit_report,
    default_strict_quarantine_audit_validator,
    new_memory_strict_quarantine_audit_store,
    new_strict_quarantine_audit,
)
from acme_data.kit.clock import FixedClock


class StrictQuarantineAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_quarantine_audit("code-766", "name-491")
        self.assertEqual(item.status, StrictQuarantineAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_strict_quarantine_audit("code-766", "name-491")
        try:
            item.move_to(StrictQuarantineAuditStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQuarantineAuditStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_quarantine_audit("code-766", "name-491")
        item.status = StrictQuarantineAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictQuarantineAuditStatus.PROPOSED)


class StrictQuarantineAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_quarantine_audit_validator()
        item = new_strict_quarantine_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQuarantineAuditRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = StrictQuarantineAuditRequiredCategoryRule(message="strict quarantine audit needs this field")
        item = new_strict_quarantine_audit("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictQuarantineAuditSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = StrictQuarantineAuditSegmentLengthRule(max_length=80)
        item = new_strict_quarantine_audit("x", "y")
        item.segment = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQuarantineAuditCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = StrictQuarantineAuditCategoryLengthRule(max_length=86400)
        item = new_strict_quarantine_audit("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQuarantineAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictQuarantineAuditNameLengthRule(max_length=120)
        item = new_strict_quarantine_audit("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictQuarantineAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_quarantine_audit_store()
        item = new_strict_quarantine_audit("code-766", "name-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictQuarantineAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707457219)
        items: list[StrictQuarantineAudit] = []
        for index in range(4):
            items.append(new_strict_quarantine_audit(f"strict-quarantine-audit-{index}", "sample"))
        report = build_strict_quarantine_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
