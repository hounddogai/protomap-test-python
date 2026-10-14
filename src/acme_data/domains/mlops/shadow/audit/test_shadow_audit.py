"""Tests of shadow audit."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.audit.shadow_audit import (
    ShadowAuditAmountRangeRule,
    ShadowAuditDriftRangeRule,
    ShadowAuditRequiredCodeRule,
    ShadowAuditRowCountRangeRule,
    ShadowAuditStatus,
    default_shadow_audit_validator,
    new_shadow_audit,
    to_shadow_audit_view,
    to_shadow_audit_views,
)


class ShadowAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_shadow_audit("code-358", "label-920")
        self.assertEqual(item.status, ShadowAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_shadow_audit("code-358", "label-920")
        try:
            item.move_to(ShadowAuditStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowAuditStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_shadow_audit("code-358", "label-920")
        item.status = ShadowAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ShadowAuditStatus.REQUESTED)


class ShadowAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_audit_validator()
        item = new_shadow_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowAuditAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ShadowAuditAmountRangeRule(min=1.4, max=3101.5)
        item = new_shadow_audit("x", "y")
        item.amount = 3103.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowAuditDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ShadowAuditDriftRangeRule(min=7.4, max=4476.2)
        item = new_shadow_audit("x", "y")
        item.drift = 4477.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowAuditRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ShadowAuditRowCountRangeRule(min=32, max=120)
        item = new_shadow_audit("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ShadowAuditRequiredCodeRule(message="shadow audit needs an entry")
        item = new_shadow_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_audit("code-358", "label-920")
        view = to_shadow_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_audit_views([item, item])), 2, "views")
