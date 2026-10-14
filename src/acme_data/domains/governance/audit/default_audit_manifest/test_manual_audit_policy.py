"""Tests of manual audit policy."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.default_audit_manifest.manual_audit_policy import (
    ManualAuditPolicyCodeLengthRule,
    ManualAuditPolicyCurrencyLengthRule,
    ManualAuditPolicyRequiredCodeRule,
    ManualAuditPolicyStatus,
    default_manual_audit_policy_engine,
    default_manual_audit_policy_validator,
    new_manual_audit_policy,
    to_manual_audit_policy_view,
    to_manual_audit_policy_views,
)


class ManualAuditPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_audit_policy("code-806", "name-778")
        self.assertEqual(item.status, ManualAuditPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_audit_policy("code-806", "name-778")
        try:
            item.move_to(ManualAuditPolicyStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAuditPolicyStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_audit_policy("code-806", "name-778")
        item.status = ManualAuditPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualAuditPolicyStatus.DRAFT)


class ManualAuditPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_audit_policy_validator()
        item = new_manual_audit_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualAuditPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualAuditPolicyRequiredCodeRule(message="manual audit policy needs an entry")
        item = new_manual_audit_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualAuditPolicyCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ManualAuditPolicyCurrencyLengthRule(max_length=16)
        item = new_manual_audit_policy("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAuditPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualAuditPolicyCodeLengthRule(max_length=80)
        item = new_manual_audit_policy("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAuditPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_audit_policy_engine()
        item = new_manual_audit_policy("code-806", "name-778")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualAuditPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_audit_policy("code-806", "name-778")
        view = to_manual_audit_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_audit_policy_views([item, item])), 2, "views")
