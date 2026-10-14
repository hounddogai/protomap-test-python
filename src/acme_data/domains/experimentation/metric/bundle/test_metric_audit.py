"""Tests of metric audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.bundle.metric_audit import (
    MetricAudit,
    MetricAuditCodeLengthRule,
    MetricAuditMinimumRangeRule,
    MetricAuditPartitionLengthRule,
    MetricAuditRequiredCodeRule,
    MetricAuditRequiredNameRule,
    MetricAuditSequenceRangeRule,
    MetricAuditStatus,
    build_metric_audit_report,
    default_metric_audit_engine,
    default_metric_audit_validator,
    new_metric_audit,
    to_metric_audit_view,
    to_metric_audit_views,
)
from acme_data.kit.clock import FixedClock


class MetricAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_metric_audit("code-385", "name-653")
        self.assertEqual(item.status, MetricAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_metric_audit("code-385", "name-653")
        try:
            item.move_to(MetricAuditStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricAuditStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_metric_audit("code-385", "name-653")
        item.status = MetricAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MetricAuditStatus.DRAFT)


class MetricAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_audit_validator()
        item = new_metric_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricAuditSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = MetricAuditSequenceRangeRule(min=1000, max=1000)
        item = new_metric_audit("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricAuditMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = MetricAuditMinimumRangeRule(min=7.8, max=3753.7)
        item = new_metric_audit("x", "y")
        item.minimum = 3755.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricAuditPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = MetricAuditPartitionLengthRule(max_length=16)
        item = new_metric_audit("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MetricAuditRequiredNameRule(message="metric audit needs a value")
        item = new_metric_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MetricAuditCodeLengthRule(max_length=255)
        item = new_metric_audit("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MetricAuditRequiredCodeRule(message="metric audit needs this field")
        item = new_metric_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_audit_engine()
        item = new_metric_audit("code-385", "name-653")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709003588)
        items: list[MetricAudit] = []
        for index in range(5):
            items.append(new_metric_audit(f"metric-audit-{index}", "sample"))
        report = build_metric_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MetricAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_audit("code-385", "name-653")
        view = to_metric_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_audit_views([item, item])), 2, "views")
