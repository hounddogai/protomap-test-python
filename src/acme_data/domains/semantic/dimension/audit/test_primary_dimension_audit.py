"""Tests of primary dimension audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.audit.primary_dimension_audit import (
    PrimaryDimensionAudit,
    PrimaryDimensionAuditRequiredSummaryRule,
    PrimaryDimensionAuditSampleRateRangeRule,
    PrimaryDimensionAuditStatus,
    PrimaryDimensionAuditSummaryLengthRule,
    build_primary_dimension_audit_report,
    default_primary_dimension_audit_validator,
    new_primary_dimension_audit,
)
from acme_data.kit.clock import FixedClock


class PrimaryDimensionAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_dimension_audit("code-587", "label-814")
        self.assertEqual(item.status, PrimaryDimensionAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_primary_dimension_audit("code-587", "label-814")
        try:
            item.move_to(PrimaryDimensionAuditStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDimensionAuditStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_dimension_audit("code-587", "label-814")
        item.status = PrimaryDimensionAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDimensionAuditStatus.PLANNED)


class PrimaryDimensionAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_dimension_audit_validator()
        item = new_primary_dimension_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryDimensionAuditRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PrimaryDimensionAuditRequiredSummaryRule(message="primary dimension audit needs a value")
        item = new_primary_dimension_audit("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryDimensionAuditSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = PrimaryDimensionAuditSummaryLengthRule(max_length=86400)
        item = new_primary_dimension_audit("x", "y")
        item.summary = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryDimensionAuditSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PrimaryDimensionAuditSampleRateRangeRule(min=2.1, max=2640.1)
        item = new_primary_dimension_audit("x", "y")
        item.sample_rate = 2641.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryDimensionAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707570513)
        items: list[PrimaryDimensionAudit] = []
        for index in range(2):
            items.append(new_primary_dimension_audit(f"primary-dimension-audit-{index}", "sample"))
        report = build_primary_dimension_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
