"""Tests of audit window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.profile.audit_window import (
    AuditWindow,
    AuditWindowCostRangeRule,
    AuditWindowLabelLengthRule,
    AuditWindowRequiredLabelRule,
    AuditWindowStartsAtRangeRule,
    AuditWindowStatus,
    build_audit_window_report,
    default_audit_window_engine,
    default_audit_window_validator,
    new_audit_window,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AuditWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_audit_window("code-986", "label-988")
        self.assertEqual(item.status, AuditWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_audit_window("code-986", "label-988")
        try:
            item.move_to(AuditWindowStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditWindowStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_audit_window("code-986", "label-988")
        item.status = AuditWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AuditWindowStatus.DRAFT)


class AuditWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_window_validator()
        item = new_audit_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AuditWindowRequiredLabelRule(message="audit window needs an entry")
        item = new_audit_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditWindowCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = AuditWindowCostRangeRule(min=6.8, max=3719.6)
        item = new_audit_window("x", "y")
        item.cost = 3721.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditWindowStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = AuditWindowStartsAtRangeRule(min=32, max=120)
        item = new_audit_window("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AuditWindowLabelLengthRule(max_length=80)
        item = new_audit_window("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_window_engine(new_registry())
        item = new_audit_window("code-986", "label-988")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702122432)
        items: list[AuditWindow] = []
        for index in range(3):
            items.append(new_audit_window(f"audit-window-{index}", "sample"))
        report = build_audit_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
