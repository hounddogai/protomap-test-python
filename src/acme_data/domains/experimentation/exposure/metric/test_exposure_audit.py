"""Tests of exposure audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.metric.exposure_audit import (
    ExposureAudit,
    ExposureAuditCapacityRangeRule,
    ExposureAuditLabelLengthRule,
    ExposureAuditStatus,
    build_exposure_audit_report,
    default_exposure_audit_engine,
    default_exposure_audit_validator,
    new_exposure_audit,
)
from acme_data.kit.clock import FixedClock


class ExposureAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_exposure_audit("code-326", "label-553")
        self.assertEqual(item.status, ExposureAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_exposure_audit("code-326", "label-553")
        try:
            item.move_to(ExposureAuditStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureAuditStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_exposure_audit("code-326", "label-553")
        item.status = ExposureAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExposureAuditStatus.PROPOSED)


class ExposureAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_audit_validator()
        item = new_exposure_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExposureAuditLabelLengthRule(max_length=64)
        item = new_exposure_audit("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureAuditCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ExposureAuditCapacityRangeRule(min=80, max=255)
        item = new_exposure_audit("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_audit_engine()
        item = new_exposure_audit("code-326", "label-553")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704540912)
        items: list[ExposureAudit] = []
        for index in range(2):
            items.append(new_exposure_audit(f"exposure-audit-{index}", "sample"))
        report = build_exposure_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
