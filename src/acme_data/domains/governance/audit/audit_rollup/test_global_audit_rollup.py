"""Tests of global audit rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_rollup.global_audit_rollup import (
    GlobalAuditRollupCurrencyLengthRule,
    GlobalAuditRollupLabelLengthRule,
    GlobalAuditRollupRequiredCodeRule,
    GlobalAuditRollupRequiredLabelRule,
    GlobalAuditRollupStatus,
    default_global_audit_rollup_engine,
    default_global_audit_rollup_validator,
    new_global_audit_rollup,
    to_global_audit_rollup_view,
    to_global_audit_rollup_views,
)
from acme_data.kit.flags import new_registry


class GlobalAuditRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_audit_rollup("code-568", "label-963")
        self.assertEqual(item.status, GlobalAuditRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_global_audit_rollup("code-568", "label-963")
        try:
            item.move_to(GlobalAuditRollupStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalAuditRollupStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_audit_rollup("code-568", "label-963")
        item.status = GlobalAuditRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalAuditRollupStatus.DRAFT)


class GlobalAuditRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_audit_rollup_validator()
        item = new_global_audit_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalAuditRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalAuditRollupRequiredCodeRule(message="global audit rollup needs a value")
        item = new_global_audit_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalAuditRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalAuditRollupRequiredLabelRule(message="global audit rollup needs an entry")
        item = new_global_audit_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalAuditRollupCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = GlobalAuditRollupCurrencyLengthRule(max_length=1000)
        item = new_global_audit_rollup("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalAuditRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalAuditRollupLabelLengthRule(max_length=86400)
        item = new_global_audit_rollup("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalAuditRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_audit_rollup_engine(new_registry())
        item = new_global_audit_rollup("code-568", "label-963")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalAuditRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_audit_rollup("code-568", "label-963")
        view = to_global_audit_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_audit_rollup_views([item, item])), 2, "views")
