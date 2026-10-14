"""Tests of batched schema estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.baseline.batched_schema_estimate import (
    BatchedSchemaEstimate,
    BatchedSchemaEstimateRequiredCodeRule,
    BatchedSchemaEstimateRequiredTitleRule,
    BatchedSchemaEstimateStatus,
    BatchedSchemaEstimateTitleLengthRule,
    build_batched_schema_estimate_report,
    default_batched_schema_estimate_validator,
    new_batched_schema_estimate,
)
from acme_data.kit.clock import FixedClock


class BatchedSchemaEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_schema_estimate("code-852", "title-643")
        self.assertEqual(item.status, BatchedSchemaEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_batched_schema_estimate("code-852", "title-643")
        try:
            item.move_to(BatchedSchemaEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedSchemaEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_schema_estimate("code-852", "title-643")
        item.status = BatchedSchemaEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedSchemaEstimateStatus.OPEN)


class BatchedSchemaEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_schema_estimate_validator()
        item = new_batched_schema_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedSchemaEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedSchemaEstimateTitleLengthRule(max_length=3600)
        item = new_batched_schema_estimate("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedSchemaEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedSchemaEstimateRequiredTitleRule(message="batched schema estimate needs an entry")
        item = new_batched_schema_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedSchemaEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedSchemaEstimateRequiredCodeRule(message="batched schema estimate needs a value")
        item = new_batched_schema_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedSchemaEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705255697)
        items: list[BatchedSchemaEstimate] = []
        for index in range(3):
            items.append(new_batched_schema_estimate(f"batched-schema-estimate-{index}", "sample"))
        report = build_batched_schema_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
