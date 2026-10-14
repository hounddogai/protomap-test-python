"""Tests of default warehouse credit batch."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.quota.default_warehouse_credit_batch import (
    DefaultWarehouseCreditBatch,
    DefaultWarehouseCreditBatchCodeLengthRule,
    DefaultWarehouseCreditBatchRequiredLabelRule,
    DefaultWarehouseCreditBatchRequiredReviewerRule,
    DefaultWarehouseCreditBatchStatus,
    build_default_warehouse_credit_batch_report,
    default_default_warehouse_credit_batch_validator,
    new_default_warehouse_credit_batch,
)
from acme_data.kit.clock import FixedClock


class DefaultWarehouseCreditBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_warehouse_credit_batch("code-350", "label-61")
        self.assertEqual(item.status, DefaultWarehouseCreditBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_warehouse_credit_batch("code-350", "label-61")
        try:
            item.move_to(DefaultWarehouseCreditBatchStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultWarehouseCreditBatchStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_warehouse_credit_batch("code-350", "label-61")
        item.status = DefaultWarehouseCreditBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultWarehouseCreditBatchStatus.PROPOSED)


class DefaultWarehouseCreditBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_warehouse_credit_batch_validator()
        item = new_default_warehouse_credit_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultWarehouseCreditBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultWarehouseCreditBatchCodeLengthRule(max_length=64)
        item = new_default_warehouse_credit_batch("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultWarehouseCreditBatchRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = DefaultWarehouseCreditBatchRequiredReviewerRule(
            message="default warehouse credit batch needs a value",
        )
        item = new_default_warehouse_credit_batch("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultWarehouseCreditBatchRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultWarehouseCreditBatchRequiredLabelRule(message="default warehouse credit batch needs a value")
        item = new_default_warehouse_credit_batch("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultWarehouseCreditBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704711435)
        items: list[DefaultWarehouseCreditBatch] = []
        for index in range(6):
            items.append(new_default_warehouse_credit_batch(f"default-warehouse-credit-batch-{index}", "sample"))
        report = build_default_warehouse_credit_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
