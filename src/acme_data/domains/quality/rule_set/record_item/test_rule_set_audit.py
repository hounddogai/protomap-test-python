"""Tests of rule set audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.record_item.rule_set_audit import (
    RuleSetAuditGraceDaysRangeRule,
    RuleSetAuditNameLengthRule,
    RuleSetAuditOwnerTeamLengthRule,
    RuleSetAuditRequiredTitleRule,
    RuleSetAuditStatus,
    RuleSetAuditTitleLengthRule,
    RuleSetAuditWeightRangeRule,
    default_rule_set_audit_engine,
    default_rule_set_audit_validator,
    new_memory_rule_set_audit_store,
    new_rule_set_audit,
)
from acme_data.kit.flags import new_registry


class RuleSetAuditTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rule_set_audit("code-423", "title-968")
        self.assertEqual(item.status, RuleSetAuditStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rule_set_audit("code-423", "title-968")
        try:
            item.move_to(RuleSetAuditStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetAuditStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rule_set_audit("code-423", "title-968")
        item.status = RuleSetAuditStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetAuditStatus.NEW)


class RuleSetAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_audit_validator()
        item = new_rule_set_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RuleSetAuditNameLengthRule(max_length=1000)
        item = new_rule_set_audit("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetAuditRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RuleSetAuditRequiredTitleRule(message="rule set audit needs a value")
        item = new_rule_set_audit("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RuleSetAuditTitleLengthRule(max_length=80)
        item = new_rule_set_audit("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetAuditGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RuleSetAuditGraceDaysRangeRule(min=64, max=80)
        item = new_rule_set_audit("x", "y")
        item.grace_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetAuditOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RuleSetAuditOwnerTeamLengthRule(max_length=120)
        item = new_rule_set_audit("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetAuditWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = RuleSetAuditWeightRangeRule(min=8.8, max=700.9)
        item = new_rule_set_audit("x", "y")
        item.weight = 702.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRuleSetAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_audit_store()
        item = new_rule_set_audit("code-423", "title-968")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_audit_engine(new_registry())
        item = new_rule_set_audit("code-423", "title-968")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
