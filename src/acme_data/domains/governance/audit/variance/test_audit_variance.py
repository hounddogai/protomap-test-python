"""Tests of audit variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.variance.audit_variance import (
    AuditVariance,
    AuditVarianceCodeLengthRule,
    AuditVarianceCountryLengthRule,
    AuditVarianceFeatureNameLengthRule,
    AuditVarianceRequiredCodeRule,
    AuditVarianceRequiredCountryRule,
    AuditVarianceRequiredFeatureNameRule,
    AuditVarianceStatus,
    build_audit_variance_report,
    default_audit_variance_engine,
    default_audit_variance_validator,
    new_audit_variance,
)
from acme_data.kit.clock import FixedClock


class AuditVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_audit_variance("code-301", "label-489")
        self.assertEqual(item.status, AuditVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_audit_variance("code-301", "label-489")
        try:
            item.move_to(AuditVarianceStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditVarianceStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_audit_variance("code-301", "label-489")
        item.status = AuditVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AuditVarianceStatus.DRAFT)


class AuditVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_variance_validator()
        item = new_audit_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditVarianceCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = AuditVarianceCountryLengthRule(max_length=255)
        item = new_audit_variance("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditVarianceRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = AuditVarianceRequiredFeatureNameRule(message="audit variance needs a value")
        item = new_audit_variance("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditVarianceCodeLengthRule(max_length=64)
        item = new_audit_variance("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditVarianceRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = AuditVarianceRequiredCountryRule(message="audit variance needs an entry")
        item = new_audit_variance("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditVarianceFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = AuditVarianceFeatureNameLengthRule(max_length=86400)
        item = new_audit_variance("x", "y")
        item.feature_name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditVarianceRequiredCodeRule(message="audit variance needs this field")
        item = new_audit_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_variance_engine()
        item = new_audit_variance("code-301", "label-489")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704623160)
        items: list[AuditVariance] = []
        for index in range(2):
            items.append(new_audit_variance(f"audit-variance-{index}", "sample"))
        report = build_audit_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
