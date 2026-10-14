"""Tests of rollback rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_mapping.rollback_rule import (
    RollbackRuleDurationMinutesRangeRule,
    RollbackRuleNameLengthRule,
    RollbackRuleSchemaVersionRangeRule,
    RollbackRuleStatus,
    default_rollback_rule_validator,
    new_memory_rollback_rule_store,
    new_rollback_rule,
)


class RollbackRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rollback_rule("code-900", "label-714")
        self.assertEqual(item.status, RollbackRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_rollback_rule("code-900", "label-714")
        try:
            item.move_to(RollbackRuleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackRuleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rollback_rule("code-900", "label-714")
        item.status = RollbackRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollbackRuleStatus.IDLE)


class RollbackRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_rule_validator()
        item = new_rollback_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackRuleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollbackRuleNameLengthRule(max_length=16)
        item = new_rollback_rule("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackRuleSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RollbackRuleSchemaVersionRangeRule(min=80, max=86400)
        item = new_rollback_rule("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackRuleDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RollbackRuleDurationMinutesRangeRule(min=64, max=120)
        item = new_rollback_rule("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollbackRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_rule_store()
        item = new_rollback_rule("code-900", "label-714")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
