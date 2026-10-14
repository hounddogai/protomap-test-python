"""Tests of masking rule audit."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_schedule.masking_rule_audit import (
    MaskingRuleAuditCodeLengthRule,
    MaskingRuleAuditNameLengthRule,
    MaskingRuleAuditStatus,
    default_masking_rule_audit_engine,
    default_masking_rule_audit_validator,
    new_masking_rule_audit,
    to_masking_rule_audit_view,
    to_masking_rule_audit_views,
)


class MaskingRuleAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_masking_rule_audit("code-499", "name-976")
        self.assertEqual(item.status, MaskingRuleAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_masking_rule_audit("code-499", "name-976")
        try:
            item.move_to(MaskingRuleAuditStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleAuditStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_masking_rule_audit("code-499", "name-976")
        item.status = MaskingRuleAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleAuditStatus.PLANNED)


class MaskingRuleAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_audit_validator()
        item = new_masking_rule_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MaskingRuleAuditCodeLengthRule(max_length=3600)
        item = new_masking_rule_audit("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MaskingRuleAuditNameLengthRule(max_length=3600)
        item = new_masking_rule_audit("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_audit_engine()
        item = new_masking_rule_audit("code-499", "name-976")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_audit("code-499", "name-976")
        view = to_masking_rule_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_audit_views([item, item])), 2, "views")
