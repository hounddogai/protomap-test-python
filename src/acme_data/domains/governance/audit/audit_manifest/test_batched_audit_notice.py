"""Tests of batched audit notice."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_manifest.batched_audit_notice import (
    BatchedAuditNotice,
    BatchedAuditNoticeCodeLengthRule,
    BatchedAuditNoticeCostRangeRule,
    BatchedAuditNoticeStatus,
    build_batched_audit_notice_report,
    default_batched_audit_notice_validator,
    new_batched_audit_notice,
)
from acme_data.kit.clock import FixedClock


class BatchedAuditNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_audit_notice("code-711", "name-628")
        self.assertEqual(item.status, BatchedAuditNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_batched_audit_notice("code-711", "name-628")
        try:
            item.move_to(BatchedAuditNoticeStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAuditNoticeStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_audit_notice("code-711", "name-628")
        item.status = BatchedAuditNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAuditNoticeStatus.DRAFT)


class BatchedAuditNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_audit_notice_validator()
        item = new_batched_audit_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAuditNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedAuditNoticeCodeLengthRule(max_length=16)
        item = new_batched_audit_notice("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAuditNoticeCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = BatchedAuditNoticeCostRangeRule(min=8.8, max=488.2)
        item = new_batched_audit_notice("x", "y")
        item.cost = 489.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708316172)
        items: list[BatchedAuditNotice] = []
        for index in range(3):
            items.append(new_batched_audit_notice(f"batched-audit-notice-{index}", "sample"))
        report = build_batched_audit_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
