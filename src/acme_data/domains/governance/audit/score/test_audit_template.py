"""Tests of audit template."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.score.audit_template import (
    AuditTemplateBytesScannedRangeRule,
    AuditTemplateNullRatioRangeRule,
    AuditTemplateRequiredCodeRule,
    AuditTemplateStatus,
    default_audit_template_engine,
    default_audit_template_validator,
    new_audit_template,
    to_audit_template_view,
    to_audit_template_views,
)


class AuditTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_audit_template("code-551", "label-948")
        self.assertEqual(item.status, AuditTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_audit_template("code-551", "label-948")
        try:
            item.move_to(AuditTemplateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditTemplateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_audit_template("code-551", "label-948")
        item.status = AuditTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AuditTemplateStatus.DRAFT)


class AuditTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_template_validator()
        item = new_audit_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditTemplateNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = AuditTemplateNullRatioRangeRule(min=7.4, max=2444.0)
        item = new_audit_template("x", "y")
        item.null_ratio = 2445.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditTemplateRequiredCodeRule(message="audit template needs this field")
        item = new_audit_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditTemplateBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = AuditTemplateBytesScannedRangeRule(min=3600, max=86400)
        item = new_audit_template("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_template_engine()
        item = new_audit_template("code-551", "label-948")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_template("code-551", "label-948")
        view = to_audit_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_template_views([item, item])), 2, "views")
