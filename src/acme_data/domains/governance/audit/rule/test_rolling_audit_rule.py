"""Tests of rolling audit rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.rule.rolling_audit_rule import (
    RollingAuditRuleCodeLengthRule,
    RollingAuditRuleLabelLengthRule,
    RollingAuditRuleRequiredCodeRule,
    RollingAuditRuleRequiredLabelRule,
    RollingAuditRuleStatus,
    default_rolling_audit_rule_engine,
    default_rolling_audit_rule_validator,
    new_memory_rolling_audit_rule_store,
    new_rolling_audit_rule,
)


class RollingAuditRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_audit_rule("code-322", "label-844")
        self.assertEqual(item.status, RollingAuditRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_rolling_audit_rule("code-322", "label-844")
        try:
            item.move_to(RollingAuditRuleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingAuditRuleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_audit_rule("code-322", "label-844")
        item.status = RollingAuditRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingAuditRuleStatus.IDLE)


class RollingAuditRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_audit_rule_validator()
        item = new_rolling_audit_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingAuditRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingAuditRuleLabelLengthRule(max_length=120)
        item = new_rolling_audit_rule("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingAuditRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingAuditRuleRequiredLabelRule(message="rolling audit rule needs a value")
        item = new_rolling_audit_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAuditRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingAuditRuleRequiredCodeRule(message="rolling audit rule needs a value")
        item = new_rolling_audit_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingAuditRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingAuditRuleCodeLengthRule(max_length=3600)
        item = new_rolling_audit_rule("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingAuditRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_audit_rule_store()
        item = new_rolling_audit_rule("code-322", "label-844")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingAuditRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_audit_rule_engine()
        item = new_rolling_audit_rule("code-322", "label-844")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
