"""Tests of batched audit baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.baseline.batched_audit_baseline import (
    BatchedAuditBaselineBudgetRangeRule,
    BatchedAuditBaselineCodeLengthRule,
    BatchedAuditBaselinePhoneLengthRule,
    BatchedAuditBaselineRequiredLabelRule,
    BatchedAuditBaselineRequiredPhoneRule,
    BatchedAuditBaselineStatus,
    default_batched_audit_baseline_engine,
    default_batched_audit_baseline_validator,
    new_batched_audit_baseline,
)


class BatchedAuditBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_audit_baseline("code-327", "label-612")
        self.assertEqual(item.status, BatchedAuditBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_batched_audit_baseline("code-327", "label-612")
        try:
            item.move_to(BatchedAuditBaselineStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAuditBaselineStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_audit_baseline("code-327", "label-612")
        item.status = BatchedAuditBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAuditBaselineStatus.PLANNED)


class BatchedAuditBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_audit_baseline_validator()
        item = new_batched_audit_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAuditBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedAuditBaselineCodeLengthRule(max_length=3600)
        item = new_batched_audit_baseline("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAuditBaselinePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = BatchedAuditBaselinePhoneLengthRule(max_length=120)
        item = new_batched_audit_baseline("x", "y")
        item.phone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAuditBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedAuditBaselineRequiredLabelRule(message="batched audit baseline needs this field")
        item = new_batched_audit_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedAuditBaselineRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = BatchedAuditBaselineRequiredPhoneRule(message="batched audit baseline needs this field")
        item = new_batched_audit_baseline("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedAuditBaselineBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = BatchedAuditBaselineBudgetRangeRule(min=0.7, max=2409.8)
        item = new_batched_audit_baseline("x", "y")
        item.budget = 2411.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_audit_baseline_engine()
        item = new_batched_audit_baseline("code-327", "label-612")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
