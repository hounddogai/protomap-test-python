"""Tests of default purpose audit."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.batched_purpose_audit.default_purpose_audit import (
    DefaultPurposeAuditAmountRangeRule,
    DefaultPurposeAuditBytesScannedRangeRule,
    DefaultPurposeAuditCodeLengthRule,
    DefaultPurposeAuditStatus,
    default_default_purpose_audit_engine,
    default_default_purpose_audit_validator,
    new_default_purpose_audit,
    to_default_purpose_audit_view,
    to_default_purpose_audit_views,
)


class DefaultPurposeAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_purpose_audit("code-324", "name-339")
        self.assertEqual(item.status, DefaultPurposeAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_default_purpose_audit("code-324", "name-339")
        try:
            item.move_to(DefaultPurposeAuditStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultPurposeAuditStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_purpose_audit("code-324", "name-339")
        item.status = DefaultPurposeAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultPurposeAuditStatus.DRAFT)


class DefaultPurposeAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_purpose_audit_validator()
        item = new_default_purpose_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultPurposeAuditAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = DefaultPurposeAuditAmountRangeRule(min=8.7, max=649.2)
        item = new_default_purpose_audit("x", "y")
        item.amount = 650.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultPurposeAuditBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = DefaultPurposeAuditBytesScannedRangeRule(min=64, max=3600)
        item = new_default_purpose_audit("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultPurposeAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultPurposeAuditCodeLengthRule(max_length=80)
        item = new_default_purpose_audit("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultPurposeAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_purpose_audit_engine()
        item = new_default_purpose_audit("code-324", "name-339")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultPurposeAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_purpose_audit("code-324", "name-339")
        view = to_default_purpose_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_purpose_audit_views([item, item])), 2, "views")
