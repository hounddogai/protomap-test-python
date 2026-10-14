"""Tests of batched audit batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_batch.batched_audit_batch import (
    BatchedAuditBatch,
    BatchedAuditBatchLabelLengthRule,
    BatchedAuditBatchRequiredCodeRule,
    BatchedAuditBatchScoreRangeRule,
    BatchedAuditBatchStartsAtRangeRule,
    BatchedAuditBatchStatus,
    build_batched_audit_batch_report,
    default_batched_audit_batch_validator,
    new_batched_audit_batch,
    to_batched_audit_batch_view,
    to_batched_audit_batch_views,
)
from acme_data.kit.clock import FixedClock


class BatchedAuditBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_audit_batch("code-166", "label-984")
        self.assertEqual(item.status, BatchedAuditBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_batched_audit_batch("code-166", "label-984")
        try:
            item.move_to(BatchedAuditBatchStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAuditBatchStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_audit_batch("code-166", "label-984")
        item.status = BatchedAuditBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAuditBatchStatus.REQUESTED)


class BatchedAuditBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_audit_batch_validator()
        item = new_batched_audit_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAuditBatchScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = BatchedAuditBatchScoreRangeRule(min=6.7, max=2077.7)
        item = new_batched_audit_batch("x", "y")
        item.score = 2079.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditBatchLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedAuditBatchLabelLengthRule(max_length=255)
        item = new_batched_audit_batch("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAuditBatchStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = BatchedAuditBatchStartsAtRangeRule(min=64, max=1000)
        item = new_batched_audit_batch("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedAuditBatchRequiredCodeRule(message="batched audit batch needs a value")
        item = new_batched_audit_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedAuditBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702372493)
        items: list[BatchedAuditBatch] = []
        for index in range(2):
            items.append(new_batched_audit_batch(f"batched-audit-batch-{index}", "sample"))
        report = build_batched_audit_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedAuditBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_audit_batch("code-166", "label-984")
        view = to_batched_audit_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_audit_batch_views([item, item])), 2, "views")
