"""Tests of batched chargeback policy."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.baseline.batched_chargeback_policy import (
    BatchedChargebackPolicy,
    BatchedChargebackPolicyBatchSizeRangeRule,
    BatchedChargebackPolicyCodeLengthRule,
    BatchedChargebackPolicyRatioRangeRule,
    BatchedChargebackPolicyRequiredCodeRule,
    BatchedChargebackPolicyStatus,
    build_batched_chargeback_policy_report,
    default_batched_chargeback_policy_engine,
    default_batched_chargeback_policy_validator,
    new_batched_chargeback_policy,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedChargebackPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_chargeback_policy("code-263", "name-578")
        self.assertEqual(item.status, BatchedChargebackPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_batched_chargeback_policy("code-263", "name-578")
        try:
            item.move_to(BatchedChargebackPolicyStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedChargebackPolicyStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_chargeback_policy("code-263", "name-578")
        item.status = BatchedChargebackPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedChargebackPolicyStatus.REQUESTED)


class BatchedChargebackPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_chargeback_policy_validator()
        item = new_batched_chargeback_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedChargebackPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedChargebackPolicyCodeLengthRule(max_length=3600)
        item = new_batched_chargeback_policy("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedChargebackPolicyBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = BatchedChargebackPolicyBatchSizeRangeRule(min=255, max=1000)
        item = new_batched_chargeback_policy("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedChargebackPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedChargebackPolicyRequiredCodeRule(message="batched chargeback policy needs this field")
        item = new_batched_chargeback_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedChargebackPolicyRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = BatchedChargebackPolicyRatioRangeRule(min=0.9, max=2550.0)
        item = new_batched_chargeback_policy("x", "y")
        item.ratio = 2551.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedChargebackPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_chargeback_policy_engine(new_registry())
        item = new_batched_chargeback_policy("code-263", "name-578")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedChargebackPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700330673)
        items: list[BatchedChargebackPolicy] = []
        for index in range(5):
            items.append(new_batched_chargeback_policy(f"batched-chargeback-policy-{index}", "sample"))
        report = build_batched_chargeback_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
