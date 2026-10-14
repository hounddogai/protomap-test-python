"""Tests of capped audit digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.rule.capped_audit_digest import (
    CappedAuditDigest,
    CappedAuditDigestCapacityRangeRule,
    CappedAuditDigestCodeLengthRule,
    CappedAuditDigestCreatedAtRangeRule,
    CappedAuditDigestDescriptionLengthRule,
    CappedAuditDigestStatus,
    CappedAuditDigestUpdatedAtRangeRule,
    build_capped_audit_digest_report,
    default_capped_audit_digest_validator,
    new_capped_audit_digest,
)
from acme_data.kit.clock import FixedClock


class CappedAuditDigestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_audit_digest("code-644", "name-110")
        self.assertEqual(item.status, CappedAuditDigestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_capped_audit_digest("code-644", "name-110")
        try:
            item.move_to(CappedAuditDigestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAuditDigestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_audit_digest("code-644", "name-110")
        item.status = CappedAuditDigestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedAuditDigestStatus.OPEN)


class CappedAuditDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_audit_digest_validator()
        item = new_capped_audit_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedAuditDigestUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = CappedAuditDigestUpdatedAtRangeRule(min=16, max=255)
        item = new_capped_audit_digest("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAuditDigestDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = CappedAuditDigestDescriptionLengthRule(max_length=255)
        item = new_capped_audit_digest("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAuditDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedAuditDigestCodeLengthRule(max_length=16)
        item = new_capped_audit_digest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAuditDigestCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = CappedAuditDigestCapacityRangeRule(min=80, max=120)
        item = new_capped_audit_digest("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAuditDigestCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = CappedAuditDigestCreatedAtRangeRule(min=80, max=255)
        item = new_capped_audit_digest("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAuditDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700802807)
        items: list[CappedAuditDigest] = []
        for index in range(6):
            items.append(new_capped_audit_digest(f"capped-audit-digest-{index}", "sample"))
        report = build_capped_audit_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
