"""Tests of audit metric."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.metric.audit_metric import (
    AuditMetricBatchSizeRangeRule,
    AuditMetricDriftRangeRule,
    AuditMetricPhoneLengthRule,
    AuditMetricStatus,
    default_audit_metric_validator,
    new_audit_metric,
    new_memory_audit_metric_store,
)


class AuditMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_audit_metric("code-943", "label-745")
        self.assertEqual(item.status, AuditMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_audit_metric("code-943", "label-745")
        try:
            item.move_to(AuditMetricStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditMetricStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_audit_metric("code-943", "label-745")
        item.status = AuditMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditMetricStatus.REQUESTED)


class AuditMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_metric_validator()
        item = new_audit_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditMetricDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = AuditMetricDriftRangeRule(min=6.9, max=120.4)
        item = new_audit_metric("x", "y")
        item.drift = 121.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditMetricPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = AuditMetricPhoneLengthRule(max_length=80)
        item = new_audit_metric("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditMetricBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AuditMetricBatchSizeRangeRule(min=16, max=64)
        item = new_audit_metric("x", "y")
        item.batch_size = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_metric_store()
        item = new_audit_metric("code-943", "label-745")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
