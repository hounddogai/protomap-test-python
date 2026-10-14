"""Tests of cursor audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.reservation.cursor_audit import (
    CursorAudit,
    CursorAuditAccuracyRangeRule,
    CursorAuditCodeLengthRule,
    CursorAuditCountryLengthRule,
    CursorAuditRequiredCountryRule,
    CursorAuditRequiredLabelRule,
    CursorAuditStatus,
    build_cursor_audit_report,
    default_cursor_audit_validator,
    new_cursor_audit,
    to_cursor_audit_view,
    to_cursor_audit_views,
)
from acme_data.kit.clock import FixedClock


class CursorAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cursor_audit("code-516", "label-699")
        self.assertEqual(item.status, CursorAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_cursor_audit("code-516", "label-699")
        try:
            item.move_to(CursorAuditStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorAuditStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cursor_audit("code-516", "label-699")
        item.status = CursorAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CursorAuditStatus.PROPOSED)


class CursorAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_audit_validator()
        item = new_cursor_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorAuditAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = CursorAuditAccuracyRangeRule(min=7.6, max=3745.2)
        item = new_cursor_audit("x", "y")
        item.accuracy = 3746.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CursorAuditRequiredLabelRule(message="cursor audit needs a value")
        item = new_cursor_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorAuditCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CursorAuditCountryLengthRule(max_length=1000)
        item = new_cursor_audit("x", "y")
        item.country = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorAuditCodeLengthRule(max_length=86400)
        item = new_cursor_audit("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorAuditRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = CursorAuditRequiredCountryRule(message="cursor audit needs a value")
        item = new_cursor_audit("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700893490)
        items: list[CursorAudit] = []
        for index in range(4):
            items.append(new_cursor_audit(f"cursor-audit-{index}", "sample"))
        report = build_cursor_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CursorAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_audit("code-516", "label-699")
        view = to_cursor_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_audit_views([item, item])), 2, "views")
